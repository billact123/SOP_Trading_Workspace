# 实盘前整改批次 1（美股主线与共享账本）R1 独立审计与审签单

- **任务编号**：`20261215_pre_live_batch1_us`
- **审计角色**：Neon High（架构立项 / 洁净室独立审计 / 审签）
- **开发角色**：Codex（`session_id=01a2754f-9722-7bd0-8a30-46b3fc757821`，`exit_code=0`，耗时 `889.33s`）
- **基线提交**：`c55692b`（分支 `feat/pre-live-batch1-2-hardening`）

---

## 一、 逐项代码审查结论（生产代码 0 缺陷）

| 缺陷编号 | 整改目标 | 修改文件 | 审查结论 | 核验要点 |
| --- | --- | --- | --- | --- |
| `P0-01` | 买单先落库待定意图、再发单，未知终态禁发后续买单并自动触发对账/暂停 | `bot/storage/state_db.py`、`bot/runner.py`、`bot/exchange/binance_equity_spot.py` | 通过 | `newClientOrderId` 先持久化、`Timeout/5xx` 保留意图、Simple Earn 一档未终态仅释放当档预留 |
| `P0-05`（美股） | 非法 `mode`/`venue` 及空 `bot_id`/`account_group` 在开库前 fail-closed 报错 | `bot/runner.py` | 通过 | 严格校验 `mode in {"paper","semi_auto","live"}` 与 `venue in {"equity_spot","futures"}`，拒绝静默降级 |
| `P1-05`（美股） | 未知状态买单超时后仅撤销匹配的未知买单，不误撤止损单 | `bot/runner.py` | 通过 | 基于 `clientOrderId` 精确匹配并在异常分支保持 fail-closed |
| `P1-06` | 部分成交买单仅按未记账增量建仓，同数量独立新单不被误跳过 | `bot/runner.py`、`bot/storage/state_db.py` | 通过 | 与交易所实持仓差额核算，二档累计成交排除首档已记账部分 |
| `P1-07` | `/flatten` 遇持仓查询异常先暂停并告警，取消挂单后二次复查未决买单 | `bot/runner.py` | 通过 | 阻断先撤保护单再因查询失败放空裸奔 |
| `P1-08` | 未知状态卖单跨重启持久化恢复，按增量一次结算不盲目重发 | `bot/runner.py`、`bot/storage/state_db.py`、`bot/exchange/binance_equity_spot.py` | 通过 | 终态卖单增量回滚与重试收敛 |
| `P1-13` | 开盘前对账异常/孤儿仓/挂起买卖单阻断新买单，但保留风控平仓通道 | `bot/runner.py` | 通过 | `orphans`、快照错误、挂起买卖意图均阻断 `run_market_open` 新建仓 |
| `P1-14` | 净值 `<= 0` 或熔断/回撤异常阻断新开风险，同步清除伪休眠标记防掩盖持仓亏损 | `bot/core/capital_ledger.py`、`bot/runner.py` | 通过 | 持仓未平期间禁止 `dormant_flag` 掩盖回撤 |
| `P2-07` | 守护进程补跑（catch-up）排队后置至门禁检查通过后，避免无条件绕过 | `bot/runner.py` | 通过 | 门禁未过不排入补跑队列 |

---

## 二、 单测夹具对齐说明

在全量回归期间，唯一失败用例为既有测试 `bot/tests/test_audit_round3_remediation.py::test_r3_p1_5_and_6_cold_start_macro_guard_and_core_cash_freeing_clamp`（第 346 行）。经核对，原测试夹具 `_CoreCashBroker.get_exchange_positions()` 在测试调用 `db.mark_position_closed("QQQUSDT")` 后仍硬编码返回 `QQQUSDT` 持仓，触发了本次新增的 `P1-13` 孤儿仓阻断门禁，属既有测试夹具未同步模拟真实交易所平仓状态，非生产代码缺陷。已修正 `_CoreCashBroker.get_exchange_positions()` 按 `18.0 - self.core_sold_qty` 返回残余持仓，并在 `db.mark_position_closed("QQQUSDT")` 后同步设置 `brk.core_sold_qty = 18.0`。

---

## 三、 实测验收结论

| 验证项 | 执行命令 | 实测结果 | 结论 |
| --- | --- | --- | --- |
| 批次 1 定向回归 | `bot\.venv\Scripts\python.exe -m pytest bot/tests/test_audit_round3_remediation.py bot/tests/test_pre_live_batch1_us.py -v` | `60 passed in 31.44s` | 通过 |
| 全量单测回归 | `bot\.venv\Scripts\python.exe -m pytest bot/tests -v` | `241 passed in 161.02s (0:02:41)` | 通过 |
| 生产代码缺陷数 | 人工逐行审查全部 Diff | `0` 个缺陷 | 签发通过 |

- **签发结论**：批次 1（美股主线与共享账本）通过 R1 独立审计，允许本地提交并继续推进 Simple Earn R5 冻结回放复核与批次 2（加密主线）。
