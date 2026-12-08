#!/usr/bin/env python3
"""xangi Managed Extension「xangi-spotify」のランタイム。

xangi 本体が `scripts/xangi-extension serve --workspace <path>` で起動する。
127.0.0.1 の空きポートで HTTP を待ち受け、ready JSON を stdout に 1 行出す。
AI は xangi の CLI から呼ぶ（認証 token は CLI が付けるので会話に出ない）:

    xangi tool extension_request --id xangi-spotify --capability spotify.control \\
        --path /search --query-json '{"q":"青春の影 TULIP"}'

API（すべて JSON。POST の本文は JSON object）:
    GET  /health                      設定・認可の有無（Spotify へは通信しない）
    POST /auth/start                  -> {"authorize_url": "..."}  本人がブラウザで開く
    POST /auth/complete {redirect_url} -> 認可状態  リダイレクト先URLを貼ってもらう
    GET  /player                      現在の再生状態
    GET  /devices                     操作可能なデバイス
    GET  /search?q=&type=track&limit=5
    GET  /recent?limit=10
    GET  /library/tracks?limit=20&offset=0
    POST /library/save             {uris}
    POST /library/remove           {uris}
    GET  /top?type=tracks&time_range=medium_term&limit=20&offset=0
    GET  /playlists?limit=20&offset=0
    GET  /playlists/items?playlist_id=&limit=50&offset=0
    POST /playlists                {name, description?, public?}
    POST /playlists/items          {playlist_id, uris, position?}
    POST /playlists/items/remove   {playlist_id, uris, snapshot_id?}
    POST /play     {uris? | context_uri?, offset_position?, device_id?}
    POST /pause | /next | /previous   {device_id?}
    POST /volume   {percent, device_id?}
    POST /shuffle  {state, device_id?}
    POST /repeat   {state, device_id?}
    POST /seek     {position_ms, device_id?}
    POST /queue    {uri, device_id?}
    POST /transfer {device_id, play?}

状態は <workspace>/.xangi-spotify/ に保存する（詳細は spotify_client.py）。
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import signal
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spotify_client import SpotifyClient, SpotifyError  # noqa: E402

EXTENSION_ID = "xangi-spotify"
VERSION = "0.2.1"
STATE_DIR_NAME = ".xangi-spotify"
# JSON 本文の上限。最大の本文は数十曲の URI 程度なので 64KiB で十分。
JSON_BODY_MAX_BYTES = 64 * 1024


def health(client: SpotifyClient) -> dict[str, Any]:
    """status/doctor 向けの health。

    health は頻繁に呼ばれるため Spotify への通信はしない。認可済みかどうかだけで ready を判定し、
    トークンの実際の有効性は最初の API 操作で確かめる。
    """
    status = client.status()
    ready = status["clientIdConfigured"] and status["authorized"]
    if not status["clientIdConfigured"]:
        detail = "client_id が未設定です（XANGI_SETUP.md の手順1）"
    elif not status["authorized"]:
        detail = "Spotify の認可が未完了です（XANGI_SETUP.md の手順3）"
    else:
        detail = "ready"
    # ready=false でもプロセスは動作中なので ok は true にする（認可 API を呼べる状態のため）。
    return {"ok": True, "ready": ready, "version": VERSION, "detail": detail, **status}


def _single(query: dict[str, list[str]], key: str, default: str = "") -> str:
    """parse_qs の結果から 1 つ目の値を取る。"""
    return query.get(key, [default])[0]


def route(client: SpotifyClient, method: str, path: str, query: dict[str, list[str]], data: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """認証済みの要求を処理し、(HTTP status, JSON 応答) を返す。

    Args:
        client: workspace の Spotify 接続。
        method: "GET" または "POST"。
        path: 例 "/search"。
        query: parse_qs 済みクエリ。
        data: POST 本文の JSON object（GET では空 dict）。
    """
    device_id = data.get("device_id")
    try:
        if method == "GET":
            if path == "/health":
                return 200, health(client)
            if path == "/player":
                return 200, client.player()
            if path == "/devices":
                return 200, {"devices": client.devices()}
            if path == "/search":
                limit = _single(query, "limit", "5")
                if not limit.isdigit():
                    raise SpotifyError("limit は整数です")
                return 200, client.search(_single(query, "q"), _single(query, "type", "track"), int(limit))
            if path == "/recent":
                limit = _single(query, "limit", "10")
                if not limit.isdigit():
                    raise SpotifyError("limit は整数です")
                return 200, {"items": client.recent(int(limit))}
            if path == "/library/tracks":
                limit = _single(query, "limit", "20")
                offset = _single(query, "offset", "0")
                if not limit.isdigit() or not offset.isdigit():
                    raise SpotifyError("limit と offset は 0 以上の整数です")
                return 200, client.library_tracks(int(limit), int(offset))
            if path == "/top":
                limit = _single(query, "limit", "20")
                offset = _single(query, "offset", "0")
                if not limit.isdigit() or not offset.isdigit():
                    raise SpotifyError("limit と offset は 0 以上の整数です")
                return 200, client.top_items(
                    _single(query, "type", "tracks"),
                    _single(query, "time_range", "medium_term"),
                    int(limit),
                    int(offset),
                )
            if path == "/playlists":
                limit = _single(query, "limit", "20")
                offset = _single(query, "offset", "0")
                if not limit.isdigit() or not offset.isdigit():
                    raise SpotifyError("limit と offset は 0 以上の整数です")
                return 200, client.playlists(int(limit), int(offset))
            if path == "/playlists/items":
                limit = _single(query, "limit", "50")
                offset = _single(query, "offset", "0")
                if not limit.isdigit() or not offset.isdigit():
                    raise SpotifyError("limit と offset は 0 以上の整数です")
                return 200, client.playlist_items(_single(query, "playlist_id"), int(limit), int(offset))
        if method == "POST":
            if path == "/playlists":
                return 200, client.create_playlist(
                    str(data.get("name", "")),
                    description=str(data.get("description", "")),
                    public=bool(data.get("public", False)),
                )
            if path == "/playlists/items":
                position = data.get("position")
                return 200, client.add_playlist_items(
                    data.get("playlist_id"),  # type: ignore[arg-type]
                    data.get("uris"),  # type: ignore[arg-type]
                    position=int(position) if position is not None else None,
                )
            if path == "/playlists/items/remove":
                snapshot_id = data.get("snapshot_id")
                return 200, client.remove_playlist_items(
                    data.get("playlist_id"),  # type: ignore[arg-type]
                    data.get("uris"),  # type: ignore[arg-type]
                    snapshot_id=str(snapshot_id) if snapshot_id else None,
                )
            if path == "/auth/start":
                return 200, {"authorize_url": client.start_auth(), "redirect_uri": client.config()["redirect_uri"]}
            if path == "/auth/complete":
                return 200, client.complete_auth(str(data.get("redirect_url", "")))
            if path == "/play":
                uris = data.get("uris")
                if uris is not None and not isinstance(uris, list):
                    raise SpotifyError("uris は配列です")
                offset = data.get("offset_position")
                client.play(
                    uris=uris,
                    context_uri=data.get("context_uri"),
                    offset_position=int(offset) if offset is not None else None,
                    device_id=device_id,
                )
                return 200, {"ok": True}
            if path in {"/pause", "/next", "/previous"}:
                client.simple_command(path[1:], device_id)
                return 200, {"ok": True}
            if path == "/volume":
                client.set_volume(data.get("percent"), device_id)
                return 200, {"ok": True}
            if path == "/shuffle":
                client.set_shuffle(data.get("state"), device_id)
                return 200, {"ok": True}
            if path == "/repeat":
                client.set_repeat(data.get("state"), device_id)
                return 200, {"ok": True}
            if path == "/seek":
                client.seek(data.get("position_ms"), device_id)
                return 200, {"ok": True}
            if path == "/library/save":
                return 200, client.save_library(data.get("uris"))  # type: ignore[arg-type]
            if path == "/library/remove":
                return 200, client.remove_library(data.get("uris"))  # type: ignore[arg-type]
            if path == "/queue":
                client.add_queue(str(data.get("uri", "")), device_id)
                return 200, {"ok": True}
            if path == "/transfer":
                client.transfer(str(device_id or ""), bool(data.get("play", False)))
                return 200, {"ok": True}
        return 404, {"error": "not found"}
    except SpotifyError as error:
        payload: dict[str, Any] = {"error": str(error)}
        if error.reason:
            payload["reason"] = error.reason
        return error.status, payload
    except (TypeError, ValueError) as error:
        return 400, {"error": f"入力が不正です: {error}"}


def make_handler(runtime_token: str, client: SpotifyClient):
    """runtime token を検証して route() へ渡す HTTP ハンドラクラスを作る。"""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: object) -> None:
            # 既定のアクセスログはクエリ（検索語）まで stderr に残すので出さない。
            return

        def do_GET(self) -> None:  # noqa: N802
            self._handle()

        def do_POST(self) -> None:  # noqa: N802
            self._handle()

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _handle(self) -> None:
            # 1. xangi からの転送であることを runtime token で確認する。
            if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), f"Bearer {runtime_token}".encode()):
                self._send_json(401, {"error": "unauthorized"})
                return
            parsed = urllib.parse.urlsplit(self.path)
            # 2. POST 本文を JSON object として読む。
            data: dict[str, Any] = {}
            if self.command == "POST":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(400, {"error": "bad content-length"})
                    return
                if length < 0 or length > JSON_BODY_MAX_BYTES:
                    self._send_json(413, {"error": "body too large"})
                    return
                try:
                    parsed_body = json.loads((self.rfile.read(length) if length else b"{}").decode("utf-8") or "{}")
                except ValueError:
                    self._send_json(400, {"error": "JSON が不正です"})
                    return
                if not isinstance(parsed_body, dict):
                    self._send_json(400, {"error": "JSON object が必要です"})
                    return
                data = parsed_body
            # 3. 処理する。5xx だけ原因調査用に stderr へ残す（検索語やトークンは含めない）。
            status, payload = route(client, self.command, parsed.path, urllib.parse.parse_qs(parsed.query), data)
            if status >= 500:
                print(f"[{EXTENSION_ID}] {self.command} {parsed.path} -> {status}: {payload.get('error')}", file=sys.stderr, flush=True)
            self._send_json(status, payload)

    return Handler


def serve(workspace: Path) -> None:
    """xangi Managed Extension として待ち受け、ready JSON を出して終了要求まで動く。"""
    runtime_token = os.environ.get("XANGI_EXTENSION_AUTH_TOKEN", "").strip()
    if not runtime_token:
        raise RuntimeError("XANGI_EXTENSION_AUTH_TOKEN is required")
    client = SpotifyClient(workspace.resolve() / STATE_DIR_NAME)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runtime_token, client))
    stopped = threading.Event()

    def shutdown() -> None:
        if stopped.is_set():
            return
        stopped.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, lambda *_: shutdown())
    signal.signal(signal.SIGINT, lambda *_: shutdown())

    def watch_parent() -> None:
        # xangi 本体は終了時に stdin を閉じる。EOF を親の終了とみなして止まる。
        try:
            sys.stdin.buffer.read()
        finally:
            shutdown()

    threading.Thread(target=watch_parent, daemon=True).start()
    print(
        json.dumps(
            {
                "schemaVersion": 2,
                "event": "ready",
                "id": EXTENSION_ID,
                "baseUrl": f"http://127.0.0.1:{server.server_port}",
                "workspace": str(workspace.resolve()),
                "pid": os.getpid(),
            }
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(prog=f"{EXTENSION_ID}-extension")
    parser.add_argument("action", choices=["serve"])
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    serve(args.workspace)


if __name__ == "__main__":
    main()
