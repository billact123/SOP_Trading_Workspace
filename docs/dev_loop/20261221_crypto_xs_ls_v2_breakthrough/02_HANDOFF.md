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
