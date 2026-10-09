import logging
import sys


def get_logger(name: str) -> logging.Logger:
    """
    返回一个配置好的 logger 实例，避免重复添加 handler。

    :param name: logger 名称，通常传 __name__
    :return: logging.Logger 实例
    """
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger