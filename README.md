# Streamlink plugin: Mediaset Spain

A [Streamlink](https://streamlink.github.io/) plugin to watch the live channels of Mediaset España from the command line or any player (VLC, mpv, ...). A single file, `mediaset.py`, supports three websites: cuatro.com, telecinco.es and mediasetinfinity.es  

## Supported URLs

### Telecinco and Cuatro (own websites)

| Channel   | URL                                  |
|-----------|--------------------------------------|
| Telecinco | https://www.telecinco.es/endirecto/  |
| Cuatro    | https://www.cuatro.com/en-directo/   |

The variants `en-directo` / `endirecto` and URLs without `www` are also accepted.

### Mediaset Infinity

Any URL of the form `https://www.mediasetinfinity.es/directo/<channel>/` is accepted. Examples:

| Channel              | URL                                                         |
|----------------------|-------------------------------------------------------------|
| Be Mad               | https://www.mediasetinfinity.es/directo/bemad/              |
| Energy               | https://www.mediasetinfinity.es/directo/energy/             |
| Boing                | https://www.mediasetinfinity.es/directo/boing/              |
| Telecinco            | https://www.mediasetinfinity.es/directo/telecinco/          |
| Cuatro               | https://www.mediasetinfinity.es/directo/cuatro/             |
| Divinity             | https://www.mediasetinfinity.es/directo/divinity/           |
| FDF                  | https://www.mediasetinfinity.es/directo/fdf/                |
| Infinity Comedia     | https://www.mediasetinfinity.es/directo/mitele-comedia/     |
| Infinity Viajes      | https://www.mediasetinfinity.es/directo/mitele-viajes/      |
| Infinity Top Series  | https://www.mediasetinfinity.es/directo/mitele-top-series/  |
| Infinity En la calle | https://www.mediasetinfinity.es/directo/mitele-en-la-calle/ |

Other channels listed in the site's station list should resolve as well, for example `gh-24h-1`, `gh-24h-2`, `mtmad-24h`, `acontraplus`, `fight-sports` and `mitele-plus-lqsa`. These have not been tested, and some may need a different access model.

## Installation

1. Find or create your Streamlink plugins folder:

   | System  | Path                                                |
   |---------|-----------------------------------------------------|
   | Linux   | `~/.config/streamlink/plugins/`                     |
   | macOS   | `~/Library/Application Support/streamlink/plugins/` |
   | Windows | `%APPDATA%\streamlink\plugins\`                     |

   Newer Streamlink versions show a warning about a deprecated plugin path; see the Streamlink CLI docs for the current location.

2. Copy `mediaset.py` into that folder.
3. Delete any older plugin files for the same channels (`telecinco.py`, `cuatro.py`, `mediasetinfinity.py`). If two plugin files match the same URL, Streamlink may pick the wrong one.

You can also keep the file anywhere and point Streamlink to its folder with `--plugin-dirs`.

## Usage

```bash
# Best quality
streamlink https://www.telecinco.es/endirecto/ best
streamlink https://www.cuatro.com/en-directo/ best
streamlink https://www.mediasetinfinity.es/directo/bemad/ best

# Other Mediaset Infinity channels
streamlink https://www.mediasetinfinity.es/directo/energy/ best
streamlink https://www.mediasetinfinity.es/directo/boing/ best
streamlink https://www.mediasetinfinity.es/directo/telecinco/ best
streamlink https://www.mediasetinfinity.es/directo/cuatro/ best
streamlink https://www.mediasetinfinity.es/directo/divinity/ best
streamlink https://www.mediasetinfinity.es/directo/fdf/ best
streamlink https://www.mediasetinfinity.es/directo/mitele-comedia/ best
streamlink https://www.mediasetinfinity.es/directo/mitele-viajes/ best
streamlink https://www.mediasetinfinity.es/directo/mitele-top-series/ best
streamlink https://www.mediasetinfinity.es/directo/mitele-en-la-calle/ best

# List the available qualities
streamlink https://www.mediasetinfinity.es/directo/bemad/

# Using a custom plugin folder
streamlink --plugin-dirs ./plugins https://www.cuatro.com/en-directo/ best

# Save to a file
streamlink https://www.telecinco.es/endirecto/ best -o telecinco.ts

# Debug output (useful to report problems)
streamlink --loglevel debug https://www.mediasetinfinity.es/directo/bemad/ best
```

## How it works

The plugin picks one of two routes from the URL.

### telecinco.es and cuatro.com

It reproduces what the website player does:

1. `GET https://caronte.mediaset.es/delivery/channel/mmc/<channel>/multisite/` returns a `bbx` value and the list of streams.
2. `GET https://mab.mediaset.es/1.0.0/get?oid=jero&eid=/api/jero/v3/gbx/multisite/<channel>` returns a `gbx` value.
3. `POST https://cerbero.mediaset.es/` with `{"bbx": ..., "gbx": ...}` returns a signed token for each stream.
4. The token is appended to the stream's `.m3u8` URL, and the playlist is loaded with the `Origin` and `Referer` headers of the channel's website.

Source selection: only HLS entries without DRM and without the alternate-audio feed are kept. Streams without ad insertion (`linear`) go first, then `ssai`, then `csai`. Within each group, the CDN with the lowest `pri` number goes first. If one source fails, the next one is tried.

### mediasetinfinity.es

1. `GET .../esp/static/nownext/v3.0/nownext.json` is the site's public station list. The plugin matches the URL slug to each station's `videoPageUrl` to find the channel code (for example `bemad` is `BM`). A built-in table is used if the list can't be loaded.
2. An anonymous login (`.../esp/idm/v3.0/anonymous/login`) returns a session id and a `beToken`, which is sent as an `Authorization: Bearer` header.
3. `.../esp/playback/v3.0/check` returns the Google DAI asset key of the channel.
4. A request to the DAI service (`pubads.g.doubleclick.net/ssai/event/<assetKey>/streams`) returns the ad-stitched stream URL. The plugin does **not** play that stream. It only reads the signed `hdnea` token and the origin path from the response.
5. The plugin then loads the origin's own playlist (for example `.../main.isml/main.m3u8`), which has no ad insertion. The token is sent as a query parameter on every request (master playlist, variant playlists and segments).

Audio-only variants (named by bitrate, such as `150k`) are hidden so they are never picked as `worst`.

## Troubleshooting

To report a problem, run the same command with `--loglevel debug` and include the output.

## Contact

Send suggestions and feedback to fossideasdev@gmail.com
