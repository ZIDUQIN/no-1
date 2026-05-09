#!/usr/bin/env python3
"""Pomodoro Timer — 桌面番茄钟"""

import tkinter as tk
from tkinter import ttk, messagebox
import time
import threading
import json
import os
import sys
from pathlib import Path
from datetime import datetime

# ── 配置 ────────────────────────────────────────────────────────────────
CONFIG_DIR = Path.home() / ".pomodoro"
CONFIG_FILE = CONFIG_DIR / "settings.json"
STATE_FILE = CONFIG_DIR / "state.json"

DEFAULT_CONFIG = {
    "work_min": 25,
    "break_min": 5,
    "long_break_min": 15,
    "pomodoros_before_long_break": 4,
    "always_on_top": True,
    "volume": 0.7,
    "theme": "light",
}

THEMES = {
    "light": {
        "bg": "#f5f0eb", "fg": "#2d2d2d",
        "card": "#ffffff", "accent": "#e74c3c",
        "accent2": "#27ae60", "btn_bg": "#ffffff",
        "btn_fg": "#2d2d2d", "btn_hover": "#f0ebe6",
        "progress_bg": "#e0ddd9", "progress_fg": "#e74c3c",
        "stats_fg": "#888481", "title_fg": "#2d2d2d",
    },
    "dark": {
        "bg": "#1e1e2e", "fg": "#cdd6f4",
        "card": "#313244", "accent": "#f38ba8",
        "accent2": "#a6e3a1", "btn_bg": "#45475a",
        "btn_fg": "#cdd6f4", "btn_hover": "#585b70",
        "progress_bg": "#45475a", "progress_fg": "#f38ba8",
        "stats_fg": "#a6adc8", "title_fg": "#cdd6f4",
    },
    "garden": {
        "bg": "#f0f7f0", "fg": "#2d3a2d",
        "card": "#ffffff", "accent": "#4a9e6b",
        "accent2": "#c8a96e", "btn_bg": "#ffffff",
        "btn_fg": "#2d3a2d", "btn_hover": "#e8f0e8",
        "progress_bg": "#dce8dc", "progress_fg": "#4a9e6b",
        "stats_fg": "#7a9a7a", "title_fg": "#2d3a2d",
    },
}


# ── 音频（纯 Python 实现）───────────────────────────────────────────────
def _generate_tone(freq=880, duration=0.3, sample_rate=44100):
    """生成一个正弦波音调（字节序列，WAV 格式）。"""
    import struct
    import math

    n_samples = int(sample_rate * duration)
    data = []
    for i in range(n_samples):
        t = i / sample_rate
        # 渐入渐出避免爆音
        envelope = min(1.0, i / 200, (n_samples - i) / 200)
        val = int(16000 * math.sin(2 * math.pi * freq * t) * envelope)
        data.append(struct.pack("<h", val))
    return b"".join(data)


def _build_wav(tones):
    """将多个 tone 拼成 WAV 字节。"""
    import struct

    sample_rate = 44100
    audio_data = b"".join(tones)
    data_size = len(audio_data)
    # WAV header
    header = struct.pack(
        "<4sI4s4sIHHIIHH",
        b"RIFF", 36 + data_size, b"WAVE",
        b"fmt ", 16, 1, 1,  # PCM, mono
        sample_rate, sample_rate * 2, 2, 16,
    )
    return header + struct.pack("<4sI", b"data", data_size) + audio_data


def play_notification():
    """播放提示音（使用 winsound 或写入临时文件播放）。"""
    tones = [
        _generate_tone(880, 0.15),
        _generate_tone(0, 0.08),
        _generate_tone(1100, 0.15),
        _generate_tone(0, 0.08),
        _generate_tone(1320, 0.25),
    ]
    wav = _build_wav(tones)

    if sys.platform == "win32":
        import tempfile
        import winsound
        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        try:
            tmp.write(wav)
            tmp.close()
            winsound.PlaySound(tmp.name, winsound.SND_ASYNC)
        finally:
            os.unlink(tmp.name)
    else:
        import tempfile
        import subprocess
        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        try:
            tmp.write(wav)
            tmp.close()
            for cmd in (["paplay", tmp.name], ["aplay", tmp.name],
                        ["ffplay", "-nodisp", "-autoexit", tmp.name]):
                try:
                    subprocess.Popen(cmd, stderr=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL)
                    break
                except FileNotFoundError:
                    continue
        finally:
            os.unlink(tmp.name)


# ── 主应用 ──────────────────────────────────────────────────────────────
class PomodoroApp:
    PHASE_WORK = "work"
    PHASE_BREAK = "break"
    PHASE_LONG_BREAK = "long_break"

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("番茄钟")
        self.root.minsize(380, 480)

        self.config = self._load_config()
        self._apply_theme()

        # 状态
        self.phase = self.PHASE_WORK
        self.total_seconds = self.config["work_min"] * 60
        self.remaining = self.total_seconds
        self.running = False
        self.completed_pomodoros = 0
        self.daily_count = 0
        self.timer_job = None
        self.start_time = None

        self._build_ui()
        self._update_display()
        self._check_daily_reset()
        self._restore_state()

        # 窗口置顶
        self.root.attributes("-topmost", self.config.get("always_on_top", True))

        # 窗口关闭处理
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # 快捷键
        self.root.bind("<space>", lambda e: self.toggle())
        self.root.bind("<Escape>", lambda e: self.reset())
        self.root.bind("<r>", lambda e: self.reset())

    # ── 配置 ──────────────────────────────────────────────────────────
    def _load_config(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_FILE.exists():
            try:
                loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                return {**DEFAULT_CONFIG, **loaded}
            except Exception:
                pass
        return dict(DEFAULT_CONFIG)

    def _save_config(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(
            json.dumps(self.config, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _save_state(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data = {
            "completed_pomodoros": self.completed_pomodoros,
            "daily_count": self.daily_count,
            "phase": self.phase,
            "remaining": self.remaining,
            "total_seconds": self.total_seconds,
            "running": False,
        }
        STATE_FILE.write_text(
            json.dumps(data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _restore_state(self):
        if STATE_FILE.exists():
            try:
                data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                self.completed_pomodoros = data.get("completed_pomodoros", 0)
                self.daily_count = data.get("daily_count", 0)
            except Exception:
                pass

    def _check_daily_reset(self):
        """跨日重置 daily_count，简单以日期变化判断。"""
        stamp_file = CONFIG_DIR / "last_date.txt"
        today = datetime.now().strftime("%Y-%m-%d")
        if stamp_file.exists():
            last = stamp_file.read_text(encoding="utf-8").strip()
            if last != today:
                self.daily_count = 0
        stamp_file.write_text(today, encoding="utf-8")

    # ── 主题 ──────────────────────────────────────────────────────────
    def _apply_theme(self):
        theme = self.config.get("theme", "light")
        self.colors = THEMES.get(theme, THEMES["light"])

    def _cycle_theme(self):
        keys = list(THEMES.keys())
        current = self.config.get("theme", "light")
        idx = (keys.index(current) + 1) % len(keys)
        self.config["theme"] = keys[idx]
        self._apply_theme()
        self._save_config()
        self._rebuild_ui()

    # ── UI 构建 ──────────────────────────────────────────────────────
    def _build_ui(self):
        C = self.colors
        root = self.root
        root.configure(bg=C["bg"])

        # 主容器
        self.main = tk.Frame(root, bg=C["bg"])
        self.main.pack(fill=tk.BOTH, expand=True, padx=20, pady=20)

        # 标题栏
        title_frame = tk.Frame(self.main, bg=C["bg"])
        title_frame.pack(fill=tk.X, pady=(0, 8))

        tk.Label(
            title_frame, text="🍅 番茄钟", font=("Segoe UI", 16, "bold"),
            bg=C["bg"], fg=C["title_fg"],
        ).pack(side=tk.LEFT)

        # 主题切换按钮
        self.theme_btn = tk.Label(
            title_frame, text="🎨", font=("Segoe UI", 14),
            bg=C["bg"], fg=C["stats_fg"], cursor="hand2",
        )
        self.theme_btn.pack(side=tk.RIGHT, padx=2)
        self.theme_btn.bind("<Button-1>", lambda e: self._cycle_theme())

        # 设置按钮
        self.settings_btn = tk.Label(
            title_frame, text="⚙", font=("Segoe UI", 14),
            bg=C["bg"], fg=C["stats_fg"], cursor="hand2",
        )
        self.settings_btn.pack(side=tk.RIGHT, padx=2)
        self.settings_btn.bind("<Button-1>", lambda e: self._open_settings())

        # 卡片
        card = tk.Frame(self.main, bg=C["card"], padx=20, pady=20)
        card.pack(fill=tk.BOTH, expand=True)
        card.config(highlightbackground=C["progress_bg"],
                    highlightthickness=1, highlightcolor=C["progress_bg"])

        # 阶段标签
        self.phase_label = tk.Label(
            card, text="专注", font=("Segoe UI", 12),
            bg=C["card"], fg=C["accent"],
        )
        self.phase_label.pack(pady=(0, 4))

        # 番茄计数
        self.tomato_label = tk.Label(
            card, text="", font=("Segoe UI", 10),
            bg=C["card"], fg=C["stats_fg"],
        )
        self.tomato_label.pack(pady=(0, 10))

        # 圆形进度画布
        self.progress_size = 220
        self.canvas = tk.Canvas(
            card, width=self.progress_size, height=self.progress_size,
            bg=C["card"], highlightthickness=0,
        )
        self.canvas.pack(pady=4)

        # 绘制圆形进度条
        cx = cy = self.progress_size // 2
        r = 90
        self.progress_bg_arc = self.canvas.create_arc(
            cx - r, cy - r, cx + r, cy + r,
            start=90, extent=360,
            outline="", fill=C["progress_bg"],
            width=0,
        )
        self.progress_fg_arc = self.canvas.create_arc(
            cx - r, cy - r, cx + r, cy + r,
            start=90, extent=360,
            outline="", fill="",
            width=0,
        )
        # 内圆（遮罩）
        inner_r = r - 14
        self.inner_circle = self.canvas.create_oval(
            cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r,
            fill=C["card"], outline="",
        )

        # 时间文字
        self.time_text = self.canvas.create_text(
            cx, cy - 8, text="25:00",
            font=("Segoe UI", 44, "bold"),
            fill=C["fg"], anchor=tk.CENTER,
        )
        self.status_text = self.canvas.create_text(
            cx, cy + 36, text="",
            font=("Segoe UI", 11),
            fill=C["stats_fg"], anchor=tk.CENTER,
        )

        # 按钮行
        btn_frame = tk.Frame(card, bg=C["card"])
        btn_frame.pack(pady=(12, 0))

        self.start_btn = tk.Button(
            btn_frame, text="▶ 开始", width=8,
            font=("Segoe UI", 11, "bold"),
            bg=C["accent"], fg="white",
            activebackground=C["accent"], activeforeground="white",
            relief=tk.FLAT, cursor="hand2",
            command=self.toggle,
        )
        self.start_btn.pack(side=tk.LEFT, padx=4)

        self.reset_btn = tk.Button(
            btn_frame, text="↺ 重置", width=8,
            font=("Segoe UI", 11),
            bg=C["btn_bg"], fg=C["btn_fg"],
            activebackground=C["btn_hover"],
            relief=tk.FLAT, cursor="hand2",
            command=self.reset,
        )
        self.reset_btn.pack(side=tk.LEFT, padx=4)

        self.skip_btn = tk.Button(
            btn_frame, text="⏭ 跳过", width=8,
            font=("Segoe UI", 11),
            bg=C["btn_bg"], fg=C["btn_fg"],
            activebackground=C["btn_hover"],
            relief=tk.FLAT, cursor="hand2",
            command=self.skip_phase,
        )
        self.skip_btn.pack(side=tk.LEFT, padx=4)

        # 模式切换（单击卡片上的阶段切换）
        self.mode_frame = tk.Frame(card, bg=C["card"])
        self.mode_frame.pack(pady=(10, 0))

        self.work_mode_btn = tk.Label(
            self.mode_frame, text=" 专注 ", font=("Segoe UI", 10),
            bg=C["card"], fg=C["accent"], cursor="hand2",
        )
        self.work_mode_btn.pack(side=tk.LEFT, padx=2)
        self.work_mode_btn.bind("<Button-1>", lambda e: self._switch_phase(self.PHASE_WORK))

        sep = tk.Label(self.mode_frame, text="|", font=("Segoe UI", 10),
                       bg=C["card"], fg=C["stats_fg"])
        sep.pack(side=tk.LEFT, padx=2)

        self.break_mode_btn = tk.Label(
            self.mode_frame, text=" 休息 ", font=("Segoe UI", 10),
            bg=C["card"], fg=C["stats_fg"], cursor="hand2",
        )
        self.break_mode_btn.pack(side=tk.LEFT, padx=2)
        self.break_mode_btn.bind("<Button-1>", lambda e: self._switch_phase(self.PHASE_BREAK))

        sep2 = tk.Label(self.mode_frame, text="|", font=("Segoe UI", 10),
                        bg=C["card"], fg=C["stats_fg"])
        sep2.pack(side=tk.LEFT, padx=2)

        self.long_break_mode_btn = tk.Label(
            self.mode_frame, text=" 长休 ", font=("Segoe UI", 10),
            bg=C["card"], fg=C["stats_fg"], cursor="hand2",
        )
        self.long_break_mode_btn.pack(side=tk.LEFT, padx=2)
        self.long_break_mode_btn.bind("<Button-1>", lambda e: self._switch_phase(self.PHASE_LONG_BREAK))

        # 统计
        stats_frame = tk.Frame(self.main, bg=C["bg"])
        stats_frame.pack(fill=tk.X, pady=(10, 0))

        self.stats_label = tk.Label(
            stats_frame, text="",
            font=("Segoe UI", 10), bg=C["bg"], fg=C["stats_fg"],
        )
        self.stats_label.pack()

        # 提示
        tk.Label(
            stats_frame,
            text="Space 开始/暂停 · Esc 重置 · R 重置",
            font=("Segoe UI", 8), bg=C["bg"], fg=C["stats_fg"],
        ).pack(pady=(4, 0))

        self._update_mode_buttons()
        self._update_stats()

    def _rebuild_ui(self):
        for w in self.main.winfo_children():
            w.destroy()
        self._build_ui()
        self._update_display()

    # ── 设置窗口 ──────────────────────────────────────────────────────
    def _open_settings(self):
        win = tk.Toplevel(self.root)
        win.title("设置")
        win.configure(bg=self.colors["card"])
        win.resizable(False, False)

        C = self.colors
        fields = [
            ("work_min",       "工作时长 (分钟)", 1, 120),
            ("break_min",      "短休时长 (分钟)", 1, 60),
            ("long_break_min", "长休时长 (分钟)", 1, 120),
            ("pomodoros_before_long_break", "长休间隔 (番茄数)", 1, 20),
        ]
        entries = {}

        for i, (key, label, minv, maxv) in enumerate(fields):
            tk.Label(win, text=label, font=("Segoe UI", 10),
                     bg=C["card"], fg=C["fg"]).grid(
                row=i, column=0, padx=12, pady=6, sticky=tk.W)

            var = tk.StringVar(value=str(self.config.get(key, "")))
            entry = tk.Entry(win, textvariable=var, width=8,
                             font=("Segoe UI", 10),
                             bg=C["btn_bg"], fg=C["fg"],
                             relief=tk.FLAT)
            entry.grid(row=i, column=1, padx=12, pady=6, sticky=tk.E)
            entries[key] = (var, minv, maxv)

        # 置顶选项
        top_var = tk.BooleanVar(value=self.config.get("always_on_top", True))
        tk.Checkbutton(
            win, text="窗口置顶", variable=top_var,
            font=("Segoe UI", 10), bg=C["card"], fg=C["fg"],
            selectcolor=C["bg"], activebackground=C["card"],
        ).grid(row=len(fields), column=0, columnspan=2, pady=4)

        def save():
            for key, (var, minv, maxv) in entries.items():
                try:
                    val = int(var.get())
                    val = max(minv, min(maxv, val))
                    self.config[key] = val
                except ValueError:
                    pass
            self.config["always_on_top"] = top_var.get()
            self._save_config()
            self.root.attributes("-topmost", self.config["always_on_top"])
            # 如果不在运行中，同步时间
            if not self.running:
                self._sync_total_time()
                self._refresh_timer()
            win.destroy()

        tk.Button(
            win, text="保存", font=("Segoe UI", 10, "bold"),
            bg=C["accent"], fg="white", relief=tk.FLAT,
            cursor="hand2", command=save,
        ).grid(row=len(fields) + 1, column=0, columnspan=2, pady=12)

        win.update_idletasks()
        win.geometry(f"+{self.root.winfo_x() + 60}+{self.root.winfo_y() + 60}")
        win.transient(self.root)
        win.grab_set()
        win.focus_set()

    # ── 核心逻辑 ──────────────────────────────────────────────────────
    def _get_phase_duration(self, phase=None):
        phase = phase or self.phase
        if phase == self.PHASE_WORK:
            return self.config["work_min"] * 60
        elif phase == self.PHASE_LONG_BREAK:
            return self.config["long_break_min"] * 60
        else:
            return self.config["break_min"] * 60

    def _sync_total_time(self):
        self.total_seconds = self._get_phase_duration()
        if self.remaining > self.total_seconds:
            self.remaining = self.total_seconds

    def _switch_phase(self, phase):
        if self.running:
            return
        self.phase = phase
        self.total_seconds = self._get_phase_duration()
        self.remaining = self.total_seconds
        self._update_display()
        self._update_mode_buttons()

    def toggle(self):
        if self.running:
            self._pause()
        else:
            self._start()

    def _start(self):
        if self.remaining <= 0:
            self.reset()
        self.running = True
        self.start_time = time.monotonic()
        self.start_btn.config(text="⏸ 暂停")
        self._tick()

    def _pause(self):
        self.running = False
        if self.timer_job:
            self.root.after_cancel(self.timer_job)
            self.timer_job = None
        self.start_btn.config(text="▶ 继续")

    def reset(self):
        self.running = False
        if self.timer_job:
            self.root.after_cancel(self.timer_job)
            self.timer_job = None
        self.total_seconds = self._get_phase_duration()
        self.remaining = self.total_seconds
        self.start_btn.config(text="▶ 开始")
        self._update_display()
        self.canvas.itemconfig(self.status_text, text="")

    def skip_phase(self):
        was_running = self.running
        if self.running:
            self._pause()
        self._advance_phase()
        if was_running:
            self._start()

    def _advance_phase(self):
        """切换到下一阶段。"""
        if self.phase == self.PHASE_WORK:
            self.completed_pomodoros += 1
            self.daily_count += 1
            self._save_state()
            # 判断是短休还是长休
            if (self.completed_pomodoros %
                    self.config["pomodoros_before_long_break"] == 0):
                self.phase = self.PHASE_LONG_BREAK
            else:
                self.phase = self.PHASE_BREAK
        else:
            self.phase = self.PHASE_WORK

        self.total_seconds = self._get_phase_duration()
        self.remaining = self.total_seconds
        self._update_display()
        self._update_mode_buttons()

    def _tick(self):
        if not self.running:
            return

        elapsed = time.monotonic() - self.start_time
        self.remaining = max(0, self.total_seconds - int(elapsed))

        self._update_display()

        if self.remaining <= 0:
            self.running = False
            self.start_btn.config(text="▶ 开始")
            self._on_timer_complete()
            return

        # 进度条动画
        self._update_progress()

        self.timer_job = self.root.after(200, self._tick)

    def _on_timer_complete(self):
        """计时结束：通知 + 切换阶段。"""
        self.canvas.itemconfig(self.status_text, text="⏰ 时间到！")
        self._update_progress(full=True)

        # 播放通知
        threading.Thread(target=play_notification, daemon=True).start()

        # 请求焦点
        self.root.lift()
        self.root.focus_force()
        self.root.attributes("-topmost", True)
        self.root.after(500, lambda: self.root.attributes(
            "-topmost", self.config.get("always_on_top", True)))

        # 自动切换阶段
        self._advance_phase()
        self._update_display()
        self._update_stats()

    # ── 显示 ──────────────────────────────────────────────────────────
    def _update_display(self):
        mins = self.remaining // 60
        secs = self.remaining % 60
        self.canvas.itemconfig(
            self.time_text,
            text=f"{mins:02d}:{secs:02d}",
        )

        if self.phase == self.PHASE_WORK:
            label = "🍅 专注中"
            color = self.colors["accent"]
        elif self.phase == self.PHASE_LONG_BREAK:
            label = "☕ 长休中"
            color = self.colors["accent2"]
        else:
            label = "☕ 休息中"
            color = self.colors["accent2"]

        self.phase_label.config(text=label, fg=color)
        self._update_progress()

        # 番茄计数
        t = "🍅" * min(self.completed_pomodoros, 10)
        if self.completed_pomodoros > 10:
            t += f" +{self.completed_pomodoros - 10}"
        self.tomato_label.config(text=t)

        # 统计
        self._update_stats()
        self._update_mode_buttons()
        self._save_state()

    def _update_progress(self, full=False):
        ratio = 1.0 if full else (self.remaining / self.total_seconds
                                   if self.total_seconds > 0 else 0)
        extent = ratio * 360
        self.canvas.itemconfig(self.progress_fg_arc, extent=extent)
        self.canvas.itemconfig(self.progress_bg_arc, extent=360 - extent)

        # 进度条颜色
        if self.phase == self.PHASE_WORK:
            color = self.colors["accent"]
        else:
            color = self.colors["accent2"]
        self.canvas.itemconfig(self.progress_fg_arc, fill=color)

    def _update_stats(self):
        self.stats_label.config(
            text=f"今日完成: {self.daily_count} 个番茄 ｜ "
                 f"总计: {self.completed_pomodoros} 个"
        )

    def _update_mode_buttons(self):
        C = self.colors
        self.work_mode_btn.config(
            fg=C["accent"] if self.phase == self.PHASE_WORK else C["stats_fg"])
        self.break_mode_btn.config(
            fg=C["accent2"] if self.phase == self.PHASE_BREAK else C["stats_fg"])
        self.long_break_mode_btn.config(
            fg=C["accent2"] if self.phase == self.PHASE_LONG_BREAK else C["stats_fg"])

    def _refresh_timer(self):
        """刷新显示的计时器（不重置 remaining）。"""
        self._update_display()
        self._update_progress()

    def _on_close(self):
        self._pause()
        self._save_state()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# ── 入口 ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = PomodoroApp()
    app.run()
