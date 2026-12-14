# 实盘前整改批次 2（加密主线 `SOP_Crypto_v7`）开发规范 (`01_SPEC.md`)

- **任务编号**：`20261215_pre_live_batch2_crypto`
- **目标分支**：`feat/pre-live-batch1-2-hardening`（基于批次 1 本地提交 `438b8b7`）
- **责任分工**：Neon High（立项/审计/签发） + Codex（终端实现/自测/交接）

---

## 一、 整改范围与逐项验收标准

本批次仅针对加密主线（`bot/crypto_runner.py`、`bot/exchange/binance_futures.py` 及必要时共享存储层/账本 `bot/storage/state_db.py`、`bot/core/capital_ledger.py`），关闭实盘前体检剩余 11 项加密主线阻塞项：

| 编号 | 缺陷摘要与涉及源码 | 必达实现要求 |
| --- | --- | --- |
| `P0-02` | 加密非终态二次下单（`bot/exchange/binance_futures.py:1035-1123`、`bot/crypto_runner.py:1063-1092`、`bot/storage/state_db.py`） | 每档发单前先落库待定买/卖意图（含唯一 `clientOrderId`）；仅确认首档确定终态（如 `CANCELED/EXPIRED/FILLED`）且未足量时才按累计成交差额追发二档，严禁首单 `NEW`/部分成交仍在途时盲发二档；查单未知/超时时保留持久待查意图、冻结同批余下候选并按真实净仓补保护，重启后对账不重发。 |
| `P0-03` | 加密紧急自救与普通全平缺少真实归零证明（`bot/exchange/binance_futures.py:989-1013, 1124-1147, 1265-1318`、`bot/crypto_runner.py:853-878, 1072-1089`） | `_emergency_market_flatten` 必须校验终态、实际成交量与带方向剩余实仓（例如市价自救返回 `EXPIRED` 且成交 0 必须判失败）；普通平仓撤普通单和 Algo 保护单前必须复查交易所真实带方向持仓确已归零；未清零立即登记剩余实仓、补挂止损、暂停并红警，未知先查后处理。 |
| `P0-04` | 加密保护单仅按类型认领与漏检等量反向仓（`bot/crypto_runner.py:616-763`、`bot/exchange/binance_futures.py:744-757, 1197-1207`） | 认领止损/止盈保护单必须同时核验方向（与持仓相反）、数量、只减仓（`reduceOnly`）、触发价/限价、状态，不把任意 `LIMIT` 当 V6 止盈；对账必须校验持仓方向（本地多 10 实仓空 10 必须检出不一致）；孤儿/缺损补单后刷新本轮挂单视图防同轮重复补单；补损返回击穿平仓动作时走统一结算流程；保护不足先停新风险并告警。 |
| `P0-05`（加密） | 加密模式严格校验与禁回退 example 配置（`bot/crypto_runner.py:97-103, 938-951, 1793-1814`） | 在创建数据库与适配器前统一严格校验 `mode in {"paper", "semi_auto", "live"}`（精确小写无空白，拒绝 `"Paper"`、`"paper "`、`""`、`None` 等）、`venue == "futures"`、非空 `bot_id`/`account_group`；显式配置路径缺失或非法时直接报错拒启，**严禁回退加载 `bot/config/crypto_settings.example.yaml`**。 |
| `P1-01` | 加密忽略降级准入（`bot/crypto_runner.py:504-514, 809-816, 907-933, 986-1032, 1072-1092, 1252-1286`） | 开新仓（含自动 `4H` 与半自动审批执行入口 `1252-1286`）前必须确认前置巡检无错误、复用同份可信账户快照、`allow_new_risk == True`、无流水降级且可用保证金充足；执行前再次校验，任一未知/裸仓失败即止停同批余下候选，但保留存仓止损/止盈/减仓动作。 |
| `P1-02` | 加密首次降级污染纪元（`bot/crypto_runner.py:281-310, 765-783`） | 首次流水拉取失败/降级且尚未建账时，参照 `bot/runner.py:3619-3627` 跳过写入不可信快照并复用同份账户快照，避免恢复后首个可信建账误用降级样本导致 NAV/峰值失真。 |
| `P1-03` | 加密漏流水与异常页静默吞错可误熔断（`bot/exchange/binance_futures.py:499-531, 549-579`） | 严格校验资金流分页结构、字典元素、资产、时间戳与金额合法性及翻页完整性（如异常外层结构、非字典行、缺资产/零时间或坏值、满页同毫秒/达翻页上限截断）；异常时显式置 `last_flow_fetch_had_error = True` 触发安全降级，正常空页不误报降级。 |
| `P1-04` | 加密 `/resume` 恢复顺序与试运行状态机（`bot/crypto_runner.py:146-168, 315-325, 1393-1421, 1488-1492`） | 参照 `bot/runner.py` 先验证可信净值，再将解除暂停、清除熔断锁存、重锚峰值与试运行锚点在单事务中原子提交（查询/超时失败保持原状）；降级净值禁止触发二次锁存或结束试运行；只读 `/status` 严禁触发试运行状态迁移。 |
| `P1-05`（加密） | 加密 `/flatten` 误报空仓与全平安全（`bot/crypto_runner.py:1694-1717, 1133-1208`） | 发起 `/flatten` 提示即刻暂停防并发新开仓；查仓/查挂单抛错不得返回 `FLATTEN_EMPTY`（须报未知并维持暂停）；枚举普通单、Algo 单及本地未决意图；逐单验证终态并重读净仓与挂单，仅交易所仓部分平仓不得误记入 `closed`，忙/部分/未知列为待处理/失败并保留余仓保护。 |
| `P1-08` | 加密合约账户与持仓响应严格校验（`bot/exchange/binance_futures.py:428-459, 744-757`） | `get_account_snapshot()` 与 `get_exchange_positions()` 对空字典、缺核心字段、非有限数或错类型直接抛错 fail-closed，严禁静默解析成权益 `0` 或空仓；配合批次 1 已修复的共享账本非正权益熔断保护，防止接口残缺导致漏熔断或误核销。 |
| `P1-12` | 加密权限、凭据隔离与联合保证金严格布尔校验（`bot/crypto_runner.py:1798-1828`、`bot/exchange/binance_futures.py:294-313, 416-459`） | 启动权限校验异常不得静默放行新增风险（未知禁止增险，保留存仓保护）；加密凭据缺失禁止静默回退读取美股通用环境变量 `BINANCE_API_KEY`/`BINANCE_API_SECRET`（严格隔离为加密专用凭据）；`multiAssetsMargin` 查询与检查严格验证 JSON 布尔值 `True`（拒绝字符串 `"false"` 被当作真值），使用生息抵押前校验严格布尔与可用余额。 |

---

## 二、 非目标与红线

1. **严禁修改**美股主线（`bot/runner.py`、`bot/exchange/binance_equity_spot.py`、`bot/tests/test_pre_live_batch1_us.py`）、冻结基线目录 `专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/`、`bot/config/universe_34.yaml`、`bot/config/settings.example.yaml`、`bot/config/crypto_settings.example.yaml`、`pine/`、`backups/`、`.agents/`、`.env*`。
2. 如确需扩展 `bot/storage/state_db.py` 或 `bot/core/capital_ledger.py`，必须保持对批次 1 与 Simple Earn R5 冻结回放 100% 向后兼容。
3. **严禁执行** `git push`、远程 VPS 部署或触发任何真实下单脚本。
4. 新增单测统一放在 `bot/tests/test_pre_live_batch2_crypto.py`。
5. 面向人的交接文档 `docs/dev_loop/20261215_pre_live_batch2_crypto/02_HANDOFF.md` 及 Markdown 表格必须使用中文（标的代码、代码标识符与原始文件名除外）。

---

## 三、 本地自测要求

完工前必须在本地执行并如实记录结果：
1. `bot\.venv\Scripts\python.exe -m pytest bot/tests/test_pre_live_batch2_crypto.py -v`
2. `bot\.venv\Scripts\python.exe -m pytest bot/tests -v`
3. 更新 `docs/dev_loop/20261215_pre_live_batch2_crypto/02_HANDOFF.md`（改动文件清单、实测命令与真实输出、遗留假设）。
