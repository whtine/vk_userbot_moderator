import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from moderator.config import Settings
from moderator.database import Database
from moderator.service import ModeratorService

PEER = 2_000_000_001
USER = 555
OWNER = 111


class FakeVK:
    def __init__(self):
        self.sent = []

    def send_text(self, peer_id, text):
        self.sent.append((peer_id, text))

    def own_user_id(self):
        return 999999

    def get_user_name(self, user_id):
        return "Обычный Пользователь"


def make_settings(db_path):
    return Settings(
        token="test", owner_id=OWNER, notify_user_id=OWNER,
        timezone="UTC", database_path=db_path,
        daily_ad_limit=2, alert_on_count=3, official_domains=(),
        log_level="INFO",
    )


def event(user_id=USER, peer_id=PEER, message_id=1, text="", ts=None):
    return SimpleNamespace(
        user_id=user_id, peer_id=peer_id, message_id=message_id,
        text=text, timestamp=ts or int(time.time()),
        attachments=[], fwd_messages=[],
    )


class ServiceFixture:
    """Миксин без тестов: сам по себе не запускается как TestCase."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.tmp.name) / "test.sqlite3"))
        self.vk = FakeVK()
        self.svc = ModeratorService(self.db, self.vk, make_settings(self.db.path))
        self.db.add_chat(PEER)

    def tearDown(self):
        self.tmp.cleanup()


class TestAdLimit(ServiceFixture, unittest.TestCase):
    def test_first_two_ads_silent_third_alerts_once(self):
        base = int(time.time())
        for i in (1, 2):
            recs = self.svc.process_event(event(message_id=i, text=f"Продам товар номер {i}, объявление", ts=base + i))
            self.assertEqual(recs, [])
        self.assertEqual(self.vk.sent, [])

        recs = self.svc.process_event(event(message_id=3, text="Продам третий товар, объявление", ts=base + 3))
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["rule_number"], 22)
        self.assertEqual(recs[0]["violations_count"], 3)
        self.assertEqual(recs[0]["recommended_punishment"], "Мут 120 минут / Блокировка")
        self.assertEqual(len(self.vk.sent), 1)
        self.assertIn("ОБНАРУЖЕНО НАРУШЕНИЕ", self.vk.sent[0][1])
        self.assertIn("Правило: №22", self.vk.sent[0][1])

        # четвёртая публикация записывается, но без повторного уведомления
        recs = self.svc.process_event(event(message_id=4, text="Продам четвёртый товар, объявление", ts=base + 4))
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["violations_count"], 4)
        self.assertEqual(len(self.vk.sent), 1)

    def test_same_event_twice_deduped(self):
        e = event(message_id=10, text="Купить можно тут, продам всё")
        self.svc.process_event(e)
        self.assertEqual(self.svc.process_event(e), [])

    def test_alt_account_duplicate_text_flagged(self):
        base = int(time.time())
        self.svc.process_event(event(user_id=USER, message_id=1, text="Продам уникальный товар дорого", ts=base))
        recs = self.svc.process_event(event(user_id=777, message_id=2, text="Продам уникальный товар дорого", ts=base + 5))
        self.assertTrue(any(r["rule_number"] == 22 and "другой аккаунт" in r["violation_reason"] for r in recs), recs)


class TestOtherRules(ServiceFixture, unittest.TestCase):
    def test_disabled_chat_ignored(self):
        recs = self.svc.process_event(event(peer_id=2_000_000_999, text="Продам что-нибудь недорого"))
        self.assertEqual(recs, [])
        self.assertEqual(self.vk.sent, [])

    def test_rule8_notifies_immediately_manual(self):
        recs = self.svc.process_event(event(message_id=20, text="Продам аккаунт за 3000 рублей на карту"))
        self.assertTrue(any(r["rule_number"] == 8 for r in recs), recs)
        r8 = [r for r in recs if r["rule_number"] == 8][0]
        self.assertTrue(r8["requires_manual_review"])
        self.assertIn("Глобальная блокировка", r8["recommended_punishment"])
        self.assertTrue(any("№8" in text for _, text in self.vk.sent))

    def test_rule2_after_six_recorded_blocks(self):
        for _ in range(6):
            self.db.add_block_record(USER, int(time.time()))
        recs = self.svc.process_event(event(message_id=21, text="Ты тупой дебил"))
        self.assertTrue(any(r["rule_number"] == 2 for r in recs), recs)

    def test_flood_by_repeats(self):
        recs = []
        for i in range(3):
            recs = self.svc.process_event(event(message_id=30 + i, text="один и тот же текст", ts=int(time.time()) + i))
        self.assertTrue(any(r["rule_number"] == 3 for r in recs), recs)

    def test_pm_not_moderated(self):
        recs = self.svc.process_event(event(peer_id=USER, text="Продам аккаунт за рубли"))
        self.assertEqual(recs, [])


if __name__ == "__main__":
    unittest.main()
