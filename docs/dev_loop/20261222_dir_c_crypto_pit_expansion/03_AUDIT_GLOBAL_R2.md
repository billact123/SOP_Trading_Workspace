# 全局架构师审计与返工单（第 2 轮 → 第 3 轮定向修复）

- **任务编号**：`20261222_dir_c_crypto_pit_expansion`（分支 `feat/dir-c-crypto-pit-expansion`，基线 `5871c24`，当前提交 `41d4f1d`）
- **审计依据**：老法师第 2 轮独立审查报告 [03_GLOBAL_REVIEW_ELDER_R2.md](03_GLOBAL_REVIEW_ELDER_R2.md)
- **返工轮纪律**：本轮**仅修复 1 项 `P1` 阻塞项（`P1-1`）**，严禁顺手修改 `P2-1..5` / `P3-1..2` 或重构无关代码，严禁改动任何既有认证脚本、生产文件或白名单之外的文件。

---

## 必须闭环的唯一阻塞项：`P1-1`（正成交量残柱被整体排除，导致真实持仓止损失效）

- **根因**：`backtest/run_dir_c_crypto_pit_expansion.py` 第 `67–71, 109, 246–258, 416–432` 行将完整 4H 足时要求同时用于过滤存量持仓的盘中保护订单撮合行情，导致真实 `OOS18` 中 `2020-12-21 12:00 UTC BTCUSDT` 正成交量短柱（`open=22646.70, high=22774.00, low=21815.00, close=22681.32, volume=14924.656327`，实际收柱 `13:47:20.521 UTC`，开盘前已生效止损价 `22264.017021`）被整体排除，三个候选中心（`C1A / C1B / C2`）均漏掉已经触发的 BTC 止损。
- **靶向修改要求**：
  1. 在 `backtest/run_dir_c_crypto_pit_expansion.py` 中分离三类行情口径：
     - **开盘可交易报价**：沿用 R1 仅用开盘已知信息，禁止引入当柱前视；
     - **盘中既有保护订单撮合行情**：**正成交量且 OHLC 合法的短柱**（`volume > 0`、合法正有限 OHLC 且 `low <= open/close <= high`）必须在其实际发生的交易区间内检查既有止损、止盈；
     - **收盘后完整指标行情**：继续禁止短柱计入完整日指标、推进移动止损或生成新信号。
  2. 保留首轮开盘前视修复与零量占位柱冻结规则（零量柱继续按原冻结规则处理）。
  3. 保持原生双基线（`BASE / BASE_A1`）最大绝对误差严格为 `0.0`，保持所有安全与红线约束。
  4. 在 `backtest/test_dir_c_crypto_pit_expansion.py` 中：
     - 新增真实 `OOS18` 回归测试，覆盖 `2020-12-21 12:00 UTC BTCUSDT` 在三个候选中心（`C1A / C1B / C2`）均于该正量短柱触发既有止损；
     - 校正原第 `241–260` 行将正量短柱与零量柱同等设为忽略盘中价格的测试断言，同时继续断言正量短柱不计入完整日指标、不推进移动止损、不生成新信号，且零量占位柱仍忽略盘中价格。
  5. 完整重算并更新 `backtest/results_dir_c_crypto_pit_expansion.json` 与 `docs/dir_c_crypto_pit_expansion_cert_20261222.md`（如实反映更新后的指标、机械红线判定与结论，禁止强凑旧结果），并将本轮改动与真实命令输出追加至 `02_HANDOFF.md`。

---

## 验收命令（完工后全部在宿主机实跑并追加至 `02_HANDOFF.md`）

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_dir_c_crypto_pit_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_c_crypto_pit_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_c_crypto_pit_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check 5871c24; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```
