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
