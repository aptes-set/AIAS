"""One-shot: 把 llm.py 里三处写死的 temperature=0.1 改成读 LLM_TEMPERATURE（默认 0.1）。"""
from __future__ import annotations

import pathlib

PATH = pathlib.Path("ai-platform/app/llm.py")

HELPER = '''def llm_temperature() -> float:
    """采样温度。

    默认 0.1（产品行为与改动前完全一致）。L6 ⑦ 稳定性验收时可以用 ``LLM_TEMPERATURE=0``
    把模型侧的随机性固定掉 —— 这样剩下的不稳定才归因到我们自己，而不是模型的采样噪声。
    生产默认值不变，只有显式设置该环境变量时才生效。
    """
    raw = (os.getenv("LLM_TEMPERATURE") or "").strip()
    if not raw:
        return 0.1
    try:
        value = float(raw)
    except ValueError:
        return 0.1
    return max(0.0, min(2.0, value))


'''


def main() -> int:
    text = PATH.read_text(encoding="utf-8")
    changed = 0
    if "def llm_temperature" not in text:
        anchor = "class LLMClient"
        if anchor not in text:
            print("LLMClient anchor missing")
            return 1
        text = text.replace(anchor, HELPER + anchor, 1)
        changed += 1
    # 两处多行写法
    multi = '"temperature":\n                0.1'
    if multi in text:
        text = text.replace(multi, '"temperature": llm_temperature()')
        changed += 1
    single = '"temperature": 0.1,'
    if single in text:
        text = text.replace(single, '"temperature": llm_temperature(),')
        changed += 1
    PATH.write_text(text, encoding="utf-8")
    print(f"edits={changed} remaining_literal={text.count(chr(34) + 'temperature' + chr(34) + ': 0.1')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
