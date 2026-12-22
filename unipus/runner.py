"""刷课执行器：先读计划，再逐个 leaf 直接上报完成，最后回读校验。

实测结论：
- submit 必须带 openId + courseId + version（version 取课程进度的 publish_version），
  少 version 会报 “version is nil”。
- submitType=2（标记已看）对 text / video / task 三类都能把 state.pass 翻成 1，
  不带任何题目作答数据（quesDatas 为空），节点直接判通过，不会生成答题记录。
- 连续提交约 6 次后会开始返回 600001/600002 限频：用 Pacer 的滑动窗口
  （每 cooldown 秒最多 batch_size 个）替代“连续成功 N 个就整队歇”的老办法。
"""

from __future__ import annotations

import json
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import api, store
from .client import Client, PlatformError, RateLimited
from .models import Course, Leaf, Unit


def fmt_seconds(value: float) -> str:
    """把秒数说成「1分05秒」这种人话。"""
    total = max(0, int(round(value)))
    if total < 60:
        return f"{total}s"
    return f"{total // 60}分{total % 60:02d}秒"

LogFn = Callable[[str], None]
ProgressFn = Callable[[dict], None]

# 三档节奏：间隔 / 窗口内提交上限 / 窗口秒数 / 并发路数
MODES: dict[str, dict[str, Any]] = {
    "safe": {
        "label": "安全",
        "delay": (5.0, 9.0),
        "batch": 4,
        "cooldown": 300,
        "workers": 1,
        "min_gap": 8.0,
        "desc": "每个节点间隔 5~9s，每 5 分钟最多上报 4 个，单路串行最稳",
    },
    "standard": {
        "label": "标准",
        "delay": (2.5, 5.0),
        "batch": 5,
        "cooldown": 300,
        "workers": 2,
        "min_gap": 5.0,
        "desc": "间隔 2.5~5s，每 5 分钟最多上报 5 个，两路并发",
    },
    "fast": {
        "label": "激进",
        "delay": (1.2, 2.5),
        "batch": 6,
        "cooldown": 300,
        "workers": 3,
        "min_gap": 3.0,
        "desc": "贴着限频线跑，每 5 分钟最多上报 6 个，三路并发",
    },
}


class Pacer:
    """全局节流：所有线程共用一条提交节奏，撞限频后整队一起停。

    budget_size / window_sec 是滑动窗口上限（实测平台约 5 分钟 6 次）：比原来的
    「连续成功 N 个就整队歇 300 秒」更贴近平台规则——失败、重试、并发抢答都不会
    白白浪费配额。
    """

    def __init__(
        self,
        min_gap: float,
        stop: threading.Event,
        budget_size: int = 0,
        window_sec: float = 300.0,
        log_path: str | os.PathLike[str] | None = None,
    ):
        self.min_gap = max(0.0, min_gap)
        self._stop = stop
        self._lock = threading.Lock()
        self._next_at = 0.0
        self._blocked_until = 0.0
        self._budget_size = max(0, int(budget_size))
        self._window_sec = max(1.0, float(window_sec))
        self._log_path = str(log_path) if log_path else None
        self._sent_at: list[float] = []
        self._load_log()

    def _load_log(self) -> None:
        """从磁盘恢复最近的上报时间：关掉程序再开也不会立刻撞限频。"""
        if not self._log_path:
            return
        try:
            with open(self._log_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            now = time.time()
            times = [float(t) for t in raw if isinstance(t, (int, float))]
            self._sent_at = [t for t in times if now - t < self._window_sec]
        except (OSError, ValueError, TypeError):
            self._sent_at = []

    def _save_log(self) -> None:
        if not self._log_path:
            return
        try:
            path = Path(self._log_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(self._sent_at, fh)
            os.replace(tmp, path)
        except OSError:
            pass

    def wait(self) -> None:
        """等到允许下一次提交，并把这次提交记入滑动窗口。返回即占到一个配额。"""
        while True:
            if self._stop.is_set():
                return
            with self._lock:
                now = time.time()
                target = max(now, self._blocked_until, self._next_at)
                if self._budget_size > 0:
                    cutoff = now - self._window_sec
                    self._sent_at = [t for t in self._sent_at if t > cutoff]
                    if len(self._sent_at) >= self._budget_size:
                        # 最早那条记录滑出窗口后就腾出一个配额
                        target = max(target, self._sent_at[0] + self._window_sec)
                if target <= now + 0.01:
                    self._next_at = now + self.min_gap
                    if self._budget_size > 0:
                        self._sent_at.append(now)
                        self._save_log()
                    return
            # 睡一小段再重新检查；这段时间里可能被别的线程 block / 窗口腾出空位
            self._sleep_until(target)

    def window_left(self) -> float:
        """返回当前窗口还要等多少秒（0 表示立刻可以提交）。"""
        with self._lock:
            now = time.time()
            base = max(now, self._blocked_until, self._next_at)
            if self._budget_size > 0:
                cutoff = now - self._window_sec
                spent = [t for t in self._sent_at if t > cutoff]
                if len(spent) >= self._budget_size:
                    base = max(base, spent[0] + self._window_sec)
            return max(0.0, base - now)

    def block(self, seconds: float) -> None:
        with self._lock:
            self._blocked_until = max(self._blocked_until, time.time() + seconds)

    def _sleep_until(self, target: float) -> None:
        while time.time() < target:
            if self._stop.is_set():
                return
            time.sleep(min(0.3, max(0.02, target - time.time())))


@dataclass
class RunOptions:
    kinds: tuple[str, ...] = ("text", "video", "task")
    unit_ids: list[str] | None = None
    mode: str = "standard"
    delay_min: float = 2.5
    delay_max: float = 5.0
    max_retries: int = 4
    cooldown_sec: int = 300
    skip_passed: bool = True
    dry_run: bool = False
    labels: bool = True
    batch_size: int = 5
    workers: int = 2
    min_gap: float = 5.0
    # 学时仅本地停留计时（平台 submit 不累加 duration，见 _study_dwell 注释）
    # heartbeat_sec 现在只是本地进度日志间隔，不再发任何网络请求
    study: bool = False
    only_study: bool = False
    heartbeat_sec: float = 60.0
    dwell_text: float = 60.0
    dwell_task_base: float = 45.0
    dwell_task_per_question: float = 12.0
    dwell_video_cap: float = 1080.0
    dwell_scale: float = 1.0
    max_leaves: int = 0  # >0 时本次只处理前 N 个待刷节点（分批跑用）

    @classmethod
    def from_mode(cls, mode: str, **kwargs: Any) -> "RunOptions":
        conf = MODES.get(mode) or MODES["standard"]
        opts = cls(
            mode=mode if mode in MODES else "standard",
            delay_min=conf["delay"][0],
            delay_max=conf["delay"][1],
            batch_size=conf["batch"],
            cooldown_sec=conf["cooldown"],
            workers=conf["workers"],
            min_gap=conf["min_gap"],
        )
        for key, value in kwargs.items():
            setattr(opts, key, value)
        return opts



@dataclass
class LeafResult:
    group_id: str
    unit_id: str
    tab_type: str
    strategy: str
    ok: bool
    note: str = ""


@dataclass
class RunResult:
    course_id: str
    results: list[LeafResult] = field(default_factory=list)
    aborted: bool = False
    started_at: float = field(default_factory=time.time)

    @property
    def ok_count(self) -> int:
        return sum(1 for r in self.results if r.ok)

    @property
    def fail_count(self) -> int:
        return sum(1 for r in self.results if not r.ok)

    @property
    def elapsed(self) -> float:
        return time.time() - self.started_at


class Runner:
    def __init__(
        self,
        client: Client,
        *,
        log: LogFn | None = None,
        on_progress: ProgressFn | None = None,
        stop_event: threading.Event | None = None,
    ):
        self.client = client
        self._log = log or (lambda _m: None)
        self._progress = on_progress or (lambda _d: None)
        self._stop = stop_event or threading.Event()
        self.version: Any = 0
        self.pacer: Pacer | None = None
        self._window_log_at = 0.0

    # ---------- 计划 ----------

    def plan(self, course: Course, unit_ids: list[str] | None = None, *, all_units: bool = False) -> list[Unit]:
        """拉整门课的单元与 leaf 状态。all_units=True 时连已刷完的单元也拉叶子（补学时用）。"""
        data = api.course_progress(self.client, course.course_id)
        self.version = data.get("publish_version") or 0
        units_raw = data.get("units") or {}
        self._log(f"课程《{course.short_name}》共 {len(units_raw)} 个单元")
        units: list[Unit] = []
        for idx, (unit_id, info) in enumerate(units_raw.items(), start=1):
            if unit_ids and unit_id not in unit_ids:
                continue
            if not isinstance(info, dict):
                continue
            state = info.get("state") or {}
            try:
                done = int(state.get("pass") or 0) >= 1
            except (TypeError, ValueError):
                done = False
            unit = Unit(unit_id=unit_id)
            unit.label = f"第 {idx} 单元"
            if all_units or not done:
                try:
                    leafs = api.unit_progress(self.client, course.course_id, unit_id)
                    unit.leaves = api.build_leaves(unit_id, leafs)
                except PlatformError as exc:
                    self._log(f"单元 {idx} 进度读取失败：{exc}")
                    continue
            else:
                unit.leaves = []
            units.append(unit)
            self._log(f"  [{idx}/{len(units_raw)}] {unit.display}")
            self._pause(0.4, 1.0)
        return units

    def label_units(self, course: Course, units: list[Unit], limit: int = 40) -> None:
        """给单元补人话标题（取第一个 leaf 的内容标题，拿不到就保留“第 N 单元”）。"""
        for unit in units[:limit]:
            if not unit.leaves or not unit.label.startswith("第 "):
                continue
            for leaf in unit.leaves[:2]:
                try:
                    plain, _raw = api.fetch_content(self.client, course.course_id, leaf.group_id)
                except PlatformError:
                    continue
                text = api.group_label(plain)
                if text:
                    unit.label = text
                    break
                self._pause(0.3, 0.8)

    # ---------- 执行 ----------

    def run(self, course: Course, opts: RunOptions) -> RunResult:
        result = RunResult(course_id=course.course_id)
        units = self.plan(course, opts.unit_ids, all_units=opts.only_study)
        if opts.labels:
            self.label_units(course, units)

        if opts.only_study:
            todo = [
                leaf
                for unit in units
                for leaf in unit.leaves
                if leaf.tab_type in opts.kinds and leaf.passed
            ]
        else:
            todo = [
                leaf
                for unit in units
                for leaf in unit.leaves
                if leaf.tab_type in opts.kinds and not (opts.skip_passed and leaf.passed)
            ]
        total = len(todo)
        self._log(f"待处理 {total} 个节点（类型：{'/'.join(opts.kinds)}）")
        if opts.max_leaves and total > opts.max_leaves:
            todo = todo[: opts.max_leaves]
            total = len(todo)
            self._log(f"本次限制处理前 {total} 个（分批模式）")
        self._progress({"phase": "start", "total": total, "done": 0, "ok": 0, "fail": 0})
        if not todo:
            self._progress({"phase": "finish", "total": 0, "done": 0, "ok": 0, "fail": 0})
            return result

        pacer = Pacer(
            opts.min_gap,
            self._stop,
            budget_size=opts.batch_size,
            window_sec=opts.cooldown_sec,
            log_path=None if opts.dry_run else store.SUBMIT_LOG_FILE,
        )
        self.pacer = pacer
        lock = threading.Lock()
        cursor = {"index": 0}
        workers = max(1, min(opts.workers, total, 4))
        if workers > 1:
            self._log(f"并发 {workers} 路，全局提交间隔 ≥{opts.min_gap:.0f}s")
        if opts.batch_size > 0 and not opts.dry_run:
            self._log(
                f"上报窗口：每 {opts.cooldown_sec}s 最多 {opts.batch_size} 个（滑动窗口）"
            )

        def worker(no: int) -> None:
            while not self._stop.is_set():
                with lock:
                    if cursor["index"] >= total:
                        return
                    index = cursor["index"]
                    cursor["index"] += 1
                leaf = todo[index]
                try:
                    outcome = self._do_leaf(course, leaf, opts)
                except Exception as exc:  # noqa: BLE001 - 单点异常不能拖垮整批
                    outcome = LeafResult(
                        leaf.group_id, leaf.unit_id, leaf.tab_type, "-", False, f"异常：{exc}"
                    )
                with lock:
                    result.results.append(outcome)
                    ok = sum(1 for r in result.results if r.ok)
                    fail = sum(1 for r in result.results if not r.ok)
                    done = len(result.results)
                    self._progress(
                        {
                            "phase": "leaf",
                            "index": index + 1,
                            "total": total,
                            "done": done,
                            "ok": ok,
                            "fail": fail,
                            "current": outcome,
                            "worker": no,
                        }
                    )
                if cursor["index"] < total and not opts.dry_run:
                    self._pause(opts.delay_min, opts.delay_max)

        if workers == 1:
            worker(1)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for no in range(1, workers + 1):
                    pool.submit(worker, no)
        self._progress(
            {
                "phase": "finish",
                "total": total,
                "done": len(result.results),
                "ok": result.ok_count,
                "fail": result.fail_count,
            }
        )
        return result

    def _do_leaf(self, course: Course, leaf: Leaf, opts: RunOptions) -> LeafResult:
        if opts.only_study:
            if opts.dry_run:
                return LeafResult(leaf.group_id, leaf.unit_id, leaf.tab_type, "dry-run", True, "仅预览")
            spent = self._study_dwell(course, leaf, opts)
            return LeafResult(
                leaf.group_id, leaf.unit_id, leaf.tab_type, "study", True, f"补学时 {spent:.0f}s"
            )
        for attempt in range(1, opts.max_retries + 1):
            try:
                if opts.dry_run:
                    return LeafResult(
                        leaf.group_id, leaf.unit_id, leaf.tab_type, "dry-run", True, "仅预览，未提交"
                    )
                # 文本 / 视频走 mark_seen；带题任务要先拼标准答案整卷提交（submitType=1）
                # 只有真正要发 submit 时才占配额，读答案失败不浪费窗口
                if self._stop.is_set():
                    return LeafResult(leaf.group_id, leaf.unit_id, leaf.tab_type, "-", False, "已停止")
                strategy = "mark_seen"
                payload = None
                if leaf.tab_type == "task":
                    try:
                        payload = api.graded_payload(
                            self.client, course.course_id, leaf.group_id, self.version
                        )
                    except RateLimited:
                        raise
                    except PlatformError as exc:
                        # 读内容/答案失败就交给外层重试，不能退回 mark_seen
                        # （任务节点 mark_seen 判不过，还白占一个上报配额）
                        raise PlatformError(f"读取整卷答案失败：{exc}", code=exc.code, body=exc.body) from exc
                if payload is not None:
                    self._wait_turn()
                    if self._stop.is_set():
                        return LeafResult(leaf.group_id, leaf.unit_id, leaf.tab_type, "-", False, "已停止")
                    strategy = "graded"
                    # 整卷被拒时不再退回 mark_seen：任务节点 mark_seen 判不过，
                    # 白占一个上报窗口还可能撞上限频，直接抛出去让上层重试
                    api.submit(self.client, course.course_id, leaf.group_id, payload, version=self.version)
                if payload is None:
                    strategy = "mark_seen" if leaf.tab_type == "task" else strategy
                    self._wait_turn()
                    if self._stop.is_set():
                        return LeafResult(leaf.group_id, leaf.unit_id, leaf.tab_type, "-", False, "已停止")
                    self._submit_mark_seen(course.course_id, leaf.group_id)
                passed = self._verify(course.course_id, leaf)
                if not passed:
                    # 平台偶尔稍后才更新状态，等一拍再复核一次
                    self._pause(0.6, 1.4)
                    passed = self._verify(course.course_id, leaf)
                if passed:
                    if opts.study:
                        self._study_dwell(course, leaf, opts)
                    self._log(f"    √ {leaf.tab_type} {leaf.group_id[:14]} 已通过（{strategy}）")
                    return LeafResult(
                        leaf.group_id, leaf.unit_id, leaf.tab_type, strategy, True
                    )
                self._log(f"    × {leaf.tab_type} {leaf.group_id[:14]} 提交返回成功但状态未变")
                return LeafResult(
                    leaf.group_id,
                    leaf.unit_id,
                    leaf.tab_type,
                    strategy,
                    False,
                    "提交成功但状态未变",
                )
            except RateLimited as exc:
                wait = opts.cooldown_sec + random.uniform(0, 15)
                self._log(f"被限频（{exc}），整队歇 {wait:.0f}s 后重试（{attempt}/{opts.max_retries}）")
                self._progress({"phase": "cooldown", "seconds": wait})
                if self.pacer:
                    # 不在这里单独 sleep：下一轮 _wait_turn 会等全局封禁时间结束
                    self.pacer.block(wait)
                else:
                    self._sleep(wait)
            except PlatformError as exc:
                if attempt >= opts.max_retries:
                    self._log(f"    × {leaf.tab_type} {leaf.group_id[:14]} 出错放弃：{exc}")
                    return LeafResult(
                        leaf.group_id, leaf.unit_id, leaf.tab_type, "-", False, str(exc)
                    )
                wait = 3 * attempt + random.uniform(0, 2)
                self._log(f"出错重试（{attempt}/{opts.max_retries}）：{exc}；{wait:.0f}s 后再来")
                self._sleep(wait)
        self._log(f"    × {leaf.tab_type} {leaf.group_id[:14]} 重试次数用尽")
        return LeafResult(leaf.group_id, leaf.unit_id, leaf.tab_type, "-", False, "重试次数用尽")

    # ---------- 学时 ----------

    def _wait_turn(self) -> None:
        if self.pacer is not None:
            left = self.pacer.window_left()
            now = time.time()
            if left > 5 and now - self._window_log_at > 30:
                self._window_log_at = now
                self._log(f"上报窗口已满，按平台节奏等 {fmt_seconds(left)}")
                self._progress({"phase": "cooldown", "seconds": left})
            self.pacer.wait()

    def _dwell_seconds(self, course: Course, leaf: Leaf, opts: RunOptions) -> float:
        """一个节点该“看”多久：视频取媒体时长，文本固定，答题按题量。"""
        if leaf.tab_type == "text":
            base = opts.dwell_text
        elif leaf.tab_type in ("video", "audio"):
            base = opts.dwell_video_cap
            try:
                plain, _raw = api.fetch_content(self.client, course.course_id, leaf.group_id)
                measured = api.media_duration(plain)
                if measured > 0:
                    base = min(opts.dwell_video_cap, measured)
            except PlatformError:
                pass
        elif leaf.tab_type == "task":
            base = opts.dwell_text
        else:
            base = opts.dwell_text
        return max(0.0, base * opts.dwell_scale)

    def _study_dwell(self, course: Course, leaf: Leaf, opts: RunOptions) -> float:
        """本地停留计时。

        实测 submit（submitType=1/2，带或不带 duration/context）都不会让平台
        的 leaf.duration 变长，上次的“每 60s 重发一次 mark_seen 当心跳”只是
        重复提交，既不涨学时，还把正常提交挤到 503。这里彻底不发请求：
        只按墙钟停留，供界面展示“本地计时”，期间只做本地日志。
        """
        seconds = self._dwell_seconds(course, leaf, opts)
        if seconds <= 2:
            return 0.0
        self._log(f"    本地停留 {seconds:.0f}s（不上报；可随时停止）")
        started = time.time()
        end = started + seconds
        last_log = started
        while not self._stop.is_set():
            left = end - time.time()
            if left <= 0.05:
                break
            self._sleep(min(1.0, left))
            now = time.time()
            left = max(0.0, end - now)
            if now - last_log >= max(1.0, opts.heartbeat_sec) or left <= 0.05:
                last_log = now
                self._progress(
                    {
                        "phase": "study",
                        "group": leaf.group_id,
                        "total": seconds,
                        "left": left,
                    }
                )
                if left > 0.05:
                    self._log(f"    本地停留中，本节点还剩 {fmt_seconds(left)}")
        return max(0.0, time.time() - started)

    def _submit_mark_seen(self, course_id: str, group_id: str) -> dict:
        payload = api.mark_seen_payload(group_id)
        return api.submit(self.client, course_id, group_id, payload, version=self.version)

    def _verify(self, course_id: str, leaf: Leaf) -> bool:
        try:
            leafs = api.unit_progress(self.client, course_id, leaf.unit_id)
        except PlatformError as exc:
            self._log(f"    校验读取失败：{exc}")
            return False
        info = leafs.get(leaf.group_id) or {}
        state = info.get("state") or {}
        try:
            return int(state.get("pass") or 0) >= 1
        except (TypeError, ValueError):
            return False

    # ---------- 小工具 ----------

    def _pause(self, low: float, high: float) -> None:
        if high <= 0:
            return
        self._sleep(random.uniform(max(0.0, low), max(low, high)))

    def _sleep(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            if self._stop.is_set():
                return
            time.sleep(min(0.25, max(0.0, end - time.time())))
