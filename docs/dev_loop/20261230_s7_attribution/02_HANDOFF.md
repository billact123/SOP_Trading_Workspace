# S7 第三阶段交接单

2026 年 12 月 30 日 · 起始版本 `08341f23b3ec8e6fbcde63a6932e17921cf49e3f` · [研究约定](01_SPEC.md) · [结论与来源](03_FINDINGS.md)

## 交付与定位

原库、前两轮结果和实盘代码均未改动。未连接生产服务，未下单、部署、提交或推送。仅新增本目录三份文档和下列本地文件。

| 文件 | 用途 |
|---|---|
| [s7_counterfactuals.py](../../../backtest/s7_counterfactuals.py) | 冻结第二阶段输入，核对严格与条件两条路径。调用原交易引擎重放同季子集及逐对撤销后复选 |
| [run_s7_attribution.py](../../../backtest/run_s7_attribution.py) | 证据分类、开仓匹配、当季及四季归因、按可行顺序分摊、导出中文明细 |
| [s7_identity_check.py](../../../backtest/s7_identity_check.py) | 独立截取 DELL 常规交易后的历史并重算两个起点、两套路径和全期 258 对 |
| [test_s7_attribution.py](../../../backtest/test_s7_attribution.py) | 检查缺证据、子集、分摊、结算、截尾、复选和独立对照 |
| [结果目录](../../../backtest/results_s7_attribution/) | 仅含本轮输出与固定换行的 `.gitattributes`。中文表格采用带字节顺序标记的 UTF-8，数值保留至多九位小数 |

从 [pairs.csv](../../../backtest/results_s7_attribution/pairs.csv) 按生效日、换出、换入筛选。编号末位对应[旧季度记录](../../../backtest/results_s7_baseline/quarters.jsonl)中 `conditional_2000` 的配对序号，从 1 开始。按同一编号查 [trades.csv](../../../backtest/results_s7_attribution/trades.csv) 的“当季”或“四季”窗口。例如 `2026-10-01-5` 是 GE → TMO，`MTM` 为持仓按窗口末收盘盯市，`SL_HIT` 和 `SL_GAP` 分别是盘中触及止损和跳空止损。没有差异的共同交易不列出。两窗口重叠，不应重复加总。“不足四季”单独标识，已从满期统计排除。四季列中原换入股或换出股的独有交易按代码区分，也包括后续复选产生的差异。

- [evidence.csv](../../../backtest/results_s7_attribution/evidence.csv) 覆盖全部 480 个候选只次。异日证据只做注记，不参与计算。没有还原同日场内三项或人工审批。公开资料的适用范围见[报告第一节](03_FINDINGS.md)。
- [quarters.csv](../../../backtest/results_s7_attribution/quarters.csv) 为 107 次复核的整批比较。[cases.jsonl](../../../backtest/results_s7_attribution/cases.jsonl) 每行一个有换股的季度。`scenarios` 的整数键按二进制从低到高对应第一至第五对，置 1 表示纳入，0 表示当季不换。`nav` 为当季末权益，`final` 与 `cagr` 属于该点起冻结名单的情景。`nav4` 用撤销一对后恢复复选的另一条路径，其后续配对与持仓见 `reviews`。禁止将不同情景的边际值相加。
- [summary.json](../../../backtest/results_s7_attribution/summary.json) 汇总分组、缺失、集中度与端点。[dell_check.json](../../../backtest/results_s7_attribution/dell_check.json) 和 [dell_pairs.csv](../../../backtest/results_s7_attribution/dell_pairs.csv) 独立保存证券身份对照。更改上市窗口后，2018 年 7 月取消 V → DELL。2019 年 1 月的 DELL → REGN、WFC → NKE 变为 V → NKE、WFC → REGN。对照表按日期和两侧代码与主表关联。

## 实测

从仓库根目录执行，使用现有 Python 3.12 虚拟环境。首轮写入时去掉三条复算命令中的 `--verify`，反事实初算使用 `--workers 3`。复算只读结果。分组检查时发现红牌中文文字切片取成“建议”，已改为完整判定映射并添加 165 红、94 黄断言。未改变交易结果。独立对照先核对整体，后扩展到全部配对。

```powershell
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_counterfactuals --workers 2 --verify
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.run_s7_attribution --verify
bot\.venv\Scripts\python.exe -B -X utf8 -m backtest.s7_identity_check --verify
$testDir = Join-Path '.pytest_cache' ('s7-attribute-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest backtest/test_s7_attribution.py backtest/test_s7_baseline.py -q -p no:cacheprovider --tb=short --basetemp $testDir
git diff --check
git status --short --branch
```

实际终端输出摘录如下。第一轮专项合跑 `19 passed in 58.96s`。增加独立对照明细断言后，最终结果如下。未重跑机器人全套。

```text
完成 90/90 个有换股季度，至 2026-10-01
复算一致 cases.jsonl f1bd5c2cfe159a6382913d63c714267eeb7d559e5ce77c49ecdd6f70cc8bb5af
复算一致 pairs.csv 7e27487cb66d96786a45eab2188d3bef7cf1c229910f740d5aa8d89d8a0377d0
复算一致 trades.csv 20e8f35f89769282833df42692389786bf80c6d65edf8ff805d3359127e64a25
复算一致 quarters.csv a5e548893b1fb998bc755be9f79e87055911dce3d646c2092527bba7c029825c
复算一致 evidence.csv 31d682b59c5c1f81cbbbd1d71e63d87db45804582bde78d84b5beaafb248a74b
复算一致 summary.json 875c0ad20b40269c2f701fe8df23aae6411649de91300c9bacb905384f9d97d4
复算一致 dell_pairs.csv 228a76a95fe66ad40c8ecb4722faed8b963e44336247f0edfc487bcbbeab3a19
复算一致 dell_check.json a95717a293d81aaeb173e86b770d262bcea2d4b296ae9a172cf2a2e67109ba11
20 passed in 62.19s (0:01:02)
```

`git diff --check` 无输出。工作区原有七个未跟踪研究目录均保留。新文件未暂存。

## 公开目录核查记录

首次沙箱查询超时，获准重新只读访问后，执行下列命令。四层结果的 `IsTruncated` 均为 `false`。没有调用带密钥的接口。

```powershell
$ErrorActionPreference='Stop'
foreach ($category in 'data/','data/spot/','data/spot/daily/','data/spot/monthly/') {
    $tree=Invoke-RestMethod -Uri ("https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?delimiter=/&prefix=" + $category) -Method Get -TimeoutSec 20
    $tree.ListBucketResult.CommonPrefixes.Prefix
    $tree.ListBucketResult.IsTruncated
}
```

```text
data/futures/
data/option/
data/spot/
false
data/spot/daily/
data/spot/monthly/
false
data/spot/daily//
data/spot/daily/aggTrades/
data/spot/daily/klines/
data/spot/daily/trades/
false
data/spot/monthly/aggTrades/
data/spot/monthly/klines/
data/spot/monthly/trades/
false
```

公开目录未来可能变化。本轮历史结论只涵盖已查官方说明、公开目录和工作区。未消除固定样本及其他证券身份偏差。未据回放改动实盘。
