#بيحمّل إعدادات المشروع من .env باستخدام python-dotenv ويتحقق من صحتها وأنواعها بـ pydantic قبل ما البرنامج يبدأ.
"""Settings loaded from environment variables (or a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

DEFAULT_SUBREDDITS = [
    "LocalLLaMA",
    "MachineLearning",
    "artificial",
    "OpenAI",
    "ClaudeAI",
    "AI_Agents",
    "LangChain",
    "Rag",
    "LLMDevs",
    "ChatGPTCoding",
    "singularity",
    "programming",
    "ExperiencedDevs",
    "softwareengineering",
]

DEFAULT_PERSONA = (
    "مهندس برمجيات مصري شغال في مجال الـ AI وبيبني LLM apps و AI Agents و RAG systems، "
    "بيحب يشرح الحاجات المعقدة ببساطة ويشارك رأيه العملي مع المهندسين التانيين."
)


class ConfigError(RuntimeError):
    pass


def _get(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _bool(name: str, default: bool) -> bool:
    value = _get(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def _time(name: str, default: str) -> time:
    raw = _get(name, default)
    try:
        hour, minute = raw.split(":")
        return time(int(hour), int(minute))
    except ValueError as exc:
        raise ConfigError(f"{name} must look like HH:MM, got {raw!r}") from exc


def _trend_source() -> str:
    """Default: Claude's web search, plus Reddit's API when credentials exist."""
    explicit = _get("TREND_SOURCE")
    if explicit:
        return explicit.lower()
    return "both" if _get("REDDIT_CLIENT_ID") and _get("REDDIT_CLIENT_SECRET") else "web"


@dataclass
class Settings:
    telegram_bot_token: str
    telegram_chat_id: int | None
    anthropic_api_key: str | None
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "high"
    claude_fallbacks: bool = True
    
    
    #Groq--------
    llm_provider: str = "claude"  # "claude" | "groq"
    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    
    
    trend_source: str = "web"  # "web" | "reddit" | "both"
    reddit_client_id: str | None = None
    reddit_client_secret: str | None = None
    reddit_user_agent: str = "linkedin-agent/1.0 (weekly AI trends digest)"
    subreddits: list[str] = field(default_factory=lambda: list(DEFAULT_SUBREDDITS))
    posts_per_subreddit: int = 15
    linkedin_access_token: str | None = None
    linkedin_author_urn: str | None = None
    linkedin_api_version: str | None = None
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo("Africa/Cairo"))
    schedule_start_date: date | None = None
    rotation: str = "weekly"
    post_window_start: time = time(10, 0)
    post_window_end: time = time(14, 0)
    prep_hours_before: int = 24
    expire_hours_after: int = 48
    persona: str = DEFAULT_PERSONA
    data_dir: Path = Path("data")
    dry_run: bool = False
    tick_seconds: int = 300

    @property
    def use_web(self) -> bool:
        return self.trend_source in ("web", "both")

    @property
    def use_reddit(self) -> bool:
        return self.trend_source in ("reddit", "both")

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state.json"


def load_settings(env_file: str | None = ".env") -> Settings:
    if env_file:
        load_dotenv(env_file)

    token = _get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise ConfigError("TELEGRAM_BOT_TOKEN is required (create a bot with @BotFather).")

    chat_id_raw = _get("TELEGRAM_CHAT_ID")
    chat_id = int(chat_id_raw) if chat_id_raw else None

    start_raw = _get("SCHEDULE_START_DATE")
    start = date.fromisoformat(start_raw) if start_raw else None

    subs_raw = _get("SUBREDDITS")
    subreddits = (
        [s.strip().removeprefix("r/") for s in subs_raw.split(",") if s.strip()]
        if subs_raw
        else list(DEFAULT_SUBREDDITS)
    )

    settings = Settings(
        telegram_bot_token=token,
        telegram_chat_id=chat_id,
        anthropic_api_key=_get("ANTHROPIC_API_KEY"),
        claude_model=_get("CLAUDE_MODEL", "claude-opus-5-5"),
        claude_effort=_get("CLAUDE_EFFORT", "high"),
        claude_fallbacks=_bool("CLAUDE_FALLBACKS", True),
        
        ##Groq--------
        llm_provider=(_get("LLM_PROVIDER", "claude") or "claude").lower(),
        groq_api_key=_get("GROQ_API_KEY"),
        groq_model=_get("GROQ_MODEL", "llama-3.3-70b-versatile") or "llama-3.3-70b-versatile",
        
        
        trend_source=_trend_source(),
        reddit_client_id=_get("REDDIT_CLIENT_ID"),
        reddit_client_secret=_get("REDDIT_CLIENT_SECRET"),
        reddit_user_agent=_get("REDDIT_USER_AGENT", "linkedin-agent/1.0 (weekly AI trends digest)"),
        subreddits=subreddits,
        posts_per_subreddit=int(_get("POSTS_PER_SUBREDDIT", "15")),
        linkedin_access_token=_get("LINKEDIN_ACCESS_TOKEN"),
        linkedin_author_urn=_get("LINKEDIN_AUTHOR_URN"),
        linkedin_api_version=_get("LINKEDIN_API_VERSION"),
        timezone=ZoneInfo(_get("TIMEZONE", "Africa/Cairo")),
        schedule_start_date=start,
        rotation=_get("ROTATION", "weekly"),
        post_window_start=_time("POST_WINDOW_START", "10:00"),
        post_window_end=_time("POST_WINDOW_END", "14:00"),
        prep_hours_before=int(_get("PREP_HOURS_BEFORE", "24")),
        expire_hours_after=int(_get("EXPIRE_HOURS_AFTER", "48")),
        persona=_get("AUTHOR_PERSONA", DEFAULT_PERSONA),
        data_dir=Path(_get("DATA_DIR", "data")),
        dry_run=_bool("DRY_RUN", False),
        tick_seconds=int(_get("TICK_SECONDS", "300")),
    )

    if settings.trend_source not in ("web", "reddit", "both"):
        raise ConfigError("TREND_SOURCE must be 'web', 'reddit' or 'both'.")
    if settings.rotation not in ("weekly", "8days"):
        raise ConfigError("ROTATION must be 'weekly' or '8days'.")
    if settings.post_window_end <= settings.post_window_start:
        raise ConfigError("POST_WINDOW_END must be after POST_WINDOW_START.")
    if start is not None and start.weekday() != 6:
        raise ConfigError("SCHEDULE_START_DATE must be a Sunday (the first post goes out on it).")
    
    ##Groq--------
    #عشان لو اخترت groq ونسيت المفتاح، البرنامج ينبّهك فوراً وقت التشغيل
    
    if settings.llm_provider not in ("claude", "groq"):
        raise ConfigError("LLM_PROVIDER must be 'claude' or 'groq'.")
    if settings.llm_provider == "groq" and not settings.groq_api_key:
        raise ConfigError("GROQ_API_KEY is required when LLM_PROVIDER=groq.")
    
    
    return settings
