"""Version 2 — publishing and scheduling.

Safety:
- Every acting tool refuses unless PUBLISHING_ENABLED=true.
- Every acting tool returns a PREVIEW first and only acts when called again
  with confirm=true.
- This module never deletes Instagram posts.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import IST, Settings
from .dates import InputError, now_ist, parse_ist_datetime
from .graph import GraphClient, MetaError
from .supa import Supabase, SupabaseError

log = logging.getLogger("ig.publishing")

POST_TYPES = {"image", "carousel", "reel", "story"}
VIDEO_EXT = {"mp4", "mov", "m4v"}
IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "heic"}
MAX_CAPTION = 2200
MAX_HASHTAGS = 30
MAX_FILE_BYTES = 100 * 1024 * 1024
UNSUPPORTED = ("Not possible through Instagram's API: the Instagram music library, "
               "stickers (polls, questions, links, countdowns), filters, and tagging "
               "products. Add those in the Instagram app if needed.")

DISABLED_MSG = {
    "ok": False,
    "error": "publishing_disabled",
    "message": "Publishing is switched OFF (PUBLISHING_ENABLED=false). Nothing was "
               "created, scheduled or posted.",
    "how_to_fix": "Only Vishal can switch it on: Railway → service → Variables → set "
                  "PUBLISHING_ENABLED to true → the service redeploys automatically.",
}


def _kind_of(item: dict[str, Any]) -> str:
    if item.get("kind") in {"image", "video"}:
        return item["kind"]
    name = (item.get("filename") or item.get("url") or "").split("?")[0].lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    ctype = (item.get("content_type") or "").lower()
    if ext in VIDEO_EXT or ctype.startswith("video/"):
        return "video"
    return "image"


def normalise_media(post_type: str, media: Any) -> list[dict[str, Any]]:
    """Accept a URL, a list of URLs, or a list of {url|base64, filename, kind}."""
    if post_type not in POST_TYPES:
        raise InputError("type must be one of: image, carousel, reel, story.")
    if isinstance(media, (str, dict)):
        media = [media]
    if not isinstance(media, list) or not media:
        raise InputError("Please give at least one media item (a public URL or a file).")
    items: list[dict[str, Any]] = []
    for raw in media:
        item = {"url": raw} if isinstance(raw, str) else dict(raw)
        if not item.get("url") and not item.get("base64") and not item.get("storage_path"):
            raise InputError("Each media item needs a 'url' or a 'base64' file with a 'filename'.")
        if item.get("url") and not str(item["url"]).startswith("https://"):
            raise InputError("Media URLs must start with https:// and be publicly reachable.")
        if item.get("base64") and not item.get("filename"):
            raise InputError("A file given as base64 also needs a filename, e.g. photo.jpg.")
        item["kind"] = _kind_of(item)
        items.append(item)
    n = len(items)
    if post_type == "image" and (n != 1 or items[0]["kind"] != "image"):
        raise InputError("An image post needs exactly 1 image.")
    if post_type == "reel" and (n != 1 or items[0]["kind"] != "video"):
        raise InputError("A reel needs exactly 1 video (MP4).")
    if post_type == "story" and n != 1:
        raise InputError("A story needs exactly 1 image or video.")
    if post_type == "carousel" and not 2 <= n <= 10:
        raise InputError("A carousel needs 2 to 10 images/videos.")
    return items


def check_caption(caption: str | None, post_type: str) -> list[str]:
    warnings = []
    caption = caption or ""
    if len(caption) > MAX_CAPTION:
        raise InputError(f"Caption is {len(caption)} characters; Instagram allows {MAX_CAPTION}.")
    if caption.count("#") > MAX_HASHTAGS:
        raise InputError(f"Caption has {caption.count('#')} hashtags; Instagram allows {MAX_HASHTAGS}.")
    if post_type == "story" and caption:
        warnings.append("Stories do not show captions; the caption will be ignored.")
    return warnings


def _preview(post_type: str, items: list[dict[str, Any]], caption: str | None,
             publish_at: datetime | None, action: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "ok": True,
        "preview": True,
        "action": action,
        "type": post_type,
        "media": [{"kind": i["kind"], "source": i.get("url") or i.get("filename")
                   or i.get("storage_path")} for i in items],
        "caption": caption or "",
        "caption_length": len(caption or ""),
        "publish_at_ist": publish_at.strftime("%Y-%m-%d %H:%M IST") if publish_at else "immediately",
        "warnings": check_caption(caption, post_type),
        "next_step": "Show this preview to Vishal. If he approves, call the same tool again "
                     "with exactly the same values plus confirm=true.",
        "note": UNSUPPORTED,
        **(extra or {}),
    }


class Publisher:
    def __init__(self, settings: Settings, graph: GraphClient, supa: Supabase,
                 poll_seconds: float = 5.0, poll_timeout_seconds: float = 600.0):
        self.s = settings
        self.g = graph
        self.db = supa
        self.poll_seconds = poll_seconds
        self.poll_timeout_seconds = poll_timeout_seconds
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ media storage
    async def _store_files(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Upload base64 files to Supabase Storage; keep URLs as they are."""
        stored = []
        for item in items:
            if item.get("base64"):
                try:
                    data = base64.b64decode(item["base64"], validate=False)
                except (binascii.Error, ValueError) as exc:
                    raise InputError(f"File {item['filename']} is not valid base64.") from exc
                if len(data) > MAX_FILE_BYTES:
                    raise InputError(f"File {item['filename']} is larger than 100 MB.")
                up = await self.db.upload(data, item["filename"], item.get("content_type"))
                stored.append({"kind": item["kind"], "url": up["public_url"],
                               "storage_path": up["path"], "filename": item["filename"]})
            else:
                stored.append({k: item[k] for k in ("kind", "url", "storage_path", "filename") if item.get(k)})
        return stored

    # ------------------------------------------------------------ Instagram calls
    async def _wait_ready(self, container_id: str) -> None:
        waited = 0.0
        while True:
            st = await self.g.get(container_id, fields="status_code,status")
            code = st.get("status_code")
            if code in (None, "FINISHED", "PUBLISHED"):
                return
            if code in ("ERROR", "EXPIRED"):
                raise MetaError(f"Instagram could not process the media ({st.get('status') or code}).",
                                "Check format: images JPEG; videos MP4 (H.264/AAC), reels 3–90 s "
                                "at 9:16; and that the URL is public.", kind="media_rejected")
            if waited >= self.poll_timeout_seconds:
                raise MetaError("Instagram took too long to process the video.",
                                "Try a smaller/shorter video, or try publish_now again later.",
                                kind="media_timeout")
            await asyncio.sleep(self.poll_seconds)
            waited += self.poll_seconds

    async def _container(self, item: dict[str, Any], **extra: Any) -> str:
        key = "video_url" if item["kind"] == "video" else "image_url"
        res = await self.g.post(f"{self.s.ig_user_id}/media", **{key: item["url"]}, **extra)
        return res["id"]

    async def publish_to_instagram(self, post_type: str, items: list[dict[str, Any]],
                                   caption: str | None) -> dict[str, Any]:
        caption = caption or ""
        if post_type == "image":
            cid = await self._container(items[0], caption=caption)
        elif post_type == "reel":
            cid = await self._container(items[0], media_type="REELS", caption=caption,
                                        share_to_feed="true")
        elif post_type == "story":
            cid = await self._container(items[0], media_type="STORIES")
        else:  # carousel
            children = []
            for it in items:
                extra = {"is_carousel_item": "true"}
                if it["kind"] == "video":
                    extra["media_type"] = "VIDEO"
                children.append(await self._container(it, **extra))
            for ch in children:
                await self._wait_ready(ch)
            cid = (await self.g.post(f"{self.s.ig_user_id}/media", media_type="CAROUSEL",
                                     children=",".join(children), caption=caption))["id"]
        await self._wait_ready(cid)
        published = await self.g.post(f"{self.s.ig_user_id}/media_publish", creation_id=cid)
        media_id = published["id"]
        permalink = None
        try:
            permalink = (await self.g.get(media_id, fields="permalink")).get("permalink")
        except MetaError:
            pass
        return {"ig_media_id": media_id, "ig_permalink": permalink}

    # ------------------------------------------------------------ queue helpers
    async def _get_row(self, post_id: str) -> dict[str, Any]:
        rows = await self.db.select("ig_post_queue", {"select": "*", "id": f"eq.{post_id}"})
        if not rows:
            raise InputError(f"No queued post with id {post_id}. Use list_scheduled_posts to see ids.")
        return rows[0]

    async def _run_row(self, row: dict[str, Any]) -> dict[str, Any]:
        """Publish one queue row and record the result."""
        claimed = await self.db.update("ig_post_queue", {"id": row["id"], "status": row["status"]},
                                       {"status": "publishing", "attempts": (row.get("attempts") or 0) + 1,
                                        "updated_at": datetime.now(timezone.utc).isoformat()})
        if not claimed:
            return {"ok": False, "id": row["id"], "message": "This post is already being handled."}
        try:
            result = await self.publish_to_instagram(row["post_type"], row["media"], row.get("caption"))
        except (MetaError, InputError) as exc:
            msg = exc.message if isinstance(exc, MetaError) else str(exc)
            fix = getattr(exc, "fix", "")
            await self.db.update("ig_post_queue", {"id": row["id"]}, {
                "status": "failed", "error": f"{msg} {fix}".strip(),
                "updated_at": datetime.now(timezone.utc).isoformat()})
            log.error("Post %s failed: %s", row["id"], msg)
            return {"ok": False, "id": row["id"], "status": "failed", "message": msg, "how_to_fix": fix}
        now = datetime.now(timezone.utc).isoformat()
        await self.db.update("ig_post_queue", {"id": row["id"]}, {
            "status": "posted", "error": None, "posted_at": now, "updated_at": now, **result})
        paths = [m["storage_path"] for m in row["media"] if m.get("storage_path")]
        try:
            await self.db.delete_objects(paths)
        except SupabaseError as exc:
            log.warning("Posted, but could not delete stored files: %s", exc.message)
        log.info("Post %s published: %s", row["id"], result.get("ig_permalink"))
        return {"ok": True, "id": row["id"], "status": "posted", **result}

    # ------------------------------------------------------------ tools
    async def create_post(self, post_type: str, media: Any, caption: str | None,
                          confirm: bool) -> dict[str, Any]:
        if not self.s.publishing_enabled:
            return DISABLED_MSG
        items = normalise_media(post_type, media)
        check_caption(caption, post_type)
        if not confirm:
            return _preview(post_type, items, caption, None, "publish immediately")
        stored = await self._store_files(items)
        row = (await self.db.insert("ig_post_queue", {
            "post_type": post_type, "media": stored, "caption": caption or "",
            "publish_at": now_ist().isoformat(), "status": "scheduled", "source": "create_post"}))[0]
        return await self._run_row(row)

    async def schedule_post(self, post_type: str, media: Any, caption: str | None,
                            publish_at_ist: str, confirm: bool) -> dict[str, Any]:
        if not self.s.publishing_enabled:
            return DISABLED_MSG
        items = normalise_media(post_type, media)
        check_caption(caption, post_type)
        when = parse_ist_datetime(publish_at_ist)
        if when < now_ist() + timedelta(minutes=5):
            raise InputError("publish_at_ist must be at least 5 minutes in the future. "
                             "For right now, use create_post.")
        if not confirm:
            return _preview(post_type, items, caption, when, "schedule",
                            {"queue_note": "The queue is checked every 10 minutes, so the post "
                                           "goes live within 10 minutes after this time."})
        stored = await self._store_files(items)
        row = (await self.db.insert("ig_post_queue", {
            "post_type": post_type, "media": stored, "caption": caption or "",
            "publish_at": when.isoformat(), "status": "scheduled", "source": "schedule_post"}))[0]
        return {"ok": True, "scheduled": True, "id": row["id"],
                "publish_at_ist": when.strftime("%Y-%m-%d %H:%M IST")}

    async def list_scheduled_posts(self, status: str = "scheduled", limit: int = 50) -> dict[str, Any]:
        status = (status or "scheduled").lower()
        allowed = {"scheduled", "posted", "failed", "cancelled", "publishing", "all"}
        if status not in allowed:
            raise InputError(f"status must be one of: {', '.join(sorted(allowed))}.")
        params = {"select": "id,post_type,caption,publish_at,status,error,ig_permalink,posted_at,"
                            "media,created_at,updated_at",
                  "order": "publish_at.asc" if status == "scheduled" else "publish_at.desc",
                  "limit": str(max(1, min(int(limit or 50), 200)))}
        if status != "all":
            params["status"] = f"eq.{status}"
        rows = await self.db.select("ig_post_queue", params)
        for r in rows:
            try:
                r["publish_at_ist"] = datetime.fromisoformat(r["publish_at"]).astimezone(IST).strftime("%Y-%m-%d %H:%M IST")
            except (TypeError, ValueError, KeyError):
                pass
            r["media_count"] = len(r.pop("media") or [])
        return {"ok": True, "publishing_enabled": self.s.publishing_enabled,
                "status": status, "count": len(rows), "posts": rows}

    async def update_scheduled_post(self, post_id: str, caption: str | None, publish_at_ist: str | None,
                                    post_type: str | None, media: Any, confirm: bool) -> dict[str, Any]:
        if not self.s.publishing_enabled:
            return DISABLED_MSG
        row = await self._get_row(post_id)
        if row["status"] not in {"scheduled", "failed"}:
            raise InputError(f"This post is '{row['status']}' and can no longer be edited.")
        new_type = post_type or row["post_type"]
        items = normalise_media(new_type, media) if media is not None else row["media"]
        if media is None and post_type:
            normalise_media(new_type, row["media"])
        new_caption = row.get("caption") if caption is None else caption
        check_caption(new_caption, new_type)
        when = parse_ist_datetime(publish_at_ist) if publish_at_ist else \
            datetime.fromisoformat(row["publish_at"]).astimezone(IST)
        if publish_at_ist and when < now_ist() + timedelta(minutes=5):
            raise InputError("publish_at_ist must be at least 5 minutes in the future.")
        if not confirm:
            return _preview(new_type, items, new_caption, when, f"update post {post_id}")
        values: dict[str, Any] = {"post_type": new_type, "caption": new_caption or "",
                                  "publish_at": when.isoformat(), "status": "scheduled", "error": None,
                                  "updated_at": datetime.now(timezone.utc).isoformat()}
        old_paths: list[str] = []
        if media is not None:
            values["media"] = await self._store_files(items)
            old_paths = [m["storage_path"] for m in row["media"] if m.get("storage_path")]
        await self.db.update("ig_post_queue", {"id": post_id}, values)
        if old_paths:
            try:
                await self.db.delete_objects(old_paths)
            except SupabaseError:
                pass
        return {"ok": True, "updated": True, "id": post_id,
                "publish_at_ist": when.strftime("%Y-%m-%d %H:%M IST")}

    async def cancel_scheduled_post(self, post_id: str, confirm: bool) -> dict[str, Any]:
        if not self.s.publishing_enabled:
            return DISABLED_MSG
        row = await self._get_row(post_id)
        if row["status"] not in {"scheduled", "failed"}:
            raise InputError(f"This post is '{row['status']}' and cannot be cancelled. "
                             "(This connector never deletes live Instagram posts.)")
        if not confirm:
            return {"ok": True, "preview": True, "action": f"cancel post {post_id}",
                    "type": row["post_type"], "caption": row.get("caption"),
                    "publish_at": row["publish_at"],
                    "next_step": "Call again with confirm=true to cancel it."}
        await self.db.update("ig_post_queue", {"id": post_id}, {
            "status": "cancelled", "updated_at": datetime.now(timezone.utc).isoformat()})
        paths = [m["storage_path"] for m in row["media"] if m.get("storage_path")]
        try:
            await self.db.delete_objects(paths)
        except SupabaseError:
            pass
        return {"ok": True, "cancelled": True, "id": post_id}

    async def publish_now(self, post_id: str, confirm: bool) -> dict[str, Any]:
        if not self.s.publishing_enabled:
            return DISABLED_MSG
        row = await self._get_row(post_id)
        if row["status"] not in {"scheduled", "failed"}:
            raise InputError(f"This post is '{row['status']}', so it cannot be published now.")
        if not confirm:
            return _preview(row["post_type"], row["media"], row.get("caption"), None,
                            f"publish queued post {post_id} now")
        return await self._run_row(row)

    async def process_due(self) -> list[dict[str, Any]]:
        """Called every 10 minutes by the scheduler."""
        if not self.s.publishing_enabled or not self.s.supabase_configured:
            return []
        async with self._lock:
            rows = await self.db.select("ig_post_queue", {
                "select": "*", "status": "eq.scheduled",
                "publish_at": f"lte.{datetime.now(timezone.utc).isoformat()}",
                "order": "publish_at.asc", "limit": "10"})
            return [await self._run_row(r) for r in rows]
