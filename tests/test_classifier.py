import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from moderator.classifier import classify_ad, classify_message, has_real_money_marker


def rules_of(text, **kw):
    return {v.rule_number: v for v in classify_message(text, **kw)}


class TestAds(unittest.TestCase):
    def test_allowed_ad_not_rule4(self):
        self.assertTrue(classify_ad("Продам игровые ценности, писать в ЛС").is_ad)
        self.assertNotIn(4, rules_of("Продам игровые ценности, писать в ЛС"))

    def test_official_domain_excluded(self):
        d = classify_ad("Продам что-то, подробности project.example", ("project.example",))
        self.assertFalse(d.is_ad)

    def test_real_money_vs_ingame(self):
        self.assertTrue(has_real_money_marker("продам за 5000 рублей"))
        self.assertFalse(has_real_money_marker("продам за 5000 золота в игре"))
        self.assertIn(8, rules_of("Продам аккаунт за 3000 рублей, оплата на карту"))
        self.assertNotIn(8, rules_of("Куплю игровую валюту за игровое золото"))

    def test_prohibited_ad(self):
        self.assertIn(4, rules_of("Подписывайтесь на наш канал, заработок в интернете с гарантированным доходом"))


class TestRules(unittest.TestCase):
    def test_rule23_latin(self):
        v = rules_of("hello this is a long english message in the chat")
        self.assertIn(23, v)
        self.assertTrue(v[23].requires_manual_review)

    def test_rule23_cjk_deterministic(self):
        v = rules_of("这是一条很长的中文消息用于测试语言检测功能是否正常工作")
        self.assertIn(23, v)
        self.assertFalse(v[23].requires_manual_review)

    def test_rule23_russian_ok_and_short_ok(self):
        self.assertNotIn(23, rules_of("Привет всем, как дела сегодня в беседе"))
        self.assertNotIn(23, rules_of("gg"))
        self.assertNotIn(23, rules_of("ок"))

    def test_rule15_mention_only(self):
        v = rules_of("[id123|Иван]")
        self.assertIn(15, v)
        self.assertFalse(v[15].requires_manual_review)

    def test_rule18_mass_mention(self):
        text = " ".join(f"[id{i}|U{i}]" for i in range(1, 7)) + " всем привет"
        self.assertIn(18, rules_of(text))

    def test_rule3_flood(self):
        self.assertIn(3, rules_of("одинаково", recent_same_count=3))
        self.assertIn(3, rules_of("разное сообщение номер раз", recent_window_count=12))

    def test_rule6_phone(self):
        self.assertIn(6, rules_of("Звоните ему +7 916 123-45-67, он не против"))

    def test_rule11_file_link_and_attachment(self):
        self.assertIn(11, rules_of("Скачай файл hack.exe по ссылке"))
        self.assertIn(11, rules_of("", attachments=[{"type": "doc", "name": "archive.rar"}]))

    def test_rule10_relatives(self):
        self.assertIn(10, rules_of("Да твоя мама вообще никакая"))
        self.assertNotIn(10, rules_of("У моей мамы сегодня день рождения, поздравляю"))

    def test_rule5_12_13(self):
        self.assertIn(5, rules_of("Скину порно видео, только 18+ контент"))
        self.assertIn(12, rules_of("Продам закладки, наркотики с доставкой"))
        self.assertIn(13, rules_of("Хайль, зиг привет всем тут"))

    def test_rule16_17_19_20(self):
        self.assertIn(16, rules_of("Дай денег, скинь на карту 500 рублей срочно"))
        self.assertIn(17, rules_of("Там баг в системе, используй баг чтобы получить бонус"))
        self.assertIn(19, rules_of("Давай нарушим правила и напиши ему оскорбление публично"))
        self.assertIn(20, rules_of("Это мой второй аккаунт после бана, разбань основной потом"))

    def test_rule7_dispute_only(self):
        self.assertIn(7, rules_of("Спорю, ты не прав про политику и выборы президента"))
        self.assertNotIn(7, rules_of("Сегодня в новостях обсуждали выборы президента страны"))

    def test_rule9_14_1_21(self):
        self.assertIn(9, rules_of("Уходите из проекта, проект мёртв и бесполезен"))
        self.assertIn(14, rules_of("100% гарантированный доход всем, раздам бесплатно каждому"))
        self.assertIn(1, rules_of("Ты просто тупой дебил, заткнись уже"))
        self.assertIn(21, rules_of("Всем привет", author_name="Хуйло Петров"))

    def test_rule2_needs_history(self):
        self.assertNotIn(2, rules_of("Ты тупой дебил"))
        v = rules_of("Ты тупой дебил", blocks_last_7_days=6)
        self.assertIn(2, v)
        self.assertIn(1, v)

    def test_clean_message_no_violations(self):
        self.assertEqual(rules_of("Всем привет! Как настроение сегодня?"), {})


if __name__ == "__main__":
    unittest.main()
