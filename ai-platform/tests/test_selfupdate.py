"""S8-02 自更新 · 行为测试（全部在 pytest ``tmp_path`` 里，零网络）。

这里刻意不 mock 内部函数：所有断言都落在**真实文件系统效果**上——
"摘要不符时当前文件一字节未变"是读内容比的，"换装成功"是读新内容比的，
"三次启动失败自动回滚"是真的跑三次 ``enforce_start_budget`` 再读回来的。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

from app.selfupdate import (
    ChecksumMismatch,
    InvalidChecksumFormat,
    InvalidVersion,
    LocalDirFetcher,
    ManifestError,
    MissingAsset,
    RollbackError,
    SelfUpdateService,
    SmokeTestError,
    SwapError,
    UnknownAction,
    Version,
    asset_name,
    atomic_swap,
    backup_path,
    compare,
    current_version,
    detect_target,
    enforce_start_budget,
    extract_binary,
    failed_path,
    file_sha256,
    is_newer,
    parse_sums,
    pick_asset,
    pick_latest,
    platform_tag,
    read_state,
    record_start_attempt,
    require_digest,
    rollback,
    smoke_test,
    sort_versions,
    state_default,
    verify_sha256,
    write_state,
)

TARGET = "win-amd64"

SCRIPT_OK = '''\
"""伪装成发布包里的"新二进制"：``-h`` 正常退出。"""
import sys

MARKER = "{marker}"


def main() -> int:
    args = sys.argv[1:]
    if "-h" in args or "--version" in args:
        print(f"aias {{MARKER}}")
        return 0
    print(f"aias {{MARKER}}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

SCRIPT_FAIL = '''\
"""坏件：任何参数都非 0 退出，模拟"能 exec 但起不来"。"""
import sys

MARKER = "{marker}"
print(f"boom {{MARKER}}", file=sys.stderr)
sys.exit(3)
'''


# --------------------------------------------------------------- 测试工具
def _script(directory: Path, name: str, marker: str, *, ok: bool = True) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    template = SCRIPT_OK if ok else SCRIPT_FAIL
    path.write_text(template.format(marker=marker), encoding="utf-8")
    return path


def _zip_binary(directory: Path, member: str, marker: str, *, ok: bool = True) -> Path:
    """把伪装二进制打包成发布包，返回 zip 路径。"""
    work = directory / "_work"
    binary = _script(work, member, marker, ok=ok)
    archive = directory / (member.rsplit(".", 1)[0] + ".zip")
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.write(binary, arcname=member)
    return archive


def _write_sums(release: Path, entries: dict[str, str]) -> Path:
    lines = [f"{digest}  {name}" for name, digest in entries.items()]
    sums = release / "SHA256SUMS"
    sums.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sums


def _make_release(directory: Path, version: str, marker: str, *,
                  ok: bool = True, corrupt_sums: bool = False) -> LocalDirFetcher:
    release = directory / "release"
    release.mkdir(parents=True, exist_ok=True)
    archive = _zip_binary(release, f"aias-{version}-{TARGET}.py", marker, ok=ok)
    digest = file_sha256(archive)
    if corrupt_sums:
        digest = "0" * 64
    _write_sums(release, {archive.name: digest})
    (release / "LATEST").write_text(version + "\n", encoding="utf-8")
    return LocalDirFetcher(release, latest=version)


def _make_service(tmp_path: Path, release: LocalDirFetcher, *,
                  ok: bool = True, start_ok: bool = True,
                  start_failure_limit: int = 3,
                  events: "list[str] | None" = None) -> SelfUpdateService:
    """构造一个"当前版本 1.0.0、上游 1.4.2"的服务实例。"""
    current = _script(tmp_path, "aias.py", "v1.0.0-old", ok=ok)
    version_file = tmp_path / "VERSION"
    version_file.write_text("1.0.0\n", encoding="utf-8")
    hooks = events if events is not None else []

    def stop_server() -> None:
        hooks.append("stop")

    def start_server() -> bool:
        hooks.append("start")
        return start_ok

    return SelfUpdateService(
        current,
        fetcher=release,
        version_file=version_file,
        state_file=tmp_path / "aias.update.json",
        staging_dir=tmp_path / "staging",
        target=TARGET,
        smoke_timeout=20.0,
        start_failure_limit=start_failure_limit,
        stop_server=stop_server,
        start_server=start_server,
    )


# ------------------------------------------------------------------ 版本语义
def test_git_describe_version_is_newer_than_previous_tag() -> None:
    assert compare("v1.4.2-3-gabc1234", "v1.4.1") == 1
    assert is_newer("v1.4.1", "v1.4.2-3-gabc1234") is True


def test_git_describe_sits_between_tag_and_next_patch() -> None:
    assert compare("v1.4.2", "v1.4.2-3-gabc1234") == -1
    assert compare("v1.4.2-3-gabc1234", "v1.4.3") == -1
    parsed = Version.parse("v1.4.2-3-gabc1234-dirty")
    assert parsed.core == (1, 4, 2)
    assert parsed.git_distance == 3
    assert parsed.git_sha == "abc1234"
    assert parsed.dirty is True


def test_prerelease_is_lower_than_release() -> None:
    assert compare("1.4.2-rc.1", "1.4.2") == -1
    assert compare("1.4.2-alpha", "1.4.2-beta") == -1
    assert compare("1.4.2-alpha.2", "1.4.2-alpha.10") == -1
    assert is_newer("1.4.2-rc.1", "1.4.2") is True


def test_unknown_version_sorts_below_everything() -> None:
    assert Version.parse("0.0.0+unknown").is_unknown is True
    assert compare("0.0.0+unknown", "0.0.1") == -1
    assert compare("0.0.0+unknown", "0.0.0") == -1


def test_invalid_version_raises() -> None:
    with pytest.raises(InvalidVersion):
        Version.parse("not-a-version")
    with pytest.raises(InvalidVersion):
        Version.parse("")


def test_sort_and_pick_latest() -> None:
    values = ["1.4.1", "v1.4.2-3-gabc1234", "1.4.2-rc.1", "1.3.9"]
    assert sort_versions(values) == ["1.3.9", "1.4.1", "1.4.2-rc.1", "v1.4.2-3-gabc1234"]
    assert pick_latest(values) == "v1.4.2-3-gabc1234"


def test_current_version_env_then_file_then_unknown(tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    version_file = tmp_path / "VERSION"
    version_file.write_text("2.3.4\n", encoding="utf-8")
    monkeypatch.delenv("AIAS_VERSION", raising=False)
    assert current_version(version_file) == "2.3.4"
    monkeypatch.setenv("AIAS_VERSION", "v9.9.9-1-gdeadbeef")
    assert current_version(version_file) == "v9.9.9-1-gdeadbeef"
    monkeypatch.setenv("AIAS_VERSION", "   ")
    assert current_version(tmp_path / "missing.VERSION") == "0.0.0+unknown"


# ------------------------------------------------------------------ 清单校验
def test_parse_sums_handles_star_prefix_comments_and_garbage() -> None:
    good = "a" * 64
    other = "B" * 64
    text = "\n".join([
        "# release 说明",
        "",
        f"{good}  aias-1.4.2-win-amd64.zip",
        f"{other} *aias-1.4.2-linux-amd64.zip",
        "not a digest  aias.exe",
        f"{good}  too many fields here",
    ])
    sums = parse_sums(text)
    assert sums["aias-1.4.2-win-amd64.zip"] == good
    assert sums["aias-1.4.2-linux-amd64.zip"] == other.lower()
    assert "aias.exe" not in sums
    assert len(sums) == 2


def test_verify_sha256_streams_in_chunks(tmp_path: Path) -> None:
    payload = tmp_path / "blob.bin"
    payload.write_bytes(os.urandom(5000))
    digest = hashlib.sha256(payload.read_bytes()).hexdigest()
    assert verify_sha256(payload, digest, chunk_size=97) == digest
    assert file_sha256(payload, chunk_size=13) == digest


def test_checksum_mismatch_reports_both_digests(tmp_path: Path) -> None:
    payload = tmp_path / "blob.bin"
    payload.write_bytes(b"tampered")
    expected = "1" * 64
    with pytest.raises(ChecksumMismatch) as excinfo:
        verify_sha256(payload, expected)
    assert excinfo.value.expected == expected
    assert excinfo.value.actual == hashlib.sha256(b"tampered").hexdigest()


def test_bad_expected_digest_is_a_format_error(tmp_path: Path) -> None:
    payload = tmp_path / "blob.bin"
    payload.write_bytes(b"x")
    with pytest.raises(InvalidChecksumFormat):
        verify_sha256(payload, "deadbeef")


def test_require_digest_refuses_unlisted_asset(tmp_path: Path) -> None:
    sums = parse_sums(f"{'a' * 64}  other.zip")
    assert require_digest(sums, "other.zip") == "a" * 64
    with pytest.raises(MissingAsset):
        require_digest(sums, "aias.zip")


def test_platform_tag_and_asset_picking() -> None:
    assert platform_tag("Windows", "AMD64") == "win-amd64"
    assert platform_tag("Linux", "aarch64") == "linux-arm64"
    assert asset_name("aias", "v1.4.2", "win-amd64", ".zip") == "aias-1.4.2-win-amd64.zip"
    names = [
        "SHA256SUMS",
        "aias-1.4.2-win-amd64.zip",
        "aias-1.4.2-win-amd64.zip.sha256",
        "aias-1.4.2-linux-amd64.zip",
    ]
    assert pick_asset(names, TARGET) == "aias-1.4.2-win-amd64.zip"
    assert pick_asset(names, "darwin-arm64") is None


def test_extract_binary_picks_platform_member(tmp_path: Path) -> None:
    archive = _zip_binary(tmp_path, f"aias-1.4.2-{TARGET}.py", "extract-me")
    with zipfile.ZipFile(archive, "a") as bundle:
        bundle.writestr("README.md", "readme should be skipped")
    out = extract_binary(archive, tmp_path / "out", target=TARGET, stem="aias")
    assert out.name == f"aias-1.4.2-{TARGET}.py"
    assert "extract-me" in out.read_text(encoding="utf-8")


# ------------------------------------------------------------------ 冒烟测试
def test_smoke_test_accepts_exit_zero(tmp_path: Path) -> None:
    binary = _script(tmp_path, "aias.py", "smoke-ok")
    result = smoke_test(binary, timeout=30.0)
    assert result.returncode == 0
    assert result.flag == "-h"
    assert "smoke-ok" in result.output


def test_smoke_test_rejects_nonzero_exit(tmp_path: Path) -> None:
    binary = _script(tmp_path, "aias.py", "smoke-bad", ok=False)
    with pytest.raises(SmokeTestError):
        smoke_test(binary, timeout=30.0)


def test_smoke_test_times_out_on_hang(tmp_path: Path) -> None:
    binary = tmp_path / "hang.py"
    binary.write_text(
        "import sys, time\n"
        "if '-h' in sys.argv or '--version' in sys.argv:\n"
        "    time.sleep(30)\n",
        encoding="utf-8",
    )
    with pytest.raises(SmokeTestError) as excinfo:
        smoke_test(binary, flags=("-h",), timeout=0.4)
    assert excinfo.value.timed_out is True


# ------------------------------------------------------------------ 原子换装
def test_atomic_swap_backs_up_then_replaces(tmp_path: Path) -> None:
    current = tmp_path / "aias.py"
    current.write_text("OLD-BINARY", encoding="utf-8")
    new = tmp_path / "aias.new.py"
    new.write_text("NEW-BINARY", encoding="utf-8")
    result = atomic_swap(current, new)
    assert result.old == backup_path(current)
    assert current.read_text(encoding="utf-8") == "NEW-BINARY"
    assert result.old.read_text(encoding="utf-8") == "OLD-BINARY"
    assert not new.exists()
    assert result.new_sha256 == hashlib.sha256(b"NEW-BINARY").hexdigest()


def test_atomic_swap_restores_current_when_install_step_fails(tmp_path: Path) -> None:
    current = tmp_path / "aias.py"
    current.write_text("OLD-BINARY", encoding="utf-8")
    new = tmp_path / "aias.new.py"
    new.write_text("NEW-BINARY", encoding="utf-8")
    calls: list[tuple[str, str]] = []

    def flaky_replace(source: object, target: object) -> None:
        calls.append((str(source), str(target)))
        if len(calls) == 2:
            raise OSError("simulated rename failure")
        os.replace(source, target)

    with pytest.raises(SwapError):
        atomic_swap(current, new, replace=flaky_replace)
    assert current.read_text(encoding="utf-8") == "OLD-BINARY"
    assert len(calls) == 3  # 备份 / 换装(失败) / 复原


def test_atomic_swap_rejects_missing_new(tmp_path: Path) -> None:
    current = tmp_path / "aias.py"
    current.write_text("OLD", encoding="utf-8")
    with pytest.raises(SwapError):
        atomic_swap(current, tmp_path / "nope.py")


def test_rollback_without_backup_is_explicit(tmp_path: Path) -> None:
    current = tmp_path / "aias.py"
    current.write_text("CURRENT", encoding="utf-8")
    with pytest.raises(RollbackError):
        rollback(current, state_file=tmp_path / "state.json")


# ------------------------------------------------------- 服务：检查 / 下载 / 换装
def test_check_reports_newer_asset_and_urls(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "check")
    service = _make_service(tmp_path, release)
    checked = service.check()
    assert checked.current == "1.0.0"
    assert checked.latest == "1.4.2"
    assert checked.needs_update is True
    assert checked.asset == f"aias-1.4.2-{TARGET}.zip"
    assert checked.download_url and "file://" in checked.download_url
    assert checked.sums_url.endswith("SHA256SUMS")


def test_check_is_read_only(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "readonly")
    service = _make_service(tmp_path, release)
    service.check()
    assert not (tmp_path / "staging").exists()
    assert not (tmp_path / "aias.update.json").exists()


def test_check_with_unknown_current_version_offers_update(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "unknown")
    service = _make_service(tmp_path, release)
    service.version_file = tmp_path / "no-such-VERSION"
    checked = service.check()
    assert checked.current == "0.0.0+unknown"
    assert checked.needs_update is True


def test_bad_package_checksum_leaves_current_untouched(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "tampered", corrupt_sums=True)
    service = _make_service(tmp_path, release)
    before = service.current.read_bytes()
    with pytest.raises(ChecksumMismatch):
        service.update()
    assert service.current.read_bytes() == before
    assert not backup_path(service.current).exists()
    assert not list((tmp_path / "staging").glob("*.part"))


def test_smoke_failure_refuses_install(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "unstartable", ok=False)
    service = _make_service(tmp_path, release)
    before = service.current.read_bytes()
    with pytest.raises(SmokeTestError):
        service.update()
    assert service.current.read_bytes() == before
    assert not backup_path(service.current).exists()
    assert not (tmp_path / "aias.update.json").exists()


def test_good_package_is_installed_and_old_is_kept(tmp_path: Path) -> None:
    events: list[str] = []
    release = _make_release(tmp_path, "1.4.2", "brand-new")
    service = _make_service(tmp_path, release, events=events)
    before = service.current.read_text(encoding="utf-8")
    result = service.update()
    assert result.updated is True
    assert result.dry_run is False
    assert result.from_version == "1.0.0"
    assert result.to_version == "1.4.2"
    assert events == ["stop", "start"]
    assert result.restarted is True
    installed = service.current.read_text(encoding="utf-8")
    assert "brand-new" in installed
    assert "v1.0.0-old" not in installed
    old = backup_path(service.current)
    assert old.exists() and old.read_text(encoding="utf-8") == before
    state = read_state(tmp_path / "aias.update.json")
    assert state["current_version"] == "1.4.2"
    assert state["pending"]["to"] == "1.4.2"
    assert state["last_update"]["from"] == "1.0.0"
    assert not list((tmp_path / "staging").glob("*.part"))


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "dry")
    service = _make_service(tmp_path, release)
    before = service.current.read_bytes()
    result = service.update(dry_run=True)
    assert result.updated is False
    assert result.dry_run is True
    assert result.plan["asset"] == f"aias-1.4.2-{TARGET}.zip"
    assert service.current.read_bytes() == before
    assert not (tmp_path / "staging").exists()
    assert not (tmp_path / "aias.update.json").exists()


def test_update_is_noop_when_already_current(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "0.9.0", "older-upstream")
    service = _make_service(tmp_path, release)
    before = service.current.read_bytes()
    result = service.update()
    assert result.updated is False
    assert result.reason == "已是最新版本"
    assert service.current.read_bytes() == before


# ------------------------------------------------------- 连续启动失败 → 回滚
def test_three_failed_starts_trigger_auto_rollback(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "will-crash")
    service = _make_service(tmp_path, release)
    state_file = tmp_path / "aias.update.json"
    good = service.current.read_text(encoding="utf-8")
    backup = service.current.parent / (service.current.name + ".old")
    backup.write_text(good, encoding="utf-8")
    service.current.write_text("BROKEN-NEW-BINARY", encoding="utf-8")
    write_state(state_file, {
        "current_version": "1.4.2",
        "pending": {"from": "1.0.0", "to": "1.4.2", "attempts": 0,
                    "staged_at": "2026-12-14T00:00:00+00:00"},
    })

    first = service.note_start_attempt()
    second = service.note_start_attempt()
    assert first.rolled_back is False and first.attempts == 1
    assert second.rolled_back is False and second.attempts == 2
    assert service.current.read_text(encoding="utf-8") == "BROKEN-NEW-BINARY"

    third = service.note_start_attempt()
    assert third.rolled_back is True
    assert third.attempts == 3
    assert service.current.read_text(encoding="utf-8") == good
    failed = failed_path(service.current)
    assert failed.exists()
    assert failed.read_text(encoding="utf-8") == "BROKEN-NEW-BINARY"
    state = read_state(state_file)
    assert state["pending"] is None
    assert state["current_version"] == "1.0.0"
    assert state["rollbacks"] and state["rollbacks"][-1]["attempts"] == 3
    assert any(event["kind"] == "rollback" for event in state["events"])


def test_start_attempt_budget_is_noop_without_pending(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "noop")
    service = _make_service(tmp_path, release)
    outcome = enforce_start_budget(tmp_path / "aias.update.json", service.current)
    assert outcome.attempts == 0
    assert outcome.rolled_back is False


def test_mark_stable_clears_pending(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "stable")
    service = _make_service(tmp_path, release)
    state_file = tmp_path / "aias.update.json"
    write_state(state_file, {
        "current_version": "1.4.2",
        "pending": {"from": "1.0.0", "to": "1.4.2", "attempts": 2},
    })
    assert record_start_attempt(state_file) == 3
    attempts = service.mark_stable()
    state = read_state(state_file)
    assert attempts >= 0
    assert state["pending"] is None
    assert any(event["kind"] == "settled" for event in state["events"])


# ------------------------------------------------------- 状态文件原子写
def test_write_state_is_atomic_and_parsable(tmp_path: Path) -> None:
    state_file = tmp_path / "aias.update.json"
    payload = state_default("1.0.0")
    payload["pending"] = {"from": "1.0.0", "to": "1.4.2", "attempts": 0}
    write_state(state_file, payload)
    assert json.loads(state_file.read_text(encoding="utf-8"))["pending"]["to"] == "1.4.2"
    tmp = state_file.with_name(state_file.name + ".tmp")
    assert not tmp.exists()


def test_write_state_failure_leaves_no_half_json(tmp_path: Path) -> None:
    state_file = tmp_path / "aias.update.json"
    write_state(state_file, state_default("1.0.0"))

    def boom(source: object, target: object) -> None:
        raise OSError("simulated crash during replace")

    with pytest.raises(OSError):
        write_state(state_file, {"current_version": "9.9.9", "pending": None}, replace=boom)
    tmp = state_file.with_name(state_file.name + ".tmp")
    assert not tmp.exists()
    parsed = json.loads(state_file.read_text(encoding="utf-8"))
    assert parsed["current_version"] == "1.0.0"


def test_read_state_tolerates_corrupt_file(tmp_path: Path) -> None:
    state_file = tmp_path / "aias.update.json"
    state_file.write_text('{"pending": {"attempts": 2}', encoding="utf-8")
    state = read_state(state_file)
    assert state["pending"] is None
    assert state["schema"] == 1


# ------------------------------------------------------------- API 三动作
def test_api_three_actions_are_independently_callable(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "api")
    service = _make_service(tmp_path, release)
    checked = service.handle("check")
    assert checked["action"] == "check" and checked["ok"] is True
    assert checked["result"]["needs_update"] is True

    plan = service.api_update(dry_run=True)
    assert plan["result"]["dry_run"] is True
    assert plan["result"]["updated"] is False

    applied = service.api_update()
    assert applied["result"]["updated"] is True

    rolled = service.api_rollback()
    assert rolled["action"] == "rollback"
    assert rolled["result"]["to_version"] == "1.0.0"
    assert Path(rolled["result"]["failed_artifact"]).exists()
    assert "v1.0.0-old" in service.current.read_text(encoding="utf-8")


def test_unknown_api_action_raises(tmp_path: Path) -> None:
    release = _make_release(tmp_path, "1.4.2", "unknown-action")
    service = _make_service(tmp_path, release)
    with pytest.raises(UnknownAction):
        service.handle("format-disk")


def test_detect_target_matches_platform_tag() -> None:
    assert detect_target() == platform_tag()
    assert "-" in detect_target()


def test_manifest_error_is_the_common_base() -> None:
    assert issubclass(ChecksumMismatch, ManifestError)
    assert issubclass(MissingAsset, ManifestError)
    assert issubclass(SwapError, Exception)
    assert sys.version_info >= (3, 10)
