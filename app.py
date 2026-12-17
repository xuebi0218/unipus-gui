"""U校园学习助手 —— GUI（布局参照 Welearn-Gui：左侧固定导航/日志栏 + 右侧单列滚动卡片）。"""

from __future__ import annotations

import queue
import threading
import time
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

import ui_assets
from ui_assets import FrameAnim
from unipus import APP_VERSION, api
from unipus import study as study_mod
from unipus.auth import AuthError, login_with_password, parse_cookie_input
from unipus.client import Client, PlatformError
from unipus.runner import MODES, RunOptions, Runner
from unipus.scan import KIND_CN, CourseScan, scan_courses
from unipus.study import StudyOptions, StudyRunner
from unipus.store import load_accounts, load_config, save_accounts, save_config, upsert_account

APP_NAME = "U校园 学习助手"

# ---------- 配色 ----------
BG = "#070d1e"
RAIL = "#0a1020"
CARD = "#111c38"
CARD_HI = "#18264a"
BORDER = "#26385f"
TEXT = "#e8eefb"
TEXT_DIM = "#c3cfeb"
MUTED = "#8fa1c7"
FAINT = "#5e6f95"
BLUE = "#4169d8"
BLUE_HOVER = "#5a80ea"
GOLD = "#c9a35c"
GOLD_LIGHT = "#ddb876"
GREEN = "#7fbf8f"
YELLOW = "#d9b168"
RED = "#d06f78"

# 旧名保留
PINK = GOLD
PINK_DARK = "#a8874f"

FONT = "Microsoft YaHei UI"


def fmt_secs(value: float) -> str:
    value = max(0, int(value))
    if value < 60:
        return f"{value}s"
    hours, rem = divmod(value, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{seconds:02d}s"
    return f"{minutes}m{seconds:02d}s"


class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title(f"{APP_NAME} v{APP_VERSION}")
        self.geometry("1220x820")
        self.minsize(1080, 720)
        self.configure(fg_color=BG)

        self.cfg = load_config()
        self.creds: dict[str, Any] | None = None
        self.client: Client | None = None
        self.scans: list[CourseScan] = []
        self.selection: dict[str, set[str]] = {}
        self.course_vars: dict[str, Any] = {}
        self.unit_vars: dict[tuple[str, str], Any] = {}
        self.queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.stop_event = threading.Event()
        self.running = False
        self.animators: list[FrameAnim] = []
        self.run_total = 0
        self.run_done = 0
        self.run_ok = 0
        self.run_fail = 0
        self.started_at = 0.0
        self.login_msg = None  # 由登录卡片创建
        self.current_course_id: str | None = None
        self.course_display: dict[str, str] = {}
        self.panel_pick = None

        self._build_sidebar()
        self._build_right()
        self._show("home")
        self._log("就绪 · 登录后自动扫描课程")
        self.after(120, self._pump)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ================= 侧栏 =================

    def _build_sidebar(self) -> None:
        self.side = ctk.CTkFrame(self, width=300, corner_radius=0, fg_color=RAIL)
        self.side.pack(side="left", fill="y")
        self.side.pack_propagate(False)

        box = ctk.CTkFrame(self.side, width=176, height=176, corner_radius=26, fg_color=CARD, border_width=1, border_color=BORDER)
        box.pack(pady=(22, 12))
        box.pack_propagate(False)
        mascot = ctk.CTkLabel(box, text="")
        mascot.place(relx=0.5, rely=0.5, anchor="center")
        chibi = ui_assets.seq("chibi")
        if chibi:
            self.animators.append(FrameAnim(self, mascot, chibi, (132, 132), 190))

        ctk.CTkFrame(self.side, height=1, fg_color=BORDER).pack(fill="x", padx=22, pady=(4, 10))
        ctk.CTkLabel(self.side, text="导航", font=(FONT, 10), text_color=FAINT).pack(anchor="w", padx=26, pady=(0, 4))

        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        for key, label, glyph in (("home", "主页", "⌂"), ("settings", "设置", "⚙"), ("about", "关于", "ℹ"), ("donate", "赞助", "♥")):
            btn = ctk.CTkButton(
                self.side,
                text=f"  {glyph}   {label}",
                anchor="w",
                height=42,
                corner_radius=12,
                font=(FONT, 13),
                fg_color="transparent",
                hover_color=CARD_HI,
                text_color=TEXT_DIM,
                command=lambda k=key: self._show(k),
            )
            btn.pack(fill="x", padx=14, pady=3)
            self.nav_buttons[key] = btn

        ctk.CTkFrame(self.side, height=1, fg_color=BORDER).pack(fill="x", padx=22, pady=(12, 8))

        row = ctk.CTkFrame(self.side, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 4))
        ctk.CTkLabel(row, text="运行日志", font=(FONT, 12, "bold"), text_color=TEXT_DIM).pack(side="left")
        ctk.CTkButton(row, text="清空", width=44, height=24, corner_radius=6, font=(FONT, 10), fg_color="transparent", hover_color=CARD_HI, text_color=MUTED, command=self._clear_log).pack(side="right")
        ctk.CTkButton(row, text="导出", width=44, height=24, corner_radius=6, font=(FONT, 10), fg_color="transparent", hover_color=CARD_HI, text_color=MUTED, command=self._export_log).pack(side="right", padx=4)

        self.log_box = ctk.CTkTextbox(self.side, corner_radius=10, border_width=1, border_color=BORDER, fg_color="#070c1a", text_color=TEXT_DIM, font=(FONT, 10), wrap="word")
        self.log_box.pack(fill="both", expand=True, padx=14, pady=(4, 8))
        self.log_box.configure(state="disabled")

        ctk.CTkLabel(self.side, text=f"v{APP_VERSION} · 学习助手", font=(FONT, 10), text_color=FAINT).pack(pady=(0, 12))

    # ================= 右侧 =================

    def _build_right(self) -> None:
        self.right = ctk.CTkFrame(self, corner_radius=0, fg_color=BG)
        self.right.pack(side="left", fill="both", expand=True)

        # 底部状态条
        bar = ctk.CTkFrame(self.right, corner_radius=0, height=66, fg_color="#0b1226")
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        self.status_label = ctk.CTkLabel(bar, text="● 就绪", font=(FONT, 12), text_color=MUTED)
        self.status_label.pack(side="left", padx=24)

        self.btn_stop = ctk.CTkButton(bar, text="停止", width=86, height=38, corner_radius=10, font=(FONT, 12, "bold"), fg_color="#b35763", hover_color="#c46a76", text_color="#ffffff", state="disabled", command=self._stop_run)
        self.btn_stop.pack(side="right", padx=(8, 20), pady=12)
        self.btn_start = ctk.CTkButton(bar, text="开始刷课", width=128, height=38, corner_radius=10, font=(FONT, 12, "bold"), fg_color=BLUE, hover_color=BLUE_HOVER, text_color="#ffffff", command=self._start_run)
        self.btn_start.pack(side="right", pady=12)

        self.progress = ctk.CTkProgressBar(bar, width=220, height=6, corner_radius=3, fg_color="#1a2848", progress_color=GOLD)
        self.progress.set(0)
        self.progress.pack(side="right", padx=12)
        self.run_counter = ctk.CTkLabel(bar, text="0 / 0", font=(FONT, 11), text_color=MUTED)
        self.run_counter.pack(side="right", padx=6)

        self.content = ctk.CTkFrame(self.right, corner_radius=0, fg_color="transparent")
        self.content.pack(side="top", fill="both", expand=True)

        self.home_scroll = ctk.CTkScrollableFrame(self.content, corner_radius=0, fg_color="transparent")
        self._build_home()

        self.pages: dict[str, ctk.CTkFrame] = {}
        self._build_settings_page()
        self._build_about_page()
        self._build_donate_page()

    # ---------- 通用控件 ----------

    def _card(self, parent, **kwargs) -> ctk.CTkFrame:
        opts = dict(corner_radius=14, fg_color=CARD, border_width=1, border_color=BORDER)
        opts.update(kwargs)
        ctk.CTkFrame(parent, **opts).pack(fill="x", padx=26, pady=(0, 14))
        body = ctk.CTkFrame(parent.winfo_children()[-1], fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        return body

    def _primary(self, parent, text: str, cmd, width: int = 110, height: int = 34) -> ctk.CTkButton:
        return ctk.CTkButton(parent, text=text, command=cmd, width=width, height=height, corner_radius=9, font=(FONT, 12, "bold"), fg_color=BLUE, hover_color=BLUE_HOVER, text_color="#ffffff")

    def _ghost(self, parent, text: str, cmd, width: int = 90, height: int = 28) -> ctk.CTkButton:
        return ctk.CTkButton(parent, text=text, command=cmd, width=width, height=height, corner_radius=8, font=(FONT, 11), fg_color="transparent", hover_color=CARD_HI, border_width=1, border_color=BORDER, text_color=TEXT_DIM)

    def _check(self, parent, text: str, var, command=None) -> ctk.CTkCheckBox:
        return ctk.CTkCheckBox(parent, text=text, variable=var, onvalue=True, offvalue=False, command=command, font=(FONT, 12), fg_color=BLUE, hover_color=BLUE_HOVER, border_color=BORDER, checkmark_color="#ffffff", text_color=TEXT)

    # ================= 主页 =================

    def _build_home(self) -> None:
        root = self.home_scroll

        head = ctk.CTkFrame(root, corner_radius=0, fg_color="transparent")
        head.pack(fill="x", padx=26, pady=(18, 12))
        ctk.CTkFrame(head, height=4, corner_radius=2, fg_color=BLUE).pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(head, text="U校园 学习助手", font=(FONT, 26, "bold"), text_color=TEXT).pack(anchor="w")
        ctk.CTkLabel(head, text="登录 → 扫描课程 → 自选单元 → 自动完成 · 提交后回读校验", font=(FONT, 11), text_color=MUTED).pack(anchor="w", pady=(4, 0))

        self._build_rhythm_card(root)
        self._build_login_card(root)
        self._build_courses_card(root)
        self._build_task_card(root)

        ctk.CTkFrame(root, height=8, fg_color="transparent").pack()

    def _build_rhythm_card(self, root) -> None:
        body = self._card(root, border_color="#3a4567")  # 金色调的提示卡用普通边框即可
        top = ctk.CTkFrame(body, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text="◐ 节奏与模式", font=(FONT, 15, "bold"), text_color=TEXT).pack(side="left")
        self.mode_now = ctk.CTkLabel(top, text="", font=(FONT, 11), text_color=GOLD_LIGHT)
        self.mode_now.pack(side="right")
        ctk.CTkLabel(
            body,
            text="平台上报限频：约 5 分钟 6 次，触发后需冷却约 300 秒。\n并发只是把等待时间分给其它节点，不会提高限频额度。",
            font=(FONT, 11),
            text_color=MUTED,
            justify="left",
        ).pack(anchor="w", pady=(6, 10))

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x")
        self.mode_btns: dict[str, ctk.CTkButton] = {}
        for key, text, width in (("safe", "安全（推荐）", 116), ("standard", "标准", 92), ("fast", "激进（不推荐）", 132)):
            btn = ctk.CTkButton(row, text=text, width=width, height=34, corner_radius=9, font=(FONT, 12), fg_color=CARD_HI, hover_color="#22335f", text_color=TEXT_DIM, command=lambda k=key: self._set_mode(k))
            btn.pack(side="left", padx=(0, 8))
            self.mode_btns[key] = btn
        self.mode_desc = ctk.CTkLabel(body, text="", font=(FONT, 11), text_color=MUTED)
        self.mode_desc.pack(anchor="w", pady=(8, 10))

        row2 = ctk.CTkFrame(body, fg_color="transparent")
        row2.pack(fill="x")
        self.study_var = ctk.BooleanVar(value=bool(self.cfg.get("study", True)))
        self.only_study_var = ctk.BooleanVar(value=False)
        self._check(row2, "提交后本地停留（不计学时）", self.study_var).pack(side="left", padx=(0, 18))
        self._check(row2, "只停留（不提交节点）", self.only_study_var, command=self._refresh_selection_hint).pack(side="left", padx=(0, 18))
        ctk.CTkLabel(row2, text="并发", font=(FONT, 11), text_color=MUTED).pack(side="left")
        self.workers_var = ctk.StringVar(value=str(self.cfg.get("workers", 2)))
        ctk.CTkOptionMenu(row2, values=["1", "2", "3", "4"], variable=self.workers_var, width=70, height=28, corner_radius=8, font=(FONT, 11), fg_color=CARD_HI, button_color=CARD_HI, button_hover_color="#22335f", text_color=TEXT).pack(side="left", padx=6)
        self._paint_mode(self.cfg.get("mode", "standard"), save=False)

    def _paint_mode(self, key: str, save: bool = True) -> None:
        if key not in MODES:
            key = "standard"
        conf = MODES[key]
        self.cfg["mode"] = key
        if save:
            self.cfg["delay_min"] = conf["delay"][0]
            self.cfg["delay_max"] = conf["delay"][1]
            self.cfg["batch_size"] = conf["batch"]
            self.cfg["cooldown_sec"] = conf["cooldown"]
            self.cfg["workers"] = conf["workers"]
            self.workers_var.set(str(conf["workers"]))
            if hasattr(self, "set_entries"):
                for k in ("delay_min", "delay_max", "batch_size", "cooldown_sec", "workers"):
                    ent = self.set_entries.get(k)
                    if ent is not None:
                        ent.delete(0, "end")
                        ent.insert(0, str(self.cfg[k]))
            save_config(self.cfg)
        for k, btn in self.mode_btns.items():
            active = k == key
            btn.configure(fg_color=BLUE if active else CARD_HI, text_color="#ffffff" if active else TEXT_DIM, hover_color=BLUE_HOVER if active else "#22335f")
        self.mode_now.configure(text=f"当前：{conf['label']}")
        self.mode_desc.configure(text=conf["desc"])

    def _set_mode(self, key: str) -> None:
        self._paint_mode(key, save=True)

    def _build_login_card(self, root) -> None:
        body = self._card(root)
        top = ctk.CTkFrame(body, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text="登录方式", font=(FONT, 15, "bold"), text_color=TEXT).pack(side="left")
        self.account_chip = ctk.CTkLabel(top, text="未登录", font=(FONT, 11), text_color=MUTED)
        self.account_chip.pack(side="right")

        self.login_mode_var = ctk.StringVar(value="cookie")
        rrow = ctk.CTkFrame(body, fg_color="transparent")
        rrow.pack(fill="x", pady=(8, 8))
        ctk.CTkRadioButton(rrow, text="Cookie 登录（推荐）", variable=self.login_mode_var, value="cookie", command=self._switch_login_mode, font=(FONT, 12), fg_color=BLUE, hover_color=BLUE_HOVER, border_color=BORDER, text_color=TEXT).pack(side="left", padx=(0, 24))
        ctk.CTkRadioButton(rrow, text="账号密码登录", variable=self.login_mode_var, value="password", command=self._switch_login_mode, font=(FONT, 12), fg_color=BLUE, hover_color=BLUE_HOVER, border_color=BORDER, text_color=TEXT).pack(side="left")

        self.login_stack = ctk.CTkFrame(body, fg_color="transparent")
        self.login_stack.pack(fill="x")

        # cookie
        self.cookie_frame = ctk.CTkFrame(self.login_stack, fg_color="transparent")
        ctk.CTkLabel(self.cookie_frame, text="Cookie", font=(FONT, 11), text_color=MUTED).pack(anchor="w")
        self.cookie_box = ctk.CTkTextbox(self.cookie_frame, height=92, corner_radius=10, border_width=1, border_color=BORDER, fg_color="#0a1226", text_color=TEXT, font=(FONT, 11), wrap="word")
        self.cookie_box.pack(fill="x", pady=(4, 8))
        self._primary(self.cookie_frame, "登录", self._do_cookie_login, width=110).pack(anchor="e")

        # password
        self.pass_frame = ctk.CTkFrame(self.login_stack, fg_color="transparent")
        grid = ctk.CTkFrame(self.pass_frame, fg_color="transparent")
        grid.pack(fill="x")
        ctk.CTkLabel(grid, text="手机号 / 学号", font=(FONT, 11), text_color=MUTED, width=110, anchor="w").grid(row=0, column=0, pady=5, sticky="w")
        self.entry_user = ctk.CTkEntry(grid, height=36, corner_radius=9, font=(FONT, 12), fg_color="#0a1226", border_color=BORDER, text_color=TEXT, placeholder_text="手机号或学号")
        self.entry_user.grid(row=0, column=1, sticky="ew", pady=5, padx=(8, 0))
        ctk.CTkLabel(grid, text="密码", font=(FONT, 11), text_color=MUTED, width=110, anchor="w").grid(row=1, column=0, pady=5, sticky="w")
        self.entry_pass = ctk.CTkEntry(grid, height=36, corner_radius=9, font=(FONT, 12), fg_color="#0a1226", border_color=BORDER, text_color=TEXT, placeholder_text="U校园登录密码", show="•")
        self.entry_pass.grid(row=1, column=1, sticky="ew", pady=5, padx=(8, 0))
        grid.columnconfigure(1, weight=1)
        self._primary(self.pass_frame, "登录", self._do_password_login, width=110).pack(anchor="e", pady=(8, 0))

        self.login_msg = ctk.CTkLabel(body, text="未登录", font=(FONT, 11), text_color=MUTED)
        self.login_msg.pack(anchor="w", pady=(10, 0))
        self._switch_login_mode()

        # 已保存账号快捷入口（只展示最近一条）
        self.saved_row = ctk.CTkFrame(body, fg_color="transparent")
        self.saved_row.pack(fill="x", pady=(6, 0))
        self._render_saved()

    def _switch_login_mode(self) -> None:
        if self.login_mode_var.get() == "cookie":
            self.pass_frame.pack_forget()
            self.cookie_frame.pack(fill="x")
        else:
            self.cookie_frame.pack_forget()
            self.pass_frame.pack(fill="x")

    def _render_saved(self) -> None:
        for child in self.saved_row.winfo_children():
            child.destroy()
        accounts = load_accounts()
        if not accounts:
            return
        acc = accounts[-1]
        label = acc.get("nickname") or acc.get("phone") or acc.get("open_id", "")[:10]
        ctk.CTkLabel(self.saved_row, text=f"上次登录：{label}", font=(FONT, 11), text_color=MUTED).pack(side="left")
        self._ghost(self.saved_row, "使用存档", lambda a=acc: self._use_account(a), width=78, height=26).pack(side="right")

    def _use_account(self, acc: dict[str, Any]) -> None:
        creds = {k: acc.get(k, "") for k in ("jwt", "open_id", "refresh_token", "exp")}
        if not creds.get("jwt"):
            self.login_msg.configure(text="这个存档没有 jwt，请重新登录。", text_color=YELLOW)
            return
        self._after_login(creds, nickname=acc.get("nickname", ""))

    def _do_password_login(self) -> None:
        user = self.entry_user.get().strip()
        pwd = self.entry_pass.get().strip()
        if not user or not pwd:
            self.login_msg.configure(text="手机号和密码都要填。", text_color=YELLOW)
            return
        self.login_msg.configure(text="正在登录…", text_color=MUTED)
        threading.Thread(target=self._login_worker, args=(user, pwd), daemon=True).start()

    def _login_worker(self, user: str, pwd: str) -> None:
        try:
            creds = login_with_password(user, pwd)
            self.queue.put(("login_creds", (creds, creds.get("nickname") or user)))
        except AuthError as exc:
            self.queue.put(("login_err", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("login_err", f"登录出错：{exc}"))

    def _do_cookie_login(self) -> None:
        text = self.cookie_box.get("1.0", "end").strip()
        if not text:
            self.login_msg.configure(text="先把 Cookie 贴进来。", text_color=YELLOW)
            return
        try:
            creds = parse_cookie_input(text)
        except AuthError as exc:
            self.login_msg.configure(text=str(exc), text_color=RED)
            return
        self._after_login(creds, nickname="")

    def _after_login(self, creds: dict[str, Any], nickname: str = "") -> None:
        self.creds = creds
        self.client = Client(
            creds["jwt"],
            creds["open_id"],
            refresh_token=creds.get("refresh_token", ""),
            annotator_key=self.cfg.get("annotator_key") or None,
            annotator_issuer=self.cfg.get("annotator_issuer") or None,
            annotator_audience=self.cfg.get("annotator_audience") or None,
            log=lambda m: self.queue.put(("log", f"[net] {m}")),
        )
        self.login_msg.configure(text="登录态已就绪，正在读取账号信息…", text_color=MUTED)
        threading.Thread(target=self._verify_worker, args=(nickname,), daemon=True).start()

    def _verify_worker(self, nickname: str) -> None:
        try:
            info = api.user_info(self.client)
            name = info.get("name") or nickname or "已登录"
            upsert_account(
                {
                    **self.creds,
                    "nickname": name,
                    "phone": info.get("phone") or "",
                    "school": info.get("schName") or "",
                    "saved_at": time.strftime("%Y-%m-%d %H:%M"),
                }
            )
            self.queue.put(("login_ok", (self.creds, f"{name} · {info.get('schName') or ''}")))
        except PlatformError as exc:
            self.queue.put(("login_err", f"登录态验证失败：{exc}"))

    def _build_courses_card(self, root) -> None:
        body = self._card(root)
        top = ctk.CTkFrame(body, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text="选择课程", font=(FONT, 15, "bold"), text_color=TEXT).pack(side="left")
        self._primary(top, "重新扫描", self._start_scan, width=96, height=28).pack(side="right")

        self.course_row = ctk.CTkFrame(body, fg_color="transparent")
        self.course_row.pack(fill="x", pady=(10, 0))
        ctk.CTkLabel(self.course_row, text="课程", font=(FONT, 11), text_color=MUTED).pack(side="left")
        self.course_menu_var = ctk.StringVar(value="—")
        self.course_menu = ctk.CTkOptionMenu(
            self.course_row,
            values=["—"],
            variable=self.course_menu_var,
            width=520,
            height=34,
            corner_radius=9,
            font=(FONT, 12),
            fg_color=CARD_HI,
            button_color=CARD_HI,
            button_hover_color="#22335f",
            text_color=TEXT,
            command=self._on_course_pick,
        )
        self.course_menu.pack(side="left", padx=(10, 0), fill="x", expand=True)

        self.scan_hint = ctk.CTkLabel(body, text="登录后自动扫描", font=(FONT, 11), text_color=MUTED)
        self.scan_hint.pack(anchor="w", pady=(8, 0))

        self.course_list = ctk.CTkFrame(body, fg_color="transparent")
        self.course_list.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(self.course_list, text="还没有数据 —— 先登录账号", font=(FONT, 12), text_color=FAINT).pack(pady=12)

    def _build_task_card(self, root) -> None:
        body = self._card(root)
        ctk.CTkLabel(body, text="任务模式", font=(FONT, 15, "bold"), text_color=TEXT).pack(anchor="w")

        mode_row = ctk.CTkFrame(body, fg_color="transparent")
        mode_row.pack(fill="x", pady=(8, 2))
        self.task_mode_var = ctk.StringVar(value=str(self.cfg.get("task_mode", "complete")))
        for key, label in (("complete", "刷完成度（提交节点）"), ("study", "刷学时（平台计时）")):
            ctk.CTkRadioButton(
                mode_row,
                text=label,
                variable=self.task_mode_var,
                value=key,
                command=self._on_task_mode_change,
                font=(FONT, 12),
                fg_color=BLUE,
                hover_color=BLUE_HOVER,
                border_color=BORDER,
                text_color=TEXT,
            ).pack(side="left", padx=(0, 22))

        self.kind_row = ctk.CTkFrame(body, fg_color="transparent")
        self.kind_row.pack(fill="x", pady=(8, 4))
        self.kind_vars: dict[str, ctk.BooleanVar] = {}
        for key, label in (("text", "文本"), ("video", "视频"), ("task", "答题")):
            var = ctk.BooleanVar(value=True)
            self.kind_vars[key] = var
            self._check(self.kind_row, label, var).pack(side="left", padx=(0, 22))

        # 刷学时的参数行（只在「刷学时」模式显示）
        self.study_row = ctk.CTkFrame(body, fg_color="transparent")
        ctk.CTkLabel(self.study_row, text="每个节点挂机", font=(FONT, 11), text_color=MUTED).pack(side="left")
        self.study_min_var = ctk.StringVar(value=str(self.cfg.get("study_hold_min", 1.0)))
        ctk.CTkEntry(
            self.study_row,
            textvariable=self.study_min_var,
            width=70,
            height=30,
            corner_radius=8,
            font=(FONT, 12),
            fg_color="#0a1226",
            border_color=BORDER,
            text_color=TEXT,
        ).pack(side="left", padx=6)
        ctk.CTkLabel(self.study_row, text="分钟", font=(FONT, 11), text_color=MUTED).pack(side="left")
        self.study_total_label = ctk.CTkLabel(self.study_row, text="平台学时：未读取", font=(FONT, 11), text_color=MUTED)
        self.study_total_label.pack(side="left", padx=(16, 0))
        self._ghost(self.study_row, "读平台学时", self._refresh_study_total, width=100, height=28).pack(side="right")

        self.task_hint = ctk.CTkLabel(body, text="", font=(FONT, 11), text_color=MUTED, justify="left")
        self.task_hint.pack(anchor="w", pady=(4, 0))
        self._on_task_mode_change(save=False)

    def _on_task_mode_change(self, save: bool = True) -> None:
        """「刷完成度」和「刷学时」切换：只显示对应模式的控件。"""
        mode = self.task_mode_var.get()
        if mode == "study":
            self.kind_row.pack_forget()
            self.study_row.pack(fill="x", pady=(8, 4), before=self.task_hint)
            self.task_hint.configure(
                text="刷学时：对选中单元的每个节点开平台实时时间线会话，按挂机墙钟 1:1 记入该节点学时。\n"
                "实测多路并发不会让账号总时长翻倍（4 路 30 秒合计约 +36 秒），并发只是同时给多个节点记时长。"
            )
        else:
            self.study_row.pack_forget()
            self.kind_row.pack(fill="x", pady=(8, 4), before=self.task_hint)
            self.task_hint.configure(
                text="文本/视频用「标记已看」提交；答题节点提交平台给的标准答案并回读是否通过，不改题面、不算成绩。"
            )
        if save:
            self.cfg["task_mode"] = mode
            save_config(self.cfg)
        self._refresh_selection_hint()

    def _all_leaves_scope(self) -> bool:
        """学时模式和「只停留」都按整单元所有节点算，不限于待刷节点。"""
        var = getattr(self, "task_mode_var", None)
        return bool(var is not None and var.get() == "study") or bool(self.only_study_var.get())

    def _refresh_study_total(self) -> None:
        if not self.client:
            self.study_total_label.configure(text="平台学时：先登录", text_color=YELLOW)
            return
        scan = self._current_scan()
        if scan is None or scan.error:
            self.study_total_label.configure(text="平台学时：先扫描课程", text_color=YELLOW)
            return
        self.study_total_label.configure(text="读取中…", text_color=MUTED)
        cid = scan.course.course_id

        def work() -> None:
            try:
                durs = study_mod.read_durations(self.client, cid)
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("study_total", f"平台学时：读取失败（{exc}）"))
                return
            if durs:
                total = sum(durs.values())
                self.queue.put(("study_total", f"平台学时：{fmt_secs(total)}（{len(durs)} 个节点）"))
            else:
                self.queue.put(("study_total", "平台学时：读不到该课程的记录"))

        threading.Thread(target=work, daemon=True).start()

    # ---------- 登录结果 / 扫描 ----------

    def _start_scan(self) -> None:
        if not self.client:
            self.scan_hint.configure(text="还没有登录，先在登录卡片登录账号。", text_color=YELLOW)
            return
        if self.running:
            self.scan_hint.configure(text="正在执行任务，先停掉再扫描。", text_color=YELLOW)
            return
        self.scan_hint.configure(text="扫描中…", text_color=YELLOW)
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self) -> None:
        try:
            courses = api.bookshelf(self.client)
            try:
                home = api.home_courses(self.client)
            except PlatformError:
                home = []
            seen = {c.course_id for c in courses}
            courses += [c for c in home if c.course_id not in seen]
            if not courses:
                self.queue.put(("scan_done", []))
                return
            scans = scan_courses(self.client, courses, log=lambda m: self.queue.put(("log", m)))
            self.queue.put(("scan_done", scans))
        except PlatformError as exc:
            self.queue.put(("scan_err", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("scan_err", f"扫描出错：{exc}"))

    def _apply_scans(self, scans: list[CourseScan]) -> None:
        self.scans = scans
        self.course_vars = {}
        self.unit_vars = {}
        self.selection = {}
        for scan in self.scans:
            cid = scan.course.course_id
            todo_units = {u.unit_id for u in scan.units if u.todo_total > 0} if not scan.error else set()
            self.course_vars[cid] = ctk.BooleanVar(value=bool(todo_units))
            for u in scan.units:
                self.unit_vars[(cid, u.unit_id)] = ctk.BooleanVar(value=u.unit_id in todo_units)
            if todo_units:
                self.selection[cid] = todo_units
        ids = [s.course.course_id for s in scans]
        if self.current_course_id not in ids:
            good = next((s for s in scans if not s.error), scans[0] if scans else None)
            self.current_course_id = good.course.course_id if good else None
        self._render_courses()

    def _current_scan(self) -> CourseScan | None:
        for scan in self.scans:
            if scan.course.course_id == self.current_course_id:
                return scan
        return None

    def _on_course_pick(self, name: str) -> None:
        cid = self.course_display.get(name)
        if not cid:
            return
        self.current_course_id = cid
        self._render_courses()

    def _render_courses(self) -> None:
        for child in self.course_list.winfo_children():
            child.destroy()
        self.panel_pick = None
        if not self.scans:
            self.course_display = {}
            self.course_menu.configure(values=["—"])
            self.course_menu_var.set("—")
            ctk.CTkLabel(self.course_list, text="没有课程", font=(FONT, 12), text_color=FAINT).pack(pady=12)
            self._refresh_selection_hint()
            return

        values: list[str] = []
        display: dict[str, str] = {}
        for idx, scan in enumerate(self.scans):
            name = f"《{scan.course.short_name}》"
            if name in display:
                name = f"{name} #{idx + 1}"
            if scan.error:
                name += "（读取失败）"
            values.append(name)
            display[name] = scan.course.course_id
        self.course_display = display
        if self.current_course_id not in display.values():
            self.current_course_id = self.scans[0].course.course_id
        self.course_menu.configure(values=values)
        cur_name = next(k for k, v in display.items() if v == self.current_course_id)
        self.course_menu_var.set(cur_name)

        scan = self._current_scan()
        if scan is not None:
            self._course_block(scan)
        self._refresh_selection_hint()

    def _course_block(self, scan: CourseScan) -> None:
        wrap = ctk.CTkFrame(self.course_list, corner_radius=12, fg_color="#0c1630", border_width=1, border_color="#1c2b4d")
        wrap.pack(fill="x")

        head = ctk.CTkFrame(wrap, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(10, 2))
        ctk.CTkLabel(head, text=f"《{scan.course.short_name}》", font=(FONT, 12, "bold"), text_color=TEXT).pack(side="left")
        ctk.CTkLabel(head, text=f"{scan.leaf_done}/{scan.leaf_total} · {scan.percent:.0f}%", font=(FONT, 12, "bold"), text_color=GOLD_LIGHT).pack(side="right")

        pb = ctk.CTkProgressBar(wrap, height=5, corner_radius=3, fg_color="#182644", progress_color=GOLD)
        pb.set(max(0.0, min(1.0, scan.percent / 100.0)))
        pb.pack(fill="x", padx=12, pady=(4, 4))

        if scan.error:
            ctk.CTkLabel(wrap, text=f"读取失败：{scan.error}", font=(FONT, 11), text_color=RED).pack(anchor="w", padx=14, pady=(0, 10))
            return
        ctk.CTkLabel(wrap, text=scan.status_text(), font=(FONT, 11), text_color=MUTED).pack(anchor="w", padx=14, pady=(0, 4))

        row = ctk.CTkFrame(wrap, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(2, 10))
        self.panel_pick = ctk.CTkLabel(row, text="", font=(FONT, 11), text_color=TEXT_DIM)
        self.panel_pick.pack(side="left")
        self._ghost(row, "全不选", self._select_none, width=74).pack(side="right", padx=(6, 0))
        self._ghost(row, "全选待刷", self._select_all, width=86).pack(side="right", padx=(6, 0))
        self._primary(row, "选择单元…", self._open_unit_dialog, width=106, height=28).pack(side="right")

    def _open_unit_dialog(self) -> None:
        """Welearn 式弹窗：按单元勾选，改完点确定才生效。"""
        scan = self._current_scan()
        if scan is None or scan.error:
            messagebox.showinfo("选择单元", "当前课程没有可选择的单元。")
            return
        cid = scan.course.course_id

        dlg = ctk.CTkToplevel(self)
        dlg.title("选择单元")
        dlg.geometry("560x640")
        dlg.minsize(460, 480)
        dlg.configure(fg_color=BG)
        dlg.transient(self)

        head = ctk.CTkFrame(dlg, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(16, 4))
        ctk.CTkLabel(head, text=f"选择单元 · 《{scan.course.short_name}》", font=(FONT, 15, "bold"), text_color=TEXT).pack(anchor="w")
        hint = ctk.CTkLabel(head, text="", font=(FONT, 11), text_color=MUTED)
        hint.pack(anchor="w", pady=(4, 0))

        local: dict[str, ctk.BooleanVar] = {
            u.unit_id: ctk.BooleanVar(value=u.unit_id in (self.selection.get(cid) or set()))
            for u in scan.units
        }

        def update_hint() -> None:
            picked = {uid for uid, v in local.items() if v.get()}
            n = 0
            for u in scan.units:
                if u.unit_id in picked:
                    n += len(u.leaves) if self._all_leaves_scope() else u.todo_total
            hint.configure(text=f"已选 {len(picked)} / {len(scan.units)} 个单元 · {n} 个节点（本课程待刷 {scan.todo_total}）")

        def set_all_todo() -> None:
            all_units = self._all_leaves_scope()
            for u in scan.units:
                local[u.unit_id].set(all_units or u.todo_total > 0)
            update_hint()

        def clear_all() -> None:
            for v in local.values():
                v.set(False)
            update_hint()

        bar = ctk.CTkFrame(dlg, fg_color="transparent")
        bar.pack(fill="x", padx=20, pady=(2, 8))
        self._ghost(bar, "全选待刷", set_all_todo, width=88, height=28).pack(side="left")
        self._ghost(bar, "清空", clear_all, width=64).pack(side="left", padx=(8, 0))

        scroll = ctk.CTkScrollableFrame(dlg, corner_radius=12, fg_color=CARD, border_color=BORDER, border_width=1)
        scroll.pack(fill="both", expand=True, padx=20, pady=(0, 8))
        for u in scan.units:
            row = ctk.CTkFrame(scroll, fg_color="transparent")
            row.pack(fill="x", padx=6, pady=4)
            self._check(row, f"第 {u.index} 单元", local[u.unit_id], command=update_hint).pack(side="left")
            detail = f"{u.done}/{u.total} · {u.summary()}" if u.total else "暂无节点"
            ctk.CTkLabel(row, text=detail, font=(FONT, 11), text_color=GREEN if u.todo_total == 0 else MUTED).pack(side="right")

        foot = ctk.CTkFrame(dlg, fg_color="transparent")
        foot.pack(fill="x", padx=20, pady=(0, 16))

        def close() -> None:
            try:
                dlg.grab_release()
            except Exception:  # noqa: BLE001
                pass
            dlg.destroy()

        def confirm() -> None:
            sel = {uid for uid, v in local.items() if v.get()}
            self.selection[cid] = sel
            cvar = self.course_vars.get(cid)
            if cvar is not None:
                cvar.set(bool(sel))
            for u in scan.units:
                var = self.unit_vars.get((cid, u.unit_id))
                if var is not None:
                    var.set(u.unit_id in sel)
            close()
            self._render_courses()

        self._ghost(foot, "取消", close, width=84, height=34).pack(side="right")
        self._primary(foot, "确定", confirm, width=110, height=34).pack(side="right", padx=(0, 8))
        update_hint()
        dlg.protocol("WM_DELETE_WINDOW", close)
        dlg.lift()
        try:
            dlg.grab_set()
        except Exception:  # noqa: BLE001
            pass
        dlg.after(80, dlg.focus_force)

    def _set_unit_vars(self, cid: str, picked: set[str]) -> None:
        for u in self._current_scan().units if self._current_scan() else []:
            var = self.unit_vars.get((cid, u.unit_id))
            if var is not None:
                var.set(u.unit_id in picked)

    def _select_all(self) -> None:
        scan = self._current_scan()
        if scan is None or scan.error:
            return
        cid = scan.course.course_id
        picked = {u.unit_id for u in scan.units if self._all_leaves_scope() or u.todo_total > 0}
        self.selection[cid] = picked
        self._set_unit_vars(cid, picked)
        cvar = self.course_vars.get(cid)
        if cvar is not None:
            cvar.set(bool(picked))
        self._refresh_selection_hint()

    def _select_none(self) -> None:
        scan = self._current_scan()
        if scan is None:
            return
        cid = scan.course.course_id
        self.selection[cid] = set()
        if not scan.error:
            self._set_unit_vars(cid, set())
        cvar = self.course_vars.get(cid)
        if cvar is not None:
            cvar.set(False)
        self._refresh_selection_hint()

    def _selected_leaves_for(self, scan: CourseScan) -> int:
        cid = scan.course.course_id
        picked = self.selection.get(cid) or set()
        total = 0
        for u in scan.units:
            if u.unit_id in picked:
                total += len(u.leaves) if self._all_leaves_scope() else u.todo_total
        return total

    def _selected_leaves(self) -> int:
        return sum(self._selected_leaves_for(scan) for scan in self.scans)

    def _refresh_selection_hint(self) -> None:
        if not self.scans:
            self.scan_hint.configure(text="登录后自动扫描", text_color=MUTED)
            return
        todocourses = [s for s in self.scans if s.todo_total > 0]
        self.scan_hint.configure(
            text=f"共 {len(self.scans)} 门课，{len(todocourses)} 门有待刷节点",
            text_color=MUTED,
        )
        scan = self._current_scan()
        if scan is not None and not scan.error and self.panel_pick is not None:
            cid = scan.course.course_id
            picked = self.selection.get(cid) or set()
            total = sum(len(u.leaves) for u in scan.units) if self._all_leaves_scope() else scan.todo_total
            self.panel_pick.configure(
                text=f"已选 {len(picked)}/{len(scan.units)} 个单元 · {self._selected_leaves_for(scan)}/{total} 个节点"
            )

    # ---------- 执行 ----------

    def _start_run(self) -> None:
        if self.running:
            return
        if not self.client:
            messagebox.showinfo("先登录", "请先在首页的「登录方式」里登录账号。")
            return
        scan = self._current_scan()
        picked: dict[str, set[str]] = {}
        if scan is not None:
            units = self.selection.get(scan.course.course_id) or set()
            if units:
                picked[scan.course.course_id] = set(units)
        if not picked:
            messagebox.showinfo("先选课", "在「选择课程」里点「选择单元…」勾选要刷的单元。")
            return
        if self.task_mode_var.get() == "study":
            self._start_study(picked)
            return
        kinds = tuple(k for k, v in self.kind_vars.items() if v.get())
        if not kinds:
            messagebox.showinfo("选类型", "至少勾一种节点类型。")
            return

        conf = MODES.get(self.cfg.get("mode", "standard"), MODES["standard"])
        opts = RunOptions.from_mode(
            self.cfg.get("mode", "standard"),
            kinds=kinds,
            delay_min=float(self.cfg.get("delay_min", conf["delay"][0])),
            delay_max=float(self.cfg.get("delay_max", conf["delay"][1])),
            max_retries=int(self.cfg.get("max_retries", 4)),
            batch_size=int(self.cfg.get("batch_size", conf["batch"])),
            cooldown_sec=int(self.cfg.get("cooldown_sec", conf["cooldown"])),
            min_gap=min(float(conf["min_gap"]), float(self.cfg.get("delay_min", conf["delay"][0]))),
            skip_passed=bool(self.cfg.get("skip_passed", True)),
            labels=False,
            study=bool(self.study_var.get()),
            only_study=bool(self.only_study_var.get()),
            workers=int(str(self.workers_var.get()) or 2),
            heartbeat_sec=float(self.cfg.get("heartbeat_sec", 60)),
            dwell_scale=float(self.cfg.get("dwell_scale", 1.0)),
        )
        self.cfg["workers"] = int(str(self.workers_var.get()) or 2)
        save_config(self.cfg)

        self.stop_event.clear()
        self.running = True
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.status_label.configure(text="● 运行中", text_color=GREEN)
        self.run_total = self.run_done = self.run_ok = self.run_fail = 0
        self.started_at = time.time()
        self.progress.set(0)
        self.run_counter.configure(text="0 / 0")
        self._log(f"开始执行：{sum(len(v) for v in picked.values())} 个单元，类型 {'/'.join(kinds)}，直接标记已看")
        threading.Thread(target=self._run_worker, args=(picked, opts), daemon=True).start()

    def _run_worker(self, picked: dict[str, set[str]], opts: RunOptions) -> None:
        try:
            by_id = {s.course.course_id: s for s in self.scans}
            for course_id, unit_ids in picked.items():
                if self.stop_event.is_set():
                    break
                scan = by_id.get(course_id)
                if scan is None:
                    continue
                self.queue.put(("log", f"\n== {scan.course.short_name} =="))
                runner = Runner(
                    self.client,
                    log=lambda m: self.queue.put(("log", m)),
                    on_progress=lambda d: self.queue.put(("progress", d)),
                    stop_event=self.stop_event,
                )
                units = [u for u in scan.units if u.unit_id in unit_ids]
                for unit in units:
                    if self.stop_event.is_set():
                        break
                    if not opts.only_study and unit.todo_total == 0:
                        continue
                    self.queue.put(("log", f"-- {unit.title}（待刷 {unit.todo_total}）"))
                    opts.unit_ids = [unit.unit_id]
                    runner.run(scan.course, opts)
            self.queue.put(("run_done", None))
        except PlatformError as exc:
            self.queue.put(("run_err", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("run_err", f"执行出错：{exc}"))

    def _start_study(self, picked: dict[str, set[str]]) -> None:
        """刷学时模式：对选中单元的每个节点开平台计时会话。"""
        scan = self._current_scan()
        if scan is None or scan.error:
            messagebox.showinfo("刷学时", "当前课程没有可用的扫描数据，先重新扫描。")
            return
        cid = scan.course.course_id
        unit_ids = set(picked.get(cid) or set())
        if not unit_ids:
            messagebox.showinfo("先选课", "在「选择课程」里勾选要刷学时的单元。")
            return
        try:
            hold_min = float(self.study_min_var.get().strip() or "1")
        except ValueError:
            messagebox.showinfo("时长", "每个节点挂机分钟数要填数字，例如 1 或 0.5。")
            return
        if hold_min <= 0:
            messagebox.showinfo("时长", "挂机分钟数要大于 0。")
            return
        if hold_min > 600:
            messagebox.showinfo("时长", "单节点挂机分钟数太大了，建议控制在 600 分钟以内。")
            return
        workers = int(str(self.workers_var.get()) or 1)
        self.cfg["study_hold_min"] = hold_min
        self.cfg["task_mode"] = "study"
        self.cfg["workers"] = workers
        save_config(self.cfg)

        self.stop_event.clear()
        self.running = True
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.status_label.configure(text="● 学时挂机中", text_color=GREEN)
        self.run_total = self.run_done = self.run_ok = self.run_fail = 0
        self.started_at = time.time()
        self.progress.set(0)
        self.run_counter.configure(text="0 / 0")
        self._log(f"开始刷学时：{len(unit_ids)} 个单元，每节点 {hold_min} 分钟，并发 {workers} 路")
        threading.Thread(
            target=self._study_worker,
            args=(scan, unit_ids, hold_min * 60.0, workers),
            daemon=True,
        ).start()

    def _study_worker(self, scan: CourseScan, unit_ids: set[str], hold_sec: float, workers: int) -> None:
        try:
            cid = scan.course.course_id
            tree = study_mod.course_tree(self.client, cid)
            all_leaves = study_mod.tree_leaves(tree)
            leaves = [leaf for leaf in all_leaves if leaf.unit_id in unit_ids]
            if not leaves:
                self.queue.put(("log", "所选单元里没有可计时的节点。"))
                self.queue.put(("run_done", None))
                return
            by_unit: dict[str, int] = {}
            for leaf in leaves:
                by_unit[leaf.unit_id] = by_unit.get(leaf.unit_id, 0) + 1
            self.queue.put(("log", f"学时模式：共 {len(leaves)} 个节点（各单元节点数 {by_unit}）"))
            runner = StudyRunner(
                self.client,
                log=lambda m: self.queue.put(("log", m)),
                on_progress=lambda d: self.queue.put(("progress", d)),
                stop_event=self.stop_event,
            )
            runner.run(cid, leaves, StudyOptions(hold_sec=hold_sec, workers=workers, retries=1))
            durs = study_mod.read_durations(self.client, cid, tree)
            if durs:
                total = sum(durs.values())
                text = f"平台学时：{fmt_secs(total)}（{len(durs)} 个节点）"
                self.queue.put(("study_total", text))
                self.queue.put(("log", f"平台学时回读：{fmt_secs(total)}（{len(durs)} 个节点）"))
            self.queue.put(("run_done", None))
        except PlatformError as exc:
            self.queue.put(("run_err", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("run_err", f"执行出错：{exc}"))

    def _stop_run(self) -> None:
        self.stop_event.set()
        self._log("已发送停止指令，等当前节点结束后退出…")
        self.status_label.configure(text="● 正在停止…", text_color=YELLOW)

    def _on_progress(self, data: dict[str, Any]) -> None:
        phase = data.get("phase")
        if phase == "start":
            self.run_total += int(data.get("total") or 0)
            self.progress.set(0)
        elif phase == "cooldown":
            self.status_label.configure(text=f"● 等上报窗口 {int(data.get('seconds') or 0)}s", text_color=YELLOW)
            self._log(f"上报窗口已满，按平台节奏等 {int(data.get('seconds') or 0)}s")
        elif phase == "study":
            left = float(data.get("left") or 0)
            self.status_label.configure(text=f"● 学时停留 · 剩 {fmt_secs(left)}", text_color=MUTED)
        elif phase == "leaf":
            current = data.get("current")
            self.run_done += 1
            if current is not None and getattr(current, "ok", False):
                self.run_ok += 1
            else:
                self.run_fail += 1
            total = max(self.run_total, 1)
            self.progress.set(min(1.0, self.run_done / total))
            self.run_counter.configure(text=f"{self.run_done} / {self.run_total}")
            cur = ""
            if current is not None:
                cur = f" · {'成功' if getattr(current, 'ok', False) else '失败'} {getattr(current, 'tab_type', '')}"
            self.status_label.configure(text=f"● 成功 {self.run_ok} · 失败 {self.run_fail}{cur}", text_color=GREEN if self.run_fail == 0 else YELLOW)

    def _finish_run(self, aborted: bool) -> None:
        self.running = False
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self.status_label.configure(text="● 已停止" if aborted else "● 已完成", text_color=MUTED if aborted else GREEN)
        state = "已停止" if aborted else "已完成"
        self._log(f"\n{state}：成功 {self.run_ok} 个，失败 {self.run_fail} 个，用时 {fmt_secs(time.time() - self.started_at)}")
        if not aborted:
            self.progress.set(1.0)
            if self.task_mode_var.get() != "study":
                self._start_scan()

    # ================= 设置 / 关于 =================

    def _build_settings_page(self) -> None:
        page = ctk.CTkFrame(self.content, corner_radius=0, fg_color="transparent")
        self.pages["settings"] = page
        ctk.CTkLabel(page, text="设置", font=(FONT, 24, "bold"), text_color=TEXT).pack(anchor="w", padx=26, pady=(20, 10))

        scroll = ctk.CTkScrollableFrame(page, corner_radius=0, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        card = ctk.CTkFrame(scroll, corner_radius=14, fg_color=CARD, border_width=1, border_color=BORDER)
        card.pack(fill="x", padx=26, pady=(0, 14))
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        ctk.CTkLabel(body, text="执行参数", font=(FONT, 15, "bold"), text_color=TEXT).pack(anchor="w")
        ctk.CTkLabel(body, text="改完点保存，下次执行生效", font=(FONT, 11), text_color=MUTED).pack(anchor="w", pady=(2, 8))

        fields = [
            ("节点间隔最小（秒）", "delay_min"),
            ("节点间隔最大（秒）", "delay_max"),
            ("每节点重试次数", "max_retries"),
            ("上报窗口（秒）", "cooldown_sec"),
            ("每窗口最多上报", "batch_size"),
            ("并发路数（1–4）", "workers"),
            ("学时停留系数（1.0 = 原速）", "dwell_scale"),
        ]
        grid = ctk.CTkFrame(body, fg_color="transparent")
        grid.pack(fill="x")
        self.set_entries: dict[str, ctk.CTkEntry] = {}
        for idx, (label, key) in enumerate(fields):
            r, c = divmod(idx, 2)
            ctk.CTkLabel(grid, text=label, font=(FONT, 11), text_color=MUTED).grid(row=r * 2, column=c, sticky="w", padx=8, pady=(8, 2))
            ent = ctk.CTkEntry(grid, height=34, corner_radius=9, font=(FONT, 12), fg_color="#0a1226", border_color=BORDER, text_color=TEXT)
            ent.insert(0, str(self.cfg.get(key, "")))
            ent.grid(row=r * 2 + 1, column=c, sticky="ew", padx=8, pady=(0, 4))
            self.set_entries[key] = ent
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        ctk.CTkLabel(
            body,
            text="提交配额按滑动窗口计算（默认每 300 秒最多 6 个，存在 data/submit_log.json，重启也生效）；主页的模式按钮会把推荐间隔/窗口/并发写入这里。",
            font=(FONT, 11),
            text_color=MUTED,
            justify="left",
            wraplength=760,
        ).pack(anchor="w", pady=(10, 8))
        self._primary(body, "保存设置", self._save_settings, width=120).pack(anchor="w")
        self.settings_msg = ctk.CTkLabel(body, text="", font=(FONT, 11), text_color=GREEN)
        self.settings_msg.pack(anchor="w", pady=(6, 0))

    def _save_settings(self) -> None:
        numeric = {
            "delay_min": float,
            "delay_max": float,
            "max_retries": int,
            "cooldown_sec": int,
            "batch_size": int,
            "workers": int,
            "dwell_scale": float,
        }
        try:
            values = {k: cast(self.set_entries[k].get().strip()) for k, cast in numeric.items()}
        except ValueError:
            self.settings_msg.configure(text="填的数字格式不对，请检查。", text_color=RED)
            return
        if values["delay_max"] < values["delay_min"]:
            values["delay_min"], values["delay_max"] = values["delay_max"], values["delay_min"]
        values["workers"] = max(1, min(4, values["workers"]))
        self.cfg.update(values)
        save_config(self.cfg)
        self.workers_var.set(str(values["workers"]))
        self.settings_msg.configure(text="已保存，下次执行生效。", text_color=GREEN)

    def _build_about_page(self) -> None:
        page = ctk.CTkFrame(self.content, corner_radius=0, fg_color="transparent")
        self.pages["about"] = page
        ctk.CTkLabel(page, text="关于", font=(FONT, 24, "bold"), text_color=TEXT).pack(anchor="w", padx=26, pady=(20, 10))
        card = ctk.CTkFrame(page, corner_radius=14, fg_color=CARD, border_width=1, border_color=BORDER)
        card.pack(fill="x", padx=26)
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=18)
        ctk.CTkLabel(body, text=f"{APP_NAME}  v{APP_VERSION}", font=(FONT, 16, "bold"), text_color=TEXT).pack(anchor="w", pady=(0, 10))
        ctk.CTkLabel(
            body,
            text="纯协议实现的学习助手：登录 → 扫描 → 自选单元 → 上报完成 → 回读校验。\n"
            "文本/视频走 submitType=2 标记已看；答题节点提交平台给的标准答案（submitType=1），回读 state.pass 确认通过。\n"
            "刷学时模式走平台实时时间线会话（unipusio），按挂机墙钟 1:1 记入选中节点时长；并发只分摊总时长，不叠加。\n"
            "提交配额按滑动窗口计算，实测 5 分钟约 6 次。",
            font=(FONT, 12),
            text_color=TEXT_DIM,
            justify="left",
        ).pack(anchor="w")

    def _build_donate_page(self) -> None:
        page = ctk.CTkFrame(self.content, corner_radius=0, fg_color="transparent")
        self.pages["donate"] = page
        ctk.CTkLabel(page, text="赞助", font=(FONT, 24, "bold"), text_color=TEXT).pack(anchor="w", padx=26, pady=(20, 10))
        body = self._card(page)
        ctk.CTkLabel(body, text="支持作者", font=(FONT, 18, "bold"), text_color=TEXT).pack(pady=(2, 10))
        ctk.CTkLabel(
            body,
            text="此程序为免费开源项目\n如果你付了钱，请立刻退款！\n\n如果喜欢本项目\n可以微信赞赏送作者一杯咖啡 ☕\n\n你的支持就是作者开发维护的动力",
            font=(FONT, 13),
            text_color=TEXT_DIM,
            justify="center",
        ).pack(pady=(0, 14))
        ctk.CTkFrame(body, height=1, fg_color=BORDER).pack(fill="x", padx=60, pady=(0, 14))
        qr = ui_assets.ctki("donate_qr.jpg", (300, 240))
        if qr is not None:
            ctk.CTkLabel(body, image=qr, text="").pack(pady=(0, 8))
        else:
            ctk.CTkLabel(body, text="（赞赏码图片未找到）", font=(FONT, 12), text_color=MUTED, height=230).pack(pady=(0, 8))
        ctk.CTkLabel(body, text="微信扫码即可赞赏", font=(FONT, 12), text_color=MUTED).pack(pady=(0, 14))
        self._ghost(body, "下次一定", lambda: self._show("home"), width=160, height=36).pack(pady=(0, 8))

    # ================= 日志 / 队列 / 页面 =================

    def _show(self, key: str) -> None:
        if key == "home":
            for name, page in self.pages.items():
                page.pack_forget()
            self.home_scroll.pack(fill="both", expand=True)
        else:
            self.home_scroll.pack_forget()
            for name, page in self.pages.items():
                page.pack_forget()
            self.pages[key].pack(fill="both", expand=True)
        for name, btn in self.nav_buttons.items():
            active = name == key
            btn.configure(fg_color=CARD_HI if active else "transparent", text_color="#ffffff" if active else TEXT_DIM)

    def _append_log(self, line: str) -> None:
        try:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        except Exception:  # noqa: BLE001
            pass

    def _log(self, text: str) -> None:
        self._append_log(time.strftime("[%H:%M:%S] ") + text)

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _export_log(self) -> None:
        try:
            default = time.strftime("unipus_log_%Y%m%d_%H%M%S.txt")
            path = filedialog.asksaveasfilename(title="导出运行日志", defaultextension=".txt", initialfile=default)
            if not path:
                return
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self.log_box.get("1.0", "end").strip() + "\n")
            self._log(f"日志已导出：{path}")
        except OSError as exc:
            self._log(f"日志导出失败：{exc}")

    def _pump(self) -> None:
        try:
            while True:
                kind, data = self.queue.get_nowait()
                if kind == "log":
                    self._append_log(str(data))
                elif kind == "login_creds":
                    creds, nickname = data
                    self._after_login(creds, nickname=nickname)
                elif kind == "login_ok":
                    creds, text = data
                    self.creds = creds
                    self.account_chip.configure(text=f" {text} ", text_color=GOLD_LIGHT)
                    self.login_msg.configure(text=f"已登录 · {text}", text_color=GREEN)
                    self._render_saved()
                    self._start_scan()
                elif kind == "login_err":
                    self.login_msg.configure(text=str(data), text_color=RED)
                elif kind == "scan_done":
                    self._apply_scans(data)
                elif kind == "scan_err":
                    self.scan_hint.configure(text=f"扫描失败：{data}", text_color=RED)
                    self._log(f"扫描失败：{data}")
                elif kind == "progress":
                    self._on_progress(data)
                elif kind == "study_total":
                    self.study_total_label.configure(text=str(data), text_color=GOLD_LIGHT)
                elif kind == "run_done":
                    self._finish_run(aborted=self.stop_event.is_set())
                elif kind == "run_err":
                    self._log(f"[错误] {data}")
                    self._finish_run(aborted=True)
        except queue.Empty:
            pass
        self.after(120, self._pump)

    def _on_close(self) -> None:
        for anim in getattr(self, "animators", []):
            anim.stop()
        if self.running:
            if not messagebox.askyesno("正在执行", "任务还没跑完，确定要退出吗？"):
                return
            self.stop_event.set()
        self.destroy()


def main() -> None:
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
