"""Помощник получения пользовательского токена VK для этого userbot'а.

Запуск на СВОЁМ компьютере (не на Render):
    python get_token.py
    python get_token.py --client-id ТВОЙ_CLIENT_ID

Скрипт ничего никуда не отправляет и пароль не спрашивает: он только печатает
официальную OAuth-ссылку oauth.vk.com. Открываешь её в браузере, входишь в
аккаунт userbot'а, подтверждаешь доступ — и копируешь access_token из адресной
строки полученной страницы. Токен вставляешь только в переменную окружения
VK_USER_TOKEN на Render (или в локальный .env). Никому не отправляй токен,
включая этот чат: он даёт доступ к сообщениям аккаунта.
"""

import argparse
import os
import urllib.parse

# Публичный standalone client_id (Kate Mobile), обычно используется для
# implicit-flow пользовательских токенов. Если VK его отклонит — передай
# --client-id своего приложения VK.
DEFAULT_CLIENT_ID = "2685278"


def build_authorize_url(client_id: str) -> str:
    params = {
        "client_id": client_id,
        "display": "page",
        "redirect_uri": "https://oauth.vk.com/blank.html",
        "scope": "messages,offline",
        "response_type": "token",
        "v": "5.199",
    }
    return "https://oauth.vk.com/authorize?" + urllib.parse.urlencode(params)


def main() -> None:
    parser = argparse.ArgumentParser(description="Ссылка для получения VK user token")
    parser.add_argument(
        "--client-id",
        default=os.environ.get("VK_CLIENT_ID", DEFAULT_CLIENT_ID),
        help="client_id твоего VK приложения (по умолчанию публичный standalone)",
    )
    args = parser.parse_args()

    print("1. Открой эту ссылку в браузере и войди именно в АККАУНТ USERBOT'А")
    print("   (не в аккаунт владельца):")
    print()
    print(build_authorize_url(args.client_id))
    print()
    print("2. Подтверди доступ (scope=messages,offline).")
    print("3. Откроется страница oauth.vk.com/blank.html со строкой вида:")
    print("   #access_token=vk1.a....&expires_in=0&user_id=123456")
    print("4. Скопируй значение между access_token= и следующим &: это VK_USER_TOKEN.")
    print("   Число после user_id= — VK ID аккаунта userbot'а (не путать с OWNER_ID).")
    print()
    print("Токен никуда не отправляй и не коммить в Git. Вставляй только в Render:")
    print("Service -> Environment -> VK_USER_TOKEN")


if __name__ == "__main__":
    main()
