"""P4.5 沙箱多语言：语言白名单与命令构造的单元测试。

为什么单独一个文件：P45-05 第一版只验"镜像里有没有 java/php/node 二进制"，
结果白名单仍只有 python/bash —— 模型根本跑不了。这里把"语言 → 命令"的契约钉住。
"""
from __future__ import annotations

import pytest

from app.sandbox.manager import (
    ALLOWED_LANGUAGES,
    JAVA_MIN_ADDRESS_SPACE_MB,
    JAVA_VM_FLAGS,
    language_plan,
)


def test_allowed_languages_cover_the_p45_target_set():
    assert {"python", "bash", "java", "php", "node"} <= ALLOWED_LANGUAGES


@pytest.mark.parametrize(
    "language,suffix,expected_bin",
    [
        ("python", ".py", "python3"),
        ("bash", ".sh", "bash"),
        ("php", ".php", "php"),
        ("node", ".js", "node"),
    ],
)
def test_script_languages_map_to_their_runtime(language, suffix, expected_bin):
    got_suffix, java_class, cmd = language_plan(language, "x")
    assert got_suffix == suffix
    assert java_class == ""
    assert cmd[0] == expected_bin


def test_java_detects_public_class_name():
    code = "public class Foo { public static void main(String[] a){ System.out.println(1); } }"
    suffix, java_class, cmd = language_plan("java", code)
    assert suffix == ".java"
    assert java_class == "Foo"
    assert "javac" in cmd[-1] and "Foo.java" in cmd[-1]
    assert f"-cp . Foo" in cmd[-1]


def test_java_falls_back_to_non_public_class_and_then_main():
    assert language_plan("java", "class Bar { }")[1] == "Bar"
    assert language_plan("java", "System.out.println(1);")[1] == "Main"


def test_java_command_bounds_virtual_memory():
    """1GB RLIMIT_AS 下 JVM 起不来（实测），命令必须带小堆 + 关压缩类指针。"""
    _suffix, _cls, cmd = language_plan("java", "class T {}")
    assert "-Xmx256m" in JAVA_VM_FLAGS
    assert "-XX:-UseCompressedClassPointers" in JAVA_VM_FLAGS
    assert "-XX:-UseCompressedClassPointers" in cmd[-1]
    assert JAVA_MIN_ADDRESS_SPACE_MB >= 2048


def test_unknown_language_raises():
    with pytest.raises(ValueError):
        language_plan("ruby", "puts 1")
