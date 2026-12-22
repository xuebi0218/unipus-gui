"""离线测试：graded_payload 不联网也能验证「元素占位 + 学习内容判断」。

既可以直接 `python tests/test_graded_payload.py`，也可以 `python -m pytest -q tests`。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from unipus import api


def element(eid, node):
    """伪造一条 parse_elements 的输出。"""
    return {"id": eid, "quesId": str(eid), "answer": "", "data": node, "text": ""}


def basic_choice(eid, children=1):
    return element(
        eid,
        {
            "type": "basic",
            "category": 6,
            "replyType": "singlechoice",
            "children": [
                {"id": f"{eid}-{i}", "replyType": "singlechoice", "answers": ["A"], "children": []}
                for i in range(children)
            ],
            "contents": [],
        },
    )


def vocabulary(eid):
    return element(
        eid,
        {"type": "vocabulary", "category": 0, "children": [], "contents": [{"type": 6}]},
    )


def run(elements, keys=None):
    # 只替换会联网的三个接口，其他逻辑走真实代码
    original_fetch = api.fetch_content
    original_key = api.answer_key
    original_parse = api.parse_elements
    api.fetch_content = lambda client, course_id, group_id: (json.dumps([]), "")
    api.answer_key = lambda client, course_id, group_id: keys or {}
    api.parse_elements = lambda plain: elements
    try:
        return api.graded_payload(object(), "course", "group", 1)
    finally:
        api.fetch_content = original_fetch
        api.answer_key = original_key
        api.parse_elements = original_parse


def test_vocabulary_placeholder_keeps_order():
    """单词表（无子题）也要占位，11 道题的数量与顺序都不能错位。"""
    els = [vocabulary(1000)] + [basic_choice(1001 + i) for i in range(11)]
    payload = run(els)
    assert len(payload["ques_datas"]) == 12, len(payload["ques_datas"])
    assert payload["ques_datas"][0]["instanceId"] == "1000"
    assert json.loads(payload["ques_datas"][0]["answer"])["children"] == []
    assert len(payload["is_completed"]) == 11
    assert len(json.loads(payload["third_party_judges"])) == 11
    assert payload["submit_type"] == 1


def test_vocabulary_only_is_mark_seen():
    """整卷只有学习内容时按标记已看提交（submitType=2）。"""
    payload = run([vocabulary(2000)])
    assert len(payload["ques_datas"]) == 1
    assert payload["is_completed"] == []
    assert json.loads(payload["third_party_judges"]) == []
    assert payload["submit_type"] == 2


def test_multichoice_value_joined_with_comma():
    """多选子题：value 是列表，judge 里用逗号拼起来。"""
    multi = element(
        3000,
        {
            "type": "basic",
            "category": 6,
            "replyType": "multichoice",
            "children": [
                {"id": "3000-0", "replyType": "multichoice", "answers": ["A", "C"], "children": []}
            ],
            "contents": [],
        },
    )
    payload = run([multi])
    judge = json.loads(payload["third_party_judges"])[0]
    assert judge["value"] == "A,C", judge
    assert payload["submit_type"] == 1


def test_answer_tree_matched_by_quesid_and_child_index():
    """答案接口按 quesId 匹配元素，子题按 children 下标对齐（修复低分成因）。"""
    el = element(
        9000,
        {
            "type": "basic",
            "category": 6,
            "replyType": "singlechoice",
            "children": [
                {"replyType": "singlechoice", "answers": None, "children": []},
                {"replyType": "singlechoice", "answers": None, "children": []},
            ],
            "contents": [],
        },
    )
    el["quesId"] = "778899"
    keys = {
        "778899": {
            "type": "basic",
            "replyType": "singlechoice",
            "answers": None,
            "children": [{"answers": ["B"], "children": []}, {"answers": ["D"], "children": []}],
        }
    }
    payload = run([el], keys)
    judges = json.loads(payload["third_party_judges"])
    assert [j["value"] for j in judges] == ["B", "D"], judges
    children = json.loads(payload["ques_datas"][0]["answer"])["children"]
    assert [c["value"] for c in children] == [["B"], ["D"]], children


def test_answer_tree_multichoice_and_sequence():
    """多选/排序子题取答案树里全部答案，而不是只取第一个。"""
    el = element(
        9100,
        {
            "type": "basic",
            "category": 6,
            "replyType": "multichoice",
            "children": [
                {"replyType": "multichoice", "answers": None, "children": []},
                {"replyType": "sequence", "answers": None, "children": []},
            ],
            "contents": [],
        },
    )
    keys = {
        "9100": {
            "children": [
                {"answers": ["A", "C"], "children": []},
                {"answers": ["3", "1", "2"], "children": []},
            ]
        }
    }
    payload = run([el], keys)
    judges = json.loads(payload["third_party_judges"])
    assert [j["value"] for j in judges] == ["A,C", "3,1,2"], judges


def main():
    test_vocabulary_placeholder_keeps_order()
    test_vocabulary_only_is_mark_seen()
    test_multichoice_value_joined_with_comma()
    test_answer_tree_matched_by_quesid_and_child_index()
    test_answer_tree_multichoice_and_sequence()
    print("graded_payload tests OK")


if __name__ == "__main__":
    main()
