"""主界面。

布局原则
--------
1. 尺寸不写死像素：以 96 DPI 下的设计值（600x520）为基准，按系统 DPI 缩放，
   125% / 150% 缩放下窗口与文字同倍率放大，不会出现"字被截断"。
2. 禁止用 resizable(False) 锁死窗口：先按内容所需尺寸自适应，再允许用户拉伸。
3. 长文本统一给 wraplength，避免单行撑破布局。
4. 字体集中在 _build_fonts，改字号只改一处。
"""
import logging
import os
import queue
import sys
import threading
import tkinter as tk
import traceback
from tkinter import messagebox, scrolledtext, ttk

import config
from core.humanizer import Humanizer
from core.logger import attach_gui_logging, get_logger, setup_file_logging
from core.winutil import (
    find_window_by_process_name,
    get_window_client_size,
    set_dpi_aware,
)
from yihuan.fisher import Fisher

# 进程 DPI 感知必须在创建 Tk 之前设置，否则 GetClientRect 拿到的是缩放后的逻辑像素
set_dpi_aware()

FONT_FAMILY = "Microsoft YaHei"
FONT_MONO = "Consolas"

# 96 DPI 下的设计尺寸，实际尺寸 = 设计值 × DPI 倍率
DESIGN_WIDTH = 600
DESIGN_HEIGHT = 520

GUIDE_TEXT = (
    "1. 打开游戏，角色站在钓鱼点旁并进入准备状态（出现按 F 抛竿提示）\n"
    "2. 输入钓鱼次数，点击「开始钓鱼」\n"
    "3. 程序在后台运行，不会抢占前台窗口\n"
    "4. 随时可点「停止」强制结束当前任务\n"
    "5. 支持任意 16:9 分辨率，1280x720 与 1920x1080 效果最好\n"
    "6. 请以管理员身份运行本程序"
)

# 界面显示 -> Humanizer 强度
HUMANIZER_LABELS = {
    "关闭": "off",
    "轻": "light",
    "中": "medium",
}


class FisherGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("异环自动钓鱼工具")

        self.dpi_scale = self._apply_dpi_scaling()
        self.fonts = self._build_fonts()

        self.fisher = None
        self.fisher_thread = None
        self.log_queue = queue.Queue()
        self.hwnd = None
        self._poll_job = None
        self.templates_dir = self._get_templates_dir()
        self.logger = self._setup_logging()

        self._setup_ttk_style()
        self._build_ui()
        self._fit_window()

        self._find_game_window()
        self._poll_log_queue()

        # 原来定义了 on_closing 却没绑定，点 × 时工作线程不会被要求停止
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    # ---------- DPI 与字体 ----------
    def _apply_dpi_scaling(self):
        """按系统 DPI 设置 tk 缩放，返回相对 96 DPI 的倍率

        tk 的 scaling 单位是「每磅多少像素」，96 DPI 下应为 96/72≈1.333。
        125% 缩放时系统 DPI 是 120，scaling 应为 1.667。
        """
        try:
            dpi = float(self.root.winfo_fpixels("1i"))
        except Exception:
            dpi = 96.0
        if dpi <= 0:
            dpi = 96.0

        self.root.tk.call("tk", "scaling", dpi / 72.0)
        return dpi / 96.0

    def _build_fonts(self):
        return {
            "title": (FONT_FAMILY, 16, "bold"),
            "normal": (FONT_FAMILY, 9),
            "small": (FONT_FAMILY, 8),
            "button": (FONT_FAMILY, 11, "bold"),
            "log": (FONT_MONO, 9),
        }

    def _setup_ttk_style(self):
        """ttk 控件不跟随 tk 字体设置，需要单独指定，否则 Combobox 会显得矮一截"""
        style = ttk.Style()
        try:
            style.configure("TCombobox", font=self.fonts["normal"])
        except Exception:
            pass

    def _scaled(self, value):
        """设计像素 -> 当前 DPI 下的实际像素"""
        return int(round(value * self.dpi_scale))

    @staticmethod
    def _get_templates_dir():
        # 本文件位于 <root>/game/yihuan/ui.py，模板在同目录的 templates/
        local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
        if getattr(sys, "frozen", False):
            # 打包后优先用 exe 同级目录，用户想改模板直接替换 png 即可
            external = os.path.join(os.path.dirname(sys.executable), "templates")
            if os.path.isdir(external):
                return external
        return local

    @staticmethod
    def _get_log_dir():
        if getattr(sys, "frozen", False):
            base = os.path.dirname(sys.executable)
        else:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(base, "logs")

    def _setup_logging(self):
        """文件记录全部 DEBUG 日志，界面只显示 INFO（即旧版 print 的内容）"""
        logger = get_logger()
        if config.LOG_TO_FILE:
            try:
                setup_file_logging(self._get_log_dir(), "yihuan_fisher.log")
            except Exception as error:
                print("日志文件初始化失败：%s" % error)
        attach_gui_logging(self.log_queue, logging.INFO)
        return logger

    # ---------- 界面布局 ----------
    def _build_ui(self):
        fonts = self.fonts
        pad = self._scaled(15)
        gap = self._scaled(5)
        wrap = self._scaled(DESIGN_WIDTH - 70)

        tk.Label(
            self.root, text="异环自动钓鱼工具", font=fonts["title"]
        ).pack(pady=self._scaled(10))

        guide_frame = tk.LabelFrame(
            self.root, text="使用说明", font=fonts["normal"],
            padx=self._scaled(10), pady=gap
        )
        guide_frame.pack(fill="x", padx=pad, pady=gap)
        tk.Label(
            guide_frame, text=GUIDE_TEXT, justify="left",
            font=fonts["normal"], fg="#555", wraplength=wrap
        ).pack(anchor="w")

        ctrl_frame = tk.Frame(self.root)
        ctrl_frame.pack(fill="x", padx=pad, pady=self._scaled(10))

        self.lbl_window = tk.Label(
            ctrl_frame, text="正在查找游戏窗口...",
            font=fonts["normal"], fg="gray", anchor="w", justify="left",
            wraplength=wrap
        )
        self.lbl_window.pack(fill="x", pady=(0, gap))

        title_frame = tk.Frame(ctrl_frame)
        title_frame.pack(fill="x", pady=(0, gap))
        tk.Label(title_frame, text="进程名称：", font=fonts["normal"]).pack(side="left")
        self.entry_title = tk.Entry(title_frame, width=25, font=fonts["normal"])
        self.entry_title.insert(0, "HTGame.exe")
        self.entry_title.pack(side="left")
        tk.Label(
            title_frame, text="（在任务管理器 → 详细信息 → 属性中查看）",
            font=fonts["small"], fg="gray"
        ).pack(side="left", padx=(self._scaled(3), 0))

        input_frame = tk.Frame(ctrl_frame)
        input_frame.pack(fill="x", pady=(0, gap))
        tk.Label(input_frame, text="钓鱼次数：", font=fonts["normal"]).pack(side="left")
        self.entry_count = tk.Entry(input_frame, width=8, font=fonts["normal"])
        self.entry_count.insert(0, "10")
        self.entry_count.pack(side="left")
        tk.Label(input_frame, text="次", font=fonts["normal"]).pack(
            side="left", padx=(self._scaled(3), 0)
        )

        capture_frame = tk.Frame(ctrl_frame)
        capture_frame.pack(fill="x")
        tk.Label(capture_frame, text="截图方式：", font=fonts["normal"]).pack(side="left")
        self.capture_method_var = tk.StringVar(value="printwindow")
        self.combo_capture = ttk.Combobox(
            capture_frame,
            textvariable=self.capture_method_var,
            values=["printwindow", "dxcam"],
            state="readonly",
            width=15,
            font=fonts["normal"],
        )
        self.combo_capture.pack(side="left", padx=gap)
        tk.Label(
            capture_frame, text="（dxcam 需窗口不被遮挡）",
            font=fonts["small"], fg="gray"
        ).pack(side="left")

        human_frame = tk.Frame(ctrl_frame)
        human_frame.pack(fill="x", pady=(gap, 0))
        tk.Label(human_frame, text="人性化：", font=fonts["normal"]).pack(side="left")
        default_label = "轻"
        for label, value in HUMANIZER_LABELS.items():
            if value == config.HUMANIZER_LEVEL:
                default_label = label
                break
        self.humanizer_var = tk.StringVar(value=default_label)
        self.combo_humanizer = ttk.Combobox(
            human_frame,
            textvariable=self.humanizer_var,
            values=list(HUMANIZER_LABELS.keys()),
            state="readonly",
            width=15,
            font=fonts["normal"],
        )
        self.combo_humanizer.pack(side="left", padx=gap)
        tk.Label(
            human_frame, text="（输入节奏随机化，降低机械特征）",
            font=fonts["small"], fg="gray"
        ).pack(side="left")

        self.btn_toggle = tk.Button(
            self.root,
            text="开始钓鱼",
            font=fonts["button"],
            bg="#4CAF50",
            fg="white",
            activebackground="#45a049",
            width=16,
            height=1,
            command=self._on_toggle,
            cursor="hand2",
        )
        self.btn_toggle.pack(pady=self._scaled(10))

        log_frame = tk.LabelFrame(
            self.root, text="运行日志", font=fonts["normal"],
            padx=gap, pady=gap
        )
        log_frame.pack(fill="both", expand=True, padx=pad, pady=(0, self._scaled(10)))

        self.txt_log = scrolledtext.ScrolledText(
            log_frame,
            state="disabled",
            wrap="word",
            font=fonts["log"],
            height=10,
        )
        self.txt_log.pack(fill="both", expand=True)

    def _fit_window(self):
        """按内容所需尺寸设定窗口，并限制在屏幕范围内"""
        self.root.update_idletasks()

        width = max(self._scaled(DESIGN_WIDTH), self.root.winfo_reqwidth())
        height = max(self._scaled(DESIGN_HEIGHT), self.root.winfo_reqheight())

        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = min(width, screen_width - self._scaled(40))
        height = min(height, screen_height - self._scaled(80))

        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 3)
        self.root.geometry("%dx%d+%d+%d" % (width, height, x, y))
        self.root.minsize(self._scaled(520), self._scaled(420))

    # ---------- 查找游戏窗口 ----------
    def _find_game_window(self):
        process_name = self.entry_title.get().strip()
        self.hwnd = find_window_by_process_name(process_name)
        if self.hwnd:
            try:
                width, height = get_window_client_size(self.hwnd)
                if width <= 0 or height <= 0:
                    resolution = "窗口已最小化"
                else:
                    resolution = "分辨率 %dx%d" % (width, height)
            except Exception:
                resolution = "分辨率未知"
            self.lbl_window.config(
                text="已找到进程 %s（HWND:%s，%s）" % (process_name, self.hwnd, resolution),
                fg="green",
            )
        else:
            self.lbl_window.config(
                text="未找到进程 %s，请确认游戏已运行" % process_name,
                fg="red",
            )

    # ---------- 按钮 ----------
    def _on_toggle(self):
        if self.fisher and self.fisher.is_running():
            self._stop_fishing()
        else:
            self._start_fishing()

    def _start_fishing(self):
        self._find_game_window()
        if self.hwnd is None:
            messagebox.showerror("错误", "未找到游戏窗口，请检查进程名是否正确")
            return

        try:
            count = int(self.entry_count.get().strip())
            if count <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("错误", "请输入有效的正整数作为钓鱼次数")
            return

        if not os.path.exists(self.templates_dir):
            messagebox.showerror("错误", "模板目录不存在：%s" % self.templates_dir)
            return

        capture_method = self.capture_method_var.get()
        level = HUMANIZER_LABELS.get(self.humanizer_var.get(), "light")
        try:
            self.fisher = Fisher(
                self.hwnd, self.templates_dir,
                threshold=config.READY_THRESHOLD,
                capture_method=capture_method,
                humanizer=Humanizer(level),
            )
        except RuntimeError as error:
            # 分辨率不是 16:9、或缺少必需模板，都会走到这里
            messagebox.showerror("无法开始", str(error))
            return

        self.btn_toggle.config(text="停止钓鱼", bg="#f44336", activebackground="#d32f2f")
        self.entry_count.config(state="disabled")
        self.entry_title.config(state="disabled")
        self.combo_capture.config(state="disabled")
        self.combo_humanizer.config(state="disabled")

        self.txt_log.config(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.config(state="disabled")

        self.fisher_thread = threading.Thread(
            target=self._fisher_worker, args=(count,), daemon=True
        )
        self.fisher_thread.start()

    def _fisher_worker(self, count):
        try:
            self.fisher.run(count)
        except Exception:
            self.logger.exception("[异常] 钓鱼流程中断")
        finally:
            self.root.after(0, self._on_fishing_finished)

    def _stop_fishing(self):
        if self.fisher:
            self.fisher.stop()

    def _on_fishing_finished(self):
        self.btn_toggle.config(text="开始钓鱼", bg="#4CAF50", activebackground="#45a049")
        self.entry_count.config(state="normal")
        self.entry_title.config(state="normal")
        self.combo_capture.config(state="normal")
        self.combo_humanizer.config(state="normal")

    # ---------- 日志 ----------
    def _poll_log_queue(self):
        while True:
            try:
                message = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self._append_log(message)
        self._poll_job = self.root.after(100, self._poll_log_queue)

    def _append_log(self, message):
        self.txt_log.config(state="normal")
        self.txt_log.insert("end", message + "\n")
        self.txt_log.see("end")
        self.txt_log.config(state="disabled")

    def on_closing(self):
        # 先撤掉定时轮询，否则 destroy 之后回调还会触发，控制台会刷 invalid command name
        if self._poll_job is not None:
            self.root.after_cancel(self._poll_job)
            self._poll_job = None

        if self.fisher and self.fisher.is_running():
            self.fisher.stop()
            if self.fisher_thread:
                self.fisher_thread.join(timeout=1)
        self.root.destroy()


def main():
    try:
        root = tk.Tk()
        FisherGUI(root)
        root.mainloop()
    except Exception as error:
        with open("error.log", "w", encoding="utf-8") as file:
            file.write(traceback.format_exc())
        messagebox.showerror(
            "启动错误",
            "程序启动失败：%s\n请检查 error.log" % error
        )


if __name__ == "__main__":
    main()
