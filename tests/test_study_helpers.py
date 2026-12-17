"""离线测试：刷学时的课程树展平 / 学时回读解析，不联网。

直接 `python tests/test_study_helpers.py` 或 `python -m pytest -q tests` 都行。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from unipus import study


def test_tree_leaves_tag2_and_skip_link():
    tree = {
        "units": [
            {
                "id": "u1",
                "role": "unit",
                "children": [
                    {
                        "id": "a",
                        "role": "section",
                        "children": [
                            {
                                "id": "b",
                                "role": "node",
                                "children": [
                                    {
                                        "id": "c",
                                        "role": "node",
                                        "children": [
                                            {"id": "leaf1", "role": "group", "tab_type": "video", "name": "V1"}
                                        ],
                                    }
                                ],
                            }
                        ],
                    },
                    {"id": "link1", "role": "link", "tab_type": ""},
                ],
            }
        ]
    }
    leaves = study.tree_leaves(tree)
    assert len(leaves) == 1
    leaf = leaves[0]
    assert leaf.leaf_id == "leaf1"
    assert leaf.unit_id == "u1"
    assert leaf.tag2 == "b"  # 第 3 层：unit / a / b
    assert leaf.tab_type == "video"
    assert leaf.name == "V1"


def test_tree_leaves_shallow_fallback():
    tree = {"units": [{"id": "u1", "role": "unit", "children": [{"id": "leaf1", "role": "group", "tab_type": "text"}]}]}
    leaves = study.tree_leaves(tree)
    assert len(leaves) == 1
    assert leaves[0].unit_id == "u1"
    assert leaves[0].tag2 == "u1"


def test_walk_group_durations_nested():
    data = [
        {
            "nodeId": "u1",
            "role": "unit",
            "children": [
                {"nodeId": "leaf1", "role": "group", "duration": 78},
                {"nodeId": "leaf2", "role": "group", "duration": "12"},
                {"nodeId": "x", "role": "section", "children": [{"nodeId": "leaf3", "role": "group"}]},
            ],
        }
    ]
    out = {}
    study._walk_group_durations(data, out)
    assert out == {"leaf1": 78.0, "leaf2": 12.0, "leaf3": 0.0}


if __name__ == "__main__":
    test_tree_leaves_tag2_and_skip_link()
    test_tree_leaves_shallow_fallback()
    test_walk_group_durations_nested()
    print("study helpers OK")
