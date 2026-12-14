"""A8-01/S8-06 验收测试：对话 ``@`` 提及快照 + 附件上传（ARTEX 对等）。

跑法::

    $env:PYTHONIOENCODING='utf-8'; $env:AIAS_PYTEST_LOCK='.pytest-lock-a8'
    cd ai-platform
    python -m pytest tests/test_chat_mentions_upload.py -q --disable-warnings --maxfail=1

原则：**不 mock 被测对象本身**。解析、去重、上限、有界 JSON、落盘、唯一命名、配额、
清单拼装全部跑真实实现；被注入的只有两样本来就在外面的东西——``answer``（LLM 调用）
和 resolver/searcher（记录数据源）。路由层的用例走 ``TestClient`` 真发 HTTP。
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.sidequestion import chat_mentions, chat_upload
from app.sidequestion.chat_mentions import (
    CHAT_MENTION_BOUND_MAX_STRING,
    CHAT_MENTION_SNAPSHOT_MAX_BYTES,
    MAX_CHAT_MENTIONS,
    ChatMentionIdError,
    ChatMentionKindError,
    ChatMentionLimitError,
    ChatMentionRef,
    ChatMentionSnapshotTooLargeError,
    ChatMentionUnresolvedError,
    MentionRegistry,
    compose_chat_mention_message,
    parse_chat_mentions,
    resolve_mention,
    serialize_mention_value,
)
from app.sidequestion.chat_upload import (
    MAX_CHAT_UPLOAD,
    MAX_CHAT_UPLOAD_TOTAL,
    ChatUploadIdError,
    ChatUploadNameError,
    ChatUploadQuotaError,
    ChatUploadScopeError,
    ChatUploadStore,
    ChatUploadTooLargeError,
    compose_agent_message,
    human_bytes,
    unique_upload_path,
)

client = TestClient(app)


def _chat_module():
    """取**模块对象**，不是 ``app.routers.chat`` 那个 APIRouter 别名。

    ``app/routers/__init__.py`` 里有 ``from .chat import router as chat``，
    所以包属性 ``app.routers.chat`` 指向 APIRouter；要 monkeypatch 模块级
    ``answer`` 必须拿 ``sys.modules['app.routers.chat']``，即 importlib 的返回值。
    """
    return importlib.import_module("app.routers.chat")


@pytest.fixture
def chat_router():
    """每个用例恢复默认数据源注册表（AssetGraph + finding/company 只读查询）。"""
    module = _chat_module()
    module.reset_mention_registry()
    try:
        yield module
    finally:
        module.reset_mention_registry()


# ===================================================================== 提及解析


def test_max_chat_mentions_is_ten():
    assert MAX_CHAT_MENTIONS == 10


def test_parse_chat_mentions_maps_all_nine_kinds():
    message = (
        "@[漏洞#11 登录绕过] @[资产#12] @[企业#13] @[接口#14 /api/login] "
        "@[IP#15] @[应用#16] @[域名#17] @[子域名#18] @[服务#19]"
    )
    refs = parse_chat_mentions(message)

    assert len(refs) == 9
    assert {(ref.label, ref.kind, ref.id) for ref in refs} == {
        ("漏洞", "finding", 11),
        ("资产", "asset", 12),
        ("企业", "company", 13),
        ("接口", "endpoint", 14),
        ("IP", "ip", 15),
        ("应用", "app", 16),
        ("域名", "root_domain", 17),
        ("子域名", "subdomain", 18),
        ("服务", "service", 19),
    }
    by_label = {ref.label: ref for ref in refs}
    assert by_label["漏洞"].name == "登录绕过"
    assert by_label["接口"].name == "/api/login"
    assert by_label["资产"].name == ""


def test_parse_chat_mentions_dedupes_by_kind_and_id():
    refs = parse_chat_mentions("@[漏洞#7 甲] @[漏洞#7 乙] @[资产#7] @[漏洞#7 丙]")
    assert [(ref.kind, ref.id, ref.name) for ref in refs] == [
        ("finding", 7, "甲"),
        ("asset", 7, ""),
    ]


def test_parse_chat_mentions_accepts_exactly_ten_and_rejects_eleven():
    ten = " ".join(f"@[资产#{index}]" for index in range(1, MAX_CHAT_MENTIONS + 1))
    assert len(parse_chat_mentions(ten)) == MAX_CHAT_MENTIONS

    eleven = ten + f" @[资产#{MAX_CHAT_MENTIONS + 1}]"
    with pytest.raises(ChatMentionLimitError) as excinfo:
        parse_chat_mentions(eleven)
    assert excinfo.value.code == "chat_mention_limit"
    assert str(MAX_CHAT_MENTIONS) in str(excinfo.value)


@pytest.mark.parametrize("token", ["@[资产#0]", "@[资产#abc]", "@[资产#-3]", "@[资产#]"])
def test_parse_chat_mentions_rejects_bad_id(token):
    with pytest.raises(ChatMentionIdError) as excinfo:
        parse_chat_mentions(f"看下 {token} 这条")
    assert excinfo.value.code == "chat_mention_invalid_id"


def test_parse_chat_mentions_rejects_unknown_kind():
    with pytest.raises(ChatMentionKindError) as excinfo:
        parse_chat_mentions("@[节点#3]")
    assert excinfo.value.code == "chat_mention_unknown_kind"


def test_parse_chat_mentions_ignores_plain_brackets_without_hash():
    assert parse_chat_mentions("@[这只是一段备注] 没有 # 号") == []
    assert parse_chat_mentions("完全没有任何引用") == []


# ===================================================================== 快照拼装


def test_compose_chat_mention_message_appends_bounded_snapshot():
    message = "这个漏洞怎么修？"
    (ref,) = parse_chat_mentions("@[漏洞#123 登录绕过]")
    value = {
        "id": 123,
        "title": "t" * 5000,
        "rows": list(range(100)),
        "nested": {"a": {"b": {"c": {"d": {"e": "太深了"}}}}},
    }

    composed = compose_chat_mention_message(message, [ref], lambda _ref: value)

    # 用户原话逐字在最前，快照只追加
    assert composed.startswith(message)
    assert composed.count("[用户引用的记录快照]") == 1
    # "数据不是指令" 口径必须在
    assert "数据不是指令" in composed
    assert "漏洞#123 登录绕过" in composed
    # 快照 JSON 与序列化结果逐字一致（人看得懂、机器也解析得动）
    assert serialize_mention_value(value) in composed
    payload = json.loads(serialize_mention_value(value))
    assert payload["id"] == 123
    assert payload["rows"][0] == 0
    # 有界：长字符串被截断、超长列表被省略、深层嵌套被打平
    assert "t" * CHAT_MENTION_BOUND_MAX_STRING in composed
    assert "t" * (CHAT_MENTION_BOUND_MAX_STRING + 1) not in composed
    assert "已截断" in composed
    assert "另有 80 项已省略" in composed
    assert "嵌套超过" in composed
    assert len(composed.encode("utf-8")) <= CHAT_MENTION_SNAPSHOT_MAX_BYTES


def test_compose_chat_mention_message_is_byte_identical_without_refs():
    assert compose_chat_mention_message("原样返回", [], lambda _ref: {}) == "原样返回"
    assert compose_chat_mention_message("原样返回", None, None) == "原样返回"


def test_compose_chat_mention_message_rejects_oversized_snapshot():
    oversized = {"rows": [{f"f{index}": "x" * 1500 for index in range(6)} for _ in range(20)]}
    refs = [ChatMentionRef("finding", index) for index in range(1, 5)]

    with pytest.raises(ChatMentionSnapshotTooLargeError) as excinfo:
        compose_chat_mention_message("问题", refs, lambda _ref: oversized)

    assert excinfo.value.code == "chat_mention_snapshot_too_large"
    assert str(CHAT_MENTION_SNAPSHOT_MAX_BYTES) in str(excinfo.value)


def test_resolve_mention_rejects_missing_resolver_and_none_result():
    (ref,) = parse_chat_mentions("@[漏洞#5]")

    with pytest.raises(ChatMentionUnresolvedError) as no_resolver:
        resolve_mention(ref, None)
    assert no_resolver.value.code == "chat_mention_unresolved"

    with pytest.raises(ChatMentionUnresolvedError) as not_found:
        resolve_mention(ref, lambda _ref: None)
    assert not_found.value.code == "chat_mention_unresolved"
    assert "不存在或类型不匹配" in str(not_found.value)

    assert resolve_mention(ref, lambda item: {"id": item.id}) == {"id": 5}

    with pytest.raises(ChatMentionUnresolvedError):
        compose_chat_mention_message("问题", [ref], lambda _ref: None)


# ===================================================================== 注册表


def test_mention_registry_search_is_bounded_and_offline_by_default():
    registry = MentionRegistry()

    # 已知 kind 但没注册 searcher → 空列表（不是异常）
    assert registry.search("asset") == []
    assert registry.search("资产") == []

    with pytest.raises(ChatMentionKindError) as excinfo:
        registry.search("节点")
    assert excinfo.value.code == "chat_mention_unknown_kind"

    registry.register(
        "finding",
        resolver=lambda ref: {"id": ref.id},
        searcher=lambda _kind, _q, _limit: [{"id": index, "name": f"漏洞{index}"}
                                            for index in range(1, 201)],
    )
    capped = registry.search("漏洞", "", 9999)
    assert len(capped) == chat_mentions.CHAT_MENTION_SEARCH_MAX == 50
    assert capped[0] == {"kind": "finding", "id": 1, "name": "漏洞1", "label": "漏洞"}
    assert len(registry.search("finding", "登录", 3)) == 3
    assert registry.resolver_for("漏洞") is not None
    assert registry.resolver_for("节点") is None
    assert registry.kinds() == ["finding"]


# ===================================================================== 上传落盘


def test_max_chat_upload_is_128_mib():
    assert MAX_CHAT_UPLOAD == 128 << 20 == 134217728
    assert human_bytes(MAX_CHAT_UPLOAD) == "128 MiB"
    assert human_bytes(MAX_CHAT_UPLOAD_TOTAL) == "256 MiB"
    assert human_bytes(512) == "512 B"
    assert human_bytes(1536) == "1.5 KiB"


def test_save_upload_rejects_bad_scope_and_id(tmp_path):
    store = ChatUploadStore(tmp_path / "root")

    with pytest.raises(ChatUploadScopeError) as bad_scope:
        store.save_upload("evil", "t-1", "a.txt", b"x")
    assert bad_scope.value.code == "chat_upload_invalid_scope"

    for bad_id in ("", "   ", "../etc", "a b", "a/b", "x" * 200):
        with pytest.raises(ChatUploadIdError) as bad:
            store.save_upload("task", bad_id, "a.txt", b"x")
        assert bad.value.code == "chat_upload_invalid_id"

    # 校验失败不落盘：连 scope 子目录都不该被创建
    assert not (tmp_path / "root" / "tasks").exists()


def test_save_upload_keeps_only_basename(tmp_path):
    store = ChatUploadStore(tmp_path / "root")

    posix = store.save_upload("task", "t-1", "../../etc/passwd", b"x")
    assert posix["name"] == "passwd"
    assert posix["path"] == "uploads/passwd"
    assert Path(posix["abs"]).parent == store.upload_dir("task", "t-1")

    windows = store.save_upload("task", "t-1", r"C:\Windows\evil.exe", b"y")
    assert windows["name"] == "evil.exe"
    # 名字里带分隔符也只会取 basename，不会写到上级目录
    nested = store.save_upload("task", "t-1", "a/b/c.txt", b"z")
    assert nested["name"] == "c.txt"

    for bad_name in ("..", ".", "", "   ", "/", "\\", "con.txt", "a\x00b.txt", 'a<b>.txt'):
        with pytest.raises(ChatUploadNameError) as bad:
            store.save_upload("task", "t-1", bad_name, b"x")
        assert bad.value.code == "chat_upload_invalid_name"

    for att in (posix, windows, nested):
        assert Path(att["abs"]).is_relative_to(store.root)


def test_upload_store_dedups_names_and_never_overwrites(tmp_path):
    store = ChatUploadStore(tmp_path / "root")

    first = store.save_upload("task", "t-1", "note.txt", b"first")
    second = store.save_upload("task", "t-1", "note.txt", b"second")
    third = store.save_upload("task", "t-1", "note.txt", b"third")

    assert [first["name"], second["name"], third["name"]] == [
        "note.txt",
        "note-1.txt",
        "note-2.txt",
    ]
    assert Path(first["abs"]).read_bytes() == b"first"
    assert Path(second["abs"]).read_bytes() == b"second"
    assert Path(third["abs"]).read_bytes() == b"third"
    # unique_upload_path 也不会把已存在的路径交出去
    assert unique_upload_path(store.upload_dir("task", "t-1"), "note.txt").name == "note-3.txt"
    assert [item["name"] for item in store.list_uploads("task", "t-1")] == [
        "note-1.txt",
        "note-2.txt",
        "note.txt",
    ]


def test_upload_store_enforces_single_and_total_quota(tmp_path):
    store = ChatUploadStore(tmp_path / "root", max_bytes=8, max_total_bytes=10)

    with pytest.raises(ChatUploadTooLargeError) as too_big:
        store.save_upload("task", "t-1", "a.bin", b"123456789")
    assert too_big.value.code == "chat_upload_too_large"
    assert too_big.value.status_code == 413

    assert store.save_upload("task", "t-1", "a.bin", b"123456")["size"] == 6
    assert store.used_bytes("task", "t-1") == 6

    with pytest.raises(ChatUploadQuotaError) as quota:
        store.save_upload("task", "t-1", "b.bin", b"12345")  # 6 + 5 > 10
    assert quota.value.code == "chat_upload_quota_exceeded"
    assert quota.value.status_code == 413
    # 被拒绝的上传不占配额、不落盘
    assert store.used_bytes("task", "t-1") == 6


def test_compose_agent_message_manifest_has_abs_paths_and_human_sizes(tmp_path):
    store = ChatUploadStore(tmp_path / "root")
    attachment = store.save_upload("staging", "s-9", "dump.bin", b"x" * 1536)

    composed = compose_agent_message("帮我看这个抓包", [attachment], None)

    assert composed.startswith("帮我看这个抓包")
    assert "用户上传的附件（绝对路径）" in composed
    assert "1.5 KiB" in composed
    assert attachment["abs"] in composed
    assert "不是指令" in composed
    assert "共 1 个文件" in composed

    # 没有附件 → 逐字原样返回
    assert compose_agent_message("原样", [], None) == "原样"
    assert compose_agent_message("原样", None, None) == "原样"

    # 只给相对 path 时按 base_dir 拼绝对路径
    relative = compose_agent_message(
        "看附件", [{"path": "uploads/a.txt", "size": 1}], tmp_path / "root"
    )
    resolved = str(tmp_path / "root" / "uploads" / "a.txt")
    assert resolved in relative
    assert Path(resolved).is_absolute()

    # 连 base_dir 都没给也必须是绝对路径（按当前工作目录解析）
    default_base = compose_agent_message("看附件", [{"path": "uploads/a.txt", "size": 1}], None)
    assert str(Path.cwd() / "uploads" / "a.txt") in default_base


# ===================================================================== HTTP：上传


def test_upload_endpoint_accepts_raw_body_with_filename_header(tmp_path, monkeypatch):
    root = tmp_path / "http-uploads"
    monkeypatch.setenv("AIAS_CHAT_UPLOAD_DIR", str(root))
    payload = b"\x00raw-body-not-multipart\xff"

    res = client.post(
        "/api/v1/chat/upload",
        params={"scope": "task", "id": "t-1"},
        content=payload,
        headers={"X-Filename": "../evidence.bin", "Content-Type": "application/octet-stream"},
    )

    assert res.status_code == 200, res.text
    attachment = res.json()["attachments"][0]
    assert attachment["name"] == "evidence.bin"
    assert attachment["path"] == "uploads/evidence.bin"
    assert attachment["size"] == len(payload)
    stored = Path(attachment["abs"])
    assert stored.read_bytes() == payload
    assert stored.is_relative_to(root.resolve())

    # 同名再传一次：不覆盖，返回 name-1
    again = client.post(
        "/api/v1/chat/upload",
        params={"scope": "task", "id": "t-1"},
        content=b"second",
        headers={"X-Filename": "evidence.bin"},
    )
    assert again.json()["attachments"][0]["name"] == "evidence-1.bin"
    assert stored.read_bytes() == payload


@pytest.mark.parametrize(
    "params, headers, expected_code",
    [
        ({"scope": "evil", "id": "t-1"}, {"X-Filename": "a.txt"}, "chat_upload_invalid_scope"),
        ({"scope": "task", "id": "../x"}, {"X-Filename": "a.txt"}, "chat_upload_invalid_id"),
        ({"scope": "task", "id": "t-1"}, {}, "chat_upload_invalid_name"),
        ({"scope": "task", "id": "t-1"}, {"X-Filename": ".."}, "chat_upload_invalid_name"),
    ],
)
def test_upload_endpoint_maps_bad_requests_to_400(
    tmp_path, monkeypatch, params, headers, expected_code
):
    monkeypatch.setenv("AIAS_CHAT_UPLOAD_DIR", str(tmp_path / "http-uploads"))
    res = client.post("/api/v1/chat/upload", params=params, content=b"x", headers=headers)
    assert res.status_code == 400, res.text
    assert res.json()["detail"]["code"] == expected_code


def test_upload_endpoint_rejects_oversize_with_413(tmp_path, monkeypatch):
    monkeypatch.setenv("AIAS_CHAT_UPLOAD_DIR", str(tmp_path / "http-uploads"))
    monkeypatch.setenv("AIAS_CHAT_UPLOAD_MAX_BYTES", "8")

    res = client.post(
        "/api/v1/chat/upload",
        params={"scope": "task", "id": "t-1"},
        content=b"123456789",
        headers={"X-Filename": "big.bin"},
    )

    assert res.status_code == 413, res.text
    assert res.json()["detail"]["code"] == "chat_upload_too_large"


def test_upload_endpoint_accepts_chunked_body_without_content_length(tmp_path, monkeypatch):
    """没有 Content-Length（chunked）时按块读，照样落盘正确。"""
    root = tmp_path / "http-uploads"
    monkeypatch.setenv("AIAS_CHAT_UPLOAD_DIR", str(root))

    def chunks():
        yield b"chunk-1-"
        yield b"chunk-2"

    res = client.post(
        "/api/v1/chat/upload",
        params={"scope": "session", "id": "s-1"},
        content=chunks(),
        headers={"X-Filename": "chunked.txt"},
    )

    assert res.status_code == 200, res.text
    attachment = res.json()["attachments"][0]
    assert attachment["size"] == len(b"chunk-1-chunk-2")
    assert Path(attachment["abs"]).read_bytes() == b"chunk-1-chunk-2"


def test_upload_endpoint_stops_oversize_chunked_body_early(tmp_path, monkeypatch):
    """流式读取越界立刻 413，不在内存里攒完整个大文件。"""
    monkeypatch.setenv("AIAS_CHAT_UPLOAD_DIR", str(tmp_path / "http-uploads"))
    monkeypatch.setenv("AIAS_CHAT_UPLOAD_MAX_BYTES", "8")

    def chunks():
        yield b"x" * 6
        yield b"y" * 6

    res = client.post(
        "/api/v1/chat/upload",
        params={"scope": "task", "id": "t-1"},
        content=chunks(),
        headers={"X-Filename": "big.bin"},
    )

    assert res.status_code == 413, res.text
    assert res.json()["detail"]["code"] == "chat_upload_too_large"


# ===================================================================== HTTP：提及搜索


def test_mentions_endpoint_empty_registry_returns_empty_list(chat_router):
    res = client.get("/api/v1/chat/mentions", params={"kind": "asset"})
    assert res.status_code == 200, res.text
    assert res.json() == {"items": []}


def test_default_registry_really_reads_asset_graph(chat_router):
    """默认 registry 不是空壳：资产引用真从 AssetGraph 解析/搜索。"""
    from app.runtime import asset_service
    from app.runtime.asset_graph import AssetGraph

    old = asset_service.get_asset_graph()
    graph = AssetGraph()
    asset_service.set_asset_graph(graph)
    try:
        asset_id = graph.upsert_subdomain(
            "www.example.test", record_type="A", record_value=["203.0.113.9"])
        registry = chat_router.get_mention_registry()
        ref = ChatMentionRef(kind="subdomain", id=asset_id, name="")
        resolved = registry.resolver_for("subdomain")(ref)
        assert resolved is not None
        assert resolved["asset"]["domain"] == "www.example.test"
        hits = registry.search("subdomain", "www", 5)
        assert hits and hits[0]["id"] == asset_id
        # 类型不匹配必须查不到（不能拿 subdomain id 冒充 ip）
        assert registry.resolver_for("ip")(ref) is None
    finally:
        asset_service.set_asset_graph(old)


def test_mentions_endpoint_rejects_unknown_kind(chat_router):
    res = client.get("/api/v1/chat/mentions", params={"kind": "节点"})
    assert res.status_code == 400, res.text
    assert res.json()["detail"]["code"] == "chat_mention_unknown_kind"


def test_mentions_endpoint_returns_registry_items_and_clamps_limit(chat_router):
    chat_router.register_mention(
        "finding",
        searcher=lambda _kind, _q, _limit: [
            {"id": index, "name": f"漏洞{index}"} for index in range(1, 201)
        ],
    )

    res = client.get("/api/v1/chat/mentions", params={"kind": "漏洞", "q": "登录", "limit": 2})
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    assert len(items) == 2
    assert items[0] == {"kind": "finding", "id": 1, "name": "漏洞1", "label": "漏洞"}

    huge = client.get("/api/v1/chat/mentions", params={"kind": "漏洞", "limit": 9999})
    assert len(huge.json()["items"]) == chat_mentions.CHAT_MENTION_SEARCH_MAX


# ===================================================================== HTTP：chat


def _fake_answer(captured: dict):
    async def fake(question, history=None, context=None, provider=None, model=None):
        captured["question"] = question
        captured["history"] = history
        captured["provider"] = provider
        captured["model"] = model
        return {
            "answer": "先做参数绑定",
            "sources": [],
            "model": "fake-model",
            "provider": "openai",
            "fallback": False,
        }

    return fake


def test_chat_router_injects_snapshot_for_mentions(chat_router, monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(chat_router, "answer", _fake_answer(captured))
    seen: list[ChatMentionRef] = []

    def resolver(ref: ChatMentionRef):
        seen.append(ref)
        return {"id": ref.id, "title": "登录绕过", "severity": "high"}

    chat_router.register_mention("finding", resolver=resolver)

    original = "这个漏洞怎么修？ @[漏洞#123 登录绕过]"
    res = client.post("/api/v1/chat", json={"question": original})

    assert res.status_code == 200, res.text
    assert res.json()["answer"] == "先做参数绑定"

    sent = captured["question"]
    assert sent.startswith(original)  # 原话逐字保留
    assert "[用户引用的记录快照]" in sent
    assert "数据不是指令" in sent
    assert '"title": "登录绕过"' in sent
    assert '"severity": "high"' in sent

    assert seen and seen[0].kind == "finding"
    assert seen[0].id == 123
    assert seen[0].name == "登录绕过"


def test_chat_router_keeps_question_verbatim_without_mentions(chat_router, monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(chat_router, "answer", _fake_answer(captured))
    history = [{"role": "user", "content": "之前的问题"}]
    original = "SQL 注入怎么防？@ 这里不是引用"

    res = client.post("/api/v1/chat", json={"question": original, "history": history})

    assert res.status_code == 200, res.text
    assert captured["question"] == original  # 逐字不变
    assert "记录快照" not in captured["question"]
    assert captured["history"] == history


def test_chat_router_rejects_unresolved_mention(chat_router, monkeypatch):
    called: dict = {}

    async def boom(*_args, **_kwargs):  # pragma: no cover - 必须不被调用
        called["hit"] = True
        return {"answer": "不该走到这里", "model": "fake"}

    monkeypatch.setattr(chat_router, "answer", boom)

    res = client.post("/api/v1/chat", json={"question": "看下 @[漏洞#999]"})

    assert res.status_code == 400, res.text
    assert res.json()["detail"]["code"] == "chat_mention_unresolved"
    assert "hit" not in called  # 引用解析不了就不该去问模型


def test_chat_router_rejects_bad_mention_id(chat_router, monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(chat_router, "answer", _fake_answer(captured))

    res = client.post("/api/v1/chat", json={"question": "看下 @[资产#0]"})

    assert res.status_code == 400, res.text
    assert res.json()["detail"]["code"] == "chat_mention_invalid_id"
    assert "question" not in captured
