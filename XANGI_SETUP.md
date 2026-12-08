# セットアップ（xangi 向け）

## 前提

- Spotify Premium（2026-02 以降、Development Mode のアプリは所有者の Premium が必須）
- 認可は OAuth Authorization Code + PKCE。Client Secret は使わない
- 動作確認した xangi: 2026-11-29 時点の `local/patches`

## 1. Spotify アプリを登録する（本人）

1. <https://developer.spotify.com/dashboard> で「Create app」
2. Redirect URI に `http://127.0.0.1:8888/callback` を登録（Spotify は `localhost` 表記を拒否し、loopback の http だけ許可する）
3. 「Which API/SDKs」で **Web API** を選ぶ
4. 作成後の Settings から **Client ID** を控える

Development Mode のアプリを使えるのは、所有者を含めて最大 5 ユーザーです。

## 2. client_id を設定する

`<workspace>/.xangi-spotify/config.json`（0600）に書きます。

```json
{"client_id": "<Client ID>"}
```

別の Redirect URI を登録した場合は `"redirect_uri"` も書きます。環境変数 `SPOTIFY_CLIENT_ID` があればそちらを優先します。

## 3. 拡張の登録と認可

```sh
xangi extension link ./xangi-extension.json
xangi extension start xangi-spotify
xangi tool extension_request --id xangi-spotify --capability spotify.control --path /auth/start --method POST --body-json '{}'
```

1. 返った `authorize_url` を本人がブラウザで開き、同意する
2. `http://127.0.0.1:8888/callback?code=...` へ移動して「接続できません」と表示されるのが正常。**アドレスバーのURL全体**をコピーする
3. そのURLを渡す

```sh
xangi tool extension_request --id xangi-spotify --capability spotify.control --path /auth/complete --method POST --body-json '{"redirect_url":"<貼られたURL>"}'
```

`xangi extension doctor xangi-spotify` の health で `ready: true`、`authorized: true` を確認します。

## 4. 操作スキルの導入

xangi の会話から自然言語で操作したい場合は、同梱の [skills/xs-xangi-spotify/SKILL.md](skills/xs-xangi-spotify/SKILL.md) を、会話が使うワークスペースの `skills/xs-xangi-spotify/SKILL.md` へコピーしてください。同名スキルが既にある場合は、上書き前に内容を比較します。

## 5. 動作確認

```sh
xangi tool extension_request --id xangi-spotify --capability spotify.control --path /devices
xangi tool extension_request --id xangi-spotify --capability spotify.control --path /search --query-json '{"q":"青春の影 TULIP","limit":"3"}'
```

## データと保存先

- `<workspace>/.xangi-spotify/`（ディレクトリ 0700、ファイル 0600）。workspace の git 管理から除外する
  - `config.json`: client_id と redirect_uri
  - `token.json`: アクセス/リフレッシュトークン。消すと再認可が必要
  - `pending_auth.json`: 認可途中の PKCE 情報。認可完了で消える
- 拡張を更新・unlink しても上記は残る。連携を解除する場合は <https://www.spotify.com/account/apps/> でアクセスを取り消す

## 制限

- 検索の `limit` は最大 10（Development Mode の制限）
- 429（レート制限）は自動再試行しない。`Retry-After` の秒数を返す
