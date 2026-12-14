"""Эвристический классификатор сообщений по правилам 1-23.

Это НЕ ИИ: прозрачные регулярные выражения и счётчики. Поэтому почти все
срабатывания, зависящие от контекста (сарказм, шутки, цитаты, согласие на
публикацию данных и т.п.), помечаются requires_manual_review=True.

Исключения, где признак детерминирован и ручная проверка не нужна:
  - правило 15 (упоминание без текста), правило 18 (массовое упоминание),
  - правило 3 при буквальном повторе одного текста,
  - правило 23 при однозначно не-русской письменности (CJK, арабская и т.п.),
  - правило 22 при третьей публикации за сутки (см. service.py, не здесь).
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class AdDecision:
    is_ad: bool
    category: str
    reason: str
    confidence: str


@dataclass(frozen=True)
class Violation:
    rule_number: int
    reason: str
    evidence: str
    confidence: int  # 0..100
    category: str
    requires_manual_review: bool = True


# ---------------------------------------------------------------------------
# Реклама: разрешённые категории (семьи, ТК, СК, другие бизнесы, внутриигровые
# ценности). Такие публикации не нарушают правило 4, но считаются для лимита
# двух публикаций в сутки по правилу 22 (см. service.py).
# ---------------------------------------------------------------------------
PATTERNS = [
    ("sale", r"\b(продам|продаю|продажа|продаётся|продается)\b"),
    ("purchase", r"\b(куплю|покупаю|покупка|ищу\s+продавца)\b"),
    ("exchange", r"\b(обменяю|обмен|меняю|бартер)\b"),
    ("business", r"\b(реклама|рекламирую|услуги|прайс|заказ|набор\s+в)\b"),
    ("listing", r"\b(объявление|объявляю|сдам|аренда|отдам)\b"),
    ("game_trade", r"\b(игров(ые|ых)\s+(ценности|предметы)|игровую\s+валюту|виртуальн(ый|ую)\s+предмет)\b"),
]
COMPILED = [(category, re.compile(p, re.IGNORECASE)) for category, p in PATTERNS]

REAL_MONEY = re.compile(
    r"(\b(руб(лей|ля|ли)?|₽|р\.|доллар(ов|а)?|usd|eur|евро|крон(ы|а)?|czk|usdt|btc|крипт(у|а|ой))\b"
    r"|(\d[\d\s]*(₽|р\.|руб|usd|eur|czk|usdt))"
    r"|\b(за\s+реал|реальные\s+деньги|на\s+карту|переводом|оплата\s+картой|переведи\s+деньги)\b)",
    re.IGNORECASE,
)

TRADE_INTENT = re.compile(
    r"\b(продам|продаю|продажа|куплю|покупаю|покупка|обмен|обменяю|меняю|отдам|сдам|ищу\s+продавца|продаётся)\b",
    re.IGNORECASE,
)


def classify_ad(text: str, official_domains: tuple[str, ...] = ()) -> AdDecision:
    clean = (text or "").strip()
    if not clean:
        return AdDecision(False, "none", "Пустое текстовое сообщение", "low")

    lowered = clean.lower()
    if official_domains and any(domain in lowered for domain in official_domains):
        return AdDecision(False, "official_resource", "Упоминание официального домена", "high")

    for category, regex in COMPILED:
        match = regex.search(clean)
        if match:
            reason = f"Найден рекламный маркер: «{match.group(0)}»"
            if REAL_MONEY.search(clean):
                reason += "; также найден маркер возможной сделки за реальные деньги"
                return AdDecision(True, category, reason, "medium")
            return AdDecision(True, category, reason, "medium")

    # Ссылки сами по себе не считаются рекламой: это снижает ложные срабатывания.
    return AdDecision(False, "none", "Рекламные признаки не найдены", "low")


def has_real_money_marker(text: str) -> bool:
    return bool(REAL_MONEY.search(text or ""))


# ---------------------------------------------------------------------------
# Общие лексемы / паттерны по правилам
# ---------------------------------------------------------------------------
INSULT = re.compile(
    r"\b(хуйл\w*|пизд\w*|ебл\w*|еб\w*|бля(?:дь|т|ха)?|сук[аиу](?:\s|$)|мудак\w*|дебил\w*|идиот\w*|дурак\w*|"
    r"туп\w+|придурк\w*|долбо\w*|мразь|тварь|урод\w*|заткнись|иди\s+(нахуй|к\s+чёрту|в\s+баню))\b",
    re.IGNORECASE,
)

# Реклама вне разрешённых категорий -> правило 4.
PROHIBITED_AD = re.compile(
    r"(подписывайтесь\s+на|подпишись\s+на|вступай\s+в\s+(группу|сообщество|канал|чат)|наш\s+(канал|чат|группа)\b|"
    r"заработок\s+(в\s+)?интернете|инвестиц\w+\s+с\s+гарантир\w*|казино|ставки\s+на\s+спорт|букмекер\w*|"
    r"промокод\s+для|переходи\s+по\s+ссылке\s+и\s+зарабатывай|t\.me/\w+|(?:^|\s)@\w+\s+(канал|чат)\b)",
    re.IGNORECASE,
)

ADULT = re.compile(
    r"\b(порно\w*|порнушк\w*|эротик\w*|секс\s+шоп|18\+\s+контент|голые\s+(фото|видео)|интимн\w+\s+(фото|видео|услуг\w*)|"
    r"шок\s*контент|расчлен[её]нк\w*|кровь\s+и\s+жесть)\b",
    re.IGNORECASE,
)

PERSONAL_DATA = [
    ("номер телефона", re.compile(r"(\+7|8)\s?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}")),
    ("адрес электронной почты", re.compile(r"\b[\w.+-]+@[\w-]+\.[a-z]{2,}\b", re.IGNORECASE)),
    ("номер банковской карты", re.compile(r"\b(?:\d{4}[\s\-]?){3}\d{4}\b")),
    ("домашний адрес", re.compile(r"\b(ул\.|улица|пр\.|проспект|пер\.|переулок)\s*[А-Яа-яЁёA-Za-z0-9\-]+"
                                  r"(?:[,\s]+(?:д\.?\s*дом|дом|кв\.?\s*квартира|квартира)\s*\d+)?", re.IGNORECASE)),
]

POLITICS_RELIGION = re.compile(
    r"\b(политика|политик\w*|президент\w*|выбор\w+\s+(президент|власти)|парти\w+\s+«|религи\w*|"
    r"церков\w*|бог[ауе]?\b|пророк\w*|верующ\w*|атеист\w*)\b",
    re.IGNORECASE,
)
DISPUTE_MARKER = re.compile(
    r"(спор|спорю|не\s+прав|ошиб\w+|докажи|опровергни|аргумент|что\s+за\s+бред|чушь|полная\s+ерунда)",
    re.IGNORECASE,
)

RELATIVE = re.compile(r"\b(мама|мать|мамочк\w*|папа|отец|отец\s+твой|родител\w*|сестр\w*|брат\w*|бабушк\w*|дедушк\w*)\b", re.IGNORECASE)
RELATIVE_INSULT = re.compile(
    r"(тво[яюи]\s+(мама|мать|папа|отец|родител\w*|сестра|брат)|"
    r"(мама|мать|папа|отец|родител\w*|сестр\w*|брат\w*)\s+(тво[яюи]|твоя|твой)|\b(?:еб\w*|хуйл\w*|сук[аи]|мудак\w*|шлюха|проститутка)\b.{0,30}\b(мама|мать|папа|отец|сестр\w*|брат\w*)|"
    r"\b(мама|мать|папа|отец|сестр\w*|брат\w*).{0,30}\b(?:еб\w*|хуйл\w*|сук[аи]|мудак\w*))",
    re.IGNORECASE,
)

FILE_EXT = re.compile(r"\.((?:zip|rar|7z|exe|msi|apk|dll|bat|ps1|vbs|scr|jar|dmg|iso|tar|gz))\b", re.IGNORECASE)
FILE_EXT_ANY = re.compile(r"\.((?:pdf|docx?|xlsx?|pptx?|zip|rar|7z|exe|apk|msi))\b", re.IGNORECASE)

DRUGS_TERROR = re.compile(
    r"\b(наркотик\w*|закладк\w*\s*(купить|продам|ищу)|мефедрон\w*|героин\w*|кокаин\w*|марихуан\w*|гашиш\w*|"
    r"пропаганд\w+\s+(насилия|терроризма|наркотиков)|прославление\s+терроризма|взорвать\s+(их|всех|людей)|слава\s+террорист\w*)\b",
    re.IGNORECASE,
)

DISCRIMINATION = re.compile(
    r"(\b(зиг\b|хайль|свастик\w*|нацик\w*|нацист\w*\s+(прав|геро)|"
    r"\w*ниггер\w*|\w*хохл\w*\s*(все|народ)|все\s+(бабы|женщины)\s+(дуры|тупые|глупые)|место\s+женщины\s+на\s+кухне|"
    r"надо\s+(всех\s+)?(убить|отправить)\s+(их|этих|всех)\s*(?:\w+\s+){0,2}(национальност|расы))|"
    r"представител\w+\s+одной\s+расы\s+хуже)",
    re.IGNORECASE,
)

DESTRUCTIVE = re.compile(
    r"(уходите\s+из\s+проекта|покиньте\s+проект|не\s+играйте\s+(тут|здесь)|проект\s+(м[её]ртв|мертв|умер|закрыва\w+)|"
    r"(этот\s+)?проект\s+(говно|худший|никчёмный|бесполезный)|админ\w*\s+и\s+вся\s+его\s+команда\s+(некомпетентна|воры)|"
    r"пора\s+сносить\s+проект|все\s+на\s+выход\s+из\s+проекта)",
    re.IGNORECASE,
)

DECEPTION = re.compile(
    r"(100%\s+гарант\w*|гарантированн\w+\s+(доход|выигрыш|прибыль)|раздам\s+(всем|каждому)\s+(бесплатно|даром)|"
    r"я\s+админ\w*\s+проекта[,\s]+переведи|переведи\s+деньги\s+и\s+получ\w+\s+вдвое|"
    r"успей\s+пока\s+не\s+удалили|бесплатн\w+\s+голд\w*\s+всем|нажми\s+на\s+ссылку\s+и\s+получишь)",
    re.IGNORECASE,
)

BEGGING = re.compile(
    r"(\b(дай\s+(денег|рублей|на\s+карту)|скинь\s+(денег|на\s+карту|рублей)|переведи\s+\d+|помоги\s+материально|"
    r"отправь\s+\d+\s*(рублей|₽)|нужны\s+деньги(?:\s+срочно)?)\b|"
    r"попрошайнич\w*)",
    re.IGNORECASE,
)

LOOPHOLE = re.compile(
    r"(\b(баг|эксплойт\w*|уязвимост\w* (?:сайта|системы|проекта)|фича\s*баг)\b|"
    r"в\s+правилах\s+не\s+написано\s*,?\s*что\s+нельзя|по\s+правилам\s+это\s+(не\s+)?разрешено|"
    r"используй\s+баг|с\s+помощью\s+бага)",
    re.IGNORECASE,
)

PROVOCATION = re.compile(
    r"(давай\s+(нарушим|обманем|флуди|спамь|оскорби)|напиши\s+ему\s+оскорбление|"
    r"продай\s+это\s+за\s+руб\w+\s+тут|игнорируй\s+(бан|мут)|подстрекаю|давай\s+все\s+жалуемся\s+(ложно|просто\s+так))",
    re.IGNORECASE,
)

BAN_EVASION = re.compile(
    r"(второй\s+аккаунт\s+после\s+(бана|блокировки)|это\s+мой\s+(второй|новый)\s+аккаунт\s+после\s+бана|"
    r"обход\s+(бана|блокировки)|вернулся\s+после\s+(бана|блокировки)|разбань\s+мой\s+(основной|старый)\s+аккаунт|"
    r"я\s+уже\s+был\s+забанен\s+(тут|здесь)\s+под\s+другим\s+ником)",
    re.IGNORECASE,
)

MENTION_RE = re.compile(r"\[(id|club|public)(\d+)\|[^\]]*\]|@(id\d+|club\d+|[\w.]+)")

URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)


def normalize_text(text: str) -> str:
    """Нормализация для поиска повторов (флуд) и дублей объявлений."""
    t = (text or "").lower()
    t = MENTION_RE.sub(" ", t)
    t = URL_RE.sub(" ", t)
    t = re.sub(r"[^a-zа-яё0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    # схлопываем протяжные повторы букв: «аааа» -> «а»
    t = re.sub(r"(.)\1{2,}", r"\1", t)
    return t


def extract_mentions(text: str) -> list[str]:
    """Различные упоминания в сообщении (VK-формат и @никнеймы)."""
    found: list[str] = []
    seen: set[str] = set()
    for m in MENTION_RE.finditer(text or ""):
        key = (m.group(0)).strip().lower()
        if key not in seen:
            seen.add(key)
            found.append(key)
    return found


def _attachment_name_ext(item) -> tuple[str, str, str]:
    """(тип, имя, расширение) из элемента вложения в разных форматах vk_api."""
    if isinstance(item, dict):
        typ = str(item.get("type", "")).lower()
        name = str(item.get("name") or item.get("title") or "")
        inner = item.get(typ) if typ else None
        if isinstance(inner, dict):
            name = name or str(inner.get("title") or inner.get("name") or "")
        return typ, name, ""
    if isinstance(item, str):
        return item.lower(), "", ""
    return str(getattr(item, "type", "")).lower(), str(getattr(item, "title", "") or ""), ""


def detect_language_violation(text: str) -> Violation | None:
    """Правило 23: язык != русский.

    Эвристика по письменности: ссылки, упоминания и код вырезаются.
    Короткие сообщения (ок, gg, lol, single word) не штрафуем.
    """
    clean = (text or "")
    clean = URL_RE.sub(" ", clean)
    clean = MENTION_RE.sub(" ", clean)
    clean = re.sub(r"`[^`]*`", " ", clean)
    clean = re.sub(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", " ", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\b[\w-]+\.(com|net|org|ru|me|io|gg|tv)\b", " ", clean, flags=re.IGNORECASE)

    letters = [ch for ch in clean if ch.isalpha()]
    if len(letters) < 10:
        return None
    cyr = sum(1 for ch in letters if "\u0400" <= ch <= "\u04ff")
    lat = sum(1 for ch in letters if "a" <= ch.lower() <= "z" and ch.isascii())
    other_script = len(letters) - cyr - lat  # CJK, арабская, греческая, иврит и др.

    words = re.findall(r"[A-Za-z\u0400-\u04ff\u4e00-\u9fff\u0600-\u06ff\u0370-\u03ff]+", clean)
    latin_words = [w for w in words if w.isascii() and w.isalpha()]

    if other_script >= max(10, len(letters) * 0.5):
        return Violation(
            23, "Текст преимущественно не на русском языке (не-кириллическая письменность)",
            (text or "")[:200], 85, "non_russian_script", requires_manual_review=False,
        )
    if cyr == 0 and len(latin_words) >= 4:
        # Английский / транслит / другой язык латиницей. Транслит и имена
        # отличить нельзя -> ручная проверка.
        return Violation(
            23, "Текст латиницей без кириллицы (вероятен не-русский язык или транслит)",
            (text or "")[:200], 65, "non_russian_latin", requires_manual_review=True,
        )
    if lat > 0 and cyr > 0 and len(latin_words) >= 6 and lat >= (cyr + lat) * 0.7:
        return Violation(
            23, "Преимущественно латиница при редкой кириллице",
            (text or "")[:200], 60, "non_russian_mixed", requires_manual_review=True,
        )
    return None


def classify_message(
    text: str,
    *,
    official_domains: tuple[str, ...] = (),
    mentions: list[str] | None = None,
    attachments=(),
    author_name: str = "",
    recent_same_count: int = 0,
    recent_window_count: int = 0,
    flood_repeat_limit: int = 3,
    flood_rate_limit: int = 10,
    mass_mention_limit: int = 5,
    blocks_last_7_days: int = 0,
) -> list[Violation]:
    """Все детектируемые нарушения одного сообщения (правила, кроме №22-лимита)."""
    clean = (text or "").strip()
    out: list[Violation] = []

    def add(v: Violation):
        if all(existing.rule_number != v.rule_number for existing in out):
            out.append(v)

    if not clean and not attachments:
        return out

    mentions = extract_mentions(clean) if mentions is None else mentions

    # --- правило 15: упоминание без сопровождающего сообщения ---
    stripped = MENTION_RE.sub(" ", clean)
    stripped = re.sub(r"[\s.,;:!?\-\u2014]+", "", stripped)
    if mentions and len(stripped) <= 2:
        add(Violation(15, "Упоминание пользователя без сопровождающего сообщения",
                      clean[:200], 95, "mention_only", requires_manual_review=False))

    # --- правило 18: массовое упоминание ---
    if len(mentions) >= max(1, mass_mention_limit):
        add(Violation(18, f"Массовое упоминание участников: {len(mentions)} упоминаний в одном сообщении",
                      clean[:200], 90, "mass_mention", requires_manual_review=False))

    # --- правило 23: язык ---
    lang = detect_language_violation(clean)
    if lang:
        add(lang)

    # --- правило 3: флуд / спам (нужна история recent_*) ---
    if recent_same_count >= flood_repeat_limit and flood_repeat_limit > 0:
        add(Violation(3, f"Повтор одного и того же сообщения {recent_same_count} раз подряд/коротко",
                      clean[:200], 85, "flood_repeat", requires_manual_review=False))
    elif recent_window_count >= flood_rate_limit and flood_rate_limit > 0:
        add(Violation(3, f"Слишком высокая частота сообщений: {recent_window_count} сообщений за минуту",
                      clean[:200], 60, "flood_rate", requires_manual_review=True))

    # --- правило 8: реальные деньги ---
    if TRADE_INTENT.search(clean) and REAL_MONEY.search(clean):
        add(Violation(8, "Обсуждение сделки за реальные денежные средства (нужно отличить от внутриигровой сделки)",
                      clean[:300], 80, "real_money_trade", requires_manual_review=True))

    # --- правило 4: запрещённая реклама (вне разрешённых категорий) ---
    lowered = clean.lower()
    is_official = bool(official_domains) and any(d in lowered for d in official_domains)
    if not is_official:
        m = PROHIBITED_AD.search(clean)
        if m:
            add(Violation(4, "Реклама вне разрешённых категорий / каналов и заработков со сторонних ресурсов",
                          m.group(0)[:200], 65, "prohibited_ad", requires_manual_review=True))

    # --- правило 5: взрослый/шок контент (текст; картинки не анализируются) ---
    m = ADULT.search(clean)
    if m:
        add(Violation(5, "Признаки возрастного/интимного/шок-контента в тексте",
                      m.group(0)[:200], 70, "adult_text", requires_manual_review=True))

    # --- правило 6: персональные данные ---
    for label, regex in PERSONAL_DATA:
        m = regex.search(clean)
        if m:
            # адрес может быть ложным срабатыванием на «ул. ...» без номера дома;
            # для адреса требуем хотя бы цифру дома/квартиры рядом.
            if label == "домашний адрес" and not re.search(r"\d", m.group(0)):
                continue
            add(Violation(6, f"Возможное размещение персональной информации без согласия: {label}",
                          m.group(0)[:200], 75, "personal_data", requires_manual_review=True))
            break

    # --- правило 7: политика/религия именно как спор ---
    if POLITICS_RELIGION.search(clean) and DISPUTE_MARKER.search(clean):
        add(Violation(7, "Спор на тему политики/религии",
                      clean[:250], 65, "politics_religion_dispute", requires_manual_review=True))

    # --- правило 9: деструктивные действия против проекта ---
    m = DESTRUCTIVE.search(clean)
    if m:
        add(Violation(9, "Деструктивный призыв/критика в отношении проекта",
                      m.group(0)[:200], 65, "destructive", requires_manual_review=True))

    # --- правило 10: родные ---
    if RELATIVE.search(clean) and RELATIVE_INSULT.search(clean):
        add(Violation(10, "Оскорбительное упоминание родных пользователя",
                      clean[:250], 75, "relatives_insult", requires_manual_review=True))

    # --- правило 11: сторонние файлы ---
    file_match = FILE_EXT_ANY.search(clean)
    attachment_file = None
    for item in attachments or ():
        typ, name, _ = _attachment_name_ext(item)
        if typ == "doc" or FILE_EXT.search(name) or FILE_EXT_ANY.search(name):
            attachment_file = name or typ
            break
    if file_match:
        add(Violation(11, "Ссылка/упоминание стороннего файла",
                      file_match.group(0)[:200], 80, "file_link", requires_manual_review=True))
    elif attachment_file:
        add(Violation(11, f"Вложение-файл, прикреплённое в беседе: {attachment_file}",
                      clean[:200] or attachment_file, 80, "file_attachment", requires_manual_review=True))

    # --- правило 12: наркотики/терроризм ---
    m = DRUGS_TERROR.search(clean)
    if m:
        add(Violation(12, "Признаки пропаганды наркотиков/терроризма или незаконной деятельности",
                      m.group(0)[:200], 70, "illegal_propaganda", requires_manual_review=True))

    # --- правило 13: дискриминация ---
    m = DISCRIMINATION.search(clean)
    if m:
        add(Violation(13, "Признаки расизма/сексизма/нацизма/дискриминации",
                      m.group(0)[:200], 75, "discrimination", requires_manual_review=True))

    # --- правило 14: обман ---
    m = DECEPTION.search(clean)
    if m:
        add(Violation(14, "Признаки введения в заблуждение (гарантии дохода, ложная раздача и т.п.)",
                      m.group(0)[:200], 60, "deception", requires_manual_review=True))

    # --- правило 16: попрошайничество/вымогательство ---
    m = BEGGING.search(clean)
    if m:
        add(Violation(16, "Признаки попрошайничества/вымогательства",
                      m.group(0)[:200], 65, "begging", requires_manual_review=True))

    # --- правило 17: баги/уязвимости правил ---
    m = LOOPHOLE.search(clean)
    if m:
        add(Violation(17, "Признаки использования бага/недоработки правил",
                      m.group(0)[:200], 60, "loophole", requires_manual_review=True))

    # --- правило 19: подталкивание к нарушению ---
    m = PROVOCATION.search(clean)
    if m:
        add(Violation(19, "Провокация/подталкивание к нарушению правил",
                      m.group(0)[:200], 60, "provocation", requires_manual_review=True))

    # --- правило 20: обход наказания (по тексту) ---
    m = BAN_EVASION.search(clean)
    if m:
        add(Violation(20, "Признаки обхода выданного наказания (второй аккаунт после бана и т.п.)",
                      m.group(0)[:200], 70, "ban_evasion", requires_manual_review=True))

    # --- правило 21: никнейм автора ---
    if author_name and INSULT.search(author_name):
        add(Violation(21, "Оскорбительное слово в имени/фамилии профиля",
                      author_name[:200], 70, "nickname_insult", requires_manual_review=True))
    elif author_name and DISCRIMINATION.search(author_name):
        add(Violation(21, "Провокационный/дискриминационный элемент в имени профиля",
                      author_name[:200], 70, "nickname_discrimination", requires_manual_review=True))

    # --- правило 1: неадекватное/оскорбительное поведение ---
    m = INSULT.search(clean)
    if m and not any(v.rule_number in (10, 13) for v in out):
        add(Violation(1, "Оскорбительная лексика/неадекватное поведение (нужно учесть контекст: шутка, цитата)",
                      m.group(0)[:200], 70, "insult", requires_manual_review=True))
    elif m:
        # оскорбление уже квалифицировано по более специальному правилу (10/13)
        pass

    # --- правило 2: многократность (внешняя история блокировок) ---
    if out and blocks_last_7_days > 5:
        add(Violation(2, f"Новое нарушение при {blocks_last_7_days} блокировках за прошедшие 7 дней (>5)",
                      clean[:200], 90, "repeat_blocks", requires_manual_review=False))

    return out
