# 双线写接口加固 · 第 1 轮交接单

任务 `20261217_write_api_hardening`，日期 2026-12-17。分支 `feat/write-api-hardening-20261217`，开始时工作区干净，当前提交 `8aa424a` 为规格书提交，父提交 `1f46a34`。

**第 1 轮尚未通过全量验收。** 专项 89 项全部通过。全套 459 项中 458 项通过，唯一失败是既有平仓测试对二档前净仓的模拟与 C-P1-1 冲突。未改动清单外的测试，也未跳过、屏蔽或放宽原断言。

## 变更范围

| 文件 | 本轮变更 |
|---|---|
| `bot/exchange/binance_futures.py` | 签名请求分流、账户设置预检、意图终态确认、两档数量校验、保护单确认与清理 |
| `bot/crypto_runner.py` | 余仓精度、止盈击穿结算、旧保护单清理、看门狗逐标隔离 |
| `bot/exchange/binance_equity_spot.py` | 钱包只读请求、历史翻页与反查、夜盘能力、两档卖出、撤单确认及移损回报 |
| `bot/runner.py` | 买卖未决核销、统一退出权、收盘与熔断锁范围、QQQ 资金等待、全平先核买单 |
| `bot/core/models.py` | 在 `ContractSpec` 和 `ExecutionResult` 尾部增补三个可选字段，默认值均为 `None` |
| `bot/tests/test_futures_account_settings.py` | 更新请求顺序断言，新增 5 组匹配、差异及部分补写场景 |
| `bot/tests/test_write_api_hardening.py` | 新增双线离线回归，HTTP 用例仅替换传输层，以真实 `requests.Response` 经过签名请求处理 |
| `docs/dev_loop/20261217_write_api_hardening/02_HANDOFF.md` | 记录本轮实现、测试结果与待核对事项 |

未变更策略、止损或止盈公式、仓位风险系数、观察池、配置、密钥、生产脚本、备份与规格书列出的禁改文件。未推送、未部署、未调用实盘或测试网真实下单脚本。

## 逐项核对

| 规格编号 | 实现和验证要点 |
|---|---|
| C-P0-1 | 传递 HTTP 状态，4xx 业务拒绝再查一次原客户编号。仅在明确查无此单时返回拒单并清意图。验证 -2019、-2022、-4164、查到订单、状态未知、限频、502 和超时。部分开仓保留成交保护与拒单原因。 |
| C-P1-1 | 次档开仓按取整后数量和价格核最小名义金额。平仓次档按同向实仓缩量或停发。新增用例验证剩余 0、0.2、0.3 三种结果，成交只记本次实际数量。既有用例有一项冲突，详见下文。 |
| C-P1-2 | 保证金模式和杠杆分别预检，跳过一致项，查询失败保留原写入逻辑。联合保证金与原放行错误码沿用。 |
| C-P1-3 | 标记价优先，查询失败回退最新价。-2021 立即停止保护单重试。移损按净仓区分归零、反向和同向，V6 无在途意图才保护性平仓并按止盈结算。余仓保护不递归发单。 |
| C-P1-4 | 逐标隔离成交查询、撤单与核销，成功后再清缺仓计数。注入异常验证其他槽位和 40% 熔断仍执行。 |
| C-P2-1 | 复查保护单编号及属性后，仅清理同标、同方向、同类型的冗余只减仓 Algo 单。失败保留新保护并记录警告。 |
| C-P2-2、C-P3-4 | 余仓用十进制相减，保护单按步长取整并统一校验，兼容显式空值。 |
| C-P2-3 | 确认回报按 0、0.25、0.5 秒退避，Algo 止盈默认最多两次提交，复用客户编号且先查重。 |
| C-P2-4 | 读请求遇 5xx 先退避，写请求不盲重发。-1021 校时后沿用原超时及响应处理。实测 JSON、HTML、限频和超时。 |
| C-P3-2、C-P3-3 | 紧急自救归零后清残单，失败保留归零结果。无意图账本也清理普通及 Algo 两类挂单。 |
| U-P0-1 | 行情异常与确定拒单不写未决。发送未知保存客户编号，撤单未确认保留订单号。按活动单及历史单核销晚到卖出。 |
| U-P0-2 | HTTP 200 业务状态 F 按 400 处理并释放买单预留。空订单号按客户编号反查，终态增量只记一次。 |
| U-P0-3 | 收盘移损网络调用移出全局锁，逐标取得退出权并在结束时释放。透传订单号、客户编号、状态、未决量与末档成交。 |
| U-P1-1 | 核心仓、引擎 C、全平、晚到核心仓与卫星仓、客户端守护统一登记未决卖出。验证释放退出权后未决记录继续拦截重卖。 |
| U-P1-2 | 买卖撤单后保留已见成交和有效均价。未决卖单仅登记末档已入账量，验证两档累计与核销合计。 |
| U-P1-3 | 二档重查正盘时段。正盘市价兜底轮询 10 秒，非终态不追单，跨收盘切换 24H 限价。首档无均价时按限价加权。 |
| U-P1-4 | QQQ 卖出后按实际成交金额等待可用现金达到原余额加成交金额的 90%，最多追加 4 次，每次 0.5 秒。 |
| U-P1-5 | 全平先暂停并核销在途买入，再读取持仓，验证历史成交不会在全平后重复建仓。 |
| U-P2-1 | 订单号与客户编号共用历史翻页。按服务器偏移计算时间，回看至少 30 分钟并随登记时间扩展。 |
| U-P2-2 | 批量撤单后共用约 2 秒的轮询窗口确认终态。 |
| U-P2-3 | 卖单核销取缓存精度，终态清锁时处理低于最小下单量或名义金额的残尘。 |
| U-P2-4 | 解析 `fractionableEh`、`overnightSupported`，夜盘禁卖或仅卖整数股，不足一股告警。 |
| U-P2-5 | 在 Simple Earn 申购和赎回处增加子账号 FUND 权限警示，保留原申赎规则。 |
| U-P3 | 两个钱包只读 POST 可重试，真实下单 POST 502 只发一次。计入冻结数量，深熊允许 SELL_ONLY 清零，熔断收紧移出全局锁，实例内协议签署增加冷却。 |

## 本地验收

工作目录为 `D:\WORKING\SOP_Trading_Workspace`。终端沙箱初始化失败，改用本地 Node 进程调用同一工作区的虚拟环境 Python 3.12.10 与 pytest 9.2.0。以下为实际命令、进程退出码和原始输出节选。

### 专项验收（退出码 0）

```powershell
bot\.venv\Scripts\python.exe -m pytest bot/tests/test_write_api_hardening.py bot/tests/test_futures_account_settings.py -v
```

```text
collecting ... collected 89 items
======================== 89 passed, 1 warning in 8.63s ========================
```

### 全量验收（退出码 1）

```powershell
bot\.venv\Scripts\python.exe -m pytest bot/tests -v
```

```text
collecting ... collected 459 items
FAILED bot/tests/test_pre_live_batch2_crypto.py::test_terminal_partial_only_retries_delta[False]
============ 1 failed, 458 passed, 2 warnings in 127.20s (0:02:07) ============
```

专项包括新增回归 69 项和账户设置 20 项。全套中的 `test_simple_earn_auto_sweep.py` 42 项均通过。两次运行出现的 `PytestCacheWarning` 源于 `.pytest_cache` 写入权限不足，全量失败原因是断言。以下为警告原文。

```text
D:\WORKING\SOP_Trading_Workspace\bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:487: PytestCacheWarning: could not create cache path D:\WORKING\SOP_Trading_Workspace\.pytest_cache\v\cache\nodeids: [WinError 5] 拒绝访问。: 'D:\\WORKING\\SOP_Trading_Workspace\\.pytest_cache\\v\\cache'
D:\WORKING\SOP_Trading_Workspace\bot\.venv\Lib\site-packages\_pytest\cacheprovider.py:439: PytestCacheWarning: could not create cache path D:\WORKING\SOP_Trading_Workspace\.pytest_cache\v\cache\lastfailed: [WinError 5] 拒绝访问。: 'D:\\WORKING\\SOP_Trading_Workspace\\.pytest_cache\\v\\cache'
```

### 唯一未通过的断言

`bot/tests/test_pre_live_batch2_crypto.py` 第 194 行的模拟在每次查仓时都返回 `(0, 0)`。首档到期、实际成交 0.7 后，C-P1-1 要求查到零仓时跳过市价二档、清理残单并返回实际成交 0.7。该用例第 198 至 200 行同时要求总成交为 1 且再发 0.3。实际失败摘录如下。

```text
>       assert res.success and res.filled_qty == 1 and not db.crypto_intents()
E       AssertionError: assert (True and 0.7 == 1)
```

该测试文件未列入本轮改动清单。已请求确认能否只更新其平仓分支的仓位模拟，原断言全部保留。建议首档后返回 `(0.3, 100)`，次档成交及撤单复核均返回 `(0, 0)`。新增的 `test_close_rechecks_before_market_leg` 已分别验证净仓归零、残仓缩小和正常补平。独立运行 `bot\.venv\Scripts\python.exe -B -c` 的离线适配器验证，用上述三次净仓读数和模拟委托，断言两次客户编号不同，输出为 `True 1.0 ['1', '0.3'] 3`。此验证不计入 pytest 通过数。

### 过程与边界检查

- 首次专项运行第一版新增测试时有两项模拟数据缺陷，分别为缺少历史订单离线替身、行情备注误用列表。已修正并复测。旧适配器休市异常曾误入未决卖单，已收窄异常判定，熔断重试用例复测通过。
- `git diff --check` 退出码 0，无输出。`git diff --name-only` 与 `git status --short --untracked-files=all` 合并检查已跟踪和新增文件，范围见上表。

## 遗留假设与核对边界

- 所有验证均在本地完成。新增测试使用临时 SQLite、离线行情和 HTTP 替身，未核验真实账户的时延、限频或交易所可用性。
- 历史查询沿用 `page`、`size` 与 `rows` 或 `data` 的响应约定，每页 100 条，最多 100 页，遇重复页停止。客户编号和订单号都缺失的历史未决记录仍需人工核对，不能只凭未查到就放行。
- 夜盘能力字段未返回时沿用既有行为。协议签署冷却按实例 60 秒。合约净仓已确认归零但本次订单成交少于本地数量时，剩余归因交给看门狗按真实成交核销。

---

# 第 2 轮定向返工交接（2026-12-17）

依据 `03_AUDIT_R1.md`，在 `feat/write-api-hardening-20261217` 的 `167142a` 上返工。开始时工作区干净。上文保留第 1 轮原始记录，本轮验收结论见下。

**本轮结论**　审计未列出 P0。1 项 P1 和 7 项采纳的 P2 均已销项。专项 224 项、全量 474 项全部通过，两条验收命令退出码均为 0。第 1 轮的平仓模拟冲突已按本次审计授权解决。

## 逐项销项与回归证据

| 编号 | 修复或验证结果 | 回归用例 |
|---|---|---|
| R1-P1-1 | 只改平仓分支的净仓模拟，依次返回 `(0.3, 100)`、`(0, 0)`、`(0, 0)`。开仓分支保持原行为。对照基线逐字核对原第 198 至 200 行，三条断言均未改动。两个分支均通过。 | `test_terminal_partial_only_retries_delta` |
| R1-P2-1 | 夜盘仅支持整数股时先核对可卖股数。2.5 股卖出 2 股后不再查第二次盘口，保留 `EQUITY_CLOSE_EXTENDED` 和 `FILLED`。首档不足一股仍明确拒绝。 | `test_extended_capabilities` |
| R1-P2-2 | 全平记录孤儿仓的参考买一价。终态确认后，仅对无本地仓位、引擎为 `?` 且成交价有效的未决卖单补记未入账增量。按标的和订单号去重，记账后清锁。已验证发送未知、先成交 4 股再补记 6 股、清锁失败重试和无效价格继续拦截。 | `test_flatten_orphan_reconciles_only_new_fills`、`test_orphan_fill_retry_after_unlock_failure_does_not_duplicate`、`test_missing_position_keeps_unverified_sell_locked` |
| R1-P2-3 | 看门狗在释放外层 `_op_lock` 后调用试运行二次锁存。实测 QQQ 清仓和卫星查价时均未持有全局锁，原暂停状态写入、清仓和收紧止损均生效。 | `test_watchdog_probation_relatch_sells_and_prices_outside_global_lock` |
| R1-P2-4 | 历史单反查前统一连字符和点号。池外 `BRK-BUSDT`、`BRK-BUSDC` 可匹配 `BRK.B`，拒绝 `BRK.A`。 | `test_history_matches_delisted_hyphenated_symbol` |
| R1-P2-5 | 补测本单成交 0.7 且到期、成交 0 且拒单的两种归零情况。结算时不暂停、不提前写成交或扣仓，随后由看门狗按汇总均价一次核销。原结算代码通过测试。 | `test_settle_flat_waits_for_watchdog_aggregate` |
| R1-P2-6 | 回归实测发现 `_protect` 在确认归零前已触发暂停。调整补损路径，收到 `TRAIL_ALREADY_FLAT` 时保留原暂停状态和止损记录。补损结果未知时仍暂停。4H 移损路径原逻辑通过测试。 | `test_trail_already_flat_preserves_stop_and_pause_state`、`test_protect_keeps_existing_pause_and_halts_on_unconfirmed_stop` |
| R1-P2-7 | 模拟 `positionRisk` 预检超时，断言只预检一次，随后依次写入保证金模式和杠杆。原适配器回退逻辑通过测试。 | `test_position_risk_timeout_falls_back_to_both_writes` |

## 本轮文件清单

- `bot/exchange/binance_equity_spot.py` 处理夜盘整数股成交后的碎股余量。
- `bot/runner.py` 修复孤儿仓未决核销、试运行锁存的锁范围及历史代码匹配。
- `bot/crypto_runner.py` 修复确认已归零时的误暂停。
- `bot/tests/test_pre_live_batch2_crypto.py` 仅更新审计授权的平仓仓位模拟。
- `bot/tests/test_futures_account_settings.py` 补充预检超时回退测试。
- `bot/tests/test_write_api_hardening.py` 增补和加强对应回归覆盖。
- `docs/dev_loop/20261217_write_api_hardening/02_HANDOFF.md` 追加本轮交接记录。

## 实测记录

工作目录为 `D:\WORKING\SOP_Trading_Workspace`。终端沙箱初始化失败，改由本地 Node 子进程运行工作区虚拟环境中的 Python 3.12.10 和 pytest 9.2.0。定向验证时项目根目录的 pytest 缓存不可写。正式验收仅将 pytest 缓存目录指向本机临时目录，未过滤或跳过测试。

先修正获授权的旧用例模拟并补测试。生产代码修复前，定向选取的 19 项中有 7 项失败，覆盖 R1-P2-1 至 R1-P2-4 和 R1-P2-6。修复后同组 19 项全部通过。再补清锁重试去重和暂停状态保护两项用例后，执行以下两条验收命令。输出为实际运行摘要。

### 专项验收（退出码 0）

```powershell
bot\.venv\Scripts\python.exe -m pytest bot/tests/test_write_api_hardening.py bot/tests/test_futures_account_settings.py bot/tests/test_pre_live_batch2_crypto.py -v
```

```text
collecting ... collected 224 items
============================ 224 passed in 28.85s =============================
```

### 全量验收（退出码 0）

```powershell
bot\.venv\Scripts\python.exe -m pytest bot/tests -v
```

```text
collecting ... collected 474 items
======================= 474 passed in 131.02s (0:02:11) =======================
```

专项分布为 `test_write_api_hardening.py` 83 项、`test_futures_account_settings.py` 21 项、`test_pre_live_batch2_crypto.py` 120 项。全量包含 `test_simple_earn_auto_sweep.py` 42 项，均通过。

## 范围与遗留事项

- `git diff --check` 退出码 0，无输出。`git status --short --branch` 与 `git diff --name-only` 对照确认仅涉及上列 7 个文件。未修改策略信号、止损公式、风险系数、配置、密钥及其他禁改文件。未推送或部署，未触发真实下单。
- R1-P3-1 至 R1-P3-5 按审计单留档。本轮未改动其涉及的历史时间参数、空成交字段回退、开盘熔断状态复核、Algo 响应兼容及未决记录异常处理。
- 测试使用本地替身及临时 SQLite。孤儿仓核销以交易所订单号和终态累计成交量为准，旧记录缺失参考价时使用终态成交价。核销只移除对应的未决卖单，不解除全平触发的账户暂停。
