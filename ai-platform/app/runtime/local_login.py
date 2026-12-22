"""Compatibility shim: implementation archived in reference/legacy_runtime."""
import importlib
import sys
_impl = importlib.import_module("reference.legacy_runtime.local_login")
sys.modules[__name__] = _impl
