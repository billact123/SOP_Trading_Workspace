# P1 第 1 轮交接单

2026-12-22 · 分支 `feat/track1b-h1-bear-gold` · [冻结规格](01_SPEC.md) · [中文终审报告](../../track1b_h1_bear_gold_cert_20261222.md)

## 交付范围

按第 6.1 节单阶段清单交付。三个中心的进攻与防守均只通过第 5 条，最终全部为 No-Go。三条基线、三中心和 41 个非中心邻点已完成本地回放和只读校验。未联网重抓，未修改生产代码、配置、旧引擎或行情，未推送、打标签、部署或下单。

| 新增文件 | 用途 |
| --- | --- |
| `backtest/run_track1b_h1_bear_gold.py` | 研究引擎、矩阵、分腿耦合抽样、红线与只读复核 |
| `backtest/test_track1b_h1_bear_gold.py` | 基线复现、防前瞻、资金守恒、路径、晋级及篡改拒绝测试 |
| `backtest/results_track1b_h1_bear_gold.json` | 完整未舍入结果、配对终值、增量和裁决 |
| `docs/track1b_h1_bear_gold_cert_20261222.md` | 终审结论、三基线对照、危机切片和数据边界 |
| `docs/dev_loop/20261222_track1b_h1_bear_gold/02_HANDOFF.md` | 本轮实测交接 |

## 本地实测

默认终端启动失败，提权请求也未能发起。使用工作区可用的本地 Node 运行时启动 PowerShell，工作目录为 `D:\WORKING\wt_track1b_h1_bear_gold`。使用指定解释器 Python 3.12.10，设置 UTF-8 与禁止生成字节码。每条命令均检查退出码。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_track1b_h1_bear_gold.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_track1b_h1_bear_gold.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_track1b_h1_bear_gold.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

试跑时发现分腿按日期建表把三元组直接传给字典，已改为日期映射到收益对。首次完整单测退出码 1，输出 `2 failed, 65 passed in 32.55s`。2003 和 2005 两个截点逐日对比一致，但测试额外要求每个中心均有黄金成交，与早期 H1 空仓冲突。改为正常风控和原始路径各做一次物理截断，后者另要求实际有黄金成交。新增六个双轨判定测试。

| 最终验收项 | 退出码 | 实际输出摘要 |
| --- | --- | --- |
| 单测 | 0 | `73 passed in 34.85s`，无跳过 |
| 正式矩阵 | 0 | 三中心均为 `final_go = False` |
| 只读复核 | 0 | 复核通过：三基线、三中心、41 个邻点、行情及抽样指纹、全部增量与双轨裁决一致。 |
| 差异检查 | 0 | 标准输出为空 |
| 完整状态 | 0 | 下列五个新增文件 |

正式矩阵标准输出

```text
BASE
BASE_A1
BASE_A1_ORDER
T1B_GOLD_H1_TWO_STATE
T1B_GOLD_H1_BEAR_ONLY
T1B_GOLD_H1_VOLCAP
T1B_GOLD_H1_TWO_STATE final_go = False
T1B_GOLD_H1_BEAR_ONLY final_go = False
T1B_GOLD_H1_VOLCAP final_go = False
```

完整状态标准输出

```text
?? backtest/results_track1b_h1_bear_gold.json
?? backtest/run_track1b_h1_bear_gold.py
?? backtest/test_track1b_h1_bear_gold.py
?? docs/dev_loop/20261222_track1b_h1_bear_gold/02_HANDOFF.md
?? docs/track1b_h1_bear_gold_cert_20261222.md
```

两个 Git 命令的标准错误均有下列只读权限警告，差异检查出现一次，状态检查出现两次。未修改用户级配置。差异检查不覆盖未跟踪文件，另对五个交付文件逐行检查尾随空白及文件末尾换行。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

## 口径和遗留假设

- 联合方向使用首个共同收盘作起点。短样本自 2021-01-04 至 2026-12-03 共 2,159 个日收益，复核按冻结日历重建索引。5,000 条路径共用 20261213 种子，30 日块，1,825 天。分腿日收益线性缩放未重新撮合块边界的腾资摩擦。
- 新分支沿用旧卫星信号、风险与止损。开盘以此前收盘峰值为基准，计算回撤时先相减再除以峰值。自由净值直接汇总现金、QQQ 与黄金。普通调仓严格超过自由净值 5% 才执行，强平和卫星腾资豁免。缺报价待强平保留原原因，首个可交易开盘优先结清。黄金单边费滑相加，QQQ 与卫星沿用原有成交价和佣金算法。
- 一档进入次数与一档天数分别记录，二档按实际强平成交统计。高原中心与邻点使用各轨同一方向条件，中心不计票。赢家按原生生命周期首笔净值归一，沿用固定窗口。
- 早期黄金空白、8 个缺口、137 根 GC=F 异常、固定 99 股母池的残余幸存者偏差均在报告披露。历史未新增熔断不排除未来隔夜跳空越线。复核从原始指标及配对终值独立重算，不重放全部历史成交。
