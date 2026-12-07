"""Read-only client for the Zoft API (the AI assistant's calls and enquiry table).

The key is a Zoft service-account key limited to this resort's project with voice:view and
tables:view, so it can read calls, recording links and table rows, and nothing else.
"""
from __future__ import annotations

from typing import Any

import httpx

from app.config import get_settings

TIMEOUT = httpx.Timeout(30.0, connect=10.0)
PAGE_SIZE = 100
MAX_PAGES = 50


class ZoftError(Exception):
    pass


class ZoftNotConfigured(ZoftError):
    pass


def agent_ids() -> list[str]:
    """Every Zoft assistant whose calls the CRM copies: ZOFT_AGENT_ID plus ZOFT_AGENT_IDS."""
    s = get_settings()
    ids: list[str] = []
    for raw in [s.ZOFT_AGENT_ID, *s.ZOFT_AGENT_IDS.split(",")]:
        value = raw.strip()
        if value and value not in ids:
            ids.append(value)
    return ids


def configured() -> bool:
    s = get_settings()
    return bool(s.ZOFT_API_KEY and s.ZOFT_PROJECT_ID and agent_ids() and s.ZOFT_ENQUIRY_TABLE_ID)


class ZoftClient:
    """One client per sync run. `transport` lets tests answer without the network."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        s = get_settings()
        if not configured():
            raise ZoftNotConfigured("Set ZOFT_API_KEY, ZOFT_PROJECT_ID, ZOFT_AGENT_ID and ZOFT_ENQUIRY_TABLE_ID")
        self.project = s.ZOFT_PROJECT_ID
        self.agents = agent_ids()
        self.table = s.ZOFT_ENQUIRY_TABLE_ID
        self._api = httpx.AsyncClient(
            base_url=s.ZOFT_API_BASE.rstrip("/"),
            headers={"Authorization": f"Bearer {s.ZOFT_API_KEY}", "x-project-id": s.ZOFT_PROJECT_ID},
            timeout=TIMEOUT,
            transport=transport,
        )
        # Recording links point at the storage host, not at Zoft: never send the Zoft key there.
        self._files = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0), transport=transport, follow_redirects=True)

    async def __aenter__(self) -> "ZoftClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self._api.aclose()
        await self._files.aclose()

    async def _get(self, path: str, params: dict | None = None) -> Any:
        try:
            resp = await self._api.get(path, params=params)
        except httpx.HTTPError as exc:
            raise ZoftError(f"Zoft did not answer: {exc.__class__.__name__}") from exc
        if resp.status_code == 401:
            raise ZoftError("Zoft refused the API key (expired or revoked?)")
        if resp.status_code == 403:
            raise ZoftError("The Zoft API key may not read this (needs voice:view and tables:view on the project)")
        if resp.status_code >= 400:
            raise ZoftError(f"Zoft answered {resp.status_code} for {path}: {resp.text[:200]}")
        return resp.json()

    def _history(self, agent_id: str) -> str:
        return f"/projects/{self.project}/voice/phone-agents/{agent_id}/history"

    async def list_calls(self, agent_id: str) -> list[dict]:
        """One assistant's most recent calls (Zoft returns the latest 200), newest first."""
        body = await self._get(self._history(agent_id))
        data = body.get("data") if isinstance(body, dict) else body
        return data if isinstance(data, list) else []

    async def legs(self, agent_id: str, zoft_call_id: str) -> list[dict]:
        """Staff call-backs and Dialer legs Zoft made on this call."""
        body = await self._get(f"{self._history(agent_id)}/{zoft_call_id}/legs")
        data = body.get("data") if isinstance(body, dict) else body
        return data if isinstance(data, list) else []

    async def recording_url(self, agent_id: str, zoft_call_id: str) -> str | None:
        """A short-lived link to the call's audio, or None while Zoft has no recording yet."""
        path = f"{self._history(agent_id)}/{zoft_call_id}/public-url"
        try:
            resp = await self._api.get(path)
        except httpx.HTTPError as exc:
            raise ZoftError(f"Zoft did not answer: {exc.__class__.__name__}") from exc
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise ZoftError(f"Zoft answered {resp.status_code} for the recording link")
        data = (resp.json() or {}).get("data") or {}
        url = str(data.get("publicUrl") or "").strip()
        return url or None

    async def download(self, url: str, max_bytes: int) -> bytes:
        if not url.startswith("https://"):
            raise ZoftError("Recording link is not https")
        chunks: list[bytes] = []
        size = 0
        try:
            async with self._files.stream("GET", url) as resp:
                if resp.status_code >= 400:
                    raise ZoftError(f"Recording download answered {resp.status_code}")
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise ZoftError(f"Recording is larger than {max_bytes // (1024 * 1024)} MB")
                    chunks.append(chunk)
        except httpx.HTTPError as exc:
            raise ZoftError(f"Recording download failed: {exc.__class__.__name__}") from exc
        return b"".join(chunks)

    async def enquiry_rows(self, known: set[str]) -> list[dict]:
        """Table rows newest first. Stops after the first page whose rows are all already known."""
        rows: list[dict] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            params = {"tableId": self.table, "projectId": self.project, "limit": PAGE_SIZE}
            if cursor:
                params["cursor"] = cursor
            body = await self._get("/v1/records", params)
            page = body.get("data") or []
            rows.extend(page)
            cursor = body.get("next")
            if not cursor or not page or all(r.get("id") in known for r in page):
                break
        return rows


def cells(row: dict) -> dict[str, Any]:
    """A Zoft table row's cells by column name."""
    out: dict[str, Any] = {}
    for cell in (row.get("cells") or {}).values():
        if isinstance(cell, dict) and cell.get("fieldName"):
            out[str(cell["fieldName"])] = cell.get("value")
    return out
