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
PLAYLIST_ID = "37i9dQZF1DXcBWIGoYBM5M"
PLAYLIST_URI = f"spotify:playlist:{PLAYLIST_ID}"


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

    def test_playlists_list_and_create(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            list_body = {
                "total": 2,
                "items": [
                    {
                        "id": PLAYLIST_ID,
                        "uri": PLAYLIST_URI,
                        "name": "Drive",
                        "description": "Night",
                        "public": False,
                        "collaborative": False,
                        "owner": {"display_name": "kei"},
                        "items": {"total": 12},
                        "external_urls": {"spotify": f"https://open.spotify.com/playlist/{PLAYLIST_ID}"},
                    },
                    {
                        "id": "1234567890123456789012",
                        "uri": "spotify:playlist:1234567890123456789012",
                        "name": "Legacy",
                        "tracks": {"total": 3},
                    },
                ],
            }
            with mock.patch.object(spotify_client, "_http", return_value=(200, list_body, {})) as http:
                status, payload = runtime.route(client, "GET", "/playlists", {"limit": ["10"], "offset": ["0"]}, {})
            self.assertEqual(status, 200)
            self.assertIn("/me/playlists?limit=10&offset=0", http.call_args.args[1])
            self.assertEqual(payload["items"][0]["total_items"], 12)
            self.assertEqual(payload["items"][1]["total_items"], 3)

            created_body = {"id": PLAYLIST_ID, "uri": PLAYLIST_URI, "name": "Focus", "public": False, "items": {"total": 0}}
            with mock.patch.object(spotify_client, "_http", return_value=(201, created_body, {})) as http:
                status, payload = runtime.route(client, "POST", "/playlists", {}, {"name": "Focus", "description": "Work"})
            self.assertEqual(status, 200)
            self.assertEqual(http.call_args.args[0], "POST")
            self.assertTrue(http.call_args.args[1].endswith("/me/playlists"))
            sent = json.loads(http.call_args.kwargs["body"].decode())
            self.assertEqual(sent, {"name": "Focus", "public": False, "description": "Work"})
            self.assertEqual(payload["id"], PLAYLIST_ID)

            status, _ = runtime.route(client, "POST", "/playlists", {}, {"name": "   "})
            self.assertEqual(status, 400)

    def test_playlist_items_get_add_and_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            items_body = {
                "total": 1,
                "items": [
                    {
                        "added_at": "2026-12-09T00:00:00Z",
                        "item": {
                            "type": "track",
                            "uri": TRACK_URI,
                            "name": "Song A",
                            "artists": [{"name": "Artist A"}],
                            "album": {"name": "Album A"},
                            "duration_ms": 200000,
                        },
                    }
                ],
            }
            with mock.patch.object(spotify_client, "_http", return_value=(200, items_body, {})) as http:
                status, payload = runtime.route(client, "GET", "/playlists/items", {"playlist_id": [PLAYLIST_URI]}, {})
            self.assertEqual(status, 200)
            self.assertIn(f"/playlists/{PLAYLIST_ID}/items", http.call_args.args[1])
            self.assertEqual(payload["items"][0]["name"], "Song A")

            with mock.patch.object(spotify_client, "_http", return_value=(201, {"snapshot_id": "snap1"}, {})) as http:
                status, payload = runtime.route(
                    client,
                    "POST",
                    "/playlists/items",
                    {},
                    {"playlist_id": PLAYLIST_ID, "uris": [TRACK_URI], "position": 0},
                )
            self.assertEqual(status, 200)
            self.assertEqual(http.call_args.args[0], "POST")
            self.assertTrue(http.call_args.args[1].endswith(f"/playlists/{PLAYLIST_ID}/items"))
            self.assertEqual(json.loads(http.call_args.kwargs["body"].decode()), {"uris": [TRACK_URI], "position": 0})
            self.assertEqual(payload["snapshot_id"], "snap1")

            with mock.patch.object(spotify_client, "_http", return_value=(200, {"snapshot_id": "snap2"}, {})) as http:
                status, payload = runtime.route(
                    client,
                    "POST",
                    "/playlists/items/remove",
                    {},
                    {"playlist_id": PLAYLIST_URI, "uris": [TRACK_URI]},
                )
            self.assertEqual(status, 200)
            self.assertEqual(http.call_args.args[0], "DELETE")
            self.assertTrue(http.call_args.args[1].endswith(f"/playlists/{PLAYLIST_ID}/items"))
            self.assertEqual(json.loads(http.call_args.kwargs["body"].decode()), {"items": [{"uri": TRACK_URI}]})
            self.assertEqual(payload["removed"], 1)

            # 不正な playlist_id・アルバムURI・空配列は拒否する。
            status, _ = runtime.route(client, "POST", "/playlists/items", {}, {"playlist_id": "../bad", "uris": [TRACK_URI]})
            self.assertEqual(status, 400)
            status, _ = runtime.route(
                client,
                "POST",
                "/playlists/items",
                {},
                {"playlist_id": PLAYLIST_ID, "uris": ["spotify:album:4uLU6hMCjMI75M1A2tKUQC"]},
            )
            self.assertEqual(status, 400)
            status, _ = runtime.route(client, "POST", "/playlists/items", {}, {"playlist_id": PLAYLIST_ID, "uris": []})
            self.assertEqual(status, 400)

    def test_insufficient_scope_hints_reauth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            error_body = {"error": {"status": 403, "message": "Insufficient client scope"}}
            with mock.patch.object(spotify_client, "_http", return_value=(403, error_body, {})):
                status, payload = runtime.route(client, "GET", "/playlists", {}, {})
            self.assertEqual(status, 403)
            self.assertIn("/auth/start", payload["error"])

    def test_library_tracks_save_and_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            saved_body = {
                "total": 1,
                "items": [
                    {
                        "added_at": "2026-12-01T00:00:00Z",
                        "track": {
                            "type": "track",
                            "uri": TRACK_URI,
                            "name": "Liked Song",
                            "artists": [{"name": "Artist L"}],
                            "album": {"name": "Album L"},
                            "duration_ms": 180000,
                        },
                    }
                ],
            }
            with mock.patch.object(spotify_client, "_http", return_value=(200, saved_body, {})) as http:
                status, payload = runtime.route(client, "GET", "/library/tracks", {"limit": ["5"], "offset": ["0"]}, {})
            self.assertEqual(status, 200)
            self.assertIn("/me/tracks?limit=5&offset=0", http.call_args.args[1])
            self.assertEqual(payload["items"][0]["name"], "Liked Song")

            with mock.patch.object(spotify_client, "_http", return_value=(200, None, {})) as http:
                status, payload = runtime.route(client, "POST", "/library/save", {}, {"uris": [TRACK_URI, PLAYLIST_URI]})
            self.assertEqual(status, 200)
            self.assertEqual(http.call_args.args[0], "PUT")
            self.assertIn("/me/library?uris=", http.call_args.args[1])
            self.assertEqual(payload["saved"], 2)

            with mock.patch.object(spotify_client, "_http", return_value=(200, None, {})) as http:
                status, payload = runtime.route(client, "POST", "/library/remove", {}, {"uris": [TRACK_URI]})
            self.assertEqual(status, 200)
            self.assertEqual(http.call_args.args[0], "DELETE")
            self.assertIn("/me/library?uris=", http.call_args.args[1])
            self.assertEqual(payload["removed"], 1)

            # artist URI はライブラリ保存対象外として拒否する。
            status, _ = runtime.route(
                client,
                "POST",
                "/library/save",
                {},
                {"uris": ["spotify:artist:4uLU6hMCjMI75M1A2tKUQC"]},
            )
            self.assertEqual(status, 400)

    def test_top_items_tracks_and_artists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            tracks_body = {
                "total": 1,
                "items": [{"type": "track", "uri": TRACK_URI, "name": "Top Song", "artists": [{"name": "A"}], "album": {"name": "B"}}],
            }
            with mock.patch.object(spotify_client, "_http", return_value=(200, tracks_body, {})) as http:
                status, payload = runtime.route(client, "GET", "/top", {"type": ["tracks"], "time_range": ["short_term"], "limit": ["5"]}, {})
            self.assertEqual(status, 200)
            self.assertIn("/me/top/tracks?time_range=short_term&limit=5&offset=0", http.call_args.args[1])
            self.assertEqual(payload["items"][0]["name"], "Top Song")

            artists_body = {"total": 1, "items": [{"uri": "spotify:artist:4uLU6hMCjMI75M1A2tKUQC", "name": "Top Artist", "genres": ["j-pop"]}]}
            with mock.patch.object(spotify_client, "_http", return_value=(200, artists_body, {})) as http:
                status, payload = runtime.route(client, "GET", "/top", {"type": ["artists"], "time_range": ["long_term"]}, {})
            self.assertEqual(status, 200)
            self.assertIn("/me/top/artists?time_range=long_term", http.call_args.args[1])
            self.assertEqual(payload["items"][0]["genres"], ["j-pop"])

            status, _ = runtime.route(client, "GET", "/top", {"type": ["albums"]}, {})
            self.assertEqual(status, 400)
            status, _ = runtime.route(client, "GET", "/top", {"time_range": ["weekly"]}, {})
            self.assertEqual(status, 400)

    def test_shuffle_repeat_and_seek(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = make_client(tmp)
            with mock.patch.object(spotify_client, "_http", return_value=(204, None, {})) as http:
                status, _ = runtime.route(client, "POST", "/shuffle", {}, {"state": True})
            self.assertEqual(status, 200)
            self.assertIn("/me/player/shuffle?state=true", http.call_args.args[1])

            with mock.patch.object(spotify_client, "_http", return_value=(204, None, {})) as http:
                status, _ = runtime.route(client, "POST", "/repeat", {}, {"state": "track"})
            self.assertEqual(status, 200)
            self.assertIn("/me/player/repeat?state=track", http.call_args.args[1])

            with mock.patch.object(spotify_client, "_http", return_value=(204, None, {})) as http:
                status, _ = runtime.route(client, "POST", "/seek", {}, {"position_ms": 30000})
            self.assertEqual(status, 200)
            self.assertIn("/me/player/seek?position_ms=30000", http.call_args.args[1])

            self.assertEqual(runtime.route(client, "POST", "/shuffle", {}, {"state": "yes"})[0], 400)
            self.assertEqual(runtime.route(client, "POST", "/repeat", {}, {"state": "all"})[0], 400)
            self.assertEqual(runtime.route(client, "POST", "/seek", {}, {"position_ms": -1})[0], 400)
            self.assertEqual(runtime.route(client, "POST", "/seek", {}, {"position_ms": True})[0], 400)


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
