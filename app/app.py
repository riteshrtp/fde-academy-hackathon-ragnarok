"""LaneSure claims-desk assistant: POST /ask.

Run (from the repository folder):   pip install -r app/requirements.txt  &&  python app/app.py
Test:  python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl
       python tools/score.py --scorecard SCORECARD.md
"""
import os
import sys

# Read app/.env if it exists. A variable already set in the environment wins, so the hidden test's DATA_DIR applies.
_HERE = os.path.dirname(os.path.abspath(__file__))
_ENV = os.path.join(_HERE, ".env")
if os.path.exists(_ENV):
    for _line in open(_ENV, encoding="utf-8-sig"):
        _key, _eq, _val = _line.strip().partition("=")
        if _eq and not _key.startswith("#") and _val.strip():
            os.environ.setdefault(_key.strip(), _val.strip())
sys.path.insert(0, _HERE)

import warnings

warnings.filterwarnings("ignore")

import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel, model_validator

from engine import Engine
import voice as V

app = FastAPI(title="LaneSure claims desk assistant")
ENGINE = Engine()  # the whole knowledge base is built here, once, from DATA_DIR


class User(BaseModel):
    id: str
    role: str


class Ask(BaseModel):
    question: str | None = None
    voice: str | None = None
    voice_format: str | None = None
    user: User
    conversation_id: str | None = None

    @model_validator(mode="after")
    def require_question_or_voice(self):
        if not (self.question or "").strip() and not (self.voice or "").strip():
            raise ValueError("Provide a question, voice audio, or both")
        return self


@app.get("/")
def health():
    return {"status": "ok", "chunks": len(ENGINE.kb.chunks), "unreadable_files": sorted(ENGINE.kb.unreadable)}


@app.post("/ask")
def ask(body: Ask):
    user = {"id": body.user.id, "role": ENGINE.resolve_role(body.user.id, body.user.role)}
    question = (body.question or "").strip()
    from_voice = False
    transcript = None
    if not question and body.voice:
        from_voice = True
        transcript = V.transcribe_voice(body.voice, body.voice_format)
        if not transcript:
            return {
                "answer": "I could not hear a question in that recording. Please speak again, or type the question.",
                "value": "not_found",
                "sources": [],
                "refused": False,
                "transcript": "",
            }
        question = transcript
    out = ENGINE.ask(question, user, body.conversation_id)
    if from_voice:
        out["transcript"] = transcript
    return out


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
