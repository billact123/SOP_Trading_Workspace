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
