"""FastAPI backend for the web UI.

One screen, three states: the request form, the inline questions/plan pause, and
the finished brief. The API is deliberately small - start a run, resume a paused
run, read a run, download the brief - because the interesting logic lives in
``talent_scout``, not here.

Run locally:  uvicorn web.app:app --port 7860
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from talent_scout.config import Settings
from talent_scout.render import brief_to_markdown
from talent_scout.service import RunView, ScoutService
from talent_scout.store import load_preferences

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

settings = Settings.from_env()
service = ScoutService(settings)

app = FastAPI(title="Talent Market Scout", version="0.1.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# A user id becomes a namespace in the preference store, so it is kept to a
# shape that is safe to use as a key and short enough not to grow the store file.
UserId = Annotated[str, Field(default="web", max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")]


class RunRequest(BaseModel):
    request: str = Field(min_length=3, max_length=400)
    review_plan: bool = False
    user_id: UserId


class ResumeRequest(BaseModel):
    answers: dict[str, str] | None = None
    approved: bool | None = None
    feedback: str | None = Field(default=None, max_length=500)
    plan: dict | None = None
    user_id: UserId

    @field_validator("answers")
    @classmethod
    def _bounded_answers(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        """Answers go straight into a prompt, so cap how much one request can carry."""
        if value is None:
            return None
        if len(value) > 10:
            raise ValueError("at most 10 answers")
        return {str(key)[:64]: str(answer)[:500] for key, answer in value.items()}


def _resume_value(body: ResumeRequest) -> dict:
    if body.approved is not None:
        payload: dict = {"approved": body.approved}
        if body.feedback:
            payload["feedback"] = body.feedback
        if body.plan:
            payload["plan"] = body.plan
        return payload
    return {"answers": body.answers or {}}


@app.get("/", response_class=FileResponse)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/meta")
def meta() -> dict:
    prefs = load_preferences(service.store, "web")
    return {
        "jobs_source": settings.jobs_source,
        "llm_mode": "offline rules" if settings.offline else f"{settings.llm_provider}: {settings.llm_model}",
        "review_plan_default": settings.review_plan,
        "min_postings": settings.min_postings,
        "batch_size": settings.batch_size,
        "preferences": prefs,
    }


@app.post("/api/runs")
def start_run(body: RunRequest) -> dict:
    view: RunView = service.start(
        body.request.strip(), user_id=body.user_id, review_plan=body.review_plan
    )
    return view.to_dict()


@app.post("/api/runs/{thread_id}/resume")
def resume_run(thread_id: str, body: ResumeRequest) -> dict:
    view = service.resume(thread_id, _resume_value(body))
    return view.to_dict()


@app.get("/api/runs/{thread_id}")
def get_run(thread_id: str) -> dict:
    view = service.state(thread_id)
    if view is None:
        raise HTTPException(status_code=404, detail="unknown run")
    return view.to_dict()


@app.get("/api/runs/{thread_id}/brief.md", response_class=PlainTextResponse)
def get_brief_markdown(thread_id: str) -> str:
    view = service.state(thread_id)
    if view is None or view.brief is None:
        raise HTTPException(status_code=404, detail="no brief for this run")
    return brief_to_markdown(view.brief)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "jobs_source": settings.jobs_source}


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "7860")))
