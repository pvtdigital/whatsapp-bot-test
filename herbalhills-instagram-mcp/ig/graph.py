"""Small client for the Instagram Graph API (graph.facebook.com).

- The access token is sent in the Authorization header, never in URLs, so it
  cannot leak into logs or error messages.
- Meta errors are turned into plain-English messages with a suggested fix.
- Rate limits and temporary errors are retried a few times with back-off.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger("ig.graph")

RATE_LIMIT_CODES = {4, 17, 32, 613, 80001, 80002}
TOKEN_CODES = {190, 102, 463, 467}
PERMISSION_CODES = {10, 3, 200, 294}


class MetaError(Exception):
    """An error from Meta, already explained in plain English."""

    def __init__(self, message: str, fix: str = "", code: int | None = None,
                 subcode: int | None = None, kind: str = "meta_error"):
        super().__init__(message)
        self.message = message
        self.fix = fix
        self.code = code
        self.subcode = subcode
        self.kind = kind

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": self.kind,
            "message": self.message,
            "how_to_fix": self.fix,
            "meta_error_code": self.code,
            "meta_error_subcode": self.subcode,
        }


def explain_meta_error(status: int, payload: dict[str, Any]) -> MetaError:
    err = (payload or {}).get("error") or {}
    code = err.get("code")
    sub = err.get("error_subcode")
    raw = str(err.get("error_user_msg") or err.get("message") or f"HTTP {status}")
    if code in TOKEN_CODES or (code is None and status == 401):
        return MetaError(
            "The Instagram access token is expired, revoked or wrong.",
            "Generate a new System User token (Business Settings → System users → "
            "instagram-connector → Generate token, expiry Never) and paste it into "
            "Railway → Variables → IG_ACCESS_TOKEN. See CLAUDE.md 'Renew the token'.",
            code, sub, "token_invalid",
        )
    if code in PERMISSION_CODES or (isinstance(code, int) and 200 <= code <= 299):
        return MetaError(
            f"Meta says a permission is missing: {raw}",
            "Regenerate the System User token and tick all 7 permissions "
            "(instagram_basic, instagram_manage_insights, instagram_content_publish, "
            "pages_show_list, pages_read_engagement, read_insights, business_management). "
            "Also check the Facebook Page is assigned to the system user.",
            code, sub, "permission_missing",
        )
    if code in RATE_LIMIT_CODES or status == 429:
        return MetaError(
            "Meta's rate limit was reached (too many requests in the last hour).",
            "Wait 30–60 minutes and try again. Ask for fewer months at a time.",
            code, sub, "rate_limited",
        )
    if code == 9004 or sub in {2207052, 2207003, 2207020}:
        return MetaError(
            f"Instagram could not download the media: {raw}",
            "Make sure the image/video URL is public (opens in a private browser window), "
            "is a JPEG for images or MP4 (H.264, AAC) for videos, and is not too large.",
            code, sub, "media_rejected",
        )
    if sub == 2207042 or code == 9:
        return MetaError(
            "Instagram's publishing limit was reached (max ~50 posts per 24 hours).",
            "Wait until tomorrow and try again.", code, sub, "publish_limit",
        )
    if isinstance(sub, int) and 2207000 <= sub <= 2207999:
        return MetaError(
            f"Instagram rejected the media: {raw}",
            "Check the format: images JPEG, aspect ratio 4:5 to 1.91:1; reels MP4 "
            "3–90 seconds, 9:16; stories 9:16.", code, sub, "media_rejected",
        )
    if status >= 500:
        return MetaError("Meta's servers had a temporary problem.",
                         "Try again in a few minutes.", code, sub, "meta_unavailable")
    return MetaError(f"Meta returned an error: {raw}",
                     "If this keeps happening, run health_check.", code, sub)


class GraphClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None,
                 max_retries: int = 3, retry_base_seconds: float = 2.0):
        self.settings = settings
        self.max_retries = max_retries
        self.retry_base_seconds = retry_base_seconds
        self._client = httpx.AsyncClient(
            base_url=settings.graph_base,
            timeout=httpx.Timeout(60.0, connect=15.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        if not self.settings.ig_access_token:
            raise MetaError(
                "IG_ACCESS_TOKEN is not set.",
                "Add IG_ACCESS_TOKEN in Railway → your service → Variables.",
                kind="token_missing",
            )
        return {"Authorization": f"Bearer {self.settings.ig_access_token}"}

    async def request(self, method: str, path: str, params: dict[str, Any] | None = None,
                      data: dict[str, Any] | None = None) -> dict[str, Any]:
        path = path if path.startswith("http") else "/" + path.lstrip("/")
        attempt = 0
        while True:
            attempt += 1
            try:
                resp = await self._client.request(method, path, params=params, data=data,
                                                  headers=self._headers())
            except httpx.HTTPError as exc:
                if attempt <= self.max_retries:
                    await asyncio.sleep(self.retry_base_seconds * attempt)
                    continue
                raise MetaError("Could not reach Meta (network problem).",
                                "Try again in a few minutes.", kind="network") from exc
            try:
                payload = resp.json()
            except ValueError:
                payload = {}
            if resp.status_code < 400 and "error" not in payload:
                return payload
            err = explain_meta_error(resp.status_code, payload)
            transient = bool((payload.get("error") or {}).get("is_transient"))
            retryable = err.kind in {"rate_limited", "meta_unavailable"} or transient
            log.warning("Meta error on %s %s: kind=%s code=%s sub=%s (attempt %s)",
                        method, path.split("?")[0], err.kind, err.code, err.subcode, attempt)
            if retryable and attempt <= self.max_retries:
                await asyncio.sleep(self.retry_base_seconds * (2 ** (attempt - 1)))
                continue
            raise err

    async def get(self, path: str, **params: Any) -> dict[str, Any]:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, **data: Any) -> dict[str, Any]:
        return await self.request("POST", path, data=data)

    async def paginate(self, path: str, params: dict[str, Any], stop=None, max_pages: int = 50):
        """Yield items across pages. `stop(item)` returning True ends early."""
        payload = await self.get(path, **params)
        pages = 0
        while True:
            for item in payload.get("data", []):
                if stop and stop(item):
                    return
                yield item
            nxt = (payload.get("paging") or {}).get("next")
            pages += 1
            if not nxt or pages >= max_pages:
                return
            # The "next" URL from Meta may contain the token: strip it, we use headers.
            url = httpx.URL(nxt)
            q = {k: v for k, v in url.params.multi_items() if k != "access_token"}
            payload = await self.request("GET", str(url.copy_with(query=None)), params=q)
