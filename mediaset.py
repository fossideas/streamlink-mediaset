"""
$description Spanish live TV channels owned by Mediaset España (Telecinco and Cuatro).
$url telecinco.es/endirecto
$url cuatro.com/en-directo
$type live
$region Spain
"""

import json
import logging
import re

__author__ = 'fossideas'

from streamlink.plugin import Plugin, pluginmatcher
from streamlink.plugin.api import validate
from streamlink.stream.hls import HLSStream


log = logging.getLogger(__name__)


@pluginmatcher(
    re.compile(
        r"https?://(?:www\.)?(?:"
        r"(?P<telecinco>telecinco\.es/en-?directo)"
        r"|"
        r"(?P<cuatro>cuatro\.com/en-?directo)"
        r")/?",
    ),
)
class Mediaset(Plugin):
    # Per-channel data: the web site (Origin/Referer) and the slug used by the APIs.
    CHANNELS = {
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

    # Delivery list for the channel (same one the website player uses).
    API_URL = "https://caronte.mediaset.es/delivery/channel/mmc/{slug}/multisite/"
    # Second token seed the player sends together with "bbx".
    GBX_URL = "https://mab.mediaset.es/1.0.0/get?oid=jero&eid=%2Fapi%2Fjero%2Fv3%2Fgbx%2Fmultisite%2F{slug}"
    # Token service: POST {"bbx": ..., "gbx": ...} -> signed CDN tokens per "lid".
    TOKEN_URL = "https://cerbero.mediaset.es/"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        key = "telecinco" if self.match["telecinco"] else "cuatro"
        channel = self.CHANNELS[key]
        self.slug = channel["slug"]
        self.site = channel["site"]
        self.api_headers = {"Origin": channel["site"], "Referer": channel["page"]}
        self.stream_headers = {"Origin": channel["site"], "Referer": channel["site"] + "/"}

    def _get_delivery(self):
        return self.session.http.get(
            self.API_URL.format(slug=self.slug),
            headers=self.api_headers,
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

    def _get_gbx(self):
        return self.session.http.get(
            self.GBX_URL.format(slug=self.slug),
            headers=self.api_headers,
            schema=validate.Schema(validate.parse_json(), {"gbx": str}, validate.get("gbx")),
        )

    def _get_tokens(self, bbx, gbx):
        res = self.session.http.post(
            self.TOKEN_URL,
            data=json.dumps({"bbx": bbx, "gbx": gbx}, separators=(",", ":")),
            headers={
                **self.api_headers,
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
    def _select(dls):
        adrank = {"linear": 0, "ssai": 1, "csai": 2}
        entries = []
        for lid, fmt, url, cdn, pri, quality, adtype, drm, lgs in dls:
            if fmt != "hls" or drm or lgs:
                continue
            entries.append((adrank.get(adtype, 3), pri or 99, lid, url, cdn, quality, adtype))
        entries.sort(key=lambda e: (e[0], e[1]))
        return entries

    @staticmethod
    def _sign(url, token):
        return f"{url}{'&' if '?' in url else '?'}{token}"

    def _get_streams(self):
        bbx, dls = self._get_delivery()
        entries = self._select(dls)
        if not entries:
            log.error("No HLS stream found in the delivery list (the API may have changed)")
            return

        tokens = self._get_tokens(bbx, self._get_gbx())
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
                    self.session, self._sign(url, token), headers=self.stream_headers,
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


__plugin__ = Mediaset
