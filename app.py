"""Anonymous real-time chat: Flask + Socket.IO + TiDB (MySQL-compatible).

No accounts. Each browser keeps a random anonymous identity (id, nickname,
avatar emoji) in localStorage. Features: public lobby, group rooms with
invite codes, 1-to-1 DMs, @mentions, emoji, stickers, image messages,
replies, reactions, recall, typing indicators and online presence.

Database connection comes from environment variables (never hard-coded):
    TIDB_HOST / TIDB_PORT / TIDB_USER / TIDB_PASSWORD / TIDB_DB_NAME / CA_PATH
Or set CHAT_DB_PATH=/path/to/chat.db to use a local SQLite database instead
(takes precedence over TiDB; used on the Altare sandbox after migration).
Without either the app runs in demo mode with in-memory storage.

Migration export: GET /api/export returns all three tables as JSON when the
request carries the export token (X-Export-Token header or Bearer auth).
Only the token's SHA-256 hash lives in this public repo; the plaintext token
is kept locally (mode 600) and never committed.
"""

import hashlib
import hmac
import json
import os
import random
import string
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone

from flask import Flask, jsonify, render_template, request
from flask_socketio import SocketIO, emit, join_room, leave_room

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "anon-chat-dev-key")
socketio = SocketIO(
    app,
    cors_allowed_origins="*",
    async_mode="threading",
    max_http_buffer_size=2_000_000,  # allow image / sticker data URLs
    ping_interval=25,
    ping_timeout=60,
)

DB_CONFIG = {
    "host": os.environ.get("TIDB_HOST", ""),
    "port": int(os.environ.get("TIDB_PORT", "4000")),
    "user": os.environ.get("TIDB_USER", ""),
    "password": os.environ.get("TIDB_PASSWORD", ""),
    "database": os.environ.get("TIDB_DB_NAME", "test"),
}
CA_PATH = os.environ.get("CA_PATH", "/etc/ssl/certs/ca-certificates.crt")
CHAT_DB_PATH = os.environ.get("CHAT_DB_PATH", "").strip()
USE_SQLITE = bool(CHAT_DB_PATH)
DB_CONFIGURED = USE_SQLITE or bool(
    DB_CONFIG["host"] and DB_CONFIG["user"] and DB_CONFIG["password"]
)

# SHA-256 of the migration export token (plaintext kept locally, mode 600,
# never in this public repo). Override via EXPORT_TOKEN_SHA256 to rotate.
EXPORT_TOKEN_SHA256 = os.environ.get(
    "EXPORT_TOKEN_SHA256",
    "64a6d9fafceeb78a392229d19eb256c7792489389e0ae2809ec38eb4fad651ae",
).strip().lower()

MAX_TEXT = 2000
MAX_IMAGE_CHARS = 900_000  # ~675 KB binary after base64
RECALL_WINDOW_SECS = 300

# ---------------------------------------------------------------- storage

_lock = threading.Lock()
_tables_ready = False


class _SqliteCursor:
    """Adapt sqlite3 to the PyMySQL DictCursor interface used below.

    Translates MySQL-isms in the shared queries: %s -> ? placeholders and
    INSERT IGNORE -> INSERT OR IGNORE. Rows come back as dicts.
    """

    def __init__(self, conn):
        self._cur = conn.cursor()
        self.lastrowid = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._cur.close()
        return False

    def execute(self, sql, params=None):
        sql = sql.replace("INSERT IGNORE INTO", "INSERT OR IGNORE INTO")
        sql = sql.replace("%s", "?")
        self._cur.execute(sql, params or ())
        self.lastrowid = self._cur.lastrowid
        return self

    def fetchone(self):
        row = self._cur.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self):
        return [dict(r) for r in self._cur.fetchall()]


class _SqliteConnection:
    def __init__(self, path):
        import sqlite3

        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA synchronous=NORMAL")

    def cursor(self):
        return _SqliteCursor(self._conn)

    def close(self):
        self._conn.commit()
        self._conn.close()


def get_connection():
    if USE_SQLITE:
        return _SqliteConnection(CHAT_DB_PATH)
    import pymysql

    kwargs = dict(DB_CONFIG, autocommit=True, connect_timeout=10,
                  cursorclass=pymysql.cursors.DictCursor)
    ca = CA_PATH if os.path.exists(CA_PATH) else None
    if ca is None:
        try:
            import certifi

            ca = certifi.where()
        except ImportError:
            ca = None
    if ca:  # TiDB Cloud Starter requires TLS on the public endpoint
        kwargs["ssl"] = {"ca": ca}
    return pymysql.connect(**kwargs)


def ensure_tables(conn):
    global _tables_ready
    if _tables_ready:
        return
    with _lock:
        if _tables_ready:
            return
        with conn.cursor() as cur:
            if USE_SQLITE:
                cur.execute(
                    """CREATE TABLE IF NOT EXISTS chat_rooms (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        code TEXT NOT NULL UNIQUE,
                        name TEXT NOT NULL,
                        type TEXT NOT NULL DEFAULT 'group',
                        created_by TEXT DEFAULT '',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )"""
                )
                cur.execute(
                    """CREATE TABLE IF NOT EXISTS chat_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        room_code TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        nickname TEXT NOT NULL,
                        avatar TEXT NOT NULL DEFAULT '🙂',
                        kind TEXT NOT NULL DEFAULT 'text',
                        content TEXT,
                        reply_to INTEGER NULL,
                        reply_preview TEXT DEFAULT '',
                        mentions TEXT,
                        deleted INTEGER NOT NULL DEFAULT 0,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )"""
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_room_id "
                    "ON chat_messages (room_code, id)"
                )
                cur.execute(
                    """CREATE TABLE IF NOT EXISTS chat_reactions (
                        message_id INTEGER NOT NULL,
                        user_id TEXT NOT NULL,
                        emoji TEXT NOT NULL,
                        PRIMARY KEY (message_id, user_id, emoji)
                    )"""
                )
                cur.execute(
                    "INSERT OR IGNORE INTO chat_rooms (code, name, type) "
                    "VALUES ('lobby', '大厅', 'public')"
                )
                _tables_ready = True
                return
            cur.execute(
                """CREATE TABLE IF NOT EXISTS chat_rooms (
                    id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    code VARCHAR(64) NOT NULL UNIQUE,
                    name VARCHAR(60) NOT NULL,
                    type VARCHAR(10) NOT NULL DEFAULT 'group',
                    created_by VARCHAR(64) DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            cur.execute(
                """CREATE TABLE IF NOT EXISTS chat_messages (
                    id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    room_code VARCHAR(64) NOT NULL,
                    user_id VARCHAR(64) NOT NULL,
                    nickname VARCHAR(40) NOT NULL,
                    avatar VARCHAR(16) NOT NULL DEFAULT '🙂',
                    kind VARCHAR(10) NOT NULL DEFAULT 'text',
                    content MEDIUMTEXT,
                    reply_to BIGINT NULL,
                    reply_preview VARCHAR(200) DEFAULT '',
                    mentions TEXT,
                    deleted TINYINT NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_room_id (room_code, id)
                )"""
            )
            cur.execute(
                """CREATE TABLE IF NOT EXISTS chat_reactions (
                    message_id BIGINT NOT NULL,
                    user_id VARCHAR(64) NOT NULL,
                    emoji VARCHAR(16) NOT NULL,
                    PRIMARY KEY (message_id, user_id, emoji)
                )"""
            )
            cur.execute(
                "INSERT IGNORE INTO chat_rooms (code, name, type) VALUES ('lobby', '大厅', 'public')"
            )
        _tables_ready = True


# Demo-mode in-memory store
_demo = {
    "rooms": [{"code": "lobby", "name": "大厅", "type": "public", "created_by": ""}],
    "messages": [],
    "reactions": [],
    "next_id": 1,
}


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _parse_dt(value):
    """Normalize TiDB datetime / SQLite 'YYYY-MM-DD HH:MM:SS' (UTC) / ISO str."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _msg_out(row, reactions=None):
    parsed = _parse_dt(row.get("created_at"))
    created = parsed.isoformat() if parsed else row.get("created_at")
    mentions = row.get("mentions") or []
    if isinstance(mentions, str):
        try:
            mentions = json.loads(mentions)
        except ValueError:
            mentions = []
    return {
        "id": row["id"],
        "room": row["room_code"],
        "user_id": row["user_id"],
        "nickname": row["nickname"],
        "avatar": row.get("avatar") or "🙂",
        "kind": row.get("kind") or "text",
        "content": "" if row.get("deleted") else (row.get("content") or ""),
        "reply_to": row.get("reply_to"),
        "reply_preview": row.get("reply_preview") or "",
        "mentions": mentions,
        "deleted": bool(row.get("deleted")),
        "created_at": created,
        "reactions": reactions or [],
    }


def list_rooms():
    if not DB_CONFIGURED:
        return [dict(r) for r in _demo["rooms"] if r["type"] != "dm"]
    conn = get_connection()
    try:
        ensure_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT code, name, type, created_by FROM chat_rooms "
                "WHERE type != 'dm' ORDER BY (type='public') DESC, id ASC LIMIT 100"
            )
            return cur.fetchall()
    finally:
        conn.close()


def get_room(code):
    if not DB_CONFIGURED:
        for r in _demo["rooms"]:
            if r["code"] == code:
                return dict(r)
        return None
    conn = get_connection()
    try:
        ensure_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT code, name, type, created_by FROM chat_rooms WHERE code=%s",
                (code,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def create_room(code, name, room_type, created_by):
    if not DB_CONFIGURED:
        existing = get_room(code)
        if existing:
            return existing
        room = {"code": code, "name": name, "type": room_type, "created_by": created_by}
        _demo["rooms"].append(room)
        return dict(room)
    conn = get_connection()
    try:
        ensure_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT IGNORE INTO chat_rooms (code, name, type, created_by) VALUES (%s,%s,%s,%s)",
                (code, name, room_type, created_by),
            )
    finally:
        conn.close()
    return get_room(code)


def _reactions_for(conn, message_ids):
    if not message_ids:
        return {}
    grouped = defaultdict(list)
    if not DB_CONFIGURED:
        for r in _demo["reactions"]:
            if r["message_id"] in message_ids:
                grouped[r["message_id"]].append(
                    {"emoji": r["emoji"], "user_id": r["user_id"]}
                )
        return grouped
    placeholders = ",".join(["%s"] * len(message_ids))
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT message_id, user_id, emoji FROM chat_reactions "
            f"WHERE message_id IN ({placeholders})",
            list(message_ids),
        )
        for r in cur.fetchall():
            grouped[r["message_id"]].append(
                {"emoji": r["emoji"], "user_id": r["user_id"]}
            )
    return grouped


def list_messages(room_code, before_id=None, limit=50):
    limit = max(1, min(limit, 100))
    if not DB_CONFIGURED:
        rows = [m for m in _demo["messages"] if m["room_code"] == room_code]
        if before_id:
            rows = [m for m in rows if m["id"] < before_id]
        rows = rows[-limit:]
        reactions = _reactions_for(None, {m["id"] for m in rows})
        return [_msg_out(m, reactions.get(m["id"], [])) for m in rows]
    conn = get_connection()
    try:
        ensure_tables(conn)
        with conn.cursor() as cur:
            if before_id:
                cur.execute(
                    "SELECT * FROM chat_messages WHERE room_code=%s AND id<%s "
                    "ORDER BY id DESC LIMIT %s",
                    (room_code, before_id, limit),
                )
            else:
                cur.execute(
                    "SELECT * FROM chat_messages WHERE room_code=%s "
                    "ORDER BY id DESC LIMIT %s",
                    (room_code, limit),
                )
            rows = list(reversed(cur.fetchall()))
        reactions = _reactions_for(conn, [r["id"] for r in rows])
        return [_msg_out(r, reactions.get(r["id"], [])) for r in rows]
    finally:
        conn.close()


def get_message(message_id):
    if not DB_CONFIGURED:
        for m in _demo["messages"]:
            if m["id"] == message_id:
                return m
        return None
    conn = get_connection()
    try:
        ensure_tables(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM chat_messages WHERE id=%s", (message_id,))
            return cur.fetchone()
    finally:
        conn.close()


def save_message(room_code, user, kind, content, reply_to, mentions):
    reply_preview = ""
    if reply_to:
        original = get_message(reply_to)
        if original and not original.get("deleted"):
            snippet = (original.get("content") or "")
            if original.get("kind") in ("image", "sticker"):
                snippet = "[图片/表情包]"
            reply_preview = f"{original['nickname']}: {snippet[:80]}"
        else:
            reply_to = None
    if not DB_CONFIGURED:
        with _lock:
            msg = {
                "id": _demo["next_id"],
                "room_code": room_code,
                "user_id": user["user_id"],
                "nickname": user["nickname"],
                "avatar": user["avatar"],
                "kind": kind,
                "content": content,
                "reply_to": reply_to,
                "reply_preview": reply_preview,
                "mentions": mentions,
                "deleted": 0,
                "created_at": _now_iso(),
            }
            _demo["next_id"] += 1
            _demo["messages"].append(msg)
            return _msg_out(msg)
    conn = get_connection()
    try:
        ensure_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO chat_messages (room_code, user_id, nickname, avatar, kind,"
                " content, reply_to, reply_preview, mentions)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    room_code,
                    user["user_id"],
                    user["nickname"],
                    user["avatar"],
                    kind,
                    content,
                    reply_to,
                    reply_preview,
                    json.dumps(mentions, ensure_ascii=False),
                ),
            )
            new_id = cur.lastrowid
            cur.execute("SELECT * FROM chat_messages WHERE id=%s", (new_id,))
            return _msg_out(cur.fetchone())
    finally:
        conn.close()


def recall_message(message_id, user_id):
    msg = get_message(message_id)
    if not msg or msg["user_id"] != user_id or msg.get("deleted"):
        return None
    parsed = _parse_dt(msg.get("created_at"))
    age = (datetime.now(timezone.utc) - parsed).total_seconds() if parsed else 0
    if age > RECALL_WINDOW_SECS:
        return None
    if not DB_CONFIGURED:
        msg["deleted"] = 1
        msg["content"] = ""
        return msg
    conn = get_connection()
    try:
        ensure_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE chat_messages SET deleted=1, content='' WHERE id=%s",
                (message_id,),
            )
    finally:
        conn.close()
    return msg


def toggle_reaction(message_id, user_id, emoji):
    msg = get_message(message_id)
    if not msg:
        return None, None
    if not DB_CONFIGURED:
        existing = [
            r for r in _demo["reactions"]
            if r["message_id"] == message_id and r["user_id"] == user_id and r["emoji"] == emoji
        ]
        if existing:
            _demo["reactions"].remove(existing[0])
        else:
            _demo["reactions"].append(
                {"message_id": message_id, "user_id": user_id, "emoji": emoji}
            )
        reactions = _reactions_for(None, {message_id}).get(message_id, [])
        return msg, reactions
    conn = get_connection()
    try:
        ensure_tables(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM chat_reactions WHERE message_id=%s AND user_id=%s AND emoji=%s",
                (message_id, user_id, emoji),
            )
            if cur.fetchone():
                cur.execute(
                    "DELETE FROM chat_reactions WHERE message_id=%s AND user_id=%s AND emoji=%s",
                    (message_id, user_id, emoji),
                )
            else:
                cur.execute(
                    "INSERT IGNORE INTO chat_reactions (message_id, user_id, emoji) VALUES (%s,%s,%s)",
                    (message_id, user_id, emoji),
                )
        reactions = _reactions_for(conn, [message_id]).get(message_id, [])
        return msg, reactions
    finally:
        conn.close()


# ---------------------------------------------------------------- presence

_presence = {}  # sid -> {user_id, nickname, avatar, room}
_rate = defaultdict(deque)  # user_id -> timestamps


def online_users():
    seen = {}
    for info in _presence.values():
        seen[info["user_id"]] = {
            "user_id": info["user_id"],
            "nickname": info["nickname"],
            "avatar": info["avatar"],
            "room": info.get("room"),
        }
    return list(seen.values())


def room_online_count(code):
    return len({i["user_id"] for i in _presence.values() if i.get("room") == code})


def broadcast_presence():
    socketio.emit("presence", {"users": online_users()})


def clean_user(data):
    user_id = str((data or {}).get("user_id") or "")[:64]
    if not user_id:
        user_id = uuid.uuid4().hex
    nickname = str((data or {}).get("nickname") or "匿名网友").strip()[:20] or "匿名网友"
    avatar = str((data or {}).get("avatar") or "🙂").strip()[:8] or "🙂"
    return {"user_id": user_id, "nickname": nickname, "avatar": avatar}


def rate_limited(user_id, limit=30, window=60):
    now = time.time()
    bucket = _rate[user_id]
    while bucket and now - bucket[0] > window:
        bucket.popleft()
    if len(bucket) >= limit:
        return True
    bucket.append(now)
    return False


# ---------------------------------------------------------------- HTTP

@app.get("/")
def index():
    return render_template("index.html", db_configured=DB_CONFIGURED)


@app.get("/healthz")
def healthz():
    if not DB_CONFIGURED:
        return {"status": "ok", "database": "not configured (demo mode)"}
    try:
        conn = get_connection()
        try:
            ensure_tables(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        finally:
            conn.close()
        return {"status": "ok", "database": "connected"}
    except Exception as exc:
        return {"status": "error", "database": f"{type(exc).__name__}: {exc}"}, 500


@app.get("/api/export")
def api_export():
    """Full three-table export for migration; token-hash authenticated.

    Send the plaintext token as X-Export-Token (or Authorization: Bearer).
    Only its SHA-256 hash is in this repo (EXPORT_TOKEN_SHA256).
    """
    token = request.headers.get("X-Export-Token", "")
    if not token:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    digest = hashlib.sha256(token.encode()).hexdigest() if token else ""
    if not EXPORT_TOKEN_SHA256 or not hmac.compare_digest(digest, EXPORT_TOKEN_SHA256):
        return jsonify({"error": "unauthorized"}), 401
    if not DB_CONFIGURED:
        return jsonify({"error": "database not configured"}), 503
    conn = get_connection()
    try:
        ensure_tables(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM chat_rooms ORDER BY id ASC")
            rooms = cur.fetchall()
            cur.execute("SELECT * FROM chat_messages ORDER BY id ASC")
            messages = cur.fetchall()
            cur.execute(
                "SELECT * FROM chat_reactions ORDER BY message_id, user_id, emoji"
            )
            reactions = cur.fetchall()
    finally:
        conn.close()

    def clean(rows):
        out = []
        for row in rows:
            item = {}
            for key, value in row.items():
                if isinstance(value, datetime):
                    parsed = _parse_dt(value)
                    value = parsed.isoformat() if parsed else str(value)
                item[key] = value
            out.append(item)
        return out

    rooms, messages, reactions = clean(rooms), clean(messages), clean(reactions)
    return jsonify(
        {
            "exported_at": _now_iso(),
            "source": "sqlite" if USE_SQLITE else "tidb",
            "counts": {
                "rooms": len(rooms),
                "messages": len(messages),
                "reactions": len(reactions),
            },
            "rooms": rooms,
            "messages": messages,
            "reactions": reactions,
        }
    )


@app.get("/api/rooms")
def api_rooms():
    try:
        rooms = list_rooms()
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500
    for room in rooms:
        room["online"] = room_online_count(room["code"])
    return jsonify({"rooms": rooms, "online": online_users()})


@app.post("/api/rooms")
def api_create_room():
    data = request.get_json(force=True, silent=True) or {}
    name = str(data.get("name") or "").strip()[:30]
    if not name:
        return jsonify({"error": "群名不能为空"}), 400
    user = clean_user(data)
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    room = create_room(f"grp-{suffix}", name, "group", user["user_id"])
    room["online"] = 0
    socketio.emit("room_created", {"room": room})
    return jsonify({"room": room})


@app.post("/api/dm")
def api_dm():
    data = request.get_json(force=True, silent=True) or {}
    user = clean_user(data)
    other_id = str(data.get("other_id") or "")[:64]
    if not other_id or other_id == user["user_id"]:
        return jsonify({"error": "无效的私聊对象"}), 400
    pair = "-".join(sorted([user["user_id"], other_id]))
    code = "dm-" + hashlib.sha256(pair.encode()).hexdigest()[:20]
    room = create_room(code, "私聊", "dm", user["user_id"])
    return jsonify({"room": room})


@app.get("/api/rooms/<code>/messages")
def api_messages(code):
    if not get_room(code):
        return jsonify({"error": "房间不存在"}), 404
    before = request.args.get("before", type=int)
    return jsonify({"messages": list_messages(code, before_id=before, limit=50)})


# ---------------------------------------------------------------- Socket.IO

@socketio.on("hello")
def on_hello(data):
    user = clean_user(data)
    _presence[request.sid] = {**user, "room": None}
    emit("welcome", {"user": user, "online": online_users()})
    broadcast_presence()


@socketio.on("update_profile")
def on_update_profile(data):
    if request.sid in _presence:
        user = clean_user({**_presence[request.sid], **(data or {})})
        _presence[request.sid].update(user)
        broadcast_presence()


@socketio.on("join")
def on_join(data):
    info = _presence.get(request.sid)
    if not info:
        return
    code = str((data or {}).get("room") or "lobby")[:64]
    room = get_room(code)
    if not room:
        emit("error_msg", {"message": "房间不存在，可能已被删除"})
        return
    if info.get("room"):
        leave_room(info["room"])
    info["room"] = code
    join_room(code)
    emit(
        "history",
        {"room": code, "room_info": room, "messages": list_messages(code, limit=50)},
    )
    socketio.emit(
        "system",
        {"room": code, "text": f"{info['avatar']} {info['nickname']} 进入了房间"},
        to=code,
        skip_sid=request.sid,
    )
    broadcast_presence()


@socketio.on("send_message")
def on_send_message(data):
    info = _presence.get(request.sid)
    if not info:
        return
    data = data or {}
    code = str(data.get("room") or info.get("room") or "")[:64]
    kind = data.get("kind") if data.get("kind") in ("text", "image", "sticker") else "text"
    content = str(data.get("content") or "")
    if kind == "text":
        content = content.strip()[:MAX_TEXT]
        if not content:
            return
    else:
        if len(content) > MAX_IMAGE_CHARS:
            emit("error_msg", {"message": "图片太大了，换一张小一点的"})
            return
        if kind == "image" and not content.startswith("data:image/"):
            return
        if kind == "sticker" and not (
            content.startswith("data:image/") or content.startswith("preset:")
        ):
            return
    if not get_room(code):
        emit("error_msg", {"message": "房间不存在"})
        return
    if rate_limited(info["user_id"]):
        emit("error_msg", {"message": "发得太快了，歇一会儿再发"})
        return
    mentions = []
    for m in (data.get("mentions") or [])[:10]:
        if isinstance(m, dict) and m.get("user_id"):
            mentions.append(
                {
                    "user_id": str(m["user_id"])[:64],
                    "nickname": str(m.get("nickname") or "")[:20],
                }
            )
    reply_to = data.get("reply_to")
    reply_to = int(reply_to) if str(reply_to).isdigit() else None
    try:
        msg = save_message(code, info, kind, content, reply_to, mentions)
    except Exception as exc:
        emit("error_msg", {"message": f"发送失败：{exc}"})
        return
    socketio.emit("new_message", msg, to=code)
    # Let everyone else track unread / @mentions in rooms they are not viewing.
    preview = content if kind == "text" else "[图片/表情包]"
    socketio.emit(
        "activity",
        {
            "room": code,
            "from": info["user_id"],
            "nickname": info["nickname"],
            "preview": preview[:60],
            "mentions": mentions,
        },
        skip_sid=request.sid,
    )


@socketio.on("typing")
def on_typing(data):
    info = _presence.get(request.sid)
    if not info or not info.get("room"):
        return
    socketio.emit(
        "typing",
        {
            "room": info["room"],
            "user_id": info["user_id"],
            "nickname": info["nickname"],
            "typing": bool((data or {}).get("typing")),
        },
        to=info["room"],
        skip_sid=request.sid,
    )


@socketio.on("react")
def on_react(data):
    info = _presence.get(request.sid)
    if not info:
        return
    message_id = (data or {}).get("message_id")
    emoji = str((data or {}).get("emoji") or "")[:8]
    if not str(message_id).isdigit() or not emoji:
        return
    msg, reactions = toggle_reaction(int(message_id), info["user_id"], emoji)
    if msg:
        socketio.emit(
            "reaction_update",
            {"message_id": int(message_id), "reactions": reactions},
            to=msg["room_code"],
        )


@socketio.on("recall")
def on_recall(data):
    info = _presence.get(request.sid)
    if not info:
        return
    message_id = (data or {}).get("message_id")
    if not str(message_id).isdigit():
        return
    msg = recall_message(int(message_id), info["user_id"])
    if msg:
        socketio.emit(
            "message_recalled",
            {"message_id": int(message_id), "room": msg["room_code"]},
            to=msg["room_code"],
        )
    else:
        emit("error_msg", {"message": "只能撤回自己 5 分钟内发的消息"})


@socketio.on("disconnect")
def on_disconnect():
    info = _presence.pop(request.sid, None)
    if info:
        broadcast_presence()


if __name__ == "__main__":
    socketio.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5000")),
        allow_unsafe_werkzeug=True,
    )
