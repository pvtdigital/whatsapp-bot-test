# CLAUDE.md — Instagram PVT connector

Read this first in every session. The owner (Vishal, Digital Marketing, Herbal Hills
Private Label) is **non-technical**: explain in plain English, one step at a time, and
ask for screenshots. Full original brief: `docs/PROJECT_BRIEF.md`.

## How to work with the owner
- The owner (Vishal) is non-technical.
- After every step, explain in simple English:
  1. What was done
  2. Why it was done
  3. What I need to do next (exact clicks, if any)
- Use short tables or numbered steps, avoid technical jargon.
- Never ask me to paste secrets (tokens, keys, passwords) in chat.

## Architecture

```
Instagram Graph API (graph.facebook.com)
        │  System User token (IG_ACCESS_TOKEN)
        ▼
Railway service "herbalhills-instagram-mcp"  ── Supabase (PVT project)
  server.py  /mcp  (MCP, Streamable HTTP)        tables ig_daily_snapshot,
             /health (public)                     ig_stories, ig_post_queue
  jobs: 23:30 IST snapshot · stories every 3h ·   bucket ig-media
        queue every 10 min
        │
        ▼
claude.ai custom connector "Instagram PVT"  →  "Monthly Reports PVT" dashboard (Social media tab)
```

| File | What it does |
|---|---|
| `server.py` | MCP tools, secret check (`SecretGate`), `/health`, scheduler start-up |
| `ig/config.py` | Reads Railway variables |
| `ig/graph.py` | Meta API client: retries, rate limits, plain-English errors (`explain_meta_error`) |
| `ig/reports.py` | Version 1 read-only tools + `health_check` |
| `ig/jobs.py` | Daily snapshot, story capture, scheduler |
| `ig/publishing.py` | Version 2 publishing/scheduling (OFF by default) |
| `ig/supa.py` | Supabase REST + Storage |
| `sql/001_ig_tables.sql` | Creates the `ig_` tables and `ig-media` bucket |
| `tests/` | Offline tests (Meta & Supabase faked). Run: `pip install -r requirements-dev.txt && pytest` |

## IDs

| Item | Value |
|---|---|
| Instagram account | herbalhillscompany — user ID `17841403280275472` |
| Facebook Page ID | `116149281767789` |
| Business portfolio | Isha Agro Developers PVT LTD — `259049909917338` |
| Meta app | "HH PVT Inst Social Reports" — App ID `2191509864788542`, type Business (Meta does not allow "Instagram" in app names). Never reuse other apps. |
| System user | `instagram-connector` — ID `61597455980602`, role Employee (least access; upgrade to Admin only if Meta requires) |
| System user assets | Facebook Page (full control) · app HH PVT Inst Social Reports (Manage app) · Instagram @herbalhillscompany (Content + Insights only) |
| Code repo | GitHub **Veda352/herbalhills-instagram-mcp** (private, branch `main`) — Railway deploys from it. Claude reaches it through the "Github MCP" connector (logged in as Veda352). Older copy: pvtdigital/whatsapp-bot-test, folder `herbalhills-instagram-mcp/` (backup only). |
| Supabase | Org "pvtdigital@herbalhills.in's Org" (Pro) → project **pvt-seo-memory** (ref `oudvchgawlvdyqnbglxv`, Tokyo). Chosen because it holds marketing/SEO reports and costs nothing extra; the two WhatsApp-bot projects are left untouched. Tables `ig_daily_snapshot`, `ig_stories`, `ig_post_queue` + bucket `ig-media` created 2026-12-05. |
| Timezone | Asia/Kolkata (IST) everywhere |

## Railway variables (names only — values live only in Railway)

`IG_ACCESS_TOKEN`, `IG_USER_ID`, `FB_PAGE_ID`, `MCP_SECRET`, `SUPABASE_URL`,
`SUPABASE_KEY` (service_role), `PUBLISHING_ENABLED`, `TZ`.
Optional: `GRAPH_API_VERSION` (default `v27.0`), `SUPABASE_BUCKET` (default `ig-media`),
`LOG_LEVEL`, `DISABLE_JOBS`.

## Safety rules (must always hold)

1. Secrets only in Railway Variables — never in code, docs, logs, commits or chat.
   The token is sent in a header, never in URLs. Uvicorn access logs are off
   (`--no-access-log`) because the connector URL contains `?key=`.
   Never ask Vishal to paste a secret into chat; remind him to hide secrets in screenshots.
2. Version 1 is read-only. Publishing works only when `PUBLISHING_ENABLED=true` **and**
   the tool is called a second time with `confirm=true` after a preview.
3. Never delete Instagram posts through this connector (there is no delete code — keep it so).
4. `/mcp` is protected by `MCP_SECRET` (`?key=` or `Authorization: Bearer`).
5. Handle Meta rate limits/errors gracefully with plain-English messages (`ig/graph.py`).
6. Private Label account only — do not add Center, Wellness or Wholesale accounts without
   Vishal's explicit instruction.
7. Ask before creating, deleting or changing anything outside this repo.
8. Update `CHANGELOG.md` with every change.

## How-tos

### Renew / replace the access token
1. business.facebook.com → Business Settings → Users → **System users** → `instagram-connector`.
2. **Generate new token** → app "HH PVT Inst Social Reports" → expiry **Never** →
   tick: instagram_basic, instagram_manage_insights, instagram_content_publish,
   pages_show_list, pages_read_engagement, read_insights, business_management.
3. Copy the token (private note only). Railway → service → **Variables** → `IG_ACCESS_TOKEN`
   → edit → paste → save. Railway redeploys automatically (~1 min).
4. In claude.ai run `health_check`.

### Add a new metric or tool
- Account metric: add to `ACCOUNT_METRICS` in `ig/reports.py` (list fallbacks in order,
  Meta renames metrics). Post metric: `MEDIA_INSIGHT_METRICS`.
- New tool: write an async method in `ig/reports.py` (or `ig/publishing.py`), then add a
  `@mcp.tool()` wrapper in `server.py` that calls it through `_safe(...)`.
- Add a test in `tests/test_connector.py`, run `pytest`, update CHANGELOG, commit, push.
  Railway deploys on push. In claude.ai, disconnect/reconnect the connector if a new tool
  doesn't show.

### Check health / read Railway logs
- Quick: open `https://<railway-domain>/health` (no secret needed).
- Full: in claude.ai ask "run health_check on Instagram PVT".
- Logs: Railway → project → service → **Deployments** → latest → **View logs**.
  Look for `Daily snapshot saved` (23:30 IST) and `Job … failed`.
- Run the snapshot now (e.g. to test): `POST https://<domain>/jobs/snapshot` with header
  `Authorization: Bearer <MCP_SECRET>` (Railway shell or any HTTP tool — never paste the secret in chat).

### Fix common errors
| Message | Fix |
|---|---|
| `token_invalid` — token expired/revoked | Renew the token (above). |
| `permission_missing` | Regenerate token with all 7 permissions; check the Page and app are assigned to the system user. |
| `rate_limited` | Wait 30–60 min; ask for fewer months at once. |
| `media_rejected` / `media_timeout` | URL must be public https; images JPEG; reels MP4 H.264/AAC, 3–90 s, 9:16. |
| `publish_limit` | Instagram allows ~50 API posts / 24 h. Wait. |
| `supabase_error` … does not exist | Run `sql/001_ig_tables.sql` in Supabase SQL Editor. |
| Metric "not available" | Meta renamed/retired it. Check Meta changelog, update `ACCOUNT_METRICS`/`MEDIA_INSIGHT_METRICS`. |
| Graph API version deprecated | Set Railway variable `GRAPH_API_VERSION` to the newest version (e.g. `v25.0`), run health_check. |
| A queued post stuck in `publishing` | Server restarted mid-publish. Check Instagram; if not live, in Supabase set its status back to `scheduled`. |

### Turn publishing on / off
Railway → service → **Variables** → `PUBLISHING_ENABLED` → `true` (on) or `false` (off) →
save (auto-redeploy). `health_check` shows the current state. Only Vishal decides this.

## Data notes
- Follower history: Meta gives only ~30 days, so `ig_daily_snapshot` (saved 23:30 IST) is the
  long-term source. End-of-month followers for months before the first snapshot are empty.
- Stories: Meta deletes story data after 24 h. Captured every 3 h and at 23:30 into `ig_stories`.
- Reach per month = sum of ≤30-day windows (Meta's limit), so 31-day months may slightly
  over-count unique reach.
- `views` replaced `impressions` and `plays` (retired by Meta in 2025).

## Roadmap (do not build until asked)
Owner plans to use Instagram **messages** later (DMs → Zoho CRM). When that starts: Business Settings →
Instagram profiles → @herbalhillscompany → instagram-connector → Manage → turn on **Messages** and
**Community activity**; regenerate the token adding `instagram_manage_messages`; submit Meta app review.

Facebook Page → YouTube → IG DMs/comments to Zoho CRM (needs app review) → Social Media dashboard.
