"""修复 xss_payloads.json 中的非法 JSON 转义序列，使其成为合法 JSON。"""
import re
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
P = BASE / "data" / "payloads" / "xss_payloads.json"

raw = P.read_text(encoding="utf-8")

BS = chr(92)  # 反斜杠
x_pat = re.compile(r"(?<!{b}){b}x([0-9a-fA-F]{{2}})".format(b=re.escape(BS)))
oct_pat = re.compile(r"(?<!{b}){b}([0-7]{{2}})(?![0-9])".format(b=re.escape(BS)))

raw = x_pat.sub(lambda m: BS + "u00" + m.group(1), raw)
raw = oct_pat.sub(lambda m: BS + BS + m.group(1), raw)

data = json.loads(raw)
P.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
print("fixed, payloads:", len(data["payloads"]))
