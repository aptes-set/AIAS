"""S5.5-02 · favicon 指纹（enrich · MMH3）：纯 Python 的 MurmurHash3 x86_32。

为什么自己写：``mmh3`` 是 C 扩展，本仓库不许为一次指纹计算新增依赖；而 favicon hash
是**资产归并指纹**——同一套系统（同一前端）在不同域名下 favicon 字节相同，算出的
mmh3 就相同，"N 个站点"能归并成"1 套系统"。MurmurHash3_x86_32（seed=0）是可复现的
公开算法，因此"手写实现 + 固定向量自测"比"装个包"更可审计：算法没有秘密，只有尾数
处理和末轮混淆容易写错，向量就是校验这两处。

favicon 惯例（Shodan / ARTEX 同款）：先对 favicon 原始字节做 base64（**76 字符换行、
末尾带换行**，与 ``base64.encodebytes`` 一致），再对该 ASCII 串取 mmh3，得 32 位有符号
整数。换行位置算进哈希里，所以"先编码再哈希"这两步的顺序不能换。

自测：``python -m app.enrich.enrich_mmh3`` 会跑完 MMH3_VECTORS 与 FAVICON_VECTOR，
任何一条不符即抛 AssertionError（CI 与本地一致，不依赖装了什么包）。
"""
from __future__ import annotations

import base64

__all__ = [
    "MMH3_C1", "MMH3_C2", "MMH3_MASK", "MMH3_VECTORS", "FAVICON_VECTOR",
    "MMH3_FAVICON_LINE_WIDTH", "mmh3_hash", "mmh3_hash_unsigned",
    "favicon_b64", "favicon_mmh3", "same_favicon", "self_test",
]

# MurmurHash3_x86_32 的两个混合常量与 32 位掩码（照抄参考实现，改一个字节结果就全错）。
MMH3_C1 = 0xCC9E2D51
MMH3_C2 = 0x1B873593
MMH3_MASK = 0xFFFFFFFF
# favicon base64 的折行宽度：Shodan 用 MIME base64（76 列 + 末尾换行），不是 64 列。
MMH3_FAVICON_LINE_WIDTH = 76

# 固定向量：前三条是 MurmurHash3 参考实现（Appleby）的公开已知值，用来证明本实现是
# "真 mmh3"而不是"能跑的自定义哈希"；其余是长输入 / 尾数 / 非零 seed 的回归锚点。
MMH3_VECTORS: tuple[tuple[str, bytes, int, int], ...] = (
    ("empty", b"", 0, 0),
    ("hello", b"hello", 0, 613153351),
    ("foo", b"foo", 0, -156908512),
    ("hello@seed42", b"hello", 42, -488910111),
    ("bytes(range(256))", bytes(range(256)), 0, -469103018),
    ("vector-tag", b"AIAS-ENRICH-VECTOR", 0, 1542043371),
    ("zeros-1000", b"\x00" * 1000, 0, -211046128),
)
# favicon 惯例的 golden：raw = bytes(range(64)) → base64(76 列折行) → mmh3
FAVICON_VECTOR: tuple[bytes, int] = (bytes(range(64)), 1849162594)


def _rotl32(value: int, bits: int) -> int:
    """32 位循环左移；``bits`` 取 0..31，结果始终留在 32 位内。"""
    return ((value << bits) | (value >> (32 - bits))) & MMH3_MASK


def mmh3_hash_unsigned(data: bytes, seed: int = 0) -> int:
    """MurmurHash3_x86_32，返回 **无符号** 32 位整数（0..0xFFFFFFFF）。

    四步：4 字节块混合 → 尾数（0..3 字节）混合 → 长度异或 → fmix32 末轮混淆。
    """
    buf = bytes(data or b"")
    length = len(buf)
    h1 = seed & MMH3_MASK
    nblocks = length // 4
    for index in range(nblocks):
        k1 = int.from_bytes(buf[index * 4:index * 4 + 4], "little")
        k1 = (k1 * MMH3_C1) & MMH3_MASK
        k1 = _rotl32(k1, 15)
        k1 = (k1 * MMH3_C2) & MMH3_MASK
        h1 ^= k1
        h1 = _rotl32(h1, 13)
        h1 = (h1 * 5 + 0xE6546B64) & MMH3_MASK
    tail = buf[nblocks * 4:]
    k1 = 0
    if len(tail) >= 3:
        k1 ^= tail[2] << 16
    if len(tail) >= 2:
        k1 ^= tail[1] << 8
    if len(tail) >= 1:
        k1 ^= tail[0]
        k1 = (k1 * MMH3_C1) & MMH3_MASK
        k1 = _rotl32(k1, 15)
        k1 = (k1 * MMH3_C2) & MMH3_MASK
        h1 ^= k1
    h1 ^= length
    h1 ^= h1 >> 16
    h1 = (h1 * 0x85EBCA6B) & MMH3_MASK
    h1 ^= h1 >> 13
    h1 = (h1 * 0xC2B2AE35) & MMH3_MASK
    h1 ^= h1 >> 16
    return h1 & MMH3_MASK


def mmh3_hash(data: bytes, seed: int = 0) -> int:
    """MurmurHash3_x86_32，返回 **有符号** 32 位整数（与 ``mmh3.hash`` 一致）。

    资产字段 ``favicon_mmh3`` 存的就是这个有符号值：负数不是错误，是同一指纹的另一种
    写法，跟 Shodan 上看到的 ``-123456789`` 可以直接对。
    """
    unsigned = mmh3_hash_unsigned(data, seed)
    return unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned


def favicon_b64(raw: bytes) -> str:
    """favicon 字节 → 惯例 base64（76 列折行 + 末尾换行）。

    用 ``base64.encodebytes`` 而不是 ``b64encode``：后者不折行，算出的 mmh3 与 Shodan /
    ARTEX 对不上，同一套系统会被判成两个指纹。
    """
    return base64.encodebytes(bytes(raw or b"")).decode("ascii")


def favicon_mmh3(raw: bytes) -> int:
    """favicon 原始字节 → mmh3 指纹（有符号 32 位）。

    单位是"一套前端"，不是"一个站点"：同字节必同值，与 URL / Host / 端口无关——这就是
    它能当资产归并指纹的原因。
    """
    return mmh3_hash(favicon_b64(raw).encode("ascii"))


def same_favicon(left: bytes, right: bytes) -> bool:
    """两份 favicon 字节是否同一指纹（空字节永远不同——"没取到"不是"相同"）。"""
    if not left or not right:
        return False
    return favicon_mmh3(left) == favicon_mmh3(right)


def self_test() -> dict[str, int]:
    """跑全部固定向量；返回 ``{标签: 实算值}``，任何一条不符立即 AssertionError。"""
    seen: dict[str, int] = {}
    for label, payload, seed, expected in MMH3_VECTORS:
        got = mmh3_hash(payload, seed)
        if got != expected:
            raise AssertionError(f"mmh3 向量失配 {label}: 期望 {expected}，实算 {got}")
        if mmh3_hash_unsigned(payload, seed) != (expected & MMH3_MASK):
            raise AssertionError(f"mmh3 无符号值与有符号值不同源：{label}")
        seen[label] = got
    raw, expected_fav = FAVICON_VECTOR
    got_fav = favicon_mmh3(raw)
    if got_fav != expected_fav:
        raise AssertionError(f"favicon 向量失配: 期望 {expected_fav}，实算 {got_fav}")
    encoded = favicon_b64(raw)
    lines = encoded.splitlines()
    if not encoded.endswith("\n") or not lines or any(len(line) > MMH3_FAVICON_LINE_WIDTH
                                                      for line in lines):
        raise AssertionError("favicon base64 必须是 76 列折行且末尾带换行")
    seen["favicon(range64)"] = got_fav
    return seen


if __name__ == "__main__":  # pragma: no cover - 手工自测入口
    results = self_test()
    for name, value in results.items():
        print(f"{name:22} {value}")
    print(f"OK  {len(results)} vectors")
