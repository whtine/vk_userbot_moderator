import base64
import hashlib
import json
import os
import sys
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import get_token_code as gtc


class PkceTest(unittest.TestCase):
    def test_verifier_and_challenge(self):
        verifier, challenge = gtc.make_pkce()
        self.assertTrue(43 <= len(verifier) <= 128)
        self.assertRegex(verifier, r"^[A-Za-z0-9_-]+$")
        expected = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
        self.assertEqual(challenge, expected)

    def test_build_url(self):
        url = gtc.build_authorize_url("123", "https://example.com/cb", "messages", "s" * 32, "chal")
        parsed = urllib.parse.urlparse(url)
        self.assertEqual(parsed.netloc, "id.vk.ru")
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(qs["response_type"], ["code"])
        self.assertEqual(qs["client_id"], ["123"])
        self.assertEqual(qs["code_challenge_method"], ["S256"])
        self.assertEqual(qs["redirect_uri"], ["https://example.com/cb"])


class ParseRedirectTest(unittest.TestCase):
    STATE = "x" * 40

    def test_query_params(self):
        url = f"https://example.com/cb?code=abc&device_id=dev1&state={self.STATE}"
        self.assertEqual(gtc.parse_redirect_url(url, self.STATE), ("abc", "dev1"))

    def test_payload_json(self):
        payload = urllib.parse.quote(json.dumps(
            {"code": "code2", "device_id": "dev2", "state": self.STATE}))
        url = f"https://example.com/cb?payload={payload}"
        self.assertEqual(gtc.parse_redirect_url(url, self.STATE), ("code2", "dev2"))

    def test_state_mismatch_rejected(self):
        url = "https://example.com/cb?code=abc&device_id=dev1&state=other"
        with self.assertRaises(ValueError):
            gtc.parse_redirect_url(url, self.STATE)

    def test_error_param_rejected(self):
        url = "https://example.com/cb?error=access_denied&error_description=denied"
        with self.assertRaises(ValueError):
            gtc.parse_redirect_url(url, self.STATE)


class ExchangeTest(unittest.TestCase):
    def test_exchange_posts_form_and_parses_json(self):
        captured = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({
                    "access_token": "AT", "refresh_token": "RT",
                    "expires_in": 3600, "user_id": 42, "scope": "messages",
                }).encode()

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["body"] = urllib.parse.parse_qs(req.data.decode())
            return FakeResp()

        with mock.patch.object(gtc.urllib.request, "urlopen", fake_urlopen):
            result = gtc.exchange_code(
                client_id="123", redirect_uri="https://example.com/cb", code="code1",
                code_verifier="verifier1", device_id="dev1", state="state1")

        self.assertEqual(result["access_token"], "AT")
        self.assertEqual(captured["url"], "https://id.vk.ru/oauth2/auth")
        body = captured["body"]
        self.assertEqual(body["grant_type"], ["authorization_code"])
        self.assertEqual(body["code_verifier"], ["verifier1"])
        self.assertEqual(body["code"], ["code1"])
        self.assertEqual(body["device_id"], ["dev1"])
        self.assertNotIn("service_token", body)


if __name__ == "__main__":
    unittest.main()
