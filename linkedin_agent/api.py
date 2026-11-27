from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from linkedin_agent.config import load_settings
from linkedin_agent.llm import LLMError, Writer

app = FastAPI(title="LinkedIn AI Agent API")
settings = load_settings()


class GenerateRequest(BaseModel):
    topic: str
    system_prompt: str = (
        "أنت كاتب محتوى تقني على لينكدإن. اكتب بوست عملي مختصر بالعربي المصري."
    )


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "llm_provider": settings.llm_provider,
        "model": settings.groq_model,
        "dry_run": settings.dry_run,
    }


@app.post("/generate")
async def generate_post(req: GenerateRequest):
    try:
        writer = Writer(
            settings.groq_api_key,
            settings.persona,
            model=settings.groq_model,
            provider=settings.llm_provider,
        )
        content = await writer._call_groq(req.system_prompt, req.topic)
        return {"model": settings.groq_model, "post": content}
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=str(exc))