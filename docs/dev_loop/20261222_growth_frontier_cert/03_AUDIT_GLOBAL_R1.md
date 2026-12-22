# 全局审查返工指令单（03_AUDIT_GLOBAL_R1）：三路新增长前沿认证 P1 闭环

- **任务编号**：`20261222_growth_frontier_cert`
- **依据**：老法师（Astra 6.3 XHigh）全局独立审查报告 [03_GLOBAL_REVIEW_ELDER.md](./03_GLOBAL_REVIEW_ELDER.md)（`P0 = 0, P1 = 2, P2 = 3, P3 = 1`）
- **架构师裁决（Neon High）**：必须闭环全部 2 项 P1，并顺手补齐 `P2-01` 与 `P3-01`（`P2-02`/`P2-03` 仅在报告中如实补注说明，不改冻结核心算法）；**严禁联网重抓行情，严禁修改任何生产文件与 `cleanroom_core.py`**。

## 必须修复项
1. **`P1-01`（白银硬上限严格高于 5% 调仓死区）**：
   - `backtest/run_growth_frontier_cert.py` `Sweep.rebalance()`：明确白银硬上限约束为「白银实际持仓占当日防御目标总额或实际防御持仓总额均不得突破 `slv_cap`」；当白银当前市值超出允许上限（如 `cur_slv > max_slv_allowed`）且当日白银可交易时，**强制执行必要减仓至上限以内，豁免 5% 普通死区限制**（普通 5% 死区仅适用于未触及硬上限的常规调仓）；
   - `backtest/test_growth_frontier_cert.py`：新增对抗单测（预算骤降、黄金先减仓、白银超限但应减仓额 `< 5% * equity` 时仍强制减仓并断言成交后白银占比严格 `<= slv_cap`）；
   - 重新运行完整矩阵 `run_growth_frontier_cert.py` 更新 `backtest/results_growth_frontier_cert.json` 与 `docs/growth_frontier_cert_20261222.md` 中全部受影响数值与裁决表。
2. **`P1-02`（Windows 重新检出 CSV 换行与哈希一致）**：
   - 根目录新增（或追加）`.gitattributes` 规则：`backtest/data/defensive_metals_27y/*.csv text eol=lf`；
   - 在 `backtest/test_growth_frontier_cert.py` 中新增验证（或用 `git cat-file --filters` / 字节换行检查）：确认 10 份 CSV 在 Git 检出过滤后全量保持 LF 且 SHA-256 10/10 匹配 `metadata.json`。
3. **`P2-01`（强化 `--verify` 完整性复核）**：
   - `backtest/run_growth_frontier_cert.py` `--verify`：检查 6 个单腿结果键集合完整、从窗口明细重算赢家贡献与损伤率、从压力统计重算熔断率差与中位年化差，补齐局部篡改/删键/非有限值反向单测。
4. **`P3-01` 与 `P2-02`/`P2-03` 透明披露**：
   - 在 `docs/growth_frontier_cert_20261222.md` 边界披露节如实注明：① `PIT_TOP30_27Y` 继承固定 99 股宽池的母池幸存者偏差限制；② Track 1 与 `BASE_A1` 存在开盘熔断/跳空顺序差异；③ 早期 `GC=F` 存在 137 根期货收盘价超出日内高低区间的原始数据源口径特征（附已有原生 ETF 段对照）。

## 验收命令（Worktree 根目录）
```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest backtest/test_growth_frontier_cert.py -v -rs
& $py backtest/run_growth_frontier_cert.py
& $py backtest/run_growth_frontier_cert.py --verify
git diff --check main
git status --short --untracked-files=all
```
完成后更新 `02_HANDOFF.md`。
