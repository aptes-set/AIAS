"""Compatibility shim: legacy router archived in reference/legacy_runtime/runtime_router.py."""
import importlib
import sys
_impl = importlib.import_module("reference.legacy_runtime.runtime_router")
sys.modules[__name__] = _impl
