import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main as bot_main
from moderator.config import _clean_access_token
from moderator.vk_client import VKClient


class VKClientRetryTest(unittest.TestCase):
    """При ошибке API 2222 (quota) не долбим users.get на каждое сообщение."""

    def test_own_id_and_name_backoff_on_quota_error(self):
        with mock.patch("moderator.vk_client.vk_api") as mapi, \
                mock.patch("moderator.vk_client.VkLongPoll"):
            client = VKClient("token")
            api = mapi.VkApi.return_value.get_api.return_value
            api.users.get.side_effect = Exception("[2222] API quota exceeded")

            for _ in range(3):
                self.assertIsNone(client.own_user_id())
            self.assertEqual(api.users.get.call_count, 1)

            for _ in range(3):
                self.assertEqual(client.get_user_name(777), "")
            self.assertEqual(api.users.get.call_count, 2)

            # время паузы вышло — пробуем снова, теперь успешно
            client._own_id_retry_at = 0.0
            client._name_retry_at[777] = 0.0
            api.users.get.side_effect = None
            api.users.get.return_value = [{"id": 123, "first_name": "Иван", "last_name": "Петров"}]
            self.assertEqual(client.own_user_id(), 123)
            self.assertEqual(client.get_user_name(777), "Иван Петров")
            # успешные значения закэшированы — новых запросов нет
            calls = api.users.get.call_count
            self.assertEqual(client.own_user_id(), 123)
            self.assertEqual(client.get_user_name(777), "Иван Петров")
            self.assertEqual(api.users.get.call_count, calls)


class LazyLongPollTest(unittest.TestCase):
    def test_longpoll_created_lazily_on_first_listen(self):
        with mock.patch("moderator.vk_client.vk_api"), \
                mock.patch("moderator.vk_client.VkLongPoll") as lp:
            lp.return_value.listen.return_value = []
            client = VKClient("token")
            self.assertEqual(lp.call_count, 0)  # конструктор VKClient в VK не стучится
            client.listen()
            self.assertEqual(lp.call_count, 1)
            client.listen()
            self.assertEqual(lp.call_count, 1)  # повторно не пересоздаётся

    def test_retry_delay_long_for_quota_and_auth_codes(self):
        class FakeApiError(Exception):
            code = 2222

        class FakeAccessDenied(Exception):
            code = 15

        self.assertEqual(bot_main._retry_delay(FakeApiError()), 300)  # 2222 — квота приложения
        self.assertEqual(bot_main._retry_delay(FakeAccessDenied()), 60)  # 15 — нет доступа к методу
        self.assertEqual(bot_main._retry_delay(RuntimeError("boom")), 5)


class TokenCleanTest(unittest.TestCase):
    def test_extracts_token_from_fragment_and_quotes(self):
        self.assertEqual(_clean_access_token("vk1.a.abc123"), "vk1.a.abc123")
        self.assertEqual(
            _clean_access_token("#access_token=vk1.a.abc123&expires_in=0&user_id=42"),
            "vk1.a.abc123",
        )
        self.assertEqual(_clean_access_token('"vk1.a.abc123"'), "vk1.a.abc123")
        self.assertEqual(_clean_access_token("  vk1.a.abc123  "), "vk1.a.abc123")


if __name__ == "__main__":
    unittest.main()
