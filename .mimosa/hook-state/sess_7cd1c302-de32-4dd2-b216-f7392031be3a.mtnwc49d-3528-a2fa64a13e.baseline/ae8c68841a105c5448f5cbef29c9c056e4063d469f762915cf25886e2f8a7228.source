"""
从 Wappalyzer technologies JSON 转换为 Sentinel-X 指纹规则
使用方式: python convert_wappalyzer.py wappalyzer/technologies/*.json > fingerprints.json
"""

import json
import os
import re
import sys


def convert_wappalyzer_file(filepath):
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)

    rules = []
    for tech_name, tech_data in data.items():
        rule = {"name": tech_name, "category": "Unknown", "implies": []}
        if "cats" in tech_data:
            categories = tech_data["cats"]
            if 1 in categories:
                rule["category"] = "CMS"
            elif 18 in categories:
                rule["category"] = "Framework"
            elif 22 in categories:
                rule["category"] = "Server"
            elif 19 in categories:
                rule["category"] = "Language"
            elif 23 in categories:
                rule["category"] = "CDN"

        # headers
        if "headers" in tech_data:
            headers = {}
            for k, v in tech_data["headers"].items():
                headers[k] = v.replace("\\;confidence:\\d+", "").strip()
                headers[k] = headers[k].replace("(.+)", ".*?").replace("(.{1,100})", ".*?")
            rule["headers"] = headers

        # html/body
        if "html" in tech_data:
            pattern = tech_data["html"]
            pattern = pattern.replace("\\\\;confidence:\\\\d+", "").strip()
            pattern = pattern.replace("(.+)", ".*?").replace("(.{1,100})", ".*?")
            rule["body"] = pattern

        # cookies
        if "cookies" in tech_data:
            cookies = {}
            for k, v in tech_data["cookies"].items():
                cookies[k] = v.replace("\\;confidence:\\d+", "").strip()
            rule["cookies"] = cookies

        # url
        if "url" in tech_data:
            rule["url"] = tech_data["url"]

        # js
        if "js" in tech_data:
            # Wappalyzer js 规则比较复杂，简单处理
            js_patterns = tech_data["js"]
            if isinstance(js_patterns, dict):
                # 取第一个
                for k, v in js_patterns.items():
                    rule["js"] = k
                    break
            elif isinstance(js_patterns, list):
                if js_patterns:
                    rule["js"] = js_patterns[0]

        # meta
        if "meta" in tech_data:
            meta = tech_data["meta"]
            if "generator" in meta:
                rule["meta"] = "generator"

        # implies
        if "implies" in tech_data:
            rule["implies"] = list(tech_data["implies"])

        rules.append(rule)

    return rules


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python convert_wappalyzer.py <json file or directory>")
        sys.exit(1)

    input_path = sys.argv[1]
    all_rules = []

    if os.path.isdir(input_path):
        for filename in os.listdir(input_path):
            if filename.endswith(".json"):
                filepath = os.path.join(input_path, filename)
                all_rules.extend(convert_wappalyzer_file(filepath))
    else:
        all_rules = convert_wappalyzer_file(input_path)

    print(json.dumps(all_rules, indent=2, ensure_ascii=False))