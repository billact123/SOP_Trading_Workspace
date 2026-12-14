# 实盘前整改批次 2（加密主线 `SOP_Crypto_v7`）开发规范 (`01_SPEC.md`)

- **任务编号**：`20261215_pre_live_batch2_crypto`
- **目标分支**：`feat/pre-live-batch1-2-hardening`（基于批次 1 本地提交 `438b8b7`）
- **责任分工**：Neon High（立项/审计/签发） + Codex（终端实现/自测/交接）

---

## 一、 整改范围与逐项验收标准

本批次仅针对加密主线（`bot/crypto_runner.py`、`bot/exchange/binance_futures.py` 及必要时共享存储层 `bot/storage/state_db.py` 加密相关状态表/字段），关闭实盘前体检剩余 10 项加密主线阻塞项：

| 编号 | 缺陷摘要 | 必达实现要求 |
| --- | --- | --- |
| `P0-02` | 加密下单意图先落库与未知终态阻断 | 开仓/平仓发单前必须先在 DB 持久化待定意图（含唯一 `clientOrderId` / `clientAlgoId`）；遇 `Timeout` / `5xx` / 网络异常保留未知意图、暂停自动新开仓并阻断后续同批候选，等待对账或人工确认后才可解除，严禁盲目重发双倍仓位。 |
| `P0-03` | 止损/止盈（Algo Order）保护单闭环与防裸奔 | 开仓成交后若挂止损/止盈保护单失败或状态未知，必须先查询现存普通单与 Algo 委托单核实；确认缺失时使用确定性 `clientAlgoId` 重试，仍失败则立即触发紧急平仓或 `/pause` + 强告警，严禁持仓裸奔。 |
| `P0-04` | 平仓与看门狗核销原子化（防幽灵仓/防漏单） | `close_position_protective` / 追踪止损 / `1.15R` 止盈平仓返回失败或 `UNKNOWN` 时，严禁提前标记 DB 持仓已平；看门狗（`watchdog`）发现孤儿仓或缺失保护单时必须先复核交易所真实持仓与委托再补单或紧急平仓，并防同一 `4H` K 线重复开仓。 |
| `P0-05`（加密） | 配置与运行模式 fail-closed（禁回退示例配置） | `bot/crypto_runner.py` 启动与构建引擎前必须严格校验：`mode in {"paper", "semi_auto", "live"}`、`venue == "futures"`、非空 `bot_id` 与 `account_group`；**显式配置路径缺失或解析失败时直接抛错退出，严禁静默回退到 `bot/config/crypto_settings.example.yaml`**。 |
| `P1-01` | 加密部分成交与仓位数量对账 | 买/卖部分成交按实际 `filled_qty` 精确记账；与交易所实持仓核对增量，确保部分成交剩余未平仓位继续受止损保护且不丢单、不重复建仓。 |
| `P1-02` | 止盈/移损/撤单幂等性与残余委托清理 | 追踪止损上移、`1.15R` 止盈或平仓时先核实并清理旧保护单（含 Algo Order），确保不出现双倍反向平仓单或平仓后遗留幽灵委托。 |
| `P1-03` | 开仓前对账门禁（保留减仓通道） | 开新仓前若 `get_account_snapshot()` / `get_exchange_positions()` 异常、`equity <= 0`、触发熔断或存在孤儿仓/未决买卖意图，必须阻断全部新开仓，但**保留已有持仓的止损/止盈/减仓通道**。 |
| `P1-04` | `/flatten` 全平安全流 | `/flatten` 执行时若持仓或委托查询失败，先 `/pause` 并告警，禁止盲目先撤保护单；撤单后二次复查挂单与实持仓，遇 `UNKNOWN` 平仓结果持久化待核，不误报已全平。 |
| `P1-05`（加密） | 未知状态买单精确撤单 | 未知状态开仓单超时处理时，仅按匹配的 `clientOrderId` 精确撤单，严禁调用全市场 `cancel_all_orders` 误撤其他持仓的止损/止盈单。 |
| `P1-08` & `P1-12` | 未知平仓跨重启恢复 + `multiAssetsMargin` 与快照严格校验 | 未知状态平仓单支持跨重启恢复与增量一次结算；`BinanceFuturesBroker.get_account_snapshot()` 与 `ensure_account_settings()` 对非有限/缺失/负净值及 `live` 模式下 `multiAssetsMargin` 状态校验失败时必须 fail-closed 报错，严禁静默吞错或假通过。 |

---

## 二、 非目标与禁改红线

1. **严禁修改**美股主线文件（`bot/runner.py`、`bot/exchange/binance_equity_spot.py`、`bot/core/capital_ledger.py`、`bot/tests/test_pre_live_batch1_us.py`）与冻结基线目录（`专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/`）。
2. **严禁修改**策略信号、止损/止盈倍数、仓位乘数、`bot/config/universe_34.yaml`、`bot/config/settings.example.yaml`、`bot/config/crypto_settings.example.yaml`、`pine/`、`backups/`、`.agents/`、`.env*`。
3. **严禁执行** `git push`、远程 VPS 部署或触发任何真实下单脚本。
4. 新增单测统一放在 `bot/tests/test_pre_live_batch2_crypto.py`。
5. 面向人的交接文档 `docs/dev_loop/20261215_pre_live_batch2_crypto/02_HANDOFF.md` 及 Markdown 表格必须使用中文（标的代码、代码标识符与原始文件名除外）。

---

## 三、 本地自测要求

完工前必须在本地执行并如实记录结果：
1. `bot\.venv\Scripts\python.exe -m pytest bot/tests/test_pre_live_batch2_crypto.py -v`
2. `bot\.venv\Scripts\python.exe -m pytest bot/tests -v`
3. 更新 `docs/dev_loop/20261215_pre_live_batch2_crypto/02_HANDOFF.md`（改动文件清单、实测命令与真实输出、遗留假设）。
