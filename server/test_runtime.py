"""server/ の単体テスト。Spotify には接続せず、spotify_client._http を差し替えて検証する。

実行: cd server && python3 -m unittest -v
"""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import runtime
import spotify_client
from spotify_client import SpotifyClient, SpotifyError

TRACK_URI = "spotify:track:4uLU6hMCjMI75M1A2tKUQC"


def make_client(tmp: str, *, authorized: bool = True, expires_in: int = 3600) -> SpotifyClient:
    """client_id 設定済み（必要ならトークン保存済み）のクライアントを作る。"""
    client = SpotifyClient(Path(tmp) / ".xangi-spotify")
    spotify_client._write_private_json(client.config_path, {"client_id": "cid"})
    if authorized:
        spotify_client._write_private_json(
            client.token_path,
            {"access_token": "old", "refresh_token": "r1", "expires_at": int(time.time()) + expires_in},
        )
    return client


class AuthFlowTest(unittest.TestCase):
    def test_pkce_start_and_complete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp, authorized=False)
            url = client.start_auth()
            params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            self.assertEqual(params["code_challenge_method"], ["S256"])
            self.assertEqual(params["redirect_uri"], [spotify_client.DEFAULT_REDIRECT_URI])
            state = params["state"][0]
            redirect = f"http://127.0.0.1:8888/callback?code=abc&state={state}"
            with mock.patch.object(spotify_client, "_http", return_value=(200, {"access_token": "a", "refresh_token": "r", "expires_in": 3600}, {})) as http:
                status = client.complete_auth(redirect)
            form = urllib.parse.parse_qs(http.call_args.kwargs["body"].decode())
            self.assertEqual(form["grant_type"], ["authorization_code"])
            self.assertIn("code_verifier", form)
            self.assertNotIn("client_secret", form)
            self.assertTrue(status["authorized"])
            self.assertFalse(client.pending_path.exists())
            self.assertEqual(client.token_path.stat().st_mode & 0o777, 0o600)

    def test_state_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp, authorized=False)
            client.start_auth()
            with self.assertRaises(SpotifyError):
                client.complete_auth("http://127.0.0.1:8888/callback?code=abc&state=wrong")


class ApiTest(unittest.TestCase):
    def test_refresh_on_401_keeps_refresh_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            responses = [
                (401, {"error": {"status": 401, "message": "expired"}}, {}),
                (200, {"access_token": "new", "expires_in": 3600}, {}),
                (204, None, {}),
            ]
            with mock.patch.object(spotify_client, "_http", side_effect=responses) as http:
                client.simple_command("next")
            self.assertEqual(http.call_args_list[2].kwargs["headers"]["Authorization"], "Bearer new")
            saved = json.loads(client.token_path.read_text())
            self.assertEqual(saved["refresh_token"], "r1")

    def test_expired_token_is_refreshed_before_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp, expires_in=10)
            responses = [(200, {"access_token": "new", "refresh_token": "r2", "expires_in": 3600}, {}), (204, None, {})]
            with mock.patch.object(spotify_client, "_http", side_effect=responses):
                client.simple_command("pause")
            self.assertEqual(json.loads(client.token_path.read_text())["refresh_token"], "r2")

    def test_no_active_device_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            error_body = {"error": {"status": 404, "message": "Player command failed", "reason": "NO_ACTIVE_DEVICE"}}
            with mock.patch.object(spotify_client, "_http", return_value=(404, error_body, {})):
                with self.assertRaises(SpotifyError) as caught:
                    client.play(uris=[TRACK_URI])
            self.assertEqual(caught.exception.reason, "NO_ACTIVE_DEVICE")
            self.assertEqual(caught.exception.status, 404)

    def test_search_clamps_limit_and_skips_null(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            body = {"playlists": {"items": [None, {"uri": "spotify:playlist:x", "name": "P", "owner": {"display_name": "o"}}]}}
            with mock.patch.object(spotify_client, "_http", return_value=(200, body, {})) as http:
                result = client.search("q", "playlist", 50)
            self.assertIn("limit=10", http.call_args.args[1])
            self.assertEqual(result["playlist"], [{"type": "playlist", "uri": "spotify:playlist:x", "name": "P", "owner": "o"}])

    def test_rejects_bad_uri_and_device(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            with self.assertRaises(SpotifyError):
                client.add_queue("https://open.spotify.com/track/x")
            with self.assertRaises(SpotifyError):
                client.simple_command("next", device_id="a&b=c")
            # Alexa 端末のIDはハイフンと下線を含む。
            self.assertEqual(spotify_client.validate_device_id("00000000-0000-0000-0000-000000000000_amzn_1"), "00000000-0000-0000-0000-000000000000_amzn_1")

    def test_unauthorized_client_reports_409(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status, payload = runtime.route(make_client(tmp, authorized=False), "GET", "/player", {}, {})
            self.assertEqual(status, 409)
            self.assertIn("未認可", payload["error"])


class HttpServerTest(unittest.TestCase):
    def test_runtime_token_required_and_health(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            server = ThreadingHTTPServer(("127.0.0.1", 0), runtime.make_handler("tok", make_client(tmp)))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(f"{base}/health", timeout=5)
                self.assertEqual(caught.exception.code, 401)
                request = urllib.request.Request(f"{base}/health", headers={"Authorization": "Bearer tok"})
                with urllib.request.urlopen(request, timeout=5) as response:
                    health = json.loads(response.read())
                self.assertTrue(health["ready"])
                self.assertNotIn("access_token", json.dumps(health))
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
