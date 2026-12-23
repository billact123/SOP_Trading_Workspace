# 全局架构师审计与返工单（第 1 轮 → 第 2 轮定向修复）

- **任务编号**：`20261222_dir_c_crypto_pit_expansion`（分支 `feat/dir-c-crypto-pit-expansion`，基线 `5871c24`，当前提交 `fc8d66b`）
- **审计依据**：老法师第 1 轮独立审查报告 [03_GLOBAL_REVIEW_ELDER_R1.md](03_GLOBAL_REVIEW_ELDER_R1.md)
- **返工轮纪律**：本轮**仅修复 1 项 `P1` 阻塞项（`P1-1`）**，严禁顺手修改 `P2-1..3` / `P3-1` 或重构无关代码，严禁改动任何既有认证脚本、生产文件或白名单之外的文件。

---

## 必须闭环的唯一阻塞项：`P1-1`（消除当柱最终完整性前视偏差）

- **根因**：`backtest/run_dir_c_crypto_pit_expansion.py` 第 `67–71, 106–110, 259–270, 361–389` 行中，`coin()` 提前过滤了所有未通过 `valid()`（要求本柱最终足时 4H、合法 OHLC 与正成交量）的柱子，导致 `replay()` 在当柱 `00:00` 开盘撮合挂单与横截面到期调仓时使用了当柱收盘后才能确认的信息（`OOS18` 中已复现 `2018-11-14 00:00 XLMUSDT`、`2019-11-13 00:00 BNBUSDT` 被错误跳过，以及 `C2` 样本外 8 个实际调仓日全部被跳过）。
- **靶向修改要求**：
  1. 分离**开盘可交易行情索引**（仅依据开盘时刻已知信息：合法正有限 `open` 价与此前已确认状态/完整日指标）与**收盘后完整指标索引**（仅在收柱后确认足时 4H、最终成交量与合法完整 OHLC，用于推进完整日指标与新信号生成）。
  2. 开盘挂单撮合、横截面到期调仓、以及持仓遇到非完整/零量柱的处理均不得使用当柱收盘后才能知道的 `high/low/close/volume/duration`。
  3. 保持原生双基线（`BASE / BASE_A1`）最大绝对误差严格为 `0.0`，保持所有安全与红线约束。
  4. 在 `backtest/test_dir_c_crypto_pit_expansion.py` 新增真实 `OOS18` 残柱回归测试，覆盖：
     - `2018-11-14 00:00 XLMUSDT`、`2019-11-13 00:00 BNBUSDT` 开盘挂单不再被未来柱完整性跳过；
     - 固定历史和当柱 `open`、篡改当柱后续 `high/low/close/volume/close_time` 时，开盘目标权重与成交价保持不变；
     - `C2` 横截面在真实 `OOS18` 残柱日正常执行到期调仓。
  5. 完整重算并更新 `backtest/results_dir_c_crypto_pit_expansion.json` 与 `docs/dir_c_crypto_pit_expansion_cert_20261222.md`（若任何中心结论或数字变化须如实反映，禁止强凑旧结果）。

---

## 验收命令（完工后追加至 `02_HANDOFF.md`）

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_dir_c_crypto_pit_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_c_crypto_pit_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_c_crypto_pit_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check 5871c24; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```
