"""A tiny Flask guestbook that stores messages in TiDB Cloud (MySQL-compatible).

Configuration comes from environment variables, so no password is ever
written in the code:

    TIDB_HOST       e.g. gateway01.ap-southeast-1.prod.aws.tidbcloud.com
    TIDB_PORT       4000
    TIDB_USER       e.g. xxxxxx.root
    TIDB_PASSWORD   generated in the TiDB Cloud console (Connect dialog)
    TIDB_DB_NAME    test
    CA_PATH         /etc/ssl/certs/ca-certificates.crt (default on Render)

If the TIDB_* variables are missing, the app runs in demo mode with an
in-memory list, so you can see the page before wiring up the database.
"""

import os
from datetime import datetime, timezone
from html import escape

from flask import Flask, redirect, request, url_for

app = Flask(__name__)

DB_CONFIG = {
    "host": os.environ.get("TIDB_HOST", ""),
    "port": int(os.environ.get("TIDB_PORT", "4000")),
    "user": os.environ.get("TIDB_USER", ""),
    "password": os.environ.get("TIDB_PASSWORD", ""),
    "database": os.environ.get("TIDB_DB_NAME", "test"),
}
CA_PATH = os.environ.get("CA_PATH", "/etc/ssl/certs/ca-certificates.crt")
DB_CONFIGURED = bool(DB_CONFIG["host"] and DB_CONFIG["user"] and DB_CONFIG["password"])

# Demo-mode storage, used only when the database is not configured yet.
_demo_messages = []


def get_connection():
    import pymysql

    kwargs = dict(DB_CONFIG, autocommit=True, connect_timeout=10)
    # TiDB Cloud Starter requires TLS on the public endpoint.
    ca = CA_PATH if os.path.exists(CA_PATH) else None
    if ca is None:
        try:
            import certifi

            ca = certifi.where()
        except ImportError:
            ca = None
    if ca:
        kwargs["ssl"] = {"ca": ca}
    return pymysql.connect(**kwargs)


def ensure_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id BIGINT AUTO_INCREMENT PRIMARY KEY,
                name VARCHAR(50) NOT NULL,
                message VARCHAR(500) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


def list_messages():
    if not DB_CONFIGURED:
        return list(reversed(_demo_messages))
    conn = get_connection()
    try:
        ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT name, message, created_at FROM messages "
                "ORDER BY id DESC LIMIT 50"
            )
            rows = cur.fetchall()
        return [
            {"name": name, "message": message, "created_at": str(created_at)}
            for name, message, created_at in rows
        ]
    finally:
        conn.close()


def add_message(name, message):
    if not DB_CONFIGURED:
        _demo_messages.append(
            {
                "name": name,
                "message": message,
                "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        return
    conn = get_connection()
    try:
        ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO messages (name, message) VALUES (%s, %s)",
                (name, message),
            )
    finally:
        conn.close()


PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Python + MySQL 留言板示例</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 640px; margin: 2rem auto; padding: 0 1rem; }}
    .banner {{ background: #fff3cd; border: 1px solid #ffe08a; padding: .75rem 1rem; border-radius: 8px; }}
    .ok {{ background: #d1e7dd; border-color: #a3cfbb; }}
    form {{ display: grid; gap: .5rem; margin: 1rem 0 2rem; }}
    input, textarea, button {{ font: inherit; padding: .6rem; border-radius: 8px; border: 1px solid #ccc; }}
    button {{ background: #111; color: #fff; border: 0; cursor: pointer; }}
    .msg {{ border-top: 1px solid #eee; padding: .75rem 0; }}
    .meta {{ color: #777; font-size: .85rem; }}
  </style>
</head>
<body>
  <h1>Python + MySQL 留言板</h1>
  <p class="banner {banner_class}">{banner}</p>
  <form method="post" action="/messages">
    <input name="name" maxlength="50" placeholder="你的名字" required>
    <textarea name="message" maxlength="500" rows="3" placeholder="写点什么…" required></textarea>
    <button type="submit">留言</button>
  </form>
  {messages}
</body>
</html>
"""


@app.get("/")
def index():
    try:
        messages = list_messages()
        error = None
    except Exception as exc:  # show the error instead of a blank 500 page
        messages, error = [], f"{type(exc).__name__}: {exc}"

    if error:
        banner, banner_class = f"数据库连接失败：{escape(error)}", ""
    elif DB_CONFIGURED:
        banner, banner_class = "已连接 TiDB 数据库，留言会保存在数据库里。", "ok"
    else:
        banner = "演示模式：还没配置 TIDB_* 环境变量，留言只存在内存里，重启就没了。"
        banner_class = ""

    items = "\n".join(
        f'<div class="msg"><strong>{escape(m["name"])}</strong> '
        f'<span class="meta">{escape(m["created_at"])}</span>'
        f'<div>{escape(m["message"])}</div></div>'
        for m in messages
    ) or "<p>还没有留言，来写第一条吧。</p>"

    return PAGE.format(banner=banner, banner_class=banner_class, messages=items)


@app.post("/messages")
def create_message():
    name = request.form.get("name", "").strip()[:50]
    message = request.form.get("message", "").strip()[:500]
    if name and message:
        add_message(name, message)
    return redirect(url_for("index"))


@app.get("/healthz")
def healthz():
    """Health check that never leaks credentials."""
    if not DB_CONFIGURED:
        return {"status": "ok", "database": "not configured (demo mode)"}
    try:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        finally:
            conn.close()
        return {"status": "ok", "database": "connected"}
    except Exception as exc:
        return {"status": "error", "database": f"{type(exc).__name__}: {exc}"}, 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
