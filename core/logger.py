"""统一日志：文件全量记录，GUI 只显示关键节点。

分级约定
--------
- INFO  ：进 GUI。对应旧版 print 的内容：第 N 次、成功/失败、统计。
- DEBUG ：只进文件。溜鱼控制数据、补按重抛、超时、识别细节等排查用信息。

这样界面上看到的东西和旧版一致，出问题再翻 logs/autofish.log。
"""
import logging
import os
from logging.handlers import RotatingFileHandler

LOGGER_NAME = "autofish"

FILE_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
MAX_BYTES = 2 * 1024 * 1024
BACKUP_COUNT = 3


def get_logger():
    return logging.getLogger(LOGGER_NAME)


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

    already = any(isinstance(h, RotatingFileHandler) for h in logger.handlers)
    if not already:
        os.makedirs(log_dir, exist_ok=True)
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
