# -*- coding: utf-8 -*-
"""Seam 6 - the SF client: encryption, signing, token handling, errors and what it logs.

The client talks to a FAKE SF gateway. The gateway decrypts with pycryptodome - a different AES
library from the one the client uses - written straight from SF's documented message layout, so
the expected values do not come from the code under test.
"""
import base64
import hashlib
import importlib.util
import json
import pathlib
import traceback
import unittest
from types import SimpleNamespace

import requests

try:
    from odoo.tests import BaseCase
except ImportError:     # the pure runner: no Odoo on the path
    BaseCase = unittest.TestCase

try:
    from Crypto.Cipher import AES
except ImportError:     # pycryptodome is only needed by this test, not by the module
    AES = None

_PATH = pathlib.Path(__file__).resolve().parents[1] / "models" / "sf_client.py"
_spec = importlib.util.spec_from_file_location("sf_client", _PATH)
sf_client = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sf_client)

# Obviously fake credentials. SF's AES key is 43 base64 characters standing for 32 bytes.
TEST_APP_KEY = "TEST-APP-KEY"
TEST_APP_SECRET = "TEST-APP-SECRET"
TEST_AES_KEY = base64.b64encode(bytes(range(32))).decode().rstrip("=")

ORDER = {"customerOrderNo": "WH/OUT/00001", "receiverInfo": {
    "contact": "王小明", "address": "台北市內湖區陽光街92巷31號1樓"}}


def sf_decrypt(ciphertext):
    """SF's side: AES-256-CBC, IV = key[:16], PKCS7 padding to 32 bytes, then
    16 random bytes + 4-byte big-endian length + message + appKey."""
    key = base64.b64decode(TEST_AES_KEY + "=")
    raw = AES.new(key, AES.MODE_CBC, key[:16]).decrypt(base64.b64decode(ciphertext))
    raw = raw[:-raw[-1]]
    length = int.from_bytes(raw[16:20], "big")
    return raw[20:20 + length].decode("utf-8"), raw[20 + length:].decode("utf-8"), raw[:16]


def sf_encrypt(message):
    key = base64.b64decode(TEST_AES_KEY + "=")
    raw = b"R" * 16 + len(message.encode("utf-8")).to_bytes(4, "big") + message.encode("utf-8") \
        + TEST_APP_KEY.encode("utf-8")
    pad = 32 - len(raw) % 32
    raw += bytes([pad]) * pad
    return base64.b64encode(AES.new(key, AES.MODE_CBC, key[:16]).encrypt(raw)).decode()


class Reply:
    """What requests returns: ``payload`` None stands for a gateway error page, not JSON."""

    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.text = "<html>Bad gateway</html>" if payload is None else json.dumps(payload)

    def json(self):
        if self._payload is None:
            raise ValueError("not JSON")
        return self._payload


class FakeSfGateway:
    """Hands out access tokens and answers encrypted dispatch calls; remembers what it was sent."""

    def __init__(self):
        self.token = "TOKEN-1"
        self.expire_in = 7200
        self.refuse_token = None
        self.token_calls, self.posts, self.answers = [], [], []

    def get(self, url, params=None, timeout=None):
        self.token_calls.append(SimpleNamespace(url=url, params=params, timeout=timeout))
        if self.refuse_token:
            return Reply({"apiResultCode": "A1001", "apiErrorMsg": self.refuse_token})
        return Reply({"apiResultCode": 0, "apiResultData": {
            "accessToken": self.token, "expireIn": self.expire_in}})

    def post(self, url, headers=None, data=None, timeout=None):
        plaintext, trailer, prefix = sf_decrypt(data)
        self.posts.append(SimpleNamespace(
            url=url, headers=headers, body=data, plaintext=plaintext, trailer=trailer,
            prefix=prefix, timeout=timeout))
        answer = self.answers.pop(0) if self.answers else {"success": True, "code": "0", "data": {}}
        if isinstance(answer, Reply):
            return answer
        return Reply({"apiResultCode": 0,
                      "apiResultData": sf_encrypt(json.dumps(answer, ensure_ascii=False))})


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class TestSfClient(BaseCase):
    def setUp(self):
        super().setUp()
        if AES is None:
            self.skipTest("pycryptodome is needed by this test's fake gateway")
        self.gateway = FakeSfGateway()
        self.clock = Clock()
        self.tokens = {}

    def client(self, **overrides):
        values = dict(app_key=TEST_APP_KEY, app_secret=TEST_APP_SECRET, aes_key=TEST_AES_KEY,
                      http=self.gateway, clock=self.clock, token_cache=self.tokens)
        values.update(overrides)
        return sf_client.SfIuopClient(**values)

    def test_a_request_is_encrypted_signed_and_its_answer_decrypted(self):
        self.gateway.answers.append(
            {"success": True, "code": "0", "data": {"sfWaybillNo": "SF1000000001"}})

        result = self.client().create_order(ORDER)

        post = self.gateway.posts[0]
        self.assertEqual(post.headers["msgType"], "IUOP_CREATE_ORDER")
        self.assertEqual(post.headers["appKey"], TEST_APP_KEY)
        self.assertEqual(post.headers["token"], "TOKEN-1")
        self.assertEqual(post.headers["lang"], "zh-HK")       # SF: en / zh-CN / zh-HK
        # SF verifies sha256 over the sorted [token, timestamp, nonce, encrypted body]
        parts = sorted([post.headers["token"], post.headers["timestamp"], post.headers["nonce"],
                        post.body])
        self.assertEqual(post.headers["signature"],
                         hashlib.sha256("".join(parts).encode("utf-8")).hexdigest())
        # SF pads to a multiple of 32 bytes, not AES' own 16
        self.assertEqual(len(base64.b64decode(post.body)) % 32, 0)
        # the first block decrypts to the 16 random characters only with IV = the key's first 16
        # bytes (CBC lets a wrong IV spoil nothing but that block, which SF throws away)
        self.assertEqual(len(post.prefix), 16)
        self.assertTrue(post.prefix.isalnum())
        # what SF decrypts is our JSON, Chinese kept as it is, followed by the appKey
        self.assertEqual(json.loads(post.plaintext), ORDER)
        self.assertIn("王小明", post.plaintext)
        self.assertEqual(post.trailer, TEST_APP_KEY)
        self.assertTrue(result["success"])
        self.assertEqual(result["data"], {
            "success": True, "code": "0", "data": {"sfWaybillNo": "SF1000000001"}})

    def test_the_environment_decides_the_endpoint_and_the_token_request_carries_the_keys(self):
        self.client().create_order(ORDER)
        self.client(sandbox=True).create_order(ORDER)

        production, sandbox = self.gateway.posts
        self.assertEqual(production.url, "https://api-ifsp.sf.global/openapi/api/dispatch")
        self.assertEqual(sandbox.url, "https://api-ifsp-sit.sf.global/openapi/api/dispatch")
        token_request = self.gateway.token_calls[0]
        self.assertEqual(token_request.url, "https://api-ifsp.sf.global/openapi/api/token")
        self.assertEqual(token_request.params,
                         {"appKey": TEST_APP_KEY, "appSecret": TEST_APP_SECRET})

    def test_each_operation_has_its_own_message_type_and_fields(self):
        client = self.client()

        client.query_order("WH/OUT/00001", "CUSTOMER-1")
        client.query_order("WH/OUT/00001")
        client.cancel_order("WH/OUT/00001", "CUSTOMER-1", "SF1000000001")
        client.cancel_order("WH/OUT/00001", "CUSTOMER-1")

        query, query_alone, cancel, cancel_alone = self.gateway.posts
        self.assertEqual(query.headers["msgType"], "IUOP_QUERY_ORDER")
        self.assertEqual(json.loads(query.plaintext),
                         {"customerOrderNo": "WH/OUT/00001", "customerCode": "CUSTOMER-1"})
        self.assertEqual(json.loads(query_alone.plaintext), {"customerOrderNo": "WH/OUT/00001"})
        self.assertEqual(cancel.headers["msgType"], "IUOP_CANCEL_ORDER")
        self.assertEqual(json.loads(cancel.plaintext), {
            "customerOrderNo": "WH/OUT/00001", "customerCode": "CUSTOMER-1",
            "sfWaybillNo": "SF1000000001"})
        self.assertEqual(json.loads(cancel_alone.plaintext), {
            "customerOrderNo": "WH/OUT/00001", "customerCode": "CUSTOMER-1"})

    def test_the_access_token_is_reused_until_shortly_before_it_expires(self):
        client = self.client()

        client.create_order(ORDER)
        self.clock.now += 7200 - 61          # one second more than the 60 s safety margin to spare
        client.create_order(ORDER)
        self.assertEqual(len(self.gateway.token_calls), 1)

        self.clock.now += 2                  # now inside the margin: ask for a new one
        self.gateway.token = "TOKEN-2"
        client.create_order(ORDER)
        self.assertEqual(len(self.gateway.token_calls), 2)
        self.assertEqual(self.gateway.posts[-1].headers["token"], "TOKEN-2")

    def test_clients_of_one_process_share_the_access_token(self):
        # SF: a new token makes the old one invalid, so every client asking for its own would
        # knock out the others
        self.client().create_order(ORDER)
        self.client().create_order(ORDER)

        self.assertEqual(len(self.gateway.token_calls), 1)
        self.assertEqual([post.headers["token"] for post in self.gateway.posts], ["TOKEN-1"] * 2)

    def test_a_token_sf_no_longer_accepts_is_replaced_once_and_the_call_repeated(self):
        self.gateway.answers.append(
            Reply({"apiResultCode": "A1004", "apiErrorMsg": "token is invalid or expired"}))
        self.gateway.answers.append({"success": True, "code": "0", "data": {"sfWaybillNo": "SF1"}})

        result = self.client().create_order(ORDER)

        self.assertTrue(result["success"])
        self.assertEqual(len(self.gateway.token_calls), 2)   # a fresh token was fetched ...
        self.assertEqual(len(self.gateway.posts), 2)         # ... and the call made once more

    def test_a_second_refusal_is_reported_not_retried_forever(self):
        refusal = Reply({"apiResultCode": "A1004", "apiErrorMsg": "token is invalid"})
        self.gateway.answers.extend([refusal, refusal, refusal])

        result = self.client().create_order(ORDER)

        self.assertFalse(result["success"])
        self.assertEqual(len(self.gateway.posts), 2)        # the first try and one repeat

    def test_a_refusal_that_is_not_about_the_token_is_not_repeated(self):
        self.gateway.answers.append(Reply({"apiResultCode": "A1006", "apiErrorMsg": "signature invalid"}))

        self.client().create_order(ORDER)

        self.assertEqual(len(self.gateway.posts), 1)

    def test_a_call_sf_refuses_is_reported_with_its_code_and_message(self):
        self.gateway.answers.append(
            Reply({"apiResultCode": "A1006", "apiErrorMsg": "signature invalid"}))

        result = self.client().create_order(ORDER)

        self.assertFalse(result["success"])
        self.assertEqual(result["code"], "A1006")
        self.assertEqual(result["message"], "signature invalid")

    def test_a_refused_token_request_raises_with_sfs_reason(self):
        self.gateway.refuse_token = "appKey or appSecret invalid"

        with self.assertRaises(sf_client.SfClientError) as caught:
            self.client().create_order(ORDER)

        self.assertIn("appKey or appSecret invalid", str(caught.exception))
        self.assertEqual(self.gateway.posts, [])

    def test_an_answer_that_cannot_be_decrypted_is_flagged_not_guessed(self):
        self.gateway.answers.append(Reply({"apiResultCode": 0, "apiResultData": "bm90IGVuY3J5cHRlZA=="}))

        result = self.client().create_order(ORDER)

        self.assertTrue(result["success"])      # SF accepted the call ...
        self.assertEqual(result["data"], {"raw_encrypted": "bm90IGVuY3J5cHRlZA=="})   # ... unreadable

    def test_a_gateway_error_page_is_not_mistaken_for_an_answer(self):
        self.gateway.answers.append(Reply(None, status=502))

        with self.assertRaises(sf_client.SfClientError) as caught:
            self.client().create_order(ORDER)

        self.assertIn("502", str(caught.exception))

    def test_a_network_error_never_carries_the_credentials_not_even_in_the_chain(self):
        leak = ("HTTPSConnectionPool(host='api-ifsp.sf.global'): Max retries exceeded with url: "
                "/openapi/api/token?appKey=%s&appSecret=%s" % (TEST_APP_KEY, TEST_APP_SECRET))

        def refusing(*args, **kwargs):
            raise requests.exceptions.ConnectionError(leak)

        for broken in (SimpleNamespace(get=refusing, post=self.gateway.post),      # token request
                       SimpleNamespace(get=self.gateway.get, post=refusing)):      # dispatch
            with self.assertRaises(sf_client.SfClientError) as caught:
                self.client(http=broken).create_order(ORDER)

            shown = str(caught.exception) + "".join(traceback.format_exception(caught.exception))
            for secret in (TEST_APP_KEY, TEST_APP_SECRET, TEST_AES_KEY):
                self.assertNotIn(secret, shown)
            self.assertIn("ConnectionError", shown)       # the kind of failure is still told

    def test_a_malformed_aes_key_is_refused_before_any_request(self):
        for bad in ("", "too-short", base64.b64encode(bytes(16)).decode().rstrip("=")):
            with self.assertRaises(sf_client.SfClientError, msg=repr(bad)):
                self.client(aes_key=bad)
        self.assertEqual(self.gateway.token_calls, [])

    def test_nothing_secret_or_personal_is_logged(self):
        with self.assertLogs(level="DEBUG") as logged:
            self.client().create_order(ORDER)

        everything = "\n".join(logged.output)
        post = self.gateway.posts[0]
        for private in ("TOKEN-1", TEST_APP_SECRET, TEST_AES_KEY, post.headers["signature"],
                        post.body, "王小明", "陽光街", "WH/OUT/00001"):
            self.assertNotIn(private, everything)
