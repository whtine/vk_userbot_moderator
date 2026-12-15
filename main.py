import logging
import time
from vk_api.longpoll import VkEventType

from moderator.config import load_settings
from moderator.database import Database
from moderator.supabase_database import SupabaseDatabase
from moderator.vk_client import VKClient
from moderator.commands import CommandHandler
from moderator.service import ModeratorService
from moderator.webserver import start_keepalive, start_web_server

# Коды VK, при которых повторять подключение сразу бессмысленно:
# 5 — токен не принят, 6/9/10 — лимиты/флуд/внутренняя ошибка, 15/29/2222 — нет доступа к методу/квоты.
LONG_RETRY_CODES = {5, 6, 9, 10, 15, 29, 2222}


def _retry_delay(exc: Exception) -> int:
    code = getattr(exc, "code", None)
    if code == 2222:  # квота приложения: не долбить VK каждую минуту
        return 300
    return 60 if code in LONG_RETRY_CODES else 5


def main():
    settings = load_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    log = logging.getLogger("vk-userbot")

    # Приоритет БД: Supabase (URL+ключ) -> DATABASE_URL (Postgres) -> локальный SQLite.
    if settings.supabase_url and settings.supabase_key:
        db = SupabaseDatabase(settings.supabase_url, settings.supabase_key)
    elif settings.database_url:
        db = Database(settings.database_path, database_url=settings.database_url)
    else:
        db = Database(settings.database_path)
    log.info("Backend БД: %s", db.backend)

    # HTTP/health нужен Render (bind $PORT), поэтому стартуем ДО Long Poll:
    # health-check должен отвечать, пока бот подключается к VK.
    if settings.enable_health_server:
        start_web_server(db, settings.port)
        start_keepalive(settings)

    vk = VKClient(settings.token)
    commands = CommandHandler(db, vk, settings)
    moderator = ModeratorService(db, vk, settings)

    log.info("Userbot стартовал, подключаюсь к VK Long Poll. Разрешённых бесед: %s", len(db.list_chats()))
    log.info("Получатель уведомлений: %s",
             db.get_setting("notify_user_id", str(settings.notify_user_id)))

    while True:
        try:
            for event in vk.listen():
                if event.type != VkEventType.MESSAGE_NEW:
                    continue

                # Сначала обрабатываем личные команды владельца.
                if commands.handle(event):
                    continue

                # Затем анализируем только сообщения из включённых бесед.
                moderator.process_event(event)

        except KeyboardInterrupt:
            log.info("Остановка по Ctrl+C")
            break
        except Exception as exc:
            delay = _retry_delay(exc)
            if getattr(exc, "code", None) == 2222:
                # Квота приложения: одна короткая строка в лог вместо трейсбека каждые 5 минут.
                log.error("VK: API quota exceeded (2222). Следующая попытка подключения через %s c.", delay)
            else:
                log.exception("Ошибка Long Poll/подключения VK. Повтор через %s секунд.", delay)
            time.sleep(delay)


if __name__ == "__main__":
    main()
