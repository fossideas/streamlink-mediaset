# Streamlink plugin: Mediaset Spain (Telecinco and Cuatro)

A [Streamlink](https://streamlink.github.io/) plugin to watch the live streams of two Mediaset España channels from the command line or any player:

| Channel   | URL                                  |
|-----------|--------------------------------------|
| Telecinco | https://www.telecinco.es/endirecto/  |
| Cuatro    | https://www.cuatro.com/en-directo/   |

The variants `en-directo` (Telecinco) and `endirecto` (Cuatro), and URLs without `www`, are also accepted.

> **Region:** Spain. The streams are geo-restricted, so you will probably need a Spanish IP address.

## Installation

1. Find or create your Streamlink user plugins folder:

   | System  | Path                                       |
   |---------|--------------------------------------------|
   | Linux   | `~/.config/streamlink/plugins/`            |
   | macOS   | `~/Library/Application Support/streamlink/plugins/` |
   | Windows | `%APPDATA%\streamlink\plugins\`            |

2. Copy `mediaset.py` into that folder.

Alternatively, keep the file anywhere and point Streamlink to its folder with `--plugin-dirs`.

## Usage

```bash
# Best quality
streamlink https://www.telecinco.es/endirecto/ best
streamlink https://www.cuatro.com/en-directo/ best

# List available qualities
streamlink https://www.telecinco.es/endirecto/

# Using a custom plugin folder
streamlink --plugin-dirs ./plugins https://www.cuatro.com/en-directo/ best

# Save to a file
streamlink https://www.telecinco.es/endirecto/ best -o telecinco.ts

# Debug output (useful to report problems)
streamlink --loglevel debug https://www.telecinco.es/endirecto/ best
```

## How it works

The plugin reproduces what the website player does:

1. `GET https://caronte.mediaset.es/delivery/channel/mmc/<channel>/multisite/` returns a `bbx` value and a list of available streams (`dls`).
2. `GET https://mab.mediaset.es/1.0.0/get?oid=jero&eid=/api/jero/v3/gbx/multisite/<channel>` returns a `gbx` value.
3. `POST https://cerbero.mediaset.es/` with `{"bbx": ..., "gbx": ...}` returns a signed token for each stream (`lid`).
4. The token is appended to the stream's `.m3u8` URL and the HLS playlist is loaded with the `Origin` and `Referer` headers of the channel's website.

### Source selection

Entries from the delivery list are filtered and sorted as follows:

- Only HLS entries are kept.
- Streams without ad insertion (`linear`) go first, then `ssai`, then `csai`.
- Within each group, the CDN with the highest priority (lowest `pri` number) goes first.
- Audio-only variants (named by bitrate, such as `150k`) are hidden so they are never picked as `worst`.
- The first source that loads correctly is used; if one fails, the plugin falls back to the next one.

## Contact

Send suggestions and feedback to fossideasdev@gmail.com
