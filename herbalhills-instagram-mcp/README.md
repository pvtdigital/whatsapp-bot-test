# Instagram PVT connector

A custom Claude connector for the Herbal Hills Private Label Instagram account
(**@herbalhillscompany**). Claude uses it to:

1. **Report** — followers, reach, views, posts / reels / stories per month and top posts,
   for the Social media tab of the "Monthly Reports PVT" dashboard.
2. **Publish & schedule** — built, but **switched OFF** until `PUBLISHING_ENABLED=true`.

Cost: Instagram API free · Railway Hobby ~$5/month · Supabase free plan.

> 🔒 Never paste the access token, Supabase key or MCP secret into a chat. Add them only in
> Railway → Variables. Hide them before taking screenshots.

---

## Setup in plain English

### Part A — Meta app and token
1. **developers.facebook.com** → My Apps → **Create App** → name *HH PVT Inst Social Reports* (Meta blocks the word "Instagram" in names)
   → use case **Other** (under "Others") → type **Business** → portfolio **Isha Agro Developers PVT LTD**.
2. In the app, add the product **Instagram** (API setup with Facebook Login) and
   **Facebook Login for Business** if offered.
3. **business.facebook.com** → Business Settings → Users → **System users** → **Add** →
   name `instagram-connector`, role **Employee** (enough for this connector; safer than Admin).
4. Select the system user → **Assign assets**: the herbalhillscompany **Facebook Page**
   (full control) and the new **app**.
5. **Generate new token** → choose the new app → expiry **Never** → tick
   `instagram_basic, instagram_manage_insights, instagram_content_publish, pages_show_list,
   pages_read_engagement, read_insights, business_management` → Generate. Copy it to a private note.
6. Test in **Graph API Explorer** with that token:
   `17841403280275472?fields=username,followers_count,media_count` → must show `herbalhillscompany`.

### Part B — Supabase (project **pvt-seo-memory**) — done 2026-12-05
1. Supabase → project **pvt-seo-memory** → **SQL Editor** → **New query**.
2. Paste the whole of `sql/001_ig_tables.sql` → **Run**. It only creates `ig_` tables and the
   `ig-media` bucket.
3. Project Settings → **API**: note the *Project URL* and the *service_role* key (keep private).

### Part C — Railway
1. Railway → **New Project** → **Deploy from GitHub repo** → `herbalhills-instagram-mcp`.
2. Service → **Variables** → add:

   | Name | Value |
   |---|---|
   | `IG_ACCESS_TOKEN` | the System User token |
   | `IG_USER_ID` | `17841403280275472` |
   | `FB_PAGE_ID` | `116149281767789` |
   | `MCP_SECRET` | a long password you choose (e.g. 30+ random letters/numbers) |
   | `SUPABASE_URL` | Supabase Project URL |
   | `SUPABASE_KEY` | Supabase service_role key |
   | `PUBLISHING_ENABLED` | `false` |
   | `TZ` | `Asia/Kolkata` |

3. Service → **Settings** → Networking → **Generate Domain**.
4. Open `https://<your-domain>/health` — it should say `"ok": true` and `"missing_variables": []`.
5. The scheduled jobs (23:30 IST snapshot, story capture, 10-minute queue) run **inside** the
   service automatically — nothing extra to set up. Keep 1 replica.

### Part D — Connect to Claude
1. claude.ai → Settings → **Connectors** → **Add custom connector**.
2. Name: **Instagram PVT**. URL: `https://<your-domain>/mcp?key=<your MCP_SECRET>`
   (type the secret yourself; never share it in chat).
3. In a chat, enable the connector and ask: *"Run health_check on Instagram PVT."*

## Tools

| Tool | What it gives |
|---|---|
| `health_check` | Token, permissions, account, insights, Supabase — with fixes |
| `get_account_monthly(start_month, end_month)` | Followers (end of month), change, reach, views, profile visits, website clicks |
| `get_media_monthly(start_month, end_month)` | Posts / reels / stories count, likes, comments, saves, shares, reel plays |
| `get_top_posts(month, limit=5)` | Best and worst posts by reach |
| `get_followers_history(start_date, end_date)` | Daily follower snapshots |
| `create_post`, `schedule_post`, `list_scheduled_posts`, `update_scheduled_post`, `cancel_scheduled_post`, `publish_now` | Publishing (OFF until enabled; always preview first, then `confirm=true`) |

Not possible via Instagram's API: music library, stickers, filters, polls.

## For developers / Claude
See `CLAUDE.md` (architecture, safety rules, how-tos). Tests: `pip install -r requirements-dev.txt && pytest`.
