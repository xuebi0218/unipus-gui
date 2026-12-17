"""课程扫描：把「哪些课有没刷完的东西」算清楚，供界面罗列给用户自己选。

只用读接口（course_progress + unit_progress），不会产生任何学习记录。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from . import api
from .client import Client, PlatformError
from .models import Course

KIND_CN = {"text": "文本", "video": "视频", "task": "答题", "other": "其他"}


def norm_kind(tab_type: str) -> str:
    tab = (tab_type or "").lower()
    if "video" in tab:
        return "video"
    if "task" in tab or "exam" in tab or "quiz" in tab:
        return "task"
    if "text" in tab:
        return "text"
    return "other"


@dataclass
class UnitScan:
    unit_id: str
    index: int
    title: str = ""
    total: int = 0
    done: int = 0
    todo: dict[str, int] = field(default_factory=dict)
    leaves: list = field(default_factory=list)

    @property
    def todo_total(self) -> int:
        return sum(self.todo.values())

    @property
    def percent(self) -> float:
        return (self.done / self.total * 100) if self.total else 0.0

    def summary(self) -> str:
        parts = [f"{KIND_CN[k]}{v}" for k, v in self.todo.items() if v]
        return " / ".join(parts) if parts else "已刷完"


@dataclass
class CourseScan:
    course: Course
    units: list[UnitScan] = field(default_factory=list)
    publish_version: Any = None
    error: str = ""

    @property
    def leaf_total(self) -> int:
        return sum(u.total for u in self.units)

    @property
    def leaf_done(self) -> int:
        return sum(u.done for u in self.units)

    @property
    def todo_total(self) -> int:
        return sum(u.todo_total for u in self.units)

    @property
    def percent(self) -> float:
        return (self.leaf_done / self.leaf_total * 100) if self.leaf_total else 0.0

    @property
    def todo_by_kind(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for unit in self.units:
            for kind, count in unit.todo.items():
                out[kind] = out.get(kind, 0) + count
        return {k: out[k] for k in sorted(out) if out[k]}

    def todo_summary(self) -> str:
        parts = [f"{KIND_CN.get(k, k)} {v}" for k, v in self.todo_by_kind.items()]
        return " · ".join(parts) if parts else "已全部完成"

    @property
    def done(self) -> bool:
        return self.todo_total == 0

    def status_text(self) -> str:
        if self.error:
            return f"读取失败：{self.error}"
        if self.done:
            return "已完成，无需再刷"
        return f"待刷 {self.todo_total} 个节点（{self.todo_summary()}）"


def scan_course(client: Client, course: Course, log: Callable[[str], None] | None = None) -> CourseScan:
    """扫一门课：单元数 + 每单元节点数与完成情况。"""
    scan = CourseScan(course=course)
    try:
        data = api.course_progress(client, course.course_id)
    except PlatformError as exc:
        scan.error = str(exc)
        if log:
            log(f"《{course.short_name}》{exc}")
        return scan

    scan.publish_version = data.get("publish_version")
    units_raw = data.get("units") or {}
    for idx, (unit_id, info) in enumerate(units_raw.items(), start=1):
        unit = UnitScan(unit_id=str(unit_id), index=idx)
        title = ""
        if isinstance(info, dict):
            title = str(info.get("title") or info.get("name") or "")
        unit.title = title or f"第 {idx} 单元"
        try:
            leafs = api.unit_progress(client, course.course_id, unit_id)
        except PlatformError as exc:  # 单元级错误不该毁掉整门课
            if log:
                log(f"  单元 {unit.unit_id} 进度读取失败：{exc}")
            leafs = {}
        unit.leaves = api.build_leaves(unit.unit_id, leafs)
        unit.total = len(unit.leaves)
        unit.done = sum(1 for leaf in unit.leaves if leaf.passed)
        for leaf in unit.leaves:
            if leaf.passed:
                continue
            kind = norm_kind(leaf.tab_type)
            unit.todo[kind] = unit.todo.get(kind, 0) + 1
        scan.units.append(unit)
        if log:
            log(f"  {unit.title}：{unit.done}/{unit.total}，{unit.summary()}")
    return scan


def scan_courses(
    client: Client,
    courses: list[Course],
    log: Callable[[str], None] | None = None,
) -> list[CourseScan]:
    out: list[CourseScan] = []
    for course in courses:
        if log:
            log(f"扫描《{course.name or course.course_id}》…")
        out.append(scan_course(client, course, log=log))
    return out
