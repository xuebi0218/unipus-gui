"""刷学时（学习时长）：通过 U校园 unipusio 实时时间线会话计时。

已实测（2026-12-16）：
- 网页端学习页会连 wss://ucontent.unipus.cn/unipusio/，命名空间 /userActivities，
  发 start 事件（module=叶子 id、moduleGroup=课程 id、tag1=unit、tag2=微块、tag3 JSON）。
- 服务端按「会话开始 → 结束」的墙钟时间给该叶子的 duration 记秒，回读
  unitTaskSituation 接口可以看到叶子 duration 增加（会话结束后几十秒内入账）。
- 认证 token 就是客户端本地用固定密钥签的 HS256 annotator token（与 HTTP 头同一个）。
- 多路并发不会让总时长翻倍：实测 4 路 30 秒合计约 +36 秒，平台按账号墙钟记账；
  并发只是同时给几个节点记时长。

这里只做「计时会话」，不碰答题 / 提交（那部分在 runner.py）。
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from queue import Empty, Queue
from typing import Any, Callable

import websocket

from . import endpoints
from .client import Client

WS_ORIGIN = "https://ucontent.unipus.cn"
WS_BASE = "wss://ucontent.unipus.cn/unipusio/"
NAMESPACE = "/userActivities"
STUDY_PAGE = "https://ucontent.unipus.cn/_explorationpc_default/pc.html#/{course_id}/"
RECORD_URL = "https://uai.unipus.cn/api/tla/learningDetail/studyRecord/unitTaskSituation"


@dataclass
class StudyLeaf:
    leaf_id: str
    unit_id: str
    tag2: str = ""
    tab_type: str = ""
    name: str = ""
    path: list[str] = field(default_factory=list)


@dataclass
class StudyLeafResult:
    leaf_id: str
    tab_type: str = ""
    name: str = ""
    ok: bool = False
    seconds: float = 0.0
    reason: str = ""

    @property
    def kind_cn(self) -> str:
        return {"text": "文本", "video": "视频", "task": "答题"}.get(self.tab_type, self.tab_type or "节点")


# ---------------- 课程树 / 学时回读 ----------------

def course_tree(client: Client, course_id: str) -> dict[str, Any]:
    """课程结构树（ucontent，明文 JSON 字符串字段 course）。"""
    body = client.get_json(f"{endpoints.BASE_UCONTENT}/course/api/course/{course_id}/default/")
    raw = body.get("course") if isinstance(body, dict) else None
    if not raw:
        for key in ("rt", "value", "data"):
            val = body.get(key) if isinstance(body, dict) else None
            if val:
                raw = val
                break
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def tree_leaves(tree: dict[str, Any]) -> list[StudyLeaf]:
    """把结构树展平成可计时的 group 叶子（跳过 link 等非学习节点）。"""
    out: list[StudyLeaf] = []

    def walk(node: dict[str, Any], path: list[str]) -> None:
        nid = str(node.get("id") or node.get("nodeId") or "")
        p = path + ([nid] if nid else [])
        kids = node.get("children") or []
        if not kids:
            if nid and node.get("role") == "group":
                unit_id = p[0] if p else ""
                # 实测：tag2 = 树路径第 3 层（unit / 一级 / 二级 / ... 的「二级」）
                tag2 = p[2] if len(p) >= 4 else (p[-2] if len(p) >= 2 else unit_id)
                out.append(
                    StudyLeaf(
                        leaf_id=nid,
                        unit_id=unit_id,
                        tag2=tag2,
                        tab_type=str(node.get("tab_type") or ""),
                        name=str(node.get("name") or ""),
                        path=p,
                    )
                )
        else:
            for kid in kids:
                if isinstance(kid, dict):
                    walk(kid, p)

    for unit in tree.get("units") or []:
        if isinstance(unit, dict):
            walk(unit, [])
    return out


def tutorial_id(client: Client, course_id: str) -> str:
    """uai 班级课程里的教程资源 id（学习记录接口的 id 参数）。"""
    body = client.get_json(
        f"{endpoints.BASE_UAI}/api/cmgt/course/getCourseListByStudent", pagesize=100, page=1
    )
    value = body.get("value") if isinstance(body, dict) else None
    value = value if isinstance(value, dict) else {}
    for course in value.get("courseList") or []:
        for res in course.get("courseResourceList") or []:
            if str(res.get("instanceId") or "") == course_id:
                return str(res.get("id") or "")
    return ""


def _walk_group_durations(node: Any, out: dict[str, float]) -> None:
    if isinstance(node, dict):
        if node.get("role") == "group" and node.get("nodeId"):
            try:
                out[str(node["nodeId"])] = float(node.get("duration") or 0)
            except (TypeError, ValueError):
                out[str(node["nodeId"])] = 0.0
        for val in node.values():
            _walk_group_durations(val, out)
    elif isinstance(node, list):
        for item in node:
            _walk_group_durations(item, out)


def read_durations(client: Client, course_id: str, tree: dict[str, Any] | None = None) -> dict[str, float]:
    """回读每个节点的平台学时（秒）：{leaf_id: duration}。读不到时返回 {}。"""
    try:
        info = client.get_json(endpoints.USER_INFO)
        user = (info.get("value") or {}).get("userInfo") or {} if isinstance(info, dict) else {}
        app_uid = str(user.get("appUserId") or "")
        tid = tutorial_id(client, course_id)
        if not app_uid or not tid:
            return {}
        tree = tree or course_tree(client, course_id)
        out: dict[str, float] = {}
        for unit in tree.get("units") or []:
            if not isinstance(unit, dict):
                continue
            uid = str(unit.get("id") or "")
            if not uid:
                continue
            body = client.get_json(
                RECORD_URL,
                nodeId=uid,
                id=tid,
                appUserId=app_uid,
                ssoId=client.open_id,
            )
            value = body.get("value") if isinstance(body, dict) else None
            if isinstance(value, dict):
                _walk_group_durations(value.get("list") or [], out)
        return out
    except Exception:  # noqa: BLE001 读回只是展示，失败不该影响挂机
        return {}


# ---------------- WebSocket 会话 ----------------

def _recv_text(ws, timeout: float = 1.0) -> str | None:
    try:
        msg = ws.recv()
    except websocket.WebSocketTimeoutException:
        return None
    if not msg:
        return ""
    return msg if isinstance(msg, str) else msg.decode("utf-8", "ignore")


def run_study_session(
    client: Client,
    course_id: str,
    leaf: StudyLeaf,
    hold_sec: float,
    stop_event: threading.Event | None = None,
    on_tick: Callable[[float], None] | None = None,
    log: Callable[[str], None] | None = None,
) -> StudyLeafResult:
    """对单个节点开一个计时会话，按墙钟挂机 hold_sec 秒。"""
    stop_event = stop_event or threading.Event()
    result = StudyLeafResult(leaf.leaf_id, leaf.tab_type, leaf.name)
    token = client._annotator()  # noqa: SLF001 包内复用同一个签发逻辑
    url = f"{WS_BASE}?uuid={client.open_id}&token={token}&EIO=3&transport=websocket"
    ws = None
    try:
        ws = websocket.create_connection(
            url,
            timeout=15,
            sslopt={"cert_reqs": 0, "check_hostname": False},
            header=[f"Origin: {WS_ORIGIN}", f"User-Agent: {endpoints.USER_AGENT}"],
        )
        ws.settimeout(1.0)

        # 1) 等 Engine.IO open 包
        deadline = time.time() + 15
        while True:
            if time.time() > deadline:
                result.reason = "握手超时"
                return result
            s = _recv_text(ws)
            if s is None:
                continue
            if s == "":
                result.reason = "连接被关闭"
                return result
            if s.startswith("0"):
                break

        # 2) 加入 /userActivities 命名空间
        ws.send(f"40/userActivities?uuid={client.open_id}&token={token},")
        deadline = time.time() + 15
        joined = False
        while time.time() < deadline:
            s = _recv_text(ws)
            if s is None:
                continue
            if s == "":
                result.reason = "连接被关闭"
                return result
            if s.startswith("40/userActivities"):
                joined = True
                break
        if not joined:
            result.reason = "命名空间加入超时"
            return result

        # 3) start
        tag3 = json.dumps(
            {"microBlock": f"{leaf.unit_id}/{leaf.tag2}", "version": "1", "source": "ucontent"},
            separators=(",", ":"),
            ensure_ascii=False,
        )
        payload = {
            "module": leaf.leaf_id,
            "moduleGroup": course_id,
            "client": "pc",
            "url": STUDY_PAGE.format(course_id=course_id),
            "tag1": leaf.unit_id,
            "tag2": leaf.tag2,
            "tag3": tag3,
            "timer": int(time.time() * 1000),
        }
        ws.send(
            "42/userActivities,0"
            + json.dumps(["start", payload], separators=(",", ":"), ensure_ascii=False)
        )

        # 4) 等 ack
        ack: dict[str, Any] | None = None
        deadline = time.time() + 15
        while time.time() < deadline:
            s = _recv_text(ws)
            if s is None:
                continue
            if s == "":
                result.reason = "等待 ack 时会话被关闭"
                return result
            if s.startswith("43/userActivities,0"):
                try:
                    data = json.loads(s[len("43/userActivities,0"):])
                    ack = data[0] if isinstance(data, list) and data else None
                except ValueError:
                    ack = None
                break
        if not isinstance(ack, dict):
            result.reason = "没有收到 start ack"
            return result
        try:
            code = int(ack.get("code"))
        except (TypeError, ValueError):
            code = -1
        if code != 0:
            result.reason = f"start 被拒：{ack.get('msg') or ack}"
            return result

        # 5) 挂着计时：客户端每 15s 发一次 ping（协议是客户端 2、服务端 3）
        started = time.time()
        last_ping = started
        last_tick = started
        while True:
            if stop_event.is_set():
                result.ok = True
                result.seconds = time.time() - started
                result.reason = "已停止"
                break
            now = time.time()
            if now - started >= hold_sec:
                result.ok = True
                result.seconds = now - started
                break
            if now - last_ping >= 15:
                ws.send("2")
                last_ping = now
            s = _recv_text(ws)
            if s == "":
                result.reason = "会话中途被关闭"
                return result
            if s == "2":  # 服务端 ping，回 pong
                ws.send("3")
            if s is not None and s not in ("3",):
                # ack / r_set / stop_auto 之类的服务端事件：忽略
                pass
            now = time.time()
            if on_tick is not None and now - last_tick >= 1.0:
                last_tick = now
                try:
                    on_tick(max(0.0, hold_sec - (now - started)))
                except Exception:  # noqa: BLE001
                    pass

        # 6) 发 stop 并关闭
        try:
            stop_payload = {
                "module": leaf.leaf_id,
                "moduleGroup": course_id,
                "timer": int(time.time() * 1000),
            }
            ws.send(
                "42/userActivities,1"
                + json.dumps(["stop", stop_payload], separators=(",", ":"), ensure_ascii=False)
            )
            ws.settimeout(0.5)
            _recv_text(ws)
        except Exception:  # noqa: BLE001
            pass
        return result
    except Exception as exc:  # noqa: BLE001
        result.reason = f"{type(exc).__name__}: {exc}"
        return result
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass


@dataclass
class StudyOptions:
    hold_sec: float = 60.0
    workers: int = 1
    retries: int = 1


class StudyRunner:
    """按节点排队开计时会话，可多路同时挂机。"""

    def __init__(
        self,
        client: Client,
        *,
        log: Callable[[str], None] | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        stop_event: threading.Event | None = None,
    ):
        self.client = client
        self.log = log or (lambda _m: None)
        self._progress = on_progress or (lambda _d: None)
        self.stop_event = stop_event or threading.Event()

    def run(self, course_id: str, leaves: list[StudyLeaf], opts: StudyOptions) -> None:
        total = len(leaves)
        self._progress({"phase": "start", "total": total})
        queue: Queue[StudyLeaf] = Queue()
        for leaf in leaves:
            queue.put(leaf)
        lock = threading.Lock()
        workers = max(1, min(8, int(opts.workers or 1)))
        self.log(f"学时挂机：{total} 个节点，每节点 {opts.hold_sec:.0f}s，并发 {workers} 路")

        def worker() -> None:
            while not self.stop_event.is_set():
                try:
                    leaf = queue.get_nowait()
                except Empty:
                    break
                res = self._run_leaf(course_id, leaf, opts)
                with lock:
                    self._progress({"phase": "leaf", "current": res})
                queue.task_done()

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(min(workers, max(1, total)))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    def _run_leaf(self, course_id: str, leaf: StudyLeaf, opts: StudyOptions) -> StudyLeafResult:
        attempts = max(1, int(opts.retries or 1))
        res = StudyLeafResult(leaf.leaf_id, leaf.tab_type, leaf.name)
        for attempt in range(1, attempts + 1):
            self.log(f"  → {leaf.tab_type or 'node'} {leaf.name or leaf.leaf_id}（{leaf.leaf_id}）开始计时 {opts.hold_sec:.0f}s")
            res = run_study_session(
                self.client,
                course_id,
                leaf,
                opts.hold_sec,
                stop_event=self.stop_event,
                on_tick=lambda left, lid=leaf.leaf_id: self._progress({"phase": "study", "left": left, "leaf": lid}),
                log=self.log,
            )
            if res.ok:
                self.log(f"  ✓ {leaf.tab_type or 'node'} {leaf.name or leaf.leaf_id} 计时 {res.seconds:.0f}s")
                return res
            self.log(f"  ✗ {leaf.tab_type or 'node'} {leaf.name or leaf.leaf_id} 计时失败：{res.reason}（{attempt}/{attempts}）")
            if self.stop_event.is_set():
                break
            time.sleep(1.0)
        return res
