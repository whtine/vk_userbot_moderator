"""Запасной способ получить VK token: прямой логин через vk_api (локально).

Нужен, когда браузерная OAuth-ссылка не работает:
  - Kate (2685278) отдаёт 2222 API quota exceeded;
  - официальные Android/iPhone приложения отдают
    "incorrect app. Unavailable for apps with direct auth" на authorize-ссылке.

Запуск на СВОЁМ компьютере (не на Render):
    python get_token_password.py
    python get_token_password.py --app-id 6287487

Скрипт спрашивает телефон и пароль аккаунта USERBOT'А (пароль не печатается
в терминале при вводе), обрабатывает 2FA и капчу, печатает токен. Файл сессии
vk_api (vk_config.v2.json с куками/токеном) удаляется после работы.
Токен вставляешь только в VK_USER_TOKEN на Render. Никому не отправляй ни пароль, ни токен.
"""

import argparse
import getpass
from pathlib import Path

import vk_api
from vk_api.exceptions import BadPassword

DEFAULT_APP_ID = 6222115  # приложение, которое vk_api использует по умолчанию для authorize
SCOPE_MESSAGES_OFFLINE = 69632  # messages (4096) + offline (65536)


def two_factor_handler():
    code = input("Код из SMS/приложения (2FA): ").strip()
    return code, True  # True = запомнить это устройство


def captcha_handler(captcha):
    print(f"Капча: открой {captcha.get_url()}")
    key = input("Код с картинки: ").strip()
    return captcha.try_again(key)


def main() -> None:
    parser = argparse.ArgumentParser(description="Получение VK token по логину/паролю (локально)")
    parser.add_argument("--app-id", type=int, default=DEFAULT_APP_ID,
                        help=f"app_id приложения (по умолчанию {DEFAULT_APP_ID})")
    args = parser.parse_args()

    login = input("Телефон или e-mail аккаунта userbot'а: ").strip()
    password = getpass.getpass("Пароль аккаунта userbot'а (не отображается): ")
    if not login or not password:
        raise SystemExit("Нужны и логин, и пароль.")

    config_path = Path("vk_config.v2.json")
    vk = vk_api.VkApi(
        login=login,
        password=password,
        app_id=args.app_id,
        scope=SCOPE_MESSAGES_OFFLINE,
        auth_handler=two_factor_handler,
        captcha_handler=captcha_handler,
    )
    try:
        vk.auth(reauth=True, token_only=True)
        token = vk.token.get("access_token")
    except BadPassword:
        # Внимание: vk_api логинится через старую веб-форму VK. Если в обычном
        # браузере ты этим же паролем входишь нормально, а скрипт пишет
        # BadPassword — это форма устарела/отклоняется, а не обязательно пароль.
        # Тогда используй браузерный способ: python get_token.py --client-id 6222115
        raise SystemExit(
            "VK отклонил вход по паролю (BadPassword). Сначала проверь этот же "
            "логин/пароль обычным входом на vk.com в браузере: если в браузере "
            "входит — используй браузерный токен (python get_token.py "
            "--client-id 6222115); если нет — пароль неверный или аккаунт "
            "требует подтверждения, восстанови доступ на самом VK."
        )
    finally:
        # Не оставляем на диске файл сессии с куками/токеном.
        config_path.unlink(missing_ok=True)

    if not token:
        raise SystemExit("Авторизация не вернула токен. Проверь логин/пароль и попробуй ещё раз.")
    print()
    print("VK_USER_TOKEN:")
    print(token)
    print()
    print("Вставь его в Render: Environment -> VK_USER_TOKEN. Никому не отправляй.")


if __name__ == "__main__":
    main()
