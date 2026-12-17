"""界面素材加载与帧动画（鲸鱼娘 IP 素材，统一从 assets/ 读取）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Iterable, Sequence

import customtkinter as ctk
from PIL import Image

_CACHE: dict[tuple[str, int, int], ctk.CTkImage] = {}
_MANIFEST: dict | None = None


def assets_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        cand = Path(base) / "assets"
        if cand.exists():
            return cand
    return Path(__file__).resolve().parent / "assets"


def manifest() -> dict:
    global _MANIFEST
    if _MANIFEST is None:
        path = assets_dir() / "manifest.json"
        if path.exists():
            try:
                _MANIFEST = json.loads(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                _MANIFEST = {}
        else:
            _MANIFEST = {}
    return _MANIFEST


def seq(key: str) -> list[str]:
    """按 manifest 取某个序列的文件名列表。"""
    data = manifest().get(key)
    if isinstance(data, list):
        return [str(x) for x in data]
    return []


def pet_seq(name: str) -> list[str]:
    pets = manifest().get("pet") or {}
    items = pets.get(name)
    if isinstance(items, list):
        return [str(x) for x in items]
    return []


def ctki(name: str, size: tuple[int, int]) -> ctk.CTkImage | None:
    """加载一张素材为 CTkImage，带缓存；缺文件返回 None。"""
    if not name:
        return None
    key = (name, int(size[0]), int(size[1]))
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    path = assets_dir() / name
    if not path.exists():
        return None
    try:
        img = Image.open(path).convert("RGBA")
        ctkimg = ctk.CTkImage(light_image=img, dark_image=img, size=(int(size[0]), int(size[1])))
    except Exception:  # noqa: BLE001
        return None
    _CACHE[key] = ctkimg
    return ctkimg


class FrameAnim:
    """在一个 CTkLabel 上轮播一组帧。"""

    def __init__(self, host, label: ctk.CTkLabel, names: Sequence[str], size: tuple[int, int], interval: int = 180) -> None:
        self.host = host
        self.label = label
        self.size = size
        self.interval = interval
        self.frames: list[ctk.CTkImage] = []
        self.index = 0
        self.job = None
        self._alive = True
        self.set_sequence(names, interval)

    def set_sequence(self, names: Sequence[str], interval: int | None = None) -> None:
        if interval is not None:
            self.interval = interval
        frames: list[ctk.CTkImage] = []
        for name in names:
            img = ctki(name, self.size)
            if img is not None:
                frames.append(img)
        self.frames = frames
        self.index = 0
        if frames:
            try:
                self.label.configure(image=frames[0], text="")
            except Exception:  # noqa: BLE001
                pass
        self._ensure_loop()

    def _ensure_loop(self) -> None:
        if self.job is None and len(self.frames) > 1 and self._alive:
            self.job = self.host.after(self.interval, self._tick)

    def _tick(self) -> None:
        self.job = None
        if not self._alive:
            return
        if self.frames:
            self.index = (self.index + 1) % len(self.frames)
            try:
                self.label.configure(image=self.frames[self.index])
            except Exception:  # noqa: BLE001
                self._alive = False
                return
        if len(self.frames) > 1:
            self.job = self.host.after(self.interval, self._tick)

    def stop(self) -> None:
        self._alive = False
        if self.job is not None:
            try:
                self.host.after_cancel(self.job)
            except Exception:  # noqa: BLE001
                pass
            self.job = None
