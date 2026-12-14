"""通用比较并交换（CAS）原语：乐观锁的唯一写入口。

三个原语，三种返回语义，**别混**（混用一次就等于丢掉一次并发冲突）：

1. :func:`cas_update` —— 「如果这几列还是这些值，就把那几列改成新值」，按
   ``rowcount`` 返回**抢没抢到**（``bool``）。它是所有 CAS 的地基：
   ``UPDATE t SET ... WHERE pk IS ? AND col IS ?``。``WHERE`` 里的列取的是
   **更新前**的值，所以「expect 与 set 同一列」（「把 WAITING 改成 RUNNING，前提是
   它还是 WAITING」）既合法又是最常用的写法，不需要先 SELECT 再比。
2. :func:`bump_version` —— ``cas_update`` 的乐观锁形态：``version`` 每次命中 +1，
   命中返回**新版本号**、未命中返回 ``None``。版本号是「读-改-写」之间唯一可靠的
   凭证：谁手里是旧版本，谁的写就该被丢掉（对齐 ``app/runtime/exploration.py`` 的
   ``fencing_token``——那边是内存单调计数，这边是库里的列，语义同一个）。
3. :func:`cas_retry` —— **只对冲突重试**。冲突 =
   :class:`CASConflict`（含子类，例如状态机的 ``StaleTaskVersion``）或返回
   ``False``/``None``。语义错误（非法状态迁移、白名单外的取值）必须**立刻抛**：
   把它们重试三次只会让一条错消息变成三条，还会白白吃掉时钟与写锁。

三条不能省的约束：

- **标识符不是参数**：表名/列名无法用占位符绑定，所以一律先过
  ``_IDENT_RE``。任何从外部拼进来的表名都是注入面（``"task_state; DROP TABLE"``），
  在入口拒掉比在调用方自觉可靠。
- **不自己开事务**：本模块只用 ``conn.execute``，于是被
  :func:`app.db.conn.transaction` 包住时自然落进**同一个**事务——状态更新与审计行
  必须同生共死；没被包住时每条语句各自原子，也不会写出半条。
- **退避可注入**：``clock`` 默认 ``time.sleep``，测试注入一个记录器就能断言「退避
  序列」，而不用真睡。真睡会让并发用例变成运气测试，也会让门禁慢在睡上。

口径对齐 ``app/runtime/optimistic.py``：``RETRY_LIMIT=3``（首次不算重试）、
「到顶即回队而不是无限自旋」。区别只在于那边的树在内存里，这里的行在 SQL 里。
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable, Mapping, Sequence

__all__ = [
    "CASConflict",
    "CASError",
    "CASRetryExhausted",
    "DEFAULT_BACKOFF",
    "DEFAULT_RETRIES",
    "bump_version",
    "cas_retry",
    "cas_update",
]

#: 冲突后最多重试几次（首次不算，与 ``app/runtime/optimistic.py::RETRY_LIMIT`` 同值）。
DEFAULT_RETRIES = 3

#: 默认退避（秒）：第 N 次重试前睡 ``DEFAULT_BACKOFF[N]``，超出长度沿用最后一档。
DEFAULT_BACKOFF: tuple[float, ...] = (0.01, 0.02, 0.04)

#: SQL 标识符白名单。表名/列名不能参数化，只能**校验**。
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")


class CASError(ValueError):
    """CAS 的**编程**错误：立刻抛，永不重试。

    带 ``code`` 是为了 HTTP/日志层按码分支，而不是去匹配中文文案
    （同 ``app/findings/store.py::FindingStoreError`` 的口径）。
    """

    IDENT_INVALID = "cas_ident_invalid"
    EXPECT_REQUIRED = "cas_expect_required"
    SET_REQUIRED = "cas_set_required"
    VERSION_OWNED = "cas_version_owned"
    VERSION_INVALID = "cas_version_invalid"
    RETRIES_INVALID = "cas_retries_invalid"

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = str(code)
        self.message = str(message)


class CASConflict(RuntimeError):
    """一次 CAS 没抢到：**可以**重试的那一类失败。

    与 :class:`CASError` 的分界就是「重试三次有没有意义」：别人抢先改了是冲突，
    我自己把状态名拼错了不是冲突。
    """

    def __init__(self, message: str, *, attempts: int = 0) -> None:
        super().__init__(f"[cas_conflict] {message}")
        self.message = str(message)
        self.attempts = int(attempts)


class CASRetryExhausted(CASConflict):
    """冲突重试用尽：调用方该放弃/回队，而不是继续自旋。"""

    def __init__(self, message: str, *, attempts: int) -> None:
        RuntimeError.__init__(self, f"[cas_retry_exhausted] {message}")
        self.message = str(message)
        self.attempts = int(attempts)


# ------------------------------------------------------------------ 入参校验


def _require_ident(name: Any, what: str) -> str:
    """表名/列名过白名单；不过就抛 ``cas_ident_invalid``。

    只允许 ``[A-Za-z_][A-Za-z0-9_]{0,62}``：够表达全部表/列名，表达不了任何
    ``;`` / ``--`` / 空格 / 引号。校验而不是转义——标识符本来就没有转义语法。
    """
    text = "" if name is None else str(name)
    if _IDENT_RE.fullmatch(text) is None:
        raise CASError(
            CASError.IDENT_INVALID,
            f"{what}={name!r} 不是合法 SQL 标识符；表名/列名不能参数化，必须在入口挡掉",
        )
    return text


def _require_version(value: Any, what: str) -> int:
    """版本号必须是真 ``int``。

    ``bool`` 显式排除：``expect_version=True`` 在 Python 里等于 ``1``，那是个
    静默的错（真的会去抢 version=1 那一行）。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise CASError(
            CASError.VERSION_INVALID, f"{what}={value!r} 必须是 int（bool 不算）"
        )
    return int(value)


def _columns(mapping: Mapping[str, Any], what: str) -> list[tuple[str, Any]]:
    """``{列: 值}`` → ``[(校验过的列, 值)]``，保持调用方给的顺序（SQL 可读性）。"""
    return [(_require_ident(col, f"{what} key"), value) for col, value in mapping.items()]


# ---------------------------------------------------------------- 原语 1：CAS


def cas_update(
    conn,
    table: str,
    pk: Any,
    *,
    expect: Mapping[str, Any],
    set_values: Mapping[str, Any],
    id_field: str = "id",
) -> bool:
    """比较并交换一行：命中返回 ``True``，被别人抢先返回 ``False``。

    SQL 形状：``UPDATE {table} SET <set_values=?> WHERE {id_field} IS ? AND
    <expect 逐列 IS ?>``。三个刻意的选择：

    - ``IS`` 而不是 ``=``：``col = NULL`` 永远不成立，于是「期望这列是 NULL」
      只能写成 ``IS``。用 ``IS`` 一个写法同时覆盖 NULL 与普通值，少一类坑；
    - ``expect`` 与 ``set_values`` 允许同列：``WHERE`` 取更新前的值，所以
      「状态是 WAITING 才改成 RUNNING」是一条语句，不需要先读后写；
    - ``expect`` 必须非空：不带期望值的 ``UPDATE`` 不是 CAS 而是**无条件覆盖**，
      那种调用在并发下必丢写，所以在入口拒掉。

    ``pk`` 也走 ``IS``，于是 ``pk=None`` 不会静默变成「更新 0 行」以外的含义
    （它本来也匹配不到任何行，返回 ``False``，由调用方当冲突/不存在处理）。
    """
    if not isinstance(expect, Mapping) or not expect:
        raise CASError(
            CASError.EXPECT_REQUIRED,
            "expect 不能为空：不带期望值的 UPDATE 是无条件覆盖，不是 CAS",
        )
    if not isinstance(set_values, Mapping) or not set_values:
        raise CASError(CASError.SET_REQUIRED, "set_values 不能为空：不知道该改成什么")
    target = _require_ident(table, "table")
    key = _require_ident(id_field, "id_field")
    assignments = _columns(set_values, "set_values")
    guards = _columns(expect, "expect")
    sql = (
        f"UPDATE {target} SET " + ", ".join(f"{col} = ?" for col, _ in assignments)
        + f" WHERE {key} IS ?"
        + "".join(f" AND {col} IS ?" for col, _ in guards)
    )
    params = [value for _, value in assignments] + [pk] + [value for _, value in guards]
    cur = conn.execute(sql, params)
    return int(cur.rowcount or 0) > 0


# ------------------------------------------------------- 原语 2：版本号 CAS


def bump_version(
    conn,
    table: str,
    pk: Any,
    *,
    expect_version: int,
    set_values: Mapping[str, Any] | None = None,
    id_field: str = "id",
    version_field: str = "version",
) -> int | None:
    """``WHERE pk IS ? AND version IS ?`` 命中则 ``version = version + 1`` 并改其它列。

    返回**新**版本号（命中）或 ``None``（没抢到）。返回新版本而不是 ``True``，
    是因为调用方几乎总要拿它去写审计行 / 回填响应，而重新 ``SELECT`` 一次会多一个
    「读到的可能已经被别人又 +1 了」的窗口。

    ``set_values`` 里出现版本列直接抛 ``cas_version_owned``：版本只能由这里 +1，
    允许调用方自己写版本号等于允许它把乐观锁改成时间戳比较，锁就废了。
    """
    expected = _require_version(expect_version, "expect_version")
    target = _require_ident(table, "table")
    key = _require_ident(id_field, "id_field")
    stamp = _require_ident(version_field, "version_field")
    if set_values is None:
        payload: Mapping[str, Any] = {}
    elif isinstance(set_values, Mapping):
        if version_field in set_values:
            raise CASError(
                CASError.VERSION_OWNED,
                f"set_values 不能带版本列 {version_field!r}：版本只由 bump_version +1",
            )
        payload = set_values
    else:
        raise CASError(
            CASError.SET_REQUIRED,
            f"set_values 必须是映射或 None，收到 {type(set_values).__name__}",
        )
    assignments = _columns(payload, "set_values")
    sql = (
        f"UPDATE {target} SET {stamp} = {stamp} + 1"
        + "".join(f", {col} = ?" for col, _ in assignments)
        + f" WHERE {key} IS ? AND {stamp} IS ?"
    )
    params = [value for _, value in assignments] + [pk, expected]
    cur = conn.execute(sql, params)
    if int(cur.rowcount or 0) <= 0:
        return None
    row = conn.execute(f"SELECT {stamp} FROM {target} WHERE {key} IS ?", (pk,)).fetchone()
    if row is None:  # pragma: no cover - 命中后立刻被删才会到这里
        raise CASConflict(f"{target} 更新后立刻消失（pk={pk!r}），无法读回新版本")
    return int(row[0])


# --------------------------------------------------------- 原语 3：冲突重试


def _delay_at(backoff: Sequence[float], index: int) -> float:
    """第 ``index`` 次重试前该睡多久；超出表长沿用最后一档，空表 = 不睡。"""
    if not backoff:
        return 0.0
    if index < len(backoff):
        return max(0.0, float(backoff[index]))
    return max(0.0, float(backoff[-1]))


def cas_retry(
    fn: Callable[[], Any],
    *,
    retries: int = DEFAULT_RETRIES,
    backoff: Sequence[float] = DEFAULT_BACKOFF,
    clock: Callable[[float], None] | None = None,
) -> Any:
    """跑 ``fn()``，**只对冲突**重试；用尽则抛 :class:`CASRetryExhausted`。

    判定表（写死在这一个函数里，调用方不需要知道）：

    ==========================  =========================  ==================
    ``fn`` 的结果                本函数的动作                理由
    ==========================  =========================  ==================
    抛 ``CASConflict``（含子类）  睡 ``backoff[i]`` 后重试    别人抢先，重算就可能成
    返回 ``False`` / ``None``     同上                        ``cas_update``/``bump_version``
                                                             的「没抢到」形状
    返回其它值                    立刻返回该值               成功
    抛其它异常                    原样抛、不重试             语义错误，重试没意义
    ==========================  =========================  ==================

    返回 ``False`` 也算冲突看起来激进，但这是刻意的：``cas_update`` 的 ``False``
    只表示「我读到的那份期望已经不成立」，而重试意味着**重新读**（``fn`` 每次都会
    重跑）。若 ``fn`` 不重读就重试，最坏结果是多试三次仍失败、抛出「冲突用尽」——
    一个明确的失败，比静默返回 ``False`` 让调用方以为写成功了要安全得多。

    ``retries`` 是**重试**次数（``retries=3`` → 最多 4 次尝试、最多睡 3 次），
    默认值与 ``app/runtime/optimistic.py::RETRY_LIMIT`` 对齐。``clock`` 是退避实现
    （签名 ``clock(delay) -> None``，默认 ``time.sleep``），注入后测试不真睡。
    """
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        raise CASError(
            CASError.RETRIES_INVALID, f"retries={retries!r} 必须是 >=0 的 int（bool 不算）"
        )
    sleep = clock if clock is not None else _sleep
    attempts = int(retries) + 1
    last: CASConflict | None = None
    for index in range(attempts):
        try:
            result = fn()
        except CASConflict as exc:
            last = exc
        else:
            if result is False or result is None:
                last = CASConflict(f"fn() 返回 {result!r}：本次 CAS 未命中", attempts=index + 1)
            else:
                return result
        if index + 1 >= attempts:
            break
        sleep(_delay_at(backoff, index))
    detail = f"{last.message if last is not None else '未命中'}"
    raise CASRetryExhausted(
        f"冲突重试 {retries} 次仍失败（共 {attempts} 次尝试）：{detail}", attempts=attempts
    )


def _sleep(delay: float) -> None:
    """默认退避：真睡。``delay<=0`` 时不调用，避免无意义的系统调用。"""
    if delay > 0:
        time.sleep(delay)
