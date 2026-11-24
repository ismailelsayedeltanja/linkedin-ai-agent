import asyncio
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from linkedin_agent.agent import Agent, UserError
from linkedin_agent.config import Settings
from linkedin_agent.linkedin import LinkedInAuthError
from linkedin_agent.state import RedditPost, StateStore, Status, Topic

TZ = ZoneInfo("Africa/Cairo")
ANCHOR = date(2026, 11, 8)


class FakeReddit:
    def __init__(self):
        self.calls = 0

    async def top_of_week(self, subs, per_sub):
        self.calls += 1
        return [
            RedditPost(id=f"p{i}", subreddit="LocalLLaMA", title=f"post {i}", score=100 * i,
                       num_comments=i, permalink=f"https://reddit.com/p{i}")
            for i in range(1, 6)
        ]

    async def add_top_comments(self, posts, limit=5):
        for p in posts:
            p.top_comments = ["nice"]


class FakeWriter:
    def __init__(self):
        self.drafts = []
        self.revisions = []
        self.topic_calls = []

    async def propose_topics(self, posts, recent, n=5):
        self.topic_calls.append(recent)
        return [
            Topic(title=f"Topic {i}", summary="s", angle="a", category="RAG",
                  trend_signal="hot", source_ids=[f"p{i}"])
            for i in range(1, 4)
        ]

    async def research_topics(self, recent, reddit_posts=None, n=5, today=None):
        self.topic_calls.append(recent)
        self.research_reddit = [p.id for p in (reddit_posts or [])]
        web = RedditPost(id="w1", kind="web", subreddit="anthropic.com", title="Release notes",
                         permalink="https://www.anthropic.com/news/x", selftext="what it says")
        topics = [Topic(title="Web topic", summary="s", angle="a", category="LLMs",
                        trend_signal="hot", key_facts=["fact 1"], source_ids=["w1"])]
        return topics, [web]

    async def draft_post(self, topic, sources, notes=None, recent_titles=None):
        self.drafts.append((topic.title, [s.id for s in sources], notes))
        return f"draft about {topic.title}"

    async def revise_post(self, draft, instructions, topic, sources, recent_titles=None):
        self.revisions.append(instructions)
        return f"{draft} | {instructions}"


class FakeLinkedIn:
    def __init__(self, fail=None):
        self.published = []
        self.fail = fail

    async def check_token(self):
        pass

    async def publish(self, text):
        if self.fail:
            raise self.fail
        self.published.append(text)
        return "urn:li:share:1"


class Recorder:
    def __init__(self):
        self.events = []

    def kinds(self):
        return [e[0] for e in self.events]

    async def info(self, text): self.events.append(("info", text))
    async def topics(self, c): self.events.append(("topics", c.week))
    async def draft(self, c): self.events.append(("draft", c.draft))
    async def approved(self, c): self.events.append(("approved", c.week))
    async def reminder(self, c): self.events.append(("reminder", c.week))
    async def posted(self, c, url): self.events.append(("posted", url))
    async def post_manually(self, c): self.events.append(("post_manually", c.draft))
    async def failed(self, c): self.events.append(("failed", c.error))


def make(tmp_path, linkedin="ok", now=None, **overrides):
    overrides.setdefault("trend_source", "reddit")
    settings = Settings(
        telegram_bot_token="x", telegram_chat_id=1, anthropic_api_key="k",
        timezone=TZ, schedule_start_date=ANCHOR, post_window_start=time(10),
        post_window_end=time(14), data_dir=tmp_path, **overrides,
    )
    li = FakeLinkedIn() if linkedin == "ok" else linkedin
    rec = Recorder()
    agent = Agent(settings, StateStore(settings.state_file), FakeWriter(), FakeReddit(), li, rec)
    clock = {"now": now or datetime(2026, 11, 1, 9, tzinfo=TZ)}
    agent.now = lambda: clock["now"]
    return agent, rec, clock


def run(coro):
    return asyncio.run(coro)


def test_full_week_flow(tmp_path):
    agent, rec, clock = make(tmp_path)
    slot = agent.slot(0)

    # Too early: nothing happens.
    run(agent.tick(clock["now"]))
    assert rec.kinds() == []

    # 24h before the slot: topics are sent.
    clock["now"] = slot - timedelta(hours=23)
    run(agent.tick(clock["now"]))
    assert "topics" in rec.kinds()
    assert agent.state.cycles[0].status == Status.AWAITING_TOPIC
    # Only sources used by topics are kept.
    assert {p.id for p in agent.state.cycles[0].sources} == {"p1", "p2", "p3"}

    # Running tick again does not resend.
    n = len(rec.events)
    run(agent.tick(clock["now"]))
    assert len(rec.events) == n

    # User types "2 ركز على الـ security" with Arabic digit.
    assert run(agent.handle_text("٢ ركز على الـ security"))
    assert agent.writer.drafts[-1] == ("Topic 2", ["p2"], "ركز على الـ security")
    assert agent.state.cycles[0].status == Status.AWAITING_APPROVAL

    # Free text now means "revise".
    assert run(agent.handle_text("قصّره"))
    assert agent.state.cycles[0].draft == "draft about Topic 2 | قصّره"

    # Undo goes back to the previous draft.
    run(agent.undo(0))
    assert agent.state.cycles[0].draft == "draft about Topic 2"

    # Approve before slot -> waits.
    run(agent.approve(0))
    assert agent.state.cycles[0].status == Status.APPROVED
    assert agent.linkedin.published == []

    # At slot time -> published.
    clock["now"] = slot + timedelta(minutes=1)
    run(agent.tick(clock["now"]))
    assert agent.state.cycles[0].status == Status.POSTED
    assert agent.linkedin.published == ["draft about Topic 2"]
    assert rec.events[-1] == ("posted", "https://www.linkedin.com/feed/update/urn:li:share:1/")
    assert agent.state.history[-1].title == "Topic 2"

    # State survives a restart.
    again = StateStore(agent.settings.state_file).load()
    assert again.cycles[0].status == Status.POSTED

    # Next week's prep sends recent titles so topics are not repeated.
    clock["now"] = agent.slot(1) - timedelta(hours=10)
    run(agent.tick(clock["now"]))
    assert agent.state.cycles[1].status == Status.AWAITING_TOPIC
    assert agent.writer.topic_calls[-1] == ["Topic 2"]


def test_never_posts_without_approval_and_expires(tmp_path):
    agent, rec, clock = make(tmp_path)
    slot = agent.slot(0)
    clock["now"] = slot - timedelta(hours=20)
    run(agent.tick(clock["now"]))
    run(agent.choose_topic(0, 0))

    clock["now"] = slot - timedelta(hours=1)
    run(agent.tick(clock["now"]))
    assert rec.kinds().count("reminder") == 1

    clock["now"] = slot + timedelta(hours=5)
    run(agent.tick(clock["now"]))
    assert agent.linkedin.published == []

    clock["now"] = slot + timedelta(hours=49)
    run(agent.tick(clock["now"]))
    assert agent.state.cycles[0].status == Status.EXPIRED
    assert agent.linkedin.published == []


def test_late_approval_posts_immediately(tmp_path):
    agent, rec, clock = make(tmp_path)
    slot = agent.slot(0)
    clock["now"] = slot - timedelta(hours=2)
    run(agent.tick(clock["now"]))
    run(agent.custom_topic(0, "MCP servers in production"))
    assert agent.writer.drafts[-1][0] == "MCP servers in production"
    clock["now"] = slot + timedelta(hours=3)
    run(agent.approve(0))
    assert agent.state.cycles[0].status == Status.POSTED


def test_publish_failure_can_be_retried(tmp_path):
    li = FakeLinkedIn(fail=LinkedInAuthError("token expired"))
    agent, rec, clock = make(tmp_path, linkedin=li)
    clock["now"] = agent.slot(0) - timedelta(hours=1)
    run(agent.tick(clock["now"]))
    run(agent.choose_topic(0, 0))
    clock["now"] = agent.slot(0) + timedelta(minutes=5)
    run(agent.approve(0))
    assert agent.state.cycles[0].status == Status.FAILED
    assert rec.events[-1] == ("failed", "token expired")
    li.fail = None
    run(agent.publish_now(0))
    assert agent.state.cycles[0].status == Status.POSTED


def test_without_linkedin_sends_text_to_post_manually(tmp_path):
    agent, rec, clock = make(tmp_path, linkedin=None)
    clock["now"] = agent.slot(0) - timedelta(hours=1)
    run(agent.tick(clock["now"]))
    run(agent.set_manual_text(0, "my own text #AI"))
    run(agent.approve(0))
    clock["now"] = agent.slot(0)
    run(agent.tick(clock["now"]))
    assert rec.events[-1] == ("post_manually", "my own text #AI")
    assert agent.state.cycles[0].status == Status.POSTED


def test_pending_input_routes_text(tmp_path):
    agent, rec, clock = make(tmp_path)
    clock["now"] = agent.slot(0) - timedelta(hours=1)
    run(agent.tick(clock["now"]))
    agent.set_pending(0, "custom_topic")
    run(agent.handle_text("1"))  # treated as a custom topic, not a pick
    assert agent.writer.drafts[-1][0] == "1"
    agent.set_pending(0, "edit")
    run(agent.handle_text("خليه أقل رسمية"))
    assert agent.writer.revisions == ["خليه أقل رسمية"]
    assert agent.state.pending_input is None


def test_stale_buttons_raise_user_error(tmp_path):
    agent, rec, clock = make(tmp_path)
    clock["now"] = agent.slot(0) - timedelta(hours=1)
    run(agent.tick(clock["now"]))
    with pytest.raises(UserError):
        run(agent.approve(0))  # nothing to approve yet
    with pytest.raises(UserError):
        run(agent.choose_topic(5, 0))


def test_run_now_starts_next_week_and_then_resends(tmp_path):
    agent, rec, clock = make(tmp_path)
    run(agent.run_now())
    assert list(agent.state.cycles) == [0]
    run(agent.run_now())
    assert rec.kinds().count("topics") == 2
    assert agent.reddit.calls == 1


def test_dry_run_never_calls_linkedin(tmp_path):
    agent, rec, clock = make(tmp_path, dry_run=True)
    clock["now"] = agent.slot(0) - timedelta(hours=1)
    run(agent.tick(clock["now"]))
    run(agent.choose_topic(0, 0))
    clock["now"] = agent.slot(0)
    run(agent.approve(0))
    assert agent.linkedin.published == []
    assert agent.state.cycles[0].status == Status.POSTED


def test_saturday_then_sunday_overlap_routes_text_to_the_earliest_week(tmp_path):
    agent, rec, clock = make(tmp_path)
    sat, sun = agent.slot(6), agent.slot(7)
    assert (sun.date() - sat.date()).days == 1
    clock["now"] = sat - timedelta(hours=2)
    run(agent.tick(clock["now"]))
    run(agent.choose_topic(6, 0))
    clock["now"] = sun - timedelta(hours=20)
    run(agent.tick(clock["now"]))
    assert agent.state.cycles[7].status == Status.AWAITING_TOPIC
    # Saturday's draft is still pending, typed text edits it, not Sunday's.
    run(agent.handle_text("ضيف مثال"))
    assert agent.writer.revisions == ["ضيف مثال"]
    assert agent.state.cycles[7].status == Status.AWAITING_TOPIC


def test_8days_mode_flow(tmp_path):
    agent, rec, clock = make(tmp_path, rotation="8days")
    assert (agent.slot(1).date() - agent.slot(0).date()).days == 8
    clock["now"] = agent.slot(1) - timedelta(hours=3)
    run(agent.tick(clock["now"]))
    assert list(agent.state.cycles) == [1]


def test_old_open_weeks_expire_after_downtime(tmp_path):
    agent, rec, clock = make(tmp_path)
    clock["now"] = agent.slot(0) - timedelta(hours=1)
    run(agent.tick(clock["now"]))
    run(agent.choose_topic(0, 0))
    run(agent.approve(0))
    # Bot was offline for three weeks.
    clock["now"] = agent.slot(3) - timedelta(hours=30)
    run(agent.tick(clock["now"]))
    assert agent.state.cycles[0].status == Status.EXPIRED
    assert agent.linkedin.published == []


class BrokenReddit(FakeReddit):
    async def top_of_week(self, subs, per_sub):
        from linkedin_agent.reddit import RedditError
        raise RedditError("403 Blocked")


def test_web_mode_needs_no_reddit(tmp_path):
    agent, rec, clock = make(tmp_path, trend_source="web")
    run(agent.run_now())
    cyc = agent.state.cycles[0]
    assert agent.reddit.calls == 0
    assert cyc.topics[0].title == "Web topic"
    assert [p.label for p in cyc.sources] == ["anthropic.com"]
    run(agent.choose_topic(0, 0))
    assert agent.writer.drafts[-1] == ("Web topic", ["w1"], None)


def test_both_mode_falls_back_to_web_when_reddit_is_blocked(tmp_path):
    agent, rec, clock = make(tmp_path, trend_source="both")
    agent.reddit = BrokenReddit()
    run(agent.run_now())
    assert agent.state.cycles[0].status == Status.AWAITING_TOPIC
    assert agent.writer.research_reddit == []


def test_both_mode_passes_reddit_posts_to_research(tmp_path):
    agent, rec, clock = make(tmp_path, trend_source="both")
    run(agent.run_now())
    assert len(agent.writer.research_reddit) == 5
