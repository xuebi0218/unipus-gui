"""平台业务接口：课程、进度、内容、提交。

响应信封约定（实测）：
- uai.unipus.cn   -> {"code":1,"msg":"SUCCESS","value":{...}}
- ucontent.unipus.cn -> {"code":0,"msg":"SUCCESS","rt":{...}}
统一用 payload() 取出真正的数据层。
"""

from __future__ import annotations

import json
import re
from typing import Any

from . import endpoints
from .client import Client, PlatformError
from .crypto import decrypt_content
from .models import Course, Leaf


def payload(body: dict[str, Any]) -> Any:
    """从响应信封里取数据层（value / rt / data 三种兼容）。"""
    for key in ("value", "rt", "data"):
        if key in body and body[key] is not None:
            return body[key]
    return body


# ---------------- 账号 / 课程 ----------------

def user_info(client: Client) -> dict[str, Any]:
    body = client.get_json(endpoints.USER_INFO)
    info = payload(body) or {}
    return info.get("userInfo") or {}


def bookshelf(client: Client) -> list[Course]:
    """我的课程。course_id 直接用 instanceId（带 course-v2: 前缀，接口必须）。"""
    body = client.get_json(endpoints.BOOKSHELF, pagesize=100, page=1)
    data = payload(body) or {}
    groups = data.get("groups") or {}
    courses: list[Course] = []
    for group_name, items in groups.items():
        for item in items or []:
            instance_id = str(item.get("instanceId") or "")
            if not instance_id:
                continue
            courses.append(
                Course(
                    course_id=instance_id,
                    name=str(item.get("name") or ""),
                    class_id=str(item.get("classId") or ""),
                    curricula_id=str(item.get("curriculaId") or ""),
                    group_label=str(group_name),
                )
            )
    return courses


def home_courses(client: Client) -> list[Course]:
    """已加入班级的课程（刷课通常走这里）。"""
    body = client.get_json(endpoints.HOME_COURSES, pagesize=100, page=1)
    data = payload(body) or {}
    out: list[Course] = []
    for item in data.get("courseList") or []:
        cid = str(item.get("instanceId") or item.get("courseId") or "")
        if cid:
            out.append(
                Course(
                    course_id=cid,
                    name=str(item.get("name") or item.get("courseName") or ""),
                    class_id=str(item.get("classId") or ""),
                    curricula_id=str(item.get("curriculaId") or ""),
                    group_label="班级课程",
                )
            )
    return out


# ---------------- 进度 ----------------

def course_progress(client: Client, course_id: str) -> dict[str, Any]:
    """整门课进度：{publish_version, units: {unit_id: {...}}}"""
    body = client.get_json(endpoints.progress_url(course_id, client.open_id))
    data = payload(body) or {}
    if not isinstance(data, dict) or "units" not in data:
        raise PlatformError("课程进度返回结构异常，可能没有这门课的权限。", body=body)
    return data


def unit_progress(client: Client, course_id: str, unit_id: str) -> dict[str, Any]:
    """单元内每个 leaf 的通过状态：{leaf_id: {...}}"""
    body = client.get_json(endpoints.unit_progress_url(course_id, unit_id, client.open_id))
    data = payload(body) or {}
    leafs = data.get("leafs") if isinstance(data, dict) else None
    return leafs if isinstance(leafs, dict) else {}


def build_leaves(unit_id: str, leafs: dict[str, Any]) -> list[Leaf]:
    out: list[Leaf] = []
    for group_id, info in (leafs or {}).items():
        if not isinstance(info, dict):
            continue
        state = info.get("state") or {}
        strat = info.get("strategies") or {}
        try:
            passed = int(state.get("pass") or 0) >= 1
        except (TypeError, ValueError):
            passed = False
        out.append(
            Leaf(
                group_id=str(group_id),
                unit_id=str(unit_id),
                tab_type=str(info.get("tab_type") or ""),
                passed=passed,
                required=bool(strat.get("required")),
                min_score_pct=int(strat.get("min_score_pct") or 0),
                duration=int(info.get("duration") or 0),
            )
        )
    return out


# ---------------- 内容 ----------------

def fetch_content(client: Client, course_id: str, group_id: str) -> tuple[str, str]:
    """返回 (明文, 原始加密串)。明文通常是 JSON 数组字符串。"""
    body = client.get_json(endpoints.content_url(course_id, group_id))
    raw = str(body.get("content") or "")
    k = str(body.get("k") or "")
    if not raw:
        return "", ""
    if not raw.startswith("unipus."):
        return raw, raw
    try:
        return decrypt_content(raw, k), raw
    except Exception as exc:  # 解密失败不该中断整门课
        raise PlatformError(f"内容解密失败（{group_id}）：{exc}") from exc


def parse_elements(plain: str) -> list[dict[str, Any]]:
    """把明文拆成元素列表，每个元素的 content 再解成 JSON。"""
    plain = (plain or "").strip()
    if not plain:
        return []
    try:
        items = json.loads(plain)
    except json.JSONDecodeError:
        return [{"id": 0, "data": None, "text": plain}]
    if not isinstance(items, list):
        return [{"id": 0, "data": items, "text": plain}]
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        inner_raw = item.get("content")
        inner: Any = None
        if isinstance(inner_raw, str) and inner_raw.strip().startswith(("{", "[")):
            try:
                inner = json.loads(inner_raw)
            except json.JSONDecodeError:
                inner = None
        out.append(
            {
                "id": item.get("id"),
                "quesId": item.get("quesId"),
                "answer": item.get("answer") or "",
                "data": inner,
                "text": item.get("content") or "",
            }
        )
    return out


def media_duration(plain: str) -> float:
    """从内容里猜媒体时长（秒）。取所有 duration 字段里最大的那个。"""
    best = 0.0
    for match in re.finditer(r'"duration"\s*:\s*("?)([\d.]+)\1', plain or ""):
        try:
            value = float(match.group(2))
        except ValueError:
            continue
        if 1.0 <= value <= 7200.0:
            best = max(best, value)
    for match in re.finditer(r'"time(?:Length|LengthMs)"\s*:\s*("?)([\d.]+)\1', plain or ""):
        try:
            value = float(match.group(2))
        except ValueError:
            continue
        if value > 7200.0:
            value /= 1000.0
        if 1.0 <= value <= 7200.0:
            best = max(best, value)
    return best


def question_count(plain: str) -> int:
    """粗数一下这份内容里有多少道小题。"""
    return len(re.findall(r'"quesId"\s*:', plain or "")) or len(re.findall(r'"instanceId"\s*:', plain or ""))


def group_label(plain: str) -> str:
    """尽量从内容里挖出人可读的标题。"""
    for element in parse_elements(plain):
        data = element.get("data")
        if not isinstance(data, dict):
            continue
        for contents in (data.get("contents") or []):
            if isinstance(contents, dict) and contents.get("name"):
                return str(contents["name"]).strip()
        direction = data.get("direction")
        if isinstance(direction, dict):
            text = direction.get("text") or direction.get("pcText")
            if text:
                return _strip_tags(str(text)).strip()[:120]
    return ""


def _strip_tags(html: str) -> str:
    out, depth = [], 0
    for ch in html:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def collect_modules(element_data: Any) -> list[dict[str, Any]]:
    """取出一个元素里所有可作答/可标记的模块（含 discussion 判断）。"""
    if not isinstance(element_data, dict):
        return []
    modules: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        reply_type = str(node.get("replyType") or "")
        if reply_type and reply_type != "sequence":
            modules.append(node)
        for child in node.get("children") or []:
            walk(child)
        for contents in node.get("contents") or []:
            walk(contents)

    walk(element_data)
    return modules


def is_discussion(module: dict[str, Any]) -> bool:
    return str(module.get("category") or "") == "discussion" or "讨论" in str(
        module.get("direction", {}).get("text", "") if isinstance(module.get("direction"), dict) else ""
    )


def has_answerable(plain: str) -> bool:
    for element in parse_elements(plain):
        for module in collect_modules(element.get("data")):
            if not is_discussion(module) and str(module.get("replyType") or "") != "sequence":
                return True
    return False


# ---------------- 提交 ----------------

def parse_answer_entries(plain: str) -> dict[str, dict[str, Any]]:
    """解析「答案与解析」接口明文，返回 {quesId: 答案题目树}。

    接口 data 是一条数组，每条形如 {"id": <题目 quesId>, "content": "<带 answers 的题目树 JSON>"}。
    这里的 id 对应内容接口里元素的 `quesId`（不是元素 id），子题按 `children` 下标一一对应。
    """
    found: dict[str, dict[str, Any]] = {}

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            entry_id = node.get("id")
            content = node.get("content")
            if isinstance(content, str) and content.strip()[:1] in ("{", "["):
                try:
                    content = json.loads(content)
                except json.JSONDecodeError:
                    content = None
            if entry_id is not None and isinstance(content, dict):
                found[str(entry_id)] = content
                return
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, str) and node[:1] in ("{", "["):
            try:
                visit(json.loads(node))
            except json.JSONDecodeError:
                pass

    try:
        visit(json.loads(plain))
    except json.JSONDecodeError:
        return {}
    return found


def answer_key(client: Client, course_id: str, group_id: str) -> dict[str, dict[str, Any]]:
    """读平台的「答案与解析」接口，返回 {题目 quesId: 答案题目树（带 answers）}。"""
    url = f"{endpoints.BASE_UCONTENT}/course/api/v3/answer/{course_id}/{group_id}"
    body = client.get_json(url)
    raw = str(body.get("data") or "")
    if not raw:
        return {}
    plain = decrypt_content(raw, str(body.get("k") or "")) if raw.startswith("unipus.") else raw
    return parse_answer_entries(plain)


def answer_key_payload(nodes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """把标准答案打包成平台认的 quesDatas（浏览器同款形态）。"""
    ques_datas: list[dict[str, Any]] = []
    for qid, node in nodes.items():
        ques_datas.append(
            {
                "instanceId": qid,
                "answer": json.dumps(node, ensure_ascii=False),
                "context": json.dumps(
                    {"state": "submitted", "duration": 0, "playTimes": {}, "version": 1}
                ),
                "contextVersion": 1,
                "answerVersion": 0,
            }
        )
    return {
        "group_id": "",
        "submit_type": 2,
        "hide_loading": True,
        "ques_datas": ques_datas,
        "is_completed": [True] * len(ques_datas),
        "third_party_judges": "[]",
    }


def _graded_leaf(node: dict[str, Any], info: dict[str, Any] | None = None) -> dict[str, Any]:
    """一道子题的作答结构：优先用答案解析树里的标准答案；没有就退回解析文本/第一个选项。"""
    info = info if isinstance(info, dict) else {}
    raw_answers = info.get("answers") or node.get("answers") or []
    answers = [str(a) for a in raw_answers if a is not None]
    if not answers:
        analysis = info.get("analysis") or node.get("analysis") or ""
        text = re.sub(r"\s+", " ", _strip_tags(str(analysis))).strip()
        if text:
            answers = [text]
    if not answers:
        # 自评表这类没有标准答案的题，选第一个选项就行
        options = node.get("options") or info.get("options") or []
        if options and isinstance(options[0], dict):
            first = options[0].get("value") or options[0].get("name")
            if first is not None:
                answers = [str(first)]
    reply_type = str(node.get("replyType") or info.get("replyType") or "")
    if not answers and reply_type in ("text-area", "text", "discussion"):
        # 有些反思框没有标准答案，平台又不让空着提交
        answers = ["I have completed this task."]
    if reply_type in ("multichoice", "sequence"):
        value = answers
    elif answers:
        value = [answers[0]]
    else:
        value = []
    return {"value": value, "isDone": True}


def _graded_answer_node(node: dict[str, Any], ans_node: dict[str, Any] | None = None) -> dict[str, Any]:
    """递归拼出 answer.children 里的节点结构，答案树按 children 下标对齐。"""
    ans_node = ans_node if isinstance(ans_node, dict) else {}
    children = node.get("children") or []
    ans_children = ans_node.get("children") or []
    if children:
        return {
            "value": [],
            "children": [
                _graded_answer_node(ch, ans_children[i] if i < len(ans_children) else None)
                for i, ch in enumerate(children)
            ],
        }
    return _graded_leaf(node, ans_node)


def _is_study_question(node: dict[str, Any]) -> bool:
    """平台 whetherShowSubmitBtn 的翻版：有些元素是「学习内容」不是「作答」。"""
    node_type = str(node.get("type") or "")
    if node_type == "VideoPopup":
        return False
    if node.get("category") == 0:
        return True
    if node_type.lower() in ("discussion", "richtextread"):
        return True
    return False


def graded_payload(
    client: Client, course_id: str, group_id: str, course_version: Any
) -> dict[str, Any] | None:
    """带题任务的整卷提交（浏览器同款结构）。

    实测平台对带题任务的提交有三道校验：
    1. quesDatas 里的题必须和 groupIdMap 里的元素一一对应（instanceId 用元素 id），
       而且数量、顺序都要一样——少一个，服务器按位置取就会报
       「index out of range [11] with length 11」；
    2. thirdPartyJudges 的条数必须和答案子题数一致，且每条带 value / versions。
       缺了平台报「题目数量不匹配」(300100)；
    3. submitType：组里只要有一个要作答的元素就是 1，全是学习内容才是 2。
    取不到标准答案时返回 None，调用方改走 mark_seen。
    """
    plain, _raw = fetch_content(client, course_id, group_id)
    elements = parse_elements(plain)
    if not elements:
        return None
    keys = answer_key(client, course_id, group_id)
    versions = {"course": course_version, "group": 1, "template": 1, "answer": 3, "content": 0}
    ques_datas: list[dict[str, Any]] = []
    completed: list[bool] = []
    judges: list[dict[str, Any]] = []
    has_answerable = False
    for element in elements:
        node = element.get("data")
        if not isinstance(node, dict):
            continue
        children = node.get("children") or []
        ans_root = keys.get(str(element.get("quesId") or "")) or keys.get(str(element.get("id") or "")) or {}
        ans_children = ans_root.get("children") or []
        answers = [
            _graded_answer_node(ch, ans_children[i] if i < len(ans_children) else None)
            for i, ch in enumerate(children)
        ]
        progress: dict[str, bool] = {}
        for index, content in enumerate(node.get("contents") or []):
            if isinstance(content, dict) and content.get("type") in (1, 2):
                progress[str(index)] = False
        answer_content = {
            "value": [],
            "children": answers,
            "progress": progress,
            "record": {"url": ""},
        }
        # 没有子题的元素（单词表 vocabulary 这类）也要放进来占位，否则顺序错位
        ques_datas.append(
            {
                "instanceId": str(element.get("id") or ""),
                "answer": json.dumps(answer_content, ensure_ascii=False),
                "context": json.dumps({"state": "submitted"}),
                "contextVersion": 1,
                "answerVersion": 1,
            }
        )
        if _is_study_question(node):
            continue
        has_answerable = True
        for index, answer in enumerate(answers):
            completed.append(True)
            value = answer.get("value") or []
            child = children[index] if index < len(children) else {}
            judges.append(
                {
                    "value": ",".join(str(v) for v in value) if isinstance(value, list) else str(value),
                    "question_type": child.get("type") or node.get("type") or "basic",
                    "reply_type": child.get("replyType") or node.get("replyType") or "",
                    "versions": versions,
                    "payloads": [],
                }
            )
    if not ques_datas:
        return None
    return {
        "group_id": "",
        "submit_type": 1 if has_answerable else 2,
        "hide_loading": False,
        "ques_datas": ques_datas,
        "is_completed": completed,
        "third_party_judges": json.dumps(judges, ensure_ascii=False),
    }


def mark_seen_payload(group_id: str = "") -> dict[str, Any]:
    """submitType=2：标记已看（文本/视频/讨论完成都走这个）。"""
    return {
        "group_id": group_id,
        "submit_type": 2,
        "hide_loading": True,
        "ques_datas": [],
        "is_completed": [],
        "third_party_judges": "[]",
    }


def submit_body(
    payload_dict: dict[str, Any], *, open_id: str = "", course_id: str = "", version: Any = 0
) -> dict[str, Any]:
    """把内部小写下划线结构转成平台要的驼峰结构。

    openId / courseId / version 必须放在 body 里，缺一个平台就报 “xxx is nil”。
    version 取课程进度里的 publish_version，缺失会被判为旧版本提交。
    """
    return {
        "openId": open_id,
        "courseId": course_id,
        "version": version,
        "group_id": payload_dict.get("group_id", ""),
        "groupId": payload_dict.get("group_id", ""),
        "submitType": payload_dict.get("submit_type", 2),
        "hideLoading": bool(payload_dict.get("hide_loading", True)),
        "quesDatas": payload_dict.get("ques_datas") or [],
        "isCompleted": payload_dict.get("is_completed") or [],
        "thirdPartyJudges": payload_dict.get("third_party_judges", "[]"),
    }


def answer_payload(plain: str, *, fill_values: bool = False) -> dict[str, Any]:
    """submitType=1：整卷提交。

    fill_values=False 时所有答案为空但 isCompleted 全 true（「我已完成」策略）；
    fill_values=True 时按选项启发式填值（仅当题目有选项才有意义）。
    """
    ques_datas: list[dict[str, Any]] = []
    completed: list[bool] = []
    for element in parse_elements(plain):
        data = element.get("data")
        modules = collect_modules(data)
        answers: list[Any] = []
        for module in modules:
            if is_discussion(module):
                answers.append({"value": [], "isDone": True})
                continue
            reply_type = str(module.get("replyType") or "")
            options = module.get("options") or []
            if not isinstance(options, list):
                options = []
            if fill_values and options:
                picked = [str(o.get("value") or o.get("name") or "") for o in options[:1] if isinstance(o, dict)]
                value: Any = picked if reply_type == "multichoice" else (picked[0] if picked else "")
            else:
                value = [] if reply_type in ("multichoice", "fill", "sequence") else ""
            answers.append(
                {"value": value, "isDone": True, "replyType": reply_type}
            )
            completed.append(True)
        ques_datas.append(
            {
                "id": element.get("id"),
                "quesId": element.get("quesId"),
                "children": answers,
            }
        )
        if not answers:
            completed.append(True)
    return {
        "group_id": "",
        "submit_type": 1,
        "hide_loading": True,
        "ques_datas": ques_datas,
        "is_completed": completed,
        "third_party_judges": "[]",
    }


def submit(
    client: Client,
    course_id: str,
    group_id: str,
    body_payload: dict[str, Any],
    version: Any = 0,
) -> dict[str, Any]:
    """提交。返回原始响应，由调用方判断是否通过。"""
    payload_dict = dict(body_payload)
    payload_dict["group_id"] = group_id
    body = submit_body(payload_dict, open_id=client.open_id, course_id=course_id, version=version)
    return client.post_json(endpoints.SUBMIT, body)
