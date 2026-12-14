import logging
import random
import vk_api
from vk_api.longpoll import VkLongPoll

log = logging.getLogger(__name__)


class VKClient:
    def __init__(self, token: str):
        self.session = vk_api.VkApi(token=token)
        self.api = self.session.get_api()
        # mode=2 включает получение вложений в событиях Long Poll.
        self.longpoll = VkLongPoll(self.session, mode=2)
        self._own_id: int | None = None
        self._name_cache: dict[int, str] = {}

    def send_text(self, peer_id: int, text: str):
        return self.api.messages.send(
            peer_id=peer_id,
            random_id=random.randint(1, 2**31 - 1),
            message=text[:4096],
        )

    def listen(self):
        return self.longpoll.listen()

    def own_user_id(self) -> int | None:
        """ID аккаунта userbot'а (чтобы не анализировать его собственные сообщения)."""
        if self._own_id is None:
            try:
                users = self.api.users.get()
                if users:
                    self._own_id = int(users[0]["id"])
            except Exception:
                log.exception("Не удалось определить собственный VK ID")
        return self._own_id

    def get_user_name(self, user_id: int) -> str:
        """Имя + фамилия профиля (для правила №21). Аватар этим не проверяется."""
        if user_id in self._name_cache:
            return self._name_cache[user_id]
        name = ""
        try:
            users = self.api.users.get(user_ids=user_id, fields="")
            if users:
                name = f"{users[0].get('first_name', '')} {users[0].get('last_name', '')}".strip()
        except Exception:
            log.exception("Не удалось получить имя пользователя %s", user_id)
        self._name_cache[user_id] = name
        return name
