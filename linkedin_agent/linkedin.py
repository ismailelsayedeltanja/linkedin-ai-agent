##أداة الاتصال بـ LinkedIn API لنشر البوست النهائي بعد موافقتك 

"""Publish a text post to a LinkedIn member profile (Posts API)."""

from __future__ import annotations

import re
from datetime import date

import httpx

API = "https://api.linkedin.com"

# Characters LinkedIn's "little text" format treats as markup. If they are not
# escaped, the post text gets cut off at the first one (e.g. a parenthesis).
_RESERVED = set("\\|{}@[]()<>#*_~")
_HASHTAG = re.compile(r"(?<![\w#])#([A-Za-z0-9_؀-ۿ]+)")


class LinkedInError(RuntimeError):
    pass


class LinkedInAuthError(LinkedInError):
    pass


def default_api_version(today: date | None = None) -> str:
    """LinkedIn wants a YYYYMM version header and keeps each version for about
    a year. Using the month three months ago is always active."""
    today = today or date.today()
    month = today.month - 3
    year = today.year
    if month <= 0:
        month += 12
        year -= 1
    return f"{year}{month:02d}"


def _escape(text: str) -> str:
    return "".join("\\" + ch if ch in _RESERVED else ch for ch in text)


def to_little_text(text: str) -> str:
    """Escape reserved characters and turn #tags into real LinkedIn hashtags."""
    out = []
    pos = 0
    for m in _HASHTAG.finditer(text):
        out.append(_escape(text[pos : m.start()]))
        out.append("{hashtag|\\#|" + m.group(1) + "}")
        pos = m.end()
    out.append(_escape(text[pos:]))
    return "".join(out)


def post_url(urn: str) -> str:
    return f"https://www.linkedin.com/feed/update/{urn}/"


class LinkedInClient:
    def __init__(
        self,
        access_token: str,
        author_urn: str | None = None,
        api_version: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.access_token = access_token
        self.author_urn = author_urn
        self.api_version = api_version or default_api_version()
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=API,
            timeout=30,
            transport=self._transport,
            headers={"Authorization": f"Bearer {self.access_token}"},
        )

    @staticmethod
    def _check(resp: httpx.Response) -> None:
        if resp.status_code == 401:
            raise LinkedInAuthError(
                "LinkedIn access token is invalid or expired (tokens last 60 days). "
                "Run scripts/linkedin_auth.py to get a new one."
            )
        if resp.status_code >= 400:
            raise LinkedInError(f"LinkedIn API {resp.status_code}: {resp.text[:300]}")

    async def whoami(self) -> str:
        """Return the member URN for the token (and cache it)."""
        if self.author_urn:
            return self.author_urn
        async with self._client() as http:
            resp = await http.get("/v2/userinfo")
        self._check(resp)
        self.author_urn = f"urn:li:person:{resp.json()['sub']}"
        return self.author_urn

    async def check_token(self) -> None:
        async with self._client() as http:
            resp = await http.get("/v2/userinfo")
        self._check(resp)

    async def publish(self, text: str) -> str:
        author = await self.whoami()
        body = {
            "author": author,
            "commentary": to_little_text(text),
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        async with self._client() as http:
            resp = await http.post(
                "/rest/posts",
                json=body,
                headers={
                    "LinkedIn-Version": self.api_version,
                    "X-Restli-Protocol-Version": "2.0.0",
                },
            )
        if resp.status_code == 426:
            raise LinkedInError(
                f"LinkedIn API version {self.api_version} is not active. "
                "Set LINKEDIN_API_VERSION to a recent YYYYMM value."
            )
        self._check(resp)
        return resp.headers.get("x-restli-id") or resp.headers.get("x-linkedin-id") or ""
