# P1 第 1 轮交接单

2026-12-23，分支 `feat/c2-crypto-xs3d-phase2`，开工提交 `c1a6e05`。本轮仅覆盖冻结规格的 Stage 1（Phase 2A），未进入 Phase 2B，未改生产文件、既有认证程序、数据或密钥，未推送、打标签或部署。

## 本轮新增文件

| 文件 | 内容 |
|---|---|
| `backtest/run_c2_crypto_xs3d_phase2.py` | 本地指纹、日历与基线校验，M1 与两套 M2，A1 至 A5，门禁、输出与只读复核 |
| `backtest/test_c2_crypto_xs3d_phase2.py` | 真实数据双截断、合成夹具、账户与门禁边界、篡改拒认等 37 项 |
| `backtest/results_c2_crypto_xs3d_phase2.json` | `c2_xs3d_phase2.v1` 结果、指纹、九档明细及裁决 |
| `docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md` | 中文终审报告 |
| `docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/02_HANDOFF.md` | 本交接单 |

## 复现依据与解释边界

- 开工前核对本地 201 份文件，输出 `201 []`，即无指纹偏差。原生双基线与洁净室逐柱一致。原生 v7、PIT 预热 v7、阶段一兼容 M0 分列。M0 的主段、代理段和四组联合汇总与归档完全一致。M0 仍按原引擎的归整资金费和调拨顺序回放，禁止拿它替代独立或共享账户的盘中判定。
- 归档抽样器实际生成 `int32`，直接使用其原始字节验证 `payload.sample.indices_sha256`。逐项验证无损后以 `int64` 调用相同的 `Sampling.paths()`，两份指纹均已记录。原生与主段分别为 2163、2162 日，联合净值 2159 日，抽样 2158 条。
- M1 默认单边 7.5 基点沿用阶段一中心档。到期冻结仓在恢复可交易时释放。共享账户每日按未降档双核的开盘权益缩放，净变化统一收 7.5 基点，日内 v7 保护单按原生日志退出。合成曲线单独计一次风控，5 基点重配诊断按两腿绝对名义变化之和计费。
- A1 超额与期末 63 日相关性参照原生配对 v7。资金费按原始时刻可见，整点用开盘估值，柱内用收盘代理。真实 CSV 在 2025-01-01、2025-07-01 零点做七币双截断，对照完整历史与篡改后的当柱数据。延迟 1、15、60000 毫秒另用构造记录验证。
- 代理成交仅估算执行价差。保守穿透时旧仓按限价减仓，新增部分从收盘计收益。未穿透时旧仓按收盘结清，新增部分从下一柱开盘计收益。双杀取总名义最高日，30 日资金费窗口按 M1 零点调仓后总名义事后选择。保证金按同柱同时不利极值压力假设测算。母池幸存者偏差、TRXUSDT 缺失和网格择优偏差仍存在。

## 测试环境与异常处理

首次单测输出 `31 passed, 2 warnings, 3 errors in 9.88s`。系统共享 pytest 临时目录拒绝访问，三个用例在准备阶段报 `PermissionError: [WinError 5]`。沙箱外重跑审批请求失败。测试改用独占临时目录并在结束时清理，三项定向重跑输出 `3 passed, 31 deselected in 5.94s`。随后新增三项边界测试。完整验收仅在该 PowerShell 进程关闭 pytest 缓存插件，未过滤或跳过用例。

首次 pytest 创建的两个缓存目录无法访问，非递归清理的提权请求也返回 `Rejected("approval request failed")`。Git 状态告警见下。开工时已有未跟踪的 `codex_session.json`，未修改。

## 实测命令

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "缺少官方虚拟环境解释器: $py" }
$env:PYTEST_ADDOPTS = '-p no:cacheprovider'
git merge-base --is-ancestor e7c0939 HEAD; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -m pytest backtest/test_c2_crypto_xs3d_phase2.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_c2_crypto_xs3d_phase2.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_c2_crypto_xs3d_phase2.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check e7c0939; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

解释器存在，祖先检查退出码 0，无输出。单测、生成和只读复核均退出 0。下列为实测输出，省略逐项通过行，末行的两个空格以文字说明。

```text
collecting ... collected 37 items
============================= 37 passed in 14.96s =============================
201 份数据和抽样索引校验通过，重跑原生基线
独立账户、摩擦与共享账本 K=10
XS_K10_N3_W20 ['G2', 'G3']
XS_K10_N3_W25 ['G2', 'G3']
XS_K10_N3_W30 ['G2', 'G3']
独立账户、摩擦与共享账本 K=15
XS_K15_N3_W20 ['G2', 'G3']
XS_K15_N3_W25 ['G3']
XS_K15_N3_W30 ['G3']
独立账户、摩擦与共享账本 K=20
XS_K20_N3_W20 ['G1', 'G2', 'G3']
XS_K20_N3_W25 ['G1', 'G2', 'G3']
XS_K20_N3_W30 ['G1', 'G2', 'G3']
生成完成 No-Go None
201 份数据和抽样索引校验通过，重跑原生基线
独立账户、摩擦与共享账本 K=10
XS_K10_N3_W20 ['G2', 'G3']
XS_K10_N3_W25 ['G2', 'G3']
XS_K10_N3_W30 ['G2', 'G3']
独立账户、摩擦与共享账本 K=15
XS_K15_N3_W20 ['G2', 'G3']
XS_K15_N3_W25 ['G3']
XS_K15_N3_W30 ['G3']
独立账户、摩擦与共享账本 K=20
XS_K20_N3_W20 ['G1', 'G2', 'G3']
XS_K20_N3_W25 ['G1', 'G2', 'G3']
XS_K20_N3_W30 ['G1', 'G2', 'G3']
只读复核通过 No-Go None
docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/01_DESIGN_REVIEW_R2.md:3: trailing whitespace.
+**审核对象**　[01_SPEC.md v2 修订稿](docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/01_SPEC.md)
```

## 裁决与验收限制

- 研究裁决为 **No-Go**。九档均未通过 G3，唯一胜出者为空。中心档 `XS_K15_N3_W30` 通过其余四门，正常摩擦精确 12 基点年化差 +1.4017 个百分点。两池各 5,000 次抽样均达标，历史 `Q4_59` 回撤增幅 0.2921083323944984 个百分点超过 0.20 个百分点。
- 只读重算逐字节匹配。JSON 的 SHA-256 为 `923AFC2227D6738DEBEFEFA801DD07C94035EBE0CD50D44669CBECCE9D0BF8F6`，中文报告为 `62CEC07F517D3680E0E8288BAED75A44D4010EB0FAF6AB4482603BCC87497E5C`。
- **全量 Git 验收未全绿**。`git diff --check e7c0939` 返回 2，命令链按规格停止。另执行 `git diff --check e7c0939 HEAD`，同一位置同样返回 2。既有归档提交 `c414791` 的 `01_DESIGN_REVIEW_R2.md` 第 3 行末有两个空格，超出本轮白名单，未改动。`git diff --check HEAD` 返回 0，无输出。新增文件未暂存，另逐文件检查空白。
- 单独执行 `git status --short --untracked-files=all`，退出码 0。下列为包含交接单的状态。

```text
warning: could not open directory 'pytest-cache-files-6ymyqdi4/': Permission denied
warning: could not open directory 'pytest-cache-files-pjvz3_i0/': Permission denied
?? backtest/results_c2_crypto_xs3d_phase2.json
?? backtest/run_c2_crypto_xs3d_phase2.py
?? backtest/test_c2_crypto_xs3d_phase2.py
?? docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md
?? docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/02_HANDOFF.md
?? docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/codex_session.json
```

补充检查覆盖所有新增文件。

```powershell
$files = @('backtest/run_c2_crypto_xs3d_phase2.py','backtest/test_c2_crypto_xs3d_phase2.py','backtest/results_c2_crypto_xs3d_phase2.json','docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md','docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/02_HANDOFF.md')
foreach ($file in $files) {
    if (Select-String -LiteralPath $file -Pattern '[ \t]+$' -Encoding UTF8 -Quiet) { throw $file }
}
Write-Output "5/5 未发现行尾空白"
```

输出为 `5/5 未发现行尾空白`。此项仅补充未跟踪文件的检查，基线差异仍保留。

---

## P1 第 2 轮定向返工（2026-12-23）

本轮依据 `03_AUDIT_P1_R1.md`，未发现 `03_GLOBAL_REVIEW_ELDER.md`。P0 为 0 项，唯一阻塞项 P1-1 已修复。P2-1 的共享账本费率与 P2-2 的既有归档原文保持不变。本轮沿用上方五文件清单，未进入 Phase 2B。

### P1-1 存量超限时仅裁剪到期桶增量

- `backtest/run_c2_crypto_xs3d_phase2.py` 仅修改 `rebalance()`。按标的排序遍历到期桶目标，正负增量分别受对应方向剩余额度限制。未入选、零权重、超限同向加仓均不写仓。允许反向减仓，减仓量不超过请求量，反手后净仓不越过另一侧 15% 边界。
- `backtest/test_c2_crypto_xs3d_phase2.py` 新增参数化回归。以未到期存量绝对值 18、上限 15 为例，多空分别验证未入选、零权重、同向加仓、小额反向减仓、越过反向上限五种输入。逐桶检查存量未变、到期桶内容和合并净仓。
- 同一条定向命令 `& $py -m pytest -p no:cacheprovider backtest/test_c2_crypto_xs3d_phase2.py -v -rs -k over_cap_keep --tb=no` 修复前输出 `8 failed, 2 passed, 37 deselected in 0.16s`，修复后输出 `10 passed, 37 deselected in 0.13s`。
- 额外使用官方解释器在内存中包装 `rebalance()`，对三档主段分别开启和关闭独立风控回放。逐次断言未到期桶不变，超限且未选或同向时到期桶不含该币。下表为修复后实际遇到的次数，均未出现反向注仓。真实数据未出现超限反向减仓，已由合成夹具覆盖。

| 档位 | 开启风控未选或零权重 | 开启风控同向 | 关闭风控未选或零权重 | 关闭风控同向 |
|---|---:|---:|---:|---:|
| K10 | 3 | 4 | 4 | 6 |
| K15 | 5 | 6 | 6 | 9 |
| K20 | 3 | 0 | 4 | 5 |

### 重算结果与新旧对比

`backtest/results_c2_crypto_xs3d_phase2.json` 与 `docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md` 由原命令重新生成。九档的失败门禁集合逐档不变，均未通过 G3，裁决仍为 **No-Go**，无胜出者。中心档 `XS_K15_N3_W30` 两池各 5,000 次抽样达标，历史 `Q4_59` 回撤增幅仍高于 0.20 个百分点。

| 指标 | 修复前 | 修复后 |
|---|---:|---:|
| M1 K10 年化 | 14.1946% | 14.6897% |
| M1 K10 最大回撤 | 18.7931% | 18.7194% |
| M1 K15 年化 | 27.6792% | 28.3543% |
| M1 K15 最大回撤 | 19.1655% | 19.2519% |
| M1 K20 年化 | 11.5401% | 11.8281% |
| M1 K20 最大回撤 | 19.2772% | 19.2772% |
| 中心档合成年化 | 45.4295% | 45.5551% |
| 中心档正常摩擦盈亏平衡上界（基点） | 16.9375 | 17.28125 |
| 中心档精确 12 基点年化差（百分点） | +1.4017 | +1.5271 |
| 中心档 Q4_59 回撤增幅（百分点） | +0.29210833 | +0.25049684 |

本轮产物 SHA-256 如下，上一轮指纹保留在前文。

- JSON 为 `2385ef46e0cb39a90ae79e9442fff372047d93ac1fca286e9f946aa0e5b4fa79`
- 中文报告为 `b359ab0eeb5550fc6a29bdff37c1d6460f56a92eb063e5579cef8fa2d8854cb9`

### R2 全量验收

按审计单改用 `git diff --check main` 加五文件逐项空白检查。当前 `main` 与开工 `HEAD` 均为 `c1a6e05`。以下命令均退出 0，祖先检查和两个 Git 差异检查无输出。状态中已有的审计单、会话文件与两个缓存目录未处理，权限告警沿用首轮记录。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "缺少官方虚拟环境解释器: $py" }
git merge-base --is-ancestor e7c0939 HEAD; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -m pytest -p no:cacheprovider backtest/test_c2_crypto_xs3d_phase2.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_c2_crypto_xs3d_phase2.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_c2_crypto_xs3d_phase2.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --name-status main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$files = @('backtest/run_c2_crypto_xs3d_phase2.py','backtest/test_c2_crypto_xs3d_phase2.py','backtest/results_c2_crypto_xs3d_phase2.json','docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md','docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/02_HANDOFF.md')
foreach ($file in $files) {
    if (Select-String -LiteralPath $file -Pattern '[ \t]+$' -Encoding UTF8 -Quiet) { throw $file }
}
Write-Output "5/5 未发现行尾空白"
Get-FileHash -Algorithm SHA256 -Path backtest/results_c2_crypto_xs3d_phase2.json,docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md | Select-Object -ExpandProperty Hash
```

实际输出节选，省略逐项通过行。最后两行对应上方文件顺序。

```text
============================= 47 passed in 14.63s =============================
201 份数据和抽样索引校验通过，重跑原生基线
独立账户、摩擦与共享账本 K=10
XS_K10_N3_W20 ['G2', 'G3']
XS_K10_N3_W25 ['G2', 'G3']
XS_K10_N3_W30 ['G2', 'G3']
独立账户、摩擦与共享账本 K=15
XS_K15_N3_W20 ['G2', 'G3']
XS_K15_N3_W25 ['G3']
XS_K15_N3_W30 ['G3']
独立账户、摩擦与共享账本 K=20
XS_K20_N3_W20 ['G1', 'G2', 'G3']
XS_K20_N3_W25 ['G1', 'G2', 'G3']
XS_K20_N3_W30 ['G1', 'G2', 'G3']
生成完成 No-Go None
201 份数据和抽样索引校验通过，重跑原生基线
独立账户、摩擦与共享账本 K=10
XS_K10_N3_W20 ['G2', 'G3']
XS_K10_N3_W25 ['G2', 'G3']
XS_K10_N3_W30 ['G2', 'G3']
独立账户、摩擦与共享账本 K=15
XS_K15_N3_W20 ['G2', 'G3']
XS_K15_N3_W25 ['G3']
XS_K15_N3_W30 ['G3']
独立账户、摩擦与共享账本 K=20
XS_K20_N3_W20 ['G1', 'G2', 'G3']
XS_K20_N3_W25 ['G1', 'G2', 'G3']
XS_K20_N3_W30 ['G1', 'G2', 'G3']
只读复核通过 No-Go None
warning: could not open directory 'pytest-cache-files-6ymyqdi4/': Permission denied
warning: could not open directory 'pytest-cache-files-pjvz3_i0/': Permission denied
?? backtest/results_c2_crypto_xs3d_phase2.json
?? backtest/run_c2_crypto_xs3d_phase2.py
?? backtest/test_c2_crypto_xs3d_phase2.py
?? docs/c2_crypto_xs3d_phase2_stress_cert_20261222.md
?? docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/02_HANDOFF.md
?? docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/03_AUDIT_P1_R1.md
?? docs/dev_loop/20261222_c2_crypto_xs3d_phase2_prod_design/codex_session.json
5/5 未发现行尾空白
2385EF46E0CB39A90AE79E9442FFF372047D93AC1FCA286E9F946AA0E5B4FA79
B359AB0EEB5550FC6A29BDFF37C1D6460F56A92EB063E5579CEF8FA2D8854CB9
```

P1-1 已销项，未引入新的策略参数或会计假设。
