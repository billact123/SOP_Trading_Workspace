# 终审签发单 · 加密 `1m` 微结构执行认证（方向 1B）

2026-12-17 · `feat/crypto-1m-maker-microstructure` · [立项规格书](01_SPEC.md) · [交接单](02_HANDOFF.md) · [R1 审计单](03_AUDIT_R1.md) · [认证报告](../../crypto_1m_maker_microstructure_20261217.md)

## 一、终审结论

- **工程闭环状态**：**签发归档**（`P0=0 / P1=0 / P2=0 / P3=1`，单测 `32/32` 全绿，遗留空目录已清理）。
- **策略上线裁决**：**`Conditional-Go`（当前维持现网加密 `IOC` 限价执行不变，严禁修改 `bot/crypto_runner.py` 或下单参数）**。
- **实盘触发前提**：待东京 VPS 实盘 `/slippage` 累计足够开仓样本（建议 `>= 30` 笔）并证实平均入场滑点 **`>= 5 bps`** 后，方可单独立项评估实盘接线（`POST_ONLY_IOC_FB, T=10m, off=0bp`）。

## 二、门禁总览

| 放行门禁 | 零冲击（`0bp`） | 冲击 `5bp` | 关键证据 |
| :--- | :--- | :--- | :--- |
| 门禁 1：零前瞻 & 数据完备 | 通过 | 通过 | `2,221` 窗口 100% 命中，两截点物理截断 `12/12` 净值误差 `0.0` |
| 门禁 2：严格穿透净优势 & 高原性 | **未通过** | **通过** | `0bp` 下年化 `+0.572 / +1.219 pp`，但正邻点仅 `1/5` / `2/5`；`5bp` 下 `+7.034 / +8.434 pp` 且邻点 `5/5` |
| 门禁 3：逆向选择受控 | 通过 | 通过 | 同信号配对净优势 `+1.547 bps/笔`（`0bp`）与 `+7.901 / +7.947 bps/笔`（`5bp`） |
| 门禁 4：65/35 联合尾部与卡尔玛 | 通过 | 通过 | `Q4` 与 `PIT30` 5,000 次耦合抽样 P95/P99 回撤与熔断率全面下降，卡尔玛提升 |

## 三、归档交付物

| 文件 | 用途 |
| :--- | :--- |
| [backtest/fetch_crypto_1m_entry_windows.py](../../../backtest/fetch_crypto_1m_entry_windows.py) | 事件驱动 `1m` 入场窗口拉取与 4H↔1m 无损对账脚本 |
| [backtest/run_crypto_1m_maker_microstructure.py](../../../backtest/run_crypto_1m_maker_microstructure.py) | 双基线、32 组分钟撮合矩阵、分引擎/混合消融、逆向选择归因、物理截断与联合抽样脚本 |
| [backtest/test_crypto_1m_maker_microstructure.py](../../../backtest/test_crypto_1m_maker_microstructure.py) | 32 项离线回归单测 |
| [backtest/results_crypto_1m_maker_microstructure.json](../../../backtest/results_crypto_1m_maker_microstructure.json) | 全量结构化认证结果 |
| [docs/crypto_1m_maker_microstructure_20261217.md](../../crypto_1m_maker_microstructure_20261217.md) | 方向 1B 中文完整认证报告 |
