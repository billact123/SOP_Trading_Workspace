# 实盘前整改批次 2（加密主线 `SOP_Crypto_v7`）R1 独立审计与审签单

- **任务编号**：`20261215_pre_live_batch2_crypto`
- **审计角色**：Neon High（架构立项 / 洁净室独立审计 / 审签）
- **开发角色**：Codex（`session_id=01a2757f-3075-7781-a26e-bafb5190a2b0`，`exit_code=0`，耗时 `1284.78s`）
- **基线提交**：`b3819d8`（分支 `feat/pre-live-batch1-2-hardening`）

---

## 一、 逐项代码审查结论（生产代码 0 缺陷）

| 缺陷编号 | 整改目标 | 修改文件 | 审查结论 | 核验要点 |
| --- | --- | --- | --- | --- |
| `P0-02` | 加密下单意图先落库、非终态禁止二次下单与重启查证 | `bot/storage/state_db.py`、`bot/exchange/binance_futures.py`、`bot/crypto_runner.py` | 通过 | 新增 `crypto_intents`/`begin_crypto_intent`/`finish_crypto_intent`；`_execute_leg` 先落库后发单，未证终态冻结整批并按实仓补保护 |
| `P0-03` | 紧急市价自救与普通平仓须带方向净仓归零证明 | `bot/exchange/binance_futures.py`、`bot/crypto_runner.py` | 通过 | `_emergency_market_flatten` 与 `close_position_protective` 校验 `FILLED`、成交量与带方向 `positionRisk` 归零后才可清挂单，未归零即暂停并接管余仓 |
| `P0-04` | 保护单全字段核验与双向持仓对账 | `bot/exchange/binance_futures.py`、`bot/crypto_runner.py` | 通过 | `matches_protection` 校验标的、反向侧、类型、有效状态、`reduceOnly`、剩余数量与价格；孤儿仓先登记并刷新视图防重复补单，击穿走统一结算 |
| `P0-05`（加密） | 加密模式与身份 fail-closed、禁静默回退示例配置 | `bot/crypto_runner.py` | 通过 | `_validate_crypto_settings` 在开库前严格校验精确 `mode`、`venue == "futures"`、非空 `bot_id`/`account_group`；显式配置缺失直接报错 |
| `P1-01` | 自动 `4H` 与半自动审批准入复用前置巡检与快照 | `bot/crypto_runner.py` | 通过 | `_preflight` 与 `_risk_block` 校验巡检无异常、可信快照、`allow_new_risk`、无降级、可用保证金与权限核实；异常即中止同批余下候选 |
| `P1-02` | 首次流水降级禁止写入不可信权益快照 | `bot/crypto_runner.py` | 通过 | `_record_equity_snapshot` 复用 `_watch_nav` 且未通过 `_trusted_nav` 时跳过写快照，保护建账纪元 |
| `P1-03` | 划转流水结构/时间/翻页完整性校验与显式降级 | `bot/exchange/binance_futures.py` | 通过 | `_fetch_income_paginated` 与 `_validated_transfers` 拒绝畸形页、非字典行、坏时间/金额、冲突编号、翻页上限截断，正常空页安全解除 |
| `P1-04` | `/resume` 原子恢复与 `/status` 只读隔离 | `bot/crypto_runner.py` | 通过 | `_verified_resume_nav` 先验可信净值再在单事务中解除暂停/锁存与重锚峰值；`/status` 传入 `read_only=True` 禁止试运行迁态 |
| `P1-05`（加密） | `/flatten` 并发暂停、双类委托枚举与复核归零 | `bot/crypto_runner.py` | 通过 | 收到 `/flatten` 即刻置 `paused=1`；查仓/挂单失败报 `FLATTEN_UNKNOWN`；逐单撤增险单并复核净仓/挂单/意图，未归零列为待处理 |
| `P1-08` | 合约账户与持仓接口响应严格校验 | `bot/exchange/binance_futures.py` | 通过 | `get_account_snapshot` 与 `get_exchange_positions` 对缺字段、非法数值、重复仓位或布尔冒充直接抛错 fail-closed |
| `P1-12` | 加密权限校验、凭据物理隔离与联合保证金严格布尔 | `bot/crypto_runner.py`、`bot/exchange/binance_futures.py` | 通过 | 仅读取 `BINANCE_CRYPTO_API_KEY`/`SECRET`；权限不明冻结增险；`multiAssetsMargin` 严格校验 JSON `bool` 且生息抵押不可用时标记降级 |

---

## 二、 既有加密单测夹具对齐说明

在 R1 初次全量回归中，4 项既有加密单测因旧模拟夹具未覆盖本次新增安全门禁而失败（经 Neon High 逐项核实确认为夹具未同步，生产代码零缺陷）：

| 旧单测用例 | 失败原因（安全门禁命中） | 对齐方式 |
| --- | --- | --- |
| `test_e7_crypto_semi_auto_approve_and_reject_callbacks` | `FakeCryptoBroker` 缺 `permissions_verified`、`get_exchange_positions`、`get_open_orders`、`get_capital_flows`/`get_funding_income` 与 `order_status` | 补齐模拟接口与 `order_status="FILLED"` |
| `test_c1_c2_c3_c4_crypto_close_before_cancel_tristate_query_emergency_orphan_and_partial_trail` | `C-1` 未返回 `positionRisk` 归零；`C-2` 按 `P0-02` 应返回 `OPEN_UNKNOWN_BLIND`；`C-4` `PartialCryptoBroker` 未维护可变实仓与完整保护单字段 | 补齐 `positionRisk` 归零与 `cancel_flat_orders` 观测、对齐 `C-2` `OPEN_UNKNOWN_BLIND`、升级 `PartialCryptoBroker` 实仓状态与完整保护单字段 |
| `test_c7_c8_c9_stop_retry_reuses_cid_security_violation_and_60s_confirm` | `C-7` `openAlgoOrders` 模拟缺少保护字段；`C-8` 配置缺少 `venue`/`bot_id`/`account_group` | 补齐保护单完整字段与身份字段，并核验普通异常启动即自动暂停 |
| `test_entry_sl_fail_triggers_emergency_flatten` | 模拟成交缺 `status="FILLED"` 且无 `positionRisk` 归零响应 | 补全 `"status": "FILLED"` 与 `positionRisk` 状态切换，并核验最后下单为市价减仓且最后请求为归零复查 |

---

## 三、 实测验收结论

| 验证项 | 执行命令 | 实测结果 | 结论 |
| --- | --- | --- | --- |
| 批次 2 定向回归 | `bot\.venv\Scripts\python.exe -m pytest bot/tests/test_audit_p0_p3_remediation.py bot/tests/test_audit_round2_batch2.py bot/tests/test_audit_round2_batch3.py bot/tests/test_order_safety.py bot/tests/test_pre_live_batch2_crypto.py bot/tests/test_simple_earn_auto_sweep.py -v` | `189 passed in 78.25s (0:01:18)` | 通过 |
| 全量单测回归 | `bot\.venv\Scripts\python.exe -m pytest bot/tests -v` | `360 passed in 188.77s (0:03:08)` | 通过 |
| 生产代码缺陷数 | Neon High 人工逐行审查全部 Diff | `0` 个缺陷 | 签发通过 |

- **签发结论**：批次 2（加密主线 `SOP_Crypto_v7`）通过 R1 独立审计，允许本地提交并进入联合终审签发与 Simple Earn R5 冻结回放复核。
