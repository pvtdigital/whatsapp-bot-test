# Changelog

All dates IST.

## 2026-12-05
- Part A finished: system user token generated (approved by a second business admin) and tested in
  Graph API Explorer — reads @herbalhillscompany (8712 followers, 302 posts).
- Default Graph API version raised from v24.0 to v27.0 (newest shown by Meta).
- Code moved to its own private repo Veda352/herbalhills-instagram-mcp.
- Part B done: ran `sql/001_ig_tables.sql` in Supabase project **pvt-seo-memory** (no new project,
  no extra cost). Created `ig_daily_snapshot`, `ig_stories`, `ig_post_queue` (row security on) and
  public bucket `ig-media`. Existing SEO tables untouched.

## 2026-12-04 — docs
- CLAUDE.md: added permanent rule "How to work with the owner".
- Recorded Meta app name "HH PVT Inst Social Reports" and App ID in CLAUDE.md and README.
- Recorded system user instagram-connector (ID, role Employee) and its assigned assets.
- Noted future plan: Instagram messages (steps in CLAUDE.md Roadmap).

## 2026-12-04 — v0.1.0 (first build)
- Remote MCP server (`server.py`) protected by `MCP_SECRET`, `/health` endpoint, Railway config.
- Version 1 reporting tools: `health_check`, `get_account_monthly`, `get_media_monthly`,
  `get_top_posts`, `get_followers_history`.
- Jobs: daily snapshot 23:30 IST, story capture every 3 hours, queue every 10 minutes.
- Version 2 publishing tools (OFF until `PUBLISHING_ENABLED=true`, preview + `confirm=true`):
  `create_post`, `schedule_post`, `list_scheduled_posts`, `update_scheduled_post`,
  `cancel_scheduled_post`, `publish_now`.
- Supabase SQL `sql/001_ig_tables.sql` (`ig_daily_snapshot`, `ig_stories`, `ig_post_queue`, bucket `ig-media`).
- Docs: CLAUDE.md, README.md, docs/PROJECT_BRIEF.md, .env.example. Offline tests (16).
