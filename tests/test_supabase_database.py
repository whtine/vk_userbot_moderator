"""Тесты Supabase-backend на фейковом in-memory клиенте PostgREST-подобного API.

Настоящий Supabase тут не дёргается: проверяется логика SupabaseDatabase
(дедупликация, счётчики, группировки) и разбор env в config.
"""

import copy
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from moderator.config import load_settings
from moderator.supabase_database import SupabaseDatabase

UNIQUE = {
    "settings": ["key"],
    "chats": ["peer_id"],
    "advertisements": ["peer_id", "message_id"],
    "messages": ["peer_id", "message_id"],
    "violations": ["peer_id", "message_id", "rule_number"],
    "alerts": ["user_id", "local_day", "rule_number", "alert_key"],
    "blocks": [],
    "bot_state": ["key"],
}


class FakeConflict(Exception):
    code = "23505"


class FakeQuery:
    def __init__(self, store, table):
        self.store = store
        self.table = table
        self.op = "select"
        self.row = None
        self.on_conflict = ""
        self.filters = []
        self.order_col = None
        self.limit_n = None

    # builders
    def select(self, *cols, count=None):
        self.op = "select"
        return self

    def insert(self, row):
        self.op = "insert"
        self.row = row
        return self

    def upsert(self, row, on_conflict=""):
        self.op = "upsert"
        self.row = row
        self.on_conflict = on_conflict
        return self

    def delete(self, count=None):
        self.op = "delete"
        return self

    def eq(self, col, val):
        self.filters.append(("eq", col, val))
        return self

    def neq(self, col, val):
        self.filters.append(("neq", col, val))
        return self

    def gte(self, col, val):
        self.filters.append(("gte", col, val))
        return self

    def order(self, col):
        self.order_col = col
        return self

    def limit(self, n):
        self.limit_n = n
        return self

    # execution
    def _matches(self, row):
        for kind, col, val in self.filters:
            actual = row.get(col)
            if kind == "eq" and actual != val:
                return False
            if kind == "neq" and actual == val:
                return False
            if kind == "gte" and not (actual is not None and actual >= val):
                return False
        return True

    def _check_unique(self, row):
        keys = UNIQUE.get(self.table, [])
        if not keys:
            return
        for existing in self.store[self.table]:
            if all(existing.get(k) == row.get(k) for k in keys):
                raise FakeConflict("duplicate key value violates unique constraint")

    def execute(self):
        rows = self.store[self.table]
        if self.op == "insert":
            self._check_unique(self.row)
            stored = copy.deepcopy(self.row)
            rows.append(stored)
            return SimpleNamespace(data=[copy.deepcopy(stored)], count=1)
        if self.op == "upsert":
            keys = [k.strip() for k in self.on_conflict.split(",") if k.strip()]
            for idx, existing in enumerate(rows):
                if keys and all(existing.get(k) == self.row.get(k) for k in keys):
                    merged = {**existing, **self.row}
                    rows[idx] = merged
                    return SimpleNamespace(data=[copy.deepcopy(merged)], count=1)
            stored = copy.deepcopy(self.row)
            rows.append(stored)
            return SimpleNamespace(data=[copy.deepcopy(stored)], count=1)
        if self.op == "delete":
            matched = [r for r in rows if self._matches(r)]
            self.store[self.table] = [r for r in rows if not self._matches(r)]
            return SimpleNamespace(data=copy.deepcopy(matched), count=len(matched))
        result = [r for r in rows if self._matches(r)]
        if self.order_col:
            result = sorted(result, key=lambda r: (r.get(self.order_col) is None, r.get(self.order_col)))
        if self.limit_n:
            result = result[: self.limit_n]
        return SimpleNamespace(data=copy.deepcopy(result), count=len(result))


class FakeClient:
    def __init__(self):
        self.store = {name: [] for name in UNIQUE}

    def table(self, name):
        return FakeQuery(self.store, name)


def make_db():
    return SupabaseDatabase("https://example.supabase.co", "sb_publishable_test", client=FakeClient())


class SupabaseDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        self.peer = 2_000_000_001
        self.user = 555

    def test_settings_and_pause(self):
        self.assertEqual(self.db.get_setting("x", "def"), "def")
        self.db.set_setting("x", "1")
        self.db.set_setting("x", "2")  # upsert, не дубликат
        self.assertEqual(self.db.get_setting("x", "def"), "2")
        self.assertFalse(self.db.is_paused())
        self.db.set_paused(True)
        self.assertTrue(self.db.is_paused())

    def test_chats(self):
        self.assertTrue(self.db.add_chat(self.peer, "Чат"))
        self.assertFalse(self.db.add_chat(self.peer))  # дедупликация
        self.assertTrue(self.db.is_chat_enabled(self.peer))
        self.assertEqual(len(self.db.list_chats()), 1)
        self.assertTrue(self.db.remove_chat(self.peer))
        self.assertFalse(self.db.remove_chat(self.peer))
        self.assertFalse(self.db.is_chat_enabled(self.peer))

    def test_ads_dedupe_count_and_duplicate_other_user(self):
        base = {"peer_id": self.peer, "user_id": self.user, "message_text": "Продам товар",
                "text_hash": "h1", "category": "sale", "reason": "r", "confidence": "medium",
                "created_at": 1000, "local_day": "2099-01-01"}
        inserted, count = self.db.record_ad({**base, "message_id": 1})
        self.assertTrue(inserted)
        self.assertEqual(count, 1)
        inserted, _ = self.db.record_ad({**base, "message_id": 1})
        self.assertFalse(inserted)
        inserted, count = self.db.record_ad({**base, "message_id": 2, "created_at": 1001})
        self.assertEqual(count, 2)
        self.assertEqual(len(self.db.get_user_ads(self.user, "2099-01-01")), 2)
        self.assertEqual(self.db.daily_stats("2099-01-01")[0]["total"], 2)

        other = self.db.find_duplicate_ad_other_user("h1", "2099-01-01", exclude_user_id=777)
        self.assertIsNotNone(other)
        self.assertEqual(other["user_id"], self.user)
        self.assertIsNone(self.db.find_duplicate_ad_other_user("h1", "2099-01-01", exclude_user_id=self.user))

    def test_messages_flood_counts(self):
        ts = 5000
        ok, window, repeats = self.db.record_message(self.peer, 1, self.user, "hash", ts)
        self.assertTrue(ok)
        self.assertEqual((window, repeats), (1, 1))
        ok, window, repeats = self.db.record_message(self.peer, 2, self.user, "hash", ts + 10)
        self.assertEqual((window, repeats), (2, 2))
        ok, _, _ = self.db.record_message(self.peer, 1, self.user, "hash", ts)
        self.assertFalse(ok)  # то же событие повторно

    def test_violations_alerts_blocks(self):
        now = int(time.time())
        viol = {"peer_id": self.peer, "message_id": 9, "user_id": self.user, "rule_number": 8,
                "reason": "r", "evidence": "e", "confidence": 80, "category": "real_money_trade",
                "requires_manual_review": 1, "created_at": now, "local_day": "2099-01-01"}
        inserted, count = self.db.record_violation(viol)
        self.assertTrue(inserted)
        self.assertEqual(count, 1)
        inserted, _ = self.db.record_violation(viol)
        self.assertFalse(inserted)
        summary = self.db.user_violation_summary(self.user, now - 10)
        self.assertEqual(summary, [{"rule_number": 8, "total": 1}])

        self.assertTrue(self.db.mark_alert_sent(self.user, "2099-01-01", now, rule_number=8))
        self.assertFalse(self.db.mark_alert_sent(self.user, "2099-01-01", now, rule_number=8))

        self.db.add_block_record(self.user, now)
        self.db.add_block_record(self.user, now)
        self.assertEqual(self.db.count_blocks_since(self.user, now - 10), 2)
        self.assertEqual(self.db.count_blocks_since(self.user, now + 100), 0)


BASE_ENV = {
    "VK_USER_TOKEN": "token-test",
    "OWNER_ID": "111",
    "NOTIFY_USER_ID": "111",
    "TIMEZONE": "UTC",
    "DATABASE_URL": "",
    "SUPABASE_URL": "",
    "SUPABASE_PUBLISHABLE_KEY": "",
    "SUPABASE_SECRET_KEY": "",
    "SUPABASE_SERVICE_ROLE_KEY": "",
}


class ConfigSupabaseTest(unittest.TestCase):
    def test_publishable_key(self):
        env = {**BASE_ENV, "SUPABASE_URL": "https://x.supabase.co",
               "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test"}
        with mock.patch.dict(os.environ, env):
            s = load_settings()
        self.assertEqual(s.supabase_url, "https://x.supabase.co")
        self.assertEqual(s.supabase_key, "sb_publishable_test")

    def test_secret_key_preferred(self):
        env = {**BASE_ENV, "SUPABASE_URL": "https://x.supabase.co",
               "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test",
               "SUPABASE_SECRET_KEY": "sb_secret_test"}
        with mock.patch.dict(os.environ, env):
            s = load_settings()
        self.assertEqual(s.supabase_key, "sb_secret_test")
        self.assertEqual(s.supabase_publishable_key, "sb_publishable_test")

    def test_partial_pair_rejected(self):
        env = {**BASE_ENV, "SUPABASE_URL": "https://x.supabase.co"}
        with mock.patch.dict(os.environ, env):
            with self.assertRaises(RuntimeError):
                load_settings()


if __name__ == "__main__":
    unittest.main()
