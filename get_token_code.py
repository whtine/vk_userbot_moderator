"""Получение VK access token через VK ID Authorization Code Flow + PKCE.

Это официальный способ для СВОЕГО приложения VK ID (нужны его client_id и
настроенный trusted redirect_uri). Чужие публичные client_id (Kate/Android)
тут не подойдут: redirect_uri должен точно совпадать с настройками приложения.

Запуск на СВОЁМ компьютере:
    python get_token_code.py --client-id ТВОЙ_CLIENT_ID --redirect-uri https://твой.redirect/callback

Дальше скрипт:
  1. генерирует code_verifier/code_challenge (S256) и state;
  2. печатает ссылку https://id.vk.ru/authorize?... — открываешь её, входишь
     в аккаунт userbot'а, подтверждаешь доступ;
  3. после редиректа на redirect_uri копируешь ВСЮ строку URL из адресной
     строки браузера и вставляешь в скрипт (код живёт 10 минут);
  4. обменивает code на токены POST-запросом на https://id.vk.ru/oauth2/auth
     и печатает access_token / refresh_token.

ВАЖНО: access token VK ID живёт 1 час (expires_in=3600), дальше его надо
обновлять через refresh_token. Для круглосуточного бота одного токена в
Render мало — нужна refresh-логика в самом боте (см. README). Никому не
отправляй токены, код подтверждения и service_token.
"""

import argparse
import base64
import getpass
import hashlib
import json
import os
import secrets
import urllib.parse
import urllib.request

AUTHORIZE_URL = "https://id.vk.ru/authorize"
TOKEN_URL = "https://id.vk.ru/oauth2/auth"


def make_pkce() -> tuple[str, str]:
    """(code_verifier, code_challenge) по RFC 7636, метод S256."""
    verifier = secrets.token_urlsafe(64)  # 86 символов из [A-Za-z0-9_-]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorize_url(client_id: str, redirect_uri: str, scope: str,
                        state: str, code_challenge: str) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)


def parse_redirect_url(url: str, expected_state: str) -> tuple[str, str]:
    """Достать (code, device_id) из redirect-URL, проверить state.

    VK ID может вернуть параметры по-разному: обычным query
    (?code=..&device_id=..&state=..), внутри payload (JSON) или во fragment.
    Поддерживаем все варианты.
    """
    parsed = urllib.parse.urlparse(url.strip())
    params = urllib.parse.parse_qs(parsed.query)
    flat = {k: v[0] for k, v in params.items()}

    if "payload" in flat:
        try:
            payload = json.loads(flat["payload"])
        except (ValueError, TypeError):
            payload = {}
        if isinstance(payload, dict):
            flat = {**flat, **{k: str(v) for k, v in payload.items()}}
    if "code" not in flat and parsed.fragment:
        frag = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.fragment).items()}
        flat = {**frag, **flat}

    if flat.get("error"):
        raise ValueError(f"VK вернул ошибку: {flat.get('error_description') or flat['error']}")
    if flat.get("state") != expected_state:
        raise ValueError("state в redirect URL не совпал с отправленным — это не тот ответ, авторизацию надо пройти заново.")
    code = flat.get("code", "")
    device_id = flat.get("device_id", "")
    if not code or not device_id:
        raise ValueError("В URL нет code/device_id. Скопируй всю адресную строку целиком после редиректа.")
    return code, device_id


def exchange_code(*, client_id: str, redirect_uri: str, code: str,
                  code_verifier: str, device_id: str, state: str,
                  service_token: str = "") -> dict:
    data = {
        "grant_type": "authorization_code",
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "code": code,
        "client_id": client_id,
        "device_id": device_id,
        "state": state,
    }
    if service_token:
        data["service_token"] = service_token
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL, data=body, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="VK ID Authorization Code + PKCE: получение токена")
    parser.add_argument("--client-id", default=os.environ.get("VK_CLIENT_ID", ""),
                        help="ID твоего приложения VK ID (или переменная VK_CLIENT_ID)")
    parser.add_argument("--redirect-uri", default=os.environ.get("VK_REDIRECT_URI", ""),
                        help="trusted redirect URL из настроек приложения (или VK_REDIRECT_URI)")
    parser.add_argument("--scope", default="messages",
                        help="scope прав доступа (по умолчанию messages; должен быть разрешён в приложении)")
    parser.add_argument("--print-url-only", action="store_true",
                        help="только напечатать ссылку авторизации и выйти")
    args = parser.parse_args()

    if not args.client_id or not args.redirect_uri:
        parser.error("Нужны --client-id и --redirect-uri (или VK_CLIENT_ID / VK_REDIRECT_URI). "
                     "Это параметры твоего приложения VK ID, без них флоу не работает.")

    verifier, challenge = make_pkce()
    state = secrets.token_urlsafe(32)  # >=32 символа
    url = build_authorize_url(args.client_id, args.redirect_uri, args.scope, state, challenge)

    print("1. Открой ссылку, войди в аккаунт userbot'а и подтверди доступ:")
    print(url)
    if args.print_url_only:
        return

    print()
    print("2. После редиректа на redirect_uri скопируй ВСЮ адресную строку")
    print("   браузера (с code=...&device_id=...&state=...) и вставь сюда.")
    print("   Код подтверждения живёт 10 минут.")
    redirect_url = input("Redirect URL: ").strip()
    code, device_id = parse_redirect_url(redirect_url, state)

    service_token = ""
    if input("Приложение конфиденциальное и нужен service_token? [y/N] ").strip().lower() == "y":
        service_token = getpass.getpass("Service token приложения (не отображается): ").strip()

    result = exchange_code(
        client_id=args.client_id, redirect_uri=args.redirect_uri, code=code,
        code_verifier=verifier, device_id=device_id, state=state,
        service_token=service_token,
    )
    if result.get("error") or not result.get("access_token"):
        raise SystemExit(f"Обмен кода не удался: {result}")

    print()
    print("ACCESS_TOKEN (живёт expires_in секунд, дальше нужен refresh):")
    print(result["access_token"])
    print(f"expires_in={result.get('expires_in')} user_id={result.get('user_id')} scope={result.get('scope')}")
    print("REFRESH_TOKEN (сохрани в надёжном месте, сам по себе даёт новые access token):")
    print(result.get("refresh_token", ""))
    print()
    print("Токены вставляй только в Render/private env. Никому не отправляй.")


if __name__ == "__main__":
    main()
