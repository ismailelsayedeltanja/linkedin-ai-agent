##طبقة التخزين والذاكرة (Persistence Layer) — بتحفظ حالة المسودات، البوستات المنشورة، أو المواضيع المستخدمة داخل فولدر ./data عشان الداتا متضيعش لو الكونتينر قفل واشتغل تاني.
##عامل import tempfile و import os مع pydantic.
##هنا مش بيكتب على ملف الـ JSON مباشرة (لأن الكهرباء لو قطعت أو Docker قفل في نص الكتابة الملف هيتلف). اللي بيعمله إنه بيكتب في ملف مؤقت (tempfile) وبعدين يبدّله مكان الملف الأصلي بأمر ذري واحد (os.replace).
##


"""Persistent state (a single JSON file) so the bot survives restarts."""

from __future__ import annotations

import os
import tempfile
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field


class Status(StrEnum):
    AWAITING_TOPIC = "awaiting_topic"        # topics sent, waiting for the user to pick
    AWAITING_APPROVAL = "awaiting_approval"  # draft sent, waiting for approve / edit
    APPROVED = "approved"                    # approved, waiting for the post time
    POSTED = "posted"
    SKIPPED = "skipped"
    EXPIRED = "expired"                      # nobody approved before the deadline
    FAILED = "failed"                        # LinkedIn publish failed (can retry)


OPEN_STATUSES = {Status.AWAITING_TOPIC, Status.AWAITING_APPROVAL, Status.APPROVED, Status.FAILED}


class RedditPost(BaseModel):
    """A source behind a topic: a Reddit post, or (kind="web") a web page
    Claude found with web search. For web pages, `subreddit` holds the site
    name, `permalink` the URL and `selftext` what the page says."""

    id: str
    subreddit: str
    title: str
    score: int = 0
    num_comments: int = 0
    permalink: str
    selftext: str = ""
    link_url: str | None = None
    flair: str | None = None
    created_utc: float = 0
    top_comments: list[str] = Field(default_factory=list)
    kind: str = "reddit"

    @property
    def label(self) -> str:
        return f"r/{self.subreddit}" if self.kind == "reddit" else self.subreddit


class Topic(BaseModel):
    title: str
    summary: str
    angle: str
    category: str
    trend_signal: str
    source_ids: list[str] = Field(default_factory=list)
    key_facts: list[str] = Field(default_factory=list)


class Cycle(BaseModel):
    week: int
    slot: datetime
    status: Status
    topics: list[Topic] = Field(default_factory=list)
    sources: list[RedditPost] = Field(default_factory=list)
    chosen: Topic | None = None
    notes: str | None = None
    draft: str | None = None
    draft_history: list[str] = Field(default_factory=list)
    reminded: bool = False
    linkedin_post_urn: str | None = None
    error: str | None = None
    created_at: datetime
    updated_at: datetime

    def sources_for(self, topic: Topic) -> list[RedditPost]:
        by_id = {p.id: p for p in self.sources}
        return [by_id[i] for i in topic.source_ids if i in by_id]


class PendingInput(BaseModel):
    """What the next free-text Telegram message from the user means."""

    week: int
    kind: str  # "custom_topic" | "edit" | "manual_text"


class HistoryEntry(BaseModel):
    week: int
    title: str
    category: str
    posted_at: datetime
    urn: str | None = None


class State(BaseModel):
    anchor: date | None = None
    cycles: dict[int, Cycle] = Field(default_factory=dict)
    pending_input: PendingInput | None = None
    history: list[HistoryEntry] = Field(default_factory=list)

    def open_cycles(self) -> list[Cycle]:
        return sorted(
            (c for c in self.cycles.values() if c.status in OPEN_STATUSES),
            key=lambda c: c.week,
        )

    def recent_titles(self, limit: int = 12) -> list[str]:
        return [h.title for h in self.history[-limit:]]


class StateStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> State:
        if not self.path.exists():
            return State()
        return State.model_validate_json(self.path.read_text(encoding="utf-8"))

    def save(self, state: State) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".state-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(state.model_dump_json(indent=2))
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
