"""
生成 data/weak_password_dict.json（10000+ 常用密码）
组成：常用密码基础表 + 键盘组合 + 年份/数字后缀/leetspeak/大小写 变异扩展
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "data" / "weak_password_dict.json"

# 常用密码基础表（全球+国内常见弱口令）
BASE_PASSWORDS = [
    "123456", "password", "123456789", "12345678", "12345", "qwerty", "1234567890",
    "1234567", "111111", "123123", "abc123", "1234", "password1", "iloveyou",
    "000000", "qwerty123", "1q2w3e4r", "aa123456", "dragon", "qwertyuiop",
    "sunshine", "princess", "letmein", "654321", "monkey", "27653", "1qaz2wsx",
    "123321", "qwertyuiop", "superman", "asdfghjkl", "zxcvbnm", "asdfgh",
    "trustno1", "baseball", "football", "shadow", "michael", "ninja", "master",
    "jordan", "harley", "ranger", "buster", "hunter", "thomas", "tigger",
    "robert", "soccer", "hockey", "killer", "george", "asshole", "computer",
    "michelle", "jessica", "pepper", "1111", "zxcvbn", "555555", "11111111",
    "131313", "freedom", "777777", "pass", "maggie", "159753", "aaaaaa",
    "ginger", "princess1", "joshua", "cheese", "amanda", "summer", "ashley",
    "nicole", "chelsea", "biteme", "matthew", "access", "yankees", "987654321",
    "dallas", "austin", "thunder", "taylor", "matrix", "mustang", "mobilemail",
    "mobmail", "boston", "braves", "yankee", "lover", "696969", "a1b2c3d4",
    "admin", "root", "toor", "test", "guest", "user", "oracle", "changeme",
    "letmein1", "welcome", "login", "passw0rd", "p@ssw0rd", "p@ssword",
    "abcd1234", "abc@123", "a123456", "a12345678", "123qwe", "qwe123",
    "1q2w3e", "123abc", "qazwsx", "poiuyt", "lkjhgf", "mnbvcx", "1234qwer",
    "q1w2e3r4", "q1w2e3", "1a2b3c", "1a2b3c4d", "abcd1234", "abcd@1234",
    # 国内常见
    "woaini", "woaini1314", "5201314", "520520", "520woaini", "147258369",
    "159357", "753951", "159753", "987654", "87654321", "147258", "258963",
    "13579", "246810", "123654", "321321", "456456", "789789", "1230123",
    "112233", "121212", "101010", "102030", "12341234", "121314", "131413",
    "141414", "161616", "171717", "181818", "191919", "202020", "12345678910",
    "123456789a", "123456a", "123456qq", "aa112233", "asd123", "zxc123",
    "qaz123", "wsx123", "edc123", "qq123456", "qq123456789", "taobao",
    "wangyiming", "zhangwei", "wangwei", "lina", "liuyang", "chenjie",
    "88888888", "66666666", "99999999", "1234554321", "12344321", "0123456789",
    "asd123456", "a123456789", "z123456789", "woaini520", "woaini521",
    "1314520", "1314521", "7758521", "147852369", "1593574628", "159753456",
    "110120119", "1234567899", "9876543210", "123456798", "1472583690",
    "qwerty12345", "qazxswedcvfr", "1qaz2wsx3edc", "2wsx3edc", "3edc4rfv",
    "1qaz@WSX", "1qaz!QAZ", "zxcvbnm123", "poiuytrewq", "qwerty123456",
    # 管理类
    "admin123", "admin888", "admin666", "admin000", "admin1", "admin12",
    "admins", "administrator", "root123", "root888", "root666", "toor888",
    "test123", "test888", "guest123", "user123", "sysadmin", "superadmin",
    "superman1", "webmaster", "manager", "operator", "support123",
    "pass123", "pass1234", "pass123456", "password123", "password1234",
    "password!", "Password1", "Password1!", "Password123", "Password@123",
    "P@ssw0rd!", "P@ss1234", "Admin123", "Admin@123", "Admin123!", "Admin888",
    "Admin2018", "Admin2019", "Admin2020", "Admin2021", "Admin2022",
    "Admin2023", "Admin2024", "Admin2025", "admin@123", "admin#123",
    "admin!123", "admin123456", "admin12345", "admin!@#", "admin!@#$",
    # 设备/服务默认
    "cisco", "cisco123", "huawei", "huawei123", "h3c", "zte", "zte123",
    "ruijie", "tp-link", "tplink", "dlink", "netgear", "linksys", "ubnt",
    "unifi", "mikrotik", "fortinet", "fortigate", "sonicwall", "juniper",
    "aruba", "extreme", "sangfor", "hikvision", "hik12345", "dahua",
    "dahua123", "uniview", "12345.com", "111111.com", "888888.com",
    # 数据库/中间件
    "mysql", "mysql123", "oracle123", "postgres", "mongodb", "redis123",
    "memcached", "tomcat", "tomcat123", "jboss", "weblogic", "weblogic123",
    "jenkins", "jenkins123", "gitlab", "gitlab123", "zabbix", "zabbix123",
    "grafana", "nacos", "nacos123", "xskycaller", "chinamobile", "admin@cisco",
    # 季节/情感/流行
    "summer1", "winter1", "spring1", "autumn1", "january", "december",
    "monday", "tuesday", "friday", "sunday", "happy123", "loveyou",
    "loveyou123", "iloveyou1", "iloveyou2", "mygod123", "jesus123",
    "angel1", "angel123", "baby1", "baby123", "sexy1", "sex123", "hello1",
    "hello123", "helloworld", "goodluck", "goodbye1", "secret1", "secret123",
    "starwars", "pokemon", "minecraft", "onlinediary", "whatever1",
    "freedom1", "whatever", "chocolate", "cookie1", "coffee1", "flower1",
    "butterfly", "rainbow1", "rainbow6", "samsung1", "apple123", "google123",
    "facebook1", "twitter1", "youtube1", "baidu123", "alibaba", "tencent1",
    "huawei@123", "xiaomi123", "oneplus1", "oppo1234", "vivo1234",
]

# 键盘走位组合
KEYBOARD_PATTERNS = [
    "1qaz2wsx", "1qaz2wsx3edc", "2wsx3edc4rfv", "3edc4rfv5tgb", "qazwsxedc",
    "qazxswedcvfr", "1234qwer", "qwer1234", "qwert12345", "asdf1234",
    "zxcv1234", "1q2w3e4r5t", "q1w2e3r4t5", "5tgb6yhn", "6yhn7ujm",
    "!qaz2wsx", "1qaz@wsx", "qaz!@#", "zaq12wsx", "1q2w3e4r5t6y",
    "0p9o8i7u6y", "pl,okm", "1234abcd", "abcd1234", "5678yuio",
]

# 常见 leet 替换
LEET = {"a": "4", "e": "3", "i": "1", "o": "0", "s": "5", "t": "7"}

# 数字后缀（用于变异扩展）
SUFFIXES = [
    "", "!", "@", "#", "123", "1234", "12345", "123456", "111", "888", "666",
    "000", "001", "007", "110", "119", "120", "520", "521", "6666", "8888",
    "9999", "1111", "0000", "2020", "2021", "2022", "2023", "2024", "2025", "2026",
]
YEARS = [str(y) for y in range(1990, 2027)] + ["!" + str(y) for y in range(2015, 2027)]


def mutate(pw: str) -> list:
    """对单个密码生成常见变异"""
    out = []
    out.append(pw.capitalize())
    out.append(pw.upper())
    leet = "".join(LEET.get(c, c) for c in pw)
    if leet != pw:
        out.append(leet)
        out.append(leet.capitalize())
    return out


def build() -> list:
    seen = set()
    passwords = []

    def add(pw):
        if pw and pw not in seen and len(pw) >= 3:
            seen.add(pw)
            passwords.append(pw)

    # 1) 基础表 + 简单变异
    for pw in BASE_PASSWORDS + KEYBOARD_PATTERNS:
        add(pw)
        for m in mutate(pw):
            add(m)
        # 高频后缀组合（仅对基础表，避免爆炸）
        if len(pw) <= 16:
            for suf in SUFFIXES:
                add(pw + suf)
            for y in YEARS:
                add(pw + y)

    # 2) 纯数字扩展：6-8 位常用数字串（生日/重复/递增等模式）
    #    重复串
    for d in "0123456789":
        for n in (6, 7, 8):
            add(d * n)
    #    递增/递减串
    for start in range(0, 10):
        for n in (6, 7, 8):
            seq = "".join(str((start + i) % 10) for i in range(n))
            add(seq)
            add(seq[::-1])
    #    常见生日格式 yyyymmdd（1950-2010 抽样 每5年+常见月日）
    for year in range(1950, 2011, 2):
        for mm in ("01", "06", "08", "10", "12"):
            for dd in ("01", "08", "10", "15", "18", "20", "25"):
                add(f"{year}{mm}{dd}")
    #    手机号前缀常见段
    for prefix in ("138", "139", "136", "137", "135", "150", "151", "152",
                   "158", "159", "188", "189", "186", "187", "130", "131",
                   "132", "155", "156", "185", "176", "177", "178"):
        add(prefix + "00000000")
        add(prefix + "12345678")
        add(prefix + "88888888")

    return passwords


def main():
    passwords = build()
    data = {
        "meta": {
            "name": "weak_password_dict",
            "version": "5.0.0",
            "total": len(passwords),
            "description": "弱口令字典：常用密码基础表+键盘组合+数字/年份/leetspeak 变异扩展",
        },
        "passwords": passwords,
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=None), encoding="utf-8")
    print(f"weak_password_dict.json: {len(passwords)} passwords")
    if len(passwords) < 10000:
        sys.exit(1)


if __name__ == "__main__":
    main()
