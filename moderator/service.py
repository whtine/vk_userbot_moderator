import hashlib
import logging
import time
from datetime import datetime

from .classifier import classify_ad, classify_message, normalize_text, Violation
from .config import get_timezone
from .rules import SERIOUS_RULES, punishment_for, title_for

log = logging.getLogger(__name__)


def _text_hash(text: str) -> str:
    normalized = normalize_text(text)
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _snippet(text: str, limit: int = 350) -> str:
    snippet = (text or "").replace("\n", " ").strip()
    if len(snippet) > limit:
        snippet = snippet[: limit - 3] + "..."
    return snippet


class ModeratorService:
    """Анализирует сообщения включённых бесед, пишет нарушения в БД и шлёт
    уведомления администратору. Наказания не применяет."""

    def __init__(self, db, vk, settings):
        self.db = db
        self.vk = vk
        self.settings = settings

    # ---------- вход ----------

    def process_event(self, event) -> list[dict]:
        """Обработать одно событие. Возвращает список зафиксированных нарушений
        (dict с полями формата из системного промпта) — удобно для тестов."""
        peer_id = int(getattr(event, "peer_id", 0) or 0)
        user_id = int(getattr(event, "user_id", 0) or 0)
        message_id = int(getattr(event, "message_id", 0) or 0)
        text = self._extract_text(event)

        # Личные диалоги не модерируются; команды обрабатываются отдельно.
        if peer_id < 2_000_000_000:
            return []
        if user_id <= 0 or message_id <= 0:
            return []
        if not self.db.is_chat_enabled(peer_id):
            return []
        if self.db.is_paused():
            return []
        own_id = self._own_id()
        if own_id is not None and user_id == own_id:
            return []

        event_ts = int(getattr(event, "timestamp", 0) or time.time())
        now = datetime.fromtimestamp(event_ts, get_timezone(self.settings.timezone))
        local_day = now.date().isoformat()

        attachments = self._extract_attachments(event)
        _, window_count, repeat_count = self.db.record_message(
            peer_id, message_id, user_id, _text_hash(text), event_ts
        )

        author_name = self._author_name(user_id)
        blocks_7d = self.db.count_blocks_since(user_id, event_ts - 7 * 86400)

        candidates = classify_message(
            text,
            official_domains=self.settings.official_domains,
            attachments=attachments,
            author_name=author_name,
            recent_same_count=repeat_count,
            recent_window_count=window_count,
            flood_repeat_limit=self.settings.flood_repeat_limit,
            flood_rate_limit=self.settings.flood_rate_limit,
            mass_mention_limit=self.settings.mass_mention_limit,
            blocks_last_7_days=blocks_7d,
        )

        records: list[dict] = []
        for cand in candidates:
            rec = self._record_and_maybe_notify(
                cand, user_id=user_id, peer_id=peer_id, message_id=message_id,
                text=text, ts=event_ts, local_day=local_day, evidence=cand.evidence,
            )
            if rec:
                records.append(rec)

        records.extend(self._process_ad(
            text, user_id=user_id, peer_id=peer_id, message_id=message_id,
            ts=event_ts, local_day=local_day,
        ))
        return records

    # ---------- реклама / правило 22 ----------

    def _process_ad(self, text, *, user_id, peer_id, message_id, ts, local_day) -> list[dict]:
        decision = classify_ad(text, self.settings.official_domains)
        if not decision.is_ad:
            return []

        text_hash = _text_hash(text)
        inserted, count = self.db.record_ad({
            "peer_id": peer_id,
            "message_id": message_id,
            "user_id": user_id,
            "message_text": text,
            "text_hash": text_hash,
            "category": decision.category,
            "reason": decision.reason,
            "confidence": decision.confidence,
            "created_at": ts,
            "local_day": local_day,
        })
        if not inserted:
            return []
        log.info("Advertisement detected: user=%s peer=%s count=%s category=%s confidence=%s",
                 user_id, peer_id, count, decision.category, decision.confidence)

        records: list[dict] = []

        # Дубликат того же объявления с другого аккаунта (примечание к №22).
        dup = self.db.find_duplicate_ad_other_user(text_hash, local_day, user_id)
        if dup is not None:
            cand = Violation(
                22,
                "То же объявление уже публиковал другой аккаунт в этот день: "
                "возможен обход лимита через дополнительные аккаунты",
                f"Повтор текста объявления с аккаунта {dup['user_id']} "
                f"(peer {dup['peer_id']}, msg {dup['message_id']}). Текст: {_snippet(text, 250)}",
                55, "possible_alt_bypass", requires_manual_review=True,
            )
            rec = self._record_and_maybe_notify(
                cand, user_id=user_id, peer_id=peer_id, message_id=message_id,
                text=text, ts=ts, local_day=local_day, evidence=cand.evidence,
                alert_key="alt_bypass",
            )
            if rec:
                records.append(rec)

        # Превышение лимита: третья и каждая следующая публикация — нарушение №22.
        if count >= self.settings.alert_on_count:
            ads = self.db.get_user_ads(user_id, local_day)
            evidence_lines = "; ".join(
                f"[peer {r['peer_id']} / msg {r['message_id']}] {_snippet(r['message_text'], 160)}"
                for r in ads[:10]
            )
            cand = Violation(
                22,
                f"Превышен лимит публикаций: {count} объявлений за сутки "
                f"при разрешённых {self.settings.daily_ad_limit} (суммарно по включённым беседам)",
                evidence_lines, 85, "daily_limit_exceeded", requires_manual_review=False,
            )
            rec = self._record_and_maybe_notify(
                cand, user_id=user_id, peer_id=peer_id, message_id=message_id,
                text=text, ts=ts, local_day=local_day, evidence=evidence_lines,
                alert_key="daily_limit", force_count=count,
            )
            if rec:
                records.append(rec)
        return records

    # ---------- фиксация + уведомление ----------

    def _record_and_maybe_notify(self, cand: Violation, *, user_id, peer_id, message_id,
                                 text, ts, local_day, evidence, alert_key="",
                                 force_count: int | None = None) -> dict | None:
        inserted, count = self.db.record_violation({
            "peer_id": peer_id,
            "message_id": message_id,
            "user_id": user_id,
            "rule_number": cand.rule_number,
            "reason": cand.reason,
            "evidence": evidence,
            "confidence": cand.confidence,
            "category": cand.category,
            "requires_manual_review": 1 if cand.requires_manual_review else 0,
            "created_at": ts,
            "local_day": local_day,
        })
        if not inserted:
            return None
        shown_count = force_count if force_count is not None else count
        record = {
            "user_id": user_id,
            "peer_id": peer_id,
            "message_id": message_id,
            "rule_number": cand.rule_number,
            "violation_reason": cand.reason,
            "evidence": evidence,
            "confidence": cand.confidence,
            "recommended_punishment": punishment_for(cand.rule_number),
            "requires_manual_review": cand.requires_manual_review,
            "violations_count": shown_count,
        }
        log.info("Violation: user=%s peer=%s msg=%s rule=%s conf=%s",
                 user_id, peer_id, message_id, cand.rule_number, cand.confidence)

        # Антиспам уведомлений: тяжёлые правила — каждое сообщение,
        # остальные — первое срабатывание правила у пользователя за день.
        if cand.rule_number in SERIOUS_RULES and not alert_key:
            notify = True
        else:
            notify = self.db.mark_alert_sent(
                user_id, local_day, int(time.time()),
                rule_number=cand.rule_number, alert_key=alert_key or "regular",
            )
        if notify:
            self._notify(self._format_notification(record, text))
        return record

    @staticmethod
    def _format_notification(record: dict, text: str) -> str:
        lines = [
            "🚨 ОБНАРУЖЕНО НАРУШЕНИЕ",
            "",
            f"Участник: VK ID {record['user_id']}",
            f"Беседа: peer_id {record['peer_id']}",
            f"Сообщение: message_id {record['message_id']}",
            f"Правило: №{record['rule_number']} — {title_for(record['rule_number'])}",
            f"Причина: {record['violation_reason']}",
            f"Доказательства: {record['evidence']}",
            f"Количество нарушений: {record['violations_count']}",
            f"Рекомендуемое наказание: {record['recommended_punishment']}",
            f"Уверенность: {record['confidence']}%",
            f"Требуется ручная проверка: {'да' if record['requires_manual_review'] else 'нет'}",
            "",
            "Статус: ожидает решения администратора.",
        ]
        return "\n".join(lines)

    # ---------- helpers ----------

    def _own_id(self) -> int | None:
        fn = getattr(self.vk, "own_user_id", None)
        if not callable(fn):
            return None
        try:
            return fn()
        except Exception:
            return None

    def _author_name(self, user_id: int) -> str:
        fn = getattr(self.vk, "get_user_name", None)
        if not callable(fn):
            return ""
        try:
            return fn(user_id) or ""
        except Exception:
            return ""

    @staticmethod
    def _extract_text(event) -> str:
        text = (getattr(event, "text", "") or "").strip()
        forwarded = []
        for item in getattr(event, "fwd_messages", []) or []:
            if isinstance(item, dict):
                t = (item.get("text") or "").strip()
                if t:
                    forwarded.append(t)
            else:
                t = (getattr(item, "text", "") or "").strip()
                if t:
                    forwarded.append(t)
        if forwarded:
            text = (text + "\n" + "\n".join(forwarded)).strip()
        return text

    @staticmethod
    def _extract_attachments(event) -> list:
        raw = getattr(event, "attachments", None)
        if raw is None:
            raw = getattr(event, "attachment", None)
        if not raw:
            return []
        if isinstance(raw, dict):
            # vk_api иногда отдаёт словарь вложений по типам
            out = []
            for typ, items in raw.items():
                if isinstance(items, list):
                    out.extend(items)
                elif items:
                    out.append({"type": typ, **(items if isinstance(items, dict) else {})})
            return out
        if isinstance(raw, (list, tuple)):
            return list(raw)
        return [raw]

    def _notify(self, text: str):
        recipient = int(
            self.db.get_setting("notify_user_id", str(self.settings.notify_user_id))
        )
        try:
            self.vk.send_text(recipient, text)
        except Exception:
            log.exception("Не удалось отправить уведомление получателю %s", recipient)
