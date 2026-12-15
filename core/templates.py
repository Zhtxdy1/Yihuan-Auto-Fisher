"""模板资源加载：以 1280x720 为唯一基底，运行时按当前分辨率缩放。

为什么只保留一套源
------------------
实测发现 1920x1080 那套模板里有三个文件的尺寸比例是错的：
Ready 0.91、Biting 1.03、Success 1.01（正确应为 1.5 倍），
放进 1080p 画面后尺寸对不上，反而导致抛竿流程完全失效。
只有 Escape(1.44) 和 Slider(1.55) 比例正常。

所以统一以 1280x720 为基底，其他分辨率按 scale 缩放：
缩小用 INTER_AREA（保形），放大用 INTER_CUBIC。
这也正是「720p 为基底、其余等比缩放」的设计本意。
"""
import os

import cv2
import numpy as np

from core.logger import get_logger

logger = get_logger()

TEMPLATE_STEMS = {
    "ready": "Auto_Fish_Ready",
    "biting": "Auto_Fish_Biting",
    "slider": "Auto_Fish_Slider",
    "bar_left": "Auto_Fish_Bar_Left",
    "bar_right": "Auto_Fish_Bar_Right",
    "success": "Auto_Fish_Success",
    "escape": "Auto_Fish_Escape",
}

# 唯一的模板源
SOURCE_LABEL = "1280x720"
SOURCE_SCALE = 1.0


class TemplateSet:
    """一组按当前分辨率缩放好的模板。"""

    def __init__(self, templates_dir, profile):
        self.templates_dir = templates_dir
        self.profile = profile
        self.source_label = SOURCE_LABEL
        self.source_scale = SOURCE_SCALE
        self._cache = {}

    def _path(self, name):
        stem = TEMPLATE_STEMS.get(name)
        if stem is None:
            return None
        return os.path.join(self.templates_dir, f"{stem}_{self.source_label}.png")

    def _read(self, name):
        path = self._path(name)
        if path is None or not os.path.exists(path):
            return None

        # cv2.imread 在 Windows 上不支持中文路径（打包后路径含「异环自动钓鱼」），
        # 返回 None 会报「模板无法解码」。用 fromfile + imdecode 绕开。
        try:
            data = np.fromfile(path, dtype=np.uint8)
        except OSError:
            data = None

        image = None
        if data is not None and data.size > 0:
            image = cv2.imdecode(data, cv2.IMREAD_COLOR)

        if image is None:
            logger.warning(f"模板无法解码 {path}")
            return None
        return image

    def _to_target(self, image):
        factor = self.profile.scale / self.source_scale
        if abs(factor - 1.0) < 0.01:
            return image

        height, width = image.shape[:2]
        target_width = max(1, int(round(width * factor)))
        target_height = max(1, int(round(height * factor)))
        interpolation = cv2.INTER_AREA if factor < 1.0 else cv2.INTER_CUBIC
        return cv2.resize(
            image, (target_width, target_height), interpolation=interpolation
        )

    def get(self, name):
        if name in self._cache:
            return self._cache[name]

        image = self._read(name)
        if image is None:
            return None

        scaled = self._to_target(image)
        self._cache[name] = scaled
        return scaled

    def load_all(self, required=()):
        result = {}
        for name in TEMPLATE_STEMS:
            image = self.get(name)
            if image is None:
                if name in required:
                    raise RuntimeError(
                        f"缺少必需模板 {name}"
                        f"（源 {self.source_label}，目录 {self.templates_dir}）"
                    )
                logger.warning(f"模板文件不存在 {name}")
                continue
            result[name] = image

        logger.debug(
            f"[TemplateSet] 源 {self.source_label}，缩放 {self.profile.scale:.2f}x，"
            f"已加载 {len(result)} 个模板"
        )
        return result
