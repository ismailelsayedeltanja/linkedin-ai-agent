import asyncio

import httpx

from linkedin_agent.reddit import RedditClient, parse_comments, parse_listing, rank_posts
from linkedin_agent.state import RedditPost


def listing(*posts):
    return {"data": {"children": [{"kind": "t3", "data": p} for p in posts]}}


def raw(id, sub="LocalLLaMA", score=100, comments=10, **kw):
    return {
        "id": id, "subreddit": sub, "title": f"title {id}", "score": score,
        "num_comments": comments, "permalink": f"/r/{sub}/comments/{id}/x/",
        "url": f"https://www.reddit.com/r/{sub}/comments/{id}/x/", "selftext": "body",
        "created_utc": 1_700_000_000, **kw,
    }


def test_parse_listing_skips_stickied_and_nsfw():
    posts = parse_listing(listing(raw("a"), raw("b", stickied=True), raw("c", over_18=True)))
    assert [p.id for p in posts] == ["a"]
    assert posts[0].permalink == "https://www.reddit.com/r/LocalLLaMA/comments/a/x/"
    assert posts[0].link_url is None


def test_parse_comments():
    data = [listing(raw("a")), {"data": {"children": [
        {"kind": "t1", "data": {"body": "great point"}},
        {"kind": "t1", "data": {"body": "[deleted]"}},
        {"kind": "more", "data": {}},
        {"kind": "t1", "data": {"body": "second"}},
    ]}}]
    assert parse_comments(data, 5) == ["great point", "second"]


def test_rank_normalises_per_subreddit():
    big = [RedditPost(id=f"b{i}", subreddit="singularity", title=f"b{i}", score=5000 - i * 1000,
                      num_comments=0, permalink="") for i in range(3)]
    small = [RedditPost(id="r1", subreddit="Rag", title="r1", score=150, num_comments=0, permalink="")]
    ranked = rank_posts(big + small, keep=2)
    assert {p.id for p in ranked} == {"b0", "r1"}


def test_top_of_week_public_endpoint_skips_failures():
    def handler(request: httpx.Request):
        if "/r/broken/" in request.url.path:
            return httpx.Response(500)
        assert request.url.params["t"] == "week"
        return httpx.Response(200, json=listing(raw("x1", sub="Rag")))

    client = RedditClient("ua", transport=httpx.MockTransport(handler), delay=0)
    posts = asyncio.run(client.top_of_week(["Rag", "broken"], 5))
    assert [p.id for p in posts] == ["x1"]
