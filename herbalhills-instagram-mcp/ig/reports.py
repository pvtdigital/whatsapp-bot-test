"""Version 1 — read-only reporting tools."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from typing import Any

from .config import Settings
from .dates import (InputError, ist_midnight, month_end, month_label, months_between,
                    next_month, now_ist, parse_date, parse_ig_timestamp, parse_month,
                    to_unix, today_ist, windows)
from .graph import GraphClient, MetaError
from .supa import Supabase, SupabaseError

log = logging.getLogger("ig.reports")

MEDIA_FIELDS = ("id,caption,media_type,media_product_type,timestamp,permalink,"
                "like_count,comments_count")
# Insights asked for every post/reel. Old metric names (impressions, plays) were
# retired by Meta in 2025; "views" replaces both.
MEDIA_INSIGHT_METRICS = ["reach", "views", "saved", "shares"]
ACCOUNT_METRICS = {
    "reach": ["reach"],
    "views": ["views"],
    "profile_visits": ["profile_views"],
    "website_clicks": ["website_clicks", "profile_links_taps"],
}
# Meta keeps account insights for about 2 years.
INSIGHTS_MAX_AGE_DAYS = 730


def _int(v: Any) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def media_kind(item: dict[str, Any]) -> str:
    """post / reel / story, as the dashboard counts them."""
    product = (item.get("media_product_type") or "").upper()
    if product == "REELS":
        return "reel"
    if product == "STORY":
        return "story"
    return "post"


class Reports:
    def __init__(self, settings: Settings, graph: GraphClient, supa: Supabase):
        self.s = settings
        self.g = graph
        self.db = supa

    # ------------------------------------------------------------------ helpers
    async def _account_total(self, metric: str, start: datetime, end: datetime) -> int | None:
        """Sum one total_value account metric over [start, end) in ≤30-day windows."""
        total = 0
        for a, b in windows(start, end, 30):
            payload = await self.g.get(
                f"{self.s.ig_user_id}/insights", metric=metric, period="day",
                metric_type="total_value", since=to_unix(a), until=to_unix(b))
            for row in payload.get("data", []):
                total += _int((row.get("total_value") or {}).get("value")) or 0
        return total

    async def _account_metric(self, names: list[str], start: datetime, end: datetime) -> tuple[int | None, str | None]:
        """Try metric names in order (Meta renames metrics); return (value, name used)."""
        for name in names:
            try:
                return await self._account_total(name, start, end), name
            except MetaError as exc:
                if exc.kind in {"token_invalid", "token_missing", "rate_limited", "network"}:
                    raise
                log.info("Account metric %s not available: %s", name, exc.message)
        return None, None

    async def _media_insights(self, media_id: str) -> dict[str, int | None]:
        out: dict[str, int | None] = {m: None for m in MEDIA_INSIGHT_METRICS}

        def absorb(payload: dict[str, Any]) -> None:
            for row in payload.get("data", []):
                vals = row.get("values") or []
                val = vals[0].get("value") if vals else (row.get("total_value") or {}).get("value")
                out[row.get("name")] = _int(val)

        try:
            absorb(await self.g.get(f"{media_id}/insights", metric=",".join(MEDIA_INSIGHT_METRICS)))
        except MetaError as exc:
            if exc.kind in {"token_invalid", "token_missing", "rate_limited", "network"}:
                raise
            # One unsupported metric fails the whole call; ask one by one.
            for m in MEDIA_INSIGHT_METRICS:
                try:
                    absorb(await self.g.get(f"{media_id}/insights", metric=m))
                except MetaError as inner:
                    if inner.kind in {"token_invalid", "rate_limited"}:
                        raise
        return out

    async def list_media(self, start: date, end_exclusive: date) -> list[dict[str, Any]]:
        """Feed posts and reels published in [start, end) IST, newest first."""
        start_dt = ist_midnight(start)
        end_dt = ist_midnight(end_exclusive)
        items: list[dict[str, Any]] = []

        def too_old(item: dict[str, Any]) -> bool:
            return parse_ig_timestamp(item["timestamp"]) < start_dt

        async for item in self.g.paginate(f"{self.s.ig_user_id}/media",
                                          {"fields": MEDIA_FIELDS, "limit": 50}, stop=too_old,
                                          max_pages=100):
            ts = parse_ig_timestamp(item["timestamp"])
            if ts < end_dt:
                item["_ts"] = ts
                items.append(item)
        return items

    async def enrich(self, items: list[dict[str, Any]], concurrency: int = 4) -> list[dict[str, Any]]:
        sem = asyncio.Semaphore(concurrency)

        async def one(item: dict[str, Any]) -> dict[str, Any]:
            async with sem:
                ins = await self._media_insights(item["id"])
            ts: datetime = item["_ts"]
            caption = (item.get("caption") or "").replace("\n", " ").strip()
            return {
                "id": item["id"],
                "type": media_kind(item),
                "media_type": item.get("media_type"),
                "date": ts.date().isoformat(),
                "time_ist": ts.strftime("%H:%M"),
                "caption": caption[:120] + ("…" if len(caption) > 120 else ""),
                "permalink": item.get("permalink"),
                "reach": ins.get("reach"),
                "views": ins.get("views"),
                "likes": _int(item.get("like_count")),
                "comments": _int(item.get("comments_count")),
                "saves": ins.get("saved"),
                "shares": ins.get("shares"),
            }

        return list(await asyncio.gather(*(one(i) for i in items)))

    async def _stories_in_range(self, start: date, end_exclusive: date) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        if self.s.supabase_configured:
            rows = await self.db.select("ig_stories", {
                "select": "*", "date": f"gte.{start.isoformat()}",
                "and": f"(date.lt.{end_exclusive.isoformat()})", "order": "posted_at.asc"})
        # Stories still live right now may not be saved yet — add them.
        if start <= today_ist() < end_exclusive or start <= today_ist() - timedelta(days=1) < end_exclusive:
            try:
                payload = await self.g.get(f"{self.s.ig_user_id}/stories",
                                           fields="id,timestamp,permalink,media_type")
                known = {r.get("story_id") for r in rows}
                for st in payload.get("data", []):
                    d = parse_ig_timestamp(st["timestamp"]).date()
                    if st["id"] not in known and start <= d < end_exclusive:
                        rows.append({"story_id": st["id"], "date": d.isoformat(),
                                     "permalink": st.get("permalink"), "live": True})
            except MetaError as exc:
                if exc.kind in {"token_invalid", "token_missing"}:
                    raise
        return rows

    async def _snapshots(self, start: date, end: date) -> list[dict[str, Any]]:
        if not self.s.supabase_configured:
            return []
        return await self.db.select("ig_daily_snapshot", {
            "select": "snapshot_date,followers,follows,media_count,reach_day,views_day",
            "snapshot_date": f"gte.{start.isoformat()}",
            "and": f"(snapshot_date.lte.{end.isoformat()})",
            "order": "snapshot_date.asc"})

    # ------------------------------------------------------------------ tools
    async def get_account_monthly(self, start_month: str, end_month: str) -> dict[str, Any]:
        months = months_between(start_month, end_month)
        today = today_ist()
        first, last = months[0], month_end(months[-1])
        snaps = await self._snapshots(first - timedelta(days=31), min(last, today))
        snap_by_day = {s["snapshot_date"]: s for s in snaps}
        snapshot_start = snaps[0]["snapshot_date"] if snaps else None

        profile = await self.g.get(self.s.ig_user_id, fields="username,followers_count")
        live_followers = _int(profile.get("followers_count"))

        def last_snapshot_on_or_before(d: date, not_before: date) -> int | None:
            cur = d
            while cur >= not_before:
                row = snap_by_day.get(cur.isoformat())
                if row and row.get("followers") is not None:
                    return _int(row["followers"])
                cur -= timedelta(days=1)
            return None

        # Net follower change from Meta (only the last 30 days are available).
        async def meta_follower_change(a: date, b_excl: date) -> int | None:
            floor = today - timedelta(days=29)
            a = max(a, floor)
            b_excl = min(b_excl, today)
            if a >= b_excl:
                return None
            try:
                payload = await self.g.get(
                    f"{self.s.ig_user_id}/insights", metric="follower_count", period="day",
                    since=to_unix(ist_midnight(a)), until=to_unix(ist_midnight(b_excl)))
            except MetaError as exc:
                if exc.kind in {"token_invalid", "token_missing"}:
                    raise
                return None
            vals = [(_int(v.get("value")) or 0) for row in payload.get("data", [])
                    for v in row.get("values", [])]
            return sum(vals) if vals else None

        notes: list[str] = []
        out_months = []
        for m in months:
            m_end = month_end(m)
            row: dict[str, Any] = {"month": month_label(m)}
            if m > today:
                row["note"] = "future month"
                out_months.append(row)
                continue
            is_current = m <= today <= m_end
            followers_end = live_followers if is_current else last_snapshot_on_or_before(m_end, m)
            prev_end = last_snapshot_on_or_before(m - timedelta(days=1), m - timedelta(days=31))
            change, change_source = None, None
            if followers_end is not None and prev_end is not None:
                change, change_source = followers_end - prev_end, "snapshots"
            else:
                partial = await meta_follower_change(m, next_month(m))
                if partial is not None and m >= today - timedelta(days=29):
                    change, change_source = partial, "meta_follower_count"
                elif partial is not None:
                    change, change_source = partial, "meta_follower_count_partial_last_30_days"
            row["followers_end"] = followers_end
            row["followers_source"] = ("live" if is_current else "snapshot") if followers_end is not None else None
            row["follower_change"] = change
            row["follower_change_source"] = change_source

            start_dt = ist_midnight(m)
            end_dt = min(ist_midnight(next_month(m)), now_ist())
            if (today - m_end).days > INSIGHTS_MAX_AGE_DAYS:
                row["note"] = "older than Meta keeps insights (~2 years)"
                out_months.append(row)
                continue
            for key, names in ACCOUNT_METRICS.items():
                value, used = await self._account_metric(names, start_dt, end_dt)
                row[key] = value
                if value is None:
                    notes.append(f"{row['month']}: {key} not available from Meta.")
            if is_current:
                row["note"] = f"month in progress (up to {now_ist():%Y-%m-%d %H:%M} IST)"
            out_months.append(row)

        if snapshot_start is None:
            notes.append("No daily snapshots saved yet, so end-of-month followers for past months "
                         "are empty. They fill in from the first night the snapshot job runs.")
        notes.append("Reach is unique accounts per ≤30-day window, summed; 31-day months may "
                     "slightly over-count unique reach.")
        return {
            "ok": True,
            "account": profile.get("username"),
            "timezone": "Asia/Kolkata",
            "followers_now": live_followers,
            "snapshot_history_starts": snapshot_start,
            "targets": {"follower_growth_per_month": 400},
            "months": out_months,
            "notes": notes,
        }

    async def get_media_monthly(self, start_month: str, end_month: str) -> dict[str, Any]:
        months = months_between(start_month, end_month)
        start, end_excl = months[0], next_month(months[-1])
        media = await self.enrich(await self.list_media(start, end_excl))
        stories = await self._stories_in_range(start, end_excl)
        out = []
        for m in months:
            label = month_label(m)
            items = [i for i in media if i["date"].startswith(label)]
            st = [s for s in stories if str(s.get("date", "")).startswith(label)]
            posts = [i for i in items if i["type"] == "post"]
            reels = [i for i in items if i["type"] == "reel"]

            def tot(rows, key):
                return sum((r.get(key) or 0) for r in rows)

            out.append({
                "month": label,
                "posts": len(posts),
                "reels": len(reels),
                "stories": len(st),
                "total_likes": tot(items, "likes"),
                "total_comments": tot(items, "comments"),
                "total_saves": tot(items, "saves"),
                "total_shares": tot(items, "shares"),
                "reel_plays": tot(reels, "views"),
                "post_views": tot(posts, "views"),
                "story_views": tot(st, "views"),
                "story_reach": tot(st, "reach"),
            })
        return {
            "ok": True,
            "timezone": "Asia/Kolkata",
            "targets": {"posts": 6, "reels": 6, "stories": 12},
            "months": out,
            "notes": [
                "posts = feed images, videos and carousels; reels = Reels; stories come from "
                "the daily snapshot table (Instagram deletes story data after 24 hours), so "
                "story counts before the snapshot job started will be 0.",
                "reel_plays uses Meta's 'views' metric (the old 'plays' metric was retired).",
            ],
        }

    async def get_top_posts(self, month: str, limit: int = 5) -> dict[str, Any]:
        m = parse_month(month)
        limit = max(1, min(int(limit or 5), 25))
        media = await self.enrich(await self.list_media(m, next_month(m)))
        ranked = sorted(media, key=lambda r: (r.get("reach") or 0, r.get("views") or 0), reverse=True)
        return {
            "ok": True,
            "month": month_label(m),
            "ranked_by": "reach (then views)",
            "total_posts_and_reels": len(media),
            "best": ranked[:limit],
            "worst": list(reversed(ranked[-limit:])) if len(ranked) > limit else [],
        }

    async def get_followers_history(self, start_date: str, end_date: str) -> dict[str, Any]:
        a, b = parse_date(start_date), parse_date(end_date)
        if b < a:
            raise InputError("end_date is before start_date.")
        if (b - a).days > 800:
            raise InputError("Please ask for at most ~2 years at a time.")
        rows = await self._snapshots(a, b)
        days = [{"date": r["snapshot_date"], "followers": _int(r.get("followers")),
                 "follows": _int(r.get("follows")), "media_count": _int(r.get("media_count")),
                 "reach_day": _int(r.get("reach_day")), "views_day": _int(r.get("views_day"))}
                for r in rows]
        change = None
        if len(days) >= 2 and days[0]["followers"] is not None and days[-1]["followers"] is not None:
            change = days[-1]["followers"] - days[0]["followers"]
        return {"ok": True, "timezone": "Asia/Kolkata", "days": days, "count": len(days),
                "follower_change": change,
                "notes": [] if days else ["No snapshots in this range yet. The job saves one "
                                          "every night at 23:30 IST."]}

    async def health_check(self) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        def add(name: str, ok: bool, detail: str, fix: str = "") -> None:
            checks.append({"check": name, "ok": ok, "detail": detail, **({"how_to_fix": fix} if fix and not ok else {})})

        missing = self.s.missing()
        add("Railway variables", not missing,
            "All required variables are set." if not missing else f"Missing: {', '.join(missing)}",
            "Add the missing names in Railway → your service → Variables, then redeploy.")

        account_ok = False
        if self.s.ig_access_token:
            try:
                prof = await self.g.get(self.s.ig_user_id, fields="username,followers_count,media_count")
                account_ok = True
                add("Read Instagram account", True,
                    f"@{prof.get('username')} — {prof.get('followers_count')} followers, "
                    f"{prof.get('media_count')} posts.")
                if prof.get("username") != "herbalhillscompany":
                    add("Correct account", False, f"Token reads @{prof.get('username')}, "
                        "expected @herbalhillscompany.", "Check IG_USER_ID and the token's Page.")
            except MetaError as exc:
                add("Read Instagram account", False, exc.message, exc.fix)

            try:
                perms = await self.g.get("me/permissions")
                granted = {p["permission"] for p in perms.get("data", []) if p.get("status") == "granted"}
                needed = {"instagram_basic", "instagram_manage_insights", "pages_show_list",
                          "pages_read_engagement", "read_insights", "business_management"}
                if self.s.publishing_enabled:
                    needed.add("instagram_content_publish")
                lacking = sorted(needed - granted)
                add("Token permissions", not lacking,
                    "All needed permissions granted." if not lacking else f"Missing: {', '.join(lacking)}",
                    "Regenerate the System User token with these permissions ticked.")
            except MetaError as exc:
                add("Token permissions", True, "Could not list permissions (normal for some "
                    f"token types): {exc.message}. Other checks cover this.")

            if account_ok:
                try:
                    y = today_ist() - timedelta(days=1)
                    v = await self._account_total("reach", ist_midnight(y), ist_midnight(y + timedelta(days=1)))
                    add("Read insights", True, f"Yesterday's reach: {v}.")
                except MetaError as exc:
                    add("Read insights", False, exc.message, exc.fix)
        else:
            add("Read Instagram account", False, "No token.", "Add IG_ACCESS_TOKEN in Railway.")

        if self.s.supabase_configured:
            for table in ("ig_daily_snapshot", "ig_stories", "ig_post_queue"):
                try:
                    await self.db.select(table, {"select": "*", "limit": "1"})
                    add(f"Supabase table {table}", True, "Reachable.")
                except SupabaseError as exc:
                    add(f"Supabase table {table}", False, exc.message, exc.fix)
            try:
                last = await self.db.select("ig_daily_snapshot", {
                    "select": "snapshot_date", "order": "snapshot_date.desc", "limit": "1"})
                add("Latest daily snapshot", True,
                    f"Last saved: {last[0]['snapshot_date']}" if last else
                    "None yet — the first one is saved tonight at 23:30 IST.")
            except SupabaseError:
                pass

        add("Publishing switch", True,
            "PUBLISHING_ENABLED=true — publishing tools are ON." if self.s.publishing_enabled
            else "PUBLISHING_ENABLED=false — publishing tools are OFF (safe).")

        failed = [c for c in checks if not c["ok"]]
        return {
            "ok": not failed,
            "summary": "Everything works." if not failed else
                       f"{len(failed)} problem(s) found — see how_to_fix.",
            "graph_api_version": self.s.graph_api_version,
            "checks": checks,
        }
