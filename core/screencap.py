"""窗口截图：PrintWindow（后台）与 DXCam（前台区域）两种引擎。"""
import ctypes

import numpy as np
import win32con
import win32gui
import win32ui
from core.logger import get_logger

logger = get_logger()


def capture_printwindow(hwnd):
    """
    使用 PrintWindow 截取窗口客户区（后台截图）
    返回 BGR 的 numpy 数组，失败返回 None

    GDI 对象统一放在 finally 释放：异常路径不释放会累积句柄，
    跑久了表现为截图失败，甚至 OpenCV 分配内存时报 Insufficient memory。
    """
    if hwnd is None:
        return None

    if win32gui.IsIconic(hwnd):
        return None

    client_rect = win32gui.GetClientRect(hwnd)
    width = client_rect[2] - client_rect[0]
    height = client_rect[3] - client_rect[1]
    if width <= 0 or height <= 0:
        return None

    hwnd_dc = None
    mfc_dc = None
    save_dc = None
    bitmap = None
    try:
        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(mfc_dc, width, height)
        save_dc.SelectObject(bitmap)

        result = ctypes.windll.user32.PrintWindow(
            hwnd, save_dc.GetSafeHdc(), 0x00000002
        )
        if result == 0:
            save_dc.BitBlt((0, 0), (width, height), mfc_dc, (0, 0), win32con.SRCCOPY)

        bmpstr = bitmap.GetBitmapBits(True)
        # 切掉 alpha 通道直接得到 BGR，比 cvtColor 少一次整体分配
        frame = np.frombuffer(bmpstr, dtype=np.uint8).reshape((height, width, 4))
        frame = frame[:, :, :3].copy()
        del bmpstr
        return frame
    finally:
        if bitmap is not None:
            win32gui.DeleteObject(bitmap.GetHandle())
        if save_dc is not None:
            save_dc.DeleteDC()
        if mfc_dc is not None:
            mfc_dc.DeleteDC()
        if hwnd_dc is not None:
            win32gui.ReleaseDC(hwnd, hwnd_dc)


def capture_dxcam(hwnd):
    """使用 dxcam 截取窗口区域（备用，要求窗口可见）"""
    if hwnd is None:
        return None
    if win32gui.IsIconic(hwnd):
        return None

    rect = win32gui.GetWindowRect(hwnd)
    left, top, right, bottom = rect
    if right - left <= 0 or bottom - top <= 0:
        return None

    try:
        import dxcam
        cam = dxcam.create(region=(left, top, right, bottom), output_color="BGR")
        frame = cam.grab()
        cam.release()
        return frame
    except Exception as error:
        logger.debug(f"[capture_dxcam] 异常: {error}")
        return None


def capture(hwnd, method='printwindow'):
    """
    统一截图接口
    method: 'printwindow' 或 'dxcam'

    任何异常都收敛成 None，让调用方跳过这一帧。
    否则单帧的 OpenCV 内存错误会顺着线程冒泡，把整轮任务直接终止。
    """
    try:
        if method == 'printwindow':
            return capture_printwindow(hwnd)
        if method == 'dxcam':
            return capture_dxcam(hwnd)
        return None
    except Exception as error:
        logger.debug(f"[capture] 截图失败: {error}")
        return None
