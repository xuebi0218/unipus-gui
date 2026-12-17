"""本地存档：账号与设置。全部写在程序目录，不碰系统其他位置。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

if getattr(sys, "frozen", False):
    # 打包成单文件 exe 后 __file__ 指向临时解包目录 _MEIPASS，退出即删；
    # 数据要落在 exe 自己旁边，这样账号和设置下次打开还在。
    DATA_DIR = Path(sys.executable).resolve().parent / "data"
else:
    DATA_DIR = Path(__file__).resolve().parent.parent / "data"
ACCOUNTS_FILE = DATA_DIR / "accounts.json"
CONFIG_FILE = DATA_DIR / "config.json"
SUBMIT_LOG_FILE = DATA_DIR / "submit_log.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "mode": "standard",
    "delay_min": 2.5,
    "delay_max": 5.0,
    "max_retries": 4,
    "cooldown_sec": 300,
    "batch_size": 5,
    "workers": 2,
    "study": False,
    "heartbeat_sec": 60,
    "dwell_scale": 1.0,
    "task_strategy": ["mark_seen"],
    "skip_passed": True,
    "annotator_key": "",
    "annotator_issuer": "",
    "annotator_audience": "",
    "task_mode": "complete",
    "study_hold_min": 1.0,
}


def _read_json(path: Path, default: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(_read_json(CONFIG_FILE, {}) or {})
    # 统一走直接完成上报：旧存档里的作答策略一律覆盖
    cfg["task_strategy"] = ["mark_seen"]
    # 平台 submit 不累加 study duration，旧版默认开着“刷学时”只会白等；迁移为默认关闭
    if not CONFIG_FILE.exists():
        cfg["study"] = False
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    merged = dict(DEFAULT_CONFIG)
    merged.update(cfg or {})
    _write_json(CONFIG_FILE, merged)


def load_accounts() -> list[dict[str, Any]]:
    data = _read_json(ACCOUNTS_FILE, [])
    return data if isinstance(data, list) else []


def save_accounts(accounts: list[dict[str, Any]]) -> None:
    _write_json(ACCOUNTS_FILE, accounts)


def upsert_account(account: dict[str, Any]) -> list[dict[str, Any]]:
    accounts = load_accounts()
    key = account.get("open_id")
    for idx, item in enumerate(accounts):
        if item.get("open_id") == key:
            accounts[idx] = {**item, **account}
            break
    else:
        accounts.append(account)
    save_accounts(accounts)
    return accounts


def remove_account(open_id: str) -> list[dict[str, Any]]:
    accounts = [a for a in load_accounts() if a.get("open_id") != open_id]
    save_accounts(accounts)
    return accounts
