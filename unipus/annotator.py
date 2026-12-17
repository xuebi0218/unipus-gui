"""X-Annotator-Auth-Token 本地签发。

平台前端在浏览器里自己用固定密钥签这个 token 再带给服务端，
因此客户端可以本地签出合法 token，不需要服务端配合。
换密钥时改这里的默认值即可（也在设置页可覆盖）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

DEFAULT_KEY = "a824b379f126b8b7aa5e33dee83fb0a05aa7462c"
DEFAULT_ISSUER = "c4f772063dcfa98e9c50"
DEFAULT_AUDIENCE = "edx.unipus.cn"

# 默认有效期一年（毫秒）
ONE_YEAR_MS = 365 * 24 * 3600 * 1000


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def make_annotator_token(
    open_id: str,
    *,
    key: str = DEFAULT_KEY,
    issuer: str = DEFAULT_ISSUER,
    audience: str = DEFAULT_AUDIENCE,
    ttl_ms: int = ONE_YEAR_MS,
    expires_at_ms: int | None = None,
) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = {
        "open_id": open_id,
        "name": "",
        "email": "",
        "administrator": False,
        "exp": expires_at_ms if expires_at_ms is not None else int(time.time() * 1000) + ttl_ms,
        "iss": issuer,
        "aud": audience,
    }
    payload = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}"
    signature = hmac.new(key.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(signature)}"
