
#العقل المنظم (Orchestrator) — أضخم ملف في المشروع، وبيدير دورة حياة البوست بالكامل (البحث -> كتابة المسودة -> التعديل حسب ملاحظاتك -> التجهيز للنشر).
#لاحظ إن agent.py مبيعملش import لـ bot.py ولا لمكتبة telegram نهائياً!
#فصل تام بين الإيجنت وتيليجرام (Hexagonal Architecture) بحيث لو حبيت تغير واجهة المستخدم (مثلاً ويب أو واتساب) مش هتحتاج تعدل في المنطق الداخلي للإيجنت.



"""The weekly workflow, independent of Telegram.

    prep time  -> fetch Reddit trends, ask Claude for topics, send them to the user
    user picks -> Claude writes the post, send the draft to the user
    user edits -> Claude revises (as many rounds as needed)
    approve    -> wait for the slot, then publish to LinkedIn

Nothing is ever posted without an explicit approval from the user.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Protocol

from .config import Settings
from .linkedin import LinkedInClient, LinkedInError, post_url
from .llm import LINKEDIN_MAX_CHARS, LLMError, Writer
from .reddit import RedditClient, RedditError, rank_posts
from .schedule import candidate_weeks, current_index, next_sunday, post_slot
from .state import Cycle, HistoryEntry, PendingInput, State, StateStore, Status, Topic

log = logging.getLogger(__name__)

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
PICK_RE = re.compile(r"^\s*([1-9])\s*[-:.)،]?\s*(.*)$", re.S)
RETRY_AFTER = timedelta(hours=1)


class Notifier(Protocol):
    async def info(self, text: str) -> None: ...
    async def topics(self, cycle: Cycle) -> None: ...
    async def draft(self, cycle: Cycle) -> None: ...
    async def approved(self, cycle: Cycle) -> None: ...
    async def reminder(self, cycle: Cycle) -> None: ...
    async def posted(self, cycle: Cycle, url: str | None) -> None: ...
    async def post_manually(self, cycle: Cycle) -> None: ...
    async def failed(self, cycle: Cycle) -> None: ...


class UserError(Exception):
    """Something the user should be told (stale button, wrong state...)."""


class Agent:
    def __init__(
        self,
        settings: Settings,
        store: StateStore,
        writer: Writer,
        reddit: RedditClient,
        linkedin: LinkedInClient | None,
        notifier: Notifier,
    ):
        self.settings = settings
        self.store = store
        self.writer = writer
        self.reddit = reddit
        self.linkedin = linkedin
        self.notifier = notifier
        self.state: State = store.load()
        self._lock = asyncio.Lock()
        self._retry_after: dict[int, datetime] = {}

    # ------------------------------------------------------------------ helpers

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    def now(self) -> datetime:
        return datetime.now(self.settings.timezone)

    def save(self) -> None:
        self.store.save(self.state)

    def anchor(self):
        if self.settings.schedule_start_date:
            anchor = self.settings.schedule_start_date
        elif self.state.anchor:
            anchor = self.state.anchor
        else:
            anchor = next_sunday(self.now().date())
        if self.state.anchor != anchor:
            self.state.anchor = anchor
            self.save()
        return anchor

    def slot(self, week: int) -> datetime:
        s = self.settings
        return post_slot(
            self.anchor(), week, s.timezone, s.post_window_start, s.post_window_end, s.rotation
        )

    def upcoming_slots(self, count: int = 4) -> list[tuple[int, datetime]]:
        now = self.now()
        week = max(0, current_index(self.anchor(), now, self.settings.rotation) - 1)
        out = []
        while len(out) < count:
            slot = self.slot(week)
            if slot > now:
                out.append((week, slot))
            week += 1
        return out

    def cycle(self, week: int, *allowed: Status) -> Cycle:
        cyc = self.state.cycles.get(week)
        if cyc is None:
            raise UserError("الأسبوع ده مش موجود. ابعت /status.")
        if allowed and cyc.status not in allowed:
            raise UserError("الزرار ده قديم، الحالة اتغيرت. ابعت /status تشوف الوضع الحالي.")
        return cyc

    def _touch(self, cyc: Cycle) -> None:
        cyc.updated_at = self.now()
        self.save()

    # ------------------------------------------------------------- scheduling

    async def tick(self, now: datetime | None = None) -> None:
        """Run periodically. Starts due cycles, publishes approved posts,
        sends reminders and expires abandoned weeks."""
        now = now or self.now()
        async with self._lock:
            prep = timedelta(hours=self.settings.prep_hours_before)
            expire = timedelta(hours=self.settings.expire_hours_after)
            remind_before = min(timedelta(hours=3), prep / 2)
            weeks = set(candidate_weeks(self.anchor(), now, self.settings.rotation))
            # Also look at older weeks still open (e.g. the bot was offline for a while).
            weeks.update(c.week for c in self.state.open_cycles())
            for week in sorted(weeks):
                slot = self.slot(week)
                cyc = self.state.cycles.get(week)
                if cyc is None:
                    if slot - prep <= now < slot + expire:
                        retry = self._retry_after.get(week)
                        if retry is None or now >= retry:
                            await self._start_cycle(week)
                    continue
                if cyc.status not in (Status.AWAITING_TOPIC, Status.AWAITING_APPROVAL, Status.APPROVED):
                    continue
                if now >= cyc.slot + expire:
                    await self._expire(cyc)
                elif cyc.status == Status.APPROVED:
                    if now >= cyc.slot:
                        await self._publish(cyc)
                elif now >= cyc.slot - remind_before and not cyc.reminded:
                    cyc.reminded = True
                    self._touch(cyc)
                    await self.notifier.reminder(cyc)

    async def _expire(self, cyc: Cycle) -> None:
        was_approved = cyc.status == Status.APPROVED
        cyc.status = Status.EXPIRED
        if self.state.pending_input and self.state.pending_input.week == cyc.week:
            self.state.pending_input = None
        self._touch(cyc)
        if was_approved:
            msg = "⌛ البوست اللي وافقت عليه منشرش في ميعاده (البوت كان واقف)، وبقى قديم فمش هنشره."
        else:
            msg = "⌛ محدش وافق على بوست الأسبوع ده في الوقت، فاتلغى."
        await self.notifier.info(msg + " هبعتلك مواضيع جديدة قبل الميعاد الجاي.")

    async def run_now(self) -> None:
        """Manual trigger (/run): resend the open cycle or start the next one now."""
        async with self._lock:
            open_cycles = self.state.open_cycles()
            if open_cycles:
                await self._resend(open_cycles[0])
                return
            now = self.now()
            expire = timedelta(hours=self.settings.expire_hours_after)
            week = max(0, current_index(self.anchor(), now, self.settings.rotation) - 1)
            while week in self.state.cycles or self.slot(week) + expire <= now:
                week += 1
            await self._start_cycle(week)

    async def _resend(self, cyc: Cycle) -> None:
        if cyc.status == Status.AWAITING_TOPIC:
            await self.notifier.topics(cyc)
        elif cyc.status in (Status.AWAITING_APPROVAL,):
            await self.notifier.draft(cyc)
        elif cyc.status == Status.APPROVED:
            await self.notifier.approved(cyc)
        elif cyc.status == Status.FAILED:
            await self.notifier.failed(cyc)

    async def _start_cycle(self, week: int, exclude_titles: list[str] | None = None) -> None:
        slot = self.slot(week)
        s = self.settings
        await self.notifier.info(
            "🔎 بدوّر على أهم ترندات الـ AI والـ Software الأسبوع ده وبختار مواضيع... "
            + ("(البحث على الويب بياخد دقيقتين تلاتة)" if s.use_web else "")
        )
        avoid = self.state.recent_titles() + (exclude_titles or [])
        ranked: list = []
        try:
            if s.use_reddit:
                try:
                    ranked = rank_posts(
                        await self.reddit.top_of_week(s.subreddits, s.posts_per_subreddit)
                    )
                except RedditError as exc:
                    if not s.use_web:
                        raise
                    log.warning("Reddit unavailable, using web search only: %s", exc)
            if s.use_web:
                topics, sources = await self.writer.research_topics(
                    avoid, ranked[:60], today=self.now().date()
                )
            else:
                topics = await self.writer.propose_topics(ranked, avoid)
                sources = ranked
        except (RedditError, LLMError) as exc:
            log.exception("Could not prepare week %s", week)
            self._retry_after[week] = self.now() + RETRY_AFTER
            await self.notifier.info(
                f"⚠️ معرفتش أجهز مواضيع الأسبوع: {exc}\nهحاول تاني بعد ساعة، أو ابعت /run."
            )
            return

        used = {i for t in topics for i in t.source_ids}
        now = self.now()
        existing = self.state.cycles.get(week)
        cyc = Cycle(
            week=week,
            slot=slot,
            status=Status.AWAITING_TOPIC,
            topics=topics,
            sources=[p for p in sources if p.id in used],
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        self.state.cycles[week] = cyc
        self._retry_after.pop(week, None)
        self.save()
        await self.notifier.topics(cyc)
        await self._check_linkedin()

    async def _check_linkedin(self) -> None:
        if self.settings.dry_run:
            return
        if self.linkedin is None:
            await self.notifier.info(
                "ℹ️ LinkedIn مش متوصل (مفيش LINKEDIN_ACCESS_TOKEN)، فلما ييجي الميعاد "
                "هبعتلك البوست جاهز وانت تنشره بنفسك."
            )
            return
        try:
            await self.linkedin.check_token()
        except LinkedInError as exc:
            await self.notifier.info(f"⚠️ خلي بالك: {exc}")
        except Exception as exc:  # network hiccup: not fatal now, publish will retry
            log.warning("LinkedIn token check failed: %s", exc)

    # ------------------------------------------------------------ user actions

    async def regenerate_topics(self, week: int) -> None:
        async with self._lock:
            cyc = self.cycle(week, Status.AWAITING_TOPIC)
            await self._start_cycle(week, exclude_titles=[t.title for t in cyc.topics])

    async def choose_topic(self, week: int, index: int, notes: str | None = None) -> None:
        async with self._lock:
            await self._choose_topic(week, index, notes)

    async def _choose_topic(self, week: int, index: int, notes: str | None) -> None:
        cyc = self.cycle(week, Status.AWAITING_TOPIC, Status.AWAITING_APPROVAL)
        if not 0 <= index < len(cyc.topics):
            raise UserError("رقم الموضوع ده مش موجود.")
        cyc.chosen = cyc.topics[index]
        cyc.notes = notes or None
        await self._write_draft(cyc)

    async def custom_topic(self, week: int, text: str) -> None:
        async with self._lock:
            await self._custom_topic(week, text)

    async def _custom_topic(self, week: int, text: str) -> None:
        cyc = self.cycle(week, Status.AWAITING_TOPIC, Status.AWAITING_APPROVAL)
        cyc.chosen = Topic(
            title=text.strip()[:200],
            summary=text.strip(),
            angle="Use the author's description above as the angle.",
            category="Custom",
            trend_signal="the author's own idea",
            source_ids=[],
        )
        cyc.notes = None
        await self._write_draft(cyc)

    async def _write_draft(self, cyc: Cycle) -> None:
        assert cyc.chosen is not None
        await self.notifier.info(f"✍️ بكتب البوست عن: {cyc.chosen.title}")
        sources = cyc.sources_for(cyc.chosen)
        try:
            if self.settings.use_reddit:
                await self.reddit.add_top_comments([p for p in sources if p.kind == "reddit"][:3])
            draft = await self.writer.draft_post(
                cyc.chosen, sources, cyc.notes, self.state.recent_titles()
            )
        except LLMError as exc:
            await self.notifier.info(f"⚠️ حصلت مشكلة وأنا بكتب: {exc}\nجرب تاني.")
            return
        self._set_draft(cyc, draft)
        await self.notifier.draft(cyc)

    def _set_draft(self, cyc: Cycle, draft: str) -> None:
        if cyc.draft:
            cyc.draft_history.append(cyc.draft)
            cyc.draft_history = cyc.draft_history[-10:]
        cyc.draft = draft
        cyc.status = Status.AWAITING_APPROVAL
        cyc.error = None
        self._touch(cyc)

    async def redraft(self, week: int) -> None:
        async with self._lock:
            cyc = self.cycle(week, Status.AWAITING_APPROVAL)
            if cyc.chosen is None:
                raise UserError("مفيش موضوع متختار.")
            await self._write_draft(cyc)

    async def revise(self, week: int, instructions: str) -> None:
        async with self._lock:
            await self._revise(week, instructions)

    async def _revise(self, week: int, instructions: str) -> None:
        cyc = self.cycle(week, Status.AWAITING_APPROVAL, Status.APPROVED)
        if not cyc.draft:
            raise UserError("مفيش مسودة أعدّل عليها.")
        await self.notifier.info("🛠️ بعدّل البوست...")
        sources = cyc.sources_for(cyc.chosen) if cyc.chosen else []
        try:
            draft = await self.writer.revise_post(
                cyc.draft, instructions, cyc.chosen, sources, self.state.recent_titles()
            )
        except LLMError as exc:
            await self.notifier.info(f"⚠️ معرفتش أعدّل: {exc}")
            return
        self._set_draft(cyc, draft)
        await self.notifier.draft(cyc)

    async def undo(self, week: int) -> None:
        async with self._lock:
            cyc = self.cycle(week, Status.AWAITING_APPROVAL)
            if not cyc.draft_history:
                raise UserError("مفيش نسخة قبل كده.")
            cyc.draft = cyc.draft_history.pop()
            self._touch(cyc)
            await self.notifier.draft(cyc)

    async def set_manual_text(self, week: int, text: str) -> None:
        async with self._lock:
            await self._set_manual_text(week, text)

    async def _set_manual_text(self, week: int, text: str) -> None:
        cyc = self.cycle(week, Status.AWAITING_TOPIC, Status.AWAITING_APPROVAL, Status.APPROVED)
        if len(text) > LINKEDIN_MAX_CHARS:
            raise UserError(f"النص {len(text)} حرف، والـ max بتاع LinkedIn هو 3000.")
        if cyc.chosen is None:
            cyc.chosen = Topic(
                title=text.strip().splitlines()[0][:120],
                summary="",
                angle="",
                category="Custom",
                trend_signal="written by the author",
            )
        self._set_draft(cyc, text.strip())
        await self.notifier.draft(cyc)

    def set_pending(self, week: int, kind: str) -> None:
        self.state.pending_input = PendingInput(week=week, kind=kind)
        self.save()

    def clear_pending(self) -> None:
        self.state.pending_input = None
        self.save()

    async def handle_text(self, text: str) -> bool:
        """Route a free-text message. Returns False if nothing was waiting for text."""
        async with self._lock:
            pending = self.state.pending_input
            if pending:
                self.state.pending_input = None
                self.save()
                if pending.kind == "custom_topic":
                    await self._custom_topic(pending.week, text)
                elif pending.kind == "edit":
                    await self._revise(pending.week, text)
                elif pending.kind == "manual_text":
                    await self._set_manual_text(pending.week, text)
                return True

            # No explicit request: guess from the state of the most urgent open week.
            for cyc in self.state.open_cycles():
                if cyc.status == Status.AWAITING_APPROVAL:
                    await self._revise(cyc.week, text)
                    return True
                if cyc.status == Status.AWAITING_TOPIC:
                    m = PICK_RE.match(text.translate(ARABIC_DIGITS))
                    if m and 1 <= int(m.group(1)) <= len(cyc.topics):
                        await self._choose_topic(cyc.week, int(m.group(1)) - 1, m.group(2).strip())
                    else:
                        await self._custom_topic(cyc.week, text)
                    return True
            return False

    async def approve(self, week: int) -> None:
        async with self._lock:
            cyc = self.cycle(week, Status.AWAITING_APPROVAL)
            cyc.status = Status.APPROVED
            self._touch(cyc)
            if self.now() >= cyc.slot:
                await self._publish(cyc)
            else:
                await self.notifier.approved(cyc)

    async def unapprove(self, week: int) -> None:
        async with self._lock:
            cyc = self.cycle(week, Status.APPROVED)
            cyc.status = Status.AWAITING_APPROVAL
            self._touch(cyc)
            await self.notifier.draft(cyc)

    async def publish_now(self, week: int) -> None:
        async with self._lock:
            cyc = self.cycle(week, Status.AWAITING_APPROVAL, Status.APPROVED, Status.FAILED)
            await self._publish(cyc)

    async def mark_posted_manually(self, week: int) -> None:
        async with self._lock:
            cyc = self.cycle(week, Status.FAILED, Status.APPROVED, Status.AWAITING_APPROVAL)
            self._mark_posted(cyc, None)
            await self.notifier.info("👍 تمام، سجلته إنه اتنشر.")

    async def skip(self, week: int) -> None:
        async with self._lock:
            cyc = self.cycle(week, *(s for s in Status if s not in (Status.POSTED,)))
            cyc.status = Status.SKIPPED
            if self.state.pending_input and self.state.pending_input.week == week:
                self.state.pending_input = None
            self._touch(cyc)
            await self.notifier.info("⏭️ تمام، مفيش بوست الأسبوع ده.")

    # ---------------------------------------------------------------- publish

    async def _publish(self, cyc: Cycle) -> None:
        assert cyc.draft
        if self.settings.dry_run:
            self._mark_posted(cyc, None)
            await self.notifier.info("🧪 DRY_RUN شغال، فمنشرتش على LinkedIn بجد. ده كان النص:")
            await self.notifier.post_manually(cyc)
            return
        if self.linkedin is None:
            self._mark_posted(cyc, None)
            await self.notifier.post_manually(cyc)
            return
        try:
            urn = await self.linkedin.publish(cyc.draft)
        except Exception as exc:  # noqa: BLE001 - any failure must reach the user
            log.exception("Publishing week %s failed", cyc.week)
            cyc.status = Status.FAILED
            cyc.error = str(exc)
            self._touch(cyc)
            await self.notifier.failed(cyc)
            return
        self._mark_posted(cyc, urn or None)
        await self.notifier.posted(cyc, post_url(urn) if urn else None)

    def _mark_posted(self, cyc: Cycle, urn: str | None) -> None:
        cyc.status = Status.POSTED
        cyc.linkedin_post_urn = urn
        cyc.error = None
        self.state.history.append(
            HistoryEntry(
                week=cyc.week,
                title=cyc.chosen.title if cyc.chosen else (cyc.draft or "")[:80],
                category=cyc.chosen.category if cyc.chosen else "Custom",
                posted_at=self.now(),
                urn=urn,
            )
        )
        self._touch(cyc)
