##طبقة الاتصال المباشر بـ Claude (anthropic) — حجمه الكبير يشير لوجود تعامل منظم مع الـ API (مثل الـ structured outputs أو tool calls أو معالجة الأخطاء والـ retries).

"""Claude calls: propose topics and write / revise the post."""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta, timezone

import anthropic
import httpx
from . import prompts
from .state import RedditPost, Topic

log = logging.getLogger(__name__)

LINKEDIN_MAX_CHARS = 3000
TARGET_MAX_CHARS = 2800
WEB_SEARCH_MAX_USES = 15
WEB_FETCH_MAX_USES = 8
MAX_RESEARCH_TURNS = 8

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search"


class LLMError(RuntimeError):
    pass


def format_posts_for_topics(posts: list[RedditPost]) -> str:
    lines = []
    now = datetime.now(timezone.utc).timestamp()
    for p in posts:
        age_days = max(0, int((now - p.created_utc) / 86400)) if p.created_utc else "?"
        block = (
            f"[id={p.id}] r/{p.subreddit} | {p.score} upvotes | {p.num_comments} comments | "
            f"{age_days}d ago" + (f" | flair: {p.flair}" if p.flair else "") + f"\n{p.title}"
        )
        if p.link_url:
            block += f"\nlink: {p.link_url}"
        if p.selftext:
            block += f"\n{p.selftext}"
        lines.append(block)
    return "\n\n".join(lines)


def format_sources_for_writer(posts: list[RedditPost]) -> str:
    if not posts:
        return "(no source posts, rely on the topic description only)"
    blocks = []
    for p in posts:
        if p.kind != "reddit":
            blocks.append(f"- {p.label}: {p.title}\n  url: {p.permalink}\n  notes: {p.selftext}")
            continue
        block = f"- r/{p.subreddit} ({p.score} upvotes, {p.num_comments} comments): {p.title}"
        if p.link_url:
            block += f"\n  link: {p.link_url}"
        if p.selftext:
            block += f"\n  post: {p.selftext}"
        for c in p.top_comments:
            block += f"\n  top comment: {c}"
        blocks.append(block)
    return "\n".join(blocks)


def _norm_url(url: str) -> str:
    url = re.sub(r"^https?://(www\.|old\.|new\.)?", "", url.strip().lower())
    return url.split("?")[0].split("#")[0].rstrip("/")


def _parse_submitted(
    data: object, reddit_posts: list[RedditPost]
) -> tuple[list[Topic], list[RedditPost]]:
    """Validate submit_topics input and turn its sources into RedditPost objects
    (reusing the real Reddit post when Claude cites one, so we keep its stats)."""
    if not isinstance(data, dict) or not isinstance(data.get("topics"), list) or not data["topics"]:
        raise ValueError("'topics' must be a non-empty list")
    by_url = {_norm_url(p.permalink): p for p in reddit_posts}
    topics: list[Topic] = []
    sources: dict[str, RedditPost] = {}
    for t in data["topics"]:
        ids = []
        for src in t.get("sources", []):
            url = str(src["url"])
            known = by_url.get(_norm_url(url))
            if known is None:
                key = _norm_url(url)
                known = sources.get(key) or RedditPost(
                    id=f"w{len(sources) + 1}",
                    kind="web",
                    subreddit=str(src.get("site") or key.split("/")[0]),
                    title=str(src.get("title") or url),
                    permalink=url,
                    selftext=str(src.get("note") or ""),
                )
                sources[key] = known
            else:
                sources[_norm_url(url)] = known
            ids.append(known.id)
        topics.append(
            Topic(
                title=t["title"],
                summary=t["summary"],
                angle=t["angle"],
                category=t["category"],
                trend_signal=t["trend_signal"],
                key_facts=[str(f) for f in t.get("key_facts", [])],
                source_ids=ids,
            )
        )
    return topics, list(sources.values())


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {t}" for t in items) if items else "(none yet)"


###Groq--------

async def _fetch_hn_trends(since_date: date, limit: int = 20) -> list[RedditPost]:
    """Fetch recent AI & software engineering stories from Hacker News (free, no key)."""
    since_ts = int(
        datetime.combine(since_date, datetime.min.time(), tzinfo=timezone.utc).timestamp()
    )
    queries = ["AI LLM agent", "software engineering programming"]
    seen: dict[str, RedditPost] = {}
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            for q in queries:
                resp = await client.get(
                    HN_SEARCH_URL,
                    params={
                        "query": q,
                        "tags": "story",
                        "numericFilters": f"created_at_i>{since_ts},points>30",
                        "hitsPerPage": 15,
                    },
                )
                resp.raise_for_status()
                for hit in resp.json().get("hits", []):
                    oid = str(hit.get("objectID", ""))
                    if not oid or oid in seen:
                        continue
                    url = hit.get("url") or f"https://news.ycombinator.com/item?id={oid}"
                    seen[oid] = RedditPost(
                        id=f"hn_{oid}",
                        kind="web",
                        subreddit="HackerNews",
                        title=hit.get("title") or "",
                        score=int(hit.get("points") or 0),
                        num_comments=int(hit.get("num_comments") or 0),
                        permalink=url,
                        selftext=(hit.get("story_text") or "")[:400],
                        created_utc=float(hit.get("created_at_i") or 0),
                    )
    except httpx.HTTPError as exc:
        log.warning("Could not fetch Hacker News trends: %s", exc)
    posts = sorted(seen.values(), key=lambda p: p.score + p.num_comments * 2, reverse=True)
    return posts[:limit]

class Writer:
    
    #Groq--------
    def __init__(
        self,
        api_key: str | None,
        persona: str,
        model: str = "claude-opus-5-5",
        effort: str = "high",
        use_fallbacks: bool = True,
        client: anthropic.AsyncAnthropic | None = None,
        provider: str = "claude",
    ):
        self.provider = provider
        self.api_key = api_key
        self.client = (
            client
            if client is not None
            else (anthropic.AsyncAnthropic(api_key=api_key) if provider == "claude" else None)
        )
        self.persona = persona
        self.model = model
        self.effort = effort
        self.use_fallbacks = use_fallbacks
    
    
    
    
    '''def __init__(
        self,
        api_key: str | None,
        persona: str,
        model: str = "claude-opus-5-5",
        effort: str = "high",
        use_fallbacks: bool = True,
        client: anthropic.AsyncAnthropic | None = None,
    ):
        self.client = client or anthropic.AsyncAnthropic(api_key=api_key)
        self.persona = persona
        self.model = model
        self.effort = effort
        self.use_fallbacks = use_fallbacks
'''
    async def _request(self, system: str, messages: list, output_config: dict, tools=None):
        kwargs: dict = {}
        if self.use_fallbacks:
            # If a safety classifier declines, the API retries on Anthropic's
            # recommended fallback model instead of returning a refusal.
            kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        if tools:
            kwargs["tools"] = tools
        try:
            async with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=32000,
                system=system,
                messages=messages,
                output_config=output_config,
                **kwargs,
            ) as stream:
                response = await stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise LLMError("ANTHROPIC_API_KEY is missing or invalid.") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("Claude API rate limit hit, try again in a minute.") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Claude API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"Could not reach the Claude API: {exc}") from exc

        if response.stop_reason == "refusal":
            raise LLMError("Claude declined this request. Try another topic.")
        if response.stop_reason == "max_tokens":
            raise LLMError("Claude's answer was cut off (max_tokens).")
        return response

    async def _call(self, system: str, user: str, json_schema: dict | None = None) -> str:
        
        ###Groq--------
        if self.provider == "groq":
            return await self._call_groq(system, user, json_schema=json_schema)
        
        
        async def _call_groq(
        self, system: str, user: str, json_schema: dict | None = None
    ) -> str:
        sys_prompt = system
        payload: dict = {
            "model": self.model,
            "temperature": 0.7,
        }
        if json_schema:
            sys_prompt += (
                "\n\nReturn ONLY a valid JSON object matching this exact JSON Schema:\n"
                + json.dumps(json_schema, ensure_ascii=False)
            )
            payload["response_format"] = {"type": "json_object"}
        payload["messages"] = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user},
        ]
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    GROQ_API_URL,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach the Groq API: {exc}") from exc

        if resp.status_code == 401:
            raise LLMError("GROQ_API_KEY is missing or invalid.")
        if resp.status_code == 429:
            raise LLMError("Groq API rate limit hit, try again in a minute.")
        if resp.status_code >= 400:
            raise LLMError(f"Groq API error {resp.status_code}: {resp.text[:300]}")

        data = resp.json()
        text = (data["choices"][0]["message"].get("content") or "").strip()
        if not text:
            raise LLMError("Groq returned an empty answer.")
        return text

    async def _research_topics_groq(
        self,
        recent_titles: list[str],
        reddit_posts: list[RedditPost] | None = None,
        n: int = 5,
        today: date | None = None,
    ) -> tuple[list[Topic], list[RedditPost]]:
        """Fetch live weekly tech/AI trends from Hacker News + Reddit and synthesize topics."""
        today = today or date.today()
        hn_posts = await _fetch_hn_trends(today - timedelta(days=7))
        all_posts = list(reddit_posts or []) + hn_posts
        if not all_posts:
            raise LLMError("Could not fetch any trends from Hacker News or Reddit.")
        topics = await self.propose_topics(all_posts, recent_titles, n=n)
        used_ids = {i for t in topics for i in t.source_ids}
        sources = [p for p in all_posts if p.id in used_ids] or all_posts[:5]
        return topics, sources
        
        
        output_config: dict = {"effort": self.effort}
        if json_schema:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}
        response = await self._request(system, [{"role": "user", "content": user}], output_config)
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        if not text:
            raise LLMError("Claude returned an empty answer.")
        return text

    async def research_topics(
        self,
        recent_titles: list[str],
        reddit_posts: list[RedditPost] | None = None,
        n: int = 5,
        today: date | None = None,
    ) -> tuple[list[Topic], list[RedditPost]]:
        """Let Claude search the web for this week's trends and submit topics.
        Returns the topics and the sources they point to."""
        today = today or date.today()
        
        
        
        #Groq--------
        if self.provider == "groq":
            return await self._research_topics_groq(recent_titles, reddit_posts, n=n, today=today)
        
        
        
        reddit_block = (
            "\nThis week's top Reddit posts (strong signals, research them further):\n"
            + format_posts_for_topics(reddit_posts)
            if reddit_posts
            else ""
        )
        system = prompts.RESEARCH_SYSTEM.format(persona=self.persona)
        user = prompts.RESEARCH_USER.format(
            today=today.isoformat(),
            since=(today - timedelta(days=7)).isoformat(),
            recent=_bullets(recent_titles),
            n=n,
            reddit=reddit_block,
        )
        tools = [
            {"type": "web_search_20260209", "name": "web_search", "max_uses": WEB_SEARCH_MAX_USES},
            {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": WEB_FETCH_MAX_USES},
            # Streaming client tool: arguments stream as they are generated, so we
            # validate them ourselves below before using them.
            {**prompts.SUBMIT_TOPICS_TOOL, "eager_input_streaming": True},
        ]
        messages: list = [{"role": "user", "content": user}]
        output_config = {"effort": self.effort}

        searched, search_error = False, None
        for _ in range(MAX_RESEARCH_TURNS):
            response = await self._request(system, messages, output_config, tools)
            messages.append({"role": "assistant", "content": response.content})
            for block in response.content:
                if block.type == "web_search_tool_result":
                    # Success: content is a list of results. Failure: an error object.
                    if isinstance(block.content, list):
                        searched = True
                    else:
                        search_error = getattr(block.content, "error_code", "unknown error")
            if response.stop_reason == "pause_turn":
                # Server-side search loop paused; re-send so it resumes.
                continue
            submits = [b for b in response.content if b.type == "tool_use" and b.name == "submit_topics"]
            if not submits:
                messages.append({
                    "role": "user",
                    "content": "Please call submit_topics now with your final list of topics.",
                })
                continue
            results, parsed = [], None
            for block in submits:
                try:
                    if parsed is not None:
                        raise ValueError("submit_topics was already accepted")
                    parsed = _parse_submitted(block.input, reddit_posts or [])
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": "ok"})
                except (ValueError, KeyError, TypeError) as exc:
                    results.append({
                        "type": "tool_result", "tool_use_id": block.id, "is_error": True,
                        "content": f"Invalid input: {exc}. Call submit_topics again with valid input.",
                    })
            if parsed is not None:
                if not searched:
                    # Never accept topics that were not grounded in a real search.
                    raise LLMError(
                        "Web search didn't work"
                        + (f" ({search_error})" if search_error else "")
                        + ". Check that web search is allowed for your Claude API organization."
                    )
                topics, sources = parsed
                return topics[:n], sources
            messages.append({"role": "user", "content": results})
        raise LLMError("Claude did not finish researching topics. Try again.")

    async def propose_topics(
        self, posts: list[RedditPost], recent_titles: list[str], n: int = 5
    ) -> list[Topic]:
        system = prompts.TOPICS_SYSTEM.format(persona=self.persona)
        user = prompts.TOPICS_USER.format(
            recent=_bullets(recent_titles), n=n, posts=format_posts_for_topics(posts)
        )
        raw = await self._call(system, user, json_schema=prompts.TOPICS_SCHEMA)
        try:
            data = json.loads(raw)
            topics = [Topic.model_validate(t) for t in data["topics"]]
        except (json.JSONDecodeError, KeyError, ValueError) as exc:
            raise LLMError(f"Could not parse topics: {exc}") from exc
        known = {p.id for p in posts}
        for t in topics:
            t.source_ids = [i for i in t.source_ids if i in known]
        if not topics:
            raise LLMError("Claude did not propose any topics.")
        return topics[:n]

    def _context(
        self, topic: Topic, sources: list[RedditPost], notes: str | None, recent_titles: list[str]
    ) -> str:
        return prompts.DRAFT_USER.format(
            title=topic.title,
            category=topic.category,
            summary=topic.summary,
            angle=topic.angle,
            facts=(
                "Verified facts you can use:\n" + _bullets(topic.key_facts) + "\n"
                if topic.key_facts
                else ""
            ),
            notes=f"Author's notes (follow them): {notes}\n" if notes else "",
            sources=format_sources_for_writer(sources),
            recent=_bullets(recent_titles),
        )

    async def draft_post(
        self,
        topic: Topic,
        sources: list[RedditPost],
        notes: str | None = None,
        recent_titles: list[str] | None = None,
    ) -> str:
        system = prompts.WRITER_SYSTEM.format(persona=self.persona)
        user = self._context(topic, sources, notes, recent_titles or [])
        return await self._fit_length(system, await self._call(system, user))

    async def revise_post(
        self,
        draft: str,
        instructions: str,
        topic: Topic | None,
        sources: list[RedditPost],
        recent_titles: list[str] | None = None,
    ) -> str:
        system = prompts.WRITER_SYSTEM.format(persona=self.persona)
        user = ""
        if topic:
            user += self._context(topic, sources, None, recent_titles or []) + "\n"
        user += prompts.REVISE_USER.format(draft=draft, instructions=instructions)
        return await self._fit_length(system, await self._call(system, user))

    async def _fit_length(self, system: str, text: str) -> str:
        if len(text) <= TARGET_MAX_CHARS:
            return text
        log.info("Draft too long (%d chars), asking for a shorter version", len(text))
        shorter = await self._call(
            system,
            prompts.REVISE_USER.format(
                draft=text,
                instructions=f"The post is {len(text)} characters. Cut it to under 1700 "
                "characters while keeping the hook, the key insight and the closing question.",
            ),
        )
        if len(shorter) > LINKEDIN_MAX_CHARS:
            raise LLMError(f"Draft is still {len(shorter)} characters (LinkedIn max is 3000).")
        return shorter
