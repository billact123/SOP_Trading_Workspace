# P1 第 1 轮编码交接单

2026-12-21　分支 `feat/crypto-xs-ls-v2`。本轮仅实施规格第 5 节 Stage 1。替代环境两轮均通过 31 项测试，指定解释器启动失败。RMC 三月持仓天数与终稿有一处冲突，尚不能标记为完全满足冻结验收。

## 本轮新增文件

- `backtest/run_crypto_xs_ls_v2.py` 实现清单读取、因果因子、逐槽滞回与逐柱净仓账本，以及模块 1–4 的认证函数。直接执行仅在内存中检查清单、实时对齐、物理截断和 2020 年历史前推。
- `backtest/test_crypto_xs_ls_v2.py` 包含 31 项 P1 测试，包括真实 TON 缺失标签、WF 换配、零量柱、延迟首秒、去币重算及分批一致性。当前没有依赖结果 JSON 的测试。后续此类测试须标注 `@pytest.mark.integration`。
- `docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/02_HANDOFF.md` 记录本轮变更、实测与待核事项。

未实现模块 5–6、七门禁或 Schema 校验，未执行 P2 全量编排，未生成结果 JSON 和终审报告。未修改生产、历史引擎、原始数据或密钥配置，未推送、打标签或部署。

## 需复核的规格差异和假设

1. 终稿 §3.1 期望 RMC 的 `march_active_days == 0`。按 §2.2 的滞后 30 日 Beta 和 28 日残差窗，ADA 自 2020-02-01 有完整收盘，首个残差在 03-03，至 03-30 共 28 日。03-31 零点 ETH、LINK、XRP、ADA、LTC、BCH、ETC、XLM 共 8 币有效，满足 2K。设计审核表亦列 03-31 为首个可能满足日。严格按 03-01 至 03-31 闭区间和逐槽起跑统计，五档费用下三月均持仓 1 天，3 月 12 日均空仓，不能证明崩盘当日抗风险能力。代码和测试保留实测值，未人为延迟一天。请设计方裁定该预期。
2. 清单间隔统计覆盖清单登记的完整资金费文件，交易面板严格截到各自结束日。固定母池存在退市遗漏和幸存者偏差。2020 年是前期已观察过的历史前推段。RMC 剔除 BTC 的交易资格，保留其市场回归序列。
3. §3.3 未另定随机冲击柱，沿用 Phase 1C 的首柱冲击及 20 bps 强平费。确定性冲击遍历六柱并回放余下柱。诊断 stops 沿用 25% 和 35% 两档。XS H1 仅对诊断列净日收益施加一次，其成交和盘中记录沿用原始账本。未作晋级判断。
4. 随机路径单测取 2021 年前 20 日，固定种子 20261221，以 250、400 两种批大小各运行 1000 条路径。MC 与 RMC 各另做 30 日零冲击轨迹逐项相等校验。全期全候选 1000 路径编排留给 P2。

## 指定环境实测

标准终端沙箱启动失败，重试出现 `orchestrator_helper_launch_canceled: ShellExecuteExW failed to launch setup helper: 1223`。提权请求返回 `approval request failed`。通过本机内置 PowerShell 调用冻结首条命令，退出码为 103，按退出码约定在此中止该环境的序列。

```powershell
$py = 'C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -B -m pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider -m "not integration"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

```
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
```

## 替代环境按序实测

通过工作区 Node 进程启动内置 PowerShell。仅在子进程中指定本机 Python 3.12.14 和官方虚拟环境原有依赖目录。实测 NumPy 2.5.5、pandas 3.1.2、pytest 9.2.0。未安装依赖或改动虚拟环境。

```powershell
$py = 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe'
$env:PYTHONPATH = 'C:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/bot/.venv/Lib/site-packages'
$env:PYTHONUTF8 = '1'
& $py -B -m pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider -m "not integration"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -B backtest/run_crypto_xs_ls_v2.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -B -m pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

三条命令退出码依次为 0、0、0。以下摘录两轮 pytest 末行及脚本输出。

```
============================= 31 passed in 19.00s =============================
清单统计 {'symbols': 34, 'files': 68, 'intervals_hours': {'1': 208, '2': 98, '4': 13854, '8': 209522}, 'limitation': '固定母池存在退市遗漏与幸存者偏差，资金费按真实结算事件聚合。'}
实时对齐 {'CTL_P1C_1D_K4': {'7.5': {'nav': 0.0, 'turnover': 0.0, 'paid': 0.0}, '15.0': {'nav': 0.0, 'turnover': 0.0, 'paid': 0.0}, 'TIER_1X': {'nav': 0.0, 'turnover': 0.0, 'paid': 0.0}, 'TIER_2X': {'nav': 0.0, 'turnover': 0.0, 'paid': 0.0}}, 'CTL_P1C_3D_K3': {'7.5': {'nav': 0.0, 'turnover': 0.0, 'paid': 0.0}, '15.0': {'nav': 0.0, 'turnover': 0.0, 'paid': 0.0}, 'TIER_1X': {'nav': 0.0, 'turnover': 0.0, 'paid': 0.0}, 'TIER_2X': {'nav': 0.0, 'turnover': 0.0, 'paid': 0.0}}}
物理截断 {'2022-06-30': {'files': 68, 'days': 546, 'noon_days': 545, 'wf_days': 0, 'max_error': 0.0}, '2024-06-30': {'files': 68, 'days': 1277, 'noon_days': 1276, 'wf_days': 547, 'max_error': 0.0}}
V2_MC_3D_K4 首次建仓 2020-03-01 三月持仓天数 31
V2_MC_1D_K4 首次建仓 2020-03-01 三月持仓天数 31
V2_RMC_3D_K4 首次建仓 2020-03-31 三月持仓天数 1
============================= 31 passed in 18.59s =============================
```

开发期曾遇到上市前空资金费列索引类型错误、滞回手算预期漏填第二多头（首批 11 通过、1 失败）、多路径资金费维度不匹配（26 通过、3 失败）。分别修正空列类型、补全手算预期并逐因子广播有效掩码。专项复测 7 通过，以上两轮为最终版本。

## Git 核查

使用内置 Git 2.56.0.windows.4，按顺序逐项检查退出码。分支已有的设计文件与本轮未跟踪文件分列如下。

```
git diff --name-status main...HEAD
退出码 0
A	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/01_DESIGN_REVIEW.md
A	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/01_SPEC.md
A	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/codex_design_review_session.json

git diff --name-status HEAD
退出码 0
（无输出）

git ls-files --others --exclude-standard
退出码 0
backtest/run_crypto_xs_ls_v2.py
backtest/test_crypto_xs_ls_v2.py
docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/02_HANDOFF.md

git diff --check main...HEAD
退出码 0
（无输出）

git diff --check HEAD
退出码 0
（无输出）
```

# P2 第 1 轮编码交接单

2026-12-21　分支 `feat/crypto-xs-ls-v2`。已重读根目录规范、设计终稿及 `03_AUDIT_P1_R1.md`。P1 的 RMC 预热分歧已按审计裁定关闭。全量回放与校验在替代环境通过，官方解释器在当前沙箱未启动。

## 交付范围

- 修改 `backtest/run_crypto_xs_ls_v2.py`，增加四底座复核、双核与三账户同引擎回放、单加密对照、独立标量账本、七项门禁、决选、结构校验及全量入口。
- 修改 `backtest/test_crypto_xs_ls_v2.py`，新增标量对照、风险边界、同配比跨底座、门禁边界、决选和集成测试。
- 新增 `backtest/results_crypto_xs_ls_v2.json`，完整结构版本 `crypto_xs_ls_v2.v1`。
- 新增 `docs/crypto_xs_ls_v2_breakthrough_cert_20261221.md`，含主力和对照、归因、连续账户、风险与最终处置。
- 追加 `docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/02_HANDOFF.md`，保留 P1 原始记录。

## 实测结论

**No-Go**。V2_MC_3D_K4 为 5/7，V2_MC_1D_K4 为 3/7，V2_RMC_3D_K4 为 2/7。无晋级者，也无满足有条件通过要求的候选。三组均未通过第 3、5 项。MC 三日主力的 60/40 加密内部配比通过第 7 项，但最坏单日轧空损失 39.66%，未达到第 5 项要求。未对任何现网配置执行变更。

## 解释器与命令

终端沙箱创建进程时返回 `orchestrator_helper_exit_nonzero: setup helper exited with status Some(1)`，提权申请返回 `approval request failed`。通过本机内置 PowerShell 启动指定解释器，冻结首条命令在进入 pytest 前退出，按规格中止该环境序列。

```powershell
$py = 'C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -B -m pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider -m "not integration"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

```
No Python at '"C:\Users\billl\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\python.exe'
exit 103
```

以本机 Python 3.12.14 加载官方虚拟环境原有的 NumPy 2.5.5、pandas 3.1.2 和 pytest 9.2.0。仅对子进程设置变量，未安装依赖或修改环境文件。下列为实际执行的替代验收序列。

```powershell
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$py = 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe'
$env:PYTHONPATH = 'C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Lib/site-packages'
$env:PYTHONUTF8 = '1'
& $py -B -m pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider -m "not integration"
Write-Output "exit $LASTEXITCODE"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -B backtest/run_crypto_xs_ls_v2.py
Write-Output "exit $LASTEXITCODE"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -B -m pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider
Write-Output "exit $LASTEXITCODE"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

两轮测试摘要、全量输出与逐项退出码如下。两轮各有两条 `PytestUnknownMarkWarning`，原因是项目未注册 `integration` 自定义标记。首轮排除两项，末轮实际运行两项且均通过。未更改白名单外的 pytest 配置。

```
platform win32 -- Python 3.12.14, pytest-9.2.0, pluggy-1.7.0 -- C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe
collecting ... collected 48 items / 2 deselected / 46 selected
================ 46 passed, 2 deselected, 2 warnings in 29.47s ================
exit 0
清单 {'symbols': 34, 'files': 68, 'intervals_hours': {'1': 208, '2': 98, '4': 13854, '8': 209522}, 'limitation': '固定母池存在退市遗漏与幸存者偏差，资金费按真实结算事件聚合。'}
实时对齐及前缀验证完成 {'2022-06-30': {'files': 68, 'days': 546, 'noon_days': 545, 'wf_days': 0, 'max_error': 0.0}, '2024-06-30': {'files': 68, 'days': 1277, 'noon_days': 1276, 'wf_days': 547, 'max_error': 0.0}}
联合账户完成 Q4_BASE
联合账户完成 Q4_A1_US_150
联合账户完成 PIT30_BASE
联合账户完成 PIT30_A1_US_150
V2_MC_3D_K4 随机路径 1000
V2_MC_1D_K4 随机路径 1000
V2_RMC_3D_K4 随机路径 1000
校验通过 crypto_xs_ls_v2.v1 {'V2_MC_3D_K4': 5, 'V2_MC_1D_K4': 3, 'V2_RMC_3D_K4': 2}
决选 {'verdict': 'No-Go', 'winner': None, 'conditional': [], 'gaps': {'V2_MC_3D_K4': ['3', '5'], 'V2_MC_1D_K4': ['1', '2', '3', '5'], 'V2_RMC_3D_K4': ['1', '2', '3', '5', '7']}}
exit 0
platform win32 -- Python 3.12.14, pytest-9.2.0, pluggy-1.7.0 -- C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe
collecting ... collected 48 items
======================= 48 passed, 2 warnings in 31.08s =======================
exit 0
```

## 口径与遗留事项

1. 正式解释器在本次会话的基础路径不可用。本轮没有将 P1 宿主机复核当作 P2 验收结果。
2. 2020 年为已观察的历史前推验证段。RMC 于 03-12 空仓、03-31 首次建仓，三月实际持仓 1 天。固定母池有幸存者偏差。
3. 历史和抽样均取原生收益，归档历史仅作交叉核对。内部按日固定名义配比合成，忽略内部再平衡成本。美股休市日记零，账户锁存后保留现金并停止参与划转。真实历史和前 64 条抽样路径标量误差小于 1e-10。
4. 每个主力均重演 1,000 条全期冲击路径，沿用审计确认的首柱及 20 bps 强平费。联合压测另用 5,000 条各 1,825 天的路径，P50、P95、P99 为五年最大回撤分位数。
5. 未修改白名单之外的文件，未触发生产、推送、标签或部署操作。

## Git 验收

五项均为 0。下列记录区分分支历史、本轮工作树及新增文件。Git 的 LF 转 CRLF 提示为工作树换行提醒。

```
git diff --name-status main...HEAD
退出码 0
A	backtest/run_crypto_xs_ls_v2.py
A	backtest/test_crypto_xs_ls_v2.py
A	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/01_DESIGN_REVIEW.md
A	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/01_SPEC.md
A	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/02_HANDOFF.md
A	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/03_AUDIT_P1_R1.md
A	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/codex_design_review_session.json
A	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/codex_session.json

git diff --name-status HEAD
退出码 0
M	backtest/run_crypto_xs_ls_v2.py
M	backtest/test_crypto_xs_ls_v2.py
M	docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/02_HANDOFF.md
warning: in the working copy of 'backtest/run_crypto_xs_ls_v2.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'backtest/test_crypto_xs_ls_v2.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/02_HANDOFF.md', LF will be replaced by CRLF the next time Git touches it

git ls-files --others --exclude-standard
退出码 0
backtest/results_crypto_xs_ls_v2.json
docs/crypto_xs_ls_v2_breakthrough_cert_20261221.md

git diff --check main...HEAD
退出码 0
（无输出）

git diff --check HEAD
退出码 0
warning: in the working copy of 'backtest/run_crypto_xs_ls_v2.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'backtest/test_crypto_xs_ls_v2.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dev_loop/20261221_crypto_xs_ls_v2_breakthrough/02_HANDOFF.md', LF will be replaced by CRLF the next time Git touches it
```
