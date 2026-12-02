"""PVT WhatsApp bot - TEST version.

A small web server with one test chat page. You type as the customer, the bot replies
using the Claude API. No WhatsApp, Meta, Zoho or Supabase yet.

The Claude API key is read from the ANTHROPIC_API_KEY variable (set it in Railway Variables).
"""

import json
import logging
import os
import secrets
import threading
from collections import defaultdict
from pathlib import Path

import anthropic
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from catalogue import FORMATS, search_products
from prompts import SYSTEM_PROMPT, wrap_customer_message

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("pvt-bot")

MODEL = "claude-sonnet-5-5"
MEMORY_LIMIT = 15          # keep the last 15 messages (customer + bot) per chat
MAX_TOOL_ROUNDS = 5        # safety limit on product searches per reply
HANDOFF_REPLY = "Let me confirm this with our wellness team, and we'll get back to you shortly."

# Optional: set APP_PASSWORD in Railway Variables so only your team can use the test page.
APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip()

client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment

TOOLS = [
    {
        "name": "pvt_product_search",
        "description": (
            "PVT Product Search. Searches the Herbal Hills private label catalogue and returns "
            "matching product categories with the formats available, the health needs each "
            "category supports, and its catalogue URL. Call it before sharing any catalogue link "
            "or any product, pricing or spec detail. Copy the returned URL exactly."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The product, ingredient, category or health need the customer asked about, in their words.",
                },
                "product_format": {
                    "type": "string",
                    "enum": sorted(FORMATS),
                    "description": "Only if the customer named a format.",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    }
]

# In-memory chat memory: chat_id -> list of {"role", "content"} (text only).
# It resets when the app restarts or redeploys - fine for a test.
_memory: dict[str, list[dict]] = defaultdict(list)
_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)

app = FastAPI(title="PVT Bot - Test")


class ChatIn(BaseModel):
    chat_id: str = Field(min_length=8, max_length=64)
    message: str = Field(min_length=1, max_length=2000)


class ResetIn(BaseModel):
    chat_id: str = Field(min_length=8, max_length=64)


def _check_password(given: str | None) -> None:
    if APP_PASSWORD and not secrets.compare_digest(given or "", APP_PASSWORD):
        raise HTTPException(status_code=401, detail="Wrong or missing test password.")


def _trim(history: list[dict]) -> list[dict]:
    """Keep only the last MEMORY_LIMIT messages, and make sure the first one is the customer's."""
    trimmed = history[-MEMORY_LIMIT:]
    while trimmed and trimmed[0]["role"] != "user":
        trimmed = trimmed[1:]
    return trimmed


def _echo_content(content) -> list[dict]:
    """Turn the model's reply blocks into the form we send back during a tool round.

    If a safety fallback switched models mid-reply, blocks before the last `fallback`
    marker that only the first model can use are left out; the marker stays in place.
    """
    blocks = [b.to_dict() for b in content]
    last_fallback = max((i for i, b in enumerate(blocks) if b.get("type") == "fallback"), default=-1)
    if last_fallback < 0:
        return blocks
    drop = {"thinking", "redacted_thinking", "tool_use"}
    return [b for i, b in enumerate(blocks) if i >= last_fallback or b.get("type") not in drop]


def _run_tool(name: str, tool_input: dict) -> dict:
    if name == "pvt_product_search":
        return search_products(tool_input.get("query", ""), tool_input.get("product_format"))
    return {"error": f"Unknown tool {name}"}


def get_bot_reply(history: list[dict], customer_text: str) -> tuple[str, list[dict]]:
    """Ask Claude for a reply. Returns (reply text, list of product searches made)."""
    messages = history + [{"role": "user", "content": wrap_customer_message(customer_text)}]
    searches: list[dict] = []

    for _ in range(MAX_TOOL_ROUNDS + 1):
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=messages,
            output_config={"effort": "low"},       # short chat replies - keeps it fast and cheap
            cache_control={"type": "ephemeral"},   # reuse the prompt between messages (cheaper)
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",                   # if a safety check declines, retry on a fallback model
        )

        if response.stop_reason == "refusal":
            log.warning("Model declined: %s", response.stop_details)
            return HANDOFF_REPLY, searches

        tool_calls = [b for b in response.content if b.type == "tool_use"]
        if response.stop_reason == "tool_use" and tool_calls:
            messages.append({"role": "assistant", "content": _echo_content(response.content)})
            results = []
            for call in tool_calls:
                output = _run_tool(call.name, call.input)
                searches.append({"input": call.input, "output": output})
                results.append({
                    "type": "tool_result",
                    "tool_use_id": call.id,
                    "content": json.dumps(output),
                })
            messages.append({"role": "user", "content": results})
            continue

        text = " ".join(b.text for b in response.content if b.type == "text").strip()
        return (text or HANDOFF_REPLY), searches

    log.warning("Too many product searches in one reply - handing off.")
    return HANDOFF_REPLY, searches


@app.get("/")
def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/health")
def health():
    return {"ok": True, "api_key_set": bool(os.environ.get("ANTHROPIC_API_KEY")), "model": MODEL}


@app.get("/api/config")
def config():
    return {"password_required": bool(APP_PASSWORD), "memory_limit": MEMORY_LIMIT}


@app.post("/api/chat")
def chat(body: ChatIn, x_test_password: str | None = Header(default=None)):
    _check_password(x_test_password)
    text = body.message.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Empty message.")

    with _locks[body.chat_id]:
        history = _trim(_memory[body.chat_id])
        try:
            reply, searches = get_bot_reply(history, text)
        except anthropic.AuthenticationError:
            raise HTTPException(500, "The Claude API key is missing or wrong. Check ANTHROPIC_API_KEY in Railway Variables.")
        except anthropic.PermissionDeniedError:
            raise HTTPException(500, "The Claude API key does not have permission for this model.")
        except anthropic.RateLimitError:
            raise HTTPException(503, "Too many requests right now - wait a minute and try again.")
        except anthropic.BadRequestError as e:
            log.error("Bad request: %s", e.message)
            raise HTTPException(500, f"Claude API rejected the request: {e.message}")
        except anthropic.APIStatusError as e:
            log.error("API error %s: %s", e.status_code, e.message)
            raise HTTPException(502, "Claude API had a problem - please try again.")
        except anthropic.APIConnectionError:
            raise HTTPException(502, "Could not reach the Claude API - please try again.")

        # Memory stores plain text only: the customer's message (with its context lines) and the bot's reply.
        history = history + [
            {"role": "user", "content": wrap_customer_message(text)},
            {"role": "assistant", "content": reply},
        ]
        _memory[body.chat_id] = _trim(history)

    return {"reply": reply, "searches": searches, "messages_in_memory": len(_memory[body.chat_id])}


@app.post("/api/reset")
def reset(body: ResetIn, x_test_password: str | None = Header(default=None)):
    _check_password(x_test_password)
    _memory.pop(body.chat_id, None)
    return {"ok": True}
