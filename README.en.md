# xangi-spotify

[日本語](README.md)

A xangi Managed Extension for searching Spotify and controlling playback through the Spotify Web API. It uses only the Python standard library.

## Features

- Search tracks, albums, artists, and playlists
- Play, pause, skip, set volume, add to queue, and transfer playback (requires Spotify Premium)
- Read playback state, available devices, and recently played tracks

Playback commands only tell Spotify where to play. A Spotify app must be open on some device, such as an iPhone or Mac, or Spotify returns `NO_ACTIVE_DEVICE`.

## Quickstart

See [XANGI_SETUP.md](XANGI_SETUP.md) for details (Japanese).

```sh
xangi extension link ./xangi-extension.json
xangi extension start xangi-spotify
xangi tool extension_request --id xangi-spotify --capability spotify.control --path /search --query-json '{"q":"Bohemian Rhapsody"}'
```

## API

The endpoint list is at the top of `server/runtime.py`. Call every endpoint through `xangi tool extension_request --capability spotify.control`.

## License

MIT
