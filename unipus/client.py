"""HTTP 客户端：统一鉴权头、域名白名单、重试、限频冷却、401 自愈。"""

from __future__ import annotations

import json
import time
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from . import endpoints
from .annotator import make_annotator_token
from .auth import refresh_jwt


class PlatformError(Exception):
    """平台返回了非成功响应。"""

    def __init__(self, message: str, code: Any = None, body: Any = None):
        super().__init__(message)
        self.code = code
        self.body = body


class RateLimited(PlatformError):
    """被限频（600001 / 600002 / “操作过于频繁”）。"""


def _is_rate_limited(body: dict[str, Any]) -> bool:
    msg = str(body.get("msg") or body.get("message") or "")
    code = body.get("code")
    try:
        code_int = int(code)
    except (TypeError, ValueError):
        code_int = None
    return "操作过于频繁" in msg or code_int in (600001, 600002)


class Client:
    """一个账号一个实例。线程内串行使用即可。"""

    def __init__(
        self,
        jwt: str,
        open_id: str,
        *,
        school: str = "10080",
        refresh_token: str = "",
        annotator_key: str | None = None,
        annotator_issuer: str | None = None,
        annotator_audience: str | None = None,
        timeout: int = 25,
        retries: int = 3,
        log: Callable[[str], None] | None = None,
    ):
        self.jwt = jwt
        self.open_id = open_id
        self.school = str(school or "10080")
        self.refresh_token = refresh_token
        self.timeout = timeout
        self.retries = max(1, retries)
        self._log = log or (lambda _msg: None)
        self._annotator_key = annotator_key
        self._annotator_issuer = annotator_issuer
        self._annotator_audience = annotator_audience
        self.session = requests.Session()
        self.request_count = 0
        self.last_rate_limit_at = 0.0

    # ---------- 鉴权头 ----------

    def _annotator(self) -> str:
        kwargs: dict[str, Any] = {}
        if self._annotator_key:
            kwargs["key"] = self._annotator_key
        if self._annotator_issuer:
            kwargs["issuer"] = self._annotator_issuer
        if self._annotator_audience:
            kwargs["audience"] = self._annotator_audience
        return make_annotator_token(self.open_id, **kwargs)

    def headers_for(self, url: str) -> dict[str, str]:
        """只有平台域名才带凭证。"""
        headers = {
            "User-Agent": endpoints.USER_AGENT,
            "Accept": "application/json, text/plain, */*",
        }
        host = (urlparse(url).hostname or "").lower()
        if host in endpoints.PLATFORM_HOSTS:
            headers.update(
                {
                    "u-app-id": endpoints.APP_ID,
                    "u-platform": endpoints.PLATFORM,
                    "appid": endpoints.APPID_FIELD,
                    "origin": endpoints.ORIGIN,
                    "referer": endpoints.REFERER,
                    "u-openid": self.open_id,
                    "x-csrftoken": self.open_id,
                    "u-school": self.school,
                    "x-annotator-auth-token": self._annotator(),
                    "cookie": f"jwt={self.jwt}",
                    "authorization": self.jwt,
                }
            )
        return headers

    # ---------- 请求 ----------

    def request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        kwargs.setdefault("timeout", self.timeout)
        extra_headers = kwargs.pop("headers", None) or {}
        last_error: Exception | None = None
        refreshed = False

        for attempt in range(1, self.retries + 1):
            try:
                resp = self.session.request(
                    method,
                    url,
                    headers={**self.headers_for(url), **extra_headers},
                    **kwargs,
                )
                self.request_count += 1
            except requests.RequestException as exc:
                last_error = exc
                if attempt >= self.retries:
                    break
                wait = attempt * 1.5
                self._log(f"网络异常，{wait:.0f}s 后重试（{attempt}/{self.retries}）：{exc}")
                time.sleep(wait)
                continue

            if resp.status_code == 401 and not refreshed and self.refresh_token:
                refreshed = True
                self._log("登录态过期，正在用 refresh token 续期…")
                data = refresh_jwt(self.refresh_token, timeout=self.timeout)
                self.jwt = data["jwt"]
                if data.get("refresh_token"):
                    self.refresh_token = data["refresh_token"]
                continue

            # 网关 502/503/504 是瞬时故障，按 2s/4s 退避重试，不把 HTML 报错丢给上层
            if resp.status_code in (502, 503, 504) and attempt < self.retries:
                wait = 2.0 * (2 ** (attempt - 1))
                self._log(f"平台临时不可用（HTTP {resp.status_code}），{wait:.0f}s 后重试（{attempt}/{self.retries}）")
                time.sleep(wait)
                continue

            try:
                body = resp.json()
            except ValueError:
                snippet = " ".join(resp.text.split())[:60]
                raise PlatformError(
                    f"HTTP {resp.status_code}，返回不是 JSON：{snippet}"
                ) from None

            if resp.status_code == 401:
                raise PlatformError("登录态已失效，请重新粘贴 Cookie 或重新登录。", body=body)

            if isinstance(body, dict):
                if _is_rate_limited(body):
                    self.last_rate_limit_at = time.time()
                    raise RateLimited(
                        f"平台限频（code={body.get('code')} msg={body.get('msg')}）", body=body
                    )
                code = body.get("code")
                if code is not None:
                    try:
                        code_ok = int(code) in (0, 1)
                    except (TypeError, ValueError):
                        code_ok = True
                    if not code_ok:
                        raise PlatformError(
                            f"接口返回失败（code={code} msg={body.get('msg') or body.get('message')}）",
                            code=code,
                            body=body,
                        )
            return body

        raise PlatformError(f"请求失败：{last_error}")

    def get_json(self, url: str, **params: Any) -> dict[str, Any]:
        return self.request("GET", url, params=params or None)

    def post_json(self, url: str, payload: Any) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False)
        return self.request(
            "POST",
            url,
            data=body.encode("utf-8"),
            headers={**self.headers_for(url), "Content-Type": "application/json;charset=UTF-8"},
        )
