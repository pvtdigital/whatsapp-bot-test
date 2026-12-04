# Instagram Connector PVT — Project Brief for Claude Code

**Owner:** Vishal — Digital Marketing, Herbal Hills Private Label (Isha Agro Developers Pvt Ltd)
**Prepared:** 4 December 2026
**Purpose of this document:** everything Claude Code needs to build, deploy and maintain a custom Instagram connector (remote MCP server) from start to end. Save a copy of this file in the repo as `docs/PROJECT_BRIEF.md`.

---

## 0. How to work with me (read first)

- I am **non-technical**. Guide me step by step from the very beginning, in plain English, one step at a time.
- I will share **screenshots** of each screen (Meta, GitHub, Railway, Supabase). Tell me exactly what to click next.
- **Never ask me to paste secrets** (access token, Supabase key, MCP secret) into the chat. I will add them myself in Railway → Variables. If a screenshot might show a secret, remind me to hide it first.
- Ask before anything that creates, deletes or changes something outside this repo.
- Keep all knowledge in the repo (CLAUDE.md, README, CHANGELOG) so any future session can continue without me re-explaining.

---

## 1. Goal

Build a **custom connector** (remote MCP server) that lets Claude:

1. **Report** on the Private Label Instagram account — followers, reach, views, posts/reels/stories per month, top posts — to feed the **Social media tab** of the "Monthly Reports PVT" dashboard (built in a separate Claude Project chat).
2. **Publish and schedule** posts (image, carousel, reel, story) — built now, but **switched OFF** until I enable it.

Later the same connector will grow to **Facebook Page** and **YouTube**, and power a separate **Social Media dashboard** where I can create and schedule posts for all three platforms.

---

## 2. Accounts and IDs

| Item | Value |
|---|---|
| Instagram account | **herbalhillscompany** |
| Instagram user ID | `17841403280275472` |
| Linked Facebook Page ID | `116149281767789` |
| Meta business portfolio | Isha Agro Developers PVT LTD (business ID `259049909917338`) |
| Meta ad account (for reference only, not used here) | Herbal Hills B2B — `328884619551075` |
| Meta app | **New app** to be created: "Herbal Hills PVT Instagram Connector" (type: Business). Do NOT reuse existing apps (Herbal Hills Pvt Label, Claude, etc.) — they may power other live systems. |
| Hosting | **Railway** (Hobby plan, ~$5/month) |
| Storage | **Supabase** — the existing PVT Supabase project (separate table names, prefix `ig_`) |
| Code | Private GitHub repo **herbalhills-instagram-mcp**; Railway deploys automatically from it |
| Timezone for all dates and schedules | **Asia/Kolkata (IST)** |

---

## 3. Step-by-step plan (guide me through each)

### Part A — Meta app and token (I do this, you guide me)
1. developers.facebook.com → My Apps → **Create App** → name "Herbal Hills PVT Instagram Connector" → use case **Other** → type **Business** → business portfolio **Isha Agro Developers PVT LTD**.
2. Add product **Instagram** (Instagram API / Graph API with Facebook Login) and **Facebook Login for Business** if offered.
3. business.facebook.com → Business Settings → Users → **System users** → Add "instagram-connector" (role **Admin**).
4. **Assign assets** to that system user: the herbalhillscompany Facebook Page (full control) + the new app.
5. **Generate token** for the new app, expiry **Never**, with permissions:
   `instagram_basic`, `instagram_manage_insights`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `read_insights`, `business_management`
6. I store the token in a private note (never in chat).
7. **Test** in Graph API Explorer: `17841403280275472?fields=username,followers_count,media_count` → must show herbalhillscompany.

### Part B — Repo and code (you build)
8. Guide me to create the private repo (or create it if you can).
9. Build the server, docs and Supabase SQL (sections 4–7).
10. Test everything you can; commit.

### Part C — Railway deploy (I click, you guide)
11. Railway → New Project → **Deploy from GitHub repo** → herbalhills-instagram-mcp.
12. I add Variables (section 6).
13. Generate a public domain; set up the scheduled jobs (daily snapshot + publishing queue).
14. I run the Supabase SQL you give me.

### Part D — Connect
15. claude.ai → Settings → Connectors → **Add custom connector** → name **"Instagram PVT"** → URL `https://<railway-domain>/mcp`.
16. Run `health_check` together to confirm it works.
17. I return to my "Private Label (PVT)" Claude Project chat to wire the dashboard.

---

## 4. Version 1 — Reports (read-only)

Use the official **Instagram Graph API** (latest stable version). Tools:

| Tool | Returns |
|---|---|
| `get_account_monthly(start_month, end_month)` | Per month: followers (end of month, from snapshots when available), follower change, reach, views, profile visits, website clicks |
| `get_media_monthly(start_month, end_month)` | Per month: count of **posts / reels / stories** published, total likes, comments, saves, shares, reel plays |
| `get_top_posts(month, limit=5)` | Best and worst posts: type, date, caption (short), permalink, reach, views, likes, comments, saves, shares |
| `get_followers_history(start_date, end_date)` | Daily follower snapshots from Supabase |
| `health_check()` | Token valid? Permissions present? Can read account + insights? Plain-English result and fix suggestions |

**Daily snapshot job — 23:30 IST:** save follower count and that day's stories with their metrics to Supabase (Instagram keeps follower history only ~30 days and stories only 24 hours, so this job builds the long-term history).

Output should be clean JSON (and readable for Claude): months as `YYYY-MM`, numbers as integers.

Dashboard targets (for reference, the dashboard compares against these): Instagram follower growth **+400/month**; **6 posts, 6 reels, 12 stories** per month.

---

## 5. Version 2 — Publishing and scheduling (build now, keep OFF)

Only active when env `PUBLISHING_ENABLED=true`. Tools:

| Tool | Purpose |
|---|---|
| `create_post(type, media, caption, ...)` | type = image / carousel (up to 10 items) / reel / story |
| `schedule_post(..., publish_at_ist)` | Put a post in the queue for a date-time in IST |
| `list_scheduled_posts(status)` | scheduled / posted / failed |
| `update_scheduled_post(id, ...)` / `cancel_scheduled_post(id)` | Edit or cancel before it goes live |
| `publish_now(id)` | Publish a queued post immediately |

Rules:
- **Preview first, always.** Every create/schedule/publish call returns a preview (media, caption, time) and only acts on a second call with `confirm=true`.
- Queue table in Supabase with status `scheduled / posted / failed` + failure reason + Instagram permalink.
- **Queue job every 10 minutes** on Railway publishes due posts.
- Media: accept a file or URL; upload to Supabase Storage to get a public URL (Instagram fetches from a URL); delete the stored file after successful posting.
- Not supported by the API (tell me if I ask): Instagram music library, stickers, filters, polls.

---

## 6. Configuration (Railway Variables — I add these myself)

| Variable | Value |
|---|---|
| `IG_ACCESS_TOKEN` | System User token (never commit, never log) |
| `IG_USER_ID` | `17841403280275472` |
| `FB_PAGE_ID` | `116149281767789` |
| `MCP_SECRET` | A password I choose; required to call the connector |
| `SUPABASE_URL` | PVT Supabase project URL |
| `SUPABASE_KEY` | Supabase service key |
| `PUBLISHING_ENABLED` | `false` (until I decide) |
| `TZ` | `Asia/Kolkata` |

Provide `.env.example` with names only.

---

## 7. Supabase (tables prefixed `ig_`)

Provide one SQL file to create, at minimum:
- `ig_daily_snapshot` — date, followers, follows, media_count, reach_day, views_day
- `ig_stories` — story_id, date, permalink, reach, views, replies, exits, taps
- `ig_post_queue` — id, type, media refs, caption, publish_at (IST), status, error, ig_permalink, created/updated
Use clear names and comments; nothing that touches other existing tables.

---

## 8. Security and safety rules (put these in CLAUDE.md)

1. Secrets only in Railway Variables — never in code, docs, logs, commits or chat.
2. Version 1 is read-only. Publishing only when `PUBLISHING_ENABLED=true` **and** with preview + `confirm=true`.
3. Never delete Instagram posts through this connector.
4. Endpoint protected by `MCP_SECRET`.
5. Handle Meta rate limits and errors gracefully with plain-English messages.
6. Private Label only — do not add other Herbal Hills accounts (Center, Wellness, Wholesale) without my explicit instruction.

---

## 9. Documentation (very important — I maintain this with Claude, not a developer)

- **CLAUDE.md** — architecture (Instagram → Railway → Claude → dashboard), IDs, variable names, the safety rules above, and how-tos:
  - renew/replace the access token
  - add a new metric or tool
  - check health / read Railway logs
  - fix common errors (expired token, missing permission, rate limit, media rejected)
  - turn publishing on/off
- **README.md** — plain-English setup (Meta, Railway, Supabase, adding the connector in claude.ai).
- **CHANGELOG.md** — every change with date.
- **docs/PROJECT_BRIEF.md** — this document.

---

## 10. Done when (acceptance checks)

- [ ] `health_check` passes from claude.ai.
- [ ] `get_account_monthly` returns the last 6 months for herbalhillscompany (followers history from snapshot start date).
- [ ] `get_media_monthly` counts posts / reels / stories per month correctly (spot-check one month against the Instagram app).
- [ ] Daily snapshot rows appear in Supabase after the first night.
- [ ] Publishing tools exist but refuse to act while `PUBLISHING_ENABLED=false`.
- [ ] CLAUDE.md, README, CHANGELOG written; `.env.example` has names only.
- [ ] You give me: the final Railway variables list, the Supabase SQL, and the exact URL to add in claude.ai.

---

## 11. Roadmap (later — do not build now)

1. Facebook Page (followers, reach, posts; native scheduled publishing).
2. YouTube (subscribers, videos, views; upload with scheduled publish time).
3. Instagram DMs/comments → Zoho CRM leads (needs `instagram_manage_messages` + Meta app review).
4. Separate **Social Media dashboard**: create post → choose platforms → upload → schedule → calendar + queue + results.

## 12. Expected cost

Instagram/Facebook/YouTube APIs: free. Railway Hobby: ~$5/month (≈ ₹450), shared by reports, publishing and scheduling. Supabase: free plan (media deleted after posting).
