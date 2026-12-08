# xangi-spotify

[日本語](README.md)

A xangi Managed Extension for searching Spotify and controlling playback through the Spotify Web API. It uses only the Python standard library.

## Features

- Search tracks, albums, artists, and playlists
- Play, pause, skip, set volume, toggle shuffle, set repeat, seek, add to queue, and transfer playback (requires Spotify Premium)
- Read playback state, available devices, and recently played tracks
- List, create, and inspect playlists, and add or remove tracks/episodes (no active playback device required)
- Read saved tracks, save or remove library items, and read top tracks/artists (no active playback device required; re-authorization is needed when upgrading from older tokens)

Playback commands only tell Spotify where to play. Due to Spotify Web API limitations, the API alone cannot wake up a sleeping or closed Spotify app on a device (returning `NO_ACTIVE_DEVICE` or `Device not found`).

## Device Limitations & Practical Usage

- **iPhone (iOS)**: iOS suspends background apps, so you cannot start the first track on a sleeping iPhone from the API alone. It works best while connected to CarPlay, while already playing via earphones (changing tracks, pausing, skipping, queueing), or right after opening the Spotify app.
- **Android**: Excluding Spotify from battery optimization helps keep it alive in the background. To wake and start playback from sleep, combine this extension with an automation app (such as Tasker or MacroDroid) or `adb` (launching a `spotify:` URI).
- **Mac / PC**: Keeping the desktop Spotify app running makes it readily controllable.
- **Alexa (Echo) devices**: Even when listed in `/devices`, inactive Echo devices may return `Device not found`. Wake the device once (e.g., ask Alexa to play Spotify) before sending playback commands.

## Quickstart

See [XANGI_SETUP.md](XANGI_SETUP.md) for details (Japanese).

```sh
xangi extension link ./xangi-extension.json
xangi extension start xangi-spotify
xangi tool extension_request --id xangi-spotify --capability spotify.control --path /search --query-json '{"q":"Bohemian Rhapsody"}'
```

## Usage Examples

Call every endpoint via `xangi tool extension_request --id xangi-spotify --capability spotify.control` (`$S` below):

```sh
# Devices, playback, shuffle, repeat, and seek
$S --path /devices
$S --path /play --method POST --body-json '{"uris":["spotify:track:<22-char-id>"]}'
$S --path /shuffle --method POST --body-json '{"state":true}'
$S --path /repeat --method POST --body-json '{"state":"context"}'
$S --path /seek --method POST --body-json '{"position_ms":30000}'

# Playlists: list, create, add/remove items (no active device required)
$S --path /playlists --query-json '{"limit":"20"}'
$S --path /playlists --method POST --body-json '{"name":"Focus","description":"Work mix","public":false}'
$S --path /playlists/items --method POST --body-json '{"playlist_id":"<id-or-uri>","uris":["spotify:track:<22-char-id>"]}'
$S --path /playlists/items/remove --method POST --body-json '{"playlist_id":"<id-or-uri>","uris":["spotify:track:<22-char-id>"]}'

# Library and top tracks/artists (no active device required)
$S --path /library/tracks --query-json '{"limit":"20"}'
$S --path /library/save --method POST --body-json '{"uris":["spotify:track:<22-char-id>"]}'
$S --path /library/remove --method POST --body-json '{"uris":["spotify:track:<22-char-id>"]}'
$S --path /top --query-json '{"type":"tracks","time_range":"short_term","limit":"10"}'
```

If you authorized an earlier version, run `/auth/start` and `/auth/complete` again to grant the playlist, library, and top-item scopes.

## API

The endpoint list is at the top of `server/runtime.py`. Call every endpoint through `xangi tool extension_request --capability spotify.control`.

## License

MIT
