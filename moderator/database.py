import re
import sqlite3
import time
from pathlib import Path
from typing import Any


# --- Postgres: перевод sqlite-стиля SQL на диалект psycopg2 ---

_CONFLICT_TARGETS = {
    "chats": "peer_id",
    "advertisements": "peer_id, message_id",
    "messages": "peer_id, message_id",
    "violations": "peer_id, message_id, rule_number",
    "alerts": "user_id, local_day, rule_number, alert_key",
}


def translate_to_postgres(sql: str) -> str:
    """`INSERT OR IGNORE` -> `ON CONFLICT ... DO NOTHING`, `?` -> `%s`,
    `:name` -> `%(name)s`. Работает только с SQL этого модуля."""
    out = sql
    m = re.search(r"INSERT\s+OR\s+IGNORE\s+INTO\s+(\w+)", out, re.IGNORECASE)
    conflict = None
    if m:
        table = m.group(1).lower()
        out = out[: m.start()] + f"INSERT INTO {table}" + out[m.end():]
        cols = _CONFLICT_TARGETS.get(table)
        if cols:
            conflict = f" ON CONFLICT ({cols}) DO NOTHING"
    out = re.sub(r":([a-zA-Z_][a-zA-Z0-9_]*)", r"%(\1)s", out)
    out = out.replace("?", "%s")
    if conflict:
        out = out.rstrip().rstrip(";") + conflict
    return out


class _PgConnection:
    """Обёртка над psycopg2-соединением с тем же интерфейсом, что у sqlite:
    `with db.connect() as con: con.execute(sql, params)` (коммит + close на выходе)."""

    def __init__(self, raw):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return self.raw.__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.raw.close()

    def execute(self, sql, params=None):
        translated = translate_to_postgres(sql)
        if params is None:
            return self.raw.execute(translated)
        return self.raw.execute(translated, params)


class _ClosingConnection(sqlite3.Connection):
    """sqlite3.Connection из контекстного менеджера по умолчанию НЕ закрывается
    (только коммитит транзакцию) — на Windows это блокирует файл БД.
    Этот вариант закрывает соединение при выходе из `with`."""

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


_PG_SCHEMA = [
    "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS chats (peer_id BIGINT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', "
    "enabled INTEGER NOT NULL DEFAULT 1, added_at BIGINT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS advertisements (id BIGSERIAL PRIMARY KEY, peer_id BIGINT NOT NULL, "
    "message_id BIGINT NOT NULL, user_id BIGINT NOT NULL, message_text TEXT NOT NULL, "
    "text_hash TEXT NOT NULL DEFAULT '', category TEXT NOT NULL, reason TEXT NOT NULL, "
    "confidence TEXT NOT NULL, created_at BIGINT NOT NULL, local_day TEXT NOT NULL, "
    "UNIQUE(peer_id, message_id))",
    "CREATE INDEX IF NOT EXISTS idx_ads_user_day ON advertisements(user_id, local_day)",
    "CREATE INDEX IF NOT EXISTS idx_ads_hash_day ON advertisements(text_hash, local_day)",
    "CREATE TABLE IF NOT EXISTS messages (peer_id BIGINT NOT NULL, message_id BIGINT NOT NULL, "
    "user_id BIGINT NOT NULL, text_hash TEXT NOT NULL DEFAULT '', created_at BIGINT NOT NULL, "
    "UNIQUE(peer_id, message_id))",
    "CREATE INDEX IF NOT EXISTS idx_messages_user_ts ON messages(user_id, created_at)",
    "CREATE TABLE IF NOT EXISTS violations (id BIGSERIAL PRIMARY KEY, peer_id BIGINT NOT NULL, "
    "message_id BIGINT NOT NULL, user_id BIGINT NOT NULL, rule_number INTEGER NOT NULL, "
    "reason TEXT NOT NULL, evidence TEXT NOT NULL, confidence INTEGER NOT NULL, "
    "category TEXT NOT NULL, requires_manual_review INTEGER NOT NULL DEFAULT 1, "
    "created_at BIGINT NOT NULL, local_day TEXT NOT NULL, "
    "UNIQUE(peer_id, message_id, rule_number))",
    "CREATE INDEX IF NOT EXISTS idx_violations_user_day_rule ON violations(user_id, local_day, rule_number)",
    "CREATE TABLE IF NOT EXISTS blocks (id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL, "
    "created_at BIGINT NOT NULL, note TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX IF NOT EXISTS idx_blocks_user_ts ON blocks(user_id, created_at)",
    "CREATE TABLE IF NOT EXISTS alerts (user_id BIGINT NOT NULL, local_day TEXT NOT NULL, "
    "rule_number INTEGER NOT NULL DEFAULT 0, alert_key TEXT NOT NULL DEFAULT '', "
    "sent_at BIGINT NOT NULL, PRIMARY KEY(user_id, local_day, rule_number, alert_key))",
    "CREATE TABLE IF NOT EXISTS bot_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
]


class Database:
    """Один интерфейс, два бэкенда: SQLite (локально) и Postgres (Render и т.п.).

    Postgres включается передачей database_url. На Render Free локальный SQLite
    теряется при засыпании/редеплое, поэтому для хостинга нужен внешний Postgres.
    """

    def __init__(self, path: str = "data/moderator.sqlite3", database_url: str | None = None):
        self.path = path
        self.database_url = (database_url or "").strip()
        self.backend = "postgres" if self.database_url else "sqlite"
        if self.backend == "sqlite":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.init()

    def connect(self):
        if self.backend == "postgres":
            try:
                import psycopg2
                from psycopg2.extras import RealDictCursor
            except ImportError as exc:
                raise RuntimeError(
                    "Для Postgres нужен psycopg2: pip install -r requirements.txt "
                    "(пакет psycopg2-binary), либо убери DATABASE_URL и используй SQLite."
                ) from exc
            raw = psycopg2.connect(self.database_url, cursor_factory=RealDictCursor)
            return _PgConnection(raw)
        con = sqlite3.connect(self.path, timeout=30, factory=_ClosingConnection)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        return con

    def init(self):
        if self.backend == "postgres":
            self._init_postgres()
            return
        self._init_sqlite()

    def _init_postgres(self):
        with self.connect() as con:
            for stmt in _PG_SCHEMA:
                con.execute(stmt)

    def _init_sqlite(self):
        with self.connect() as con:
            con.executescript("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chats (
                peer_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                added_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS advertisements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                peer_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                message_text TEXT NOT NULL,
                text_hash TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL,
                reason TEXT NOT NULL,
                confidence TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                local_day TEXT NOT NULL,
                UNIQUE(peer_id, message_id)
            );

            CREATE INDEX IF NOT EXISTS idx_ads_user_day
            ON advertisements(user_id, local_day);
            CREATE INDEX IF NOT EXISTS idx_ads_hash_day
            ON advertisements(text_hash, local_day);

            -- все обработанные сообщения включённых бесед: нужно для флуда (№3)
            CREATE TABLE IF NOT EXISTS messages (
                peer_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                text_hash TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL,
                UNIQUE(peer_id, message_id)
            );
            CREATE INDEX IF NOT EXISTS idx_messages_user_ts
            ON messages(user_id, created_at);

            -- зафиксированные нарушения: одно на (сообщение, правило)
            CREATE TABLE IF NOT EXISTS violations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                peer_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                rule_number INTEGER NOT NULL,
                reason TEXT NOT NULL,
                evidence TEXT NOT NULL,
                confidence INTEGER NOT NULL,
                category TEXT NOT NULL,
                requires_manual_review INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL,
                local_day TEXT NOT NULL,
                UNIQUE(peer_id, message_id, rule_number)
            );
            CREATE INDEX IF NOT EXISTS idx_violations_user_day_rule
            ON violations(user_id, local_day, rule_number);

            -- факт выданной администратором блокировки (для правила №2).
            -- Бот блокировки сам не выдаёт, только фиксирует по команде владельца.
            CREATE TABLE IF NOT EXISTS blocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                note TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_blocks_user_ts
            ON blocks(user_id, created_at);

            CREATE TABLE IF NOT EXISTS alerts (
                user_id INTEGER NOT NULL,
                local_day TEXT NOT NULL,
                rule_number INTEGER NOT NULL DEFAULT 0,
                alert_key TEXT NOT NULL DEFAULT '',
                sent_at INTEGER NOT NULL,
                PRIMARY KEY(user_id, local_day, rule_number, alert_key)
            );

            CREATE TABLE IF NOT EXISTS bot_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """)

    # ---------- settings / chats (как в исходной версии) ----------

    def get_setting(self, key: str, default: str) -> str:
        with self.connect() as con:
            row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str):
        with self.connect() as con:
            con.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value)
            )

    def add_chat(self, peer_id: int, title: str = "") -> bool:
        with self.connect() as con:
            cur = con.execute(
                "INSERT OR IGNORE INTO chats(peer_id,title,enabled,added_at) VALUES(?,?,1,?)",
                (peer_id, title, int(time.time()))
            )
            return cur.rowcount > 0

    def remove_chat(self, peer_id: int) -> bool:
        with self.connect() as con:
            cur = con.execute("DELETE FROM chats WHERE peer_id=?", (peer_id,))
            return cur.rowcount > 0

    def list_chats(self):
        with self.connect() as con:
            return con.execute(
                "SELECT peer_id,title,enabled FROM chats ORDER BY added_at"
            ).fetchall()

    def is_chat_enabled(self, peer_id: int) -> bool:
        with self.connect() as con:
            row = con.execute(
                "SELECT enabled FROM chats WHERE peer_id=?", (peer_id,)
            ).fetchone()
            return bool(row and row["enabled"] == 1)

    def set_paused(self, paused: bool):
        self.set_setting("paused", "1" if paused else "0")

    def is_paused(self) -> bool:
        return self.get_setting("paused", "0") == "1"

    # ---------- сообщения (флуд) ----------

    def record_message(self, peer_id: int, message_id: int, user_id: int,
                       text_hash: str, ts: int) -> tuple[bool, int, int]:
        """-> (вставлено, сообщений пользователя за 60 c, повторов этого текста за 120 c) включая текущее."""
        with self.connect() as con:
            cur = con.execute(
                "INSERT OR IGNORE INTO messages(peer_id,message_id,user_id,text_hash,created_at) "
                "VALUES(?,?,?,?,?)",
                (peer_id, message_id, user_id, text_hash, ts)
            )
            if cur.rowcount == 0:
                return False, 0, 0
            window = con.execute(
                "SELECT COUNT(*) AS c FROM messages WHERE user_id=? AND created_at>=?",
                (user_id, ts - 60),
            ).fetchone()["c"]
            repeats = 0
            if text_hash:
                repeats = con.execute(
                    "SELECT COUNT(*) AS c FROM messages WHERE user_id=? AND text_hash=? AND created_at>=?",
                    (user_id, text_hash, ts - 120),
                ).fetchone()["c"]
            return True, int(window), int(repeats)

    # ---------- объявления (правило 22) ----------

    def record_ad(self, data: dict[str, Any]) -> tuple[bool, int]:
        data.setdefault("text_hash", "")
        with self.connect() as con:
            cur = con.execute("""
                INSERT OR IGNORE INTO advertisements
                (peer_id,message_id,user_id,message_text,text_hash,category,reason,confidence,created_at,local_day)
                VALUES (:peer_id,:message_id,:user_id,:message_text,:text_hash,:category,:reason,
                        :confidence,:created_at,:local_day)
            """, data)
            if cur.rowcount == 0:
                return False, 0
            count = con.execute(
                "SELECT COUNT(*) AS c FROM advertisements WHERE user_id=? AND local_day=?",
                (data["user_id"], data["local_day"])
            ).fetchone()["c"]
            return True, int(count)

    def get_user_ads(self, user_id: int, local_day: str):
        with self.connect() as con:
            return con.execute("""
                SELECT * FROM advertisements
                WHERE user_id=? AND local_day=?
                ORDER BY created_at ASC
            """, (user_id, local_day)).fetchall()

    def find_duplicate_ad_other_user(self, text_hash: str, local_day: str, exclude_user_id: int):
        """То же объявление с другого аккаунта в тот же день (примечание к №22)."""
        if not text_hash:
            return None
        with self.connect() as con:
            return con.execute("""
                SELECT user_id, peer_id, message_id FROM advertisements
                WHERE text_hash=? AND local_day=? AND user_id<>?
                ORDER BY created_at ASC LIMIT 1
            """, (text_hash, local_day, exclude_user_id)).fetchone()

    def daily_stats(self, local_day: str):
        with self.connect() as con:
            return con.execute("""
                SELECT user_id, COUNT(*) AS total
                FROM advertisements WHERE local_day=?
                GROUP BY user_id ORDER BY total DESC LIMIT 20
            """, (local_day,)).fetchall()

    # ---------- нарушения ----------

    def record_violation(self, data: dict[str, Any]) -> tuple[bool, int]:
        """-> (вставлено, нарушений этого правила у пользователя за день) включая текущее."""
        with self.connect() as con:
            cur = con.execute("""
                INSERT OR IGNORE INTO violations
                (peer_id,message_id,user_id,rule_number,reason,evidence,confidence,category,
                 requires_manual_review,created_at,local_day)
                VALUES (:peer_id,:message_id,:user_id,:rule_number,:reason,:evidence,:confidence,
                        :category,:requires_manual_review,:created_at,:local_day)
            """, data)
            if cur.rowcount == 0:
                return False, 0
            count = con.execute(
                "SELECT COUNT(*) AS c FROM violations WHERE user_id=? AND local_day=? AND rule_number=?",
                (data["user_id"], data["local_day"], data["rule_number"])
            ).fetchone()["c"]
            return True, int(count)

    def user_violation_summary(self, user_id: int, since_ts: int):
        with self.connect() as con:
            return con.execute("""
                SELECT rule_number, COUNT(*) AS total FROM violations
                WHERE user_id=? AND created_at>=?
                GROUP BY rule_number ORDER BY rule_number
            """, (user_id, since_ts)).fetchall()

    def mark_alert_sent(self, user_id: int, local_day: str, sent_at: int,
                        rule_number: int = 0, alert_key: str = "") -> bool:
        with self.connect() as con:
            cur = con.execute(
                "INSERT OR IGNORE INTO alerts(user_id,local_day,rule_number,alert_key,sent_at) VALUES(?,?,?,?,?)",
                (user_id, local_day, rule_number, alert_key, sent_at)
            )
            return cur.rowcount > 0

    # ---------- блокировки (правило №2) ----------

    def add_block_record(self, user_id: int, ts: int, note: str = ""):
        with self.connect() as con:
            con.execute(
                "INSERT INTO blocks(user_id,created_at,note) VALUES(?,?,?)",
                (user_id, ts, note)
            )

    def count_blocks_since(self, user_id: int, since_ts: int) -> int:
        with self.connect() as con:
            return int(con.execute(
                "SELECT COUNT(*) AS c FROM blocks WHERE user_id=? AND created_at>=?",
                (user_id, since_ts)
            ).fetchone()["c"])
