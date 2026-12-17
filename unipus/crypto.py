"""平台用到的两种加密。

1) 内容解密：AES-128-ECB，key = ("1a2b3c4d" + k) 前 16 字节，明文尾部用 \\x00 补齐。
2) 密码登录：AES-128-CBC，key/iv 固定，PKCS7，输出大写 hex。
"""

from __future__ import annotations

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

CONTENT_KEY_PREFIX = "1a2b3c4d"
CONTENT_MAGIC = "unipus."

LOGIN_KEY_HEX = "8AD70B641C024C7ADA2ECD082EC0334F"
LOGIN_IV = bytes(range(1, 17))


def _content_key(k: str) -> bytes:
    return (CONTENT_KEY_PREFIX + (k or ""))[:16].encode("utf-8")


def decrypt_content(content: str, k: str) -> str:
    """把接口返回的 `unipus.<hex>` 解成明文（JSON 数组或 HTML）。"""
    if not content:
        return ""
    hexstr = content[len(CONTENT_MAGIC):] if content.startswith(CONTENT_MAGIC) else content
    hexstr = hexstr.strip()
    if not hexstr:
        return ""
    raw = bytes.fromhex(hexstr)
    if len(raw) % 16:
        raw = raw[: len(raw) - (len(raw) % 16)]
    plain = AES.new(_content_key(k), AES.MODE_ECB).decrypt(raw)
    return plain.rstrip(b"\x00").decode("utf-8", "replace")


def encrypt_login_field(text: str) -> str:
    """把账号 / 密码加密成登录接口要的大写 hex。"""
    cipher = AES.new(bytes.fromhex(LOGIN_KEY_HEX), AES.MODE_CBC, LOGIN_IV)
    return cipher.encrypt(pad(text.encode("utf-8"), 16)).hex().upper()
