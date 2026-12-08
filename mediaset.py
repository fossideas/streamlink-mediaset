"""
$description Spanish live TV channels owned by Mediaset Spain (Telecinco, Cuatro and Mediaset Infinity).
$url telecinco.es/endirecto
$url cuatro.com/en-directo
$url mediasetinfinity.es/directo/<channel>/
$type live
$region Spain
"""

import json
import logging
import random
import re
import threading
import time
import uuid
from urllib.parse import parse_qs, urlparse

from streamlink.plugin import Plugin, PluginError, pluginmatcher
from streamlink.plugin.api import validate
from streamlink.stream.hls import HLSStream

__author__ = 'github.com/fossideas'

log = logging.getLogger(__name__)


class _TokenHLSStream(HLSStream):
    """
    HLS stream that never freezes the short-lived "hdnea" token into its playlist URL.

    Streamlink's HLSStream.url property appends the request params to the URL, and the playlist
    reloader keeps that first URL for the whole session. The token is therefore only sent through
    the shared request params, which a background thread keeps up to date.
    """

    @property
    def url(self):
        return self.args["url"]


@pluginmatcher(
    re.compile(
        r"https?://(?:www\.)?(?:"
        r"(?P<telecinco>telecinco\.es/en-?directo)"
        r"|"
        r"(?P<cuatro>cuatro\.com/en-?directo)"
        r"|"
        r"mediasetinfinity\.es/directo/(?P<channel>[^/?#]+)"
        r")",
    ),
)
class Mediaset(Plugin):
    # ------------------------------------------------------------------------------------
    # telecinco.es and cuatro.com: caronte (delivery) + mab (gbx) + cerbero (tokens)
    # ------------------------------------------------------------------------------------
    LEG_CHANNELS = {
        "telecinco": {
            "site": "https://www.telecinco.es",
            "page": "https://www.telecinco.es/endirecto/",
            "slug": "telecinco",
        },
        "cuatro": {
            "site": "https://www.cuatro.com",
            "page": "https://www.cuatro.com/en-directo/",
            "slug": "cuatro",
        },
    }
    LEG_API_URL = "https://caronte.mediaset.es/delivery/channel/mmc/{slug}/multisite/"
    LEG_GBX_URL = "https://mab.mediaset.es/1.0.0/get?oid=jero&eid=%2Fapi%2Fjero%2Fv3%2Fgbx%2Fmultisite%2F{slug}"
    LEG_TOKEN_URL = "https://cerbero.mediaset.es/"

    # ------------------------------------------------------------------------------------
    # mediasetinfinity.es: anonymous login + Google DAI (only used to get a signed token)
    # ------------------------------------------------------------------------------------
    INF_SITE = "https://www.mediasetinfinity.es"
    LOGIN_URL = "https://services-ott-prod-fe.mediaset.net/esp/idm/v3.0/anonymous/login"
    SEGMENTATION_URL = "https://services.cloud.mediaset.net/segmentation/v3/esp/ud"
    NOWNEXT_URL = "https://services-ott-prod-fe.mediaset.net/esp/static/nownext/v3.0/nownext.json"
    CHECK_URL = "https://services-ott-prod-fe.mediaset.net/esp/playback/v3.0/check"
    GRAPH_URL = "https://ottesp.api-graph.mediaset.it/"
    DAI_STREAMS_URL = "https://pubads.g.doubleclick.net/ssai/event/{asset_key}/streams"

    APP_NAME = "web//mediasetplay-web/1.7.1-63c1305"
    APP_VERSION = "1.7.1"

    # Persisted query "GetLegacyPlayRequestData" (as sent by the website player).
    # Its advData holds the ad unit ("iu") and targeting params used by the DAI request.
    PLAY_REQUEST_HASH = "01cc7973d035afa646863e16b98157b3aa07e71b4e9bff25f1b6989fc02385e3"

    # Fallback URL slug -> channel code, used only if the station list cannot be loaded.
    # Normally the code is resolved from the site's own station list (see _resolve_code).
    INF_CHANNELS = {
        "bemad": "BM",
        "energy": "EN",
        "boing": "BO",
        "telecinco": "T5",
        "cuatro": "CT",
        "divinity": "DV",
        "fdf": "FD",
        "mitele-comedia": "MC",  # "Infinity Comedia"
        "mitele-viajes": "MV",  # "Infinity Viajes"
        "mitele-top-series": "MS",  # "Infinity Top Series"
        "mitele-en-la-calle": "ME",  # "Infinity En la calle"
    }

    INF_HEADERS = {"Origin": INF_SITE, "Referer": INF_SITE + "/"}

    # ------------------------------------------------------------------------------------
    # Telecinco / Cuatro
    # ------------------------------------------------------------------------------------
    def _legacy_setup(self):
        key = "telecinco" if self.match["telecinco"] else "cuatro"
        channel = self.LEG_CHANNELS[key]
        self.slug = channel["slug"]
        self.leg_api_headers = {"Origin": channel["site"], "Referer": channel["page"]}
        self.leg_stream_headers = {"Origin": channel["site"], "Referer": channel["site"] + "/"}

    def _leg_delivery(self):
        return self.session.http.get(
            self.LEG_API_URL.format(slug=self.slug),
            headers=self.leg_api_headers,
            schema=validate.Schema(
                validate.parse_json(),
                {
                    "bbx": str,
                    "dls": [
                        validate.all(
                            {
                                "lid": int,
                                "format": str,
                                "stream": validate.url(),
                                validate.optional("cdn"): str,
                                validate.optional("pri"): int,
                                validate.optional("quality"): str,
                                validate.optional("adtype"): str,
                                validate.optional("drm"): bool,
                                validate.optional("lgs"): bool,
                            },
                            validate.union_get(
                                "lid", "format", "stream", "cdn", "pri", "quality", "adtype", "drm", "lgs",
                            ),
                        ),
                    ],
                },
                validate.union_get("bbx", "dls"),
            ),
        )

    def _leg_gbx(self):
        return self.session.http.get(
            self.LEG_GBX_URL.format(slug=self.slug),
            headers=self.leg_api_headers,
            schema=validate.Schema(validate.parse_json(), {"gbx": str}, validate.get("gbx")),
        )

    def _leg_tokens(self, bbx, gbx):
        res = self.session.http.post(
            self.LEG_TOKEN_URL,
            data=json.dumps({"bbx": bbx, "gbx": gbx}, separators=(",", ":")),
            headers={
                **self.leg_api_headers,
                "Accept": "application/json, text/plain, */*",
                "Content-Type": "application/json;charset=UTF-8",
            },
            acceptable_status=(200, 400, 403),
        )
        if res.status_code != 200:
            log.error(f"Token request failed: HTTP {res.status_code}: {res.text[:300]}")
            return {}
        return validate.Schema(
            validate.parse_json(),
            {"tokens": {str: {"cdn": str}}},
            validate.get("tokens"),
        ).validate(res.text)

    @staticmethod
    def _leg_select(dls):
        """
        Keep plain, DRM-free HLS entries and skip the alternate-audio feed (lgs).
        "linear" entries carry no ad insertion, so they go first, then "ssai"/"csai";
        within each group the CDN with the highest priority (lowest number) goes first.
        """
        adrank = {"linear": 0, "ssai": 1, "csai": 2}
        entries = []
        for lid, fmt, url, cdn, pri, quality, adtype, drm, lgs in dls:
            if fmt != "hls" or drm or lgs:
                continue
            entries.append((adrank.get(adtype, 3), pri or 99, lid, url, cdn, quality, adtype))
        entries.sort(key=lambda e: (e[0], e[1]))
        return entries

    @staticmethod
    def _leg_sign(url, token):
        return f"{url}{'&' if '?' in url else '?'}{token}"

    def _get_streams_legacy(self):
        self._legacy_setup()
        bbx, dls = self._leg_delivery()
        entries = self._leg_select(dls)
        if not entries:
            log.error("No HLS stream found in the delivery list (the API may have changed)")
            return

        tokens = self._leg_tokens(bbx, self._leg_gbx())
        if not tokens:
            return

        seen = set()
        for _, _, lid, url, cdn, quality, adtype in entries:
            token = tokens.get(str(lid), {}).get("cdn")
            if not token:
                log.debug(f"No token for lid {lid}, skipping")
                continue
            log.info(f"Trying {cdn} {quality} {adtype}")
            try:
                streams = HLSStream.parse_variant_playlist(
                    self.session, self._leg_sign(url, token), headers=self.leg_stream_headers,
                )
            except Exception as err:
                log.warning(f"Failed to load {cdn} {quality} {adtype} playlist: {err}")
                continue
            for name, stream in streams.items():
                # Audio-only variants have no resolution, so Streamlink names them
                # by bitrate (e.g. "150k") and would pick them as "worst".
                if re.fullmatch(r"\d+k", name):
                    continue
                if name in seen:
                    continue
                seen.add(name)
                yield name, stream
            if seen:
                return  # the best working source is enough



    # ------------------------------------------------------------------------------------
    # Mediaset Infinity
    # ------------------------------------------------------------------------------------
    def _inf_stations(self):
        """Public station list of the site: {url slug: (callSign, title)}."""
        stations = self.session.http.get(
            self.NOWNEXT_URL,
            headers=self.INF_HEADERS,
            schema=validate.Schema(
                validate.parse_json(),
                {"response": {"stations": {str: dict}}},
                validate.get(("response", "stations")),
            ),
        )
        result = {}
        for station in stations.values():
            page = station.get("mediasetstation$videoPageUrl") or ""
            m = re.search(r"/directo/([^/?#]+)", page)
            if m and station.get("callSign"):
                result[m.group(1)] = (station["callSign"], station.get("title"))
        return result

    def _inf_resolve_code(self, slug):
        try:
            stations = self._inf_stations()
        except Exception as err:
            log.debug(f"Could not load the station list, using the built-in table: {err}")
            stations = {}
        if slug in stations:
            code, title = stations[slug]
            log.debug(f"Channel '{slug}' -> {code} ({title})")
            return code
        if slug in self.INF_CHANNELS:
            return self.INF_CHANNELS[slug]
        known = sorted(stations or self.INF_CHANNELS)
        raise PluginError(f"Unknown channel '{slug}'. Available: {', '.join(known)}")

    def _inf_login(self, device_id):
        return self.session.http.post(
            self.LOGIN_URL,
            json={"appName": self.APP_NAME, "client_id": device_id},
            headers=self.INF_HEADERS,
            schema=validate.Schema(
                validate.parse_json(),
                {"isOk": True, "response": {"sid": str, "beToken": str}},
                validate.get("response"),
                validate.union_get("sid", "beToken"),
            ),
        )

    def _inf_user_context(self, device_id, sid, auth):
        return self.session.http.get(
            self.SEGMENTATION_URL,
            params={"deviceId": device_id, "include": "syntheticUserInfo", "sid": sid},
            headers={**self.INF_HEADERS, **auth},
            schema=validate.Schema(
                validate.parse_json(),
                {"userContext": str},
                validate.get("userContext"),
            ),
        )

    def _inf_asset_key(self, code, sid, auth):
        """Google DAI asset key of the live channel."""
        return self.session.http.post(
            self.CHECK_URL,
            params={"sid": sid},
            json={
                "channelCode": code,
                "streamType": "LIVE",
                "delivery": "Streaming",
                "createDevice": True,
                "overrideAppName": self.APP_NAME,
            },
            headers={**self.INF_HEADERS, **auth},
            schema=validate.Schema(
                validate.parse_json(),
                {"isOk": True, "response": {"dai": {"assetKey": str, "format": "hls"}}},
                validate.get(("response", "dai", "assetKey")),
            ),
        )

    def _inf_ad_params(self, code, headers):
        """Ad unit and targeting params for the DAI request (from the GraphQL play request)."""
        iu = f"/20370287687/mitele.es/vid-directos/{self.match['channel']}"  # observed pattern
        cust = {"pos": "spot", "device": "desktop", "os": "desktop", "userType": "infinity"}
        try:
            variables = {
                "contentId": code,
                "pageUrl": f"{self.INF_SITE}/directo/{self.match['channel']}/",
                "playerBehavior": "standard",
                "type": "LIVE",
            }
            data = self.session.http.get(
                self.GRAPH_URL,
                params={
                    "extensions": json.dumps(
                        {"persistedQuery": {"version": 1, "sha256Hash": self.PLAY_REQUEST_HASH}},
                        separators=(",", ":"),
                    ),
                    "variables": json.dumps(variables, separators=(",", ":")),
                },
                headers={**headers, "Content-Type": "application/json"},
                schema=validate.Schema(validate.parse_json()),
            )
            slots = data["data"]["getPlayRequestData"]["advData"]["additionalSlots"]
            slot = next(s for s in slots if s.get("type") == "LIVE_SSAI")
            params = slot["engineParams"]
            iu = params["iu"] or iu
            cust = {p["key"]: p["value"] for p in params.get("custParams") or []} or cust
        except Exception as err:
            log.debug(f"Could not read ad params from GraphQL, using defaults: {err}")
        return iu, cust

    def _inf_create_dai_stream(self, asset_key, iu, cust, device_id):
        cust = {**cust, "mds_publisher_id": device_id}
        return self.session.http.post(
            self.DAI_STREAMS_URL.format(asset_key=asset_key),
            data={
                "iu": iu,
                "cust_params": "&".join(f"{k}={v}" for k, v in cust.items()),
                "pp": "web",
                "mpt": "shaka-player",
                "mpv": "v4.12.18",
                "ctv": "0",
                "vpa": "auto",
                "wta": "1",
                "vpmute": "0",
                "correlator": str(random.randint(10**15, 10**16 - 1)),
                "url": f"{self.INF_SITE}/directo/{self.match['channel']}/",
                "ua": self.session.http.headers.get("User-Agent", ""),
                "ssss": "gima",
            },
            headers=self.INF_HEADERS,
            schema=validate.Schema(
                validate.parse_json(),
                {"stream_manifest": validate.url(), "manifest_format": "hls"},
                validate.get("stream_manifest"),
            ),
        )

    def _inf_start_token_refresh(self, params, asset_key, iu, cust, device_id):
        """The hdnea token lasts 5 minutes: get a new one every 2.5 minutes while streaming."""
        interval = 150

        def run():
            while True:
                time.sleep(interval)
                try:
                    manifest = self._inf_create_dai_stream(asset_key, iu, cust, device_id)
                    token = parse_qs(urlparse(manifest).query).get("hdnea", [None])[0]
                    if not token:
                        raise PluginError("no hdnea token in the DAI response")
                    params["hdnea"] = token
                    log.debug("Refreshed the hdnea token")
                except Exception as err:
                    log.warning(f"Could not refresh the stream token: {err}")
                    time.sleep(15)

        threading.Thread(target=run, name="mediaset-token-refresh", daemon=True).start()

    def _get_streams_infinity(self):
        code = self._inf_resolve_code(self.match["channel"])

        device_id = str(uuid.uuid4())
        sid, be_token = self._inf_login(device_id)
        log.debug(f"Anonymous session: {sid}")
        # The browser sends an Authorization header (hidden in HAR exports) to these APIs.
        auth = {"Authorization": f"Bearer {be_token}"}
        headers = {
            **self.INF_HEADERS,
            **auth,
            "x-m-app-version": self.APP_VERSION,
            "x-m-device-id": device_id,
            "x-m-platform": "WEB",
            "x-m-property": "MITELE",
            "x-m-sid": sid,
            "x-m-user-context": self._inf_user_context(device_id, sid, auth),
        }

        asset_key = self._inf_asset_key(code, sid, auth)
        log.debug(f"DAI asset key: {asset_key}")
        iu, cust = self._inf_ad_params(code, headers)
        dai_manifest = self._inf_create_dai_stream(asset_key, iu, cust, device_id)
        log.debug(f"DAI manifest (not played, only used for its token): {dai_manifest}")

        # The DAI manifest is the ad-stitched stream. Its signed token (acl=*) is valid for the
        # whole origin, so use it to load the origin's own playlist, which has no ad insertion.
        parsed = urlparse(dai_manifest)
        token = parse_qs(parsed.query).get("hdnea", [None])[0]
        if not token:
            raise PluginError("No hdnea token in the DAI response, cannot build the ad-free URL.")
        base = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rsplit('/', 1)[0]}"

        # Unified Streaming names the default playlist after the .isml file ("main.isml" -> "main.m3u8")
        stem = base.rsplit("/", 1)[-1].removesuffix(".isml")
        params = {"hdnea": token}
        seen = False
        for playlist in dict.fromkeys((f"{stem}.m3u8", "main.m3u8", ".m3u8")):
            url = f"{base}/{playlist}"
            log.debug(f"Trying origin playlist {url}")
            try:
                # The origin's master lists variants without any token, so the token is sent
                # as a query parameter on every request (master, variants and segments).
                # "params" is one dict shared by all streams and updated by the refresh thread.
                streams = _TokenHLSStream.parse_variant_playlist(
                    self.session,
                    url,
                    headers=self.INF_HEADERS,
                    params=params,
                )
                log.debug(f"Cookies after master playlist: {self.session.http.cookies.get_dict()}")
            except Exception as err:
                log.debug(f"Failed to load {playlist}: {err}")
                continue
            for name, stream in streams.items():
                if re.fullmatch(r"\d+k", name):  # audio-only variants
                    continue
                stream.args["params"] = params  # make sure every stream shares the same dict
                if not seen:
                    self._inf_start_token_refresh(params, asset_key, iu, cust, device_id)
                seen = True
                yield name, stream
            if seen:
                return

        log.error(
            "Could not load the ad-free origin playlist. Run with --loglevel debug "
            "and share the output (the ad-stitched DAI stream is deliberately not used).",
        )



    def _get_streams(self):
        if self.match["channel"]:
            return self._get_streams_infinity()
        return self._get_streams_legacy()


__plugin__ = Mediaset
