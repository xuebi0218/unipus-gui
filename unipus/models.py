"""轻量数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Course:
    course_id: str
    name: str = ""
    class_id: str = ""
    curricula_id: str = ""
    group_label: str = ""

    @property
    def short_name(self) -> str:
        if self.name:
            return self.name
        parts = self.course_id.split("+")
        return parts[1] if len(parts) > 1 else self.course_id


@dataclass
class Leaf:
    group_id: str
    unit_id: str
    tab_type: str
    passed: bool = False
    required: bool = False
    min_score_pct: int = 0
    duration: int = 0
    label: str = ""

    @property
    def kind_cn(self) -> str:
        return {"text": "文本", "video": "视频", "task": "答题"}.get(self.tab_type, self.tab_type)


@dataclass
class Unit:
    unit_id: str
    label: str = ""
    leaves: list[Leaf] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.leaves)

    @property
    def done(self) -> int:
        return sum(1 for leaf in self.leaves if leaf.passed)

    @property
    def todo(self) -> int:
        return self.total - self.done

    @property
    def display(self) -> str:
        name = self.label or f"单元 {self.unit_id[-6:]}"
        pct = int(self.done * 100 / self.total) if self.total else 0
        return f"{name} · {pct}% · {self.todo} 待完成"
