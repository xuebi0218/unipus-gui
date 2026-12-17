"""命令行入口，先用它把接口跑通，再上 GUI。

用法：
    python cli.py me                      看当前登录信息
    python cli.py courses                 列出我的课程
    python cli.py plan --course 1         看第 1 门课的单元与节点
    python cli.py run  --course 1         开刷（默认只刷未完成的）
    python cli.py probe --course 1 --unit UNIT --group GROUP --strategy b
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from unipus import api
from unipus.auth import AuthError, humanize_expiry, parse_cookie_input
from unipus.client import Client, PlatformError, RateLimited
from unipus.models import Course
from unipus.runner import RunOptions, Runner
from unipus.store import load_config

COOKIE_FILE = Path(__file__).resolve().parent / "probe_cookie.txt"


def die(msg: str, code: int = 1) -> None:
    print(f"[失败] {msg}")
    raise SystemExit(code)


def read_cookie(args: argparse.Namespace) -> dict:
    text = args.cookie or ""
    if text:
        candidate = Path(text.strip().strip('"'))
        if candidate.exists() and candidate.is_file():
            text = candidate.read_text(encoding="utf-8-sig").strip()
    if not text and COOKIE_FILE.exists():
        text = COOKIE_FILE.read_text(encoding="utf-8").strip()
    if not text:
        die("没有 Cookie。用 --cookie 传，或把 jwt 放进 probe_cookie.txt。")
    try:
        return parse_cookie_input(text)
    except AuthError as exc:
        die(str(exc))


def make_client(args: argparse.Namespace) -> Client:
    creds = read_cookie(args)
    cfg = load_config()
    return Client(
        creds["jwt"],
        creds["open_id"],
        annotator_key=cfg.get("annotator_key") or None,
        annotator_issuer=cfg.get("annotator_issuer") or None,
        annotator_audience=cfg.get("annotator_audience") or None,
        log=lambda m: print(f"[net] {m}"),
    )


def pick_course(client: Client, selector: str) -> Course:
    courses = api.bookshelf(client)
    try:
        home = api.home_courses(client)
    except PlatformError:
        home = []
    seen = {c.course_id for c in courses}
    courses.extend([c for c in home if c.course_id not in seen])
    if not courses:
        die("这个账号的课程列表是空的。")
    if selector.isdigit():
        idx = int(selector) - 1
        if 0 <= idx < len(courses):
            return courses[idx]
        die(f"没有第 {selector} 门课，一共 {len(courses)} 门。")
    for course in courses:
        if selector in course.course_id or selector == course.name:
            return course
    die(f"没找到匹配 “{selector}” 的课程。")


def cmd_me(args: argparse.Namespace) -> None:
    client = make_client(args)
    info = api.user_info(client)
    print(f"姓名    {info.get('name')}")
    print(f"学校    {info.get('schName')}（{info.get('school')}）")
    print(f"学号    {info.get('code')}")
    print(f"账号    {info.get('phone')}")
    creds = read_cookie(args)
    print(f"登录态  {humanize_expiry(creds.get('exp', 0))}")


def cmd_courses(args: argparse.Namespace) -> None:
    client = make_client(args)
    courses = api.bookshelf(client)
    try:
        home = api.home_courses(client)
    except PlatformError as exc:
        print(f"[提示] 班级课程读取失败：{exc}")
        home = []
    if not courses and not home:
        die("课程列表为空。")
    print("== 书架 ==")
    for idx, course in enumerate(courses, start=1):
        print(f"  {idx}. {course.short_name}  [{course.course_id}]  ({course.group_label})")
    if home:
        print("== 班级 ==")
        for course in home:
            print(f"  -  {course.short_name}  [{course.course_id}]")


def cmd_plan(args: argparse.Namespace) -> None:
    client = make_client(args)
    course = pick_course(client, args.course)
    runner = Runner(client, log=print)
    units = runner.plan(course, args.units)
    runner.label_units(course, units)
    print()
    for unit in units:
        print(f"{unit.unit_id}  {unit.display}")
        for leaf in unit.leaves:
            mark = "√" if leaf.passed else "·"
            print(
                f"   {mark} {leaf.group_id}  {leaf.kind_cn:<4} "
                f"{'必做' if leaf.required else '选做'} min={leaf.min_score_pct}%"
            )


def cmd_run(args: argparse.Namespace) -> None:
    client = make_client(args)
    course = pick_course(client, args.course)
    cfg = load_config()
    from unipus.runner import MODES

    conf = MODES.get(args.mode, MODES["standard"])
    opts = RunOptions.from_mode(
        args.mode,
        kinds=tuple(args.kinds.split(",")),
        unit_ids=args.units,
        delay_min=args.delay_min if args.delay_min is not None else conf["delay"][0],
        delay_max=args.delay_max if args.delay_max is not None else conf["delay"][1],
        max_retries=cfg["max_retries"],
        skip_passed=not args.include_passed,
        dry_run=args.dry_run,
        study=bool(args.study),
        only_study=args.only_study,
        workers=args.workers if args.workers else conf["workers"],
        min_gap=conf["min_gap"],
        batch_size=args.batch_size if args.batch_size else conf["batch"],
        cooldown_sec=args.cooldown if args.cooldown else conf["cooldown"],
        heartbeat_sec=args.heartbeat,
        dwell_scale=args.dwell_scale,
        max_leaves=args.max_leaves or 0,
    )
    runner = Runner(client, log=print)
    result = runner.run(course, opts)
    print()
    print(f"完成 {result.ok_count} 个，失败 {result.fail_count} 个，用时 {result.elapsed:.0f}s")
    for item in result.results:
        flag = "OK " if item.ok else "ERR"
        print(f"  [{flag}] {item.group_id} {item.tab_type} <{item.strategy}> {item.note}")


def cmd_probe(args: argparse.Namespace) -> None:
    """单节点探针：验证某种提交策略到底能不能翻 pass。"""
    client = make_client(args)
    course = pick_course(client, args.course)
    plain, _raw = api.fetch_content(client, course.course_id, args.group)
    print(f"内容长度 {len(plain)}   有可作答模块={api.has_answerable(plain)}")
    strategies = {
        "a": ("mark_seen", api.mark_seen_payload(args.group)),
        "b": ("blank_complete", api.answer_payload(plain, fill_values=False)),
        "c": ("fill_first", api.answer_payload(plain, fill_values=True)),
    }
    name, payload = strategies[args.strategy]
    prog = api.course_progress(client, course.course_id)
    version = prog.get("publish_version") or 0
    print(f"publish_version={version}")
    try:
        body = api.submit(client, course.course_id, args.group, payload, version=version)
    except RateLimited as exc:
        die(f"被限频，等几分钟再来：{exc}")
    except PlatformError as exc:
        print(f"响应：{json.dumps(exc.body, ensure_ascii=False)[:400] if exc.body else exc}")
        raise
    print(f"策略 {name} 响应：{json.dumps(body, ensure_ascii=False)[:400]}")
    leafs = api.unit_progress(client, course.course_id, args.unit)
    print("提交后状态：", json.dumps(leafs.get(args.group), ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cli.py", description="U校园刷课 · 命令行")
    parser.add_argument("--cookie", help="Cookie JSON / Cookie 头 / 裸 jwt")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("me", help="当前登录信息").set_defaults(func=cmd_me)
    sub.add_parser("courses", help="列出课程").set_defaults(func=cmd_courses)

    p_plan = sub.add_parser("plan", help="看课程结构")
    p_plan.add_argument("--course", required=True, help="课程序号或 id")
    p_plan.add_argument("--units", nargs="*", help="只看这些单元")
    p_plan.set_defaults(func=cmd_plan)

    p_run = sub.add_parser("run", help="开始刷")
    p_run.add_argument("--course", required=True)
    p_run.add_argument("--units", nargs="*")
    p_run.add_argument("--kinds", default="text,video,task")
    p_run.add_argument("--delay-min", type=float)
    p_run.add_argument("--delay-max", type=float)
    p_run.add_argument("--include-passed", action="store_true")
    p_run.add_argument("--dry-run", action="store_true")
    p_run.add_argument("--mode", choices=["safe", "standard", "fast"], default="standard")
    p_run.add_argument("--workers", type=int)
    p_run.add_argument("--study", action="store_true", help="每个节点本地停留计时（不上报、不影响平台学时）")
    p_run.add_argument("--no-study", action="store_true", help="兼容旧参数：不本地停留")
    p_run.add_argument("--only-study", action="store_true", help="只对已完成节点本地停留")
    p_run.add_argument("--batch-size", type=int, default=0, help="每成功 N 个歇一轮（默认按模式）")
    p_run.add_argument("--cooldown", type=int, default=0, help="歇一轮的秒数（默认按模式）")
    p_run.add_argument("--max-leaves", type=int, default=0, help="本次最多处理 N 个节点（分批跑用）")
    p_run.add_argument("--heartbeat", type=float, default=60.0)
    p_run.add_argument("--dwell-scale", type=float, default=1.0)
    p_run.set_defaults(func=cmd_run)

    p_probe = sub.add_parser("probe", help="单节点策略探针")
    p_probe.add_argument("--course", required=True)
    p_probe.add_argument("--unit", required=True)
    p_probe.add_argument("--group", required=True)
    p_probe.add_argument("--strategy", choices=["a", "b", "c"], default="a")
    p_probe.set_defaults(func=cmd_probe)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except AuthError as exc:
        die(str(exc))
    except PlatformError as exc:
        die(str(exc))
    except KeyboardInterrupt:
        print("\n已中断")


if __name__ == "__main__":
    main()
