# PVT WhatsApp Bot – TEST version

A test copy of the Herbal Hills Private Label (PVT) bot, running on the Claude API (`claude-sonnet-5-5`).

**What it does now:** a web chat page. You type as the customer and the bot replies. It remembers the last 15 messages of each chat.
**Not connected yet:** WhatsApp, Meta, Zoho, Supabase and the real Google Sheet.

## Files

| File | What it is |
|---|---|
| `app.py` | The bot: talks to Claude, runs the product search, keeps the 15-message memory |
| `prompts.py` | The system prompt, copied exactly from the n8n bot (wf 9), plus the TEMPLATE / FLOW context lines |
| `catalogue.py` | Sample "PVT Product Search" data: 4 categories with placeholder `example.com` links |
| `static/index.html` | The test chat page |
| `railway.json`, `requirements.txt`, `.python-version` | Settings Railway uses to run the app |

## How it works

1. Each customer message gets two lines added before it: `TEMPLATE CONTEXT: none ...` and `FLOW CONTEXT: none ...`. In this test, every message counts as "no template".
2. The bot sends the system prompt, the last 15 messages and the new message to Claude.
3. If Claude wants to share a link, it calls the **PVT Product Search** tool. Right now that tool searches the sample list in `catalogue.py`.
4. The reply shows in the chat page. A small grey line under each reply shows what was searched, so you can check the bot used the tool.

Memory is kept in the server's RAM, so it is cleared every time Railway redeploys or restarts the app. That's fine for a test. Supabase can hold it later.

## Railway Variables

| Name | Value | Required? |
|---|---|---|
| `ANTHROPIC_API_KEY` | Your Claude API key (starts with `sk-ant-`) | Yes |
| `APP_PASSWORD` | Any password you choose. The chat page asks for it once. | Recommended, so strangers can't spend your API credit |

Never put a key in the code or in chat. It goes only in Railway Variables.

## Safety settings worth knowing

- The model runs at `effort: low` because replies are 1–2 sentences.
- Server-side fallback is on (`fallbacks: "default"`). If Claude's safety check declines a message, the API automatically retries it on a fallback model. If everything declines, the bot replies with the wellness-team handoff message.

## Run on your own computer (optional, developers only)

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...   # your key
uvicorn app:app --reload
```

Then open http://127.0.0.1:8000
