import logging
import time
from datetime import datetime

from .config import get_timezone
from .rules import title_for

log = logging.getLogger(__name__)


class CommandHandler:
    def __init__(self, db, vk, settings):
        self.db = db
        self.vk = vk
        self.settings = settings

    def reply(self, peer_id: int, text: str):
        self.vk.send_text(peer_id, text)

    @staticmethod
    def _parse_user_id(args) -> int | None:
        if not args or not args[0].isdigit() or int(args[0]) <= 0:
            return None
        return int(args[0])

    def handle(self, event) -> bool:
        # Команды принимаются только в личном диалоге и только от OWNER_ID.
        user_id = int(getattr(event, "user_id", 0) or 0)
        peer_id = int(getattr(event, "peer_id", 0) or 0)
        text = (getattr(event, "text", "") or "").strip()

        # Личный диалог: peer_id < 2e9. ВНИМАНИЕ: у юзербота в ЛС peer_id — это
        # ID самого бота, а отправитель (владелец) — другой аккаунт, поэтому
        # проверять peer_id == user_id нельзя: команды молча игнорировались.
        is_pm = peer_id < 2_000_000_000

        # Единственная команда вне ЛС: позволяет владельцу узнать peer_id беседы,
        # находясь прямо в ней (нужно для /addchat). Только OWNER_ID.
        if text.split()[:1] and text.split()[0].lower() == "/chatid":
            if user_id == self.settings.owner_id and not is_pm:
                self.reply(peer_id, f"peer_id этой беседы: {peer_id}")
                return True
            if user_id == self.settings.owner_id and is_pm:
                self.reply(user_id, "Команду /chatid нужно отправить в самой беседе, не в ЛС.")
                return True
            return False

        if user_id != self.settings.owner_id or not is_pm:
            if text.startswith("/") and is_pm and user_id != self.settings.owner_id:
                log.info("Игнорирую команду в ЛС от %s: это не OWNER_ID", user_id)
            return False
        if not text.startswith("/"):
            return False

        # Отвечать в ЛС надо отправителю (владельцу), а не peer_id (это сам бот).
        peer_id = user_id

        parts = text.split()
        command = parts[0].lower()
        args = parts[1:]

        if command in ("/start", "/help"):
            self.reply(peer_id, self.help_text())
        elif command == "/chats":
            chats = self.db.list_chats()
            if not chats:
                self.reply(peer_id, "Список разрешённых бесед пуст.\nДобавь: /addchat PEER_ID")
            else:
                lines = ["Разрешённые беседы:"]
                lines.extend(f"• {r['peer_id']} — {r['title'] or 'без названия'}" for r in chats)
                self.reply(peer_id, "\n".join(lines))
        elif command == "/addchat":
            if not args or not args[0].isdigit():
                self.reply(peer_id, "Формат: /addchat PEER_ID\nДля беседы обычно peer_id начинается с 2000000000.")
            else:
                peer = int(args[0])
                if peer < 2_000_000_000:
                    self.reply(peer_id, "Это не похоже на peer_id групповой беседы. Нужен peer_id, обычно 2000000000 + chat_id.")
                else:
                    added = self.db.add_chat(peer)
                    self.reply(peer_id, f"Беседа {peer} {'добавлена' if added else 'уже была в списке'}.")
        elif command == "/delchat":
            if not args or not args[0].isdigit():
                self.reply(peer_id, "Формат: /delchat PEER_ID")
            else:
                removed = self.db.remove_chat(int(args[0]))
                self.reply(peer_id, "Беседа удалена." if removed else "Такой беседы нет в списке.")
        elif command == "/setrecipient":
            uid = self._parse_user_id(args)
            if uid is None:
                self.reply(peer_id, "Формат: /setrecipient VK_USER_ID")
            else:
                self.db.set_setting("notify_user_id", args[0])
                self.reply(peer_id, f"Получатель уведомлений изменён: {args[0]}")
        elif command == "/recipient":
            recipient = self.db.get_setting("notify_user_id", str(self.settings.notify_user_id))
            self.reply(peer_id, f"Текущий получатель уведомлений: {recipient}")
        elif command == "/pause":
            self.db.set_paused(True)
            self.reply(peer_id, "Мониторинг приостановлен. Команды управления продолжают работать.")
        elif command == "/resume":
            self.db.set_paused(False)
            self.reply(peer_id, "Мониторинг возобновлён.")
        elif command == "/status":
            chats = self.db.list_chats()
            recipient = self.db.get_setting("notify_user_id", str(self.settings.notify_user_id))
            state = "приостановлен" if self.db.is_paused() else "работает"
            self.reply(
                peer_id,
                f"Статус: {state}\n"
                f"Разрешённых бесед: {len(chats)}\n"
                f"Получатель: {recipient}\n"
                f"Лимит: {self.settings.daily_ad_limit} объявлений/сутки\n"
                f"Уведомление с: {self.settings.alert_on_count}-й публикации."
            )
        elif command == "/stats":
            day = datetime.now(get_timezone(self.settings.timezone)).date().isoformat()
            rows = self.db.daily_stats(day)
            if not rows:
                self.reply(peer_id, f"За {day} объявлений пока не обнаружено.")
            else:
                lines = [f"Статистика объявлений за {day}:"]
                lines.extend(f"• ID {r['user_id']}: {r['total']} объявлений" for r in rows)
                self.reply(peer_id, "\n".join(lines))
        elif command == "/addblock":
            uid = self._parse_user_id(args)
            if uid is None:
                self.reply(peer_id, "Формат: /addblock VK_USER_ID — зафиксировать выданную тобой блокировку (для правила №2)")
            else:
                self.db.add_block_record(uid, int(time.time()))
                n = self.db.count_blocks_since(uid, int(time.time()) - 7 * 86400)
                self.reply(peer_id, f"Блокировка пользователя {uid} зафиксирована. За 7 дней: {n}.")
        elif command == "/blocks":
            uid = self._parse_user_id(args)
            if uid is None:
                self.reply(peer_id, "Формат: /blocks VK_USER_ID")
            else:
                n = self.db.count_blocks_since(uid, int(time.time()) - 7 * 86400)
                self.reply(peer_id, f"Блокировок пользователя {uid} за 7 дней: {n}.")
        elif command == "/violations":
            uid = self._parse_user_id(args)
            if uid is None:
                self.reply(peer_id, "Формат: /violations VK_USER_ID — зафиксированные нарушения за 7 дней")
            else:
                rows = self.db.user_violation_summary(uid, int(time.time()) - 7 * 86400)
                if not rows:
                    self.reply(peer_id, f"Зафиксированных нарушений у {uid} за 7 дней нет.")
                else:
                    lines = [f"Нарушения пользователя {uid} за 7 дней:"]
                    lines.extend(f"• №{r['rule_number']} ({title_for(r['rule_number'])}): {r['total']}" for r in rows)
                    self.reply(peer_id, "\n".join(lines))
        else:
            self.reply(peer_id, "Неизвестная команда. Напиши /help")
        return True

    @staticmethod
    def help_text():
        return (
            "VK USERBOT MODERATOR — команды\n\n"
            "/status — состояние системы\n"
            "/chats — список разрешённых бесед\n"
            "/addchat PEER_ID — добавить беседу\n"
            "/delchat PEER_ID — удалить беседу\n"
            "/setrecipient USER_ID — изменить получателя уведомлений\n"
            "/recipient — показать получателя\n"
            "/stats — статистика объявлений за сегодня\n"
            "/addblock USER_ID — зафиксировать выданную блокировку\n"
            "/blocks USER_ID — блокировки за 7 дней\n"
            "/violations USER_ID — нарушения за 7 дней\n"
            "/pause — приостановить мониторинг\n"
            "/resume — возобновить мониторинг\n"
            "/chatid — узнать peer_id (отправляется в самой беседе, тоже только владельцем)\n"
            "/help — эта справка\n\n"
            "Команды принимаются только от OWNER_ID и только в личном диалоге. "
            "Бот сам наказания не выдаёт."
        )
