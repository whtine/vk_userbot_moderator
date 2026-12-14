"""Backend БД через Supabase Python client (Data API / PostgREST).

Подключение — по той схеме, что предлагает сам Supabase:

    from supabase import create_client
    client = create_client(SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY)

Интерфейс полностью совпадает с moderator.database.Database, поэтому сервис,
команды и health-сервер работают одинаково на SQLite / Postgres / Supabase.
Приоритет бэкендов в main.py: Supabase (URL+ключ) -> DATABASE_URL (Postgres) -> SQLite.

ВАЖНО: таблицы создаются не отсюда (у PostgREST нет DDL), а один раз вручную
выполнением supabase_schema.sql в Supabase SQL Editor. Без него первый же
запрос упадёт — __init__ это проверяет и сразу говорит, что делать.
"""

import logging
import time
from collections import Counter
from typing import Any

log = logging.getLogger(__name__)


def _is_conflict(exc: Exception) -> bool:
    """Похоже ли исключение на нарушение уникальности (409 / 23505)."""
    code = str(getattr(exc, "code", "") or "")
    status = str(getattr(exc, "status", getattr(exc, "status_code", "")) or "")
    msg = str(exc).lower()
    return (
        code == "23505"
        or status == "409"
        or "409" in msg
        or "23505" in msg
        or "duplicate key" in msg
        or "unique" in msg
    )


class SupabaseDatabase:
    backend = "supabase"

    def __init__(self, supabase_url: str, supabase_key: str, client=None):
        self.supabase_url = supabase_url
        self.path = ""  # у Supabase нет локального файла БД
        if client is None:
            try:
                from supabase import create_client
            except ImportError as exc:
                raise RuntimeError(
                    "Для Supabase нужен пакет supabase: pip install -r requirements.txt"
                ) from exc
            client = create_client(supabase_url, supabase_key)
        self.client = client
        self._check_tables()

    # ---------- низкоуровневые helpers ----------

    def _check_tables(self):
        try:
            self.client.table("settings").select("key").limit(1).execute()
        except Exception as exc:
            raise RuntimeError(
                "Supabase недоступен или таблицы бота не созданы. Один раз выполни "
                "supabase_schema.sql в Supabase Dashboard -> SQL Editor, затем перезапусти бота."
            ) from exc

    @staticmethod
    def _rows(resp) -> list[dict]:
        data = getattr(resp, "data", None) or []
        return list(data)

    def _select(self, table, eq=None, neq=None, gte=None, order=None, limit=None):
        q = self.client.table(table).select("*")
        for col, val in (eq or {}).items():
            q = q.eq(col, val)
        for col, val in (neq or {}).items():
            q = q.neq(col, val)
        for col, val in (gte or {}).items():
            q = q.gte(col, val)
        if order:
            q = q.order(order)
        if limit:
            q = q.limit(limit)
        return self._rows(q.execute())

    def _insert(self, table, row) -> bool:
        try:
            self.client.table(table).insert(row).execute()
            return True
        except Exception as exc:
            if _is_conflict(exc):
                return False
            raise

    def _delete(self, table, eq) -> bool:
        q = self.client.table(table).delete(count="exact")
        for col, val in (eq or {}).items():
            q = q.eq(col, val)
        resp = q.execute()
        count = getattr(resp, "count", None)
        if count is not None:
            return count > 0
        return len(self._rows(resp)) > 0

    # ---------- settings / chats ----------

    def get_setting(self, key: str, default: str) -> str:
        rows = self._select("settings", eq={"key": key}, limit=1)
        return str(rows[0]["value"]) if rows else default

    def set_setting(self, key: str, value: str):
        self.client.table("settings").upsert(
            {"key": key, "value": value}, on_conflict="key"
        ).execute()

    def add_chat(self, peer_id: int, title: str = "") -> bool:
        return self._insert("chats", {
            "peer_id": peer_id, "title": title, "enabled": 1, "added_at": int(time.time()),
        })

    def remove_chat(self, peer_id: int) -> bool:
        return self._delete("chats", {"peer_id": peer_id})

    def list_chats(self):
        return self._select("chats", order="added_at")

    def is_chat_enabled(self, peer_id: int) -> bool:
        rows = self._select("chats", eq={"peer_id": peer_id}, limit=1)
        return bool(rows and int(rows[0].get("enabled", 0)) == 1)

    def set_paused(self, paused: bool):
        self.set_setting("paused", "1" if paused else "0")

    def is_paused(self) -> bool:
        return self.get_setting("paused", "0") == "1"

    # ---------- сообщения (флуд, правило №3) ----------

    def record_message(self, peer_id: int, message_id: int, user_id: int,
                       text_hash: str, ts: int) -> tuple[bool, int, int]:
        inserted = self._insert("messages", {
            "peer_id": peer_id, "message_id": message_id, "user_id": user_id,
            "text_hash": text_hash, "created_at": ts,
        })
        if not inserted:
            return False, 0, 0
        window = len(self._select("messages", eq={"user_id": user_id},
                                  gte={"created_at": ts - 60}))
        repeats = 0
        if text_hash:
            repeats = len(self._select(
                "messages",
                eq={"user_id": user_id, "text_hash": text_hash},
                gte={"created_at": ts - 120},
            ))
        return True, window, repeats

    # ---------- объявления (правило №22) ----------

    def record_ad(self, data: dict[str, Any]) -> tuple[bool, int]:
        row = {
            "peer_id": data["peer_id"], "message_id": data["message_id"],
            "user_id": data["user_id"], "message_text": data["message_text"],
            "text_hash": data.get("text_hash", ""), "category": data["category"],
            "reason": data["reason"], "confidence": data["confidence"],
            "created_at": data["created_at"], "local_day": data["local_day"],
        }
        if not self._insert("advertisements", row):
            return False, 0
        count = len(self._select("advertisements", eq={
            "user_id": data["user_id"], "local_day": data["local_day"]}))
        return True, count

    def get_user_ads(self, user_id: int, local_day: str):
        return self._select("advertisements", eq={
            "user_id": user_id, "local_day": local_day}, order="created_at")

    def find_duplicate_ad_other_user(self, text_hash: str, local_day: str, exclude_user_id: int):
        if not text_hash:
            return None
        rows = self._select(
            "advertisements",
            eq={"text_hash": text_hash, "local_day": local_day},
            neq={"user_id": exclude_user_id},
            order="created_at", limit=1,
        )
        return rows[0] if rows else None

    def daily_stats(self, local_day: str):
        rows = self._select("advertisements", eq={"local_day": local_day})
        counter = Counter(r["user_id"] for r in rows)
        return [{"user_id": u, "total": c}
                for u, c in counter.most_common(20)]

    # ---------- нарушения ----------

    def record_violation(self, data: dict[str, Any]) -> tuple[bool, int]:
        row = {
            "peer_id": data["peer_id"], "message_id": data["message_id"],
            "user_id": data["user_id"], "rule_number": data["rule_number"],
            "reason": data["reason"], "evidence": data["evidence"],
            "confidence": data["confidence"], "category": data["category"],
            "requires_manual_review": data["requires_manual_review"],
            "created_at": data["created_at"], "local_day": data["local_day"],
        }
        if not self._insert("violations", row):
            return False, 0
        count = len(self._select("violations", eq={
            "user_id": data["user_id"], "local_day": data["local_day"],
            "rule_number": data["rule_number"]}))
        return True, count

    def user_violation_summary(self, user_id: int, since_ts: int):
        rows = self._select("violations", eq={"user_id": user_id},
                            gte={"created_at": since_ts})
        counter = Counter(r["rule_number"] for r in rows)
        return [{"rule_number": n, "total": counter[n]} for n in sorted(counter)]

    def mark_alert_sent(self, user_id: int, local_day: str, sent_at: int,
                        rule_number: int = 0, alert_key: str = "") -> bool:
        return self._insert("alerts", {
            "user_id": user_id, "local_day": local_day,
            "rule_number": rule_number, "alert_key": alert_key, "sent_at": sent_at,
        })

    # ---------- блокировки (правило №2) ----------

    def add_block_record(self, user_id: int, ts: int, note: str = ""):
        self.client.table("blocks").insert(
            {"user_id": user_id, "created_at": ts, "note": note}).execute()

    def count_blocks_since(self, user_id: int, since_ts: int) -> int:
        return len(self._select("blocks", eq={"user_id": user_id},
                                gte={"created_at": since_ts}))
