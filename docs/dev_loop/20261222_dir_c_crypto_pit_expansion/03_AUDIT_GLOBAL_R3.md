# 全局架构师审计与返工单（第 3 轮 → 第 4 轮定向修复）

- **任务编号**：`20261222_dir_c_crypto_pit_expansion`（分支 `feat/dir-c-crypto-pit-expansion`，基线 `5871c24`，当前提交 `4dfddfa`）
- **审计依据**：老法师第 3 轮独立审查报告 [03_GLOBAL_REVIEW_ELDER_R3.md](03_GLOBAL_REVIEW_ELDER_R3.md)
- **返工轮纪律**：本轮**仅修复 1 项 `P1` 阻塞项（`P1-1`）**，严禁顺手修改 `P2-1..7` / `P3-1..2` 或重构无关代码，严禁改动任何既有认证脚本、生产文件或白名单之外的文件。

---

## 必须闭环的唯一阻塞项：`P1-1`（`C2` 样本外 `OOS18` 盘中最低权益硬门禁漏判及非有限值防护）

- **根因**：`backtest/run_dir_c_crypto_pit_expansion.py` 第 648 行 `redlines()` 对 `C2` 样本外 `OOS18` 门禁遗漏了 `safe(o)`（`01_SPEC.md:50` 规定 `C2` 每根 4H 柱盘中最低权益硬门禁 `> 20%`，未豁免样本外）；且原第 633 行 `min(x["candidate"]["min_xs"], x["candidate"]["min_total"]) > .2` 存在 Python `min(0.5, float("nan")) == 0.5` 与 `inf`/`bool` 穿透风险。
- **靶向修改要求**：
  1. 修改 `backtest/run_dir_c_crypto_pit_expansion.py`：
     - 第 648 行补充 `and safe(o)`：
       `o["trips"] <= 0 and safe(o) and (improved(o) if defensive else o["cagr"] >= 0 and o["mdd"] <= .5)`
     - 加固第 632–633 行 `safe(x)`：当 `plan.code == C` 时，对 `x["candidate"]["min_xs"]` 和 `x["candidate"]["min_total"]` 逐一显式校验：均须满足 `not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v) and v > .2`（缺失键或非数值类型均返回 `False`）。
  2. 在 `backtest/test_dir_c_crypto_pit_expansion.py` 新增完整回归测试：
     - 进攻轨、防守轨分别验证 `OOS18` 的 `min_xs` 与 `min_total`；
     - 覆盖临界值：`0.20000000000000004`（通过）、`0.20`（拒绝）、`0.19999999999999998`（拒绝）；
     - 覆盖缺失字段、`None`、`NaN`（须同时测 `(0.5, nan)` 与 `(nan, 0.5)` 两种顺序）、`+Inf`、`-Inf`、`bool` 均被拒绝；
     - 覆盖真实账户回放压力场景：内存修改 `oos18_XLMUSDT_4h.csv` `2020-12-31 20:00 UTC` 最高价为开盘价 8 倍（其余不变），验证 `OOS18` 盘中 `min_xs` 跌破 20%、收盘恢复且 `trips == 0`，注入其余合格夹具后 `redlines()` 双轨均拒绝；
     - 验证 `C1A / C1B` 既有判定不受影响。
  3. 保持原生双基线（`BASE / BASE_A1`）最大绝对误差严格为 `0.0`；完整运行 `pytest`、`--verify` 与 `git diff --check 5871c24`（留存 JSON 与中文报告真实数值不受影响，验证一致即可），并将 R4 修复与真实命令输出追加至 `02_HANDOFF.md`。

---

## 验收命令（完工后全部在宿主机实跑并追加至 `02_HANDOFF.md`）

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_dir_c_crypto_pit_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_c_crypto_pit_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check 5871c24; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```
