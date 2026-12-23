# 方向 C 阶段一第 1 轮交接单

2026-12-22 · 分支 `feat/dir-c-crypto-pit-expansion`

## 交付范围

已读根目录 `AGENTS.md` 和冻结版 `01_SPEC.md`。按规格书唯一标注的阶段一开展本地只读研究。只新增以下文件。

- `backtest/run_dir_c_crypto_pit_expansion.py` 实现独立回放、基线比对、判定、压测、报告生成和完整重算。
- `backtest/test_dir_c_crypto_pit_expansion.py` 覆盖真实双截断、合成账户边界、双轨门槛与独立篡改夹具。
- `backtest/results_dir_c_crypto_pit_expansion.json` 保存数据与抽样指纹、原始指标、参数网格和分轨结果。
- `docs/dir_c_crypto_pit_expansion_cert_20261222.md` 汇总中文认证结论、差值、敞口、压力与样本限制。
- `docs/dev_loop/20261222_dir_c_crypto_pit_expansion/02_HANDOFF.md` 记录本轮交付、命令、输出和假设。

## 实现假设和限制

- 原生及配对基线沿用洁净室六币的原始指标和结算方式。主段配对去掉 12 月 3 日残柱。候选使用严格完整日，缺日不补，累计 64 个有效日后按最近 30 个有效日排名。样本外文件中 2018 年以前的可用行情仅供预热。长样本按洁净室规则在 2021 年切换，两个区间独立起跑。
- C1 月初冻结名单，跨月挂单按新名单过滤。C2 的 v7 沿用主段 CORE6 和样本外 OOS6，横截面每日在有效日排名前十五中选币。按十四日收益样本标准差调整动量，以十四日平均真实波幅占比的倒数分配两侧权重。
- 候选按归整后的时间戳逐笔计入柱末现金流。v7 使用入场名义，横截面使用本柱收盘名义。无逐小时成交价时不插值。右端整点归旧仓，空头在正费率时收款。零量柱不触发常规交易，遇到共享熔断按末次有效价强平。
- C2 在前柱末确定下一柱新仓降档，内部调拨受五倍保证金口径下的闲置资金限制。横截面按共享子腿净值等分到期批次预算，批次之间不轧差。盘中最低权益按各币不利极值同时发生计算，属于压力估值。
- 赢家月份保留率按基线收益最高的前 5% 自然月向上取整，用合并加密同期月收益之和除以基线之和。相关系数使用自然日收益并剔除内部划转，休市美股记零。
- 34 币母池仍有幸存者偏差，样本外 10 币现货代理和合成费率不能代表完整永续市场。TONUSDT 全文件 1,056 根零量柱中有 975 根落在配对窗口。

## 本地实测

终端沙箱启动失败，改用工作区内的 Node 子进程调用本地 PowerShell。指定解释器可用。开启 UTF-8，禁写 Python 字节码与 pytest 缓存。没有联网抓取、修改生产配置、推送、打标签或部署。

预检首次合成账户断言失败，实际值 503.75，预期值 487.5。原因是期望值遗漏横截面空头已收资金费。修正测试使用调仓前实际权益后，定向回归输出为 `18 passed, 4 deselected in 0.39s`。正式验收如下。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
```

```powershell
& $py -m pytest backtest/test_dir_c_crypto_pit_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

退出码为 0。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.2.0, pluggy-1.7.0 -- D:\WORKING\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
rootdir: D:\WORKING\wt_dir_c_crypto_pit_expansion
collecting ... collected 22 items

backtest/test_dir_c_crypto_pit_expansion.py::test_native PASSED          [  4%]
backtest/test_dir_c_crypto_pit_expansion.py::test_complete_days PASSED   [  9%]
backtest/test_dir_c_crypto_pit_expansion.py::test_funding PASSED         [ 13%]
backtest/test_dir_c_crypto_pit_expansion.py::test_ton PASSED             [ 18%]
backtest/test_dir_c_crypto_pit_expansion.py::test_physical_prefix[2023-06-30] PASSED [ 22%]
backtest/test_dir_c_crypto_pit_expansion.py::test_physical_prefix[2024-12-31] PASSED [ 27%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[4-3] PASSED [ 31%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[6-5] PASSED [ 36%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[8-6] PASSED [ 40%]
backtest/test_dir_c_crypto_pit_expansion.py::test_leverage PASSED        [ 45%]
backtest/test_dir_c_crypto_pit_expansion.py::test_month_rollover PASSED  [ 50%]
backtest/test_dir_c_crypto_pit_expansion.py::test_cross_extremes_and_transfer PASSED [ 54%]
backtest/test_dir_c_crypto_pit_expansion.py::test_coupled_feedback_and_latch PASSED [ 59%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p0] PASSED [ 63%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p1] PASSED [ 68%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p2] PASSED [ 72%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p0] PASSED [ 77%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p1] PASSED [ 81%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p2] PASSED [ 86%]
backtest/test_dir_c_crypto_pit_expansion.py::test_invalid_and_mixed_tracks PASSED [ 90%]
backtest/test_dir_c_crypto_pit_expansion.py::test_scalar_and_sampling PASSED [ 95%]
backtest/test_dir_c_crypto_pit_expansion.py::test_verify_independent PASSED [100%]

============================= 22 passed in 31.59s =============================
```

```powershell
& $py backtest/run_dir_c_crypto_pit_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

退出码为 0。

```text
核验原生双基线
读取本地永续与样本外数据
认证 C1A_V7_PIT12_CORE
认证 C1B_V7_PIT12_RISKNORM
认证 C2_CRYPTO_V7_XS3D
已生成结果和中文报告
C1A_V7_PIT12_CORE 未通过
C1B_V7_PIT12_RISKNORM 未通过
C2_CRYPTO_V7_XS3D 未通过
```

```powershell
& $py backtest/run_dir_c_crypto_pit_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

退出码为 0。

```text
核验原生双基线
读取本地永续与样本外数据
认证 C1A_V7_PIT12_CORE
认证 C1B_V7_PIT12_RISKNORM
认证 C2_CRYPTO_V7_XS3D
完整重算一致，未覆盖留存结果
C1A_V7_PIT12_CORE 未通过
C1B_V7_PIT12_RISKNORM 未通过
C2_CRYPTO_V7_XS3D 未通过
```

复核前后 JSON 和报告的 SHA-256 及文件修改时间均相同。

- JSON 为 `25b7c1212788a942ee01084335e8d24b07f4d4d53cfced076c9fe15a2ea46f47`。
- 中文报告为 `32e863f21c3e1209746851521f8a3fcd4c1bcb3dacc4ed43181652cb5321b45a`。

```powershell
git diff --check main; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

退出码为 0。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```


```powershell
git status --short --untracked-files=all
```

退出码为 0。

```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
?? backtest/results_dir_c_crypto_pit_expansion.json
?? backtest/run_dir_c_crypto_pit_expansion.py
?? backtest/test_dir_c_crypto_pit_expansion.py
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/02_HANDOFF.md
?? docs/dir_c_crypto_pit_expansion_cert_20261222.md
```

Git 无权读取用户级忽略文件，两个命令均正常退出。由于差异检查不包含未跟踪文件，另外逐项比对新增路径并检查行尾空白和文件末尾换行。五个文件与白名单一致，没有修改其他已跟踪文件。

## 本轮结论

双基线复现最大绝对误差为 0.0。C1A、C1B、C2 均未在单一轨道满足全部七项条件。主段 C1A 与 C1B 的最高并发分别达到 6 和 8。C2 主段年化差为 +4.0774 个百分点，最大回撤差为 −3.6254 个百分点，样本外年化差为 −12.5265 个百分点。进攻轨未过第 1、2、3、7 条，防守轨未过第 1、2、3、4、6 条。独立复计 C2 邻点票数为进攻 9/11、防守 2/11。

共享抽样索引 SHA-256 为 `58052031e336d20e32b2defb21c2a04892edab2571a3869d986aae49aaefa29d`。两个池均使用 5,000 条路径，每条 1,825 天，块长 30 天，种子 20261213。

## 第四阶段第 2 轮定向返工（2026-12-22）

分支 `feat/dir-c-crypto-pit-expansion`，基线 `5871c24`，返工起点 `fc8d66b`。已完整阅读根目录 `AGENTS.md`、`01_SPEC.md`、`03_AUDIT_GLOBAL_R1.md` 和 `03_GLOBAL_REVIEW_ELDER_R1.md`。本轮仅处理 P1-1。P2-1 至 P2-3、P3-1 按原单保留。

### P1-1 修复与假设

- `backtest/run_dir_c_crypto_pit_expansion.py` 按开盘时间截取行情。候选 `cd.opens` 只记对齐时点的正有限开盘价，依据此前已确认的零量状态暂停交易。开盘盯市、月初调拨、到期横截面和挂单均用这个索引。入场序号取信号柱序号加一。跳空止损和开盘越过止盈价的判断独立于当柱最终行情，维持原有资金费和柱末记账顺序。
- `cd.idx4h` 仍只含足时、合法且正量的收柱。仅在收柱后据此更新指标、移动止损和生成新信号。完整日仍要求六柱全有效。零量只能事后确认，首根零量柱不追撤开盘成交，下一柱起暂停，恢复有效收柱后解除。该说明取代首轮对零量柱交易的笼统表述。
- 无有效收柱时按末次有效价盯市。横截面按旧数量计开盘跳空，再按调仓后数量从开盘价计至盯市价，避免重复计入跳空。如果回放中尚无有效收盘价，先用首个可用开盘价初始化。原生双基线保留原行情口径。
- `backtest/test_dir_c_crypto_pit_expansion.py` 新增下列 7 个测试实例，并同步原夹具的开盘报价。全量更新 `backtest/results_dir_c_crypto_pit_expansion.json` 和 `docs/dir_c_crypto_pit_expansion_cert_20261222.md`。本节追加到 `docs/dev_loop/20261222_dir_c_crypto_pit_expansion/02_HANDOFF.md`。

### 回归测试清单

| 用例 | 实测覆盖 |
|---|---|
| `test_oos18_pending`（3 个中心） | 前柱真实挂单在 2018-11-14 零时按 XLMUSDT 0.26121 成交（C1A、C1B），在 2019-11-13 零时按 BNBUSDT 20.97970 成交（三个中心）。均为 UTC，残柱未进入指标或新信号。 |
| `test_oos18_due_batches` | 2018-11-14、2019-03-12、05-15、08-15、11-13、11-25、2020-04-25、06-28 共 8 日，C2 仅更新到期批次，六币实际名义权重与目标一致。 |
| `test_oos18_open_invariance` | 固定 2019-11-13 以前历史和十币零时开盘价。真实两小时残柱与足时对照，以及逐项篡改高、低、收、成交量和收柱时间的重放，BNBUSDT 成交记录、开盘价、目标权重及到期批次数量完全相同。 |
| `test_incomplete_position_marks`（2 个开盘价） | 零量柱和短柱分别验证开盘跳空退出、未跳空时不采信异常低价及横截面盯市守恒。原 `test_ton` 加验首次零量与后续冻结的边界。 |

### 全量重算前后

以下各项均为相对 BASE_A1 的差值，单位为百分点，旧值取自 `fc8d66b`。年化差和最大回撤差仅在展示时舍入。

| 中心 | 窗口 | 原年化差 | 原回撤差 | 新年化差 | 新回撤差 |
|---|---|---:|---:|---:|---:|
| C1A | 主段 | -14.0441 | +13.2507 | -14.0441 | +13.2507 |
| C1A | OOS18 | +25.6910 | +3.5327 | +23.3565 | +3.5327 |
| C1A | Q4_89 | -0.1826 | +1.9908 | -0.4097 | +1.9908 |
| C1A | PIT_89 | +0.2113 | +1.8518 | -0.0147 | +1.8518 |
| C1B | 主段 | -17.0098 | +10.3868 | -17.0098 | +10.3868 |
| C1B | OOS18 | -3.0081 | +0.4848 | -5.3313 | +0.4848 |
| C1B | Q4_89 | -3.5070 | +1.1756 | -3.7513 | +1.1756 |
| C1B | PIT_89 | -3.3181 | +1.5290 | -3.5636 | +1.5290 |
| C2 | 主段 | +4.0774 | -3.6254 | +4.0774 | -3.6254 |
| C2 | OOS18 | -12.5265 | -5.9440 | -12.7879 | -5.6300 |
| C2 | Q4_89 | -0.1449 | -1.0776 | -0.1734 | -1.0742 |
| C2 | PIT_89 | -0.3388 | -0.3901 | +0.1913 | -0.3909 |

- 样本外 v7 交易数依次由 644、689、401 增至 646、691、402，C2 横截面交易数由 6,735 增至 6,794。三个中心样本外熔断仍为零。BNBUSDT 成交名义基于修复后的连续账户，不能直接套用首轮审查按旧账户单点复演的金额。
- 三个中心仍均未通过。C1A、C1B 双轨各七条均未过。C2 进攻未过第 1、2、3、7 条，防守未过第 1、2、3、4、6 条，邻点仍为 9/11 和 2/11。两个原生基线各六项最大绝对误差均为 0.0。主段、5.9 年联合、参数网格、压力测试、201 份原始输入指纹与抽样索引均未变。
- 指定解释器使用 NumPy 2.5.5。与旧结果相比，C2 另有 29 个相关系数末位变化，最大绝对差为 `2.7755575615628914e-16`，与 P2-1 已知差异一致。没有改动计算方式、放宽核验或回填旧数字。

### 本轮验收环境

首次按默认临时目录运行，退出码 1，输出摘要为 `26 passed, 3 errors in 19.57s`。两个物理截断用例和独立篡改用例在创建 `tmp_path` 时遇到 `PermissionError: [WinError 5]`。指定独立临时目录重试也遇到权限错误，沙箱外运行请求返回 `approval request failed`。最终在系统临时区提供按用例隔离的 `tmp_path`，只替换目录创建方式，使用实际磁盘读写，全部断言均执行。临时夹具和对应数据已清理。失败重试中 Windows 路径分隔符被 pytest 参数解析移除，在工作树根部留下一个拒绝访问的临时目录。非递归清理被拒，提权审批请求失败，目录名见下方状态输出。

以下为本轮命令使用的环境设置。仅测试命令使用临时夹具。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
$env:PYTHONUTF8='1'; $env:PYTHONDONTWRITEBYTECODE='1'; $env:PYTEST_ADDOPTS='-p no:cacheprovider'
$testTemp = Join-Path $env:TEMP ('dir_c_' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testTemp | Out-Null
$env:PYTHONPATH = $testTemp
$env:PYTEST_ADDOPTS += ' -p no:tmpdir -p pit_temp_fixture'
@'
from pathlib import Path
from uuid import uuid4
import pytest, shutil

@pytest.fixture
def tmp_path():
    path = Path(__file__).parent / uuid4().hex
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path)
'@ | Set-Content -LiteralPath (Join-Path $testTemp 'pit_temp_fixture.py') -Encoding ASCII
```

### 五条验收命令与实测输出

```powershell
& $py -m pytest backtest/test_dir_c_crypto_pit_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

退出码为 0。

```text
============================= test session starts =============================
platform win32 -- Python 3.12.15, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
rootdir: C:\Users\billl\.gemini\antigravity\scratch\wt_dir_c_crypto_pit_expansion
collecting ... collected 29 items

backtest/test_dir_c_crypto_pit_expansion.py::test_native PASSED          [  3%]
backtest/test_dir_c_crypto_pit_expansion.py::test_complete_days PASSED   [  6%]
backtest/test_dir_c_crypto_pit_expansion.py::test_funding PASSED         [ 10%]
backtest/test_dir_c_crypto_pit_expansion.py::test_ton PASSED             [ 13%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_pending[plan0] PASSED [ 17%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_pending[plan1] PASSED [ 20%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_pending[plan2] PASSED [ 24%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_due_batches PASSED [ 27%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_open_invariance PASSED [ 31%]
backtest/test_dir_c_crypto_pit_expansion.py::test_physical_prefix[2023-06-30] PASSED [ 34%]
backtest/test_dir_c_crypto_pit_expansion.py::test_physical_prefix[2024-12-31] PASSED [ 37%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[4-3] PASSED [ 41%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[6-5] PASSED [ 44%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[8-6] PASSED [ 48%]
backtest/test_dir_c_crypto_pit_expansion.py::test_leverage PASSED        [ 51%]
backtest/test_dir_c_crypto_pit_expansion.py::test_incomplete_position_marks[90.0] PASSED [ 55%]
backtest/test_dir_c_crypto_pit_expansion.py::test_incomplete_position_marks[102.0] PASSED [ 58%]
backtest/test_dir_c_crypto_pit_expansion.py::test_month_rollover PASSED  [ 62%]
backtest/test_dir_c_crypto_pit_expansion.py::test_cross_extremes_and_transfer PASSED [ 65%]
backtest/test_dir_c_crypto_pit_expansion.py::test_coupled_feedback_and_latch PASSED [ 68%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p0] PASSED [ 72%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p1] PASSED [ 75%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p2] PASSED [ 79%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p0] PASSED [ 82%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p1] PASSED [ 86%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p2] PASSED [ 89%]
backtest/test_dir_c_crypto_pit_expansion.py::test_invalid_and_mixed_tracks PASSED [ 93%]
backtest/test_dir_c_crypto_pit_expansion.py::test_scalar_and_sampling PASSED [ 96%]
backtest/test_dir_c_crypto_pit_expansion.py::test_verify_independent PASSED [100%]

============================= 29 passed in 33.18s =============================
```

```powershell
& $py backtest/run_dir_c_crypto_pit_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

退出码为 0。

```text
核验原生双基线
读取本地永续与样本外数据
认证 C1A_V7_PIT12_CORE
认证 C1B_V7_PIT12_RISKNORM
认证 C2_CRYPTO_V7_XS3D
已生成结果和中文报告
C1A_V7_PIT12_CORE 未通过
C1B_V7_PIT12_RISKNORM 未通过
C2_CRYPTO_V7_XS3D 未通过
```

```powershell
& $py backtest/run_dir_c_crypto_pit_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

退出码为 0。

```text
核验原生双基线
读取本地永续与样本外数据
认证 C1A_V7_PIT12_CORE
认证 C1B_V7_PIT12_RISKNORM
认证 C2_CRYPTO_V7_XS3D
完整重算一致，未覆盖留存结果
C1A_V7_PIT12_CORE 未通过
C1B_V7_PIT12_RISKNORM 未通过
C2_CRYPTO_V7_XS3D 未通过
```

独立复核前后两份文件的修改时间与 SHA-256 均相同。另已将 JSON 中的结果重新渲染为报告，全文一致。

- JSON 为 `e3688b2498d6b3b5882ca127f9166e046f4530ed0e66d35115917e9e8cf651a0`。
- 报告为 `062b87da2f8e944f2788bcd11f41964579138e08257e7abad8b95848836f3269`。

```powershell
git diff --check 5871c24; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

退出码为 0。

```text
warning: in the working copy of 'backtest/results_dir_c_crypto_pit_expansion.json', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dir_c_crypto_pit_expansion_cert_20261222.md', LF will be replaced by CRLF the next time Git touches it
```

```powershell
git status --short --untracked-files=all
```

退出码为 0。

```text
warning: could not open directory 'UsersbilllAppDataLocalTempdir-c-pit-3971de66efc14d158b0582a210549642/': Permission denied
 M backtest/results_dir_c_crypto_pit_expansion.json
 M backtest/run_dir_c_crypto_pit_expansion.py
 M backtest/test_dir_c_crypto_pit_expansion.py
 M docs/dev_loop/20261222_dir_c_crypto_pit_expansion/02_HANDOFF.md
 M docs/dir_c_crypto_pit_expansion_cert_20261222.md
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/03_AUDIT_GLOBAL_R1.md
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/03_GLOBAL_REVIEW_ELDER_R1.md
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/codex_elder_session.json
```

换行提示来自生成器写入的 LF。与返工起点相比，已跟踪改动仅五个白名单文件。两份审查单和 `codex_elder_session.json` 在返工前即为未跟踪文件，均未改动或暂存。本轮未提交、推送、打标签、写入生产配置或触发交易。

## 第三轮定向返工（2026-12-23）

依据同目录的 [架构师第 2 轮返工单](03_AUDIT_GLOBAL_R2.md) 与 [老法师第 2 轮独立审查](03_GLOBAL_REVIEW_ELDER_R2.md)，返工起点为 `41d4f1d`。本轮无 P0，仅处理 P1-1。审计单明确排除 P2-1 至 P2-5、P3-1 至 P3-2，未调整资金费顺序、横截面压力估值等口径。

### P1-1 正成交量短柱漏触发既有保护单

- `backtest/run_dir_c_crypto_pit_expansion.py` 保留原有开盘报价与停牌状态判断。对齐四小时起点、实际收柱早于足时终点的短柱，只有成交量为正且有限、开高低收均为正有限值且高低价包住开收价时，才将其用于盘中既有止损和止盈撮合。跳空仍优先。四小时行情无法给出首次触价的精确时刻，短柱盘中退出以实际收柱时间记账。
- 完整四小时指标、完整日、移动止损和新信号仍排除短柱。零量占位柱忽略盘中价格，沿用原冻结和恢复规则。原生双基线沿用各自原始行情。
- `backtest/test_dir_c_crypto_pit_expansion.py` 新增真实三中心 BTC 回归、多空止盈、无效短柱和收盘动作检查。原持仓测试区分正量短柱触发止损与零量柱冻结，并保留跳空和横截面估值断言。

修复前在原回放上执行新增的三项 BTC 用例，三个退出时间均为 `1609113599999`（12 月 27 日），断言失败。修复后复跑短柱及持仓测试，结果如下。

```text
====================== 9 passed, 27 deselected in 1.99s =======================
```

独立回放三中心，筛选 2020-12-15 04:00 UTC 开仓的 BTCUSDT 多头。2020-12-21 12:00 UTC 柱最低价 21,815，跌破既有止损。下列成交字段依次为退出原因、实际收柱毫秒时间戳（13:47:20.521 UTC）、滑点前止损价和含滑点退出价。

```text
CrBar4H(open_ms=1608552000000, close_ms=1608558440521, open=22646.7, high=22774.0, low=21815.0, close=22681.32, volume=14924.656327, utc_key=20201221, date_str='2020-12-21', is_wknd=False)
C1A_V7_PIT12_CORE [('SL_HIT', 1608558440521, 22264.017020734773, 22219.488986693304)]
C1B_V7_PIT12_RISKNORM [('SL_HIT', 1608558440521, 22264.017020734773, 22219.488986693304)]
C2_CRYPTO_V7_XS3D [('SL_HIT', 1608558440521, 22264.017020734773, 22219.488986693304)]
```

### 全量验收

在宿主机 PowerShell 使用指定虚拟环境。首次复现时本地 pytest 缓存目录拒绝写入，验收时仅关闭缓存插件和字节码写入，所有测试均实际运行。

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_ADDOPTS = '-p no:cacheprovider'
```


```powershell
& $py -m pytest backtest/test_dir_c_crypto_pit_expansion.py -v -rs
```

退出码为 0。
```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.2.0, pluggy-1.7.0 -- D:\WORKING\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
rootdir: D:\WORKING\wt_dir_c_crypto_pit_expansion
collecting ... collected 36 items

backtest/test_dir_c_crypto_pit_expansion.py::test_native PASSED          [  2%]
backtest/test_dir_c_crypto_pit_expansion.py::test_complete_days PASSED   [  5%]
backtest/test_dir_c_crypto_pit_expansion.py::test_funding PASSED         [  8%]
backtest/test_dir_c_crypto_pit_expansion.py::test_ton PASSED             [ 11%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_pending[plan0] PASSED [ 13%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_pending[plan1] PASSED [ 16%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_pending[plan2] PASSED [ 19%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_due_batches PASSED [ 22%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_btc_short_bar_stop[plan0] PASSED [ 25%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_btc_short_bar_stop[plan1] PASSED [ 27%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_btc_short_bar_stop[plan2] PASSED [ 30%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_open_invariance PASSED [ 33%]
backtest/test_dir_c_crypto_pit_expansion.py::test_physical_prefix[2023-06-30] PASSED [ 36%]
backtest/test_dir_c_crypto_pit_expansion.py::test_physical_prefix[2024-12-31] PASSED [ 38%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[4-3] PASSED [ 41%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[6-5] PASSED [ 44%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[8-6] PASSED [ 47%]
backtest/test_dir_c_crypto_pit_expansion.py::test_leverage PASSED        [ 50%]
backtest/test_dir_c_crypto_pit_expansion.py::test_incomplete_position_marks[90.0] PASSED [ 52%]
backtest/test_dir_c_crypto_pit_expansion.py::test_incomplete_position_marks[102.0] PASSED [ 55%]
backtest/test_dir_c_crypto_pit_expansion.py::test_short_bar_take_profit[1] PASSED [ 58%]
backtest/test_dir_c_crypto_pit_expansion.py::test_short_bar_take_profit[-1] PASSED [ 61%]
backtest/test_dir_c_crypto_pit_expansion.py::test_short_bar_no_close_actions PASSED [ 63%]
backtest/test_dir_c_crypto_pit_expansion.py::test_invalid_short_bar PASSED [ 66%]
backtest/test_dir_c_crypto_pit_expansion.py::test_month_rollover PASSED  [ 69%]
backtest/test_dir_c_crypto_pit_expansion.py::test_cross_extremes_and_transfer PASSED [ 72%]
backtest/test_dir_c_crypto_pit_expansion.py::test_coupled_feedback_and_latch PASSED [ 75%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p0] PASSED [ 77%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p1] PASSED [ 80%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p2] PASSED [ 83%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p0] PASSED [ 86%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p1] PASSED [ 88%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p2] PASSED [ 91%]
backtest/test_dir_c_crypto_pit_expansion.py::test_invalid_and_mixed_tracks PASSED [ 94%]
backtest/test_dir_c_crypto_pit_expansion.py::test_scalar_and_sampling PASSED [ 97%]
backtest/test_dir_c_crypto_pit_expansion.py::test_verify_independent PASSED [100%]

============================= 36 passed in 38.92s =============================
```

```powershell
& $py backtest/run_dir_c_crypto_pit_expansion.py
```

退出码为 0。
```text
核验原生双基线
读取本地永续与样本外数据
认证 C1A_V7_PIT12_CORE
认证 C1B_V7_PIT12_RISKNORM
认证 C2_CRYPTO_V7_XS3D
已生成结果和中文报告
C1A_V7_PIT12_CORE 未通过
C1B_V7_PIT12_RISKNORM 未通过
C2_CRYPTO_V7_XS3D 未通过
```

```powershell
& $py backtest/run_dir_c_crypto_pit_expansion.py --verify
```

退出码为 0。
```text
核验原生双基线
读取本地永续与样本外数据
认证 C1A_V7_PIT12_CORE
认证 C1B_V7_PIT12_RISKNORM
认证 C2_CRYPTO_V7_XS3D
完整重算一致，未覆盖留存结果
C1A_V7_PIT12_CORE 未通过
C1B_V7_PIT12_RISKNORM 未通过
C2_CRYPTO_V7_XS3D 未通过
```

独立复核前后两份文件的修改时间与 SHA-256 均保持不变。

- JSON 为 `9a45111a83fa2dd7a2f969549fe9792bb7affbeb474f5f2bb94a0459fc9aa1e6`。
- 中文报告为 `7f36db38a4634c8a4c18a1a793177501ef2f1edb95937a7e20214d5242eaf7f7`。

### 重算结果和认证结论

完整更新 `backtest/results_dir_c_crypto_pit_expansion.json` 与 `docs/dir_c_crypto_pit_expansion_cert_20261222.md`。表内联合年化差均相对 BASE_A1，单位为百分点。

| 中心 | 原 OOS18 年化 | 修复后 OOS18 年化 | Q4_89 年化差 | PIT_89 年化差 | 进攻未过红线 | 防守未过红线 |
|---|---:|---:|---:|---:|---|---|
| C1A | 124.1235% | 119.5721% | -0.8303 | -0.4278 | 1、2、3、4、5、6、7 | 1、2、3、4、5、6、7 |
| C1B | 95.4357% | 92.2762% | -4.0017 | -4.2721 | 1、2、3、4、5、6、7 | 1、2、3、4、5、6、7 |
| C2 | 87.9791% | 85.0470% | -0.4070 | -0.0988 | 1、2、3、7 | 1、2、3、4、6 |

C2 的 PIT_89 年化差从 +0.1913 降至 -0.0988 个百分点，进攻型第 1 条的该子条件由通过变为失败。第 1 条整体原已失败，三个中心最终仍均未通过认证。

与返工前相比，201 份原始数据指纹、共享抽样指纹、主段指标和两条原生基线均未变化。C2 相关矩阵与旧文件最大绝对差约为 2.78×10⁻¹⁶，未影响展示值和判定。本轮未改动 P2-1 所指的计算方式。宿主机指定解释器为 Python 3.12.10，NumPy 2.5.5。

另从 JSON 重新渲染报告，复查双基线与两轨红线。实测输出如下。

```text
报告重新渲染与留存文件逐字节一致
BASE 6 0.0
BASE_A1 6 0.0
三个中心的进攻、防守各七条红线与最终判定复算一致
```

### 工作区检查

```powershell
git diff --check 5871c24
```

退出码为 0。
```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: in the working copy of 'backtest/results_dir_c_crypto_pit_expansion.json', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dir_c_crypto_pit_expansion_cert_20261222.md', LF will be replaced by CRLF the next time Git touches it
```

```powershell
git diff --check main
```

退出码为 0。
```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: in the working copy of 'backtest/results_dir_c_crypto_pit_expansion.json', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dir_c_crypto_pit_expansion_cert_20261222.md', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dir_c_crypto_pit_expansion_cert_20261222.md', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'backtest/results_dir_c_crypto_pit_expansion.json', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'docs/dir_c_crypto_pit_expansion_cert_20261222.md', LF will be replaced by CRLF the next time Git touches it
```

```powershell
git status --short --untracked-files=all
```

退出码为 0。
```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
 M backtest/results_dir_c_crypto_pit_expansion.json
 M backtest/run_dir_c_crypto_pit_expansion.py
 M backtest/test_dir_c_crypto_pit_expansion.py
 M docs/dev_loop/20261222_dir_c_crypto_pit_expansion/02_HANDOFF.md
 M docs/dir_c_crypto_pit_expansion_cert_20261222.md
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/03_AUDIT_GLOBAL_R2.md
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/codex_session.json
```

两次差异检查均通过。Git 提示全局忽略文件无读取权限，另有两份生成文件的 LF 转 CRLF 提示。相对返工起点仅修改白名单内五个文件。未跟踪的 `03_AUDIT_GLOBAL_R2.md` 和 `codex_session.json` 在本轮开始前已存在，均未更改。未提交、推送、打标签或远程部署，未改动生产文件、原始行情或既有认证脚本。

## 第四轮定向返工（2026-12-23）

已完整阅读 [架构师第三轮返工单](03_AUDIT_GLOBAL_R3.md) 和 [老法师第三轮独立审查](03_GLOBAL_REVIEW_ELDER_R3.md)。返工起点为 `4dfddfa`。本轮无 P0，仅处理 P1-1，按返工单保留 P2-1 至 P2-7、P3-1 至 P3-2。

### P1-1 补齐 C2 样本外盘中最低权益门禁

- `backtest/run_dir_c_crypto_pit_expansion.py` 的 `redlines()` 在进攻、防守两轨的第 2 条红线中均调用 `safe(o)`。C2 主段、样本外和高摩擦场景共用同一检查。横截面子腿与合并账户的盘中最低权益比例必须同时严格大于 20%。
- `safe()` 对 `min_xs` 和 `min_total` 分别验证，要求两个字段均存在、为有限整数或浮点数，并排除布尔值。保留原有全局非有限值检查和 C1A、C1B 口径。
- `backtest/test_dir_c_crypto_pit_expansion.py` 增加 11 项定向回归。两轨分别检查两个字段，另一字段固定为 0.5。验证 `0.20000000000000004` 通过，`0.20`、`0.19999999999999998`、缺键、`None`、两种顺序的 `NaN`、正负无穷、两种布尔值及数字字符串均被拒绝。另核对主段与高摩擦的布尔值拒绝、C1A 与 C1B 在低值或缺键下的判定不变。

### 修复前后定向实测

在指定宿主机虚拟环境中使用 Python 3.12.10、NumPy 2.5.5。仅对进程关闭字节码写入和 pytest 缓存插件，临时文件测试按原用例运行。

```powershell
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUNBUFFERED = '1'
$env:PYTEST_ADDOPTS = '-p no:cacheprovider'
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
```

以下定向命令在修复前后各执行一次。

```powershell
& $py -m pytest backtest/test_dir_c_crypto_pit_expansion.py -k 'equity_gate or equity_type_checks or intrabar_recovery' -q --tb=short
```

修复前退出码为 1。原始 CSV 延伸至 2021 年，压力测试已按目标时间戳定位样本外末柱。以下为定位修正后、判定器仍为旧版时的输出摘要。

```text
FAILED backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_equity_gate[min_xs-False]
FAILED backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_equity_gate[min_xs-True]
FAILED backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_equity_gate[min_total-False]
FAILED backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_equity_gate[min_total-True]
FAILED backtest/test_dir_c_crypto_pit_expansion.py::test_c2_equity_type_checks[False]
FAILED backtest/test_dir_c_crypto_pit_expansion.py::test_c2_equity_type_checks[True]
FAILED backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_intrabar_recovery
7 failed, 4 passed, 36 deselected in 2.87s
```

修复后退出码为 0。

```text
...........                                                              [100%]
11 passed, 36 deselected in 2.71s
```

### XLMUSDT 盘中压力复演

仅在内存中把 2020-12-31 20:00 UTC 的 XLMUSDT 最高价由 0.12887 改为开盘价 0.12630 的 8 倍，其余字段保持原值。XS 最低权益由 84.8035% 跌至 13.4804%，合并账户仍为 73.7877%。全部 6,576 根柱末权益与原回放逐点相同，熔断次数均为零。将两项实测最低权益注入其余条件合格的夹具时，两轨均只在第 2 条被拒绝。该极端最高价为合成压力情景。

以下是独立回放与留存文件核对输出。原始组和压力组的通过状态仅指上述夹具。

```text
original min_xs 0.8480347641202407 min_total 0.8192614271276148 trips 0
stress min_xs 0.13480394388660913 min_total 0.7378769046290129 trips 0
identical 4h closing equity: 6576
attack original [True, True, True, True, True, True, True] True
attack stress [True, False, True, True, True, True, True] False
defense original [True, True, True, True, True, True, True] True
defense stress [True, False, True, True, True, True, True] False
report byte match
BASE 6 0.0
BASE_A1 6 0.0
```

### 全量验收

```powershell
& $py -m pytest backtest/test_dir_c_crypto_pit_expansion.py -v -rs
```

退出码为 0。
```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.2.0, pluggy-1.7.0 -- D:\WORKING\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe
rootdir: D:\WORKING\wt_dir_c_crypto_pit_expansion
collecting ... collected 47 items

backtest/test_dir_c_crypto_pit_expansion.py::test_native PASSED          [  2%]
backtest/test_dir_c_crypto_pit_expansion.py::test_complete_days PASSED   [  4%]
backtest/test_dir_c_crypto_pit_expansion.py::test_funding PASSED         [  6%]
backtest/test_dir_c_crypto_pit_expansion.py::test_ton PASSED             [  8%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_pending[plan0] PASSED [ 10%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_pending[plan1] PASSED [ 12%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_pending[plan2] PASSED [ 14%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_due_batches PASSED [ 17%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_btc_short_bar_stop[plan0] PASSED [ 19%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_btc_short_bar_stop[plan1] PASSED [ 21%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_btc_short_bar_stop[plan2] PASSED [ 23%]
backtest/test_dir_c_crypto_pit_expansion.py::test_oos18_open_invariance PASSED [ 25%]
backtest/test_dir_c_crypto_pit_expansion.py::test_physical_prefix[2023-06-30] PASSED [ 27%]
backtest/test_dir_c_crypto_pit_expansion.py::test_physical_prefix[2024-12-31] PASSED [ 29%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[4-3] PASSED [ 31%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[6-5] PASSED [ 34%]
backtest/test_dir_c_crypto_pit_expansion.py::test_real_slots[8-6] PASSED [ 36%]
backtest/test_dir_c_crypto_pit_expansion.py::test_leverage PASSED        [ 38%]
backtest/test_dir_c_crypto_pit_expansion.py::test_incomplete_position_marks[90.0] PASSED [ 40%]
backtest/test_dir_c_crypto_pit_expansion.py::test_incomplete_position_marks[102.0] PASSED [ 42%]
backtest/test_dir_c_crypto_pit_expansion.py::test_short_bar_take_profit[1] PASSED [ 44%]
backtest/test_dir_c_crypto_pit_expansion.py::test_short_bar_take_profit[-1] PASSED [ 46%]
backtest/test_dir_c_crypto_pit_expansion.py::test_short_bar_no_close_actions PASSED [ 48%]
backtest/test_dir_c_crypto_pit_expansion.py::test_invalid_short_bar PASSED [ 51%]
backtest/test_dir_c_crypto_pit_expansion.py::test_month_rollover PASSED  [ 53%]
backtest/test_dir_c_crypto_pit_expansion.py::test_cross_extremes_and_transfer PASSED [ 55%]
backtest/test_dir_c_crypto_pit_expansion.py::test_coupled_feedback_and_latch PASSED [ 57%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p0] PASSED [ 59%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p1] PASSED [ 61%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[True-p2] PASSED [ 63%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p0] PASSED [ 65%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p1] PASSED [ 68%]
backtest/test_dir_c_crypto_pit_expansion.py::test_thresholds[False-p2] PASSED [ 70%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_equity_gate[min_xs-False] PASSED [ 72%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_equity_gate[min_xs-True] PASSED [ 74%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_equity_gate[min_total-False] PASSED [ 76%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_equity_gate[min_total-True] PASSED [ 78%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c2_equity_type_checks[False] PASSED [ 80%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c2_equity_type_checks[True] PASSED [ 82%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c1_oos_ignores_equity_gate[False-plan0] PASSED [ 85%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c1_oos_ignores_equity_gate[False-plan1] PASSED [ 87%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c1_oos_ignores_equity_gate[True-plan0] PASSED [ 89%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c1_oos_ignores_equity_gate[True-plan1] PASSED [ 91%]
backtest/test_dir_c_crypto_pit_expansion.py::test_c2_oos_intrabar_recovery PASSED [ 93%]
backtest/test_dir_c_crypto_pit_expansion.py::test_invalid_and_mixed_tracks PASSED [ 95%]
backtest/test_dir_c_crypto_pit_expansion.py::test_scalar_and_sampling PASSED [ 97%]
backtest/test_dir_c_crypto_pit_expansion.py::test_verify_independent PASSED [100%]

============================= 47 passed in 40.28s =============================
```

```powershell
& $py backtest/run_dir_c_crypto_pit_expansion.py --verify
```

退出码为 0。
```text
核验原生双基线
读取本地永续与样本外数据
认证 C1A_V7_PIT12_CORE
认证 C1B_V7_PIT12_RISKNORM
认证 C2_CRYPTO_V7_XS3D
完整重算一致，未覆盖留存结果
C1A_V7_PIT12_CORE 未通过
C1B_V7_PIT12_RISKNORM 未通过
C2_CRYPTO_V7_XS3D 未通过
```

独立重算通过。两套原生基线各六项最大绝对误差均为 `0.0`。中文报告重新渲染后逐字节一致。下列文件的修改时间与 SHA-256 在本轮前后均未变化。

- 认证 JSON 为 `9a45111a83fa2dd7a2f969549fe9792bb7affbeb474f5f2bb94a0459fc9aa1e6`。
- 中文报告 为 `7f36db38a4634c8a4c18a1a793177501ef2f1edb95937a7e20214d5242eaf7f7`。
- XLMUSDT 原始行情 为 `58a2beb7916d8629a7291b289680c04c4c76740f2f602baa5f12b63919de7e51`。

```powershell
git diff --check 5871c24
```

退出码为 0。
```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

```powershell
git diff --check main
```

退出码为 0。
```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
```

```powershell
git status --short --untracked-files=all
```

退出码为 0。
```text
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
warning: unable to access 'C:\Users\AKK/.config/git/ignore': Permission denied
 M backtest/run_dir_c_crypto_pit_expansion.py
 M backtest/test_dir_c_crypto_pit_expansion.py
 M docs/dev_loop/20261222_dir_c_crypto_pit_expansion/02_HANDOFF.md
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/03_AUDIT_GLOBAL_R3.md
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/03_GLOBAL_REVIEW_ELDER_R3.md
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/codex_elder_session.json
?? docs/dev_loop/20261222_dir_c_crypto_pit_expansion/codex_session.json
```

Git 提示用户级忽略文件无读取权限，检查均正常退出。工作区仅修改本任务认证脚本、回归测试与交接单。两份 R3 审查文件和两个会话文件均为返工前已有的未跟踪文件，未改动。

P1-1 已修复。留存真实样本外最低权益高于门槛，三个中心仍均未通过认证。本轮未提交、推送、打标签、远程部署或改动生产文件。
