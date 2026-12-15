"""统一日志：文件全量记录，GUI 只显示关键节点。

分级约定
--------
- INFO  ：进 GUI。对应旧版 print 的内容：第 N 次、成功/失败、统计。
- DEBUG ：只进文件。溜鱼控制数据、补按重抛、超时、识别细节等排查用信息。

清理策略
--------
两层保护，防止长期挂机把磁盘写满：
1. 按大小轮转：单文件超过 MAX_BYTES 就换新文件，最多留 BACKUP_COUNT 份
2. 按时间清理：启动时删掉超过 KEEP_DAYS 天的旧日志

总量上限约为 MAX_BYTES * (BACKUP_COUNT + 1)，即 30MB 左右。
"""
import logging
import os
import time
from logging.handlers import RotatingFileHandler

LOGGER_NAME = "autofish"

FILE_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
MAX_BYTES = 5 * 1024 * 1024    # 单文件上限 5MB
BACKUP_COUNT = 5               # 保留 5 份轮转文件
KEEP_DAYS = 7                  # 超过 7 天的日志自动删除


def get_logger():
    return logging.getLogger(LOGGER_NAME)


def _clean_old_logs(log_dir, keep_days=KEEP_DAYS):
    """删除过期日志文件。只在启动时跑一次，失败不影响日志功能。"""
    cutoff = time.time() - keep_days * 86400
    try:
        names = os.listdir(log_dir)
    except OSError:
        return

    removed = 0
    for name in names:
        if '.log' not in name:
            continue

        path = os.path.join(log_dir, name)
        if not os.path.isfile(path):
            continue

        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
                removed += 1
        except OSError:
            pass

    if removed:
        logging.getLogger(LOGGER_NAME).debug("清理了 %d 个过期日志" % removed)


class QueueHandler(logging.Handler):
    """把日志推进队列，由 GUI 主线程取出显示"""

    def __init__(self, log_queue, level=logging.INFO):
        super().__init__(level)
        self.queue = log_queue
        # GUI 里不需要时间和级别前缀，保持和旧版 print 一致的观感
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record):
        try:
            self.queue.put(self.format(record))
        except Exception:
            self.handleError(record)


def setup_file_logging(log_dir, filename="autofish.log", level=logging.DEBUG):
    """配置文件日志，返回根 logger。重复调用不会叠加 handler。"""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    os.makedirs(log_dir, exist_ok=True)
    _clean_old_logs(log_dir)

    already = any(
        isinstance(h, RotatingFileHandler) and getattr(h, 'baseFilename', '').endswith(filename)
        for h in logger.handlers
    )
    if not already:
        handler = RotatingFileHandler(
            os.path.join(log_dir, filename),
            maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
        )
        handler.setLevel(level)
        handler.setFormatter(logging.Formatter(FILE_FORMAT))
        logger.addHandler(handler)

    return logger


def attach_gui_logging(log_queue, level=logging.INFO):
    """把 GUI 队列接入日志。GUI 只关心 INFO 及以上。"""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG)

    for handler in list(logger.handlers):
        if isinstance(handler, QueueHandler):
            logger.removeHandler(handler)

    logger.addHandler(QueueHandler(log_queue, level))
    return logger
