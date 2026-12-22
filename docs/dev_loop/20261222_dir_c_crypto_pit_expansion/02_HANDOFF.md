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
