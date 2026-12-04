"""Background jobs (run inside the same Railway service).

- daily_snapshot   — 23:30 IST: followers + today's reach/views → ig_daily_snapshot,
                     and all live stories → ig_stories.
- capture_stories  — every 3 hours: refresh live stories' metrics (stories vanish
                     after 24 h, so we save them while they still exist).
- process_queue    — every 10 minutes: publish due scheduled posts
                     (only when PUBLISHING_ENABLED=true).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from .config import IST, Settings
from .dates import ist_midnight, now_ist, parse_ig_timestamp, to_unix, today_ist
from .graph import GraphClient, MetaError
from .supa import Supabase, SupabaseError

log = logging.getLogger("ig.jobs")

STORY_METRICS = ["reach", "views", "replies", "shares", "total_interactions"]


def _int(v: Any) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


async def _story_insights(g: GraphClient, story_id: str) -> dict[str, int | None]:
    out: dict[str, int | None] = {}

    def absorb(payload: dict[str, Any]) -> None:
        for row in payload.get("data", []):
            if row.get("name") == "navigation":
                for b in ((row.get("total_value") or {}).get("breakdowns") or []):
                    for r in b.get("results", []):
                        action = (r.get("dimension_values") or [""])[0]
                        out[action] = _int(r.get("value"))
                continue
            vals = row.get("values") or []
            val = vals[0].get("value") if vals else (row.get("total_value") or {}).get("value")
            out[row.get("name")] = _int(val)

    try:
        absorb(await g.get(f"{story_id}/insights", metric=",".join(STORY_METRICS)))
    except MetaError as exc:
        if exc.kind in {"token_invalid", "token_missing", "rate_limited"}:
            raise
        for m in STORY_METRICS:
            try:
                absorb(await g.get(f"{story_id}/insights", metric=m))
            except MetaError:
                pass
    try:
        absorb(await g.get(f"{story_id}/insights", metric="navigation",
                           breakdown="story_navigation_action_type"))
    except MetaError as exc:
        if exc.kind in {"token_invalid", "token_missing"}:
            raise
    return out


async def capture_stories(s: Settings, g: GraphClient, db: Supabase) -> int:
    """Save every live story with its current metrics. Returns how many."""
    payload = await g.get(f"{s.ig_user_id}/stories",
                          fields="id,media_type,timestamp,permalink,caption")
    rows = []
    for st in payload.get("data", []):
        ins = await _story_insights(g, st["id"])
        ts = parse_ig_timestamp(st["timestamp"])
        rows.append({
            "story_id": st["id"],
            "date": ts.date().isoformat(),
            "posted_at": ts.isoformat(),
            "media_type": st.get("media_type"),
            "permalink": st.get("permalink"),
            "caption": (st.get("caption") or "")[:500] or None,
            "reach": ins.get("reach"),
            "views": ins.get("views"),
            "replies": ins.get("replies"),
            "shares": ins.get("shares"),
            "total_interactions": ins.get("total_interactions"),
            "exits": ins.get("tap_exit"),
            "taps_forward": ins.get("tap_forward"),
            "taps_back": ins.get("tap_back"),
            "swipes_forward": ins.get("swipe_forward"),
            "captured_at": datetime.now(timezone.utc).isoformat(),
        })
    if rows:
        await db.insert("ig_stories", rows, upsert_on="story_id")
    log.info("Captured %s live stories", len(rows))
    return len(rows)


async def daily_snapshot(s: Settings, g: GraphClient, db: Supabase) -> dict[str, Any]:
    prof = await g.get(s.ig_user_id, fields="followers_count,follows_count,media_count")
    today = today_ist()
    since, until = to_unix(ist_midnight(today)), to_unix(now_ist())
    day: dict[str, int | None] = {"reach": None, "views": None}
    for metric in day:
        try:
            p = await g.get(f"{s.ig_user_id}/insights", metric=metric, period="day",
                            metric_type="total_value", since=since, until=until)
            for row in p.get("data", []):
                day[metric] = _int((row.get("total_value") or {}).get("value"))
        except MetaError as exc:
            if exc.kind in {"token_invalid", "token_missing"}:
                raise
            log.warning("Snapshot: %s not available: %s", metric, exc.message)
    row = {
        "snapshot_date": today.isoformat(),
        "followers": _int(prof.get("followers_count")),
        "follows": _int(prof.get("follows_count")),
        "media_count": _int(prof.get("media_count")),
        "reach_day": day["reach"],
        "views_day": day["views"],
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.insert("ig_daily_snapshot", row, upsert_on="snapshot_date")
    stories = await capture_stories(s, g, db)
    log.info("Daily snapshot saved for %s (followers=%s, stories=%s)",
             row["snapshot_date"], row["followers"], stories)
    return {**row, "stories_saved": stories}


def build_scheduler(s: Settings, g: GraphClient, db: Supabase, publisher) -> AsyncIOScheduler:
    sched = AsyncIOScheduler(timezone=IST)

    async def safe(name: str, coro_fn) -> None:
        try:
            await coro_fn()
        except (MetaError, SupabaseError) as exc:
            log.error("Job %s failed: %s — %s", name, exc.message, getattr(exc, "fix", ""))
        except Exception:  # never let a job crash the server
            log.exception("Job %s crashed", name)

    sched.add_job(safe, CronTrigger(hour=23, minute=30, timezone=IST),
                  args=["daily_snapshot", lambda: daily_snapshot(s, g, db)],
                  id="daily_snapshot", misfire_grace_time=3600, coalesce=True)
    sched.add_job(safe, CronTrigger(hour="2,5,8,11,14,17,20", minute=15, timezone=IST),
                  args=["capture_stories", lambda: capture_stories(s, g, db)],
                  id="capture_stories", misfire_grace_time=1800, coalesce=True)
    sched.add_job(safe, IntervalTrigger(minutes=10),
                  args=["process_queue", publisher.process_due],
                  id="process_queue", misfire_grace_time=300, coalesce=True, max_instances=1)
    return sched
