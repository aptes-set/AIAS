# -*- coding: utf-8 -*-
"""
服务指纹库校验脚本

校验项：
1. JSON 格式正确（services 列表，每条含 name/ports/required/probes）
2. 所有 match/extract 正则合法（re.compile 验证）
3. 无重复 (service, port) 组合
4. 总数 >= 500
5. required 字段合理（1 <= required <= len(probes)）

用法（项目根目录）: python scripts/validate_fingerprints.py
全部通过输出 OK 并返回 0，否则返回 1。
"""
import json
import re
import sys

MIN_COUNT = 500


def validate(data):
    errors = []
    services = data.get("services")
    if not isinstance(services, list):
        return [f"services 必须是列表，实际: {type(services).__name__}"]

    print(f"指纹总数: {len(services)}")
    if len(services) < MIN_COUNT:
        errors.append(f"指纹总数 {len(services)} < {MIN_COUNT}")

    seen = set()
    names = set()
    for i, entry in enumerate(services):
        name = entry.get("name")
        if not name or not isinstance(name, str):
            errors.append(f"[{i}] name 缺失或非法: {name!r}")
            continue
        names.add(name)

        ports = entry.get("ports")
        if not isinstance(ports, list) or not ports:
            errors.append(f"[{name}] ports 缺失或为空")
            continue
        for p in ports:
            if not isinstance(p, int) or not (0 < p < 65536):
                errors.append(f"[{name}] 非法端口: {p!r}")

        probes = entry.get("probes")
        if not isinstance(probes, list) or not probes:
            errors.append(f"[{name}] probes 缺失或为空")
            continue

        for probe in probes:
            if not isinstance(probe, dict):
                errors.append(f"[{name}] probe 非对象: {probe!r}")
                continue
            for field in ("match", "extract"):
                pattern = probe.get(field)
                if pattern:
                    try:
                        re.compile(pattern)
                    except re.error as e:
                        errors.append(f"[{name}] {field} 正则非法 {pattern!r}: {e}")

        required = entry.get("required", 1)
        if not isinstance(required, int) or not (1 <= required <= len(probes)):
            errors.append(f"[{name}] required={required!r} 非法（probes={len(probes)}）")

        for p in ports:
            key = (name, p)
            if key in seen:
                errors.append(f"重复 (service, port): {name} @ {p}")
            seen.add(key)

    print(f"唯一 service 名称数: {len(names)}")
    print(f"唯一 (service, port) 组合数: {len(seen)}")
    return errors


def main():
    try:
        with open("data/service_fingerprints.json", "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        print(f"JSON 加载失败: {e}")
        return 1

    errors = validate(data)
    if errors:
        print("\n校验失败:")
        for e in errors[:50]:
            print(f"  - {e}")
        if len(errors) > 50:
            print(f"  ... 共 {len(errors)} 个问题")
        return 1

    print("OK: 全部校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
