import time

import config
from core.humanizer import Humanizer
from core.logger import get_logger
from core.scaling import ScaleProfile
from core.screencap import capture
from core.templates import TemplateSet
from core.vision import find_green_bar, match_template_multi_scale, find_template
from core.winutil import get_window_client_size
from yihuan.controller import YihuanController

VK_F = 0x46
VK_ESC = 0x1B
VK_A = 0x41
VK_D = 0x44

logger = get_logger()


class Fisher:
    STATE_READY    = "ready"
    STATE_WAITING  = "waiting"
    STATE_FIGHTING = "fighting"
    STATE_SUCCESS  = "success"

    # 溜鱼区域：以 1280x720 为基底
    # 实测：ROI 放宽到 750px 会让滑条模板匹配大面积误匹配（2/6），
    # 收窄到 500px 后回到 4/6，所以宁可窄一点，靠 bar 丢失兜底处理出界
    FIGHT_REGION_BASE = [400, 60, 500, 40]
    DEADZONE         = 10      # 安全区兜底：绿条太窄时至少留出 10px
    LOOP_INTERVAL    = 0.005   # 溜鱼阶段主循环等待，控制频率主要受截图耗时限制
    CHECK_INTERVAL   = 0.1     # 成功/逃脱检测节流
    SUCCESS_CLICK_INTERVAL = 5.0  # 结算点击后多久没回到抛竿阶段就再点一次
    LOG_INTERVAL     = 0.5     # 溜鱼控制日志间隔（写文件，不进 GUI）
    SLIDER_MEMORY_FRAMES = 15  # 滑条丢失后沿用上一位置的帧数
    BAR_MEMORY_FRAMES    = 10  # 绿条丢失后沿用上一位置的帧数，超过就放弃本帧控制

    # 以下参数集中在 config.py
    SAFE_MARGIN_RATIO = config.SAFE_MARGIN_RATIO
    SLIDER_THRESHOLD  = config.SLIDER_THRESHOLD
    FIGHT_TIMEOUT     = config.FIGHT_TIMEOUT
    WAITING_TIMEOUT   = config.WAITING_TIMEOUT
    RECAST_INTERVAL   = config.RECAST_INTERVAL
    CAST_MIN          = config.CAST_MIN
    CAST_MAX          = config.CAST_MAX
    FIGHT_TIMEOUT = 50
    WAITING_TIMEOUT = 15
    RECAST_INTERVAL = 5.5      # 等待上钩期间补按 F 的间隔
                               # 游戏里抛竿后 10s 内必上钩，5.5s 补一次足够覆盖丢键

    def __init__(self, hwnd, templates_dir, threshold=0.75, capture_method='printwindow', humanizer=None):
        self.hwnd = hwnd
        self.templates_dir = templates_dir
        self.threshold = threshold
        self.humanizer = humanizer if humanizer is not None else Humanizer("off")
        self.controller = YihuanController(hwnd, self.humanizer)

        self.state = self.STATE_READY
        self.done = False
        self.total_runs = 0
        self.success_runs = 0
        self._stop_requested = False
        self._current_key = None
        self._fight_start = None
        self._wait_start = None
        self._last_cast = 0.0
        self._success_point = None
        self._success_click_time = None
        self._running = False
        self.capture_method = capture_method

        # 如果选择 dxcam，检查是否可用
        if self.capture_method == 'dxcam':
            try:
                import dxcam
            except ImportError:
                logger.warning("[警告] dxcam 未安装，自动切换为 printwindow")
                self.capture_method = 'printwindow'

        # ========== 分辨率检测与模板加载 ==========
        client_width, client_height = get_window_client_size(hwnd)
        self.profile = ScaleProfile(client_width, client_height)
        self.resolution = self.profile.label
        logger.info(
            f"[Fisher] 检测到游戏分辨率: {self.resolution}"
            f"（缩放 {self.profile.scale:.2f}x）"
        )

        self.templates_mat = TemplateSet(templates_dir, self.profile).load_all(
            required=['ready', 'biting', 'slider', 'bar_left', 'bar_right']
        )
        # =========================================

    def stop(self):
        """请求停止当前流程（线程安全）"""
        self._stop_requested = True
        # ← 新增：立即释放方向键，防止角色一直跑
        if self._current_key is not None:
            self.controller.key_up(self._current_key)
            self._current_key = None

    def run(self, count=1):
        self._stop_requested = False
        self._running = True
        self._total_count = count
        logger.info(f"[Fisher] 开始自动钓鱼，共 {count} 次")
        
        # ← 新增：启动伪激活守护线程
        self.controller.start_fake_activate_thread()
        
        try:
            for i in range(count):
                if self._stop_requested:
                    logger.info("[Fisher] 已中断")
                    break
                self._run_single()
                self.done = False
                self.state = self.STATE_READY
        finally:
            # ← 新增：停止守护线程
            self.controller.stop_fake_activate_thread()
            
            self._running = False
            if self.total_runs > 0:
                logger.info("===== 统计 =====")
                logger.info(f"总次数: {self.total_runs}")
                logger.info(f"成功: {self.success_runs}")
                logger.info(f"成功率: {self.success_runs/self.total_runs*100:.1f}%")
            logger.info("[Fisher] 已停止")

    def _run_single(self):
        self.total_runs += 1
        logger.info(f"第 {self.total_runs}/{self._total_count} 次")
        self.success = False
        self.done = False
        self.state = self.STATE_READY
        self._wait_start = None
        self._success_point = None
        self._success_click_time = None

        while not self.done:
            if self._stop_requested:
                self.done = True
                break

            screenshot = capture(self.hwnd, method=self.capture_method)
            if screenshot is None:
                time.sleep(0.2)
                continue
            if self.state == self.STATE_READY:
                self._handle_ready(screenshot)
            elif self.state == self.STATE_WAITING:
                self._handle_waiting(screenshot)
            elif self.state == self.STATE_FIGHTING:
                self._handle_fighting(screenshot)
            elif self.state == self.STATE_SUCCESS:
                self._handle_success(screenshot)
            # 溜鱼阶段要高频，其他状态可以慢一点
            delay = self.LOOP_INTERVAL if self.state == self.STATE_FIGHTING else 0.05
            time.sleep(delay)

        if self.success:
            self.success_runs += 1
            logger.info("本次钓鱼成功！")
        else:
            logger.info("本次钓鱼失败")

    def is_running(self):
        return self._running

    def _fight_region(self):
        """溜鱼区域，返回**实际像素**矩形

        统一走 1280x720 基底换算（P2 起不再保留锚点原值），
        调用方应配合 profile.crop_abs 使用。
        """
        return list(self.profile.rect(self.FIGHT_REGION_BASE))

    def _cast(self):
        """抛竿：连按 F，次数与间隔都做随机化，避免固定节拍"""
        count = self.humanizer.count(self.CAST_MIN, self.CAST_MAX)
        for _ in range(count):
            self.controller.press_key(VK_F, hold_ms=50)
            time.sleep(self.humanizer.jitter(0.1))

    def _handle_ready(self, screenshot):
        # 模板已按当前分辨率缩放，只需小范围容差；实机 UI 尺寸会有几个百分点的浮动
        success, loc, scale, conf = find_template(
            screenshot, self.templates_mat['ready'],
            scales=[0.9, 1.0, 1.1], threshold=self.threshold
        )
        if success:
            self._cast()
            # 直接进等待，不做二次校验：F 是否真的抛出去由 WAITING 阶段的补按兜底
            self._wait_start = None
            self.state = self.STATE_WAITING

    def _handle_waiting(self, screenshot):
        now = time.time()
        if self._wait_start is None:
            self._wait_start = now
            self._last_cast = now

        success, loc, scale, conf = find_template(
            screenshot, self.templates_mat['biting'],
            scales=[0.9, 1.0, 1.1], threshold=self.threshold
        )
        if success:
            self._cast()
            self._wait_start = None
            self.state = self.STATE_FIGHTING
            return

        if now - self._wait_start > self.WAITING_TIMEOUT:
            logger.debug("[Fisher] 等待上钩超时")
            self.success = False
            self.done = True
            self._wait_start = None
            return

        # 抛竿的 F 有小概率被丢弃（窗口刚激活、引擎没接住），
        # 这里按固定间隔补按，等同于重新抛一次；鱼真上钩了会被上面的检测接走。
        if now - self._last_cast >= self.RECAST_INTERVAL:
            self._last_cast = now
            logger.debug("[Fisher] 补按 F 重新抛竿")
            self._cast()

    def _handle_fighting(self, screenshot):
        """溜鱼单帧处理：定位 → 决策 → 按键

        改为一帧一调用（不再内部嵌套 while），由主循环统一取帧。
        好处：不重复截图，控制频率只受主循环约束，也不会漏掉状态检测。
        """
        if self._fight_start is None:
            self._fight_start = time.time()
            self._last_bar = None
            self._last_slider = None
            self._slider_miss = 0
            self._bar_miss = 0
            self._last_check = 0.0
            self._last_log = 0.0
            self._roi_origin = 0
            self._current_key = None

        if time.time() - self._fight_start > self.FIGHT_TIMEOUT:
            logger.debug("[Fisher] 溜鱼超时")
            self._finish_fight(success=False)
            return

        # 成功 / 逃脱检测按时间节流，不再依赖帧计数
        now = time.time()
        if now - self._last_check >= self.CHECK_INTERVAL:
            self._last_check = now
            if self._detect_escape(screenshot):
                logger.debug("[Fisher] 鱼跑了")
                self._finish_fight(success=False)
                return
            if self._detect_success(screenshot):
                self._release_key()
                self.state = self.STATE_SUCCESS
                self._fight_start = None
                return

        roi, roi_rect = self.profile.crop_abs(screenshot, self._fight_region())
        if roi is None or roi.size == 0:
            self._release_key()
            return
        self._roi_origin = roi_rect[0]

        bar = find_green_bar(roi)
        if bar is not None:
            self._last_bar = bar
            self._bar_miss = 0
        else:
            # 进度条会随视角平移，可能暂时移出 ROI；沿用旧值一小会儿，之后必须放弃，
            # 否则会拿过时的区间一直往一个方向按，表现为「一直往某边滑」
            self._bar_miss += 1
            if self._bar_miss > self.BAR_MEMORY_FRAMES:
                self._last_bar = None
                self._last_slider = None
                self._release_key()
                return

        if self._last_bar is None:
            self._release_key()
            return

        slider_x = self._match_slider(roi)
        if slider_x is None:
            self._slider_miss += 1
            if self._slider_miss <= self.SLIDER_MEMORY_FRAMES and self._last_slider is not None:
                slider_x = self._last_slider
            else:
                # 连续丢失，松开按键，避免一直往一个方向跑
                self._release_key()
                return
        else:
            self._slider_miss = 0
            self._last_slider = slider_x

        # 安全区：滑条落在绿条内（两端各内缩 18%）就不按键。
        # 若仍用「中心点 ±10px」，绿条宽 140px 时等于要求精确居中，会一直微调。
        bar_left, bar_right = self._last_bar
        margin = max(self.DEADZONE, int((bar_right - bar_left) * self.SAFE_MARGIN_RATIO))
        safe_left = bar_left + margin
        safe_right = bar_right - margin

        if slider_x < safe_left:
            direction = VK_D        # 滑条偏左，向右推
        elif slider_x > safe_right:
            direction = VK_A        # 滑条偏右，向左推
        else:
            direction = None

        if now - self._last_log >= self.LOG_INTERVAL:
            self._last_log = now
            origin = self._roi_origin
            logger.debug(
                '[溜鱼] 绿条 %d~%d 滑条 %.0f 安全区 %d~%d -> %s'
                % (
                    origin + bar_left, origin + bar_right, origin + slider_x,
                    origin + safe_left, origin + safe_right,
                    {VK_A: '按A', VK_D: '按D'}.get(direction, '保持'),
                )
            )

        if direction is None:
            self._release_key()
            return

        # 按住不放，直到方向反转（原逻辑）；切换时才发消息
        if self._current_key != direction:
            if self._current_key is not None:
                self.controller.key_up(self._current_key)
            self.controller.key_down(direction)
            self._current_key = direction

    def _match_slider(self, roi):
        """模板匹配滑条，返回相对 ROI 的中心 x；未命中返回 None"""
        template = self.templates_mat.get('slider')
        if template is None:
            return None

        matched, loc, scale, conf = match_template_multi_scale(
            roi, template,
            scales=[0.95, 1.0, 1.05], threshold=self.SLIDER_THRESHOLD
        )
        if not matched or loc is None:
            return None

        return float(loc[0] + int(template.shape[1] * scale) // 2)

    def _release_key(self):
        if self._current_key is not None:
            self.controller.key_up(self._current_key)
            self._current_key = None

    def _finish_fight(self, success):
        self._release_key()
        self.success = success
        self.done = True
        self._fight_start = None

    def _detect_escape(self, screenshot):
        escape_template = self.templates_mat.get('escape')
        if escape_template is None:
            return False
        matched, _, _, _ = find_template(
            screenshot, escape_template,
            scales=[0.9, 1.0, 1.1], threshold=0.65
        )
        return matched

    def _detect_success(self, screenshot):
        """检测成功结算，并记下「点击空白区域关闭」这一行的中心位置"""
        success_template = self.templates_mat.get('success')
        if success_template is None:
            return False
        matched, loc, scale, conf = find_template(
            screenshot, success_template,
            scales=[0.9, 1.0, 1.1], threshold=0.75
        )
        if matched and loc is not None:
            width = int(success_template.shape[1] * scale)
            height = int(success_template.shape[0] * scale)
            self._success_point = (loc[0] + width // 2, loc[1] + height // 2)
        return matched

    def _handle_success(self, screenshot):
        """成功结算：点击「点击空白区域关闭」所在位置

        不用 ESC：按 ESC 偶尔不生效，连按又有概率直接退出钓鱼流程；点击不会。
        点完 SUCCESS_CLICK_INTERVAL 秒内没回到抛竿阶段（没看到 ready 提示）
        就再点一次，思路和等待上钩的补按 F 一致。
        """
        ready_template = self.templates_mat.get('ready')
        if ready_template is not None:
            matched, _, _, _ = find_template(
                screenshot, ready_template,
                scales=[0.9, 1.0, 1.1], threshold=self.threshold
            )
            if matched:
                self.state = self.STATE_READY
                self.done = True
                return

        now = time.time()
        if (self._success_click_time is None
                or now - self._success_click_time >= self.SUCCESS_CLICK_INTERVAL):
            if self._success_point is not None:
                self.controller.click(self._success_point[0], self._success_point[1])
                logger.debug("[Fisher] 点击空白区域关闭 (%d, %d)" % self._success_point)
            self._success_click_time = now
        self.success = True