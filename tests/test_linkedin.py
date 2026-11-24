import asyncio
import json
from datetime import date

import httpx
import pytest

from linkedin_agent.linkedin import (
    LinkedInAuthError,
    LinkedInClient,
    default_api_version,
    to_little_text,
)


def test_little_text_escapes_and_hashtags():
    text = "الـ RAG (retrieval) مهم [جداً] @all\n\n#AI #RAG #AI_Agents"
    out = to_little_text(text)
    assert "\\(retrieval\\)" in out
    assert "\\[جداً\\]" in out
    assert "\\@all" in out
    assert "{hashtag|\\#|AI}" in out
    assert "{hashtag|\\#|AI_Agents}" in out


def test_little_text_ignores_hash_inside_words():
    assert to_little_text("C# rocks") == "C\\# rocks"


def test_default_api_version():
    assert default_api_version(date(2026, 11, 2)) == "202608"
    assert default_api_version(date(2026, 2, 10)) == "202511"


def _client(handler, urn=None):
    return LinkedInClient("tok", urn, "202608", transport=httpx.MockTransport(handler))


def test_publish_sends_post_and_returns_urn():
    seen = {}

    def handler(request: httpx.Request):
        if request.url.path == "/v2/userinfo":
            return httpx.Response(200, json={"sub": "abc123"})
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, headers={"x-restli-id": "urn:li:share:999"})

    urn = asyncio.run(_client(handler).publish("Hello (world) #AI"))
    assert urn == "urn:li:share:999"
    assert seen["body"]["author"] == "urn:li:person:abc123"
    assert seen["body"]["commentary"] == "Hello \\(world\\) {hashtag|\\#|AI}"
    assert seen["headers"]["LinkedIn-Version"] == "202608"
    assert seen["headers"]["Authorization"] == "Bearer tok"


def test_expired_token_raises_auth_error():
    client = _client(lambda r: httpx.Response(401, json={}), urn="urn:li:person:x")
    with pytest.raises(LinkedInAuthError):
        asyncio.run(client.publish("hi"))
