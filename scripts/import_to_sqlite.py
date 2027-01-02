#!/usr/bin/env python3
"""Import a /api/export JSON dump into a local SQLite chat database.

Usage: python3 scripts/import_to_sqlite.py export.json /path/to/chat.db

Preserves ids and created_at. Idempotent for migration re-runs: existing
rows in the three chat tables are replaced inside one transaction, then
counts are verified against the dump. No secrets involved.
"""

import json
import os
import sqlite3
import sys

DDL = [
    """CREATE TABLE IF NOT EXISTS chat_rooms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        type TEXT NOT NULL DEFAULT 'group',
        created_by TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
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
    )""",
    "CREATE INDEX IF NOT EXISTS idx_room_id ON chat_messages (room_code, id)",
    """CREATE TABLE IF NOT EXISTS chat_reactions (
        message_id INTEGER NOT NULL,
        user_id TEXT NOT NULL,
        emoji TEXT NOT NULL,
        PRIMARY KEY (message_id, user_id, emoji)
    )""",
]

TABLES = {
    "rooms": (
        "chat_rooms",
        ["id", "code", "name", "type", "created_by", "created_at"],
    ),
    "messages": (
        "chat_messages",
        [
            "id", "room_code", "user_id", "nickname", "avatar", "kind",
            "content", "reply_to", "reply_preview", "mentions", "deleted",
            "created_at",
        ],
    ),
    "reactions": ("chat_reactions", ["message_id", "user_id", "emoji"]),
}


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    dump_path, db_path = sys.argv[1], sys.argv[2]
    with open(dump_path, encoding="utf-8") as f:
        dump = json.load(f)
    for key in TABLES:
        if not isinstance(dump.get(key), list):
            print(f"bad dump: missing list '{key}'")
            return 1

    parent = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        with conn:  # one transaction: all-or-nothing
            for stmt in DDL:
                conn.execute(stmt)
            for key in ("reactions", "messages", "rooms"):
                conn.execute(f"DELETE FROM {TABLES[key][0]}")
            for key, (table, cols) in TABLES.items():
                placeholders = ",".join("?" * len(cols))
                rows = []
                for row in dump[key]:
                    values = []
                    for col in cols:
                        value = row.get(col)
                        if col == "mentions" and isinstance(value, (list, dict)):
                            value = json.dumps(value, ensure_ascii=False)
                        values.append(value)
                    rows.append(values)
                conn.executemany(
                    f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders})",
                    rows,
                )
        ok = True
        for key, (table, _cols) in TABLES.items():
            got = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            want = len(dump[key])
            print(f"{table}: imported {got} (dump {want})")
            ok = ok and got == want
        # Keep AUTOINCREMENT ahead of imported ids.
        for table in ("chat_rooms", "chat_messages"):
            conn.execute(
                "INSERT OR REPLACE INTO sqlite_sequence (name, seq) "
                f"VALUES ('{table}', (SELECT COALESCE(MAX(id),0) FROM {table}))"
            )
        conn.commit()
    finally:
        conn.close()
    print("import OK" if ok else "COUNT MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
