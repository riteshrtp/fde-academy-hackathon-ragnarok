"""Writable SQLite store for login sessions and chat history.

This file is separate from the read-only claims database. Users are copied in
from customers and staff at start-up. Passwords are not stored: this is a demo
login, so any password is accepted once the email or id matches a migrated user.
"""
import json
import os
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

import knowledge as K

AUTH_PATH = os.environ.get("AUTH_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "auth.db"))
CLAIMS_PATH = os.path.join(K.DATA_DIR, "database", "lanesure_claims.db")
COOKIE = "lanesure_session"

_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect():
    c = sqlite3.connect(AUTH_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c


def _claims_connect():
    c = sqlite3.connect(f"file:{os.path.abspath(CLAIMS_PATH)}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def map_staff_role(raw):
    r = (raw or "").lower()
    if r in ("claims_manager", "head_of_claims"):
        return "claims_manager"
    return "claims_executive"


def init():
    os.makedirs(os.path.dirname(os.path.abspath(AUTH_PATH)) or ".", exist_ok=True)
    with _lock:
        c = connect()
        try:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    role TEXT NOT NULL,
                    kind TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS users_email ON users(email);
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS conversations_user ON conversations(user_id, updated_at);
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    sender TEXT NOT NULL,
                    content TEXT NOT NULL,
                    sources TEXT,
                    value TEXT,
                    refused INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS messages_conv ON messages(conversation_id, id);
                """
            )
            c.commit()
        finally:
            c.close()
    migrate_users()


def migrate_users():
    """Copy customers and staff from the claims DB. Existing chats are left in place."""
    claims = _claims_connect()
    try:
        customers = claims.execute(
            "select customer_id, full_name, email from customers"
        ).fetchall()
        staff = claims.execute("select staff_id, full_name, role, email from staff").fetchall()
    finally:
        claims.close()

    rows = []
    for r in customers:
        rows.append((r["customer_id"], (r["email"] or "").strip(), r["full_name"] or "", "customer", "customer"))
    for r in staff:
        rows.append((r["staff_id"], (r["email"] or "").strip(), r["full_name"] or "", map_staff_role(r["role"]), "staff"))

    with _lock:
        c = connect()
        try:
            c.executemany(
                """
                INSERT INTO users(id, email, full_name, role, kind) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    email = excluded.email,
                    full_name = excluded.full_name,
                    role = excluded.role,
                    kind = excluded.kind
                """,
                rows,
            )
            c.commit()
        finally:
            c.close()
    return len(rows)


def user_count():
    c = connect()
    try:
        return c.execute("select count(*) from users").fetchone()[0]
    finally:
        c.close()


def find_user(identifier):
    ident = (identifier or "").strip()
    if not ident:
        return None
    c = connect()
    try:
        row = c.execute("select * from users where id = ? collate nocase", (ident,)).fetchone()
        if row:
            return dict(row)
        matches = [dict(r) for r in c.execute("select * from users where email = ? collate nocase", (ident,)).fetchall()]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return {"ambiguous": True, "matches": matches}
        return None
    finally:
        c.close()


def get_user(user_id):
    c = connect()
    try:
        row = c.execute("select * from users where id = ?", (user_id,)).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def create_session(user_id):
    token = secrets.token_urlsafe(32)
    with _lock:
        c = connect()
        try:
            c.execute(
                "insert into sessions(token, user_id, created_at) values (?, ?, ?)",
                (token, user_id, _now()),
            )
            c.commit()
        finally:
            c.close()
    return token


def user_for_token(token):
    if not token:
        return None
    c = connect()
    try:
        row = c.execute(
            """
            select u.* from sessions s
            join users u on u.id = s.user_id
            where s.token = ?
            """,
            (token,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def delete_session(token):
    if not token:
        return
    with _lock:
        c = connect()
        try:
            c.execute("delete from sessions where token = ?", (token,))
            c.commit()
        finally:
            c.close()


def list_conversations(user_id):
    c = connect()
    try:
        rows = c.execute(
            """
            select id, title, created_at, updated_at
            from conversations
            where user_id = ?
            order by updated_at desc, created_at desc
            """,
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def get_conversation(conversation_id, user_id):
    c = connect()
    try:
        row = c.execute(
            "select * from conversations where id = ? and user_id = ?",
            (conversation_id, user_id),
        ).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def create_conversation(user_id, title="New chat"):
    cid = str(uuid.uuid4())
    now = _now()
    title = (title or "New chat").strip() or "New chat"
    with _lock:
        c = connect()
        try:
            c.execute(
                "insert into conversations(id, user_id, title, created_at, updated_at) values (?, ?, ?, ?, ?)",
                (cid, user_id, title[:80], now, now),
            )
            c.commit()
        finally:
            c.close()
    return {"id": cid, "user_id": user_id, "title": title[:80], "created_at": now, "updated_at": now}


def _encode_value(value):
    if value is None:
        return None
    return json.dumps(value)


def _decode_value(raw):
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return raw


def add_message(conversation_id, sender, content, sources=None, value=None, refused=False):
    now = _now()
    with _lock:
        c = connect()
        try:
            cur = c.execute(
                """
                insert into messages(conversation_id, sender, content, sources, value, refused, created_at)
                values (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    sender,
                    content or "",
                    json.dumps(sources or []),
                    _encode_value(value),
                    1 if refused else 0,
                    now,
                ),
            )
            c.execute("update conversations set updated_at = ? where id = ?", (now, conversation_id))
            c.commit()
            mid = cur.lastrowid
        finally:
            c.close()
    return {
        "id": mid,
        "conversation_id": conversation_id,
        "sender": sender,
        "content": content or "",
        "sources": sources or [],
        "value": value,
        "refused": bool(refused),
        "created_at": now,
    }


def set_title_if_new(conversation_id, title):
    title = (title or "").strip()
    if not title:
        return
    with _lock:
        c = connect()
        try:
            row = c.execute("select title from conversations where id = ?", (conversation_id,)).fetchone()
            if row and (row["title"] or "") in ("", "New chat"):
                c.execute("update conversations set title = ? where id = ?", (title[:80], conversation_id))
                c.commit()
        finally:
            c.close()


def list_messages(conversation_id, user_id):
    conv = get_conversation(conversation_id, user_id)
    if not conv:
        return None
    c = connect()
    try:
        rows = c.execute(
            """
            select id, conversation_id, sender, content, sources, value, refused, created_at
            from messages
            where conversation_id = ?
            order by id
            """,
            (conversation_id,),
        ).fetchall()
        out = []
        for r in rows:
            try:
                sources = json.loads(r["sources"] or "[]")
            except json.JSONDecodeError:
                sources = []
            out.append(
                {
                    "id": r["id"],
                    "conversation_id": r["conversation_id"],
                    "sender": r["sender"],
                    "content": r["content"],
                    "sources": sources,
                    "value": _decode_value(r["value"]),
                    "refused": bool(r["refused"]),
                    "created_at": r["created_at"],
                }
            )
        return {"conversation": conv, "messages": out}
    finally:
        c.close()
