import cv2
import numpy as np
import os

def match_template_multi_scale(
    screenshot,
    template,
    scales=None,
    threshold=0.6,
    method=cv2.TM_CCOEFF_NORMED,
    return_all=False
):
    """
    template 可以是文件路径或 numpy.ndarray
    """
    # 如果 template 是字符串，读取文件
    if isinstance(template, str):
        if not os.path.exists(template):
            return False, None, None, 0.0
        template_img = cv2.imread(template)
        if template_img is None:
            return False, None, None, 0.0
    else:
        template_img = template  # 假设是 numpy array

    if screenshot is None or template_img is None:
        return False, None, None, 0.0

    # 转灰度
    screenshot_gray = cv2.cvtColor(screenshot, cv2.COLOR_BGR2GRAY) if len(screenshot.shape) == 3 else screenshot
    template_gray = cv2.cvtColor(template_img, cv2.COLOR_BGR2GRAY) if len(template_img.shape) == 3 else template_img

    h, w = template_gray.shape[:2]
    sh, sw = screenshot_gray.shape[:2]

    if scales is None:
        scales = [0.5 + i * 0.1 for i in range(11)]

    best_confidence = -1
    best_loc = None
    best_scale = 1.0
    all_matches = []

    for scale in scales:
        new_w = int(w * scale)
        new_h = int(h * scale)
        if new_w < 10 or new_h < 10 or new_w > sw or new_h > sh:
            continue

        scaled_template = cv2.resize(template_gray, (new_w, new_h), interpolation=cv2.INTER_AREA)
        result = cv2.matchTemplate(screenshot_gray, scaled_template, method)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)

        if max_val > best_confidence:
            best_confidence = max_val
            best_loc = max_loc
            best_scale = scale

        if max_val >= threshold:
            all_matches.append((max_loc, scale, max_val))

    success = best_confidence >= threshold and best_loc is not None
    if return_all:
        all_matches.sort(key=lambda x: x[2], reverse=True)
        return success, all_matches
    else:
        return success, best_loc, best_scale, best_confidence

def find_template(screenshot, template_path, scales=None, threshold=0.6, method=cv2.TM_CCOEFF_NORMED):
    """
    template_path 可以是文件路径或 numpy.ndarray
    """
    return match_template_multi_scale(screenshot, template_path, scales, threshold, method, return_all=False)


# ============ 进度条颜色定位 ============
# 实机测量（2026-12-03）：
#   绿条 720p 约 3px 高、1080p 约 11px 高，颜色 BGR≈(23,184,8)
#   滑条 720p 仅 3×9、1080p 仅 4×20，颜色 BGR≈(160,245,253)（暖白偏黄）
# 滑条比模板小 4 倍左右，模板匹配无法命中，改用按列统计的颜色分割。

def _longest_true_run(flags):
    """返回最长连续 True 段的 (start, end)，全 False 时返回 None"""
    runs = _true_runs(flags)
    if not runs:
        return None
    return max(runs, key=lambda run: run[1] - run[0])


def _true_runs(flags):
    """返回所有连续 True 段 [(start, end), ...]，end 为开区间"""
    if not flags.any():
        return []

    padded = np.concatenate(([False], flags, [False]))
    edges = np.flatnonzero(np.diff(padded.astype(np.int8)))
    return [
        (int(start), int(end))
        for start, end in zip(edges[0::2], edges[1::2])
    ]


def find_green_bar(roi, gap_tolerance=None):
    """
    在溜鱼 ROI 内定位有效区间（绿色条）
    返回 (left_x, right_x)：相对 ROI 的像素坐标；未找到返回 None

    滑条压在绿条上时会把它切成两段（滑条不是绿色），所以要先合并小间隙，
    否则最长段可能只是半条绿条，中心点会偏，控制就会出现来回摆。
    """
    if roi is None or roi.size == 0:
        return None

    blue = roi[:, :, 0].astype(int)
    green = roi[:, :, 1].astype(int)
    red = roi[:, :, 2].astype(int)

    # 阈值不能卡太死：夜间环境下绿条是偏亮的青绿色（实测 B=174 G=207 R=47），
    # 原先要求 green > blue + 40 时 G-B 只有 33，整条被排除，表现就是「晚上完全识别不到」。
    # 放宽到 G-B>15 / G-R>30 / G>100 后夜间稳定命中；
    # 白天背景植被变多，靠下面的「水平实心」过滤把碎绿挡掉。
    mask = (green > 100) & (green > red + 30) & (green > blue + 15)
    columns = mask.sum(axis=0)

    min_height = max(2, int(roi.shape[0] * 0.04))
    runs = _true_runs(columns >= min_height)
    if not runs:
        return None

    if gap_tolerance is None:
        gap_tolerance = max(6, int(roi.shape[1] * 0.013))

    merged = [list(runs[0])]
    for start, end in runs[1:]:
        if start - merged[-1][1] <= gap_tolerance:
            merged[-1][1] = end
        else:
            merged.append([start, end])

    # 排除背景植被：进度条的绿条是水平实心条，某一行的绿色像素能覆盖整段宽度；
    # 树叶/草地是零散分布的，任何一行都覆盖不满。不做这一步，
    # 合并会把这些碎绿连成一片，反而比真绿条更长。
    candidates = []
    for start, end in merged:
        width = end - start
        if width <= 0:
            continue
        row_counts = mask[:, start:end].sum(axis=1)
        if int(row_counts.max()) < width * 0.55:
            continue
        candidates.append((width, start, end))

    if not candidates:
        return None

    _, start, end = max(candidates, key=lambda item: item[0])
    return int(start), int(end - 1)


def find_slider(roi, hint=None):
    """
    在溜鱼 ROI 内定位滑条（暖白色细竖条）
    返回滑条中心 x（相对 ROI，浮点）；未找到返回 None

    hint: 上一帧的位置。优先在它附近取值，避免光照变化时跳到别的亮元素上。

    坑一：进度条两端的圆形图标也满足暖白阈值且比滑条更高，
          所以用「连续段宽度」筛掉（滑条 3~6px，图标 40px）。
    坑二：滑条是半透明的，逆光时颜色会掉到接近天空色，
          纯颜色阈值会漏检，需要靠 hint 跟踪兜底。
    """
    if roi is None or roi.size == 0:
        return None

    blue = roi[:, :, 0].astype(int)
    green = roi[:, :, 1].astype(int)
    red = roi[:, :, 2].astype(int)

    mask = (
        (green > 200)
        & (red > 200)
        & (blue > 90)
        & (blue < 245)
        & (red >= green - 30)
    )
    columns = mask.sum(axis=0)
    if columns.size == 0 or columns.max() < 3:
        return None

    min_height = max(3, int(roi.shape[0] * 0.12))
    max_width = max(8, int(columns.size * 0.012))

    candidates = []
    for start, end in _true_runs(columns >= max(2, min_height * 0.5)):
        width = end - start
        if width < 1 or width > max_width:
            continue
        score = int(columns[start:end].max())
        if score < min_height:
            continue
        candidates.append(((start + end - 1) / 2.0, score))

    if not candidates:
        return None

    if hint is not None:
        limit = max(30.0, columns.size * 0.06)
        near = [item for item in candidates if abs(item[0] - hint) <= limit]
        if near:
            return max(near, key=lambda item: item[1])[0]

    return max(candidates, key=lambda item: item[1])[0]