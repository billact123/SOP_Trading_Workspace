# 双机协同与开工指南（Git 私有仓库版）

> **TradingView 云端状态**：`测试版4` ([`SOP v4 极简`](https://www.tradingview.com/chart/ckt1ey0k/))、`测试版3` ([`v3C 极简 v28`](https://www.tradingview.com/chart/DCIeXyPA/) + 6 条生效预警)、`A股版本1` ([`M6w6lgSp`](https://cn.tradingview.com/chart/M6w6lgSp/)) 及 `测试版1/2`、`A股专用1` 全部保存于 TradingView 云端，本仓库不含任何账号密码或 Cookie。

---

## 一、日常切换电脑 2 条指令（彻底替代 WPS 网盘）

1. **开工前先拉取最新代码与报告**：
   ```powershell
   git pull --rebase origin main
   ```
2. **收工前推送当天改动的策略、数据与文档**：
   ```powershell
   git add -A
   git commit -m "chore: sync YYYY-MM-DD updates"
   git push origin main
   ```
   *(或在对话里直接对 Antigravity 说一句 **“拉取最新仓库” / “提交并推送今天更新”** 即可。)*

> 若仍需在手机/WPS 临时看报告，可将同步后的文件顺手复制一份到 WPS 云盘（务必开启「保持离线可用」），避免双机直接在 WPS 目录同时编辑制造 `-副本` 冲突文件。

---

## 二、常用工作台与本地验证

- **体验/迭代最新 `SOP v4 极简`（币安美股/加密统一 `4H`）**：打开 TradingView **`测试版4`** (`ckt1ey0k`)，操作说明见 [sop_v4_binance_playbook_20261202.md](docs/sop_v4_binance_playbook_20261202.md)。
- **查看现网 `v3C` 实盘与 6 条预警**：打开 TradingView **`测试版3`** (`DCIeXyPA`)；A 股打开 **`A股版本1`** (`M6w6lgSp`)。
- **本地回测（均使用相对路径，切进仓库目录即跑）**：
  - `SOP v4` 币安 19 标的 `4H`：`powershell -ExecutionPolicy Bypass -File backtest\run_backtest_v4_upgrades.ps1`
  - `v3C` 零未来函数基准（Node）：`node backtest/run_backtest_v3c.mjs`
  - A 股 `1D` 回测：`powershell -ExecutionPolicy Bypass -File backtest\run_backtest_ashare.ps1`
