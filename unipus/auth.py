"""身份：Cookie 导入 / 密码登录 / jwt 刷新。"""

from __future__ import annotations

import base64
import json
import re
import time
from typing import Any

import requests

from . import endpoints
from .crypto import encrypt_login_field


class AuthError(Exception):
    """登录相关错误，message 直接展示给用户。"""


# 平台登录错误码 -> 人话
_LOGIN_ERRORS = {
    1506: "需要过滑块验证。请在浏览器里手动登录一次，然后把 Cookie 粘贴回来。",
    1504: "需要图形验证码。请在浏览器里手动登录一次，然后把 Cookie 粘贴回来。",
    1502: "需要图形验证码。请在浏览器里手动登录一次，然后把 Cookie 粘贴回来。",
    1509: "需要图形验证码。请在浏览器里手动登录一次，然后把 Cookie 粘贴回来。",
    1507: "今天这条账号的验证次数已达上限，明天再试，或直接粘 Cookie。",
    1505: "账号或密码不对。",
    1501: "账号或密码不对。",
}


def _b64url_decode(seg: str) -> bytes:
    seg = seg.strip()
    pad = "=" * (-len(seg) % 4)
    return base64.urlsafe_b64decode(seg + pad)


def jwt_claims(jwt: str) -> dict[str, Any]:
    """解 jwt 的 payload（不校验签名，只读 claims）。"""
    try:
        parts = jwt.strip().split(".")
        if len(parts) < 2:
            return {}
        return json.loads(_b64url_decode(parts[1]).decode("utf-8", "replace"))
    except Exception:
        return {}


_COOKIE_KV = re.compile(r"([^=;\s]+)=([^;]*)")


def parse_cookie_input(text: str) -> dict[str, Any]:
    """接受三种输入：

    1. 浏览器扩展导出的 JSON 数组（每个元素有 name/value）
    2. 直接的 Cookie 头字符串：`jwt=xxx; SSOExpireTime=...`
    3. 只给一个 jwt 字符串
    """
    text = (text or "").strip()
    if not text:
        raise AuthError("Cookie 是空的，先粘贴一次。")

    jwt = ""
    expires_at = 0

    if text.startswith("["):
        try:
            items = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AuthError(f"Cookie JSON 解析失败：{exc}") from exc
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            value = str(item.get("value") or "")
            if name == "jwt":
                jwt = value
            if name == "SSOExpireTime" and value.isdigit():
                expires_at = int(value)
    elif text.startswith("{"):
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AuthError(f"Cookie JSON 解析失败：{exc}") from exc
        jwt = str(obj.get("jwt") or obj.get("value") or "")
    elif "=" in text:
        for name, value in _COOKIE_KV.findall(text):
            if name.strip() == "jwt":
                jwt = value.strip()
            if name.strip() == "SSOExpireTime" and value.strip().isdigit():
                expires_at = int(value.strip())
    else:
        jwt = text

    jwt = jwt.strip().strip('"')
    if jwt.count(".") != 2:
        raise AuthError("这段内容里没有找到 jwt（需要以 eyJ 开头的三段式字符串）。")

    claims = jwt_claims(jwt)
    open_id = str(claims.get("openId") or claims.get("open_id") or "")
    if not open_id:
        raise AuthError("jwt 里没有 openId，可能不是 U校园 的登录凭证。")

    return {
        "jwt": jwt,
        "open_id": open_id,
        "exp": int(claims.get("exp") or 0),
        "nickname": str(claims.get("nickname") or ""),
        "phone": str(claims.get("phone") or claims.get("username") or ""),
        "sso_expire": expires_at,
    }


def login_with_password(username: str, password: str, *, timeout: int = 25) -> dict[str, Any]:
    """账号密码登录，返回 jwt / rt / openid。滑块与图形码会翻成中文提示。"""
    if not username or not password:
        raise AuthError("账号和密码都要填。")
    payload = {
        "username": encrypt_login_field(username),
        "password": encrypt_login_field(password),
        "remember": True,
        "service": endpoints.SSO_SERVICE,
    }
    try:
        resp = requests.post(
            endpoints.SSO_PASSWORD_LOGIN,
            json=payload,
            timeout=timeout,
            headers={
                "Content-Type": "application/json",
                "Origin": endpoints.SSO_SERVICE,
                "Referer": f"{endpoints.SSO_SERVICE}/",
                "User-Agent": endpoints.USER_AGENT,
            },
        )
    except requests.RequestException as exc:
        raise AuthError(f"连不上登录服务器：{exc}") from exc

    try:
        body = resp.json()
    except ValueError as exc:
        raise AuthError(f"登录接口返回了非 JSON（HTTP {resp.status_code}）。") from exc

    code = body.get("code")
    rs = body.get("rs") or {}
    if code not in (0, 1, "0", "1") or not rs.get("jwt"):
        try:
            code_int = int(code)
        except (TypeError, ValueError):
            code_int = 0
        msg = _LOGIN_ERRORS.get(code_int) or body.get("msg") or body.get("message") or "登录失败"
        raise AuthError(str(msg))

    jwt = str(rs.get("jwt") or "")
    claims = jwt_claims(jwt)
    return {
        "jwt": jwt,
        "refresh_token": str(rs.get("rt") or ""),
        "open_id": str(rs.get("openid") or claims.get("openId") or ""),
        "exp": int(claims.get("exp") or 0),
        "nickname": str(claims.get("nickname") or ""),
        "phone": str(claims.get("phone") or username),
    }


def refresh_jwt(refresh_token: str, *, timeout: int = 25) -> dict[str, Any]:
    """用 rt 换新 jwt。"""
    if not refresh_token:
        raise AuthError("没有 refresh token，只能重新登录或重新粘 Cookie。")
    try:
        resp = requests.post(
            endpoints.SSO_REFRESH_JWT,
            json={"rt": refresh_token},
            timeout=timeout,
            headers={
                "Content-Type": "application/json",
                "Origin": endpoints.SSO_SERVICE,
                "User-Agent": endpoints.USER_AGENT,
            },
        )
        body = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise AuthError(f"刷新登录态失败：{exc}") from exc

    rs = body.get("rs") or {}
    jwt = str(rs.get("jwt") or "")
    if not jwt:
        raise AuthError(f"刷新登录态失败：{body.get('msg') or body.get('message') or '返回里没有 jwt'}")
    claims = jwt_claims(jwt)
    return {
        "jwt": jwt,
        "refresh_token": str(rs.get("rt") or refresh_token),
        "open_id": str(rs.get("openid") or claims.get("openId") or ""),
        "exp": int(claims.get("exp") or 0),
    }


def humanize_expiry(exp: int) -> str:
    """把 jwt 的过期时间转成人话。"""
    if not exp:
        return "未知"
    left = exp - int(time.time())
    if left <= 0:
        return "已过期"
    hours = left // 3600
    if hours >= 24:
        return f"{hours // 24} 天 {hours % 24} 小时后过期"
    if hours >= 1:
        return f"{hours} 小时后过期"
    return f"{max(left // 60, 1)} 分钟后过期"
