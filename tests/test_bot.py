import asyncio
from datetime import datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from linkedin_agent.bot import Bot, TelegramNotifier, _split
from linkedin_agent.config import Settings
from linkedin_agent.state import Cycle, RedditPost, Status, Topic

TZ = ZoneInfo("Africa/Cairo")


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((text, kw))


def cycle(**kw):
    now = datetime(2026, 11, 8, 10, 47, tzinfo=TZ)
    return Cycle(
        week=0, slot=now, status=Status.AWAITING_TOPIC, created_at=now, updated_at=now,
        topics=[Topic(title=f"<T{i}> & co", summary="s" * 300, angle="a", category="RAG",
                      trend_signal="hot", source_ids=["p1"]) for i in range(5)],
        sources=[RedditPost(id="p1", subreddit="Rag", title="x", score=1, num_comments=1,
                            permalink="https://www.reddit.com/r/Rag/comments/p1/x/")],
        **kw,
    )


def notifier():
    fake = FakeBot()
    return TelegramNotifier(SimpleNamespace(bot=fake), 42), fake


def test_topics_message_escapes_html_and_has_buttons():
    n, fake = notifier()
    asyncio.run(n.topics(cycle()))
    text, kw = fake.sent[-1]
    assert "&lt;T0&gt; &amp; co" in text
    assert 'href="https://www.reddit.com/r/Rag/comments/p1/x/"' in text
    buttons = [b.callback_data for row in kw["reply_markup"].inline_keyboard for b in row]
    assert buttons[:5] == [f"pick:0:{i}" for i in range(5)]
    assert all(len(b.encode()) <= 64 for b in buttons)


def test_draft_message_plain_text_with_actions():
    n, fake = notifier()
    c = cycle(draft="بص يا سيدي (test) #AI", chosen=Topic(title="t", summary="", angle="",
                                                          category="c", trend_signal=""))
    c.status = Status.AWAITING_APPROVAL
    c.draft_history = ["old"]
    asyncio.run(n.draft(c))
    text, kw = fake.sent[-1]
    assert kw["parse_mode"] is None
    assert "بص يا سيدي (test) #AI" in text
    buttons = [b.callback_data for row in kw["reply_markup"].inline_keyboard for b in row]
    assert {"approve:0", "edit:0", "redraft:0", "undo:0", "now:0", "skip:0"} <= set(buttons)


def test_split_keeps_messages_under_limit():
    parts = _split("\n\n".join(["x" * 1500] * 5), limit=4000)
    assert all(len(p) <= 4000 for p in parts)
    assert len(parts) == 3


def test_bot_builds_with_and_without_chat_id(tmp_path):
    base = dict(telegram_bot_token="123:abc", anthropic_api_key="k", data_dir=tmp_path,
                post_window_start=time(10), post_window_end=time(14))
    assert Bot(Settings(telegram_chat_id=None, **base)).agent is None
    assert Bot(Settings(telegram_chat_id=7, **base)).agent is not None


class FakeChat:
    def __init__(self, id):
        self.id = id
        self.sent = []

    async def send_message(self, text, **kw):
        self.sent.append(text)


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.answered = False

    async def answer(self, *a, **kw):
        self.answered = True

    async def edit_message_reply_markup(self, markup):
        pass


def test_buttons_and_text_drive_the_agent(tmp_path):
    from tests.test_agent import FakeLinkedIn, FakeReddit, FakeWriter, Recorder
    from linkedin_agent.agent import Agent
    from linkedin_agent.state import StateStore

    settings = Settings(telegram_bot_token="123:abc", telegram_chat_id=7, anthropic_api_key="k",
                        data_dir=tmp_path, trend_source="reddit", post_window_start=time(10), post_window_end=time(14))
    bot = Bot(settings)
    rec = Recorder()
    bot.agent = Agent(settings, StateStore(settings.state_file), FakeWriter(), FakeReddit(),
                      FakeLinkedIn(), rec)
    chat = FakeChat(7)

    def press(data):
        q = FakeQuery(data)
        asyncio.run(bot._guard(bot.on_button)(
            SimpleNamespace(effective_chat=chat, callback_query=q), None))
        return q

    def say(text):
        asyncio.run(bot._guard(bot.on_text)(
            SimpleNamespace(effective_chat=chat, callback_query=None,
                            message=SimpleNamespace(text=text)), None))

    asyncio.run(bot._guard(bot.cmd_run)(SimpleNamespace(effective_chat=chat, callback_query=None), None))
    assert "topics" in rec.kinds()
    assert press("pick:0:1").answered
    assert bot.agent.state.cycles[0].status == Status.AWAITING_APPROVAL
    press("edit:0")
    say("قصّره")
    assert bot.agent.writer.revisions == ["قصّره"]
    press("approve:0")
    assert bot.agent.state.cycles[0].status in (Status.APPROVED, Status.POSTED)
    press("approve:0")  # stale button
    assert chat.sent[-1].startswith("⚠️")

    # Someone else can't use the bot.
    stranger = FakeChat(999)
    asyncio.run(bot._guard(bot.on_text)(
        SimpleNamespace(effective_chat=stranger, callback_query=None,
                        message=SimpleNamespace(text="hi")), None))
    assert stranger.sent == []
