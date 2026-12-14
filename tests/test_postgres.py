import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from moderator.database import Database, translate_to_postgres


class TranslateTest(unittest.TestCase):
    def test_insert_or_ignore_chats(self):
        sql = translate_to_postgres(
            "INSERT OR IGNORE INTO chats(peer_id,title,enabled,added_at) VALUES(?,?,1,?)"
        )
        self.assertIn("ON CONFLICT (peer_id) DO NOTHING", sql)
        self.assertNotIn("OR IGNORE", sql.upper())
        self.assertNotIn("?", sql)
        self.assertEqual(sql.count("%s"), 3)

    def test_named_params_advertisements(self):
        sql = translate_to_postgres(
            "INSERT OR IGNORE INTO advertisements (peer_id,message_id) VALUES (:peer_id,:message_id)"
        )
        self.assertIn("%(peer_id)s", sql)
        self.assertIn("%(message_id)s", sql)
        self.assertIn("ON CONFLICT (peer_id, message_id) DO NOTHING", sql)

    def test_plain_select_placeholders(self):
        sql = translate_to_postgres("SELECT COUNT(*) AS c FROM messages WHERE user_id=? AND created_at>=?")
        self.assertEqual(sql.count("%s"), 2)
        self.assertNotIn("ON CONFLICT", sql)


TEST_URL = os.environ.get("TEST_DATABASE_URL", "").strip()


@unittest.skipUnless(TEST_URL, "Интеграционный тест Postgres: задай TEST_DATABASE_URL")
class PostgresIntegrationTest(unittest.TestCase):
    """Прогон против настоящего Postgres (Render/Supabase/Neon/docker).
    Без TEST_DATABASE_URL пропускается; SQLite-путь покрыт остальными тестами."""

    @classmethod
    def setUpClass(cls):
        cls.db = Database(database_url=TEST_URL)
        cls.peer = 2_000_000_000 + int(time.time())  # уникальный на прогон, влезает только в BIGINT
        cls.user = 900_000_000 + int(time.time()) % 100_000

    def test_full_flow_and_dedupe(self):
        db = self.db
        try:
            self.assertTrue(db.add_chat(self.peer))
            self.assertFalse(db.add_chat(self.peer))  # уже есть
            self.assertTrue(db.is_chat_enabled(self.peer))

            ad = {
                "peer_id": self.peer, "message_id": 1, "user_id": self.user,
                "message_text": "Продам тестовый товар", "text_hash": "h1",
                "category": "sale", "reason": "r", "confidence": "medium",
                "created_at": int(time.time()), "local_day": "2099-01-01",
            }
            inserted, count = db.record_ad(ad)
            self.assertTrue(inserted)
            self.assertEqual(count, 1)
            inserted2, _ = db.record_ad(ad)
            self.assertFalse(inserted2)  # дедупликация по (peer_id, message_id)

            db.set_setting("k", "v")
            self.assertEqual(db.get_setting("k", ""), "v")

            db.add_block_record(self.user, int(time.time()))
            self.assertEqual(db.count_blocks_since(self.user, 0), 1)
        finally:
            with db.connect() as con:
                con.execute("DELETE FROM advertisements WHERE peer_id=?", (self.peer,))
                con.execute("DELETE FROM chats WHERE peer_id=?", (self.peer,))
                con.execute("DELETE FROM blocks WHERE user_id=?", (self.user,))
                con.execute("DELETE FROM settings WHERE key=?", ("k",))


if __name__ == "__main__":
    unittest.main()
