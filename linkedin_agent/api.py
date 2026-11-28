import asyncio
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from linkedin_agent.agent import Agent, UserError
from linkedin_agent.config import load_settings
from linkedin_agent.linkedin import (
    LinkedInAuthError,
    LinkedInClient,
    LinkedInError,
)
from linkedin_agent.llm import LLMError, Writer
from linkedin_agent.reddit import RedditClient, RedditError
from linkedin_agent.schedule import format_slot_ar
from linkedin_agent.state import Cycle, StateStore


class ApiNotifier:
    """يلتقط إشعارات Agent ويرجعها في استجابة الـ API بدلاً من تليجرام."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def clear(self) -> None:
        self.events.clear()

    def _record(self, event: str, **payload: Any) -> None:
        self.events.append({"event": event, **payload})

    async def info(self, text: str) -> None:
        self._record("info", text=text)

    async def topics(self, cycle: Cycle) -> None:
        self._record("topics", cycle=cycle.model_dump(mode="json"))

    async def draft(self, cycle: Cycle) -> None:
        self._record("draft", cycle=cycle.model_dump(mode="json"))

    async def approved(self, cycle: Cycle) -> None:
        self._record("approved", cycle=cycle.model_dump(mode="json"))

    async def reminder(self, cycle: Cycle) -> None:
        self._record("reminder", cycle=cycle.model_dump(mode="json"))

    async def posted(self, cycle: Cycle, url: str | None) -> None:
        self._record("posted", url=url, cycle=cycle.model_dump(mode="json"))

    async def post_manually(self, cycle: Cycle) -> None:
        self._record("post_manually", cycle=cycle.model_dump(mode="json"))

    async def failed(self, cycle: Cycle) -> None:
        self._record("failed", cycle=cycle.model_dump(mode="json"))


# --- تهيئة مكونات المشروع بنفس إعدادات bot.py ---
settings = load_settings()

linkedin_client = (
    LinkedInClient(
        settings.linkedin_access_token,
        settings.linkedin_author_urn,
        settings.linkedin_api_version,
    )
    if settings.linkedin_access_token
    else None
)

writer = Writer(
    api_key=(
        settings.groq_api_key
        if settings.llm_provider == "groq"
        else settings.anthropic_api_key
    ),
    persona=settings.persona,
    model=(
        settings.groq_model
        if settings.llm_provider == "groq"
        else settings.claude_model
    ),
    effort=settings.claude_effort,
    use_fallbacks=settings.claude_fallbacks,
    provider=settings.llm_provider,
)

reddit_client = RedditClient(
    settings.reddit_user_agent,
    settings.reddit_client_id,
    settings.reddit_client_secret,
)

notifier = ApiNotifier()
agent = Agent(
    settings=settings,
    store=StateStore(settings.state_file),
    writer=writer,
    reddit=reddit_client,
    linkedin=linkedin_client,
    notifier=notifier,
)
api_lock = asyncio.Lock()

app = FastAPI(title="LinkedIn AI Agent API", version="2.0.0")


# --- نماذج الطلبات (Request Schemas) ---
class GenerateRequest(BaseModel):
    topic: str
    system_prompt: str = (
        "أنت كاتب محتوى تقني على لينكدإن. اكتب بوست عملي مختصر بالعربي المصري."
    )


class ChooseTopicRequest(BaseModel):
    index: int = Field(0, description="رقم الموضوع المختار من قائمة المواضيع")
    notes: str | None = Field(None, description="ملاحظات إضافية اختيارية للكاتب")


class TextRequest(BaseModel):
    text: str


class ReviseRequest(BaseModel):
    instructions: str


# --- دالة مساعدة لتنفيذ أوامر الـ Agent ومعالجة الأخطاء ---
async def _execute(action):
    if agent.busy or api_lock.locked():
        raise HTTPException(
            status_code=409, detail="الـ Agent مشغول حالياً بعملية أخرى، حاول بعد لحظات."
        )
    async with api_lock:
        notifier.clear()
        try:
            await action()
        except UserError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except LinkedInAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc))
        except (LLMError, RedditError, LinkedInError) as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {"status": "ok", "events": list(notifier.events)}


# ==================== 1. النظام والحالة ====================
@app.get("/health", tags=["System"])
def health_check():
    return {
        "status": "ok",
        "llm_provider": settings.llm_provider,
        "model": (
            settings.groq_model
            if settings.llm_provider == "groq"
            else settings.claude_model
        ),
        "dry_run": settings.dry_run,
        "linkedin_configured": linkedin_client is not None,
        "busy": agent.busy,
    }


@app.get("/state", tags=["System"])
def get_state():
    if not agent.busy:
        agent.state = agent.store.load()
    return agent.state.model_dump(mode="json")


@app.get("/slots", tags=["System"])
def get_upcoming_slots(count: int = 4):
    slots = agent.upcoming_slots(count=count)
    return [
        {
            "week": week,
            "datetime": dt.isoformat(),
            "formatted_ar": format_slot_ar(dt),
        }
        for week, dt in slots
    ]


@app.get("/linkedin/check", tags=["System"])
async def check_linkedin():
    if linkedin_client is None:
        raise HTTPException(status_code=400, detail="لم يتم ضبط LinkedIn Access Token في .env")
    try:
        who = await linkedin_client.whoami()
        return {"status": "valid", "account": who}
    except LinkedInAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    except LinkedInError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ==================== 2. إدارة الدورات والمواضيع ====================
@app.post("/cycles/run", tags=["Cycles & Topics"])
async def run_cycle_now():
    """يبدأ دورة جديدة الآن (جلب الترندات واقتراح المواضيع)."""
    return await _execute(agent.run_now)


@app.get("/cycles/{week}", tags=["Cycles & Topics"])
def get_cycle(week: int):
    try:
        cyc = agent.cycle(week)
        return cyc.model_dump(mode="json")
    except UserError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/cycles/{week}/topics/regenerate", tags=["Cycles & Topics"])
async def regenerate_topics(week: int):
    """إعادة توليد اقتراحات مواضيع جديدة لنفس الأسبوع."""
    return await _execute(lambda: agent.regenerate_topics(week))


@app.post("/cycles/{week}/topics/choose", tags=["Cycles & Topics"])
async def choose_topic(week: int, req: ChooseTopicRequest):
    """اختيار موضوع من القائمة وكتابة المسودة الأولى له."""
    return await _execute(lambda: agent.choose_topic(week, req.index, req.notes))


@app.post("/cycles/{week}/topics/custom", tags=["Cycles & Topics"])
async def custom_topic(week: int, req: TextRequest):
    """إدخال موضوع مخصص من عندك وكتابة مسودة له."""
    return await _execute(lambda: agent.custom_topic(week, req.text))


# ==================== 3. المسودات والتعديل ====================
@app.post("/cycles/{week}/redraft", tags=["Drafting"])
async def redraft_post(week: int):
    """إعادة كتابة المسودة من الصفر لنفس الموضوع."""
    return await _execute(lambda: agent.redraft(week))


@app.post("/cycles/{week}/revise", tags=["Drafting"])
async def revise_post(week: int, req: ReviseRequest):
    """تعديل المسودة الحالية حسب تعليماتك."""
    return await _execute(lambda: agent.revise(week, req.instructions))


@app.post("/cycles/{week}/undo", tags=["Drafting"])
async def undo_draft(week: int):
    """التراجع عن آخر تعديل في المسودة."""
    return await _execute(lambda: agent.undo(week))


@app.post("/cycles/{week}/manual-text", tags=["Drafting"])
async def set_manual_text(week: int, req: TextRequest):
    """استبدال المسودة بنص مكتوب يدوياً."""
    return await _execute(lambda: agent.set_manual_text(week, req.text))


# ==================== 4. الموافقة والنشر ====================
@app.post("/cycles/{week}/approve", tags=["Publishing"])
async def approve_cycle(week: int):
    """الموافقة على المسودة وجدولتها للنشر."""
    return await _execute(lambda: agent.approve(week))


@app.post("/cycles/{week}/unapprove", tags=["Publishing"])
async def unapprove_cycle(week: int):
    """إلغاء الموافقة والعودة لمرحلة تعديل المسودة."""
    return await _execute(lambda: agent.unapprove(week))


@app.post("/cycles/{week}/publish", tags=["Publishing"])
async def publish_now(week: int):
    """نشر البوست فوراً على LinkedIn (يحترم إعداد DRY_RUN)."""
    return await _execute(lambda: agent.publish_now(week))


@app.post("/cycles/{week}/mark-posted", tags=["Publishing"])
async def mark_posted_manually(week: int):
    """تسجيل أن البوست نُشر يدوياً."""
    return await _execute(lambda: agent.mark_posted_manually(week))


@app.post("/cycles/{week}/skip", tags=["Publishing"])
async def skip_cycle(week: int):
    """تخطي دورة هذا الأسبوع."""
    return await _execute(lambda: agent.skip(week))


# ==================== 5. توليد سريع مباشر ====================
@app.post("/generate", tags=["Direct LLM"])
async def generate_post(req: GenerateRequest):
    """اختبار مباشر للـ LLM بدون الدخول في دورة الأسابيع."""
    try:
        content = (
            await writer._call_groq(req.system_prompt, req.topic)
            if settings.llm_provider == "groq"
            else await writer._call(req.system_prompt, req.topic)
        )
        return {
            "provider": settings.llm_provider,
            "model": (
                settings.groq_model
                if settings.llm_provider == "groq"
                else settings.claude_model
            ),
            "post": content,
        }
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc))