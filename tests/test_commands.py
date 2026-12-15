import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from moderator.commands import CommandHandler
from moderator.config import Settings
from moderator.database import Database

OWNER = 111
PEER = 2_000_000_001


class FakeVK:
    def __init__(self):
        self.sent = []

    def send_text(self, peer_id, text):
        self.sent.append((peer_id, text))


def cmd_event(user_id, text, peer_id=None):
    return SimpleNamespace(user_id=user_id, peer_id=user_id if peer_id is None else peer_id, text=text)


class CommandsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.tmp.name) / "t.sqlite3"))
        self.vk = FakeVK()
        settings = Settings(
            token="t", owner_id=OWNER, notify_user_id=OWNER, timezone="UTC",
            database_path=self.db.path, daily_ad_limit=2, alert_on_count=3,
            official_domains=(), log_level="INFO",
        )
        self.handler = CommandHandler(self.db, self.vk, settings)

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_owner_in_pm(self):
        self.assertTrue(self.handler.handle(cmd_event(OWNER, "/addchat 2000000001")))
        self.assertTrue(self.db.is_chat_enabled(PEER))
        # чужой пользователь
        self.assertFalse(self.handler.handle(cmd_event(222, "/delchat 2000000001")))
        self.assertTrue(self.db.is_chat_enabled(PEER))
        # владелец, но не в ЛС
        self.assertFalse(self.handler.handle(cmd_event(OWNER, "/delchat 2000000001", peer_id=PEER)))
        self.assertTrue(self.db.is_chat_enabled(PEER))

    def test_owner_pm_to_bot_account(self):
        # Реальный ЛС-сценарий: владелец (OWNER) пишет аккаунту userbot'а (999999).
        # peer_id события = ID бота, user_id = OWNER, они не равны.
        bot_id = 999999
        self.assertTrue(self.handler.handle(cmd_event(OWNER, "/addchat 2000000001", peer_id=bot_id)))
        self.assertTrue(self.db.is_chat_enabled(PEER))
        # ответ должен уйти отправителю-владельцу, а не самому боту
        self.assertEqual(self.vk.sent[-1][0], OWNER)
        # чужой пользователь в ЛС боту игнорируется
        self.vk.sent.clear()
        self.assertFalse(self.handler.handle(cmd_event(222, "/delchat 2000000001", peer_id=bot_id)))
        self.assertEqual(self.vk.sent, [])
        self.assertTrue(self.db.is_chat_enabled(PEER))

    def test_bad_peer_rejected(self):
        self.assertTrue(self.handler.handle(cmd_event(OWNER, "/addchat 123")))
        self.assertIn("не похоже", self.vk.sent[-1][1])

    def test_chatid_only_owner_in_chat(self):
        # владелец в беседе получает peer_id
        self.assertTrue(self.handler.handle(cmd_event(OWNER, "/chatid", peer_id=PEER)))
        self.assertIn(str(PEER), self.vk.sent[-1][1])
        # не владелец в беседе — игнорируется
        self.vk.sent.clear()
        self.assertFalse(self.handler.handle(cmd_event(222, "/chatid", peer_id=PEER)))
        self.assertEqual(self.vk.sent, [])
        # владелец в ЛС — подсказка отправить в беседе
        self.assertTrue(self.handler.handle(cmd_event(OWNER, "/chatid")))
        self.assertIn("в самой беседе", self.vk.sent[-1][1])

    def test_addblock_and_violations(self):
        self.assertTrue(self.handler.handle(cmd_event(OWNER, "/addblock 555")))
        self.assertIn("За 7 дней: 1", self.vk.sent[-1][1])
        self.assertTrue(self.handler.handle(cmd_event(OWNER, "/blocks 555")))
        self.assertIn("за 7 дней: 1", self.vk.sent[-1][1])


if __name__ == "__main__":
    unittest.main()
