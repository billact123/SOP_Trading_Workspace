# 三路增长前沿认证交接单

## P1 第 1 轮 · 2026-12-22

**验收未闭环。** 真实防御行情抓取受网络权限阻断。现有美股和加密数据可用，防御资产机制与合成拼接试验不能替代真实行情验收。没有执行 P2 实验矩阵、全量压测、交互组合或生成终审产物。

### 本轮新增文件

| 文件 | 内容 |
| --- | --- |
| `backtest/fetch_defensive_metals_27y.py` | 六份源日线、ETF 复权与前向拼接、独立读取、覆盖边界、QQQ 日历缺口和 SHA-256 |
| `backtest/run_growth_frontier_cert.py` | 两条基线、11 个中心假设、17 个方向、三赛道单次回放、独立建账、未舍入判定与共享抽样 |
| `backtest/test_growth_frontier_cert.py` | 真实基线和物理截断、临时目录模拟行情、资金与时序、预热屏蔽、双轨阈值与抽样对抗测试 |
| `docs/dev_loop/20261222_growth_frontier_cert/02_HANDOFF.md` | 本轮交接记录 |

`backtest/data/defensive_metals_27y/` 未生成。未写入伪造行情或元数据。未改生产文件、原洁净室和历史认证脚本。未推送、打标签或部署。

### 规定命令与实测输出

工作树根目录使用 PowerShell 和主工作区解释器。终端执行器初始化失败，使用工作区 Node 运行环境启动本地 PowerShell。最后一遍仅设置子进程输出编码，便于保留中文错误信息。

```powershell
$env:PYTHONIOENCODING='utf-8'
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py backtest/fetch_defensive_metals_27y.py
& $py -m pytest backtest/test_growth_frontier_cert.py -v -rs
git diff --check main
git status --short --untracked-files=all
```

**抓取退出码 1。** 首个源 `GC=F` 两个域名各尝试三次，抓取中止。工作树和主工作区数据目录没有这六份源缓存。请求沙箱外执行时工具返回 `Rejected("approval request failed")`，未取得联网授权。

```text
Traceback (most recent call last):
  File "D:\WORKING\wt_growth_frontier_cert\backtest\fetch_defensive_metals_27y.py", line 123, in <module>
    main()
  File "D:\WORKING\wt_growth_frontier_cert\backtest\fetch_defensive_metals_27y.py", line 106, in main
    raw = {s: fetch(s) for pair in SOURCES.values() for s in pair if s}
              ^^^^^^^^
  File "D:\WORKING\wt_growth_frontier_cert\backtest\fetch_defensive_metals_27y.py", line 52, in fetch
    raise RuntimeError(f"{symbol} 抓取失败 {errors}")
RuntimeError: GC=F 抓取失败 ['<urlopen error [WinError 10013] 以一种访问权限不允许的方式做了一个访问套接字的尝试。>', '<urlopen error [WinError 10013] 以一种访问权限不允许的方式做了一个访问套接字的尝试。>', '<urlopen error [WinError 10013] 以一种访问权限不允许的方式做了一个访问套接字的尝试。>', '<urlopen error [WinError 10013] 以一种访问权限不允许的方式做了一个访问套接字的尝试。>', '<urlopen error [WinError 10013] 以一种访问权限不允许的方式做了一个访问套接字的尝试。>', '<urlopen error [WinError 10013] 以一种访问权限不允许的方式做了一个访问套接字的尝试。>']
```

**单测退出码 0，50 项通过，1 项因缺真实行情跳过，用时 48.66 秒。**

```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.2.0, pluggy-1.7.0 -- D:\WORKING\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: D:\WORKING\wt_growth_frontier_cert
collecting ... collected 51 items

backtest/test_growth_frontier_cert.py::test_us_compat[BASE-Q4_NEW34] PASSED [  1%]
backtest/test_growth_frontier_cert.py::test_us_compat[BASE-CRASHED_50] PASSED [  3%]
backtest/test_growth_frontier_cert.py::test_us_compat[BASE-LEGACY_27Y] PASSED [  5%]
backtest/test_growth_frontier_cert.py::test_us_compat[BASE-PIT_TOP30_27Y] PASSED [  7%]
backtest/test_growth_frontier_cert.py::test_us_compat[BASE_A1-Q4_NEW34] PASSED [  9%]
backtest/test_growth_frontier_cert.py::test_us_compat[BASE_A1-CRASHED_50] PASSED [ 11%]
backtest/test_growth_frontier_cert.py::test_us_compat[BASE_A1-LEGACY_27Y] PASSED [ 13%]
backtest/test_growth_frontier_cert.py::test_us_compat[BASE_A1-PIT_TOP30_27Y] PASSED [ 15%]
backtest/test_growth_frontier_cert.py::test_crypto_compat[True] PASSED   [ 17%]
backtest/test_growth_frontier_cert.py::test_crypto_compat[False] PASSED  [ 19%]
backtest/test_growth_frontier_cert.py::test_joint_independent[BASE-Q4_NEW34-False] PASSED [ 21%]
backtest/test_growth_frontier_cert.py::test_joint_independent[BASE-Q4_NEW34-True] PASSED [ 23%]
backtest/test_growth_frontier_cert.py::test_joint_independent[BASE-PIT_TOP30_27Y-False] PASSED [ 25%]
backtest/test_growth_frontier_cert.py::test_joint_independent[BASE-PIT_TOP30_27Y-True] PASSED [ 27%]
backtest/test_growth_frontier_cert.py::test_joint_independent[BASE_A1-Q4_NEW34-False] PASSED [ 29%]
backtest/test_growth_frontier_cert.py::test_joint_independent[BASE_A1-Q4_NEW34-True] PASSED [ 31%]
backtest/test_growth_frontier_cert.py::test_joint_independent[BASE_A1-PIT_TOP30_27Y-False] PASSED [ 33%]
backtest/test_growth_frontier_cert.py::test_joint_independent[BASE_A1-PIT_TOP30_27Y-True] PASSED [ 35%]
backtest/test_growth_frontier_cert.py::test_us_physical_cuts[2003-06-30] PASSED [ 37%]
backtest/test_growth_frontier_cert.py::test_us_physical_cuts[2005-06-30] PASSED [ 39%]
backtest/test_growth_frontier_cert.py::test_us_physical_cuts[2012-12-31] PASSED [ 41%]
backtest/test_growth_frontier_cert.py::test_us_physical_cuts[2022-06-30] PASSED [ 43%]
backtest/test_growth_frontier_cert.py::test_crypto_physical_cuts[2023-06-30] PASSED [ 45%]
backtest/test_growth_frontier_cert.py::test_crypto_physical_cuts[2024-12-31] PASSED [ 47%]
backtest/test_growth_frontier_cert.py::test_downloaded_sources SKIPPED   [ 49%]
backtest/test_growth_frontier_cert.py::test_forward_switch_and_missing_bars PASSED [ 50%]
backtest/test_growth_frontier_cert.py::test_cash_deadband_priority_and_liquidation[0.001] PASSED [ 52%]
backtest/test_growth_frontier_cert.py::test_cash_deadband_priority_and_liquidation[0.0025] PASSED [ 54%]
backtest/test_growth_frontier_cert.py::test_metal_caps_sell_first_and_bear_only PASSED [ 56%]
backtest/test_growth_frontier_cert.py::test_sweep_conservation_on_real_calendar PASSED [ 58%]
backtest/test_growth_frontier_cert.py::test_trail_mirror_and_v6_isolation[T2_F1_PCT_ATR_CAP-1] PASSED [ 60%]
backtest/test_growth_frontier_cert.py::test_trail_mirror_and_v6_isolation[T2_F1_PCT_ATR_CAP--1] PASSED [ 62%]
backtest/test_growth_frontier_cert.py::test_trail_mirror_and_v6_isolation[T2_F2_PROFIT_RATCHET-1] PASSED [ 64%]
backtest/test_growth_frontier_cert.py::test_trail_mirror_and_v6_isolation[T2_F2_PROFIT_RATCHET--1] PASSED [ 66%]
backtest/test_growth_frontier_cert.py::test_trail_mirror_and_v6_isolation[T2_F3_BLOWOFF_TIGHTEN-1] PASSED [ 68%]
backtest/test_growth_frontier_cert.py::test_trail_mirror_and_v6_isolation[T2_F3_BLOWOFF_TIGHTEN--1] PASSED [ 70%]
backtest/test_growth_frontier_cert.py::test_us_entry_bar_and_pairing PASSED [ 72%]
backtest/test_growth_frontier_cert.py::test_sui_partial_day_and_valid_masks PASSED [ 74%]
backtest/test_growth_frontier_cert.py::test_tilt_bounds_ties_and_breadth PASSED [ 76%]
backtest/test_growth_frontier_cert.py::test_risk_attribution_and_tp_control PASSED [ 78%]
backtest/test_growth_frontier_cert.py::test_old_stop_before_new_and_gap[True-1] PASSED [ 80%]
backtest/test_growth_frontier_cert.py::test_old_stop_before_new_and_gap[True--1] PASSED [ 82%]
backtest/test_growth_frontier_cert.py::test_old_stop_before_new_and_gap[False-1] PASSED [ 84%]
backtest/test_growth_frontier_cert.py::test_old_stop_before_new_and_gap[False--1] PASSED [ 86%]
backtest/test_growth_frontier_cert.py::test_grids_and_raw_thresholds PASSED [ 88%]
backtest/test_growth_frontier_cert.py::test_scalar_vs_vector_all_paths PASSED [ 90%]
backtest/test_growth_frontier_cert.py::test_fetch_adjusted_ohlc_and_metadata PASSED [ 92%]
backtest/test_growth_frontier_cert.py::test_shared_sampling_rejects_prior_state PASSED [ 94%]
backtest/test_growth_frontier_cert.py::test_winner_window_missing_order_and_reentry PASSED [ 96%]
backtest/test_growth_frontier_cert.py::test_open_drawdown_includes_defense_and_idle_excludes_it[0.65-False] PASSED [ 98%]
backtest/test_growth_frontier_cert.py::test_open_drawdown_includes_defense_and_idle_excludes_it[0.4-True] PASSED [100%]

=========================== short test summary info ===========================
SKIPPED [1] backtest\test_growth_frontier_cert.py:148: 缺少真实防御行情，抓取验收未完成
======================= 50 passed, 1 skipped in 48.66s ========================
```

**差异检查退出码 0。** 全局忽略文件读取受限。新增文件未暂存，差异检查不覆盖它们，另行检查了行尾空白。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

**工作树状态退出码 0。**

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
?? backtest/fetch_defensive_metals_27y.py
?? backtest/run_growth_frontier_cert.py
?? backtest/test_growth_frontier_cert.py
?? docs/dev_loop/20261222_growth_frontier_cert/02_HANDOFF.md
```

### 验证范围与遗留假设

- `BASE` 对照 `cleanroom_core`，`BASE_A1` 美股对照 `run_us_a1_h1` 的 1.50 档。四个美股池逐日、主段及 OOS 加密逐 4H 和逐日、闲置比例、交易数及熔断次数零差异。两池按 2021、2018 年分别重新建账，联合账户逐日对照，终点 2026-12-03。沿用洁净室 OOS 到主段的净值拼接，联合起点取首次共同交易日，2% 和 4% 仅对美股前一日真实闲置比例计息。
- 美股 2003-06-30、2005-06-30、2012-12-31、2022-06-30 截断使用真实股票数据和按截断日历独立构造的合成防御行情。加密 2023-06-30、2024-12-31 使用真实截断数据。就这些输入，截点前净值最大绝对差为 0.0。模拟下载测试只在临时目录内写入测试样本。
- 防御资产按前一有效收盘信号、当日开盘成交。缺报价日维持上次有效收盘估值且不成交，包括强制清仓。期货采用 Yahoo 连续合约原始日收益，不额外模拟换月。ETF 首日仍取期货收益。若期货缺少切换日报价则报错。单独入选的白银达到上限后余款留在现金，两者入选则将超限部分给另一资产。QQQ 受当时现金约束，防御资产随后先卖后买。
- 复用方向 3 的原始净值指标、按入场净值归一化的赢家窗口及块抽样。风险倾斜使用完整 UTC 日线，RS63 减去同期 BTC 收益。防御高摩擦分别按 Q4、PIT 两池计，防守轨 2% 生息要求两期限同步达标。
- **待补验** 联网权限恢复后，在同一工作树按上述顺序重跑四条命令。核对实际覆盖、缺口、切换日、文件哈希，并确认 `test_downloaded_sources` 通过。该用例会从六份实际输入截断重建四份序列，再逐点比较防御账户。未完成前不能认定 P1 通过。

### 耗时预估

以下是本机小样本计时，单位为秒。仅回放基线并使用 256 条零收益路径测试抽样开销，未运行 5,000 次正式压测。

```text
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'; & $py -c "from time import perf_counter as now;import backtest.run_growth_frontier_cert as g;import numpy as np;t=now();us=g.cr.load_all_clean_us_data();coins=g.ref.load_crypto_bundle();print('load',now()-t); t=now();u=g.us_run(us,'PIT_TOP30_27Y',g.BASE_A1,start='2021-01-01');print('pit59',now()-t);t=now();c=g.crypto_run(coins,g.BASE);print('core6',now()-t);t=now();idx=g.block_indices(2100,runs=256);g.simulate_paths(np.zeros((2100,2)),idx);print('paths256',now()-t);print('grids',sum(len(g.grid(m)) for m in g.EXPERIMENTS))"
```
```text
load 5.78658880002331
pit59 0.06838529999367893
core6 0.18062289990484715
paths256 0.06992349994834512
grids 137
```

两条基线各有 137 个含中心的方向网格点。以每点两次美股短段和一次加密主段粗估，274 × (2 × 0.0684 + 0.1806) 约 87 秒。若按两池、两基线、17 个中心方向分别处理 68 组候选路径，按小样本线性外推约 93 秒，另计基线路径。两项都只估算计算量。计入长段、摩擦、生息、数据预处理和诊断，单进程预留约 10 至 30 分钟，实际取决于复用程度及入选组合数，不含网络重试。


## P2 第 1 轮 · 2026-12-22

### 交付与边界

| 文件 | 本轮内容 |
| :--- | :--- |
| `backtest/run_growth_frontier_cert.py` | 在 P1 认证函数之后追加矩阵入口、分组抽样、扩展诊断和结果复核。未更改已审计的回放与判据函数 |
| `backtest/results_growth_frontier_cert.json` | 未舍入指标、双对照、逐点邻域、赢家集合、压力统计、逐条裁决及诊断 |
| `docs/growth_frontier_cert_20261222.md` | 中文终审报告 |
| `docs/dev_loop/20261222_growth_frontier_cert/02_HANDOFF.md` | 追加本轮实测和假设 |

本轮依据 `03_AUDIT_P1_R1.md` 第 2 节直接使用宿主机已补抓的本地行情，未联网重抓。先验六份原始日线和四份拼接序列的 SHA-256，再运行矩阵。`GC=F`、`SI=F` 起于 2000-08-30，2000-01-01 至 2000-08-29 无金银报价，对应额度留现金。P1 上轮的抓取缺口已由宿主机补齐，本轮独立复跑真实截断测试通过。无生产改动，未推送、打标签、部署或下单。

### 实测命令

在工作树根目录使用主工作区虚拟环境。因通用终端初始化失败，通过本地 Node 子进程直接调用相同解释器和 Git。矩阵启动后追加了只读复核入口，已对同一产物单独执行 `--verify`。最终版默认在全量计算后自动复核。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_growth_frontier_cert.py -v -rs
& $py backtest/run_growth_frontier_cert.py
& $py backtest/run_growth_frontier_cert.py --verify
git diff --check main
git status --short --untracked-files=all
```

回归执行两次，均退出 0。首次及最终输出摘录如下。

```text
======================== 51 passed in 62.09s (0:01:02) ========================
backtest/test_growth_frontier_cert.py::test_downloaded_sources PASSED    [ 49%]
======================== 51 passed in 65.81s (0:01:05) ========================
```

矩阵退出 0，墙钟计时 168.90 秒。每条中心输出中的布尔值表示是否取得资格，现网对照只披露增量。

```text
BASE ready
BASE_A1 ready
1 BASE T1_GOLD_EMA100/us_only False 17.4
1 BASE_A1 T1_GOLD_EMA100/us_only False 22.3
2 BASE T1_PM_INVVOL/us_only False 27.8
2 BASE_A1 T1_PM_INVVOL/us_only False 33.4
3 BASE T1_PM_MOM/us_only False 37.8
3 BASE_A1 T1_PM_MOM/us_only False 42.3
4 BASE T1_BEAR_ONLY_PM/us_only False 47.1
4 BASE_A1 T1_BEAR_ONLY_PM/us_only False 51.8
5 BASE T2_F1_PCT_ATR_CAP/us_only False 55.1
5 BASE_A1 T2_F1_PCT_ATR_CAP/us_only False 58.2
6 BASE T2_F1_PCT_ATR_CAP/cr_only False 61.6
6 BASE_A1 T2_F1_PCT_ATR_CAP/cr_only False 64.6
7 BASE T2_F1_PCT_ATR_CAP/both False 68.3
7 BASE_A1 T2_F1_PCT_ATR_CAP/both False 72.0
8 BASE T2_F2_PROFIT_RATCHET/us_only False 76.4
8 BASE_A1 T2_F2_PROFIT_RATCHET/us_only False 81.0
9 BASE T2_F2_PROFIT_RATCHET/cr_only False 87.4
9 BASE_A1 T2_F2_PROFIT_RATCHET/cr_only False 92.2
10 BASE T2_F2_PROFIT_RATCHET/both False 97.3
10 BASE_A1 T2_F2_PROFIT_RATCHET/both False 102.4
11 BASE T2_F3_BLOWOFF_TIGHTEN/us_only False 106.4
11 BASE_A1 T2_F3_BLOWOFF_TIGHTEN/us_only False 110.7
12 BASE T2_F3_BLOWOFF_TIGHTEN/cr_only False 116.1
12 BASE_A1 T2_F3_BLOWOFF_TIGHTEN/cr_only False 119.9
13 BASE T2_F3_BLOWOFF_TIGHTEN/both False 124.5
13 BASE_A1 T2_F3_BLOWOFF_TIGHTEN/both False 129.0
14 BASE T3_M1_BTC_ALIGN/cr_only False 133.5
14 BASE_A1 T3_M1_BTC_ALIGN/cr_only False 137.0
15 BASE T3_M2_CR_RS_TILT/cr_only False 140.7
15 BASE_A1 T3_M2_CR_RS_TILT/cr_only False 144.1
16 BASE T3_M3_V6_TP_UPG/cr_only False 147.9
16 BASE_A1 T3_M3_V6_TP_UPG/cr_only False 150.9
17 BASE T3_M4_CR_BREADTH/cr_only False 154.8
17 BASE_A1 T3_M4_CR_BREADTH/cr_only False 158.2
completed 17 eligible 0 seconds 168.9
```

结果文件只读复核退出 0。

```text
verified: 17 directions, 34 pairs, 274 grid points, 68 x 5000 paths
```

另用下列只读回放定位时点池的首次开盘锁存。输出依次为中心代码、首次开盘锁存日、熔断次数、卫星交易数及末值。退出 0。

```powershell
@'
import backtest.run_growth_frontier_cert as g
s=g.Study()
for code in g.T1:
    m=g.paired(g.CENTERS[code],g.BASE_A1)
    r=s.us(g.POOLS['PIT'],m)
    print(code,next(x[0] for x in r['_sweep'].history if x[-1]),r['trips'],r['trades'],r['_eq'][-1])
'@ | & $py -
```
```text
T1_GOLD_EMA100 2001-07-26 1 29 8092.047270765838
T1_PM_INVVOL 2001-12-20 1 29 8124.911141395187
T1_PM_MOM 2001-10-19 1 29 8091.947148961477
T1_BEAR_ONLY_PM 2001-12-20 1 29 8124.911141395187
```

差异检查退出 0。Git 对全局忽略文件报告权限警告，标准输出为空。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

工作树状态退出 0。下列未跟踪文件含上轮产物和审计记录，较开工时新增结果文件和中文报告。原有未跟踪文件中只更新了认证脚本及本交接单。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
?? backtest/data/defensive_metals_27y/DBC.csv
?? backtest/data/defensive_metals_27y/GOLD_27Y.csv
?? backtest/data/defensive_metals_27y/SILVER_27Y.csv
?? backtest/data/defensive_metals_27y/XLE_27Y.csv
?? backtest/data/defensive_metals_27y/metadata.json
?? backtest/data/defensive_metals_27y/raw_DBC.csv
?? backtest/data/defensive_metals_27y/raw_GC=F.csv
?? backtest/data/defensive_metals_27y/raw_GLD.csv
?? backtest/data/defensive_metals_27y/raw_SI=F.csv
?? backtest/data/defensive_metals_27y/raw_SLV.csv
?? backtest/data/defensive_metals_27y/raw_XLE.csv
?? backtest/fetch_defensive_metals_27y.py
?? backtest/results_growth_frontier_cert.json
?? backtest/run_growth_frontier_cert.py
?? backtest/test_growth_frontier_cert.py
?? docs/dev_loop/20261222_growth_frontier_cert/02_HANDOFF.md
?? docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261222_growth_frontier_cert/codex_session.json
?? docs/growth_frontier_cert_20261222.md
```

### 裁决、假设与限制

- 17 个方向、34 组双基线配对、274 个含中心的参数点、136 个高摩擦对照、68 组各 5,000 条耦合路径均已完成。对 `BASE_A1` 进攻和防守均无全过项，优胜集合为空，可叠加组合为 0。没有事后替选组合。基线 `BASE` 的资格标志固定为假，单独保留全部增量与每条判据。
- 联合首日分别为 2021-01-04、2018-01-02，末日统一为 2026-12-03。原始抽样输入从 2021 年重新建账，关闭降档和熔断，路径内再应用。68 组共享 2,159 日的同一索引矩阵。单腿保留自身尾日。四个危机窗口沿用 `US_CRISIS_WINDOWS`，保留窗口前持仓与锁存，加密只报告有覆盖的两段。
- 赢家沿用方向 3 的六个原生单腿集合，按各自基线入场净值归一化。防御资产成交单独记录，不混入卫星赢家账本。四个防御中心在时点池均于 2001 年锁存，后续危机的零回撤不能当作防御有效。
- 上市后敏感性只用原生复权 ETF 数据预热，2005 年起测黄金，2007 年起测四个中心，分别与同日起跑的传统池、时点池基线配对。扩展诊断另将 `DBC` 置于 `XLE` 的第三资产位置。固定风险四档在三类倾斜中共用同一对照，不用事后均值回流。防御高摩擦固定单边合计 25 个基点。
- 报告含 20 张表，已核验列数、文件链接及未跟踪文件行尾空白。`git diff --check main` 不覆盖未跟踪文件。矩阵 JSON 的 SHA-256 为 `c0eba6d9781c0c3697ab6290614ec81c5ab5f46ac30a174bedbfcc29a510e738`。本轮无待补实验。


## P2 第 2 轮 · 2026-12-22 · 全局审查定向返工

### 返工依据与范围

已核对 `03_AUDIT_P2_R1.md`、`03_GLOBAL_REVIEW_ELDER.md` 和 `03_AUDIT_GLOBAL_R1.md`。阶段单无阻塞，按全局指令修复两项 P1 及 P2-01，另外三项只在报告披露。没有联网重抓，没有修改行情、元数据、生产文件或原洁净室。没有推送、打标签或部署。

| 编号 | 修改与验收 |
| :--- | :--- |
| P1-01 | `Sweep.rebalance` 同时限制白银市值占目标总额和成交后实际持仓总额的比例。超限卖出豁免 5% 死区，计入双边资金转换成本，先卖后买，白银买入以其他资产实际市值为限。覆盖预算收缩、黄金先卖、单一分母超限、低于死区的超限、现金不足、缺价和只有白银信号。六组真实行情累计 8,922 个可交易日次，双上限超限 0 次 |
| P1-02 | 根目录 `.gitattributes` 仅限定防御行情目录 CSV 为 LF。按 `core.autocrlf=true` 用 `git cat-file --filters` 验证检出字节，原始六份及拼接四份保持 LF，SHA-256 全部匹配。未改变物理字节哈希算法 |
| P2-01 | `--verify` 对基线、候选及增量检查完整的六个单腿键，检查两池压力字段，遍历拒绝非有限数值。从赢家窗口用 `math.fsum` 重算双方合计、损伤率及通过标记，对照路径摘要重算熔断率差与中位年化差。删键、篡改双方贡献、篡改压力差值及注入非有限值均被拒绝 |
| P2-02 | 报告第九节说明开盘熔断和旧卫星跳空结算顺序也影响收益，保留冻结执行时序与双基线 |
| P2-03 | 第九节披露早期期货报价异常，第五节更新 ETF 原生段对照。逐行复核后修正审计描述，137 根是开盘或收盘越界的并集，132 根收盘越界，5 根仅开盘越界。没有据此假定源数据错误或更改价格 |
| P3-01 | 第九节披露 PIT 固定 99 股母池及幸存者偏差，注明 ROKU、WBD 建库失败 |

**本轮文件**：`.gitattributes`、`backtest/run_growth_frontier_cert.py`、`backtest/test_growth_frontier_cert.py`、`backtest/results_growth_frontier_cert.json`、`docs/growth_frontier_cert_20261222.md`、本交接单。原有未跟踪审查单和会话文件未改动。

### 实测记录

通用终端初始化失败，使用本地 Node 子进程从工作树根目录直接调用相同解释器及 Git。以下为可复跑的等价 PowerShell 命令。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_growth_frontier_cert.py -v -rs -k 'silver or git_checkout or verify_rejects' --tb=short
& $py -m pytest backtest/test_growth_frontier_cert.py -v -rs
& $py backtest/run_growth_frontier_cert.py
& $py backtest/run_growth_frontier_cert.py --verify
git diff --check main
git status --short --untracked-files=all
```

定向用例先在旧实现上复现失败，之后补充两档费用和真实行情逐日回归。以下依次为旧实现定向、修复后定向、全套测试的输出摘录。全套测试无跳过。

```text
================= 16 failed, 1 passed, 51 deselected in 1.11s =================
====================== 20 passed, 51 deselected in 6.07s ======================
======================== 71 passed in 66.87s (0:01:06) ========================
```

补充只读校验采用 `git -c core.autocrlf=true cat-file --filters HEAD:<文件路径>` 和 `Study.us`，两池按 `BASE_A1` 于 2021 年起跑至共同终点。各行依次列出可交易日数、持仓日数、白银对实际防御总额及目标总额的最大比值。长样本行列出首次开盘观察到锁存的日期。报价核对只取期货用于拼接的区间。输出摘录如下。

```text
checkout LF and SHA-256 10
PIT 99 2026-12-07
spot 2023-02-03 silver 386.6540363190013 target 1104.7258180543 defense 1104.7258180542963
T1_PM_INVVOL Q4_NEW34 1487 243 0.34999999999999953 0.3499999999999993
T1_PM_INVVOL PIT_TOP30_27Y 1487 241 0.3499999999999996 0.3499999999999993
PIT 2000 first latch 2002-01-22 trades 29
T1_PM_MOM Q4_NEW34 1487 209 0.49999999999999956 0.49999999999999906
T1_PM_MOM PIT_TOP30_27Y 1487 209 0.49999999999999956 0.49999999999999906
PIT 2000 first latch 2001-10-22 trades 29
T1_BEAR_ONLY_PM Q4_NEW34 1487 95 0.34999999999999953 0.3499999999999993
T1_BEAR_ONLY_PM PIT_TOP30_27Y 1487 95 0.3499999999999996 0.34999999999999926
PIT 2000 first latch 2002-01-22 trades 29

GOLD_27Y close 132 open 34 both 29 union 137 open only ['2003-06-26', '2003-08-27', '2003-10-22', '2004-06-18', '2004-10-04']
raw_GC=F close 132 open 34 both 29 union 137 open only ['2003-06-26', '2003-08-27', '2003-10-22', '2004-06-18', '2004-10-04']
```

全量矩阵退出 0，内置复核及独立复核均退出 0。重算完成后用新 JSON 再执行定向套件，退出 0。依次摘录矩阵尾部、独立复核与再次定向测试输出。

```text
17 BASE T3_M4_CR_BREADTH/cr_only False 153.7
17 BASE_A1 T3_M4_CR_BREADTH/cr_only False 157.0
completed 17 eligible 0 seconds 167.93
verified: 17 directions, 34 pairs, 274 grid points, 68 x 5000 paths
verified: 17 directions, 34 pairs, 274 grid points, 68 x 5000 paths
====================== 20 passed, 51 deselected in 5.89s ======================
```

### 裁决和遗留边界

- `17` 个方向、`34` 个双基线配对、`274` 个含中心网格点、`68` 组各 5,000 条路径已全量重算。两轨均无放行项，优胜组合为空。与上一轮 JSON 逐组比对，变化仅见于三个含白银的方向和相关 ETF 原生段及扩展诊断；另外 14 个方向与两套基线均未变化。新结果文件物理字节 SHA-256 为 `2146a6cbab9d92510be6c73420358bc70f42a108d63e28dbdfc8e434ec2d3caa`。
- 相对 `BASE_A1`，金银逆波动、金银动量、深熊金银的进攻邻点票数从 8、3、5 变为 5、2、6，均低于 8 票门槛。时点池长样本首次开盘锁存日期依次为 2002-01-22、2001-10-22、2002-01-22。终审报告已按未舍入结果更新相关表格及文字。
- 双上限在开盘调仓成交后校验。仅白银入选且没有其他防御资产时，实际持仓比例限制意味着白银仓位必须为零。缺报价日不能强制交易，只能按前收盘盯市，恢复报价后执行约束。调仓后价格变动可能造成盘中比例漂移。
- 依全局指令未新增零预算或异常日停交易组，执行归因与期货报价口径限制保留在报告中。没有据此修改冻结算法或母池。

### 工作树终检

追加交接单过程中差异检查曾提示末尾空行，补全记录后复跑。Git 对全局忽略文件读取及非行情文件换行格式给出警告。最终差异检查和状态检查均退出 0，未跟踪的审计单和会话文件在本轮开始前已存在。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: in the working copy of 'backtest/run_growth_frontier_cert.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'backtest/test_growth_frontier_cert.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dev_loop/20261222_growth_frontier_cert/02_HANDOFF.md', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/growth_frontier_cert_20261222.md', LF will be replaced by CRLF the next time Git touches it
```
```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
 M backtest/results_growth_frontier_cert.json
 M backtest/run_growth_frontier_cert.py
 M backtest/test_growth_frontier_cert.py
 M docs/dev_loop/20261222_growth_frontier_cert/02_HANDOFF.md
 M docs/growth_frontier_cert_20261222.md
?? .gitattributes
?? docs/dev_loop/20261222_growth_frontier_cert/03_AUDIT_GLOBAL_R1.md
?? docs/dev_loop/20261222_growth_frontier_cert/03_GLOBAL_REVIEW_ELDER.md
?? docs/dev_loop/20261222_growth_frontier_cert/codex_elder_session.json
?? docs/dev_loop/20261222_growth_frontier_cert/codex_session.json
```
