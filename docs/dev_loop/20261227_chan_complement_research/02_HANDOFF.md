# 互补研究 P1 第 1 轮编码交接单

本轮按 `01_SPEC.md` 冻结版 v2 第 6.1 节的 Stage 1 实施。工作树分支为 `feat/chan-complement-phase3`，起点为 `fcdd5d5`。原有未跟踪文件 `01_DESIGN_REVIEW.md`、`01_SPEC.md` 保持原样。

## 新增文件

| 文件 | 本轮内容 |
| --- | --- |
| `backtest/chan_complement_engine.py` | 双基线、独立单腿与联合窗回放，A/B 互补撮合、队列、冷却、资金与独立退出，C1/C2/C3 干预、样本及固定数量四项归因，组合参数与单路线扰动邻域 |
| `backtest/chan_complement_gates.py` | 未舍入指标、按开仓标签归集的逐日盯市损益、危机窗口、耦合卡尔玛抽样、六门禁、组合选优及严格 JSON 解析 |
| `backtest/test_chan_complement_phase3.py` | 真实原始输入重放、双基线逐日对照、五截点、双短窗抽样及构造边界用例 |
| `docs/dev_loop/20261227_chan_complement_research/02_HANDOFF.md` | 本轮交接及实测记录 |

只读复用既有纯缠论结构、原生函数、洁净室和历史阶段工具。未修改禁改目录、策略核心、生产脚本或密钥。未提交、推送、打标签、合并或部署。

## 复核入口及口径

- `us_run`、`crypto_run` 接收 `Model`，默认复现 `BASE`。正式中心 `CENTERS` 使用 `BASE_A1`，对照可用 `replace(m, a1=False)`。组合可分别指定 A 与 C 的笔间距。`account` 对每个联合窗独立起跑，`raw=True` 关闭降档、熔断。
- A 按信号日前收盘状态打标签，成交日再核验前收盘状态，双检成交后不因状态回升强平。美股同日多标的按代码升序，保留原生 200 柱预热。缺行情不递增持有期，互补仓沿用末次有效收盘盯市。原生和互补分别计数。日志记录原生冲突原因及可估算时的计划和实际名义额。
- B 按原生信号柱已收盘的 BTC 日线波动率降权。开仓时按已结算权益的三倍减去存量入场名义额校验可用额度，单笔另限权益的 0.714 倍。入场手续费与资金费在互补仓盯市中按时计入，退出时按整笔净损益结算。资金费区间为左开右闭，开盘跳空按开盘时刻，盘中触价因只有 4H 行情而沿用洁净室收盘时间标签，到期取收盘。样本外沿用原生合成资金费。
- `daily_flows` 以日初账户权益归一两类逐日损益，无持仓日补零。原生赢家保护复用 `prev.winner_check` 的主基准成交窗口，互补损益独立记录。`c_samples` 按主基准配对成交去重，过滤反事实损益单列且不重复进入四项之和。
- `coupled_calmar` 接收两份同池原始短窗账户，固定 2,159 日、5,000 次、种子 20261213、块长 30、路径长 1,825。无效路径不算赢或平，分母不变。规格未定义无效卡尔玛的中位数替代值，本轮保守返回 `None` 并拒绝签发。`judge` 只对主基准签发，邻点以完整模型为键，缺少有效证据不放行。
- 本阶段未生成认证矩阵、结果 JSON、全量回放校验器或研究报告。机会成本汇总、逐笔剔除和全量诊断按第 6.1 节留在 Stage 2。本轮单测结论不代表任何路线通过研究门禁。

## 实测记录

在工作树根目录用指定虚拟环境执行。首次专项试跑完成 27 项，pytest 写缓存时出现 `PytestCacheWarning` 和 `WinError 5`。已清理该次产生的空临时目录。后续完整回归只在命令进程设置 `$env:PYTEST_ADDOPTS = '-p no:cacheprovider'` 关闭缓存写入，不改变用例选择。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py -v
```

两版完整回归使用相同命令。首版输出节选如下。

```text
collecting ... collected 264 items
======================= 264 passed in 278.32s (0:04:38) =======================
```

在首版基础上，按开盘跳空的已知成交时刻截止互补仓资金费，新增跳空止损、跳空止盈用例，并将真实抽样测试扩展到两个短窗。最终版输出节选如下。

```text
collecting ... collected 267 items
backtest/test_chan_complement_phase3.py::test_us_physical_cut[2012-12-31] PASSED [ 79%]
backtest/test_chan_complement_phase3.py::test_us_physical_cut[2022-06-30] PASSED [ 79%]
backtest/test_chan_complement_phase3.py::test_crypto_physical_cut[2023-06-30 23:59] PASSED [ 79%]
backtest/test_chan_complement_phase3.py::test_crypto_physical_cut[2024-12-31 23:59] PASSED [ 80%]
backtest/test_chan_complement_phase3.py::test_crypto_physical_cut[2024-06-15 12:00] PASSED [ 80%]
backtest/test_chan_complement_phase3.py::test_real_c3_and_fixed_qty PASSED [ 80%]
backtest/test_chan_complement_phase3.py::test_raw_coupled_real[Q4_59] PASSED [ 81%]
backtest/test_chan_complement_phase3.py::test_raw_coupled_real[PIT_59] PASSED [ 81%]
backtest/test_chan_complement_phase3.py::test_open_exit_excludes_later_funding[92.0-SL_GAP] PASSED [ 92%]
backtest/test_chan_complement_phase3.py::test_open_exit_excludes_later_funding[108.0-TP] PASSED [ 93%]
backtest/test_chan_complement_phase3.py::test_combination_and_neighborhood[ab] PASSED [ 98%]
backtest/test_chan_complement_phase3.py::test_combination_and_neighborhood[ac] PASSED [ 98%]
backtest/test_chan_complement_phase3.py::test_combination_and_neighborhood[bc] PASSED [ 98%]
backtest/test_chan_complement_phase3.py::test_combination_and_neighborhood[abc] PASSED [ 99%]
======================= 267 passed in 272.48s (0:04:32) =======================
```

两次完整回归退出码均为 0。最终版 267 项全部通过，含原有 190 项、本轮专项 77 项。

双基线各六单腿和四联合窗均逐日比较，要求误差严格等于 0.0。美股截点为 2012-12-31、2022-06-30，加密截点为 2023-06-30 23:59、2024-12-31 23:59、2024-06-15 12:00（UTC）。物理截断后重建行情、指标及资金费输入，对照净值、逐柱状态、待执行订单、冷却、期限、冻结止盈与盲区流水，不在末柱强平。两个短窗分别用原始账户验证 5,000 路径抽样接口。

### 规格书列出的后续阶段命令

两条命令均已执行，均退出 1。第 6.1 节将该脚本明确列入 Stage 2，因此 P1 不创建占位入口。以下为各自原始输出。

```text
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_chan_complement_phase3_cert.py
C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe: can't open file 'C:\\Users\\billl\\.gemini\\antigravity\\scratch\\wt_chan_complement\\backtest\\run_chan_complement_phase3_cert.py': [Errno 2] No such file or directory

..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_chan_complement_phase3_cert.py --verify
C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe: can't open file 'C:\\Users\\billl\\.gemini\\antigravity\\scratch\\wt_chan_complement\\backtest\\run_chan_complement_phase3_cert.py': [Errno 2] No such file or directory
```

### 工作树检查

四条命令均退出 0。第一条列出本轮四个新文件和派单前已有的两份设计文件。其余三条无输出，未暂存或提交。

```text
git status --short --untracked-files=all
?? backtest/chan_complement_engine.py
?? backtest/chan_complement_gates.py
?? backtest/test_chan_complement_phase3.py
?? docs/dev_loop/20261227_chan_complement_research/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_chan_complement_research/01_SPEC.md
?? docs/dev_loop/20261227_chan_complement_research/02_HANDOFF.md
git diff --check
git diff --cached --check
git diff --name-status fcdd5d5 HEAD
```

未跟踪文件不在上述差异检查范围内，额外执行以下检查，退出 0。

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -B -c "from pathlib import Path
for name in ['backtest/chan_complement_engine.py','backtest/chan_complement_gates.py','backtest/test_chan_complement_phase3.py','docs/dev_loop/20261227_chan_complement_research/02_HANDOFF.md']:
 p=Path(name)
 s=p.read_text(encoding='utf-8')
 if p.suffix=='.py': compile(s,name,'exec')
 assert all(line==line.rstrip() for line in s.splitlines())
 assert s.endswith('\n') and not s.endswith('\n\n')
 print(name, 'OK')"
```

```text
backtest/chan_complement_engine.py OK
backtest/chan_complement_gates.py OK
backtest/test_chan_complement_phase3.py OK
docs/dev_loop/20261227_chan_complement_research/02_HANDOFF.md OK
```

## P2 第 1 轮编码交接

按冻结版 v2 第 6.1 节 Stage 2 和 `03_AUDIT_P1_R1.md` 放行范围执行。分支 `feat/chan-complement-phase3`，基线 `fcdd5d5`。本轮只新增下列两个文件并追加本交接单。

| 文件 | 落地内容 |
| --- | --- |
| `backtest/run_chan_complement_phase3_cert.py` | 从本地原始行情和资金费生成独立证据，重算双基线、矩阵、专项诊断、六门禁及条件组合，提供 `--verify` 完整回放比对 |
| `backtest/results_chan_complement_phase3_cert.json` | `chan_complement_phase3_v1` 全量认证结果，含配置与源文件指纹、125 项原始输入指纹、五截点、双基线与裁决证据 |
| `docs/dev_loop/20261227_chan_complement_research/02_HANDOFF.md` | 追加本轮执行记录和复核口径 |

未改动 P1 引擎、裁决模块、专项测试或禁改文件。未实施 Stage 3 研究报告，未提交、推送、打标签、合并或部署。

### 证据入口和假设

- `inputs.config` 记录两个基准、5 个中心、42 个唯一参数点、控制组、风控与费用、2,159 日抽样日历和共享块索引摘要。`inputs.baselines` 对照独立洁净室，`inputs.trials` 按基准和点名定位，每组含六单腿与四联合窗的未舍入指标、曲线摘要和配对差值。中心只算一次，每个基准 5 中心加 37 邻点。邻点用于投票，中心另做全部受影响侧高摩擦、固定主基准赢家窗口、原始双腿收益和两池各 5,000 次卡尔玛耦合抽样。
- `inputs.controls` 每个基准单列 4 个固定缩放、1 个固定数量和 1 个单独 ZG 支撑止损，不参与投票。ZG 对照复用上一阶段已经审计的纯支撑规则。C3 的四项归因与相对 C1、C2、ZG 增量位于对应中心。过滤反事实仅披露，不重复累加。
- `blind_spots` 按开仓触发标签记录逐日净损益，无持仓日补零。A 区分 -1 和 1，B 区分低、高及不可用 ADX，按前日账户净值归一并披露相关性、样本外和 2021 单年。B 总杠杆按已结算权益三倍减存量开仓名义额。机会成本以配对基准同信号原生生命周期的净损益乘未成交比例估算，未平仓取截至期末盯市。正值为错失盈利，未匹配单独计数，不推算未发生成交。
- `q4_leave_one_out` 按主基准实际成交识别样本，在进程内逐笔撤销一次 C 干预后重跑 Q4 单腿和独立短窗。若干预早于短窗或短窗内未触发，短窗可保持不变。单笔贡献取完整回放与剔除后终值之差，同时列绝对贡献占比、正贡献占比与按信号年集中度。路径相互影响，单笔边际值不可按可加归因解读。
- `verdicts` 仅签发主基准，`ABC_COMBO` 按独立路线数决定是否启用。未受影响市场复用完全相同的基准输入，另用独立命令逐一重跑验证。校验先拒绝非法 JSON 和摘要错误，再从原始输入重新生成整份文档，按规范化 JSON 比较所有字段。文件顺序和缩进不影响核验。

### 实测记录

以下命令均在工作树根目录执行。沿用 P1 已查明的本地缓存权限处理，仅在测试进程关闭 pytest 的缓存写入。

```powershell
$env:PYTEST_ADDOPTS='-p no:cacheprovider'
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py -v
```

退出码 0，原始输出节选如下。

```text
collecting ... collected 267 items
======================= 267 passed in 223.46s (0:03:43) =======================
```

### 全量生成与独立校验

两条命令均退出 0。两次输入摘要相同。五个正式中心均未通过全部六门禁，按规则跳过组合。以下为生成命令完整输出及校验命令的结尾原文。

```text
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_chan_complement_phase3_cert.py
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE 六单腿与四联合窗逐日最大误差 0.0
正式中心 BASE_A1 CHAN_US_BEAR_IDLE
正式中心 BASE_A1 CHAN_CR_CHOP_ADX
正式中心 BASE_A1 C1_US_OH_FILTER
正式中心 BASE_A1 C2_US_OH_TILT
正式中心 BASE_A1 C3_US_OH_PLUS_ZGSL
正式中心 BASE CHAN_US_BEAR_IDLE
正式中心 BASE CHAN_CR_CHOP_ADX
正式中心 BASE C1_US_OH_FILTER
正式中心 BASE C2_US_OH_TILT
正式中心 BASE C3_US_OH_PLUS_ZGSL
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
BASE_A1 累计网格实例 21
BASE 累计网格实例 21
BASE_A1 累计网格实例 42
BASE 累计网格实例 42
生成 results_chan_complement_phase3_cert.json
chan_complement_phase3_v1 原始指纹 125 双基线网格实例 84
CHAN_US_BEAR_IDLE 未通过 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 邻点 1 / 7
CHAN_CR_CHOP_ADX 未通过 门禁 {'1': False, '2': False, '3': False, '4': True, '5': False, '6': False} 邻点 2 / 11
C1_US_OH_FILTER 未通过 门禁 {'1': True, '2': False, '3': True, '4': True, '5': True, '6': False} 邻点 3 / 3
C2_US_OH_TILT 未通过 门禁 {'1': False, '2': False, '3': True, '4': False, '5': True, '6': True} 邻点 5 / 5
C3_US_OH_PLUS_ZGSL 未通过 门禁 {'1': True, '2': False, '3': True, '4': False, '5': False, '6': False} 邻点 3 / 11
ABC_COMBO fewer_than_2_routes_passed
输入摘要 20a4777a2f39d702b83285474d323e9ae80722ef34f168d66913cdc0dd374845
```

```text
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_chan_complement_phase3_cert.py --verify
全量原始行情与资金费重放核验通过
chan_complement_phase3_v1 原始指纹 125 双基线网格实例 84
CHAN_US_BEAR_IDLE 未通过 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 邻点 1 / 7
CHAN_CR_CHOP_ADX 未通过 门禁 {'1': False, '2': False, '3': False, '4': True, '5': False, '6': False} 邻点 2 / 11
C1_US_OH_FILTER 未通过 门禁 {'1': True, '2': False, '3': True, '4': True, '5': True, '6': False} 邻点 3 / 3
C2_US_OH_TILT 未通过 门禁 {'1': False, '2': False, '3': True, '4': False, '5': True, '6': True} 邻点 5 / 5
C3_US_OH_PLUS_ZGSL 未通过 门禁 {'1': True, '2': False, '3': True, '4': False, '5': False, '6': False} 邻点 3 / 11
ABC_COMBO fewer_than_2_routes_passed
输入摘要 20a4777a2f39d702b83285474d323e9ae80722ef34f168d66913cdc0dd374845
```

### 补充验证与边界

以下三组命令均退出 0。第一组不复用基准单腿，验证所有正式中心的未干预侧。第二组只在内存注入微型文档，检查非法内容、重复键、非有限值、同步篡改并重算摘要、裁决缺项及多余字段，另由上方真实 `--verify` 验证原始输入重放。第三组重新读取正式 JSON，核对实例、配置、抽样、逐笔剔除、主基准裁决及风险上限使用率。

```powershell
@'
from backtest import run_chan_complement_phase3_cert as f
from dataclasses import replace
e=f.e
r=f.Replay()
count=0
for m in e.BASELINES:
    base=r.run(m)
    for c in e.CENTERS.values():
        x=replace(c,a1=m.a1)
        for k in e.WINDOWS:
            if k in f.axes(x): continue
            leg=e.us_run(r.study.data,k,x) if k in f.US else e.crypto_run(r.study.bundle,x,oos=k==e.OOS)
            f.p.check_exact(leg,base['legs'][k])
            assert f.d.max_error(base['legs'][k],leg)==0.
            count+=1
print('Unaffected legs:',count,'max error 0.0')
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -B -
```

```text
Unaffected legs: 24 max error 0.0
```

```powershell
@'
from backtest import run_chan_complement_phase3_cert as f
from unittest.mock import patch
from copy import deepcopy
from pathlib import Path
original = dict(schema_version=f.SCHEMA, inputs=dict(curve=[1., 2.]), verdicts=dict(passed=False))
original['inputs_sha256'] = f.digest(original['inputs'])
bad = deepcopy(original)
bad['inputs']['curve'][0] = 3.
bad['inputs_sha256'] = f.digest(bad['inputs'])
bad['verdicts']['passed'] = True
docs = ['{}', '{', '{"x":Infinity}', '{"x":1,"x":2}', '{"x":1e999}', f.canonical(bad), f.canonical({**original, 'verdicts':{}}), f.canonical({**original, 'extra':0})]
with patch.object(f, 'document', return_value=original) as replay:
    for s in docs:
        with patch.object(Path,'read_text',return_value=s):
            try: f.verify()
            except ValueError: continue
            raise AssertionError(s)
    assert replay.call_count == 3
print('8/8 invalid payloads rejected; 3 reached replay comparison')
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -B -
```

```text
8/8 invalid payloads rejected; 3 reached replay comparison
```

```powershell
@'
from backtest import run_chan_complement_phase3_cert as f
e, h = f.e, f.h
doc = h.strict_json(f.RESULT.read_text(encoding='utf-8'))
i = doc['inputs']
assert f.digest(i)==doc['inputs_sha256'] and f.digest(f.configuration())==i['config_sha256']
for b, rows in i['trials'].items():
    assert len(rows)==len({f.canonical(x['model']) for x in rows.values()})==42
    assert len(i['controls'][b])==6
    assert all(len(x['legs'])==6 and len(x['joints'])==4 for x in rows.values())
    for k,m in e.CENTERS.items():
        x=rows[k]
        assert len(x['winners'])==6 and len(x['friction'])==(2 if m.b else 4)
        assert all(len(x['returns'][s])==2159 and x['paths'][s]['runs']==5000 for s in h.SHORT)
        if m.c:
            assert len(x['q4_leave_one_out']['rows'])==x['counts']['c'][e.Q4]
        if b=='BASE_A1':
            assert doc['verdicts'][k]==f.decision(m,x,f.matrix(),rows)
    points=f.matrix()
    for affected in (True, False):
        cap=max(v['max_risk_cap_usage'] for k,x in rows.items() for pool,v in x['legs'].items()
                if (pool in f.axes(points[k]))==affected)
        print(b,'affected' if affected else 'unchanged',cap)
        if affected: assert cap<=1.
print('matrix and verdicts OK')
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -B -
```

```text
BASE affected 1.0
BASE unchanged 1.0000000000000002
BASE_A1 affected 1.0
BASE_A1 unchanged 1.0000000000000002
matrix and verdicts OK
```

- 两套基准的受干预侧单笔风险上限使用率均不超过 1.0。未干预侧最大值与独立基线同为 `1.0000000000000002`，为原生数量、风险距离、权益与上限按双精度运算后相差一个浮点单位。为保持原生逐日完全一致，保留该原值，不对基线增加截断或修改风控规则。
- 主基准下 B 的原生冲突中，CORE6 有 9 条、OOS6 有 8 条找不到同信号基准成交。机会成本只汇总可匹配项，不能解释为全部冲突的真实可实现收益。

### 工作树检查

四条命令均退出 0。第一条输出如下，后三条无输出。工作树中的 P1 文件、设计、审计及会话文件在本轮开始时已经存在，均未暂存。

```text
git status --short --untracked-files=all
?? backtest/chan_complement_engine.py
?? backtest/chan_complement_gates.py
?? backtest/results_chan_complement_phase3_cert.json
?? backtest/run_chan_complement_phase3_cert.py
?? backtest/test_chan_complement_phase3.py
?? docs/dev_loop/20261227_chan_complement_research/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_chan_complement_research/01_SPEC.md
?? docs/dev_loop/20261227_chan_complement_research/02_HANDOFF.md
?? docs/dev_loop/20261227_chan_complement_research/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261227_chan_complement_research/codex_session.json
git diff --check
git diff --cached --check
git diff --name-status fcdd5d5 HEAD
```

## P3 第 1 轮编码交接

本轮依据冻结规格 v2 第 6.1 节和 P2 审计放行记录执行，仅完成第三阶段研究报告与验收交付。工作树分支为 `feat/chan-complement-phase3`，提交基线为 `fcdd5d5`。

| 文件 | 本轮操作 |
| :--- | :--- |
| [终审研究报告](../../chan_complement_phase3_cert_20261227.md) | 新增，交付双基准、五个中心、六项门禁、专项诊断与证据索引 |
| `docs/dev_loop/20261227_chan_complement_research/02_HANDOFF.md` | 保留前两轮记录并追加本轮交接 |

按验收命令重新生成 `backtest/results_chan_complement_phase3_cert.json`。生成前后文件 SHA-256 均为 `CBBF9EBBEC48118F6CD839EC2F1D822365DB697D3244A34EB892034B80F09550`，内容无变化。未修改引擎、裁决器、认证脚本、测试或禁改文件，未提交、推送、打标签、合并或部署。

### 审计结论与保留边界

五个中心均未通过全部六条门禁，只有反压过滤通过四项。其历史池四场危机等权平均回撤增加 0.339 个百分点，动态池短窗卡尔玛抽样胜率 58.60%。独立路线通过数为零，按规则跳过组合。实测通过指复现与验收成功，不构成交易路线获准。

- 固定池反压过滤和降权各仅 10 笔，协同中心 38 笔。报告列出最大单笔影响、年度集中度与逐笔剔除后的卡尔玛范围。逐笔撤回会改变后续交易路径，边际贡献不可直接相加。
- 动态池每年在固定的 99 股母池内按历史成交额重选，保留母池残余幸存者偏差。加密样本外沿用合成资金费，盘中触价沿用四小时收盘时间标签。核心池与样本外池分别有 9 条、8 条冲突未能匹配基准成交，机会成本仅汇总可配对项。
- 受干预侧单笔风险上限使用率最高为 1.0。未干预侧保留独立基线的双精度尾差 `1.0000000000000002`。报告仅在展示时舍入，门禁沿用认证文件的未舍入判定。

### 规格书验收命令与输出

以下命令均在本工作树根目录执行，退出码均为 0。沿用前两轮的本地缓存处理，仅在测试进程关闭 pytest 缓存写入。生成完成后再启动独立重放。

```powershell
$env:PYTEST_ADDOPTS='-p no:cacheprovider'
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py -v
```

```text
collecting ... collected 267 items
======================= 267 passed in 230.97s (0:03:50) =======================
```

<details>
<summary>展开回归与专项测试的完整终端输出</summary>

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_chan_complement
collecting ... collected 267 items

backtest/test_chan_fib_core.py::test_empty_single_flat_and_equal PASSED  [  0%]
backtest/test_chan_fib_core.py::test_up_nested_inside_outside_and_ties PASSED [  0%]
backtest/test_chan_fib_core.py::test_down_nested_inside_outside_and_ties PASSED [  1%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[1-TOP] PASSED [  1%]
backtest/test_chan_fib_core.py::test_confirm_after_merged_extreme_and_right_engulfing[-1-BOTTOM] PASSED [  1%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-2-False] PASSED [  2%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-3-True] PASSED [  2%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[3-4-True] PASSED [  2%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-3-False] PASSED [  3%]
backtest/test_chan_fib_core.py::test_spacing_counts_merged_bars[4-4-True] PASSED [  3%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[1] PASSED [  4%]
backtest/test_chan_fib_core.py::test_only_strictly_more_extreme_replaces_anchor[-1] PASSED [  4%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[1] PASSED [  4%]
backtest/test_chan_fib_core.py::test_bi_extend_ignore_short_reverse_then_finalize[-1] PASSED [  5%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[3-1] PASSED [  5%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[3--1] PASSED [  5%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[4-1] PASSED [  6%]
backtest/test_chan_fib_core.py::test_mode1_double_breach_extends_then_reverses[4--1] PASSED [  6%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[3-1] PASSED [  7%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[3--1] PASSED [  7%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[4-1] PASSED [  7%]
backtest/test_chan_fib_core.py::test_mode2_short_spike_does_not_block_inside_reversal[4--1] PASSED [  8%]
backtest/test_chan_fib_core.py::test_btc_4h_all_prefixes_remain_live[3-1300-97] PASSED [  8%]
backtest/test_chan_fib_core.py::test_btc_4h_all_prefixes_remain_live[4-1001-77] PASSED [  8%]
backtest/test_chan_fib_core.py::test_interval_ignores_raw_wick_removed_by_merge PASSED [  9%]
backtest/test_chan_fib_core.py::test_zero_width_does_not_create_zone_then_sliding_window_birth PASSED [  9%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[1] PASSED [ 10%]
backtest/test_chan_fib_core.py::test_zone_touch_and_continuous_extension[-1] PASSED [ 10%]
backtest/test_chan_fib_core.py::test_reentry_discards_candidates_and_old_departure PASSED [ 10%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[1] PASSED [ 11%]
backtest/test_chan_fib_core.py::test_disjoint_replacement_only_after_three_outside_strokes[-1] PASSED [ 11%]
backtest/test_chan_fib_core.py::test_outside_zero_width_rolls_forward_and_restarts_both_directions PASSED [ 11%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[1] PASSED [ 12%]
backtest/test_chan_fib_core.py::test_same_bar_breach_cancels_new_departure[-1] PASSED [ 12%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[1] PASSED [ 13%]
backtest/test_chan_fib_core.py::test_fractal_refresh_without_new_bi[-1] PASSED [ 13%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[1] PASSED [ 13%]
backtest/test_chan_fib_core.py::test_departure_activation_refresh_consumption_and_breach[-1] PASSED [ 14%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[1] PASSED [ 14%]
backtest/test_chan_fib_core.py::test_unfinished_bi_pullback_then_higher_fractal_refresh[-1] PASSED [ 14%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[1] PASSED [ 15%]
backtest/test_chan_fib_core.py::test_fib_ratio_edges_timing_zero_denominator_and_strict_boundary[-1] PASSED [ 15%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[1] PASSED [ 16%]
backtest/test_chan_fib_core.py::test_tolerance_requires_atr_and_strict_close[-1] PASSED [ 16%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[1] PASSED [ 16%]
backtest/test_chan_fib_core.py::test_tiny_zone_scale_floor_and_missing_atr[-1] PASSED [ 17%]
backtest/test_chan_fib_core.py::test_macd_sma_seed_signal_warmup_and_zero_area PASSED [ 17%]
backtest/test_chan_fib_core.py::test_macd_custom_periods_seed_nonconstant_and_sparse_indices PASSED [ 17%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[1] PASSED [ 18%]
backtest/test_chan_fib_core.py::test_area_threshold_strict_innovation_and_unavailable[-1] PASSED [ 18%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[1] PASSED [ 19%]
backtest/test_chan_fib_core.py::test_default_macd_entry_fallback_and_raw_inclusive_area[-1] PASSED [ 19%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[1] PASSED [ 19%]
backtest/test_chan_fib_core.py::test_extension_rechecks_divergence_and_one_shot_guard[-1] PASSED [ 20%]
backtest/test_chan_fib_core.py::test_all_prefixes_extreme_future_and_immutable_publication PASSED [ 20%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-open] PASSED [ 20%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-high] PASSED [ 21%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-low] PASSED [ 21%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[nan-close] PASSED [ 22%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-open] PASSED [ 22%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-high] PASSED [ 22%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-low] PASSED [ 23%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[inf-close] PASSED [ 23%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-open] PASSED [ 23%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-high] PASSED [ 24%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-low] PASSED [ 24%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[-inf-close] PASSED [ 25%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-open] PASSED [ 25%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-high] PASSED [ 25%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-low] PASSED [ 26%]
backtest/test_chan_fib_core.py::test_invalid_price_even_on_first_bar[None-close] PASSED [ 26%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change0] PASSED [ 26%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change1] PASSED [ 27%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change2] PASSED [ 27%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change3] PASSED [ 28%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change4] PASSED [ 28%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change5] PASSED [ 28%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change6] PASSED [ 29%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change7] PASSED [ 29%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change8] PASSED [ 29%]
backtest/test_chan_fib_core.py::test_bad_bar_does_not_advance_state[change9] PASSED [ 30%]
backtest/test_chan_fib_core.py::test_string_timestamp_strict_order_and_gaps_without_synthetic_bars PASSED [ 30%]
backtest/test_pure_chan_signals.py::test_one_strict_boundary_kind_and_current_confirmation[long] PASSED [ 31%]
backtest/test_pure_chan_signals.py::test_one_strict_boundary_kind_and_current_confirmation[short] PASSED [ 31%]
backtest/test_pure_chan_signals.py::test_one_consumes_by_zone_entry_stroke_and_side[long] PASSED [ 31%]
backtest/test_pure_chan_signals.py::test_one_consumes_by_zone_entry_stroke_and_side[short] PASSED [ 32%]
backtest/test_pure_chan_signals.py::test_finalized_stroke_alone_never_seeds_two[long] PASSED [ 32%]
backtest/test_pure_chan_signals.py::test_finalized_stroke_alone_never_seeds_two[short] PASSED [ 32%]
backtest/test_pure_chan_signals.py::test_two_strict_rebound_chronology_merged_limit_and_single_use[long] PASSED [ 33%]
backtest/test_pure_chan_signals.py::test_two_strict_rebound_chronology_merged_limit_and_single_use[short] PASSED [ 33%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-79-20-False] PASSED [ 34%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-79-20-True] PASSED [ 34%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-80-20-False] PASSED [ 34%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-80-20-True] PASSED [ 35%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-81-51-False] PASSED [ 35%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[long-81-51-True] PASSED [ 35%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-79-20-False] PASSED [ 36%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-79-20-True] PASSED [ 36%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-80-20-False] PASSED [ 37%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-80-20-True] PASSED [ 37%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-81-51-False] PASSED [ 37%]
backtest/test_pure_chan_signals.py::test_two_invalidates_in_both_states[short-81-51-True] PASSED [ 38%]
backtest/test_pure_chan_signals.py::test_two_can_finish_as_new_one_starts[long] PASSED [ 38%]
backtest/test_pure_chan_signals.py::test_two_can_finish_as_new_one_starts[short] PASSED [ 38%]
backtest/test_pure_chan_signals.py::test_three_only_new_bi_and_strict_breakout[long] PASSED [ 39%]
backtest/test_pure_chan_signals.py::test_three_only_new_bi_and_strict_breakout[short] PASSED [ 39%]
backtest/test_pure_chan_signals.py::test_three_finalization_gate_and_same_bar_pullback[long] PASSED [ 40%]
backtest/test_pure_chan_signals.py::test_three_finalization_gate_and_same_bar_pullback[short] PASSED [ 40%]
backtest/test_pure_chan_signals.py::test_three_refresh_extreme_and_consume_without_rearming[long] PASSED [ 40%]
backtest/test_pure_chan_signals.py::test_three_refresh_extreme_and_consume_without_rearming[short] PASSED [ 41%]
backtest/test_pure_chan_signals.py::test_three_opposite_breach_precedes_emission_and_allows_new_departure[long] PASSED [ 41%]
backtest/test_pure_chan_signals.py::test_three_opposite_breach_precedes_emission_and_allows_new_departure[short] PASSED [ 41%]
backtest/test_pure_chan_signals.py::test_both_new_directions_then_wick_cancels_only_one[long] PASSED [ 42%]
backtest/test_pure_chan_signals.py::test_both_new_directions_then_wick_cancels_only_one[short] PASSED [ 42%]
backtest/test_pure_chan_signals.py::test_three_zone_extension_or_replacement_clears_then_rechecks[long-1] PASSED [ 43%]
backtest/test_pure_chan_signals.py::test_three_zone_extension_or_replacement_clears_then_rechecks[long-2] PASSED [ 43%]
backtest/test_pure_chan_signals.py::test_three_zone_extension_or_replacement_clears_then_rechecks[short-1] PASSED [ 43%]
backtest/test_pure_chan_signals.py::test_three_zone_extension_or_replacement_clears_then_rechecks[short-2] PASSED [ 44%]
backtest/test_pure_chan_signals.py::test_duplicate_or_reversed_input_does_not_advance[long] PASSED [ 44%]
backtest/test_pure_chan_signals.py::test_duplicate_or_reversed_input_does_not_advance[short] PASSED [ 44%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[long-3] PASSED [ 45%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[long-4] PASSED [ 45%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[long-5] PASSED [ 46%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[short-3] PASSED [ 46%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[short-4] PASSED [ 46%]
backtest/test_pure_chan_signals.py::test_every_prefix_from_fresh_engine_and_extreme_future[short-5] PASSED [ 47%]
backtest/test_pure_chan_signals.py::test_btc_4h_unique_consumption_and_independent_events[3] PASSED [ 47%]
backtest/test_pure_chan_signals.py::test_btc_4h_unique_consumption_and_independent_events[4] PASSED [ 47%]
backtest/test_pure_chan_signals.py::test_btc_4h_unique_consumption_and_independent_events[5] PASSED [ 48%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[Q4_NEW34-BASE] PASSED [ 48%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[Q4_NEW34-BASE_A1] PASSED [ 49%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[CRASHED_50-BASE] PASSED [ 49%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[CRASHED_50-BASE_A1] PASSED [ 49%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[LEGACY_27Y-BASE] PASSED [ 50%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[LEGACY_27Y-BASE_A1] PASSED [ 50%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[PIT_TOP30_27Y-BASE] PASSED [ 50%]
backtest/test_pure_chan_phase2_cert.py::test_us_reference[PIT_TOP30_27Y-BASE_A1] PASSED [ 51%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_reference[main-BASE] PASSED [ 51%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_reference[main-BASE_A1] PASSED [ 52%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_reference[oos-BASE] PASSED [ 52%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_reference[oos-BASE_A1] PASSED [ 52%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[Q4_59-BASE] PASSED [ 53%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[Q4_59-BASE_A1] PASSED [ 53%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[PIT_59-BASE] PASSED [ 53%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[PIT_59-BASE_A1] PASSED [ 54%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[Q4_89-BASE] PASSED [ 54%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[Q4_89-BASE_A1] PASSED [ 55%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[PIT_89-BASE] PASSED [ 55%]
backtest/test_pure_chan_phase2_cert.py::test_joint_independent_reference[PIT_89-BASE_A1] PASSED [ 55%]
backtest/test_pure_chan_phase2_cert.py::test_us_physical_cut_including_macro_pit[2012-12-31] PASSED [ 56%]
backtest/test_pure_chan_phase2_cert.py::test_us_physical_cut_including_macro_pit[2022-06-30] PASSED [ 56%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_physical_cut_including_btc_and_funding[2023-06-30 23:59] PASSED [ 56%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-12-31 23:59] PASSED [ 57%]
backtest/test_pure_chan_phase2_cert.py::test_crypto_physical_cut_including_btc_and_funding[2024-06-15 12:00] PASSED [ 57%]
backtest/test_pure_chan_phase2_cert.py::test_registry PASSED             [ 58%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[1.0-A-0.0175] PASSED [ 58%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[1.0-DC-0.0143] PASSED [ 58%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[1.0-V6-0.0143] PASSED [ 59%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.65-A-0.0175] PASSED [ 59%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.65-DC-0.0143] PASSED [ 59%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.65-V6-0.0143] PASSED [ 60%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.35-A-0.0175] PASSED [ 60%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.35-DC-0.0143] PASSED [ 61%]
backtest/test_pure_chan_phase2_cert.py::test_risk_order_and_caps[0.35-V6-0.0143] PASSED [ 61%]
backtest/test_pure_chan_phase2_cert.py::test_stop_precedes_tp_on_crypto_entry[1] PASSED [ 61%]
backtest/test_pure_chan_phase2_cert.py::test_stop_precedes_tp_on_crypto_entry[-1] PASSED [ 62%]
backtest/test_pure_chan_phase2_cert.py::test_support_and_overhead[1] PASSED [ 62%]
backtest/test_pure_chan_phase2_cert.py::test_support_and_overhead[-1] PASSED [ 62%]
backtest/test_pure_chan_phase2_cert.py::test_v6_zone_and_raw_confirmation[1] PASSED [ 63%]
backtest/test_pure_chan_phase2_cert.py::test_v6_zone_and_raw_confirmation[-1] PASSED [ 63%]
backtest/test_pure_chan_phase2_cert.py::test_zero_v6_does_not_retry_dc_or_consume_cooldown PASSED [ 64%]
backtest/test_pure_chan_phase2_cert.py::test_macro_reset_before_new_trigger_and_strict_cap PASSED [ 64%]
backtest/test_pure_chan_phase2_cert.py::test_macro_gate[4-20-False] PASSED [ 64%]
backtest/test_pure_chan_phase2_cert.py::test_macro_gate[5-19-False] PASSED [ 65%]
backtest/test_pure_chan_phase2_cert.py::test_macro_gate[5-20-True] PASSED [ 65%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_ZS_SL_ZG] PASSED [ 65%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_OH_FILTER] PASSED [ 66%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_OH_TILT] PASSED [ 66%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_V6_ZS_POS] PASSED [ 67%]
backtest/test_pure_chan_phase2_cert.py::test_sample_gate[CHAN_V6_FRACTAL] PASSED [ 67%]
backtest/test_pure_chan_phase2_cert.py::test_filter_requires_actual_baseline_fill PASSED [ 67%]
backtest/test_pure_chan_phase2_cert.py::test_attribution_net_pairing_and_reasons PASSED [ 68%]
backtest/test_pure_chan_phase2_cert.py::test_seven_gates_require_stress_and_neighbor_votes[False] PASSED [ 68%]
backtest/test_pure_chan_phase2_cert.py::test_seven_gates_require_stress_and_neighbor_votes[True] PASSED [ 68%]
backtest/test_pure_chan_phase2_cert.py::test_standalone_exclusions_and_priority PASSED [ 69%]
backtest/test_pure_chan_phase2_cert.py::test_exact_legacy_diagnostic[3-expected0] PASSED [ 69%]
backtest/test_pure_chan_phase2_cert.py::test_exact_legacy_diagnostic[4-expected1] PASSED [ 70%]
backtest/test_pure_chan_phase2_cert.py::test_liveness PASSED             [ 70%]
backtest/test_pure_chan_phase2_cert.py::test_case_uses_official_winner_windows_and_fixed_attribution PASSED [ 70%]
backtest/test_pure_chan_phase2_cert.py::test_verify_rejects_corruption PASSED [ 71%]
backtest/test_chan_complement_phase3.py::test_exact[Q4_NEW34-BASE_A1] PASSED [ 71%]
backtest/test_chan_complement_phase3.py::test_exact[Q4_NEW34-BASE] PASSED [ 71%]
backtest/test_chan_complement_phase3.py::test_exact[CRASHED_50-BASE_A1] PASSED [ 72%]
backtest/test_chan_complement_phase3.py::test_exact[CRASHED_50-BASE] PASSED [ 72%]
backtest/test_chan_complement_phase3.py::test_exact[LEGACY_27Y-BASE_A1] PASSED [ 73%]
backtest/test_chan_complement_phase3.py::test_exact[LEGACY_27Y-BASE] PASSED [ 73%]
backtest/test_chan_complement_phase3.py::test_exact[PIT_TOP30_27Y-BASE_A1] PASSED [ 73%]
backtest/test_chan_complement_phase3.py::test_exact[PIT_TOP30_27Y-BASE] PASSED [ 74%]
backtest/test_chan_complement_phase3.py::test_exact[CORE6-BASE_A1] PASSED [ 74%]
backtest/test_chan_complement_phase3.py::test_exact[CORE6-BASE] PASSED   [ 74%]
backtest/test_chan_complement_phase3.py::test_exact[OOS6-BASE_A1] PASSED [ 75%]
backtest/test_chan_complement_phase3.py::test_exact[OOS6-BASE] PASSED    [ 75%]
backtest/test_chan_complement_phase3.py::test_exact[Q4_59-BASE_A1] PASSED [ 76%]
backtest/test_chan_complement_phase3.py::test_exact[Q4_59-BASE] PASSED   [ 76%]
backtest/test_chan_complement_phase3.py::test_exact[PIT_59-BASE_A1] PASSED [ 76%]
backtest/test_chan_complement_phase3.py::test_exact[PIT_59-BASE] PASSED  [ 77%]
backtest/test_chan_complement_phase3.py::test_exact[Q4_89-BASE_A1] PASSED [ 77%]
backtest/test_chan_complement_phase3.py::test_exact[Q4_89-BASE] PASSED   [ 77%]
backtest/test_chan_complement_phase3.py::test_exact[PIT_89-BASE_A1] PASSED [ 78%]
backtest/test_chan_complement_phase3.py::test_exact[PIT_89-BASE] PASSED  [ 78%]
backtest/test_chan_complement_phase3.py::test_us_physical_cut[2012-12-31] PASSED [ 79%]
backtest/test_chan_complement_phase3.py::test_us_physical_cut[2022-06-30] PASSED [ 79%]
backtest/test_chan_complement_phase3.py::test_crypto_physical_cut[2023-06-30 23:59] PASSED [ 79%]
backtest/test_chan_complement_phase3.py::test_crypto_physical_cut[2024-12-31 23:59] PASSED [ 80%]
backtest/test_chan_complement_phase3.py::test_crypto_physical_cut[2024-06-15 12:00] PASSED [ 80%]
backtest/test_chan_complement_phase3.py::test_real_c3_and_fixed_qty PASSED [ 80%]
backtest/test_chan_complement_phase3.py::test_raw_coupled_real[Q4_59] PASSED [ 81%]
backtest/test_chan_complement_phase3.py::test_raw_coupled_real[PIT_59] PASSED [ 81%]
backtest/test_chan_complement_phase3.py::test_core_cash_and_warning_sequence PASSED [ 82%]
backtest/test_chan_complement_phase3.py::test_us_double_scope_conflict_and_latch PASSED [ 82%]
backtest/test_chan_complement_phase3.py::test_native_can_finance_but_cannot_displace_existing_comp PASSED [ 82%]
backtest/test_chan_complement_phase3.py::test_filter_counterfactual_is_not_gap_reject PASSED [ 83%]
backtest/test_chan_complement_phase3.py::test_day20_valid_bars[90-115-SL_HIT] PASSED [ 83%]
backtest/test_chan_complement_phase3.py::test_day20_valid_bars[99-115-TP] PASSED [ 83%]
backtest/test_chan_complement_phase3.py::test_day20_valid_bars[99-101-TIME_STOP] PASSED [ 84%]
backtest/test_chan_complement_phase3.py::test_us_entry_bar_and_partial_horizon PASSED [ 84%]
backtest/test_chan_complement_phase3.py::test_us_signal_guardrails_and_priority PASSED [ 85%]
backtest/test_chan_complement_phase3.py::test_c_branches_and_qty PASSED  [ 85%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[0-25.0] PASSED [ 85%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[0-26.0] PASSED [ 86%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[0-nan] PASSED [ 86%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[0-inf] PASSED [ 86%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[0--inf] PASSED [ 87%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[1-25.0] PASSED [ 87%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[1-26.0] PASSED [ 88%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[1-nan] PASSED [ 88%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[1-inf] PASSED [ 88%]
backtest/test_chan_complement_phase3.py::test_adx_utc_recheck[1--inf] PASSED [ 89%]
backtest/test_chan_complement_phase3.py::test_weekend_either_bar[2024-06-14 20:00] PASSED [ 89%]
backtest/test_chan_complement_phase3.py::test_weekend_either_bar[2024-06-16 20:00] PASSED [ 89%]
backtest/test_chan_complement_phase3.py::test_dc_priority_cooldowns_and_rejections PASSED [ 90%]
backtest/test_chan_complement_phase3.py::test_crypto_48_and_funding[SL_HIT-1] PASSED [ 90%]
backtest/test_chan_complement_phase3.py::test_crypto_48_and_funding[SL_HIT--1] PASSED [ 91%]
backtest/test_chan_complement_phase3.py::test_crypto_48_and_funding[TP-1] PASSED [ 91%]
backtest/test_chan_complement_phase3.py::test_crypto_48_and_funding[TP--1] PASSED [ 91%]
backtest/test_chan_complement_phase3.py::test_crypto_48_and_funding[TIME_STOP-1] PASSED [ 92%]
backtest/test_chan_complement_phase3.py::test_crypto_48_and_funding[TIME_STOP--1] PASSED [ 92%]
backtest/test_chan_complement_phase3.py::test_open_exit_excludes_later_funding[92.0-SL_GAP] PASSED [ 92%]
backtest/test_chan_complement_phase3.py::test_open_exit_excludes_later_funding[108.0-TP] PASSED [ 93%]
backtest/test_chan_complement_phase3.py::test_crypto_entry_exit_leverage_and_tp_boundary PASSED [ 93%]
backtest/test_chan_complement_phase3.py::test_metrics_invalid_and_precision PASSED [ 94%]
backtest/test_chan_complement_phase3.py::test_illegal_json[] PASSED      [ 94%]
backtest/test_chan_complement_phase3.py::test_illegal_json[{}] PASSED    [ 94%]
backtest/test_chan_complement_phase3.py::test_illegal_json[[]] PASSED    [ 95%]
backtest/test_chan_complement_phase3.py::test_illegal_json[{"a":NaN}] PASSED [ 95%]
backtest/test_chan_complement_phase3.py::test_illegal_json[{"a":1e999}] PASSED [ 95%]
backtest/test_chan_complement_phase3.py::test_illegal_json[{"a":-Infinity}] PASSED [ 96%]
backtest/test_chan_complement_phase3.py::test_illegal_json[{"a":{"b":2,"b":3}}] PASSED [ 96%]
backtest/test_chan_complement_phase3.py::test_illegal_json[{"a":1,}] PASSED [ 97%]
backtest/test_chan_complement_phase3.py::test_calmar_comparison PASSED   [ 97%]
backtest/test_chan_complement_phase3.py::test_registry PASSED            [ 97%]
backtest/test_chan_complement_phase3.py::test_combination_and_neighborhood[ab] PASSED [ 98%]
backtest/test_chan_complement_phase3.py::test_combination_and_neighborhood[ac] PASSED [ 98%]
backtest/test_chan_complement_phase3.py::test_combination_and_neighborhood[bc] PASSED [ 98%]
backtest/test_chan_complement_phase3.py::test_combination_and_neighborhood[abc] PASSED [ 99%]
backtest/test_chan_complement_phase3.py::test_selection_and_ties PASSED  [ 99%]
backtest/test_chan_complement_phase3.py::test_six_gates_strict_boundaries PASSED [100%]

======================= 267 passed in 230.97s (0:03:50) =======================
```

</details>

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_chan_complement_phase3_cert.py
```

```text
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE 六单腿与四联合窗逐日最大误差 0.0
正式中心 BASE_A1 CHAN_US_BEAR_IDLE
正式中心 BASE_A1 CHAN_CR_CHOP_ADX
正式中心 BASE_A1 C1_US_OH_FILTER
正式中心 BASE_A1 C2_US_OH_TILT
正式中心 BASE_A1 C3_US_OH_PLUS_ZGSL
正式中心 BASE CHAN_US_BEAR_IDLE
正式中心 BASE CHAN_CR_CHOP_ADX
正式中心 BASE C1_US_OH_FILTER
正式中心 BASE C2_US_OH_TILT
正式中心 BASE C3_US_OH_PLUS_ZGSL
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
BASE_A1 累计网格实例 21
BASE 累计网格实例 21
BASE_A1 累计网格实例 42
BASE 累计网格实例 42
生成 results_chan_complement_phase3_cert.json
chan_complement_phase3_v1 原始指纹 125 双基线网格实例 84
CHAN_US_BEAR_IDLE 未通过 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 邻点 1 / 7
CHAN_CR_CHOP_ADX 未通过 门禁 {'1': False, '2': False, '3': False, '4': True, '5': False, '6': False} 邻点 2 / 11
C1_US_OH_FILTER 未通过 门禁 {'1': True, '2': False, '3': True, '4': True, '5': True, '6': False} 邻点 3 / 3
C2_US_OH_TILT 未通过 门禁 {'1': False, '2': False, '3': True, '4': False, '5': True, '6': True} 邻点 5 / 5
C3_US_OH_PLUS_ZGSL 未通过 门禁 {'1': True, '2': False, '3': True, '4': False, '5': False, '6': False} 邻点 3 / 11
ABC_COMBO fewer_than_2_routes_passed
输入摘要 20a4777a2f39d702b83285474d323e9ae80722ef34f168d66913cdc0dd374845
```

```powershell
..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_chan_complement_phase3_cert.py --verify
```

```text
BASE_A1 六单腿与四联合窗逐日最大误差 0.0
BASE 六单腿与四联合窗逐日最大误差 0.0
正式中心 BASE_A1 CHAN_US_BEAR_IDLE
正式中心 BASE_A1 CHAN_CR_CHOP_ADX
正式中心 BASE_A1 C1_US_OH_FILTER
正式中心 BASE_A1 C2_US_OH_TILT
正式中心 BASE_A1 C3_US_OH_PLUS_ZGSL
正式中心 BASE CHAN_US_BEAR_IDLE
正式中心 BASE CHAN_CR_CHOP_ADX
正式中心 BASE C1_US_OH_FILTER
正式中心 BASE C2_US_OH_TILT
正式中心 BASE C3_US_OH_PLUS_ZGSL
物理截断 2012-12-31 误差 0.0
物理截断 2022-06-30 误差 0.0
物理截断 2023-06-30 23:59 误差 0.0
物理截断 2024-12-31 23:59 误差 0.0
物理截断 2024-06-15 12:00 误差 0.0
BASE_A1 累计网格实例 21
BASE 累计网格实例 21
BASE_A1 累计网格实例 42
BASE 累计网格实例 42
全量原始行情与资金费重放核验通过
chan_complement_phase3_v1 原始指纹 125 双基线网格实例 84
CHAN_US_BEAR_IDLE 未通过 门禁 {'1': False, '2': False, '3': False, '4': False, '5': False, '6': False} 邻点 1 / 7
CHAN_CR_CHOP_ADX 未通过 门禁 {'1': False, '2': False, '3': False, '4': True, '5': False, '6': False} 邻点 2 / 11
C1_US_OH_FILTER 未通过 门禁 {'1': True, '2': False, '3': True, '4': True, '5': True, '6': False} 邻点 3 / 3
C2_US_OH_TILT 未通过 门禁 {'1': False, '2': False, '3': True, '4': False, '5': True, '6': True} 邻点 5 / 5
C3_US_OH_PLUS_ZGSL 未通过 门禁 {'1': True, '2': False, '3': True, '4': False, '5': False, '6': False} 邻点 3 / 11
ABC_COMBO fewer_than_2_routes_passed
输入摘要 20a4777a2f39d702b83285474d323e9ae80722ef34f168d66913cdc0dd374845
```

### 文件和工作树核验

以下指纹命令在生成前后各执行一次。两次输出中的摘要字段相同。

```powershell
Get-FileHash -Algorithm SHA256 backtest/results_chan_complement_phase3_cert.json | Format-List
```

```text
Hash      : CBBF9EBBEC48118F6CD839EC2F1D822365DB697D3244A34EB892034B80F09550
```

报告另行核对中文表格、链接、四项归因及认证文件摘要，退出码 0。

```powershell
@'
from pathlib import Path
import json, re, hashlib
p=Path('docs/chan_complement_phase3_cert_20261227.md')
s=p.read_text(encoding='utf-8')
f=Path('backtest/results_chan_complement_phase3_cert.json')
j=json.loads(f.read_text(encoding='utf-8'))
assert hashlib.sha256(f.read_bytes()).hexdigest()=='cbbf9ebbec48118f6cd839ec2f1d822365db697d3244a34eb892034b80f09550'
assert j['inputs_sha256'] in s and j['ABC_COMBO']['skipped_reason'] in s
blocks=[b for b in s.split('\n\n') if b.startswith('|')]
assert len(blocks)==19
for block in blocks:
 assert len({line.count('|') for line in block.splitlines()})==1
 assert not re.search('[a-zA-Z]',re.sub('DELLUSDT|TSLAUSDT|CCLUSDT','',block))
links=re.findall(r'\]\(([^)]+)\)',s)
assert all((p.parent/k).is_file() for k in links)
for record in j['inputs']['trials']['BASE_A1'].values():
 if 'attribution' in record:
  for x in record['attribution'].values():
   assert abs(sum(x[k] for k in ['gap_reject_pnl_delta','early_stop_pnl_delta','sizing_pnl_delta','path_residual_delta'])-x['total_delta'])<1e-6
assert all(line.rstrip()==line for line in s.splitlines())
print(len(blocks),'tables;',len(links),'links; attribution and SHA256 OK')
'@ | ..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -B -
```

```text
19 tables; 6 links; attribution and SHA256 OK
```

四条工作树检查均退出 0。第一条列出未跟踪文件，后三条无输出。除新增报告外，清单中的文件均在本轮开始时已经存在，交接单为追加更新。

```text
git status --short --untracked-files=all
?? backtest/chan_complement_engine.py
?? backtest/chan_complement_gates.py
?? backtest/results_chan_complement_phase3_cert.json
?? backtest/run_chan_complement_phase3_cert.py
?? backtest/test_chan_complement_phase3.py
?? docs/chan_complement_phase3_cert_20261227.md
?? docs/dev_loop/20261227_chan_complement_research/01_DESIGN_REVIEW.md
?? docs/dev_loop/20261227_chan_complement_research/01_SPEC.md
?? docs/dev_loop/20261227_chan_complement_research/02_HANDOFF.md
?? docs/dev_loop/20261227_chan_complement_research/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261227_chan_complement_research/03_AUDIT_P2_R1.md
?? docs/dev_loop/20261227_chan_complement_research/codex_session.json
git diff --check
git diff --cached --check
git diff --name-status fcdd5d5 HEAD
```
