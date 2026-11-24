##أداة سحب المحتوى والترندات من Reddit (عبر httpx) عشان تغذي الإيجنت بأفكار ومواضيع حقيقية.
##فيه import asyncio + import httpx — ده معناه إنه بيسحب البوستات من أكتر من Subreddit في نفس اللحظة بالتوازي بدل ما يستنى واحد ورا التاني.



"""Fetch this week's top posts from AI / software subreddits.

Uses Reddit's OAuth API (app-only, client credentials) when REDDIT_CLIENT_ID and
REDDIT_CLIENT_SECRET are set, which is the reliable option. Without them it falls
back to the public JSON endpoints, which work but are rate limited and are
sometimes blocked from cloud servers.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from .state import RedditPost

log = logging.getLogger(__name__)

MAX_SELFTEXT = 600
MAX_COMMENT = 400


class RedditError(RuntimeError):
    pass


class RedditClient:
    def __init__(
        self,
        user_agent: str,
        client_id: str | None = None,
        client_secret: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        delay: float | None = None,
    ):
        self.user_agent = user_agent
        # Pause between requests to stay polite (public endpoints are stricter).
        self.delay = delay if delay is not None else (0.3 if client_id and client_secret else 1.2)
        self.client_id = client_id
        self.client_secret = client_secret
        self._transport = transport
        self._token: str | None = None

    @property
    def uses_oauth(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={"User-Agent": self.user_agent},
            timeout=30,
            follow_redirects=True,
            transport=self._transport,
        )

    async def _auth(self, http: httpx.AsyncClient) -> None:
        if not self.uses_oauth or self._token:
            return
        resp = await http.post(
            "https://www.reddit.com/api/v1/access_token",
            auth=(self.client_id, self.client_secret),
            data={"grant_type": "client_credentials"},
        )
        if resp.status_code != 200:
            raise RedditError(f"Reddit auth failed: {resp.status_code} {resp.text[:200]}")
        self._token = resp.json()["access_token"]

    async def _get(self, http: httpx.AsyncClient, path: str, params: dict) -> object:
        params = {**params, "raw_json": 1}
        if self.uses_oauth:
            await self._auth(http)
            url = f"https://oauth.reddit.com{path}"
            headers = {"Authorization": f"Bearer {self._token}"}
        else:
            url = f"https://www.reddit.com{path}.json"
            headers = {}
        for attempt in range(3):
            resp = await http.get(url, params=params, headers=headers)
            if resp.status_code == 429:
                await asyncio.sleep(2 * (attempt + 1))
                continue
            if resp.status_code == 401 and self.uses_oauth:
                self._token = None
                await self._auth(http)
                headers = {"Authorization": f"Bearer {self._token}"}
                continue
            resp.raise_for_status()
            return resp.json()
        raise RedditError(f"Reddit rate limited on {path}")

    async def top_of_week(self, subreddits: list[str], per_sub: int = 15) -> list[RedditPost]:
        posts: list[RedditPost] = []
        errors: list[str] = []
        async with self._client() as http:
            for sub in subreddits:
                try:
                    data = await self._get(
                        http, f"/r/{sub}/top", {"t": "week", "limit": per_sub}
                    )
                    posts.extend(parse_listing(data))
                except (httpx.HTTPError, RedditError, KeyError, ValueError) as exc:
                    log.warning("Skipping r/%s: %s", sub, exc)
                    errors.append(f"r/{sub}: {exc}")
                await asyncio.sleep(self.delay)
        if not posts:
            hint = (
                "" if self.uses_oauth else
                " Reddit blocks anonymous requests from most servers: set REDDIT_CLIENT_ID "
                "and REDDIT_CLIENT_SECRET (see README)."
            )
            raise RedditError("Could not fetch any Reddit posts." + hint + " " + "; ".join(errors[:2]))
        return posts

    async def add_top_comments(self, posts: list[RedditPost], limit: int = 5) -> None:
        """Fill `top_comments` for a few posts (gives the writer more substance)."""
        async with self._client() as http:
            for post in posts:
                if post.top_comments:
                    continue
                try:
                    data = await self._get(
                        http,
                        f"/comments/{post.id}",
                        {"sort": "top", "limit": limit, "depth": 1},
                    )
                    post.top_comments = parse_comments(data, limit)
                except (httpx.HTTPError, RedditError, KeyError, ValueError) as exc:
                    log.warning("No comments for %s: %s", post.id, exc)
                await asyncio.sleep(self.delay)


def parse_listing(data: object) -> list[RedditPost]:
    out: list[RedditPost] = []
    for child in data["data"]["children"]:  # type: ignore[index]
        d = child.get("data", {})
        if d.get("stickied") or d.get("over_18"):
            continue
        link = d.get("url_overridden_by_dest") or d.get("url")
        permalink = "https://www.reddit.com" + d.get("permalink", "")
        out.append(
            RedditPost(
                id=d["id"],
                subreddit=d.get("subreddit", ""),
                title=d.get("title", "").strip(),
                score=int(d.get("score", 0)),
                num_comments=int(d.get("num_comments", 0)),
                permalink=permalink,
                selftext=(d.get("selftext") or "").strip()[:MAX_SELFTEXT],
                link_url=link if link and link != permalink else None,
                flair=d.get("link_flair_text"),
                created_utc=float(d.get("created_utc", 0)),
            )
        )
    return out


def parse_comments(data: object, limit: int) -> list[str]:
    # /comments/{id} returns [post_listing, comment_listing]
    comments = []
    for child in data[1]["data"]["children"]:  # type: ignore[index]
        if child.get("kind") != "t1":
            continue
        body = (child["data"].get("body") or "").strip()
        if not body or body in {"[deleted]", "[removed]"}:
            continue
        if child["data"].get("stickied"):
            continue
        comments.append(body[:MAX_COMMENT])
        if len(comments) >= limit:
            break
    return comments


def rank_posts(posts: list[RedditPost], keep: int = 120) -> list[RedditPost]:
    """Keep the strongest posts. Score is normalised per subreddit so small,
    focused communities (r/Rag, r/AI_Agents) are not drowned by huge ones."""
    best_by_sub: dict[str, int] = {}
    for p in posts:
        best_by_sub[p.subreddit] = max(best_by_sub.get(p.subreddit, 1), p.score + 2 * p.num_comments, 1)

    def weight(p: RedditPost) -> float:
        return (p.score + 2 * p.num_comments) / best_by_sub[p.subreddit]

    seen: set[str] = set()
    unique = []
    for p in sorted(posts, key=weight, reverse=True):
        key = p.title.lower()
        if p.id in seen or key in seen:
            continue
        seen.update({p.id, key})
        unique.append(p)
    return unique[:keep]
