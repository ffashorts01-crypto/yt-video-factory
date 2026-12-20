"""Lumean Public API client for TTS (voiceover).

Auth: X-API-KEY from env LUNEAN_API_KEY (never logged).
Docs: data/lumean_llm.md — followed literally.
"""
from __future__ import annotations

import os
import re
import random
import time
from pathlib import Path
from typing import Any, Optional

import httpx

BASE_URL = os.environ.get("LUNEAN_BASE_URL", "https://api.lumean.app/api/public").rstrip("/")
DEFAULT_TIMEOUT = 60.0
POLL_INTERVAL = 2.5
POLL_TIMEOUT = 600.0  # 10 min

# Square-bracket stage directions / [mm:ss] markers — strip before TTS
_BRACKET_RE = re.compile(r"\[[^\[\]\n]+\]", re.UNICODE)

# Soft split threshold — Lumean chunks internally; we only split huge scripts
SOFT_MAX_CHARS = 90_000

PERMISSION_HINT_UK = (
    "Ключ Lumean не має потрібних прав (HTTP 403). "
    "Перестворіть API-ключ на https://lumean.app/developers з пресетом «full» "
    "(або «automation» + templates.write). "
    "Потрібні права: orders.write, templates.write, voices.read, orders.download, billing.read."
)
PERMISSION_HINT_RU = (
    "Ключ Lumean не имеет нужных прав (HTTP 403). "
    "Пересоздайте API-ключ на https://lumean.app/developers с пресетом «full» "
    "(или «automation» + templates.write). "
    "Нужны права: orders.write, templates.write, voices.read, orders.download, billing.read."
)


class LumeanError(Exception):
    """API or client error. ``permission_denied`` means recreate key with preset full."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        body: Any = None,
        permission_denied: bool = False,
        rate_limited: bool = False,
        retry_after: Optional[float] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.body = body
        self.permission_denied = permission_denied
        self.rate_limited = rate_limited
        self.retry_after = retry_after

    def user_message(self, lang: str = "uk") -> str:
        if self.permission_denied:
            return PERMISSION_HINT_UK if lang.startswith("uk") else PERMISSION_HINT_RU
        return str(self)


def strip_brackets(text: str) -> str:
    """Remove [mm:ss] / stage-direction brackets; collapse leftover whitespace."""
    cleaned = _BRACKET_RE.sub("", text or "")
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{4,}", "\n\n\n", cleaned)
    return cleaned.strip()


def has_api_key() -> bool:
    return bool(os.environ.get("LUNEAN_API_KEY", "").strip())


def _headers() -> dict[str, str]:
    key = os.environ.get("LUNEAN_API_KEY", "").strip()
    if not key:
        raise LumeanError(
            "LUNEAN_API_KEY не задано. Додайте ключ у середовище "
            "(https://lumean.app/developers, пресет full).",
            status_code=None,
        )
    return {
        "X-API-KEY": key,
        "X-Timezone": "Europe/Berlin",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _raise_for_response(r: httpx.Response) -> None:
    try:
        body = r.json()
    except Exception:
        body = {"raw": r.text[:800]}

    if r.status_code < 400:
        return

    msg = ""
    if isinstance(body, dict):
        msg = str(body.get("message") or body.get("error") or "")
        reason = body.get("reason") or body.get("error_code") or ""
    else:
        reason = ""

    permission = r.status_code == 403
    rate = r.status_code == 429
    retry_after = None
    if rate:
        ra = r.headers.get("Retry-After")
        if ra:
            try:
                retry_after = float(ra)
            except ValueError:
                pass
        if isinstance(body, dict) and body.get("retry_after") is not None:
            try:
                retry_after = float(body["retry_after"])
            except (TypeError, ValueError):
                pass

    if permission:
        text = PERMISSION_HINT_UK
    elif rate:
        text = msg or f"Lumean rate-limit / IP ban (HTTP 429). reason={reason or '?'}"
        if retry_after:
            text += f" Повторіть через ~{int(retry_after)} с."
    else:
        text = msg or f"Lumean HTTP {r.status_code}"
        if reason:
            text += f" ({reason})"

    raise LumeanError(
        text,
        status_code=r.status_code,
        body=body,
        permission_denied=permission,
        rate_limited=rate,
        retry_after=retry_after,
    )


def _unwrap(data: Any) -> Any:
    if isinstance(data, dict) and "data" in data and data.get("success") is not False:
        return data["data"]
    return data


class LumeanClient:
    def __init__(self, *, timeout: float = DEFAULT_TIMEOUT, base_url: str = BASE_URL):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, method: str, path: str, **kwargs) -> Any:
        url = f"{self.base_url}{path}"
        base_headers = _headers()
        # Allow caller to override/extend headers except we never echo key
        extra = kwargs.pop("headers", None)
        if extra:
            base_headers.update(extra)
        max_rate_retries = int(os.environ.get("LUMEAN_RATE_RETRIES", "30"))
        max_transient_retries = 6
        rate_attempt = 0
        transient_attempt = 0
        while True:
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    r = client.request(method, url, headers=dict(base_headers), **kwargs)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                transient_attempt += 1
                if transient_attempt > max_transient_retries:
                    raise LumeanError(f"Lumean network error after {max_transient_retries} retries: {exc}") from exc
                wait = min(45.0, 3.0 * (2 ** (transient_attempt - 1))) + random.uniform(0.5, 2.5)
                print(f"[lumean] {type(exc).__name__} on {method} {path}, retrying in {wait:.1f}s ({transient_attempt}/{max_transient_retries})...", flush=True)
                time.sleep(wait)
                continue

            if r.status_code == 429:
                rate_attempt += 1
                if rate_attempt > max_rate_retries:
                    _raise_for_response(r)
                retry_after = None
                ra = r.headers.get("Retry-After")
                if ra:
                    try:
                        retry_after = float(ra)
                    except ValueError:
                        pass
                try:
                    body = r.json()
                    if isinstance(body, dict) and body.get("retry_after") is not None:
                        retry_after = float(body["retry_after"])
                except Exception:
                    pass
                base_wait = max(18.0, min(60.0, retry_after or (20.0 + 4.0 * rate_attempt)))
                wait = base_wait + random.uniform(2.0, 10.0)
                print(f"[lumean] HTTP 429 on {method} {path} (concurrency/rate limit), waiting {wait:.1f}s ({rate_attempt}/{max_rate_retries})...", flush=True)
                time.sleep(wait)
                continue

            if r.status_code in (500, 502, 503, 504):
                transient_attempt += 1
                if transient_attempt > max_transient_retries:
                    _raise_for_response(r)
                wait = min(45.0, 3.0 * (2 ** (transient_attempt - 1))) + random.uniform(0.5, 2.5)
                print(f"[lumean] HTTP {r.status_code} on {method} {path}, retrying in {wait:.1f}s ({transient_attempt}/{max_transient_retries})...", flush=True)
                time.sleep(wait)
                continue

            _raise_for_response(r)
            if r.status_code == 204 or not r.content:
                return None
            return _unwrap(r.json())

    # --- Voices ---

    def list_elevenlabs_voices(
        self,
        *,
        page: int = 0,
        page_size: int = 30,
        search: Optional[str] = None,
        gender: Optional[str] = None,
        language: Optional[str] = None,
    ) -> dict:
        """GET /voices/elevenlabs/library — page is 0-based."""
        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if search:
            params["search"] = search
        if gender:
            params["gender"] = gender
        if language:
            params["required_languages"] = language
        return self._request("GET", "/voices/elevenlabs/library", params=params)

    def list_public_voices(self, *, per_page: int = 30, search: Optional[str] = None, language_code: Optional[str] = None) -> Any:
        params: dict[str, Any] = {"per_page": per_page}
        if search:
            params["search"] = search
        if language_code:
            params["language_code"] = language_code
        return self._request("GET", "/voices/public", params=params)

    def list_my_voices(self, *, per_page: int = 30) -> Any:
        return self._request("GET", "/voices", params={"per_page": per_page})

    # --- Templates ---

    def list_templates(self) -> list:
        data = self._request("GET", "/templates")
        return data if isinstance(data, list) else (data or [])

    def create_template(
        self,
        *,
        voice_id: str,
        name: str,
        language_code: Optional[str] = "uk",
        model_id: str = "eleven_multilingual_v2",
        service_key: str = "elevenlabs",
        stability: float = 0.5,
        similarity_boost: float = 0.75,
        speed: float = 1.0,
    ) -> dict:
        """POST /templates — voice_id ONLY inside config.tts_settings."""
        tts_settings: dict[str, Any] = {
            "mode": "mode_v1",
            "model_id": model_id,
            "voice_id": voice_id,
            "advanced_voice_settings": True,
            "voice_settings": {
                "stability": stability,
                "similarity_boost": similarity_boost,
                "use_speaker_boost": True,
                "speed": speed,
            },
        }
        if language_code:
            tts_settings["language_code"] = language_code
        payload = {
            "service_key": service_key,
            "name": name[:255],
            "config": {"tts_settings": tts_settings},
        }
        return self._request("POST", "/templates", json=payload)

    def find_or_create_template(
        self,
        *,
        voice_id: str,
        name: Optional[str] = None,
        language_code: Optional[str] = "uk",
    ) -> dict:
        """Reuse existing template with same voice_id if found, else create."""
        wanted_name = name or f"AutoTube TTS {voice_id[:12]}"
        try:
            for t in self.list_templates():
                if not isinstance(t, dict):
                    continue
                cfg = t.get("config") or {}
                tts = cfg.get("tts_settings") or {}
                if tts.get("voice_id") == voice_id:
                    if not name or t.get("name") == wanted_name:
                        return t
        except LumeanError as e:
            if e.permission_denied:
                raise
            # templates.read missing — fall through to create
        return self.create_template(
            voice_id=voice_id, name=wanted_name, language_code=language_code
        )

    # --- Orders ---

    def create_order(
        self,
        *,
        template_id: str,
        input_text: str,
        name: Optional[str] = None,
    ) -> dict:
        """POST /orders — TTS text in top-level input_text (NOT task_data)."""
        payload: dict[str, Any] = {
            "template_id": template_id,
            "input_text": input_text,
        }
        if name:
            payload["name"] = name[:120]
        return self._request("POST", "/orders", json=payload)

    def get_order(self, order_id: str) -> dict:
        return self._request("GET", f"/orders/{order_id}")

    def poll_order(
        self,
        order_id: str,
        *,
        timeout: float = POLL_TIMEOUT,
        interval: float = POLL_INTERVAL,
    ) -> dict:
        """Poll until terminal or partially_completed with files, or timeout."""
        terminal_ok = {"completed", "result_delivered"}
        terminal_bad = {"failed", "compensated", "cancelled"}
        deadline = time.monotonic() + timeout
        last: dict = {}
        while time.monotonic() < deadline:
            last = self.get_order(order_id)
            status = (last or {}).get("status")
            if status in terminal_ok:
                return last
            if status in terminal_bad:
                raise LumeanError(
                    f"Замовлення Lumean завершилось зі статусом «{status}»",
                    status_code=None,
                    body=last,
                )
            if status == "partially_completed":
                files = ((last.get("result") or {}).get("files")) or []
                if files:
                    return last
            time.sleep(interval)
        raise LumeanError(
            f"Таймаут очікування замовлення {order_id} ({timeout:.0f} с)",
            body=last,
        )

    # --- Storage ---

    def storage_url(self, path: str, *, download: bool = True) -> str:
        data = self._request(
            "POST",
            "/storage/url",
            json={"path": path, "download": download},
        )
        url = (data or {}).get("url") if isinstance(data, dict) else None
        if not url:
            raise LumeanError(f"storage/url не повернув url для path={path!r}", body=data)
        return url

    def download_file(self, path: str, dest: Path) -> Path:
        url = self.storage_url(path, download=True)
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with httpx.Client(timeout=120.0, follow_redirects=True) as client:
            r = client.get(url)
            r.raise_for_status()
            dest.write_bytes(r.content)
        return dest

    def download_order_audio(
        self,
        order: dict,
        dest_dir: Path,
        *,
        stem: str = "voiceover",
    ) -> list[Path]:
        """Download all result.files[] into dest_dir. Returns local paths."""
        result = order.get("result") or {}
        files = result.get("files") or []
        if not files:
            raise LumeanError("У замовленні немає result.files[]", body=order)
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        out: list[Path] = []
        for i, remote in enumerate(files):
            remote_s = str(remote)
            ext = Path(remote_s).suffix or ".mp3"
            name = f"{stem}{'' if len(files) == 1 else f'_{i+1}'}{ext}"
            out.append(self.download_file(remote_s, dest_dir / name))
        return out


def split_text_if_needed(text: str, max_chars: int = SOFT_MAX_CHARS) -> list[str]:
    """Prefer single chunk (Lumean order-chunking). Split only if huge."""
    text = text.strip()
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    # Prefer blank-line paragraphs
    paras = re.split(r"\n\s*\n", text)
    buf = ""
    for p in paras:
        candidate = (buf + "\n\n" + p).strip() if buf else p
        if len(candidate) <= max_chars:
            buf = candidate
        else:
            if buf:
                parts.append(buf)
            if len(p) <= max_chars:
                buf = p
            else:
                # hard split by sentences / length
                for i in range(0, len(p), max_chars):
                    parts.append(p[i : i + max_chars])
                buf = ""
    if buf:
        parts.append(buf)
    return parts or [text]
