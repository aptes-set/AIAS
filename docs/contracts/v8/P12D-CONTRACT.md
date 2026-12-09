# P12-D 契约：机制库 / 攻击链 / 云原生工具化 / MCP 接线

- 阶段：P12-D（检测深度 D：机制库与链）
- 状态：现行（2026-12-09）
- 上游：P12-A 感知、P12-B 构造、P12-C 验证、P8 知识治理
- 下游：P5 报告（攻击链一节）、P13 治理（机制 trust/acl）

## 1. 目的

把前三个子阶段产出的“单点能力”变成**可组合的作战知识**：

```text
1. 机制库      结构化先验：前置条件 / 相关工具 / 证据类型 / ATT&CK / 下一步
2. 攻击链      attack_chain_build 用机制库把 confirmed+evidence 的发现串成链
3. 云原生      trivy / kube-bench 工具化（经 engine-tools），归一化 + 显式降级
4. MCP         外部工具接入（stdio JSON-RPC），默认 fail-closed 策略
```

## 2. 不变量（硬）

```text
I1  机制库与 P8 同源治理：trust_level / ttl_days / acl / version / conflict_group；
    检索必须执行四条规则（低 trust 不覆盖高 trust、过期不返回、ACL 不匹配不返回、冲突显式标记）。
I2  attack_chain_build 只接受 status=confirmed 且带 evidence_ids 的发现；
    否则返回 ok=false + reason（“链不能凭空构造”），不允许构造“疑似链”。
I3  链的每一步必须带 mechanism / evidence_ids / attack（ATT&CK）/ severity，可被报告直接引用。
I4  trivy / kube-bench 二进制缺失或没有集群时必须 `degraded=true` + 可解释 reason，
    不允许静默成功；有结果时必须归一化成统一 findings/checks。
I5  MCP：server 必须在 MCP_CONFIG 白名单里；工具必须在 server 的 allow 列表里；
    危险工具名（shell/exec/eval/write/delete）默认拒绝；无配置一律拒绝（fail-closed）。
I6  禁止 import app.agents.*；机制库不得退化成“向量相似度检索”。
```

## 3. 交付物

| 文件 | 说明 |
|---|---|
| `ai-platform/app/mechanisms/catalog.py` | Mechanism 模型、加载/规范化、`select_mechanisms`（四规则） |
| `ai-platform/app/mechanisms/chain.py` | `build_chain`（confirmed-only + 前置条件排序 + gaps） |
| `ai-platform/knowledge/mechanisms.json` | 14 条机制（含 1 条 acme ACL 专属、2 组冲突） |
| `ai-platform/app/agent/mechanism_tools.py` | `mechanism_lookup` |
| `ai-platform/app/agent/platform_tools.py` | `container_image_scan` / `k8s_benchmark` / `mcp_list_tools` / `mcp_call` |
| `ai-platform/app/agent/utility_tools.py` | `attack_chain_build` 重写（去 app.agents） |
| `scripts/e2e/verify_p12d.py` | 验收脚本（P12D-01..07） |
| `scripts/e2e/mcp_fixture_server.py` | MCP stdio 夹具（含故意危险的 `shell_exec`） |

## 4. 验收（matrix P12D）

```text
P12D-01 L1  机制库加载 + 治理四规则（trust/ttl/acl/conflict）
P12D-02 L3  机制检索工具：命中 + acl 丢弃 + min_trust 过滤
P12D-03 L3  攻击链：confirmed+evidence → 有序链（机制/证据/ATT&CK/gaps）
P12D-04 L4  负向：未确认 / 无证据的发现不得构造链（ok=false + reason）
P12D-05 L3  trivy 工具化：经 engine-tools 真调用，结论结构化（findings 或显式降级）
P12D-06 L3  kube-bench 工具化：无集群显式降级并说明
P12D-07 L3  MCP 接线：真起 stdio server → 列工具 → 调用；负向：危险工具/未配置 server 被拒
```

## 5. 已知边界（进 00-LIMITS）

```text
N-P12D-1  trivy / kube-bench 二进制不在当前镜像内（trivy release 资产在本网络不可达），
          因此 P12D-05/06 的“真扫”能力降级为“接线 + 归一化 + 显式降级”；
          镜像内补 trivy/kube-bench 后同一工具无需改码即可产出 findings。
N-P12D-2  kube-bench 需要在 Kubernetes 节点内运行；本机没有可检查的节点。
N-P12D-3  机制库的 effective tenant 仍由调用方给出（与 P8 的 actor 来源问题同源）。
```

## 6. 回滚

```text
代码：git revert <commit>（新增文件删除；knowledge/mechanisms.json 删除即可）
数据：无表变更
运行：docker restart aias-ai（bind mount 生效，无需重建镜像）
```
