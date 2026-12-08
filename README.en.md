[日本語](README.md) | English

# xangi-spotify

A [xangi](https://github.com/karaage0703/xangi) extension for searching Spotify, controlling playback, and managing playlists and your library through the Spotify Web API. It uses only the Python standard library.

## Features

- Search tracks, albums, artists, and playlists
- Play, pause, skip, set volume, toggle shuffle, set repeat, seek, add to queue, and transfer playback
- Read playback state, available devices, and recently played tracks
- List, create, and inspect playlists, and add or remove tracks/episodes
- Read saved tracks, save or remove library items, and read top tracks/artists

A **Spotify Premium** account is required.

## Setup

Requires Python 3, xangi, and a Spotify Premium account. Clone the repository, then link and start the extension:

```bash
xangi extension link ./xangi-extension.json
xangi extension start xangi-spotify
xangi extension doctor xangi-spotify
```

See [XANGI_SETUP.md](XANGI_SETUP.md) (Japanese) for Spotify app registration and OAuth authorization steps.

## Usage

To use this extension from your AI agent, copy the bundled [`xs-xangi-spotify` skill](skills/xs-xangi-spotify/SKILL.md) to `skills/xs-xangi-spotify/SKILL.md` in your workspace.

Once added, you can ask xangi in natural language:

- **Search & playback**: play a track, check what is playing, adjust volume, toggle shuffle/repeat, or switch devices
- **Playlists & library**: list or create playlists, add/remove tracks, save items to your library, or inspect your top tracks/artists

### Device Limitations & Practical Usage

Playback commands work through the Spotify Web API and cannot wake a closed or sleeping Spotify app by themselves.

- **iPhone (iOS)**: iOS suspends background apps, so the API alone cannot start the first track on a sleeping iPhone. It works best while connected to CarPlay, while already playing via earphones (changing tracks, pausing, skipping, queueing), or right after opening the Spotify app.
- **Android**: Excluding Spotify from battery optimization helps keep it alive in the background. To wake and start playback from sleep, combine this extension with an automation app (such as Tasker or MacroDroid) or `adb` (launching a `spotify:` URI).
- **Mac / PC**: Keeping the desktop Spotify app running makes it readily controllable.
- **Alexa (Echo) devices**: Even when listed in `/devices`, inactive Echo devices may return `Device not found`. Wake the device once (e.g., ask Alexa to play Spotify) before sending playback commands.

## Documentation

- [Setup Guide (Japanese)](XANGI_SETUP.md) - Spotify app setup, OAuth authorization, and skill installation
- [Bundled Skill (`xs-xangi-spotify`)](skills/xs-xangi-spotify/SKILL.md) - Agent workflow and endpoint guide
- [API Reference (`server/runtime.py`)](server/runtime.py) - Full list of endpoints called via `extension_request`

## License

[MIT](LICENSE)
