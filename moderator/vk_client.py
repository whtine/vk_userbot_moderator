import logging
import random
import time
import vk_api
from vk_api.longpoll import VkLongPoll

log = logging.getLogger(__name__)

# После ошибки VK (например, 2222 API quota exceeded у публичного app_id)
# не повторяем запрос на каждое сообщение, а ждём паузу перед повтором.
OWN_ID_RETRY_SECONDS = 60
NAME_RETRY_SECONDS = 600


class VKClient:
    def __init__(self, token: str):
        token_value = token or ""
        # Только тип и длина, без самого токена: видно, vk1 это или vk2 и не обрезан ли он при вставке.
        log.info("VK token: тип=%s длина=%d", token_value[:5], len(token_value))
        self.session = vk_api.VkApi(token=token)
        self.api = self.session.get_api()
        # Long Poll создаём лениво в listen(): его конструктор сразу стучится
        # в VK (messages.getLongPollServer) и при квоте 2222/невалидном токене
        # иначе роняет весь процесс до retry-цикла в main.
        self.longpoll = None
        self._own_id: int | None = None
        self._own_id_retry_at = 0.0
        self._name_cache: dict[int, str] = {}
        self._name_retry_at: dict[int, float] = {}

    def send_text(self, peer_id: int, text: str):
        return self.api.messages.send(
            peer_id=peer_id,
            random_id=random.randint(1, 2**31 - 1),
            message=text[:4096],
        )

    def listen(self):
        if self.longpoll is None:
            # mode=2 включает получение вложений в событиях Long Poll.
            self.longpoll = VkLongPoll(self.session, mode=2)
            log.info("VK Long Poll подключён")
        return self.longpoll.listen()

    def own_user_id(self) -> int | None:
        """ID аккаунта userbot'а (чтобы не анализировать его собственные сообщения)."""
        if self._own_id is not None:
            return self._own_id
        if time.time() < self._own_id_retry_at:
            return None
        try:
            users = self.api.users.get()
            if users:
                self._own_id = int(users[0]["id"])
            else:
                self._own_id_retry_at = time.time() + OWN_ID_RETRY_SECONDS
        except Exception as exc:
            self._own_id_retry_at = time.time() + OWN_ID_RETRY_SECONDS
            log.warning("Не удалось определить собственный VK ID: %s (повтор через %s c)",
                        exc, OWN_ID_RETRY_SECONDS)
        return self._own_id

    def get_user_name(self, user_id: int) -> str:
        """Имя + фамилия профиля (для правила №21). Аватар этим не проверяется."""
        if user_id in self._name_cache:
            return self._name_cache[user_id]
        if time.time() < self._name_retry_at.get(user_id, 0.0):
            return ""
        try:
            users = self.api.users.get(user_ids=user_id, fields="")
        except Exception as exc:
            self._name_retry_at[user_id] = time.time() + NAME_RETRY_SECONDS
            log.warning("Не удалось получить имя пользователя %s: %s (повтор через %s c)",
                        user_id, exc, NAME_RETRY_SECONDS)
            return ""
        if not users:
            self._name_retry_at[user_id] = time.time() + NAME_RETRY_SECONDS
            return ""
        name = f"{users[0].get('first_name', '')} {users[0].get('last_name', '')}".strip()
        self._name_cache[user_id] = name
        self._name_retry_at.pop(user_id, None)
        return name
