# -*- coding: utf-8 -*-
"""Client for SF Express' IUOP dispatch API (SF Global OpenAPI).

Pure Python on purpose - nothing here imports Odoo - so it can be tested against a fake SF gateway.

How SF's dispatch API works (the message layout is the one proven against SF's production
gateway; the code is WoowTech's own):

* ``GET  <host>/openapi/api/token?appKey=..&appSecret=..`` answers a short-lived access token;
* ``POST <host>/openapi/api/dispatch`` carries the order message, encrypted, with the headers
  ``msgType, appKey, token, timestamp, nonce, signature``. The body is the encrypted message
  alone. The answer's ``apiResultData`` is encrypted the same way and holds SF's business result.

The message is  16 random bytes + 4-byte big-endian length + JSON + appKey,  padded to a multiple
of 32 bytes (PKCS7) and encrypted with AES-256-CBC, key = the base64 AES key SF issued and
IV = the first 16 bytes of that key. The signature is the SHA-256 of the sorted
``[token, timestamp, nonce, encrypted message]`` concatenated.

Secrets: SF takes appKey and appSecret as URL parameters and ``requests`` quotes the URL in its
errors, so a network error is re-raised as a bare ``SfClientError`` that names only the kind of
failure and carries no context. Neither headers, bodies nor tokens are ever logged.

The errors are English source text; ``translate`` (the caller passes ``env._``) puts them in the
user's language.
"""
import base64
import hashlib
import json
import logging
import secrets
import string
import threading
import time

import requests
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_logger = logging.getLogger(__name__)

PRODUCTION_URL = "https://api-ifsp.sf.global"
SANDBOX_URL = "https://api-ifsp-sit.sf.global"

MSG_CREATE_ORDER = "IUOP_CREATE_ORDER"
MSG_QUERY_ORDER = "IUOP_QUERY_ORDER"
MSG_CANCEL_ORDER = "IUOP_CANCEL_ORDER"

TOKEN_MARGIN = 60       # a new token is requested this many seconds before the old one expires
LANGUAGE = "zh-HK"      # SF: en, zh-CN, zh-HK (traditional Chinese answers)

# SF invalidates the previous access token whenever a new one is issued, so every client in the
# process shares one per (gateway, appKey) - and fetches it under a lock.
_SHARED_TOKENS = {}
_TOKEN_LOCK = threading.Lock()
PAD_BLOCK = 32          # SF pads to 32 bytes, not AES' own 16


def _source_text(source, *args, **kwargs):
    """Stands in for ``env._`` when no translator is given: the English text, formatted."""
    return source % (args or kwargs) if args or kwargs else source


class SfClientError(Exception):
    """The call could not be made or SF's answer could not be used (never carries a secret)."""


class SfIuopClient:
    def __init__(self, app_key, app_secret, aes_key, sandbox=False, http=requests, clock=time.time,
                 token_cache=None, translate=_source_text):
        self._ = translate
        self.app_key = app_key or ""
        self.app_secret = app_secret or ""
        self._aes_key_text = aes_key or ""
        self._key = self._decode_key(self._aes_key_text)
        self.base_url = SANDBOX_URL if sandbox else PRODUCTION_URL
        self._http = http
        self._clock = clock
        self._tokens = _SHARED_TOKENS if token_cache is None else token_cache

    # ---- operations -------------------------------------------------------------------------

    def create_order(self, order_data):
        return self._dispatch(MSG_CREATE_ORDER, order_data)

    def query_order(self, customer_order_no, customer_code=None):
        body = {"customerOrderNo": customer_order_no}
        if customer_code:
            body["customerCode"] = customer_code
        return self._dispatch(MSG_QUERY_ORDER, body)

    def query_tracking(self, waybill, phone_last_four):
        return self._dispatch('GTS_QUERY_TRACK', {
            'billNoType': '1', 'sfWaybillNoList': [waybill], 'phoneNo': phone_last_four,
        })

    def cancel_order(self, customer_order_no, customer_code, waybill_no=None):
        body = {"customerOrderNo": customer_order_no, "customerCode": customer_code}
        if waybill_no:
            body["sfWaybillNo"] = waybill_no
        return self._dispatch(MSG_CANCEL_ORDER, body)

    # ---- access token -----------------------------------------------------------------------

    def _access_token(self, stale=None):
        """The shared token; a new one when it is about to expire or SF refused ``stale``."""
        key = (self.base_url, self.app_key)
        with _TOKEN_LOCK:
            now = self._clock()
            cached = self._tokens.get(key)
            if cached and cached[0] != stale and now < cached[1] - TOKEN_MARGIN:
                return cached[0]
            reply = self._send(
                self._http.get, "%s/openapi/api/token" % self.base_url, self._("access token request"),
                params={"appKey": self.app_key, "appSecret": self.app_secret}, timeout=30)
            result = self._json(reply, self._("access token request"))
            if str(result.get("apiResultCode")) != "0":
                reason = result.get("apiErrorMsg") or self._("no reason given")
                raise SfClientError(
                    self._("SF refused the access token request: %s", self._mask(reason)))
            data = result.get("apiResultData") or {}
            if not data.get("accessToken"):
                raise SfClientError(
                    self._("SF's answer to the access token request holds no token"))
            self._tokens[key] = (data["accessToken"], now + float(data.get("expireIn") or 7200))
            return data["accessToken"]

    # ---- dispatch ---------------------------------------------------------------------------

    def _dispatch(self, msg_type, body):
        token = self._access_token()
        result = self._post(msg_type, body, token)
        if self._token_refused(result):
            # another process (or system) took a newer token for the same appKey: get it and
            # repeat once - the gateway refused the call, so SF has not processed it
            result = self._post(msg_type, body, self._access_token(stale=token))
        return self._business_result(result)

    def _post(self, msg_type, body, token):
        encrypted = self._encrypt(json.dumps(body, ensure_ascii=False))
        timestamp = str(int(self._clock() * 1000))
        headers = {
            "msgType": msg_type,
            "appKey": self.app_key,
            "token": token,
            "timestamp": timestamp,
            "nonce": timestamp,
            "signature": self._signature(token, timestamp, timestamp, encrypted),
            "lang": LANGUAGE,
            "Content-Type": "application/json;charset=UTF-8",
        }
        _logger.info("[SF] %s", msg_type)
        reply = self._send(
            self._http.post, "%s/openapi/api/dispatch" % self.base_url, self._("%s request", msg_type),
            headers=headers, data=encrypted, timeout=60)
        result = self._json(reply, msg_type)
        _logger.info("[SF] %s answered HTTP %s, apiResultCode %s",
                     msg_type, reply.status_code, result.get("apiResultCode"))
        return result

    @staticmethod
    def _token_refused(result):
        return str(result.get("apiResultCode")) != "0" and \
            "token" in str(result.get("apiErrorMsg") or "").lower()

    def _business_result(self, result):
        """SF's answer as ``{success, code, message, data}``; ``data`` is SF's decrypted business
        result, or ``{"raw_encrypted": ...}`` when it could not be decrypted."""
        code = result.get("apiResultCode")
        if str(code) != "0":
            return {
                "success": False,
                "code": "UNKNOWN" if code in (None, "") else str(code),
                "message": self._mask(result.get("apiErrorMsg") or result.get("message")
                                      or self._("Unknown error")),
                "data": result.get("apiResultData") or {},
            }
        encrypted = result.get("apiResultData")
        data = {}
        if encrypted:
            try:
                data = json.loads(self._decrypt(encrypted))
            except Exception:  # noqa: BLE001 - whatever the reason, the answer is unusable
                _logger.warning("[SF] An answer could not be decrypted")
                data = {"raw_encrypted": encrypted}
        return {"success": True, "code": "0", "message": "success", "data": data}

    # ---- transport helpers ------------------------------------------------------------------

    def _send(self, method, url, what, **kwargs):
        try:
            return method(url, **kwargs)
        except requests.exceptions.RequestException as error:
            # not str(error), and no chaining: requests quotes the URL, and the token request
            # carries the appKey and appSecret in it
            raise SfClientError(self._(
                "%(request)s failed (%(error)s)", request=what, error=type(error).__name__)) from None

    def _json(self, reply, what):
        try:
            return reply.json()
        except ValueError:
            raise SfClientError(self._(
                "%(request)s: SF answered with something that is not JSON (HTTP %(status)s)",
                request=what, status=reply.status_code)) from None

    def _mask(self, text):
        text = str(text)
        for secret in (self.app_secret, self.app_key, self._aes_key_text):
            if secret:
                text = text.replace(secret, "***")
        return text

    # ---- crypto -----------------------------------------------------------------------------

    def _decode_key(self, aes_key):
        try:
            key = base64.b64decode(aes_key.rstrip("=") + "=")
        except ValueError:      # binascii.Error is a ValueError
            key = b""
        if len(key) != 32:
            raise SfClientError(self._(
                "The AES Key must be the 43-character key SF issued (it stands for 32 bytes)"))
        return key

    def _cipher(self):
        return Cipher(algorithms.AES(self._key), modes.CBC(self._key[:16]), backend=default_backend())

    def _encrypt(self, message):
        message = message.encode("utf-8")
        alphabet = string.ascii_letters + string.digits
        prefix = "".join(secrets.choice(alphabet) for _ in range(16)).encode("ascii")
        raw = prefix + len(message).to_bytes(4, "big") + message + self.app_key.encode("utf-8")
        padding = PAD_BLOCK - len(raw) % PAD_BLOCK
        raw += bytes([padding]) * padding
        encryptor = self._cipher().encryptor()
        return base64.b64encode(encryptor.update(raw) + encryptor.finalize()).decode("ascii")

    def _decrypt(self, ciphertext):
        decryptor = self._cipher().decryptor()
        raw = decryptor.update(base64.b64decode(ciphertext)) + decryptor.finalize()
        padding = raw[-1]
        if not 1 <= padding <= PAD_BLOCK:
            raise ValueError("bad padding")
        raw = raw[:-padding]
        length = int.from_bytes(raw[16:20], "big")
        return raw[20:20 + length].decode("utf-8")

    @staticmethod
    def _signature(token, timestamp, nonce, encrypted):
        joined = "".join(sorted([token, timestamp, nonce, encrypted]))
        return hashlib.sha256(joined.encode("utf-8")).hexdigest()
