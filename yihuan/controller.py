"""异环游戏专属控制器：把 core 里的通用能力拼装成这个游戏要用的操作接口。

伪激活、键鼠注入、节奏抖动都在 core 实现：
- `core.activation.FakeActivator`  后台窗口伪激活（UE 引擎通用）
- `core.input`                     键鼠注入的各种方式
- `core.humanizer`                 节奏随机化

换一个游戏（比如鸣潮）时，照这个结构再写一份控制器即可，
不需要再碰伪激活、消息发送这些底层细节。
"""
import win32con
import win32gui

from core.activation import FakeActivator
from core.humanizer import Humanizer
from core.input import Keyboard


class YihuanController:
    def __init__(self, hwnd, humanizer=None):
        self.hwnd = hwnd
        self.humanizer = humanizer if humanizer is not None else Humanizer("off")
        self.activator = FakeActivator(hwnd)

    # ---------- 伪激活 ----------
    def start_fake_activate_thread(self):
        self.activator.start()

    def stop_fake_activate_thread(self):
        self.activator.stop()

    # ---------- 键盘 ----------
    def press_key(self, vk_code, hold_ms=50):
        """低频按键（抛竿、ESC 结算）：每次操作前都激活一次并等待落定"""
        self.activator.touch()
        hold = int(round(self.humanizer.jitter(hold_ms / 1000.0) * 1000))
        Keyboard.press_key(self.hwnd, vk_code, method='message', hold_ms=max(10, hold))

    def key_down(self, vk_code):
        """溜鱼用的高频按住。

        每次下发前轻量激活一次：activate 只是同步发一条 WM_ACTIVATE，不等待落定，
        开销远小于完整 touch（40ms），但能让游戏窗口保持激活态。
        实测溜鱼偶尔「按了没反应」，表现为游戏收不到 A/D——补上这次激活后正常。
        """
        self.activator.activate()
        win32gui.SendMessage(self.hwnd, win32con.WM_KEYDOWN, vk_code, 0)

    def key_up(self, vk_code):
        win32gui.SendMessage(self.hwnd, win32con.WM_KEYUP, vk_code, 0)

    # ---------- 鼠标 ----------
    def click(self, x, y):
        """后台鼠标点击（客户区坐标）"""
        from core.input import Mouse

        self.activator.touch()
        Mouse.click_client(self.hwnd, x, y, method='message', humanizer=self.humanizer)
