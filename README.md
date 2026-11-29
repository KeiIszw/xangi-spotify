# xangi-spotify

[English](README.en.md)

xangi から Spotify を検索・操作する Managed Extension です。Spotify Web API を使い、Python 標準ライブラリだけで動きます。

## できること

- 曲・アルバム・アーティスト・プレイリストの検索
- 再生・一時停止・次/前の曲・音量・キュー追加・再生デバイスの切り替え（Spotify Premium が必要）
- 再生状態・デバイス一覧・最近再生した曲の確認

再生操作は「どのデバイスで鳴らすか」を指示するだけです。iPhone や Mac などで Spotify アプリが開いていないと `NO_ACTIVE_DEVICE` になります。

## クイックスタート

詳細は [XANGI_SETUP.md](XANGI_SETUP.md) を参照してください。

```sh
xangi extension link ./xangi-extension.json
xangi extension start xangi-spotify
xangi tool extension_request --id xangi-spotify --capability spotify.control --path /search --query-json '{"q":"Bohemian Rhapsody"}'
```

## API

`server/runtime.py` の冒頭に一覧があります。すべて `xangi tool extension_request --capability spotify.control` から呼びます。

## ライセンス

MIT
