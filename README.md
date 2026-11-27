# LinkedIn AI Agent (Multi-LLM + Telegram Human-in-the-Loop)

An automated, production-oriented AI agent built in Python that researches weekly AI & software engineering trends, drafts engaging technical LinkedIn posts in natural Egyptian Arabic, and enforces a **Human-in-the-Loop (HITL)** approval workflow via Telegram before publishing.

## Architecture & Engineering Highlights

- **Modular Multi-LLM Adapter (`Writer`):** Decoupled LLM interface supporting seamless switching between **Groq API** (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`) via async `httpx` and **Anthropic Claude** without touching core agent logic.
- **Human-in-the-Loop Control:** Full review, edit, approve, and reject cycle directly inside a private Telegram bot locked to your `TELEGRAM_CHAT_ID`.
- **Fail-Fast Configuration & Safe Testing:** Strict environment validation at startup (`config.py`) with a built-in `DRY_RUN` mode to test the entire pipeline safely without posting live.
- **Automated Scheduling:** Background weekly job execution powered by `APScheduler` with timezone support.

## Tech Stack

`Python 3` · `Asyncio` · `HTTPX` · `Groq API` · `Anthropic API` · `python-telegram-bot` · `APScheduler` · `LinkedIn API`

# LinkedIn AI Agent 🤖

An agent that writes and publishes **one LinkedIn post a week** about AI and software
(AI agents, agentic workflows, RAG, LLMs, AI coding tools...), based on what is trending
that week. Claude searches the web itself (Reddit, Hacker News, official blogs, news),
so no Reddit API keys are needed. Posts are written in **Egyptian Arabic**, with technical terms
in English.

**You stay in control through a Telegram bot.** You pick the topic, review the draft,
ask for changes, and approve it. Nothing is posted without your approval.

## How a week works

```
24h before the post time
  └─ Claude searches the web for the last 7 days (Reddit, Hacker News, release notes,
     tech news), opens the important pages to check the facts
  └─ It picks 5 candidate topics (trending, useful for engineers, not repeated)
  └─ 📲 Telegram: you get the 5 topics with a summary, the angle, and source links

You tap a topic (or type "2 ركز على الـ security", or type your own idea)
  └─ Claude writes the post in Egyptian Arabic, using only the verified facts it found
  └─ 📲 Telegram: you get the draft

You review it
  ├─ Type any change ("قصّره", "خلي الـ hook أقوى", "add a practical example") → new version
  ├─ 🔄 new draft · ↩️ previous version · 📋 change topic · 📝 write it yourself
  └─ ✅ approve

At the post time
  └─ The post goes out on LinkedIn and you get the link on Telegram
```

### The schedule rotates

The posting day moves by one day each week, and the time is picked at random inside
a window (10:00 to 14:00 Cairo time by default):

| Week | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |
|---|---|---|---|---|---|---|---|---|---|
| Day | Sun | Mon | Tue | Wed | Thu | Fri | Sat | Sun | Mon |
| e.g. | 11:04 | 12:26 | 13:06 | 12:36 | 12:02 | 12:10 | 10:42 | 10:44 | 13:11 |

With the default `ROTATION=weekly` there is exactly one post per calendar week, which
means that once every 7 weeks a Saturday post is followed by a Sunday post. If you'd
rather keep posts evenly spaced, set `ROTATION=8days` (a post every 8 days, same
rotation, but one calendar week in 8 has no post).

### Reminders and safety

- About 3 hours before the post time you get a reminder if you haven't approved yet.
- If you approve **after** the post time, it is posted right away.
- If nothing is approved within 48h after the post time, that week is dropped.
- If LinkedIn fails (for example an expired token), you get the error with a
  🔁 retry button.
- `DRY_RUN=true` runs everything except the actual LinkedIn publish.

## Setup

You need 2 things: a Telegram bot and a Claude API key. LinkedIn is optional: without it,
the bot sends you the final text at post time and you paste it into LinkedIn yourself.
Reddit API keys are optional too.

### 1. Telegram bot

1. In Telegram, talk to [@BotFather](https://t.me/BotFather), send `/newbot`, and copy the token
   into `TELEGRAM_BOT_TOKEN`.
2. Leave `TELEGRAM_CHAT_ID` empty, start the agent (see "Run"), and send `/start` to your
   bot. It replies with your chat id. Put it in `TELEGRAM_CHAT_ID` and restart.
   From then on the bot only answers you.

### 2. Claude API key

Create a key at <https://console.anthropic.com> and put it in `ANTHROPIC_API_KEY`.
The default model is `claude-opus-5-5` (`CLAUDE_MODEL`). The same key is used for Claude's
web search, which must be allowed for your organization in the Claude Console (it is
unless an admin turned it off; the bot tells you if searching fails). A normal week (research + a draft + a couple of edits) costs roughly $1–2.

### 3. Reddit API app (optional)

Not needed: by default (`TREND_SOURCE=web`) Claude finds Reddit threads through web
search. If you do get Reddit API access, the agent also feeds Reddit's real weekly
top posts and comments to Claude (`TREND_SOURCE=both`, chosen automatically when the
keys are set). Reddit now requires approval before you can create an app:

1. Go to <https://www.reddit.com/prefs/apps> → "create another app" → type **script**.
   Use `http://localhost:8080` as the redirect URI (it is not used).
2. Copy the id under the app name into `REDDIT_CLIENT_ID` and the secret into
   `REDDIT_CLIENT_SECRET`.
3. Set `REDDIT_USER_AGENT` to something like `linkedin-agent/1.0 (by u/your_username)`.

Before step 1, request access with the "register to use the API" link on that page and
wait for Reddit's approval.

### 4. LinkedIn (optional, for automatic posting)

1. Create an app at <https://www.linkedin.com/developers/apps> (it must be linked to a
   LinkedIn Page; any page you admin works).
2. In **Products**, add **Share on LinkedIn** and **Sign In with LinkedIn using OpenID Connect**.
3. In **Auth**, add the redirect URL `http://localhost:8765/callback`.
4. On your computer:
   ```bash
   pip install httpx
   ```
   ```bash
   LINKEDIN_CLIENT_ID=xxx LINKEDIN_CLIENT_SECRET=yyy python scripts/linkedin_auth.py
   ```
5. Log in in the browser. The script prints `LINKEDIN_ACCESS_TOKEN` and
   `LINKEDIN_AUTHOR_URN` for your `.env`.

LinkedIn tokens last **60 days**. The agent checks the token every week when it sends you
topics, and tells you on Telegram when it's time to run the script again.

### 5. Your voice

Set `AUTHOR_PERSONA` in `.env` to describe who you are (job, what you build, your
opinions). The posts are written in your voice, so the more specific, the better.
The writing rules (Egyptian dialect, English tech terms, hook, short paragraphs, closing
question, hashtags, no invented facts, no clichés) are in
[`linkedin_agent/prompts.py`](linkedin_agent/prompts.py) if you want to tune them.

## Run

```bash
cp .env.example .env
```

Fill in `.env`, then either run with Docker (recommended for a server):

```bash
docker compose up -d --build
```

or directly with Python 3.11+:

```bash
pip install -r requirements.txt
```

```bash
python -m linkedin_agent
```

The bot must stay running (it checks the schedule every 5 minutes), so use a small VPS,
a home server, or any host that runs Docker containers (Railway, Fly.io, Render...).
State is saved in `data/state.json`, so keep the `data/` folder between restarts.

To see it working right away instead of waiting for the schedule, send `/run` to the bot.
Try it first with `DRY_RUN=true`.

## Telegram commands

| Command | What it does |
|---|---|
| `/status` | Next post times, the current week's state, last posts |
| `/run` | Prepare the next post now (or re-send the current topics/draft) |
| `/skip` | No post this week |
| `/cancel` | Cancel a pending "type your text" request |
| `/help` | Help |

Free text is understood from context: while topics are open, `3` or `3 شوية ملاحظات` picks
topic 3 (with notes), anything else becomes your own topic. While a draft is open, any
message is treated as edit instructions.

## Configuration

All settings are environment variables; see [`.env.example`](.env.example) for the full
list with comments. The main ones:

| Variable | Default | |
|---|---|---|
| `TIMEZONE` | `Africa/Cairo` | |
| `SCHEDULE_START_DATE` | coming Sunday | First post day (must be a Sunday) |
| `ROTATION` | `weekly` | `weekly` or `8days` |
| `POST_WINDOW_START` / `_END` | `10:00` / `14:00` | Random post time window |
| `PREP_HOURS_BEFORE` | `24` | When topics are sent |
| `EXPIRE_HOURS_AFTER` | `48` | When an unapproved week is dropped |
| `TREND_SOURCE` | `web` (`both` with Reddit keys) | `web`, `reddit` or `both` |
| `SUBREDDITS` | 14 AI/dev subs | Used with Reddit's API |
| `CLAUDE_MODEL` / `CLAUDE_EFFORT` | `claude-opus-5-5` / `high` | |
| `DRY_RUN` | `false` | Never publish to LinkedIn |

## Project layout

```
linkedin_agent/
  agent.py      weekly workflow (scheduling, topics, drafts, approval, publishing)
  bot.py        Telegram bot: messages, buttons, commands
  schedule.py   rotating day + random time
  reddit.py     optional: Reddit API top posts of the week + top comments
  llm.py        Claude calls (web research for topics, post writing / revising)
  prompts.py    editor and writer prompts (Egyptian Arabic style guide)
  linkedin.py   LinkedIn Posts API
  state.py      state saved to data/state.json
scripts/linkedin_auth.py   one-time LinkedIn login to get a token
tests/                     pytest suite (no network needed)
```

## Tests

```bash
pip install -r requirements-dev.txt
```

```bash
pytest
```
