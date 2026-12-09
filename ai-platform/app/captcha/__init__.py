"""验证码/登录人工接管（只做这一件事，不进扫描工具注册表）。"""
from app.captcha import helper_client  # noqa: F401

__all__ = ["helper_client"]
