"""Offline tests: Meta and Supabase are faked with httpx.MockTransport."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from urllib.parse import parse_qs

import httpx
import pytest

from ig.config import Settings
from ig.dates import InputError, month_label, now_ist, today_ist
from ig.graph import GraphClient, MetaError, explain_meta_error
from ig.jobs import daily_snapshot
from ig.publishing import Publisher, normalise_media
from ig.reports import Reports, media_kind
from ig.supa import Supabase

IG = "17841403280275472"
TOKEN = "TEST-TOKEN-DO-NOT-LEAK"

BASE = Settings(ig_access_token=TOKEN, ig_user_id=IG, fb_page_id="1", mcp_secret="s3cret",
                supabase_url="https://db.example.co", supabase_key="svc", publishing_enabled=False,
                graph_api_version="v24.0", storage_bucket="ig-media", jobs_enabled=False)


def ts(days_ago: int) -> str:
    return (now_ist() - timedelta(days=days_ago)).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


class FakeMeta:
    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.published = 0
        this_month_day = max(0, today_ist().day - 1)
        self.media = [
            {"id": "m1", "media_type": "VIDEO", "media_product_type": "REELS", "timestamp": ts(0),
             "caption": "Reel one", "permalink": "https://ig/p/m1", "like_count": 10, "comments_count": 2},
            {"id": "m2", "media_type": "IMAGE", "media_product_type": "FEED", "timestamp": ts(min(1, this_month_day)),
             "caption": "Post two", "permalink": "https://ig/p/m2", "like_count": 5, "comments_count": 1},
            {"id": "m3", "media_type": "CAROUSEL_ALBUM", "media_product_type": "FEED", "timestamp": ts(80),
             "caption": "Old post", "permalink": "https://ig/p/m3", "like_count": 1, "comments_count": 0},
        ]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        assert TOKEN not in str(req.url), "token must never be in a URL"
        assert req.headers["authorization"] == f"Bearer {TOKEN}"
        p = req.url.path.removeprefix("/v24.0/")
        q = dict(req.url.params)
        if req.method == "POST":
            form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            if p == f"{IG}/media":
                return httpx.Response(200, json={"id": f"c{len(self.calls)}"})
            if p == f"{IG}/media_publish":
                self.published += 1
                return httpx.Response(200, json={"id": "new123", "_form": form})
        if p == IG:
            return httpx.Response(200, json={"username": "herbalhillscompany", "followers_count": 5000,
                                             "follows_count": 100, "media_count": 300, "id": IG})
        if p == f"{IG}/insights":
            if q["metric"] == "follower_count":
                return httpx.Response(200, json={"data": [{"name": "follower_count", "values": [
                    {"value": 10}, {"value": 5}]}]})
            if q["metric"] == "website_clicks":
                return httpx.Response(400, json={"error": {"code": 100, "message": "metric gone"}})
            return httpx.Response(200, json={"data": [{"name": q["metric"], "total_value": {"value": 100}}]})
        if p == f"{IG}/media":
            return httpx.Response(200, json={"data": self.media})
        if p == f"{IG}/stories":
            return httpx.Response(200, json={"data": [
                {"id": "s1", "media_type": "IMAGE", "timestamp": ts(0), "permalink": "https://ig/s1"}]})
        if p.endswith("/insights"):
            if q.get("metric") == "navigation":
                return httpx.Response(200, json={"data": [{"name": "navigation", "total_value": {
                    "breakdowns": [{"results": [
                        {"dimension_values": ["tap_forward"], "value": 7},
                        {"dimension_values": ["tap_exit"], "value": 3}]}]}}]})
            return httpx.Response(200, json={"data": [
                {"name": m, "values": [{"value": 20}]} for m in q["metric"].split(",")]})
        if p.startswith("c") or p == "new123":
            return httpx.Response(200, json={"status_code": "FINISHED", "permalink": "https://ig/p/new123"})
        if p == "me/permissions":
            return httpx.Response(200, json={"data": [{"permission": x, "status": "granted"} for x in [
                "instagram_basic", "instagram_manage_insights", "pages_show_list",
                "pages_read_engagement", "read_insights", "business_management",
                "instagram_content_publish"]]})
        return httpx.Response(404, json={"error": {"code": 100, "message": f"unknown {p}"}})


class FakeSupabase:
    def __init__(self):
        self.tables: dict[str, list[dict]] = {"ig_daily_snapshot": [], "ig_stories": [], "ig_post_queue": []}
        self.uploads: list[str] = []
        self.deleted: list[str] = []
        self._id = 0

    def _match(self, row: dict, q: dict) -> bool:
        for k, v in q.items():
            if k in {"select", "order", "limit", "and", "on_conflict"}:
                continue
            op, _, val = v.partition(".")
            cell = str(row.get(k))
            if op == "eq" and cell != val:
                return False
            if op == "gte" and cell < val:
                return False
            if op == "lte" and cell > val:
                return False
        return True

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        q = dict(req.url.params)
        if path.startswith("/storage/v1/object/") and req.method == "POST":
            self.uploads.append(path)
            return httpx.Response(200, json={"Key": path})
        if path.startswith("/storage/v1/object/") and req.method == "DELETE":
            self.deleted += json.loads(req.content)["prefixes"]
            return httpx.Response(200, json=[])
        table = path.removeprefix("/rest/v1/")
        rows = self.tables[table]
        if req.method == "GET":
            return httpx.Response(200, json=[r for r in rows if self._match(r, q)])
        if req.method == "POST":
            new = json.loads(req.content)
            new = new if isinstance(new, list) else [new]
            key = q.get("on_conflict")
            out = []
            for r in new:
                if table == "ig_post_queue" and "id" not in r:
                    self._id += 1
                    r = {"id": f"id{self._id}", "attempts": 0, **r}
                if key:
                    rows[:] = [x for x in rows if x.get(key) != r.get(key)]
                rows.append(r)
                out.append(r)
            return httpx.Response(201, json=out)
        if req.method == "PATCH":
            vals = json.loads(req.content)
            hit = [r for r in rows if self._match(r, q)]
            for r in hit:
                r.update(vals)
            return httpx.Response(200, json=hit)
        return httpx.Response(405)


@pytest.fixture
def env():
    meta, db = FakeMeta(), FakeSupabase()

    def make(**overrides):
        s = replace(BASE, **overrides)
        g = GraphClient(s, transport=httpx.MockTransport(meta), retry_base_seconds=0)
        sp = Supabase(s, transport=httpx.MockTransport(db))
        return s, g, sp
    return meta, db, make


# ------------------------------------------------------------------ reports
async def test_media_kind():
    assert media_kind({"media_product_type": "REELS"}) == "reel"
    assert media_kind({"media_product_type": "FEED", "media_type": "IMAGE"}) == "post"
    assert media_kind({"media_product_type": "STORY"}) == "story"


async def test_media_monthly_counts(env):
    meta, db, make = env
    s, g, sp = make()
    db.tables["ig_stories"].append({"story_id": "old", "date": today_ist().replace(day=1).isoformat(),
                                    "views": 50, "reach": 40})
    r = Reports(s, g, sp)
    m = month_label(today_ist())
    out = await r.get_media_monthly(m, m)
    row = out["months"][0]
    assert row["reels"] == 1 and row["posts"] == 1
    assert row["stories"] == 2  # one saved + one live
    assert row["total_likes"] == 15 and row["reel_plays"] == 20
    assert isinstance(row["total_saves"], int)


async def test_account_monthly_with_metric_fallback(env):
    meta, db, make = env
    s, g, sp = make()
    m = month_label(today_ist())
    out = await Reports(s, g, sp).get_account_monthly(m, m)
    row = out["months"][0]
    assert out["account"] == "herbalhillscompany"
    assert row["followers_end"] == 5000 and row["followers_source"] == "live"
    assert row["reach"] >= 100 and row["website_clicks"] >= 100  # fell back to profile_links_taps
    assert row["follower_change"] == 15


async def test_top_posts(env):
    meta, db, make = env
    s, g, sp = make()
    out = await Reports(s, g, sp).get_top_posts(month_label(today_ist()), 1)
    assert len(out["best"]) == 1 and out["best"][0]["permalink"].startswith("https://")


async def test_bad_month():
    with pytest.raises(InputError):
        from ig.dates import parse_month
        parse_month("Nov 2026")


async def test_health_check_all_good(env):
    meta, db, make = env
    s, g, sp = make()
    out = await Reports(s, g, sp).health_check()
    assert out["ok"], out


async def test_health_check_bad_token(env):
    meta, db, make = env
    s, _, sp = make()

    def expired(req):
        return httpx.Response(400, json={"error": {"code": 190, "error_subcode": 463, "message": "expired"}})
    g = GraphClient(s, transport=httpx.MockTransport(expired), retry_base_seconds=0)
    out = await Reports(s, g, sp).health_check()
    assert not out["ok"]
    assert any("expired" in c["detail"] for c in out["checks"])


# ------------------------------------------------------------------ errors
def test_error_translation():
    assert explain_meta_error(400, {"error": {"code": 190}}).kind == "token_invalid"
    assert explain_meta_error(400, {"error": {"code": 10}}).kind == "permission_missing"
    assert explain_meta_error(400, {"error": {"code": 4}}).kind == "rate_limited"
    assert explain_meta_error(400, {"error": {"code": 9004}}).kind == "media_rejected"


async def test_rate_limit_retries_then_succeeds(env):
    meta, db, make = env
    s, _, _ = make()
    n = {"c": 0}

    def flaky(req):
        n["c"] += 1
        if n["c"] < 3:
            return httpx.Response(400, json={"error": {"code": 4, "message": "slow down"}})
        return httpx.Response(200, json={"ok": 1})
    g = GraphClient(s, transport=httpx.MockTransport(flaky), retry_base_seconds=0)
    assert (await g.get("x"))["ok"] == 1


# ------------------------------------------------------------------ jobs
async def test_daily_snapshot(env):
    meta, db, make = env
    s, g, sp = make()
    out = await daily_snapshot(s, g, sp)
    assert out["followers"] == 5000
    assert db.tables["ig_daily_snapshot"][0]["snapshot_date"] == today_ist().isoformat()
    st = db.tables["ig_stories"][0]
    assert st["story_id"] == "s1" and st["taps_forward"] == 7 and st["exits"] == 3
    # Running twice upserts, no duplicates
    await daily_snapshot(s, g, sp)
    assert len(db.tables["ig_daily_snapshot"]) == 1 and len(db.tables["ig_stories"]) == 1


# ------------------------------------------------------------------ publishing
async def test_publishing_refuses_when_off(env):
    meta, db, make = env
    s, g, sp = make(publishing_enabled=False)
    p = Publisher(s, g, sp)
    for coro in [p.create_post("image", "https://x/a.jpg", "hi", True),
                 p.schedule_post("image", "https://x/a.jpg", "hi", "2099-01-01 10:00", True),
                 p.publish_now("id1", True), p.cancel_scheduled_post("id1", True),
                 p.update_scheduled_post("id1", "x", None, None, None, True)]:
        out = await coro
        assert out["error"] == "publishing_disabled"
    assert await p.process_due() == []
    assert meta.published == 0 and not any(r.method == "POST" for r in meta.calls)


async def test_preview_then_confirm(env):
    meta, db, make = env
    s, g, sp = make(publishing_enabled=True)
    p = Publisher(s, g, sp, poll_seconds=0)
    prev = await p.create_post("image", "https://x/a.jpg", "Hello", False)
    assert prev["preview"] and meta.published == 0
    done = await p.create_post("image", "https://x/a.jpg", "Hello", True)
    assert done["ok"] and done["status"] == "posted" and meta.published == 1
    assert done["ig_permalink"] == "https://ig/p/new123"


async def test_schedule_and_queue(env):
    meta, db, make = env
    s, g, sp = make(publishing_enabled=True)
    p = Publisher(s, g, sp, poll_seconds=0)
    when = (now_ist() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")
    import base64
    media = [{"base64": base64.b64encode(b"img").decode(), "filename": "a.jpg"}, "https://x/b.mp4"]
    prev = await p.schedule_post("carousel", media, "Cap", when, False)
    assert prev["preview"] and not db.tables["ig_post_queue"]
    out = await p.schedule_post("carousel", media, "Cap", when, True)
    assert out["scheduled"] and len(db.uploads) == 1
    row = db.tables["ig_post_queue"][0]
    assert row["status"] == "scheduled"
    # Not due yet
    assert await p.process_due() == []
    row["publish_at"] = "2000-01-01T00:00:00+00:00"
    res = await p.process_due()
    assert res[0]["status"] == "posted" and meta.published == 1
    assert db.deleted == [row["media"][0]["storage_path"]]
    listed = await p.list_scheduled_posts("posted")
    assert listed["count"] == 1


async def test_cancel(env):
    meta, db, make = env
    s, g, sp = make(publishing_enabled=True)
    p = Publisher(s, g, sp, poll_seconds=0)
    when = (now_ist() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    out = await p.schedule_post("image", "https://x/a.jpg", "c", when, True)
    assert (await p.cancel_scheduled_post(out["id"], False))["preview"]
    assert (await p.cancel_scheduled_post(out["id"], True))["cancelled"]
    assert db.tables["ig_post_queue"][0]["status"] == "cancelled"


def test_media_validation():
    with pytest.raises(InputError):
        normalise_media("reel", "https://x/a.jpg")
    with pytest.raises(InputError):
        normalise_media("carousel", ["https://x/a.jpg"])
    with pytest.raises(InputError):
        normalise_media("image", "http://insecure/a.jpg")
    assert normalise_media("story", "https://x/a.mp4")[0]["kind"] == "video"


# ------------------------------------------------------------------ HTTP auth
async def test_secret_gate():
    import os
    os.environ.update({"MCP_SECRET": "s3cret", "DISABLE_JOBS": "true"})
    import importlib
    import server
    importlib.reload(server)
    transport = httpx.ASGITransport(app=server.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        assert (await c.get("/health")).status_code == 200
        assert (await c.post("/mcp", json={})).status_code == 401
        assert (await c.post("/mcp?key=wrong", json={})).status_code == 401
