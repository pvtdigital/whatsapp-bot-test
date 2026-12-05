"""All settings come from environment variables (Railway → Variables).

Never hard-code secrets here. See .env.example for the list of names.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def _bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    ig_access_token: str
    ig_user_id: str
    fb_page_id: str
    mcp_secret: str
    supabase_url: str
    supabase_key: str
    publishing_enabled: bool
    graph_api_version: str
    storage_bucket: str
    jobs_enabled: bool

    @property
    def graph_base(self) -> str:
        return f"https://graph.facebook.com/{self.graph_api_version}"

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_key)

    def missing(self) -> list[str]:
        """Names of required variables that are empty."""
        required = {
            "IG_ACCESS_TOKEN": self.ig_access_token,
            "IG_USER_ID": self.ig_user_id,
            "MCP_SECRET": self.mcp_secret,
            "SUPABASE_URL": self.supabase_url,
            "SUPABASE_KEY": self.supabase_key,
        }
        return [name for name, value in required.items() if not value]


def load_settings() -> Settings:
    return Settings(
        ig_access_token=os.getenv("IG_ACCESS_TOKEN", "").strip(),
        ig_user_id=os.getenv("IG_USER_ID", "17841403280275472").strip(),
        fb_page_id=os.getenv("FB_PAGE_ID", "116149281767789").strip(),
        mcp_secret=os.getenv("MCP_SECRET", "").strip(),
        supabase_url=os.getenv("SUPABASE_URL", "").strip().rstrip("/"),
        supabase_key=os.getenv("SUPABASE_KEY", "").strip(),
        publishing_enabled=_bool(os.getenv("PUBLISHING_ENABLED", "false")),
        # Meta supports each Graph API version for ~2 years. Change via the
        # GRAPH_API_VERSION variable when Meta announces a deprecation.
        graph_api_version=os.getenv("GRAPH_API_VERSION", "v27.0").strip(),
        storage_bucket=os.getenv("SUPABASE_BUCKET", "ig-media").strip(),
        jobs_enabled=not _bool(os.getenv("DISABLE_JOBS", "false")),
    )
