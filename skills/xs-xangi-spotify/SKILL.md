---
name: xs-xangi-spotify
description: xangi-spotify拡張でSpotifyの検索・再生制御・プレイリスト作成/編集・お気に入り管理・よく聴く曲/アーティストの取得を行う。「Spotifyで○○かけて」「今何流れてる」「プレイリスト作って」「よく聴く曲を教えて」で使用。
---

# xangi-spotify

導入済みの `xangi-spotify` 拡張を操作するスキル（API一覧は拡張側の `server/runtime.py` 冒頭、セットアップは `XANGI_SETUP.md`）。

CLI は会話の system context で指定された対象インスタンスの絶対パスを使う。以下の `S` は次の前置きを表す（パスは環境に合わせて置換する）。

```bash
"/absolute/path/to/xangi/bin/xangi" tool extension_request --id xangi-spotify --capability spotify.control
```

## Step 1: 状態確認

`S --path /health` で `ready` を確認する。`clientIdConfigured=false` や `authorized=false` なら `XANGI_SETUP.md` の手順を案内する。認可URLの発行（`/auth/start`）は本人が依頼したときだけ行い、貼られたリダイレクトURLは `/auth/complete` に渡すだけで、ログや記録に残さない。

## Step 2: 検索して URI を決める

`S --path /search --query-json '{"q":"曲名 アーティスト","type":"track","limit":"5"}'`（`limit` 最大10、`type` は `track` / `album` / `artist` / `playlist`）。
候補が曖昧なら上位を示して確認する。明らかに一致すれば確認なしで進めてよい。

## Step 3: 操作

- **再生制御**（Spotify Premium が必要）:
  - 再生: `S --path /play --method POST --body-json '{"uris":["spotify:track:..."]}'`（アルバム・プレイリストは `context_uri`、本文 `{}` で再開）
  - 一時停止・曲送り・音量・シャッフル・リピート・シーク・キュー:
    - `/pause` `/next` `/previous`（POST `{}`）
    - `/volume` `{"percent":30}`
    - `/shuffle` `{"state":true}`
    - `/repeat` `{"state":"track"|"context"|"off"}`
    - `/seek` `{"position_ms":30000}`
    - `/queue` `{"uri":"spotify:track:..."}`
  - デバイス一覧・切替: `GET /devices`、`POST /transfer` `{"device_id":"...","play":true}`
  - 再生状態・履歴: `GET /player`、`GET /recent`
- **プレイリスト**:
  - 一覧: `S --path /playlists --query-json '{"limit":"20","offset":"0"}'`
  - 作成: `S --path /playlists --method POST --body-json '{"name":"名前","description":"説明","public":false}'`（既定 `public:false`）
  - 曲一覧: `S --path /playlists/items --query-json '{"playlist_id":"<IDまたはURI>","limit":"50"}'`
  - 曲追加: `S --path /playlists/items --method POST --body-json '{"playlist_id":"...","uris":["spotify:track:..."]}'`（`position` 省略で末尾、1回最大100件）
  - 曲削除: `S --path /playlists/items/remove --method POST --body-json '{"playlist_id":"...","uris":["spotify:track:..."]}'`
- **ライブラリ・トップ項目**:
  - お気に入り曲一覧: `S --path /library/tracks --query-json '{"limit":"20","offset":"0"}'`
  - ライブラリ保存/削除: `S --path /library/save` / `/library/remove`（POST `{"uris":["spotify:track:..."]}`、1回最大40件）
  - よく聴く曲/アーティスト: `S --path /top --query-json '{"type":"tracks","time_range":"medium_term","limit":"20"}'`（`type`: `tracks|artists`、`time_range`: `short_term|medium_term|long_term`）

## Step 4: 結果確認と失敗時

- 再生操作後は `S --path /player` で曲名・`is_playing`・デバイスを確かめて報告する（`ok:true` は Spotify が受け付けただけ）。
- `NO_ACTIVE_DEVICE`: `/devices` が空なら、iPhone / Mac 等で Spotify アプリを開くよう伝える。デバイスがあるのに非アクティブなら、指定または優先デバイスの `device_id` を `/play` の本文に入れて再試行する。
- Alexa（Echo）端末は一覧に出ても非アクティブだと `Device not found`（404）になることがある。「アレクサ、Spotifyをかけて」等で一度起こしてから操作する。
- 403（スコープ不足）が出た場合は、本人の依頼を確認して `/auth/start` で再認可する。
- `PREMIUM_REQUIRED`、429 は理由をそのまま伝え、連続再試行しない。
- 409（未認可・未設定）は Step 1 へ。
