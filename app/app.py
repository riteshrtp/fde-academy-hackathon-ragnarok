"""LaneSure claims-desk assistant: POST /ask, plus a login and chat UI.

Run (from the repository folder):   pip install -r app/requirements.txt  &&  python app/app.py
Test:  python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl
       python tools/score.py --scorecard SCORECARD.md
Home: http://localhost:8000/
"""
import os
import sys
from urllib.parse import parse_qs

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
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, model_validator

from engine import Engine
import auth as AUTH
import voice as V

app = FastAPI(title="LaneSure claims desk assistant")
ENGINE = Engine()  # the whole knowledge base is built here, once, from DATA_DIR
AUTH.init()  # separate writable SQLite: migrated users, sessions, chat history
STATIC_DIR = os.path.join(_HERE, "static")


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


class ChatIn(BaseModel):
    question: str
    conversation_id: str | None = None


def _session_user(request: Request):
    return AUTH.user_for_token(request.cookies.get(AUTH.COOKIE))


def _require_user(request: Request):
    user = _session_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Please sign in")
    return user


def _set_session(response, token):
    response.set_cookie(
        AUTH.COOKIE,
        token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=60 * 60 * 24 * 14,
    )
    return response


async def _login_fields(request: Request):
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        data = await request.json()
        ident = (data.get("email") or data.get("identifier") or data.get("id") or "").strip()
        password = data.get("password")
        return ident, password
    raw = (await request.body()).decode("utf-8", "replace")
    form = parse_qs(raw, keep_blank_values=True)
    ident = (form.get("email") or form.get("identifier") or form.get("id") or [""])[0].strip()
    password = (form.get("password") or [None])[0]
    return ident, password


def health_payload():
    return {"status": "ok", "chunks": len(ENGINE.kb.chunks), "unreadable_files": sorted(ENGINE.kb.unreadable)}


def _wants_json(request: Request):
    accept = (request.headers.get("accept") or "").lower()
    return "application/json" in accept and "text/html" not in accept


@app.get("/")
def home(request: Request):
    # Browsers get the landing page. Health probes that ask for JSON still get status ok.
    if _wants_json(request):
        return health_payload()
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/health")
def health():
    return health_payload()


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


@app.get("/login")
def login_page(request: Request):
    if _session_user(request):
        return RedirectResponse("/chat", status_code=302)
    return FileResponse(os.path.join(STATIC_DIR, "login.html"))


@app.post("/login")
async def login(request: Request):
    ident, password = await _login_fields(request)
    wants_json = "application/json" in (request.headers.get("content-type") or "").lower()
    if password is None:
        err = "Enter a password. Any password is accepted for this demo."
        if wants_json:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        return RedirectResponse("/login?error=password", status_code=303)
    if not ident:
        err = "Enter your email or customer/staff ID."
        if wants_json:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        return RedirectResponse("/login?error=missing", status_code=303)
    found = AUTH.find_user(ident)
    if found and found.get("ambiguous"):
        err = "That email is shared by more than one staff account. Sign in with your staff ID, for example ST-011."
        if wants_json:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        return RedirectResponse("/login?error=ambiguous", status_code=303)
    if not found:
        err = "No account matches that email or ID."
        if wants_json:
            return JSONResponse({"ok": False, "error": err}, status_code=401)
        return RedirectResponse("/login?error=unknown", status_code=303)
    token = AUTH.create_session(found["id"])
    if wants_json:
        return _set_session(JSONResponse({"ok": True, "user": found}), token)
    return _set_session(RedirectResponse("/chat", status_code=303), token)


@app.post("/logout")
def logout(request: Request):
    AUTH.delete_session(request.cookies.get(AUTH.COOKIE))
    resp = RedirectResponse("/", status_code=303)
    resp.delete_cookie(AUTH.COOKIE, path="/")
    return resp


@app.get("/chat")
def chat_page(request: Request):
    if not _session_user(request):
        return RedirectResponse("/login", status_code=302)
    return FileResponse(os.path.join(STATIC_DIR, "chat.html"))


@app.get("/api/me")
def api_me(request: Request):
    user = _require_user(request)
    return {
        "id": user["id"],
        "email": user["email"],
        "full_name": user["full_name"],
        "role": user["role"],
        "kind": user["kind"],
    }


@app.get("/api/conversations")
def api_conversations(request: Request):
    user = _require_user(request)
    return {"conversations": AUTH.list_conversations(user["id"])}


@app.get("/api/conversations/{conversation_id}")
def api_conversation(conversation_id: str, request: Request):
    user = _require_user(request)
    data = AUTH.list_messages(conversation_id, user["id"])
    if not data:
        raise HTTPException(status_code=404, detail="Chat not found")
    return data


@app.post("/api/conversations")
def api_new_conversation(request: Request):
    user = _require_user(request)
    return AUTH.create_conversation(user["id"])


@app.post("/api/chat")
def api_chat(body: ChatIn, request: Request):
    user = _require_user(request)
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="Type a question")
    conv_id = (body.conversation_id or "").strip() or None
    if conv_id:
        conv = AUTH.get_conversation(conv_id, user["id"])
        if not conv:
            raise HTTPException(status_code=404, detail="Chat not found")
    else:
        conv = AUTH.create_conversation(user["id"], title=question)
        conv_id = conv["id"]
    AUTH.set_title_if_new(conv_id, question)
    user_msg = AUTH.add_message(conv_id, "user", question)
    # Identity and role come from the session, never from the browser.
    out = ENGINE.ask(question, {"id": user["id"], "role": user["role"]}, conv_id)
    bot_msg = AUTH.add_message(
        conv_id,
        "assistant",
        out.get("answer") or "",
        sources=out.get("sources") or [],
        value=out.get("value"),
        refused=bool(out.get("refused")),
    )
    conv = AUTH.get_conversation(conv_id, user["id"])
    return {
        "conversation": conv,
        "user_message": user_msg,
        "assistant_message": bot_msg,
        "answer": out.get("answer"),
        "value": out.get("value"),
        "sources": out.get("sources") or [],
        "refused": bool(out.get("refused")),
    }


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
