日本語 | [English](README.en.md)

# xangi-spotify

[xangi](https://github.com/karaage0703/xangi) から Spotify の検索・再生操作・プレイリスト管理を行う extension です。Spotify Web API を使い、Python 標準ライブラリだけで動きます。

## 主な機能

- 曲・アルバム・アーティスト・プレイリストの検索
- 再生・一時停止・曲送り・音量・シャッフル・リピート・シーク・キュー追加・再生デバイスの切り替え
- 再生状態・デバイス一覧・最近再生した曲の確認
- プレイリストの一覧取得・作成・曲の追加と削除
- お気に入り曲一覧の取得、ライブラリへの保存・削除、よく聴く曲・アーティストの取得

利用には **Spotify Premium** が必要です。

## セットアップ

Python 3、xangi、Spotify Premium アカウントが必要です。リポジトリを取得し、次のコマンドで登録・起動します。

```bash
xangi extension link ./xangi-extension.json
xangi extension start xangi-spotify
xangi extension doctor xangi-spotify
```

Spotify アプリの作成と OAuth 認可の詳しい手順は [XANGI_SETUP.md](XANGI_SETUP.md) を参照してください。

## 使い方

AI エージェントから利用する場合は、同梱の [`xs-xangi-spotify` スキル](skills/xs-xangi-spotify/SKILL.md) をワークスペースの `skills/xs-xangi-spotify/SKILL.md` へ追加してください。

追加後はチャットから自然な言葉で依頼できます。

- **検索・再生操作**: 「Spotify で○○をかけて」「今流れている曲を教えて」「音量を下げて」「シャッフルをオンにして」
- **プレイリスト・ライブラリ**: 「最近よく聴く曲でプレイリストを作って」「この曲をお気に入りに追加して」「自分のプレイリスト一覧を見せて」

### デバイス別の制約と実用上のポイント

再生操作は Spotify Web API 経由で対象デバイスへ指示を送る仕組みのため、アプリが起動していない・スリープしている端末を API 単体で起こすことはできません。

- **iPhone（iOS）**: バックグラウンドのアプリが停止されるため、スリープ状態から最初の1曲目を起こすことはできません。CarPlay 接続中、イヤホン等で既に再生中（曲変更・一時停止・スキップ・キュー追加など）、またはアプリを開いた直後の操作に向いています。
- **Android**: バッテリー最適化から除外するとバックグラウンドを維持しやすくなります。スリープ状態から起動して再生したい場合は、Tasker / MacroDroid 等の自動化アプリや `adb`（`spotify:` URI 起動）と組み合わせることで対応できます。
- **Mac / PC**: デスクトップ版 Spotify を起動しておけばそのまま操作できます。
- **Alexa（Echo）端末**: デバイス一覧に表示されても非アクティブだと `Device not found` になることがあります。「アレクサ、Spotifyをかけて」等で一度起こしてから操作してください。

## ドキュメント

- [セットアップガイド](XANGI_SETUP.md) - Spotify アプリ登録、認可、スキル導入の手順
- [同梱スキル (`xs-xangi-spotify`)](skills/xs-xangi-spotify/SKILL.md) - AI エージェント向けの操作手順
- [API 一覧 (`server/runtime.py`)](server/runtime.py) - `extension_request` から呼び出せるエンドポイント一覧

## License

[MIT](LICENSE)
