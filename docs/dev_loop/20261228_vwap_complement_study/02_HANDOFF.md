# P1 第 1 轮交接单

2026-12-28，分支 `feat/vwap-complement-study`，开工时 `HEAD = 8426450`。按冻结版 `01_SPEC.md` 第 5.2 节仅交付第一阶段。新增单测 29 项、独立历史回归 393 项均通过。下文的截断检查只覆盖指标，不代表账户、资金费或门禁已通过认证。

## 本轮新增文件

| 文件 | 内容 |
| --- | --- |
| `backtest/vwap_complement_indicators.py` | 日历与波段锚定、成交量加权均值和总体标准差、同锚偏离带交叉、滚动 POC、三项单标的特征及美股双池广度 |
| `backtest/test_vwap_complement.py` | 数值对照、极值并列与外包柱、零量、跨锚、分箱边界、状态冻结、换池及截断一致性 |
| `docs/dev_loop/20261228_vwap_complement_study/02_HANDOFF.md` | 本轮交付、验证记录与口径假设 |

未修改既有文件。未实施回放引擎、资金费结算、参数网格、统计归因、门禁或认证脚本。未执行推送、打标签、远程部署或交易操作。

## 实测命令与输出

工作目录为 `D:\WORKING\wt_vwap_complement`，解释器为主仓 Python 3.12.10。以下两条命令分开执行，退出码均为 0，保留 pytest 原始汇总行。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v
```

```text
============================= 29 passed in 0.36s ==============================
```

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
```

```text
======================= 393 passed in 337.31s (0:05:37) =======================
```

历史套件在本轮编码期间独立执行。新单测迭代中两次失败均来自测试本身。第一次为 `1 failed, 20 passed`，数值比较器无法处理 NR7 预热的 `None`，已改为布尔及空值序列直接比较。第二次为 `1 failed, 26 passed`，测试样本从 402 格下行至 399 格已触发三格反转，已将待确立样本前高改为 401 格。修正后 27 项通过，再增加两项边界测试得到上面的最终结果。

### 本地真实行情补充核验

下列命令按原始柱重算最后 37 柱之前的单标的指标，另从本地 CSV 重新加载截至 2023-12-29 的美股数据，逐日比较 PIT 与 Q4 广度，并检查最后一个成交日的两个滞后口径。断言均为直接相等，退出码为 0。

```powershell
@'
from backtest import vwap_complement_indicators as v
cr = v.d.cr
def check(market, sym, rows, period):
    full = v.Indicators(market, sym, rows)
    cut = v.Indicators(market, sym, rows[:-37])
    for key in (period, 'SWING'):
        assert cut.anchors(key) == full.anchors(key)[:-37]
    assert cut.poc()[39:] == full.poc()[39:-37]
    assert cut.narrow.nr7 == full.narrow.nr7[:-37]
    assert cut.money.sm_diff[14:] == full.money.sm_diff[14:-37]
    assert cut.liquidity.z_vol[88:] == full.liquidity.z_vol[88:-37]
    print(sym, len(rows), len(cut.bars), 'OK')
data = cr.load_all_clean_us_data(max_date_inclusive='2026-12-07')
check('US', 'AMDUSDT', data['AMDUSDT'].bars, 'QUARTER')
check('CR', 'BTCUSDT', cr.load_crypto_4h_csv(cr.DATA_CRYPTO_4H / 'crypto_BTCUSDT_4h.csv'), 'WEEK')
full = v.Breadth(data)
cut = v.Breadth(cr.load_all_clean_us_data(max_date_inclusive='2023-12-29'))
for pool in ('PIT_TOP30_27Y', 'Q4_NEW34'):
    days = cut.history(pool)
    assert days == full.history(pool)[:len(days)]
    assert cut.at_entry(days[-1].date, pool) == full.at_entry(days[-1].date, pool)
    print(pool, len(days), days[-1].date, days[-1].valid_count, 'OK')
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -
```

```text
AMDUSDT 7025 6988 OK
BTCUSDT 12973 12936 OK
PIT_TOP30_27Y 6244 2023-12-29 30 OK
Q4_NEW34 6244 2023-12-29 28 OK
```

### 边界检查

开工时已有未跟踪文件 `codex_design_review_session.json`，本轮未修改、删除或暂存。基线至当前提交的两个设计文件亦为开工前已有。以下列出交接单写入后的检查结果。

```text
PS> git status --short --untracked-files=all
?? backtest/test_vwap_complement.py
?? backtest/vwap_complement_indicators.py
?? docs/dev_loop/20261228_vwap_complement_study/02_HANDOFF.md
?? docs/dev_loop/20261228_vwap_complement_study/codex_design_review_session.json
exit=0
PS> git diff --check
exit=0
PS> git diff --cached --check
exit=0
PS> git diff --name-status origin/feat/rt19-sfp-complement
A	docs/dev_loop/20261228_vwap_complement_study/01_DESIGN_REVIEW.md
A	docs/dev_loop/20261228_vwap_complement_study/01_SPEC.md
exit=0
PS> git diff --name-status origin/feat/rt19-sfp-complement HEAD
A	docs/dev_loop/20261228_vwap_complement_study/01_DESIGN_REVIEW.md
A	docs/dev_loop/20261228_vwap_complement_study/01_SPEC.md
exit=0
PS> git ls-files --others --exclude-standard
backtest/test_vwap_complement.py
backtest/vwap_complement_indicators.py
docs/dev_loop/20261228_vwap_complement_study/02_HANDOFF.md
docs/dev_loop/20261228_vwap_complement_study/codex_design_review_session.json
exit=0
```

## 接口与遗留假设

- `Indicators("US", symbol, bars)` 接受美股日线字典，`Indicators("CR", symbol, b4h)` 接受加密柱对象。加密日历取 UTC 开盘时间。每个实例绑定独立输入快照，按有效参数缓存锚点和 POC。只读特征通过 `liquidity`、`money`、`narrow` 取得。每次截断都需使用新输入和新实例。
- `band_cross` 只判断同锚、预热、离散度与收盘交叉。返回的方向不构成订单，美股纯多、标的池、空间和成交约束留给阶段 2A。
- 规格给出 `srsi` 与 `drsi` 的组合公式，未明示对应关系。本轮取 `srsi = RSI(NVI)`、`drsi = RSI(PVI)`。相邻收盘价有非正值时保留两条指数，避免无效收益比。
- `Breadth(data)` 以本次加载的只读数据为输入，按 QQQ 交易日历计算。仅当日有有效收盘且单股已确立看涨或看跌状态的股票进入分母。少于 10 股时冻结点数图和反转年龄。20 日顶背离从第 20 个交易日起判断，窗口内只取有限广度计算峰值，其余有效日可按已有条件分层。PIT 母池仍有规格披露的幸存者偏差。
- `at_entry(entry_date, pool)` 假定成交日在信号日的下一个 QQQ 交易日，返回成交前一日及前两日的广度快照，不向前查找替代值。加密侧显式返回 `skipped_reason="us_only_breadth"`。
- 第 6 节中 `backtest/run_vwap_complement_cert.py` 的生成与 `--verify` 两条命令依赖阶段 2C 交付物。本轮确认脚本尚不存在，依阶段边界未创建、未执行，不计入通过项。

---

## 阶段 2A 第 1 轮交接单

本轮从 `feat/vwap-complement-study` 的 `4ea0827` 开始，已核对 `03_AUDIT_P1_R1.md` 放行记录。仅实现单腿回放、隔离护栏、八个中心的数据模型与对应测试。未运行分钟线测试，未实施阶段 2B、2C 或阶段 3。

### 文件清单

| 路径 | 本轮改动 |
| --- | --- |
| `backtest/vwap_complement_engine.py` | 新增美股与加密回放、互补信号与撮合、独立重跑和一致性检查 |
| `backtest/test_vwap_complement.py` | 保留首批 29 项，新增 47 项测试，包含参数化用例 |
| `docs/dev_loop/20261228_vwap_complement_study/02_HANDOFF.md` | 追加阶段 2A 的执行记录和接口说明 |

### 最终实测

在 `D:\WORKING\wt_vwap_complement` 执行以下命令，退出码为 0。输出摘录保留实际收集数与汇总行。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v
```

```text
collecting ... collected 76 items
============================= 76 passed in 24.57s =============================
```

- `test_vwap_exact_daily_baselines` 使用本地原始行情与独立参考账户。美股按基线分别调用 `ref.run_us_a1_h1` 或 `cr.run_clean_us`，加密使用 `cr.run_clean_crypto`。两条基线各检查四条美股和两条加密单腿，共 12 项逐日日期对齐，净值最大绝对误差均严格等于 `0.0`。本轮没有执行联合窗认证。
- `test_unaffected_replay_identity_and_injected_error` 在 `Q4_NEW34` 与 `CORE6` 各重建一次账户，实测拒绝共用对象和注入的 `1e-9` 净值偏差。八个正式中心按市场分别在 `Q4_NEW34` 和 `CORE6` 实测，均有互补成交。
- 美股覆盖正股范围、信号与成交场景、跨年换池、下一交易日缺行情、原生先成交、核心归零顺序、资金不足不卖核心、现金下限及三日冷却。加密覆盖真实短柱排期、周末、跨日 ADX、四柱冷却、原生优先和名义额上限。对真实短柱保留价格和时间，构造低 ADX 与可触发的 POC、锚点和 ATR。
- 资金费测试独立按原始时间戳筛选 `(entry_ms, exit_ms]`，逐笔核对 `CORE6` 月锚及 `OOS6` 周锚的互补平仓。另用可控行情核对开盘越过止盈但盘中触损时以止损优先、资金费计至真实收盘，开盘穿损或开盘止盈计至开盘。
- 迭代中美股定向测试首次出现 `1 failed, 6 passed, 51 deselected in 0.31s`。测试将核心目标设在 95%，恰逢 5% 调仓边界导致没有预期的剩余现金。改为 94% 并断言只发生正常核心减仓，定向复跑 `7 passed, 51 deselected in 0.24s`。另加满仓拒单和核心清仓顺序测试后运行上述完整命令。

### 接口与口径

- `VWAP_CENTERS[code]` 返回冻结的 `VwapParams`。`VwapCombo(us=..., cr=...)` 仅保存并检查两侧参数类型与市场，没有组合选择逻辑。
- `us_run_vwap(data, pool, params=None, *, baseline=BASE_A1, ...)` 与 `crypto_run_vwap(bundle, params=None, *, baseline=BASE_A1, oos=False, ...)` 接受现有离线加载器的输入。显式传 `baseline=BASE` 切换对照，传 `trace=True` 保留逐柱状态和开盘审计。返回值沿用 `_dates`、`_eq`、`_journal`、`_active` 等字段。每次回放独立建立指标快照和账本。
- 美股基线保留洁净室原运算顺序，开启互补后按原生、核心调仓、互补买单的顺序执行，允许原生卖出核心融资。互补止损和止盈在信号柱冻结，入场柱计作第一根，缺行情不增加持有柱数。美股开盘复检使用含买入滑点的实际成交价。
- 两侧互补冷却均从实际成交索引开始，在下一次信号排队时检查。美股用 QQQ 交易日索引差至少 3，加密用本标的实际 4H 柱索引差至少 4。通过后仍需下一交易日或准点次柱才能成交。拒单不写冷却。样本末尾保留待撮合订单，不构造未来行情。
- `rerun_unaffected(base_leg, raw, pool, baseline=..., **options)` 从原始输入重跑，调用方应传入同一基线、时间窗口和配置。`check_unaffected(base_leg, trial_leg)` 检查账户、净值、账本、平仓记录及持仓容器的独立性，并严格检查日历、有限值与逐日零误差。校验失败抛出 `ValueError`。
- 开工前已有未跟踪文件 `codex_design_review_session.json` 和 `codex_session.json`，均在任务目录，未纳入本轮变更。未修改冻结模块、生产配置或阶段 1 指标文件，未推送、打标签或部署。

---

## 阶段 2B 第 1 轮交接单

开工提交为 `75235ef`，分支为 `feat/vwap-complement-study`。本轮依据冻结版规格第 2.5、2.6、4、5.2 节及 `03_AUDIT_P2_R1.md` 实施，仅改动以下三个文件。

| 文件 | 本轮工作 |
| --- | --- |
| `backtest/vwap_complement_engine.py` | 闭合 P2-01，新增参数矩阵、隔离缓存、联合窗账户、六门禁、跨市场组合及独立截断校验 |
| `backtest/test_vwap_complement.py` | 更新核心清仓顺序测试，增加 19 项测试，含参数化用例 |
| `docs/dev_loop/20261228_vwap_complement_study/02_HANDOFF.md` | 追加本轮执行记录、接口和假设 |

### 验收结果

工作目录为 `D:\WORKING\wt_vwap_complement`。以下命令退出码为 0，保留实际输出摘录。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v
```

```text
collecting ... collected 95 items
backtest/test_vwap_complement.py::test_verify_truncations_all_six_dates PASSED [ 81%]
backtest/test_vwap_complement.py::test_actual_paired_gates_and_independence PASSED [ 98%]
backtest/test_vwap_complement.py::test_actual_coupled_short_windows PASSED [100%]
======================= 95 passed in 109.53s (0:01:49) ========================
```

| 项目 | 实测及判定 |
| --- | --- |
| 美股四池零互补成交 | `Q4_NEW34`、`CRASHED_50`、`LEGACY_27Y`、`PIT_TOP30_27Y` 均为 0 次干预，逐日最大误差均为 `0.0` |
| 主矩阵 | 8 个中心加 232 个主邻点，共 240 个唯一点。44 个消融点与主网格无交集，其中美股 24、加密 20。4 个日历副周期点均属于主邻点 |
| 投票与组合 | 日历 23 取 16，波段 35 取 24。组合 46 取 31、58 取 39、70 取 47，全部覆盖差一票、刚达线、缺摩擦情景、双侧样本及盲区检查。缺邻点、重复、消融混入及 `BASE` 签发被拦截 |
| 真实门禁输入 | 按真实单腿计算盯市、样本、原生赢家损失和独立侧误差，注入 `1e-9` 偏差被拦截。`Q4_59`、`PIT_59` 各用 2159 个交易日历样本，关闭降档及熔断，共用固定抽样规则，各跑 5000 次，种子 20261213、块长 30、期限 1825 |
| 美股截断 | `PIT_TOP30_27Y` 的 2012-12-31、2022-06-30 各 4 个中心，8 组最大误差均为 `0.0`，含 PIT 和 Q4 广度及双滞后口径 |
| 加密截断 | `OOS6` 的 2019-12-31 23:59 及 `CORE6` 的 2023-06-30 23:59、2024-06-15 12:00、2024-12-31 23:59 各 4 个中心，16 组最大误差均为 `0.0`。时间均为 UTC，日末加 59999 毫秒，午间减 1 毫秒，排除新开柱与整点资金费 |

### 发现与处理

- P2-01 现按 `if (frac <= 0 or latched) and core > 0` 无条件提前卖出核心，之后计算降档权益。正常半配仍在原生撮合与互补买入之间执行。本条替代上轮关于核心清仓顺序的描述。
- 仅改清仓条件后，用 `min_warmup_bars=100000` 禁用互补成交，四个美股池仍有尾差。按上表池序，最大绝对误差依次为 `1.4551915228366852e-10`、`7.275957614183426e-11`、`8.149072527885437e-10`、`3.4924596548080444e-10`。诊断显示原生满额分项扣费与预先下调买入金额的运算顺序不同。现首日核心比例及首次互补成交前的原生计算沿用基线，首次互补成交后继续使用试验侧的保守额度。原生满额扣费如有负舍入尾差，仅允许不超过现金值的两个浮点最小间距，单列至 `cash_rounding` 并带回估值与下一次结算，不产生可花现金。互补订单始终按含手续费的可负担金额及风险硬上限计算。复测使用逐位相等判据，没有放宽净值公差。
- 首次截断定向测试命令为 `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v -k verify_truncations --tb=short`，输出 `1 failed, 76 deselected in 73.37s`。测试错误地把 2012 截点的 3476 个广度日与 3269 个账户日等同。广度包含 2000 年以前的单股预热，已改用原始 QQQ 日历核对两池广度长度，账户仍按独立起始日核对。定向矩阵与清仓测试输出为 `14 passed, 78 deselected in 0.34s`，最终完整测试见上。

### 接口、假设与阶段边界

- `vwap_grid(code)` 与 `vwap_ablations(code)` 分别生成主网格及单变量消融。`vwap_neighbors(params)` 和 `combo_neighbors(combo)` 仅允许正式中心。`vwap_calendar_duals()` 返回可直接用作主网格键的四个参数对象。
- 回放通过 `cache=IndicatorCache()` 显式共享同一批次指标。外层按市场、原始时间与 OHLCV 的 SHA-256、标的隔离，内层分别按锚定参数和 POC 窗口、箱数缓存。风险和止损变化不重复构造指标。每次 `check_us_cut` 或 `check_crypto_cut` 内部强制新建全量侧与截断侧两个缓存，截断侧独立读取原始文件。加密按目标池单独加载，以便在 2019 年无需 CORE6 行情。
- `verify_truncations()` 按截点、中心编号返回 24 组证据。逐项校验账户日历、净值、快照、排队、冷却、剩余持有期、冻结目标、订单及盯市流水、锚点、POC 和四项只读特征。预热缺失必须在相同位置，加密按 `us_only_breadth` 跳过广度。
- `gate_deltas` 提供六单腿差值、未受影响侧独立性校验、盯市、样本及赢家保护。机会成本按同一原生信号在基线的净损益乘被阻挡比例估算，未配对单列。`vwap_account` 用于联合窗，`coupled_paths` 输入关闭降档和熔断的双短窗账户。`judge_vwap` 接收未舍入证据及邻点键值对，需保留重复输入时传键值对序列。`select_vwap_combo` 按两侧各自的六门禁结果择优，返回 `VwapCombo` 或跳过原因。
- 本轮测试了矩阵生成、门禁逻辑、组合通过及跳过分支。门槛边界采用可控证据，未对所有参数点执行全量离线认证，也未签发真实中心或组合的交易结论。未实施四合一 FWL 归因、认证脚本、认证产物或终审报告。未访问分钟线目录，未改动冻结文件，未推送、打标签或部署。原有两个未跟踪会话文件保持原状。

---

## 阶段 2C 第 1 轮交接单

基于 `feat/vwap-complement-study` 的 `a18cda3`，已核对 `03_AUDIT_P3_R1.md`。本轮完成归因与认证，未撰写阶段 3 终审报告。

| 路径 | 本轮改动 |
| --- | --- |
| `backtest/vwap_complement_engine.py` | 追加成交样本提取、四项特征分层、双侧置换、FWL 偏回归、HC3、Freedman–Lane、日聚合与分家族 BH 校正 |
| `backtest/run_vwap_complement_cert.py` | 新增离线生成及独立重放校验入口，按中心并行计算变化侧，未受影响侧独立重跑并检查对象身份与净值 |
| `backtest/results_vwap_complement_cert.json` | 新增严格 JSON 认证证据，版本 `vwap_complement_v1`，2,743,337 字节 |
| `backtest/test_vwap_complement.py` | 追加 17 项测试，含解析验算、真实账本归因与防篡改用例 |
| `docs/dev_loop/20261228_vwap_complement_study/02_HANDOFF.md` | 追加本轮交接及关键数字 |

### 关键裁决

八个中心均未通过六门禁。组合记录为 `{"skipped_reason":"fewer_than_2_markets_passed"}`。表中第 5 门的票数仅统计两个短窗的卡尔玛差值都严格为正的邻点。

| 中心 | ① 联合表现 | ② 长期及盲区 | ③ 摩擦 | ④ 赢家保护 | ⑤ 样本及邻域 | ⑥ 耦合抽样 | 赞成票 / 所需票 / 邻点数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `VWAP_US_CAL_BAND` | 未过 | 未过 | 未过 | 未过 | 未过 | 未过 | 0 / 16 / 23 |
| `VWAP_US_SWING_BAND` | 未过 | 未过 | 未过 | 通过 | 未过 | 未过 | 0 / 24 / 35 |
| `VWAP_US_CAL_POC` | 未过 | 未过 | 未过 | 通过 | 未过 | 未过 | 0 / 16 / 23 |
| `VWAP_US_SWING_POC` | 未过 | 未过 | 未过 | 未过 | 未过 | 未过 | 0 / 24 / 35 |
| `VWAP_CR_CAL_BAND` | 未过 | 未过 | 未过 | 未过 | 未过 | 未过 | 0 / 16 / 23 |
| `VWAP_CR_SWING_BAND` | 未过 | 未过 | 未过 | 未过 | 未过 | 未过 | 1 / 24 / 35 |
| `VWAP_CR_CAL_POC` | 未过 | 未过 | 未过 | 未过 | 未过 | 未过 | 0 / 16 / 23 |
| `VWAP_CR_SWING_POC` | 未过 | 未过 | 未过 | 未过 | 未过 | 未过 | 0 / 24 / 35 |

认证文件的 `verdicts` 保存逐项布尔值、未舍入差值和票数，`trials.BASE_A1` 保存各中心的样本、盲区、摩擦、赢家保护与抽样证据。主基准完成 284 个唯一试验，配对基准完成 240 个。四个日历副周期均按完整诊断保存，属于 232 个邻点中的 4 个，另有 228 个普通邻点。44 个消融点仅在主基准回放，不投票。两条基线共 20 项、6 个截点共 24 组最大误差均为 `0.0`。14 份源码、125 份原始输入和采样索引的 SHA-256 保存在 `config`。

### 归因摘要与口径

- 原生 10 组与互补 24 组逐笔核对成交、未平仓、已平仓有效和无效风险分母。特征按信号收盘匹配，美股广度同时取 PIT、Q4 两池的信号日和前一交易日。加密跳过广度。固定参考组见各特征的 `reference`。原生赢家重叠为笔数，固定按同池全部已平仓原生单的 `net / equity` 排名前 5%，互补无此指标。加密分引擎与合并口径有交叠，不能直接加总。
- 规格未另定 BPI 连续自变量，本轮用等权原始广度百分比，形态用于分层。主检验取 `LV`、`SM_DIFF`、`NR7`、`BPI_PIT_SIGNAL`，附加三柱缩波、其他广度口径、成交量标准分与方向对齐的聪明钱对数比作为对照。日聚合使用信号日，同日收益 R、特征及控制变量分别取均值。`beta_std` 为原始斜率乘特征标准差再除以 R 标准差。退化及小样本用状态字段注明原因。
- 原生家族有 26 项可检主检验，未经校正有 1 项置换概率低于 0.05，最小校正值为 0.876314。互补家族有 88 项可检主检验，未经校正有 5 项低于 0.05，最小校正值为 0.712657。两组均无校正后达到 0.05 的结果。
- 原生 `OOS6/V6` 的 LV 偏相关为 0.180196，置换概率 0.041192，按日聚合后为 0.241352。互补 `OOS6/VWAP_CR_SWING_POC` 的 NR7 偏相关为 0.200680，置换概率 0.011198，按日聚合后为 0.009998，但多重检验校正后为 0.712657。上述数值均为探索性归因，未转为交易滤网。PIT 的 99 股母池仍有残余幸存者偏差。

### 实测命令及真实输出

工作目录为 `D:\WORKING\wt_vwap_complement`，以下三条命令均退出 0，按验收清单列出。全量生成与单测部分并行，生成结束后启动独立验证。以下各段保留实际输出摘录。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v
```

```text
collecting ... collected 112 items
======================= 112 passed in 130.92s (0:02:10) =======================
```

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py
```

```text
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE 六单腿与四联合窗逐日最大误差 0.0
物理截断 24 组误差 0.0
生成完成 results_vwap_complement_cert.json 2743337 bytes
```

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py --verify
```

```text
独立全量重放校验通过 vwap_complement_v1
```

生成文件 SHA-256 为 `efffac272659eaa270971fbc201d5034663c2a5d27b809312f933414c6acb2e3`。复核读取原始输入，独立重建证据后逐字节比较。另从结果文件复算八项裁决、组合决定和两族 BH 值，并核对全部归因分母和 14 个源码指纹，均一致。防篡改单测替换耗时的整份重建入口，保留正式解析、结构检查和比较路径，实际命令行验证未替换任何入口。

本工作区 `core.autocrlf=true`。源码指纹采用磁盘原始字节，证据按 UTF-8 和 LF 严格比较，异机检出改变换行符会导致验证失败。本轮未调整 Git 设置，未改动任何冻结文件、分钟线目录、生产配置或原有未跟踪的会话文件，未推送、打标签或部署。

## Stage 3 第 1 轮 · 终审研究报告与交付封口（2026-12-28）

承接 `03_AUDIT_P4_R1.md`。本轮基于 `e20b5c6`，闭合两项审计意见，保持回放规则和六门禁判据不变。

- `P2-01` 在计算源码 SHA-256 前仅把 CRLF 换成 LF，测试覆盖 LF、CRLF 和单独的回车字符。原始行情指纹与认证文件的逐字节比较均未放宽。
- `P2-02` 在 `_feature_report` 的每个分层加入 `win_rate`。分母为当层有效样本，严格正收益计胜，零收益不计胜，空组为 `null`。测试覆盖全胜、负值、零值、预热和空组。
- 为便于从最终证据逐项核对报告，补录 `us_blind_by_regime`、`config.data_boundaries` 和 `config.historical_comparisons`。前者按美股互补信号状态标签拆分每日盯市流水。后两项记录已装载行情边界和前两期同基准对照。历史对照只读 `results_chan_complement_phase3_cert.json`、`results_rt19_sfp_complement_cert.json`，生成和验证时需保留这两份冻结结果。它们不参与本轮签发，也不列入 125 份原始输入。
- 按生成、首次验签、成稿、收尾测试与再次验签的顺序交付。报告从已通过首次验签的文件取数。读回核对 26 张表，按试验值与对应基准之差复算 12 个方案 × 10 个账户或窗口 × 双基准 × 4 个指标，共 960 个增量，均在显示精度内一致。另核对 16 组美股分项合计、主邻点票数和分层胜率分母。

### 文件与指纹

以下均为本轮交付时磁盘原始字节。另追加本文件 `docs/dev_loop/20261228_vwap_complement_study/02_HANDOFF.md`，不在正文内自引整份交接单的摘要。

| 文件 | 字节数 | SHA-256 |
| --- | ---: | --- |
| `backtest/run_vwap_complement_cert.py` | 19532 | `07fa745ff6616eadf93008ecf78b57b6fc9b265dbc38b9b5fc613a04bd665cbd` |
| `backtest/test_vwap_complement.py` | 57383 | `e81e415971f299b678a7b7e8452b1ac029b4260b8fb5e72bbb3c20cc54920b16` |
| `backtest/vwap_complement_engine.py` | 59788 | `e9bd23432a3acdd5b77bd94189c5eca4034a8f905e46f2b0333f03aa706c1955` |
| `backtest/results_vwap_complement_cert.json` | 2765797 | `9ef1da12b4c7151ed81408e32f74b2c3c867fef9d9f198739b202036bbdab29e` |
| `docs/vwap_complement_cert_20261228.md` | 67762 | `911215f9778ec7a0b1883e07f8df380d0527073ccc37e9a63a7a0ab0ea5279ac` |

### 实测命令与终端输出摘录

以下为工作树根目录实测。仅摘录关键输出行，省去重复的回放进度与单测明细。

1. 生成认证文件，退出码 `0`。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py
```

```
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE 六单腿与四联合窗逐日最大误差 0.0
物理截断 24 组误差 0.0
VWAP_US_CAL_BAND {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False}
VWAP_US_SWING_BAND {'1': False, '2': False, '3': False, '4': True, '5': False, '6': False}
VWAP_CR_CAL_BAND {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False}
VWAP_CR_SWING_BAND {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False}
VWAP_US_CAL_POC {'1': False, '2': False, '3': False, '4': True, '5': False, '6': False}
VWAP_US_SWING_POC {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False}
VWAP_CR_CAL_POC {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False}
VWAP_CR_SWING_POC {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False}
生成完成 results_vwap_complement_cert.json 2765797 bytes
```

2. 首次独立全量重放，退出码 `0`。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py --verify
```

```
独立全量重放校验通过 vwap_complement_v1
```

3. 报告完成后的新研究测试，退出码 `0`。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v
```

```
collecting ... collected 114 items
backtest/test_vwap_complement.py::test_warmup_denominator_and_small_strata PASSED [ 87%]
backtest/test_vwap_complement.py::test_source_hash_normalizes_crlf_only PASSED [ 88%]
backtest/test_vwap_complement.py::test_report_data_boundaries_and_frozen_comparisons PASSED [ 89%]
======================= 114 passed in 166.64s (0:02:46) =======================
```

4. 收尾独立全量重放，退出码 `0`。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py --verify
```

```
独立全量重放校验通过 vwap_complement_v1
```

5. 规格第 6 节独立历史兼容回归，退出码 `0`。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
```

```
collecting ... collected 393 items
======================= 393 passed in 393.05s (0:06:33) =======================
```

### 结果与边界

- 双基线共 20 项、未变侧独立重建和 6 截点 24 组物理截断最大误差均为 `0.0`。八中心 `0/8` 签发。仅 `VWAP_US_SWING_BAND`、`VWAP_US_CAL_POC` 各通过第 4 道，其他六个均为零道。232 个主邻点仅 1 票，44 个单变量消融不参与投票。组合按 `fewer_than_2_markets_passed` 跳过。维持 `BASE_A1`。
- 原生 10 组与互补 24 组分别有 26 和 88 项可检主检验，最小校正值分别为 0.876314 与 0.712657。固定池恐慌拐头表现对广度取值日期敏感。四合一结果仅供探索，不作实盘滤网。动态池仍受母池残余幸存者偏差影响，柱级回放不能恢复柱内成交顺序。
- 新研究路径仅使用美股日线、加密四小时线与资金费数据，历史兼容套按规格独立执行。当前 Git 有 LF 转 CRLF 的提示。源码指纹已兼容两类换行，认证文件本身须保持 UTF-8 和 LF，否则逐字节验签会失败。未改 Git 配置。

### 白名单检查

```powershell
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status origin/feat/rt19-sfp-complement
git diff --name-status origin/feat/rt19-sfp-complement HEAD
git ls-files --others --exclude-standard
```

六条命令均退出 0。两次空白检查无错误。相对 `origin/feat/rt19-sfp-complement` 的工作区与已提交差异均仅见本课题新增文件。工作区本轮修改四个回测文件和本交接单，新增终审报告。原有未跟踪的 `codex_design_review_session.json`、`codex_session.json` 保留原状。未修改冻结文件或生产配置，未推送、打标签、部署或下单。

## 第四阶段 · 老法师全局审查 R1 定向返工（第 2 轮）

依据 `03_GLOBAL_REVIEW_ELDER.md` 和 `01_SPEC.md` v2.1，在 `c007aa0` 上处理四项意见。

### 逐项销项

- **P1-01**　`.gitattributes` 仅追加 `backtest/results_vwap_complement_cert.json text eol=lf`，保留原四行。`source_sha256` 仅归一化 CRLF 为 LF，用于 14 份源码和 125 份原始输入。全量计算前后重算指纹并校验加载清单。`verify` 保留严格解析与原始字节比较，重放前另比对输入指纹。没有改动冻结模块中的原始字节哈希函数。
- **P2-01**　`match_crypto` 在首次互补实成交前按基准路径计算原生预算、数量并传递权益。挂单和拒单不切换路径。首笔互补单、此后所有单及被裁剪的原生单均严格复核风险比例。名义额、杠杆、撮合优先级和门禁阈值不变。
- **P3-01**　报告第 34 行明确原生美股吊灯距离为 `3.5 × min(当前 ATR14, 1.5 × 入场 ATR14)`，先限制波幅再乘系数。
- **P3-02**　报告第 656 行限定开盘跳空资金费截止口径仅适用于 VWAP 互补仓的开盘价退出。原生加密仓沿用洁净室收盘时间标签。

### 首次生成异常与处理

首版修复尝试生成时退出码为 1，末行 `ValueError: 单笔风险越界`。冻结的 `legacy.finish` 对含互补参数的整个账本按成交量反算风险比例，包含尚未发生互补交易的原生单。实测洁净室路径在核心池与样本外池分别最多出现 2 和 1 个浮点末位的反算差。

本轮将本引擎加密侧检查移到逐笔成交处。基准路径未被裁剪的原生单直接核对风险金额不超过权益乘降档后上限、名义额不超过预算按止损距离折算的金额，避免反算舍入。其余单继续逐笔核对实际和预算风险比例。未引入容差，未截改账本。五个变化的核心池单腿摘要中 `max_risk_cap_usage` 从 `1.0` 变为 `1.0000000000000002`，如实保留基准反算尾数。

### 回归与证据复核

将加密日历偏离带预热设为 `100000`，独立运行无参数基准与零互补成交试验，比较逐日和四小时数组并分别拼接两个短窗，实测输出如下。

```
CORE6 days 2163 fills 0 max_error 0.0 4h_equal True
Q4_59 delta_calmar 0.0
PIT_59 delta_calmar 0.0
OOS6 days 1096 fills 0 max_error 0.0 4h_equal True
```

真实 Git 测试为每个配置创建临时索引，使用当前属性、实际输入与认证文件，经 `git checkout-index` 检出。`core.autocrlf=true` 和 `false` 分别得到 CRLF 与 LF 输入，两次均 125/125 指纹一致、认证 JSON 保持 LF。向临时行情文件追加空格，以及给认证文件注入 CRLF 或 UTF-8 BOM，均由正式验签入口拒绝。单测只替换耗时的整份重放函数，以下两次命令行验签都未替换计算入口。另一次 LF 验签在临时 Git 目录检出最小依赖，复用主仓虚拟环境的绝对路径，不先生成或改写待验文件。

重新生成认证文件，退出码 `0`。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py
```

```
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE 六单腿与四联合窗逐日最大误差 0.0
物理截断 24 组误差 0.0
生成完成 results_vwap_complement_cert.json 2765945 bytes
```

当前工作树独立全量重放，退出码 `0`。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py --verify
```

```
独立全量重放校验通过 vwap_complement_v1
```

新研究全套测试，退出码 `0`。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v
```

```
collecting ... collected 118 items
backtest/test_vwap_complement.py::test_crypto_no_comp_fills_exact[CORE6] PASSED [ 78%]
backtest/test_vwap_complement.py::test_crypto_no_comp_fills_exact[OOS6] PASSED [ 79%]
backtest/test_vwap_complement.py::test_vwap_git_checkout_fingerprints[true] PASSED [ 88%]
backtest/test_vwap_complement.py::test_vwap_git_checkout_fingerprints[false] PASSED [ 89%]
======================= 118 passed in 209.92s (0:03:29) =======================
```

五套历史兼容回归，退出码 `0`。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py backtest/test_rt19_sfp_complement.py -v
```

```
collecting ... collected 393 items
======================= 393 passed in 401.72s (0:06:41) =======================
```

临时 LF 检出目录独立全量重放，退出码 `0`。

```powershell
D:\WORKING\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py --verify
```

```
core.autocrlf=false inputs LF 125/125, cert bytes 2765945
独立全量重放校验通过 vwap_complement_v1
```

新旧测试合计 511 项通过。双基线 20 项、未受影响侧和 6 截点 24 组物理截断最大误差均为 `0.0`。逐字段对照上轮认证，8 个正式中心在两条基线下的试验记录均完全相同。试验变化集中于 `VWAP_CR_CAL_POC_N04` 至 `N07` 的部分记录。153 个数值变化均保留原正负方向且显示到小数点后六位不变，另有 34 个曲线或账本摘要变化。复算报告 26 表、374 行、2700 个值（含 1136 个双基准增量与消融值），全部符合显示精度。已同步报告中的文件长度、指纹与换行口径。

六门禁结果保持 0/8，主邻点仍为 1/232，`US_CR_COMBO` 因 `fewer_than_2_markets_passed` 跳过，维持 `BASE_A1`。归因与全部截断证据不变。本轮不改变原研究的数据边界及探索性定位。

### 文件清单与磁盘原始字节 SHA-256

本轮另追加本交接单 `docs/dev_loop/20261228_vwap_complement_study/02_HANDOFF.md`，不在正文中自引其摘要。下表记录当前工作树原始字节，源码与输入在认证内另按 LF 规范计算。

| 文件 | 字节数 | SHA-256 |
| --- | ---: | --- |
| `.gitattributes` | 288 | `2d4f73e42a7168a4070ed963e2733e2238d9be3c2a79513e7bcbf47510ac6282` |
| `backtest/run_vwap_complement_cert.py` | 19859 | `cb40b69d90e0a561e178056a92679f35ff01435c442ab82400498c3a3b4c7538` |
| `backtest/vwap_complement_engine.py` | 60729 | `ae650194f91d8364b205ead47c9454cec58cfd6dafc0257009059ba4cf765147` |
| `backtest/test_vwap_complement.py` | 60176 | `cab7d64ed0ff549731b53f65c64b7edd8a7f94d33c2e14e9f6932c909d5cc71f` |
| `backtest/results_vwap_complement_cert.json` | 2765945 | `98e7f9c0f24d28fc08b71981114cda6d08289a0673b75a99ad35fb8078322458` |
| `docs/vwap_complement_cert_20261228.md` | 68173 | `69ddf41b7cfd45f59410eb85f2aa256981ce893b3cd6e1c4c56727006d80556a` |

### 边界核验

```powershell
git status --short --untracked-files=all
git diff --check
git diff --cached --check
git diff --name-status origin/feat/rt19-sfp-complement
git diff --name-status origin/feat/rt19-sfp-complement HEAD
git ls-files --others --exclude-standard
```

六条命令均退出 0。空白检查通过，Git 对源码和文档提示工作树换行转换，认证文件为 `i/lf w/lf attr/text eol=lf`。相对研究起点仅属性文件为 v2.1 许可的单行追加，其余差异均为课题新增白名单及任务交接文件。保留原有未跟踪会话 `codex_design_review_session.json`、`codex_elder_session.json` 和 `codex_session.json`。未修改冻结引擎、生产文件或 Git 配置，未推送、打标签或部署。
