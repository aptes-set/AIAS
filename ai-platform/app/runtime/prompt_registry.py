"""Compatibility shim: implementation archived in reference/legacy_runtime."""
import importlib
import sys
_impl = importlib.import_module("reference.legacy_runtime.prompt_registry")
sys.modules[__name__] = _impl
