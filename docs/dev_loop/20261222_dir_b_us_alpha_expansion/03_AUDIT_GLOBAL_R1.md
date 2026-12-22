# 全局架构师审计与返工单（第 1 轮 → 第 2 轮定向修复）

- **任务编号**：`20261222_dir_b_us_alpha_expansion`（分支 `feat/dir-b-us-alpha-expansion`，基线 `5871c24`，当前提交 `03fc02b`）
- **审计依据**：老法师第 1 轮独立审查报告 [03_GLOBAL_REVIEW_ELDER_R1.md](03_GLOBAL_REVIEW_ELDER_R1.md)
- **返工轮纪律**：本轮**仅修复 1 项 `P1` 阻塞项（`P1-01`）**，严禁顺手修改 `P2-01` / `P3-01` 或重构无关代码，严禁改动任何既有认证脚本、生产文件或白名单之外的文件。

---

## 必须闭环的唯一阻塞项：`P1-01`（`B3` 浮点同分排序错误）

- **根因**：`backtest/run_dir_b_us_alpha_expansion.py:88–129` 将成交额与动量的百分位分别转换为浮点数后再加权相加，导致数学上完全相等的综合得分出现浮点尾差（如 `2005-10-03` `BA_USDT` 与 `GILDUSDT` 理论均为 `67/136`，`2024-10-01` `LLYUSDT` 与 `RTXUSDT` 理论同分），使第二排序键（标的代码升序）失效，实际改变 108 次季度换池中的 11 次成分、成交笔数及高摩擦熔断结果。
- **靶向修改要求**：
  1. 在 `backtest/run_dir_b_us_alpha_expansion.py` 改为使用精确整数排名分子进行排序：将并列平均排名扩大两倍为整数 `dv_rank2`、`rs_rank2`（如使用 `rank_sum * 2 // count` 或精确整数等式），将预注册权重 `0.25 / 0.50 / 0.75` 扩大四倍为整数 `w4`，综合键 `score_key = (4 - w4) * dv_rank2 + w4 * rs_rank2`，最终按 `(-score_key, symbol)` 排序（所有候选共享同一分母，严禁引入浮点尾差）。
  2. 在 `backtest/test_dir_b_us_alpha_expansion.py` 补齐以下回归测试：
     - `2005-10-03` 的 `BA_USDT / GILDUSDT` 第 35、36 名缓冲边界；
     - `2024-10-01` 的 `LLYUSDT / RTXUSDT` 缓冲边界；
     - 不同成交额、动量排名组合产生相同综合得分的测试；
     - 三种预注册动量权重（`0.25 / 0.50 / 0.75`）下的精确同分测试；
     - 错误调出或保留对次日挂单资格的影响。
  3. 完整重算并更新 `backtest/results_dir_b_us_alpha_expansion.json` 与 `docs/dir_b_us_alpha_expansion_cert_20261222.md`（若任何中心指标或熔断结论变化须如实反映）。
  4. 保持双基线、八组独立联合账户及加密腿最大绝对误差严格 `0.0`。

---

## 验收命令（完工后追加至 `02_HANDOFF.md`）

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_dir_b_us_alpha_expansion.py -v -rs; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py backtest/run_dir_b_us_alpha_expansion.py --verify; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git diff --check 5871c24; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
git status --short --untracked-files=all
```
