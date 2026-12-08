"""Spotify Web API と OAuth（Authorization Code + PKCE）の最小クライアント。

runtime.py から呼ばれ、次を担当する。
    - 認可URLの生成と、リダイレクト先URLからのトークン取得（PKCE。Client Secret は不要）
    - アクセストークンの自動更新と、<workspace>/.xangi-spotify/token.json への保存
    - 検索・再生状態・再生操作の API 呼び出しと、応答の要約

PKCE を選んだ理由: Client Secret をどこにも保存せずに済み、Spotify の公式推奨でもある
（https://developer.spotify.com/documentation/web-api/tutorials/code-pkce-flow）。

保存先（すべて workspace 内、権限 0600）:
    config.json        {"client_id": "...", "redirect_uri": "..."}（本人が作成）
    token.json         アクセス/リフレッシュトークン（認可完了時に作成）
    pending_auth.json  認可途中の state と code_verifier（認可完了で消える）

Spotify の Development Mode 制限（2026-02 以降、2026-11-29 に公式移行ガイドで確認）:
    - アプリ所有者に Premium が必要。検索の limit 上限は 10。
    - 再生操作系エンドポイントは引き続き利用可能。
    https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"
# Spotify は loopback の http を許可し、localhost 表記は拒否する（redirect_uri 規約）。
# 本人のブラウザでは開けないURLになるが、アドレスバーの code を貼ってもらう方式なので問題ない。
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = " ".join(
    [
        "user-read-playback-state",
        "user-modify-playback-state",
        "user-read-currently-playing",
        "user-read-recently-played",
        "playlist-read-private",
        "playlist-read-collaborative",
        "playlist-modify-private",
        "playlist-modify-public",
        "user-library-read",
        "user-library-modify",
        "user-top-read",
    ]
)
# 外部 API の待ち時間上限（秒）。再生操作は通常 1 秒未満で返る。
HTTP_TIMEOUT_SECONDS = 15
# 期限切れ直前のトークンで失敗しないよう、この秒数だけ早めに更新する。
TOKEN_REFRESH_MARGIN_SECONDS = 60
# Development Mode の検索 limit 上限（2026-02 変更で 50 → 10）。
SEARCH_LIMIT_MAX = 10
# Spotify Web API のプレイリスト 1 回あたり追加・削除上限。
PLAYLIST_ITEMS_BATCH_MAX = 100
# Spotify Web API（2026-02 移行後）の /me/library 1 回あたり上限。
LIBRARY_URIS_BATCH_MAX = 40
SEARCH_TYPES = {"track", "album", "artist", "playlist"}
TOP_TYPES = {"tracks", "artists"}
TOP_TIME_RANGES = {"short_term", "medium_term", "long_term"}
REPEAT_STATES = {"track", "context", "off"}
# 例: spotify:track:4uLU6hMCjMI75M1A2tKUQC / spotify:playlist:37i9dQZF1DXcBWIGoYBM5M
SPOTIFY_URI_PATTERN = re.compile(r"^spotify:(track|episode|album|artist|playlist|show):[A-Za-z0-9]{22}$")
# プレイリストに追加・削除できるアイテムは track または episode のみ。
PLAYLIST_ITEM_URI_PATTERN = re.compile(r"^spotify:(track|episode):[A-Za-z0-9]{22}$")
# /me/library で保存・削除できる代表的な URI 種別。
LIBRARY_URI_PATTERN = re.compile(r"^spotify:(track|album|episode|show|playlist):[A-Za-z0-9]{22}$")
# プレイリストID（22文字の英数字）または spotify:playlist:<22文字>。
PLAYLIST_ID_PATTERN = re.compile(r"^(?:spotify:playlist:)?([A-Za-z0-9]{22})$")
# デバイスIDの例: スマホは40桁の16進、Alexa は "<UUID>_amzn_1" 形式
# （2026-11-29 実機の /devices で確認）。クエリに入れるので英数字・ハイフン・下線以外を拒否する。
DEVICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class SpotifyError(Exception):
    """利用者に返すエラー。status は拡張が返す HTTP status、reason は Spotify の理由コード。"""

    def __init__(self, message: str, status: int = 400, reason: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason


def _write_private_json(path: Path, data: dict[str, Any]) -> None:
    """JSON を 0600 で原子的に書く。トークンを他ユーザーから読めないようにするため。"""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any] | None:
    """JSON object を読む。無い・壊れている場合は None。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _http(method: str, url: str, *, headers: dict[str, str], body: bytes | None = None) -> tuple[int, dict[str, Any] | None, dict[str, str]]:
    """HTTP 要求を送り、(status, JSON本文 or None, 応答ヘッダー) を返す。

    4xx/5xx も例外にせず返す（呼び出し側で Spotify の理由コードを読むため）。
    通信失敗だけ SpotifyError(502) にする。
    """
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            raw, status, resp_headers = response.read(), response.status, dict(response.headers)
    except urllib.error.HTTPError as error:
        raw, status, resp_headers = error.read(), error.code, dict(error.headers or {})
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise SpotifyError(f"Spotify への通信に失敗しました: {error}", status=502) from error
    if not raw:
        return status, None, resp_headers
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except ValueError:
        return status, None, resp_headers
    return status, parsed if isinstance(parsed, dict) else {"items": parsed}, resp_headers


def validate_uri(uri: Any) -> str:
    """Spotify URI を検証して返す。不正なら SpotifyError。"""
    if not isinstance(uri, str) or not SPOTIFY_URI_PATTERN.match(uri):
        raise SpotifyError(f"Spotify URI が不正です: {uri!r}（例: spotify:track:<22文字のID>）")
    return uri


def validate_playlist_item_uri(uri: Any) -> str:
    """プレイリストへ追加・削除する track / episode の URI を検証する。"""
    if not isinstance(uri, str) or not PLAYLIST_ITEM_URI_PATTERN.match(uri):
        raise SpotifyError(f"曲またはエピソードの URI が不正です: {uri!r}（例: spotify:track:<22文字のID>）")
    return uri


def validate_library_uri(uri: Any) -> str:
    """ライブラリへ保存・削除する URI（track/album/episode/show/playlist）を検証する。"""
    if not isinstance(uri, str) or not LIBRARY_URI_PATTERN.match(uri):
        raise SpotifyError(f"ライブラリ対象の URI が不正です: {uri!r}（例: spotify:track:<22文字のID>）")
    return uri


def extract_playlist_id(playlist_id: Any) -> str:
    """プレイリストID（22文字）または spotify:playlist:<22文字> から ID を取り出す。"""
    if not isinstance(playlist_id, str):
        raise SpotifyError("playlist_id が不正です")
    matched = PLAYLIST_ID_PATTERN.match(playlist_id.strip())
    if not matched:
        raise SpotifyError(f"playlist_id が不正です: {playlist_id!r}（22文字のID または spotify:playlist:<ID>）")
    return matched.group(1)


def validate_device_id(device_id: Any) -> str | None:
    """省略可能なデバイスIDを検証する。None/空は None（Spotify が現在のデバイスを使う）。"""
    if device_id in (None, ""):
        return None
    if not isinstance(device_id, str) or not DEVICE_ID_PATTERN.match(device_id):
        raise SpotifyError("device_id が不正です")
    return device_id


def summarize_track(item: dict[str, Any] | None) -> dict[str, Any] | None:
    """曲・エピソードを AI が読みやすい小さな dict にする。"""
    if not item:
        return None
    artists = item.get("artists") or []
    album = item.get("album") or {}
    show = item.get("show") or {}
    return {
        "type": item.get("type"),
        "uri": item.get("uri"),
        "name": item.get("name"),
        "artists": [artist.get("name") for artist in artists if isinstance(artist, dict)],
        "album": album.get("name") or show.get("name"),
        "duration_ms": item.get("duration_ms"),
    }


def summarize_device(device: dict[str, Any]) -> dict[str, Any]:
    """デバイス情報から操作に必要な項目だけ残す。"""
    return {
        "id": device.get("id"),
        "name": device.get("name"),
        "type": device.get("type"),
        "is_active": device.get("is_active"),
        "volume_percent": device.get("volume_percent"),
        "supports_volume": device.get("supports_volume"),
    }


def summarize_playlist(item: dict[str, Any]) -> dict[str, Any]:
    """プレイリスト情報を AI が扱いやすい最小 dict に要約する。

    2026-02 移行ガイドで tracks が items へ改名されたため、両方のキーを受け入れる。
    """
    items_meta = item.get("items") or item.get("tracks") or {}
    return {
        "id": item.get("id"),
        "uri": item.get("uri"),
        "name": item.get("name"),
        "description": item.get("description") or "",
        "public": item.get("public"),
        "collaborative": item.get("collaborative"),
        "owner": (item.get("owner") or {}).get("display_name"),
        "total_items": items_meta.get("total") if isinstance(items_meta, dict) else None,
        "url": (item.get("external_urls") or {}).get("spotify"),
    }


def _summarize_search_item(kind: str, item: dict[str, Any]) -> dict[str, Any]:
    """検索結果の 1 件を種類別に要約する。"""
    if kind == "track":
        return summarize_track(item) or {}
    summary: dict[str, Any] = {"type": kind, "uri": item.get("uri"), "name": item.get("name")}
    if kind == "album":
        summary["artists"] = [artist.get("name") for artist in item.get("artists") or [] if isinstance(artist, dict)]
        summary["release_date"] = item.get("release_date")
    elif kind == "playlist":
        summary["owner"] = (item.get("owner") or {}).get("display_name")
    return summary


class SpotifyClient:
    """1 つの workspace に対応する Spotify 接続。スレッドから同時に呼ばれても安全。"""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.config_path = state_dir / "config.json"
        self.token_path = state_dir / "token.json"
        self.pending_path = state_dir / "pending_auth.json"
        # トークン更新が並行して走ると、回転したリフレッシュトークンを片方が失うため直列化する。
        self._lock = threading.Lock()

    # --- 設定と認可 -------------------------------------------------------

    def config(self) -> dict[str, str]:
        """client_id と redirect_uri を返す。環境変数 SPOTIFY_CLIENT_ID を config.json より優先する。"""
        data = _read_json(self.config_path) or {}
        client_id = os.environ.get("SPOTIFY_CLIENT_ID", "").strip() or str(data.get("client_id", "")).strip()
        redirect_uri = str(data.get("redirect_uri", "")).strip() or DEFAULT_REDIRECT_URI
        return {"client_id": client_id, "redirect_uri": redirect_uri}

    def status(self) -> dict[str, Any]:
        """設定・認可の有無を返す。秘密値は含めない。"""
        token = _read_json(self.token_path) or {}
        config = self.config()
        return {
            "clientIdConfigured": bool(config["client_id"]),
            "redirectUri": config["redirect_uri"],
            "authorized": bool(token.get("refresh_token")),
            "scope": token.get("scope"),
            "authPending": self.pending_path.is_file(),
        }

    def start_auth(self) -> str:
        """PKCE の verifier と state を保存し、本人が開く認可URLを返す。

        verifier をファイルに置くのは、認可中に拡張が再起動しても完了できるようにするため。
        """
        config = self.config()
        if not config["client_id"]:
            raise SpotifyError("client_id が未設定です（XANGI_SETUP.md の手順1）", status=409)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)
        _write_private_json(self.pending_path, {"state": state, "code_verifier": verifier, "created_at": int(time.time())})
        query = urllib.parse.urlencode(
            {
                "client_id": config["client_id"],
                "response_type": "code",
                "redirect_uri": config["redirect_uri"],
                "code_challenge_method": "S256",
                "code_challenge": challenge,
                "state": state,
                "scope": SCOPES,
            }
        )
        return f"{AUTHORIZE_URL}?{query}"

    def complete_auth(self, redirect_url: str) -> dict[str, Any]:
        """本人が貼ったリダイレクト先URL（?code=...&state=...）からトークンを取得して保存する。

        Raises:
            SpotifyError: 認可途中の情報がない、state 不一致、拒否、トークン交換失敗。
        """
        pending = _read_json(self.pending_path)
        if not pending:
            raise SpotifyError("認可が開始されていません。先に /auth/start を呼んでください", status=409)
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(redirect_url.strip()).query)
        if "error" in params:
            raise SpotifyError(f"Spotify で認可が拒否されました: {params['error'][0]}")
        code = params.get("code", [""])[0]
        state = params.get("state", [""])[0]
        if not code:
            raise SpotifyError("URL に code がありません。リダイレクト後のアドレスバーのURL全体を貼ってください")
        # state の照合で、別の認可要求の code を取り込むことを防ぐ。
        if not secrets.compare_digest(state, str(pending.get("state", ""))):
            raise SpotifyError("state が一致しません。/auth/start からやり直してください")
        config = self.config()
        token = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": config["redirect_uri"],
                "client_id": config["client_id"],
                "code_verifier": str(pending["code_verifier"]),
            }
        )
        with self._lock:
            _write_private_json(self.token_path, token)
        self.pending_path.unlink(missing_ok=True)
        return self.status()

    def _token_request(self, form: dict[str, str]) -> dict[str, Any]:
        """トークンエンドポイントを呼び、expires_at（UNIX秒）を付けた token dict を返す。"""
        status, data, _ = _http(
            "POST",
            TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=urllib.parse.urlencode(form).encode(),
        )
        if status != 200 or not data or "access_token" not in data:
            detail = (data or {}).get("error_description") or (data or {}).get("error") or f"HTTP {status}"
            raise SpotifyError(f"トークン取得に失敗しました: {detail}", status=502)
        data["expires_at"] = int(time.time()) + int(data.get("expires_in", 3600))
        return data

    def _access_token(self, force_refresh: bool = False) -> str:
        """有効なアクセストークンを返す。期限が近いか force_refresh なら更新して保存する。"""
        with self._lock:
            token = _read_json(self.token_path)
            if not token or not token.get("refresh_token"):
                raise SpotifyError("Spotify が未認可です（XANGI_SETUP.md の手順3）", status=409)
            if not force_refresh and time.time() < float(token.get("expires_at", 0)) - TOKEN_REFRESH_MARGIN_SECONDS:
                return str(token["access_token"])
            refreshed = self._token_request(
                {
                    "grant_type": "refresh_token",
                    "refresh_token": str(token["refresh_token"]),
                    "client_id": self.config()["client_id"],
                }
            )
            # Spotify はリフレッシュトークンを回転させることがある。返らなければ旧値を引き継ぐ。
            refreshed.setdefault("refresh_token", token["refresh_token"])
            refreshed.setdefault("scope", token.get("scope"))
            _write_private_json(self.token_path, refreshed)
            return str(refreshed["access_token"])

    # --- Web API 呼び出し ---------------------------------------------------

    def api(self, method: str, path: str, *, query: dict[str, Any] | None = None, body: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Web API を呼び、JSON 本文（204 なら None）を返す。

        401 は 1 回だけトークンを更新して再試行する。429 は自動再試行せず Retry-After を伝える
        （連続再試行でレート制限を悪化させないため）。

        Raises:
            SpotifyError: Spotify がエラーを返した。reason に NO_ACTIVE_DEVICE などが入る。
        """
        url = API_BASE + path
        clean_query = {key: value for key, value in (query or {}).items() if value is not None}
        if clean_query:
            url += "?" + urllib.parse.urlencode(clean_query)
        payload = json.dumps(body).encode() if body is not None else None
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._access_token(force_refresh=attempt > 0)}"}
            if payload is not None:
                headers["Content-Type"] = "application/json"
            status, data, resp_headers = _http(method, url, headers=headers, body=payload)
            if status == 401 and attempt == 0:
                continue
            break
        if status < 300:
            return data
        error = (data or {}).get("error") if isinstance((data or {}).get("error"), dict) else {}
        reason = error.get("reason")
        message = error.get("message") or f"HTTP {status}"
        if status == 429:
            message = f"レート制限中です。{resp_headers.get('Retry-After', '?')}秒後に再試行してください"
        elif reason == "NO_ACTIVE_DEVICE":
            message = "再生中のデバイスがありません。iPhone/Mac などで Spotify アプリを開くか、device_id を指定してください"
        elif reason == "PREMIUM_REQUIRED":
            message = "この操作には Spotify Premium が必要です"
        elif status == 403 and "scope" in message.lower():
            message = f"{message}（権限スコープ不足です。/auth/start で再認可してください）"
        raise SpotifyError(f"Spotify: {message}", status=502 if status >= 500 else status, reason=reason)

    def player(self) -> dict[str, Any]:
        """現在の再生状態。何も再生していなければ {"active": False}。"""
        data = self.api("GET", "/me/player", query={"additional_types": "track,episode"})
        if not data:
            return {"active": False}
        return {
            "active": True,
            "is_playing": data.get("is_playing"),
            "progress_ms": data.get("progress_ms"),
            "shuffle": data.get("shuffle_state"),
            "repeat": data.get("repeat_state"),
            "device": summarize_device(data.get("device") or {}),
            "item": summarize_track(data.get("item")),
            "context_uri": (data.get("context") or {}).get("uri"),
        }

    def devices(self) -> list[dict[str, Any]]:
        """操作可能なデバイス一覧（Spotify アプリが開いている端末だけが出る）。"""
        data = self.api("GET", "/me/player/devices") or {}
        return [summarize_device(device) for device in data.get("devices") or []]

    def search(self, q: str, types: str = "track", limit: int = 5) -> dict[str, list[dict[str, Any]]]:
        """曲などを検索し、種類ごとの要約リストを返す。limit は 1〜10 に丸める。"""
        q = q.strip()
        if not q:
            raise SpotifyError("q が空です")
        kinds = [kind.strip() for kind in types.split(",") if kind.strip()]
        if not kinds or not set(kinds) <= SEARCH_TYPES:
            raise SpotifyError(f"type は {sorted(SEARCH_TYPES)} から選んでください")
        limit = max(1, min(SEARCH_LIMIT_MAX, int(limit)))
        data = self.api("GET", "/search", query={"q": q, "type": ",".join(kinds), "limit": limit}) or {}
        results: dict[str, list[dict[str, Any]]] = {}
        for kind in kinds:
            items = (data.get(f"{kind}s") or {}).get("items") or []
            # プレイリスト検索は削除済み要素として null を含むことがある。
            results[kind] = [_summarize_search_item(kind, item) for item in items if isinstance(item, dict)]
        return results

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        """最近再生した曲（新しい順）。limit は 1〜50。"""
        data = self.api("GET", "/me/player/recently-played", query={"limit": max(1, min(50, int(limit)))}) or {}
        return [
            {"played_at": entry.get("played_at"), **(summarize_track(entry.get("track")) or {})}
            for entry in data.get("items") or []
        ]

    def play(self, *, uris: list[str] | None = None, context_uri: str | None = None, offset_position: int | None = None, device_id: str | None = None) -> None:
        """再生を開始・再開する。

        uris（曲のリスト）か context_uri（アルバム/プレイリスト/アーティスト）のどちらか、
        両方省略なら一時停止中の再生を再開する。
        """
        if uris and context_uri:
            raise SpotifyError("uris と context_uri は同時に指定できません")
        body: dict[str, Any] = {}
        if uris:
            body["uris"] = [validate_uri(uri) for uri in uris]
        if context_uri:
            body["context_uri"] = validate_uri(context_uri)
            if offset_position is not None:
                body["offset"] = {"position": max(0, int(offset_position))}
        self.api("PUT", "/me/player/play", query={"device_id": validate_device_id(device_id)}, body=body or None)

    def simple_command(self, command: str, device_id: str | None = None) -> None:
        """pause / next / previous を実行する。"""
        method, path = {
            "pause": ("PUT", "/me/player/pause"),
            "next": ("POST", "/me/player/next"),
            "previous": ("POST", "/me/player/previous"),
        }[command]
        self.api(method, path, query={"device_id": validate_device_id(device_id)})

    def set_volume(self, percent: Any, device_id: str | None = None) -> None:
        """音量を 0〜100 で設定する。"""
        try:
            value = int(percent)
        except (TypeError, ValueError) as error:
            raise SpotifyError("percent は 0〜100 の整数です") from error
        if not 0 <= value <= 100:
            raise SpotifyError("percent は 0〜100 の整数です")
        self.api("PUT", "/me/player/volume", query={"volume_percent": value, "device_id": validate_device_id(device_id)})

    def add_queue(self, uri: str, device_id: str | None = None) -> None:
        """曲・エピソードを再生キューの末尾に追加する。"""
        self.api("POST", "/me/player/queue", query={"uri": validate_uri(uri), "device_id": validate_device_id(device_id)})

    def transfer(self, device_id: str, play: bool = False) -> None:
        """再生先を指定デバイスへ移す。play=True なら移動後に再生する。"""
        target = validate_device_id(device_id)
        if not target:
            raise SpotifyError("device_id が必要です")
        self.api("PUT", "/me/player", body={"device_ids": [target], "play": bool(play)})

    def set_shuffle(self, state: Any, device_id: str | None = None) -> None:
        """シャッフル再生をオン/オフする（PUT /me/player/shuffle）。"""
        if not isinstance(state, bool):
            raise SpotifyError("state は true または false で指定してください")
        # Spotify API は小文字の "true" / "false" を要求する。
        self.api("PUT", "/me/player/shuffle", query={"state": "true" if state else "false", "device_id": validate_device_id(device_id)})

    def set_repeat(self, state: Any, device_id: str | None = None) -> None:
        """リピートモードを設定する（track / context / off）。"""
        value = str(state).strip() if isinstance(state, str) else ""
        if value not in REPEAT_STATES:
            raise SpotifyError(f"state は {sorted(REPEAT_STATES)} から選んでください")
        self.api("PUT", "/me/player/repeat", query={"state": value, "device_id": validate_device_id(device_id)})

    def seek(self, position_ms: Any, device_id: str | None = None) -> None:
        """再生位置を指定ミリ秒へ移動する（PUT /me/player/seek）。"""
        if isinstance(position_ms, bool):
            raise SpotifyError("position_ms は 0 以上の整数です")
        try:
            pos = int(position_ms)
        except (TypeError, ValueError) as error:
            raise SpotifyError("position_ms は 0 以上の整数です") from error
        if pos < 0:
            raise SpotifyError("position_ms は 0 以上の整数です")
        self.api("PUT", "/me/player/seek", query={"position_ms": pos, "device_id": validate_device_id(device_id)})

    # --- ライブラリ・トップ項目（再生デバイス不要） -------------------------

    def library_tracks(self, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """お気に入りの曲一覧を返す（GET /me/tracks）。limit は 1〜50。"""
        safe_limit = max(1, min(50, int(limit)))
        safe_offset = max(0, int(offset))
        data = self.api("GET", "/me/tracks", query={"limit": safe_limit, "offset": safe_offset}) or {}
        entries = []
        for entry in data.get("items") or []:
            if not isinstance(entry, dict):
                continue
            summary = summarize_track(entry.get("track") if isinstance(entry.get("track"), dict) else None)
            if summary:
                entries.append({"added_at": entry.get("added_at"), **summary})
        return {"items": entries, "total": data.get("total"), "limit": safe_limit, "offset": safe_offset}

    def save_library(self, uris: list[str]) -> dict[str, Any]:
        """曲・アルバム・プレイリスト等をライブラリに保存する（PUT /me/library）。"""
        if not isinstance(uris, list) or not uris:
            raise SpotifyError("uris は 1 件以上の配列が必要です")
        if len(uris) > LIBRARY_URIS_BATCH_MAX:
            raise SpotifyError(f"1 回に保存できるのは最大 {LIBRARY_URIS_BATCH_MAX} 件です")
        validated = [validate_library_uri(uri) for uri in uris]
        self.api("PUT", "/me/library", query={"uris": ",".join(validated)})
        return {"ok": True, "saved": len(validated)}

    def remove_library(self, uris: list[str]) -> dict[str, Any]:
        """曲・アルバム・プレイリスト等をライブラリから削除する（DELETE /me/library）。"""
        if not isinstance(uris, list) or not uris:
            raise SpotifyError("uris は 1 件以上の配列が必要です")
        if len(uris) > LIBRARY_URIS_BATCH_MAX:
            raise SpotifyError(f"1 回に削除できるのは最大 {LIBRARY_URIS_BATCH_MAX} 件です")
        validated = [validate_library_uri(uri) for uri in uris]
        self.api("DELETE", "/me/library", query={"uris": ",".join(validated)})
        return {"ok": True, "removed": len(validated)}

    def top_items(self, item_type: str = "tracks", time_range: str = "medium_term", limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """よく聴く曲またはアーティストを返す（GET /me/top/{type}）。"""
        kind = item_type.strip()
        if kind not in TOP_TYPES:
            raise SpotifyError(f"type は {sorted(TOP_TYPES)} から選んでください")
        rng = time_range.strip()
        if rng not in TOP_TIME_RANGES:
            raise SpotifyError(f"time_range は {sorted(TOP_TIME_RANGES)} から選んでください")
        safe_limit = max(1, min(50, int(limit)))
        safe_offset = max(0, int(offset))
        data = self.api("GET", f"/me/top/{kind}", query={"time_range": rng, "limit": safe_limit, "offset": safe_offset}) or {}
        items = []
        for entry in data.get("items") or []:
            if not isinstance(entry, dict):
                continue
            if kind == "tracks":
                summary = summarize_track(entry)
                if summary:
                    items.append(summary)
            else:
                artist: dict[str, Any] = {"type": "artist", "uri": entry.get("uri"), "name": entry.get("name")}
                if entry.get("genres"):
                    artist["genres"] = entry.get("genres")
                items.append(artist)
        return {"type": kind, "time_range": rng, "items": items, "total": data.get("total"), "limit": safe_limit, "offset": safe_offset}

    # --- プレイリスト操作（2026-02 移行後の /me/playlists・/items を使用） ---

    def playlists(self, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """自分のプレイリスト一覧を返す。limit は 1〜50、offset は 0 以上。"""
        safe_limit = max(1, min(50, int(limit)))
        safe_offset = max(0, int(offset))
        data = self.api("GET", "/me/playlists", query={"limit": safe_limit, "offset": safe_offset}) or {}
        raw_items = data.get("items") or []
        return {
            "items": [summarize_playlist(item) for item in raw_items if isinstance(item, dict)],
            "total": data.get("total"),
            "limit": safe_limit,
            "offset": safe_offset,
        }

    def create_playlist(self, name: str, *, description: str = "", public: bool = False) -> dict[str, Any]:
        """自分のプレイリストを作成する（POST /me/playlists）。

        個人利用で意図せず公開される事故を防ぐため、public は既定 False（非公開）とする。
        """
        clean_name = name.strip()
        if not clean_name:
            raise SpotifyError("name が空です")
        body: dict[str, Any] = {"name": clean_name, "public": bool(public)}
        if description:
            body["description"] = description
        data = self.api("POST", "/me/playlists", body=body) or {}
        return summarize_playlist(data)

    def playlist_items(self, playlist_id: str, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """プレイリスト内の曲・エピソード一覧を返す（GET /playlists/{id}/items）。

        2026-02 移行後は所有またはコラボ対象のプレイリストのみ内容が返り、要素キーは item
        （旧 track との互換のため両方を確認する）。
        """
        pid = extract_playlist_id(playlist_id)
        safe_limit = max(1, min(50, int(limit)))
        safe_offset = max(0, int(offset))
        data = self.api("GET", f"/playlists/{pid}/items", query={"limit": safe_limit, "offset": safe_offset}) or {}
        entries = []
        for entry in data.get("items") or []:
            if not isinstance(entry, dict):
                continue
            media = entry.get("item") if isinstance(entry.get("item"), dict) else entry.get("track")
            summary = summarize_track(media if isinstance(media, dict) else None)
            if summary:
                entries.append({"added_at": entry.get("added_at"), **summary})
        return {"playlist_id": pid, "items": entries, "total": data.get("total"), "limit": safe_limit, "offset": safe_offset}

    def add_playlist_items(self, playlist_id: str, uris: list[str], *, position: int | None = None) -> dict[str, Any]:
        """プレイリストに曲・エピソードを追加する（POST /playlists/{id}/items）。"""
        pid = extract_playlist_id(playlist_id)
        if not isinstance(uris, list) or not uris:
            raise SpotifyError("uris は 1 件以上の配列が必要です")
        if len(uris) > PLAYLIST_ITEMS_BATCH_MAX:
            raise SpotifyError(f"1 回に追加できるのは最大 {PLAYLIST_ITEMS_BATCH_MAX} 件です")
        validated = [validate_playlist_item_uri(uri) for uri in uris]
        body: dict[str, Any] = {"uris": validated}
        if position is not None:
            pos = int(position)
            if pos < 0:
                raise SpotifyError("position は 0 以上の整数です")
            body["position"] = pos
        data = self.api("POST", f"/playlists/{pid}/items", body=body) or {}
        return {"ok": True, "playlist_id": pid, "added": len(validated), "snapshot_id": data.get("snapshot_id")}

    def remove_playlist_items(self, playlist_id: str, uris: list[str], *, snapshot_id: str | None = None) -> dict[str, Any]:
        """プレイリストから指定 URI の曲・エピソードを削除する（DELETE /playlists/{id}/items）。"""
        pid = extract_playlist_id(playlist_id)
        if not isinstance(uris, list) or not uris:
            raise SpotifyError("uris は 1 件以上の配列が必要です")
        if len(uris) > PLAYLIST_ITEMS_BATCH_MAX:
            raise SpotifyError(f"1 回に削除できるのは最大 {PLAYLIST_ITEMS_BATCH_MAX} 件です")
        validated = [validate_playlist_item_uri(uri) for uri in uris]
        body: dict[str, Any] = {"items": [{"uri": uri} for uri in validated]}
        if snapshot_id:
            body["snapshot_id"] = str(snapshot_id)
        data = self.api("DELETE", f"/playlists/{pid}/items", body=body) or {}
        return {"ok": True, "playlist_id": pid, "removed": len(validated), "snapshot_id": data.get("snapshot_id")}
