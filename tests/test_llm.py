import asyncio
import json
from types import SimpleNamespace

from linkedin_agent.llm import Writer
from linkedin_agent.state import RedditPost, Topic


class FakeStream:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get_final_message(self):
        return self.response


class FakeClient:
    def __init__(self, texts):
        self.texts = list(texts)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self.stream))

    def stream(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        item = self.texts.pop(0)
        if isinstance(item, SimpleNamespace):  # a full prepared response
            return FakeStream(item)
        return FakeStream(SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=item)],
        ))


def test_propose_topics_parses_and_filters_ids():
    payload = {"topics": [{"title": "t", "summary": "s", "angle": "a", "category": "RAG",
                           "trend_signal": "hot", "source_ids": ["p1", "bogus"]}]}
    client = FakeClient([json.dumps(payload)])
    writer = Writer(None, "persona", client=client)
    posts = [RedditPost(id="p1", subreddit="Rag", title="x", score=1, num_comments=1, permalink="")]
    topics = asyncio.run(writer.propose_topics(posts, ["old"]))
    assert topics[0].source_ids == ["p1"]
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["fallbacks"] == "default"
    assert "old" in call["messages"][0]["content"]


def test_long_draft_gets_shortened():
    client = FakeClient(["x" * 2900, "short version"])
    writer = Writer(None, "persona", client=client, use_fallbacks=False)
    topic = Topic(title="t", summary="s", angle="a", category="c", trend_signal="h")
    assert asyncio.run(writer.draft_post(topic, [])) == "short version"
    assert "fallbacks" not in client.calls[0]


def resp(stop, *blocks):
    return SimpleNamespace(stop_reason=stop, content=list(blocks))


def submit(id, data):
    return SimpleNamespace(type="tool_use", id=id, name="submit_topics", input=data)


GOOD = {"topics": [{
    "title": "t", "summary": "s", "angle": "a", "category": "AI Agents", "trend_signal": "hot",
    "key_facts": ["v2 released on Nov 1"],
    "sources": [
        {"title": "HN thread", "url": "https://news.ycombinator.com/item?id=1", "site": "Hacker News", "note": "n"},
        {"title": "reddit", "url": "https://old.reddit.com/r/Rag/comments/p1/x/", "site": "reddit", "note": "n"},
    ],
}]}


def test_research_handles_pause_bad_input_and_reuses_reddit_posts():
    from datetime import date
    client = FakeClient([
        resp("pause_turn", SimpleNamespace(type="server_tool_use", id="s1", name="web_search", input={}),
             SimpleNamespace(type="web_search_tool_result", content=[{"url": "u"}])),
        resp("tool_use", submit("u1", {"topics": "oops"})),
        resp("tool_use", SimpleNamespace(type="text", text="done"), submit("u2", GOOD)),
    ])
    writer = Writer(None, "persona", client=client)
    reddit = [RedditPost(id="p1", subreddit="Rag", title="x", score=300, num_comments=9,
                         permalink="https://www.reddit.com/r/Rag/comments/p1/x/")]
    topics, sources = asyncio.run(writer.research_topics(["old"], reddit, today=date(2026, 11, 2)))

    assert topics[0].key_facts == ["v2 released on Nov 1"]
    assert [s.id for s in sources] == ["w1", "p1"]
    assert sources[0].kind == "web" and sources[0].label == "Hacker News"
    assert sources[1].score == 300  # the real Reddit post was reused
    assert topics[0].source_ids == ["w1", "p1"]

    first = client.calls[0]
    assert [t["name"] for t in first["tools"]] == ["web_search", "web_fetch", "submit_topics"]
    assert "2026-10-26" in first["messages"][0]["content"]
    assert "r/Rag" in first["messages"][0]["content"]
    # After pause_turn the paused assistant turn is re-sent with no extra user message.
    assert client.calls[1]["messages"][-1]["role"] == "assistant"
    # Invalid submit gets an error tool_result.
    last_user = client.calls[2]["messages"][-1]
    assert last_user["content"][0]["is_error"] is True


def test_research_nudges_when_no_submit():
    client = FakeClient([
        resp("end_turn", SimpleNamespace(type="web_search_tool_result", content=[]),
             SimpleNamespace(type="text", text="here are topics...")),
        resp("tool_use", submit("u1", GOOD)),
    ])
    topics, _ = asyncio.run(Writer(None, "p", client=client).research_topics([]))
    assert len(topics) == 1
    assert "submit_topics" in client.calls[1]["messages"][-1]["content"]


def test_research_refuses_topics_without_a_working_search():
    import pytest
    from linkedin_agent.llm import LLMError
    client = FakeClient([
        resp("tool_use", SimpleNamespace(type="web_search_tool_result",
                                         content=SimpleNamespace(error_code="unavailable")),
             submit("u1", GOOD)),
    ])
    with pytest.raises(LLMError, match="unavailable"):
        asyncio.run(Writer(None, "p", client=client).research_topics([]))
