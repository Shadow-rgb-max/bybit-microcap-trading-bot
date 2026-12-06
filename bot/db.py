"""Работа с PostgreSQL (те же таблицы, что использует веб-интерфейс)."""
import json
import threading

import psycopg2
import psycopg2.extras

from config import DATABASE_URL, DEFAULTS


class DB:
    def __init__(self, url=DATABASE_URL):
        self.url = url
        self._conn = None
        self._lock = threading.RLock()

    def _c(self):
        if self._conn is None or self._conn.closed:
            self._conn = psycopg2.connect(self.url)
            self._conn.autocommit = True
        return self._conn

    def q(self, sql, params=None):
        with self._lock:
            try:
                with self._c().cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute(sql, params)
                    return list(cur.fetchall()) if cur.description else []
            except psycopg2.OperationalError:
                self._conn = None
                raise

    def x(self, sql, params=None):
        self.q(sql, params)

    def many(self, sql, rows, template=None):
        if not rows:
            return
        with self._lock:
            with self._c().cursor() as cur:
                psycopg2.extras.execute_values(cur, sql, rows, template=template)

    # ---- настройки ----
    def settings(self):
        cfg = dict(DEFAULTS)
        try:
            rows = self.q("SELECT data FROM settings WHERE id=1")
            if rows:
                data = rows[0]["data"]
                if isinstance(data, str):
                    data = json.loads(data)
                for k, v in (data or {}).items():
                    if k in DEFAULTS and v is not None:
                        cfg[k] = v
        except Exception as e:  # noqa
            print("settings error:", e)
        return cfg

    # ---- состояние ----
    def state(self, **fields):
        if not fields:
            return
        self.x("INSERT INTO bot_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
        cols = ", ".join(f"{k}=%s" for k in fields)
        self.x(f"UPDATE bot_state SET {cols} WHERE id=1", list(fields.values()))

    def pop_command(self):
        rows = self.q("SELECT command FROM bot_state WHERE id=1")
        cmd = rows[0]["command"] if rows else None
        if cmd:
            self.x("UPDATE bot_state SET command=NULL WHERE id=1")
        return cmd

    def log(self, level, message):
        print(f"[{level}] {message}", flush=True)
        try:
            self.x("INSERT INTO bot_logs (level, message) VALUES (%s,%s)", (level, str(message)[:1000]))
            self.x("DELETE FROM bot_logs WHERE id < (SELECT COALESCE(MAX(id),0)-500 FROM bot_logs)")
        except Exception:
            pass
