from dataclasses import dataclass
import os
from datetime import tzinfo, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from dotenv import load_dotenv

load_dotenv()


def get_timezone(name: str) -> tzinfo:
    """ZoneInfo по имени; UTC работает и без пакета tzdata (важно для Windows)."""
    if name.upper() in ("UTC", "ETC/UTC", "GMT"):
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ModuleNotFoundError) as exc:
        raise RuntimeError(
            f"Неизвестный или недоступный часовой пояс TIMEZONE={name!r}. "
            "Установи зависимости (pip install -r requirements.txt, нужен tzdata) "
            "или укажи TIMEZONE=UTC."
        ) from exc


@dataclass(frozen=True)
class Settings:
    token: str
    owner_id: int
    notify_user_id: int
    timezone: str
    database_path: str
    daily_ad_limit: int
    alert_on_count: int
    official_domains: tuple[str, ...]
    log_level: str
    mass_mention_limit: int = 5
    flood_rate_limit: int = 10       # сообщений в минуту от одного пользователя (правило 3)
    flood_repeat_limit: int = 3      # повторов одного текста (правило 3)
    # --- Render / хостинг ---
    # Supabase через Data API (основной вариант): URL + ключ (secret предпочтительнее publishable).
    supabase_url: str = ""
    supabase_key: str = ""             # разрешённый ключ: SUPABASE_SECRET_KEY или SUPABASE_PUBLISHABLE_KEY
    supabase_publishable_key: str = ""
    database_url: str = ""           # postgres://... — запасной вариант прямого подключения, SQLite игнорируется
    port: int = 10000                # Render задаёт PORT сам; локально можно переопределить
    enable_health_server: bool = True
    keepalive_enabled: bool = True   # self-ping своего /health (подстраховка, см. README)
    keepalive_interval_seconds: int = 600
    public_url: str = ""             # PUBLIC_URL или RENDER_EXTERNAL_URL (Render ставит сам)


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise RuntimeError(f"{name} должно быть целым числом, сейчас: {raw!r}")


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _clean_access_token(raw: str) -> str:
    """Достать голый токен, даже если в env вставили кусок URL или кавычки."""
    token = (raw or "").strip().strip('"').strip("'").strip()
    if "access_token=" in token:
        token = token.split("access_token=", 1)[1]
        token = token.split("&", 1)[0].split()[0] if token.split() else ""
        token = token.strip().strip('"').strip("'")
    return token


def load_settings() -> Settings:
    token = _clean_access_token(os.getenv("VK_USER_TOKEN", ""))
    if not token or token == "PASTE_USER_ACCESS_TOKEN_HERE":
        raise RuntimeError("Укажи VK_USER_TOKEN в .env")

    owner_id = _int_env("OWNER_ID", 0)
    notify_user_id = _int_env("NOTIFY_USER_ID", 0)
    if owner_id <= 0 or notify_user_id <= 0:
        raise RuntimeError("OWNER_ID и NOTIFY_USER_ID должны быть числовыми VK ID")

    domains = tuple(
        x.strip().lower()
        for x in os.getenv("OFFICIAL_DOMAINS", "").split(",")
        if x.strip()
    )

    tz_name = os.getenv("TIMEZONE", "Europe/Prague").strip() or "UTC"
    get_timezone(tz_name)  # fail-fast при неверном имени пояса

    supabase_url = os.getenv("SUPABASE_URL", "").strip()
    supabase_publishable_key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
    supabase_secret_key = (
        os.getenv("SUPABASE_SECRET_KEY", "").strip()
        or os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    )
    # Серверному боту безопаснее secret/service_role ключ (обходит RLS);
    # publishable работает только с открытыми политиками anon (см. supabase_schema.sql).
    supabase_key = supabase_secret_key or supabase_publishable_key
    if bool(supabase_url) != bool(supabase_key):
        raise RuntimeError(
            "Для Supabase задай обе переменные: SUPABASE_URL и "
            "SUPABASE_PUBLISHABLE_KEY (или SUPABASE_SECRET_KEY)"
        )

    return Settings(
        token=token,
        owner_id=owner_id,
        notify_user_id=notify_user_id,
        timezone=tz_name,
        database_path=os.getenv("DATABASE_PATH", "data/moderator.sqlite3"),
        daily_ad_limit=max(0, _int_env("DAILY_AD_LIMIT", 2)),
        alert_on_count=max(1, _int_env("ALERT_ON_COUNT", 3)),
        official_domains=domains,
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        mass_mention_limit=max(2, _int_env("MASS_MENTION_LIMIT", 5)),
        flood_rate_limit=max(1, _int_env("FLOOD_RATE_LIMIT", 10)),
        flood_repeat_limit=max(1, _int_env("FLOOD_REPEAT_LIMIT", 3)),
        supabase_url=supabase_url,
        supabase_key=supabase_key,
        supabase_publishable_key=supabase_publishable_key,
        database_url=os.getenv("DATABASE_URL", "").strip(),
        port=_int_env("PORT", 10000),
        enable_health_server=_bool_env("ENABLE_HEALTH_SERVER", True),
        keepalive_enabled=_bool_env("KEEPALIVE_ENABLED", True),
        keepalive_interval_seconds=max(30, _int_env("KEEPALIVE_INTERVAL_SECONDS", 600)),
        public_url=(
            os.getenv("PUBLIC_URL", "").strip()
            or os.getenv("RENDER_EXTERNAL_URL", "").strip()
        ),
    )
