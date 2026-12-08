# xangi-spotify

[English](README.en.md)

xangi から Spotify を検索・操作する Managed Extension です。Spotify Web API を使い、Python 標準ライブラリだけで動きます。

## できること

- 曲・アルバム・アーティスト・プレイリストの検索
- 再生・一時停止・次/前の曲・音量・シャッフル・リピート・シーク・キュー追加・再生デバイスの切り替え（Spotify Premium が必要）
- 再生状態・デバイス一覧・最近再生した曲の確認
- プレイリストの一覧取得・作成・曲一覧取得・曲の追加と削除（再生デバイス不要）
- お気に入り曲一覧の取得、ライブラリへの保存・削除、よく聴く曲・アーティストの取得（再生デバイス不要、既存トークンは再認可が必要）

再生操作は「どのデバイスで鳴らすか」を指示するだけです。Spotify Web API の仕様上、アプリが起動していない・スリープしている端末を API 単体で起こすことはできません（`NO_ACTIVE_DEVICE` や `Device not found` になります）。

## デバイス別の制約と使い方

- **iPhone（iOS）**: バックグラウンドのアプリが停止されるため、スリープ状態から最初の1曲目を起こすことはできません。CarPlay 接続中、イヤホン等で既に Spotify を再生中（曲変更・一時停止・スキップ・キュー追加など）、またはアプリを開いた直後の操作に向いています。
- **Android**: バッテリー最適化から除外するとバックグラウンドを維持しやすくなります。スリープ状態から起動して再生したい場合は、Tasker / MacroDroid 等の自動化アプリや `adb`（`spotify:` URI 起動）と組み合わせることで対応できます。
- **Mac / PC**: デスクトップ版 Spotify を起動しておけばそのまま操作できます。
- **Alexa（Echo）端末**: デバイス一覧に表示されても、最近 Spotify を使っておらず非アクティブだと `Device not found` になることがあります。「アレクサ、Spotifyをかけて」等で一度起こしてから操作してください。

## クイックスタート

詳細は [XANGI_SETUP.md](XANGI_SETUP.md) を参照してください。

```sh
xangi extension link ./xangi-extension.json
xangi extension start xangi-spotify
xangi tool extension_request --id xangi-spotify --capability spotify.control --path /search --query-json '{"q":"Bohemian Rhapsody"}'
```

## 使い方例

すべて `xangi tool extension_request --id xangi-spotify --capability spotify.control`（以下 `$S`）経由で呼びます。

```sh
# 再生デバイスの確認・再生・シャッフル・リピート・シーク
$S --path /devices
$S --path /play --method POST --body-json '{"uris":["spotify:track:<22文字のID>"]}'
$S --path /shuffle --method POST --body-json '{"state":true}'
$S --path /repeat --method POST --body-json '{"state":"context"}'
$S --path /seek --method POST --body-json '{"position_ms":30000}'

# プレイリストの一覧・作成・曲の追加/削除（再生デバイス不要）
$S --path /playlists --query-json '{"limit":"20"}'
$S --path /playlists --method POST --body-json '{"name":"作業用","description":"集中用","public":false}'
$S --path /playlists/items --method POST --body-json '{"playlist_id":"<IDまたはURI>","uris":["spotify:track:<22文字のID>"]}'
$S --path /playlists/items/remove --method POST --body-json '{"playlist_id":"<IDまたはURI>","uris":["spotify:track:<22文字のID>"]}'

# お気に入り・ライブラリ・よく聴く曲/アーティスト（再生デバイス不要）
$S --path /library/tracks --query-json '{"limit":"20"}'
$S --path /library/save --method POST --body-json '{"uris":["spotify:track:<22文字のID>"]}'
$S --path /library/remove --method POST --body-json '{"uris":["spotify:track:<22文字のID>"]}'
$S --path /top --query-json '{"type":"tracks","time_range":"short_term","limit":"10"}'
```

旧バージョンで認可済みの場合、プレイリスト・ライブラリ・トップ項目を使う前に `/auth/start` → `/auth/complete` で再認可してください。

## API

`server/runtime.py` の冒頭に一覧があります。すべて `xangi tool extension_request --capability spotify.control` から呼びます。

## ライセンス

MIT
