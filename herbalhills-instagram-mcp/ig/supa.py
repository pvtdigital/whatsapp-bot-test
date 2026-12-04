"""Tiny Supabase client (REST + Storage) using httpx.

Only touches tables that start with `ig_` and the `ig-media` storage bucket.
"""
from __future__ import annotations

import logging
import mimetypes
import uuid
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger("ig.supa")


class SupabaseError(Exception):
    def __init__(self, message: str, fix: str = ""):
        super().__init__(message)
        self.message = message
        self.fix = fix

    def as_dict(self) -> dict[str, Any]:
        return {"ok": False, "error": "supabase_error", "message": self.message,
                "how_to_fix": self.fix}


class Supabase:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.bucket = settings.storage_bucket
        self._client = httpx.AsyncClient(
            base_url=settings.supabase_url or "http://supabase.invalid",
            timeout=httpx.Timeout(120.0, connect=15.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        if not self.settings.supabase_configured:
            raise SupabaseError("Supabase is not configured.",
                                "Add SUPABASE_URL and SUPABASE_KEY in Railway → Variables.")
        h = {"apikey": self.settings.supabase_key,
             "Authorization": f"Bearer {self.settings.supabase_key}"}
        if extra:
            h.update(extra)
        return h

    async def _call(self, method: str, path: str, **kw: Any) -> httpx.Response:
        headers = self._headers(kw.pop("headers", None))
        try:
            resp = await self._client.request(method, path, headers=headers, **kw)
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not reach Supabase (network problem).",
                                "Check SUPABASE_URL and try again.") from exc
        if resp.status_code >= 400:
            body = resp.text[:300]
            fix = "Check SUPABASE_KEY is the service_role key."
            if "does not exist" in body or resp.status_code == 404:
                fix = "Run sql/001_ig_tables.sql in Supabase → SQL Editor."
            log.warning("Supabase %s %s failed: %s %s", method, path, resp.status_code, body)
            raise SupabaseError(f"Supabase returned {resp.status_code}: {body}", fix)
        return resp

    # ---------- tables ----------
    async def select(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        resp = await self._call("GET", f"/rest/v1/{table}", params=params)
        return resp.json()

    async def insert(self, table: str, rows: list[dict[str, Any]] | dict[str, Any],
                     upsert_on: str | None = None) -> list[dict[str, Any]]:
        prefer = "return=representation"
        params = {}
        if upsert_on:
            prefer += ",resolution=merge-duplicates"
            params["on_conflict"] = upsert_on
        resp = await self._call("POST", f"/rest/v1/{table}", json=rows, params=params,
                                headers={"Prefer": prefer, "Content-Type": "application/json"})
        return resp.json()

    async def update(self, table: str, match: dict[str, str], values: dict[str, Any]) -> list[dict[str, Any]]:
        params = {k: f"eq.{v}" for k, v in match.items()}
        resp = await self._call("PATCH", f"/rest/v1/{table}", params=params, json=values,
                                headers={"Prefer": "return=representation",
                                         "Content-Type": "application/json"})
        return resp.json()

    # ---------- storage ----------
    async def upload(self, data: bytes, filename: str, content_type: str | None = None) -> dict[str, str]:
        ext = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
        ctype = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        path = f"queue/{uuid.uuid4().hex}{ext}"
        await self._call("POST", f"/storage/v1/object/{self.bucket}/{path}", content=data,
                         headers={"Content-Type": ctype, "x-upsert": "true"})
        return {"path": path, "public_url": self.public_url(path), "content_type": ctype}

    def public_url(self, path: str) -> str:
        return f"{self.settings.supabase_url}/storage/v1/object/public/{self.bucket}/{path}"

    async def delete_objects(self, paths: list[str]) -> None:
        if not paths:
            return
        await self._call("DELETE", f"/storage/v1/object/{self.bucket}", json={"prefixes": paths},
                         headers={"Content-Type": "application/json"})
