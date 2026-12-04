"""Instagram PVT connector — remote MCP server for claude.ai.

Endpoints
  /mcp      MCP (Streamable HTTP). Needs MCP_SECRET: either
            ?key=<MCP_SECRET> in the URL, or header Authorization: Bearer <MCP_SECRET>.
  /health   Public, no secrets — used by Railway to check the service is up.

Run locally:  uvicorn server:app --port 8000
"""
from __future__ import annotations

import contextlib
import hmac
import json
import logging
import os
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from ig.config import load_settings
from ig.dates import InputError
from ig.graph import GraphClient, MetaError
from ig.jobs import build_scheduler, daily_snapshot
from ig.publishing import Publisher
from ig.reports import Reports
from ig.supa import Supabase, SupabaseError

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("server")

settings = load_settings()
graph = GraphClient(settings)
supa = Supabase(settings)
reports = Reports(settings, graph, supa)
publisher = Publisher(settings, graph, supa)

INSTRUCTIONS = """Instagram PVT connector for the Herbal Hills Private Label account
@herbalhillscompany. All dates are Asia/Kolkata (IST); months are YYYY-MM.
Reporting tools are read-only. Publishing tools are OFF unless PUBLISHING_ENABLED=true,
and always return a preview first: show it to the user and only call again with
confirm=true after the user clearly approves. Never try to delete Instagram posts.
Dashboard targets: +400 followers/month; 6 posts, 6 reels, 12 stories per month."""

mcp = FastMCP("Instagram PVT", instructions=INSTRUCTIONS, stateless_http=True,
              json_response=True, host="0.0.0.0")


async def _safe(coro) -> dict[str, Any]:
    """Turn every error into a clean JSON answer Claude can explain."""
    try:
        return await coro
    except InputError as exc:
        return {"ok": False, "error": "bad_input", "message": str(exc)}
    except MetaError as exc:
        return exc.as_dict()
    except SupabaseError as exc:
        return exc.as_dict()
    except Exception:  # pragma: no cover - last resort, details go to Railway logs only
        log.exception("Unexpected error")
        return {"ok": False, "error": "unexpected",
                "message": "Something unexpected went wrong. Details are in the Railway logs.",
                "how_to_fix": "Run health_check. If it passes, try again; otherwise follow its advice."}


# ---------------------------------------------------------------- Version 1: reports
@mcp.tool()
async def health_check() -> dict[str, Any]:
    """Check the connector works: token valid, permissions present, account and
    insights readable, Supabase tables reachable, publishing switch state.
    Returns plain-English results with how_to_fix for any problem."""
    return await _safe(reports.health_check())


@mcp.tool()
async def get_account_monthly(start_month: str, end_month: str) -> dict[str, Any]:
    """Per month (YYYY-MM, IST): followers at end of month (from daily snapshots;
    live value for the current month), follower change, reach, views, profile
    visits, website clicks. Example: start_month="2026-06", end_month="2026-11"."""
    return await _safe(reports.get_account_monthly(start_month, end_month))


@mcp.tool()
async def get_media_monthly(start_month: str, end_month: str) -> dict[str, Any]:
    """Per month (YYYY-MM, IST): number of posts, reels and stories published,
    plus total likes, comments, saves, shares and reel plays (views)."""
    return await _safe(reports.get_media_monthly(start_month, end_month))


@mcp.tool()
async def get_top_posts(month: str, limit: int = 5) -> dict[str, Any]:
    """Best and worst posts/reels of a month (YYYY-MM), ranked by reach. Each has
    type, date, short caption, permalink, reach, views, likes, comments, saves, shares."""
    return await _safe(reports.get_top_posts(month, limit))


@mcp.tool()
async def get_followers_history(start_date: str, end_date: str) -> dict[str, Any]:
    """Daily follower snapshots saved by the nightly job (23:30 IST), between two
    dates (YYYY-MM-DD, inclusive)."""
    return await _safe(reports.get_followers_history(start_date, end_date))


# ---------------------------------------------------------------- Version 2: publishing
MediaArg = Any
PostType = Literal["image", "carousel", "reel", "story"]


@mcp.tool()
async def create_post(type: PostType, media: MediaArg, caption: str = "",
                      confirm: bool = False) -> dict[str, Any]:
    """Publish a post to Instagram right away. OFF unless PUBLISHING_ENABLED=true.
    type: image (1 image) | carousel (2-10 images/videos) | reel (1 MP4) | story (1 image/video).
    media: a public https URL, a list of URLs, or a list of objects
      {"url": "..."} or {"base64": "<file contents>", "filename": "photo.jpg"}.
    First call returns a PREVIEW. Call again with confirm=true only after the user approves."""
    return await _safe(publisher.create_post(type, media, caption, confirm))


@mcp.tool()
async def schedule_post(type: PostType, media: MediaArg, publish_at_ist: str,
                        caption: str = "", confirm: bool = False) -> dict[str, Any]:
    """Queue a post for a date-time in IST, e.g. publish_at_ist="2026-12-10 18:30".
    Same type/media rules as create_post. The queue runs every 10 minutes.
    First call returns a PREVIEW; call again with confirm=true after approval."""
    return await _safe(publisher.schedule_post(type, media, caption, publish_at_ist, confirm))


@mcp.tool()
async def list_scheduled_posts(status: str = "scheduled", limit: int = 50) -> dict[str, Any]:
    """List queued posts. status: scheduled | posted | failed | cancelled | all.
    Read-only (works even while publishing is off)."""
    return await _safe(publisher.list_scheduled_posts(status, limit))


@mcp.tool()
async def update_scheduled_post(id: str, caption: str | None = None,
                                publish_at_ist: str | None = None,
                                type: PostType | None = None, media: MediaArg = None,
                                confirm: bool = False) -> dict[str, Any]:
    """Edit a scheduled (or failed) post before it goes live. Only pass what changes.
    First call returns a PREVIEW; call again with confirm=true after approval."""
    return await _safe(publisher.update_scheduled_post(id, caption, publish_at_ist, type, media, confirm))


@mcp.tool()
async def cancel_scheduled_post(id: str, confirm: bool = False) -> dict[str, Any]:
    """Cancel a scheduled post so it never goes live (does not touch live posts).
    First call returns a PREVIEW; call again with confirm=true after approval."""
    return await _safe(publisher.cancel_scheduled_post(id, confirm))


@mcp.tool()
async def publish_now(id: str, confirm: bool = False) -> dict[str, Any]:
    """Publish a queued (scheduled or failed) post immediately.
    First call returns a PREVIEW; call again with confirm=true after approval."""
    return await _safe(publisher.publish_now(id, confirm))


# ---------------------------------------------------------------- HTTP app
class SecretGate:
    """Blocks every request without the right MCP_SECRET (except /health)."""

    def __init__(self, app, secret: str):
        self.app = app
        self.secret = secret

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] in {"/health", "/"}:
            return await self.app(scope, receive, send)
        request = Request(scope)
        given = request.query_params.get("key", "")
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            given = given or auth[7:].strip()
        if not self.secret or not hmac.compare_digest(given.encode(), self.secret.encode()):
            resp = JSONResponse({"ok": False, "error": "unauthorized",
                                 "message": "Missing or wrong connector key."}, status_code=401)
            return await resp(scope, receive, send)
        return await self.app(scope, receive, send)


async def health(_: Request) -> JSONResponse:
    return JSONResponse({"ok": True, "service": "instagram-pvt-mcp",
                         "publishing_enabled": settings.publishing_enabled,
                         "missing_variables": settings.missing()})


async def root(_: Request) -> JSONResponse:
    return JSONResponse({"service": "Instagram PVT connector", "mcp_endpoint": "/mcp"})


async def run_snapshot_now(_: Request) -> JSONResponse:
    """Manual trigger for the nightly snapshot (protected by MCP_SECRET)."""
    try:
        return JSONResponse({"ok": True, **await daily_snapshot(settings, graph, supa)})
    except (MetaError, SupabaseError) as exc:
        return JSONResponse(exc.as_dict(), status_code=502)


mcp_app = mcp.streamable_http_app()


@contextlib.asynccontextmanager
async def lifespan(_app):
    scheduler = None
    if settings.jobs_enabled:
        scheduler = build_scheduler(settings, graph, supa, publisher)
        scheduler.start()
        log.info("Scheduler started: %s", json.dumps([j.id for j in scheduler.get_jobs()]))
    if settings.missing():
        log.warning("Missing variables: %s", ", ".join(settings.missing()))
    async with mcp.session_manager.run():
        yield
    if scheduler:
        scheduler.shutdown(wait=False)
    await graph.aclose()
    await supa.aclose()


inner = Starlette(routes=[
    Route("/health", health),
    Route("/", root),
    Route("/jobs/snapshot", run_snapshot_now, methods=["POST"]),
    Mount("/", app=mcp_app),
], lifespan=lifespan)

app = SecretGate(inner, settings.mcp_secret)
