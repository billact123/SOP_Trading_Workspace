# 第四轮独立洁净室深度审计、全量工程整改与 H1 / H5b 策略升级记录（2026-12-10）

## 1. 整改闭环总览

基于 2026-12-10 独立洁净室零信任审计结论（涵盖三端 1:1 源码比对、4 项自动化 PoC 漏洞复现、6/6 物理截断零未来函数校验及 5 大策略优化假设四重反过拟合门禁实证），现已完成全部 **18 项 `P0–P3` 工程缺陷修复** 与 **Top 2 `Go` 策略/风控升级（`H1` 渐进式动态回撤降档 + `H5b` 跨赛道 `65/35` `±8%` 偏离度带宽再平衡）** 落地，全套 **`99/99` 单元测试 100% 通过**（含新增 8 项专项回归测试 `bot/tests/test_audit_round4_cleanroom_and_h1.py`）。

---

## 2. 已落地修复与升级清单

| 级别 | 编号与项目 | 核心改动文件 | 落地效果与验证 |
| :---: | :--- | :--- | :--- |
| **`P0`** | **`P0-1` 全额提现尘埃 `NAV` 爆炸与清仓重入金幽灵熔断** | `bot/core/capital_ledger.py`、`bot/storage/state_db.py` | 引入 `$10` 空仓休眠阈值（`nav_dormant` / `nav_last_unit`）：全额提现残尘不再以 `1e-8` 为分母拉爆 `peak_nav`；休眠后重入金自动开启新资金纪元（`NAV=1.0, peak_nav=1.0`）；真实交易亏损仍精准触发熔断 |
| **`P0`** | **`P0-2` 美股子账号 `Simple Earn` 活期余额漏计误触 `35%` 熔断** | `bot/exchange/binance_equity_spot.py` | `get_account_snapshot()` 接入 `/sapi/v1/simple-earn/flexible/position` 计入 `total_cash`（`available_balance` 仍严格仅计 `Funding`）；前值 `>1U` 时接口异常直接中止快照防误判 |
| **`P1`** | **`P1-1` `16:05 ET` 收盘拉数持锁阻塞 15 秒止损守护 `4.5` 分钟** | `bot/runner.py` | 增设 `_post_close_lock`，将 `fetch_universe_daily()` 移出 `_op_lock`，15 秒客户端止损守护在财报窗口全程无阻塞 |
| **`P1`** | **`P1-2` 双线 `peak_fav` 遗忘症（追踪止损滞后最多 `1.5×ATR`）** | `bot/core/models.py`、`strategy_us_v3b.py`、`strategy_crypto_v7.py`、`runner.py`、`crypto_runner.py` | 新增 `peak_updates`，每根 K 线无条件持久化有利极值 `peak_fav`，与 `cur_sl` 是否推进解耦 |
| **`P1`** | **`P1-3` 4H / 开盘前看门狗 2-tick 延迟导致幽灵占槽与残单** | `bot/crypto_runner.py`、`bot/runner.py` | 新增 `run_watchdog(fast_verify_fills=True)`：扫描前置巡检若查到交易所实证平仓成交则 0 延迟核销并撤残单；定期 15m 巡检维持 2-tick 防抖 |
| **`P1`** | **`P1-4` 跳空/点差/算仓校验前提前截断候选队列** | `bot/core/portfolio.py`、`strategy_crypto_v7.py`、`runner.py`、`crypto_runner.py` | 保留完整已排序候选队列，由执行层在校验通过后动态按槽位配额填满，高顺位拒单时次优候选自动顺延替补 |
| **`P1`** | **`P1-6` `23/5` 夜盘宽点差虚价买一单次触发扫损** | `bot/runner.py`、`settings.example.yaml` | 非 NYSE RTH 时段新增 `sl_guard_offhours_max_spread_pct=0.008` 空盘虚价过滤与 `sl_guard_offhours_confirm_ticks=3` 连续确认 |
| **`P1`** | **`P1-7` 熔断留存敞口与 `/resume` 无保护满仓重开** | `bot/runner.py`、`bot/crypto_runner.py` | 硬熔断锁存时自动收紧美股存量卫星止损并推送 `/flatten` 提示；`/resume` 解除熔断后强制进入 `50%` 风险试运行期，待 `NAV` 自重启点修复 `+10%` 后自动恢复满档 |
| **`Go`** | **`H1` 双线渐进式动态回撤降档（Top 1 实证升级）** | `bot/core/portfolio.py`、`runner.py`、`crypto_runner.py`、`settings.example.yaml`、`crypto_settings.example.yaml` | 美股 `H1_US`（`15%/22%` 降档至 `0.65×/0.35×` + `QQQ` 上限 `0.75×/0.50×`）；加密 `H1a`（`18%/28%` 降档至 `0.65×/0.35×`，10,000 次动态块抽样触 `40%` 熔断概率由 `44.2%` 降至 `5.4%`；可一键切 `H1b 1.15%` 压至 `0.9%`） |
| **`Go`** | **`H5b` 跨赛道 `65/35` 月检 `±8%` 偏离度带宽再平衡（Top 2）** | `bot/core/rebalance_monitor.py`、`runner.py`、`crypto_runner.py` | 新增 `/rebalance [另一子账号净值U]` Telegram 指令与 `--job check_rebalance`，自动计算精确万向划转方向与金额 |
| **`P2/P3`** | **`P2-1..P2-6` & `P3-1..P3-3` 工程收口** | `binance_equity_spot.py`、`binance_futures.py`、`market_data.py`、`calendar_us.py`、`telegram_bot.py`、`.dockerignore`、`docker-compose*.yml` | SAPI `>85` 天自动切片防死锁；TwelveData `>25%` 异动双源核验；`.dockerignore` 保留 `bot/data/*.py` 与 compose 独立 `name:`；永续 `Multi-Assets` `BFUSD/LDUSDT` 告警与 `expected_qty` 多单平仓 VWAP 聚合；美股 `semi_auto` 开盘前时效校验；加密 `min_risk_ratio` 校验与小数制 `actual_risk_pct` 统一；美股 `$0.17` 最低费入账；加密月报幂等键与服务器对时偏移同步 |

---

## 3. 东京 VPS 上线生效命令参考

> **首次升级注意（`P2-3` Compose 隔离过渡）**：本轮起两份 compose 文件已分别声明独立项目名 `name: sop-us-v4` 与 `name: sop-crypto-v7`。首次升级需先移除旧默认 `deploy` 项目下的同名容器（宿主机 `bot/data` 与 `bot/data_crypto` 挂载数据 100% 无损保留），再重建拉起四容器。

```bash
(
  set -euo pipefail
  cd ~/SOP_Trading_Workspace

  # 1) 用 sudo 执行双线 SQLite 在线热备（兼容 10001:10001 目录属主）
  TS=$(date +%Y%m%d_%H%M%S)
  sudo mkdir -p bot/data/backups bot/data_crypto/backups
  if [ -f bot/data/sop_bot.db ]; then
    sudo sqlite3 bot/data/sop_bot.db ".backup 'bot/data/backups/sop_bot_pre_r4_${TS}.db'"
  fi
  if [ -f bot/data_crypto/sop_crypto.db ]; then
    sudo sqlite3 bot/data_crypto/sop_crypto.db ".backup 'bot/data_crypto/backups/sop_crypto_pre_r4_${TS}.db'"
  fi

  # 2) 临时放行 bot/data 源码属主以便 git pull 更新 calendar_us.py / market_data.py，拉完恢复 10001:10001
  sudo chown "$(id -u):$(id -g)" bot/data bot/data/*.py
  git pull origin main
  sudo chown -R 10001:10001 bot/data bot/logs bot/data_crypto bot/logs_crypto

  # 3) 移除旧默认项目同名容器，按独立项目名重建并拉起四容器
  cd bot/deploy
  sudo docker rm -f sop-us-v4-bot sop-us-v4-web sop-crypto-v7-bot sop-crypto-v7-web 2>/dev/null || true
  sudo docker compose -f docker-compose.yml up -d --build
  sudo docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml up -d --build

  # 4) 验收：容器健康状态、双看板 /health 与容器内第四轮单测
  sleep 35
  sudo docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
  curl -fsS http://127.0.0.1:8080/health && echo ""
  curl -fsS http://127.0.0.1:8081/health && echo ""
  sudo docker exec sop-us-v4-bot python -m pytest -o cache_dir=/tmp/pytest_cache -p no:cacheprovider bot/tests/test_audit_round4_cleanroom_and_h1.py -v
)
```

---

## 4. 东京 VPS 线上升级与四容器验收记录（2026-12-10）

| 线上验收项 | 实测结果 | 状态 |
| :--- | :--- | :---: |
| **双线 SQLite 热备** | 通过 `sudo sqlite3` 完成升级前双线在线热备，落盘至 `bot/data/backups/sop_bot_pre_r4_*.db` 与 `bot/data_crypto/backups/sop_crypto_pre_r4_*.db` | ✅ 已落盘 |
| **远端版本与权限对齐** | `a21e45f..2e84ba7` Fast-forward（24 个文件 `+1623/-273`），拉取完成后已恢复 `bot/data`、`bot/logs`、`bot/data_crypto`、`bot/logs_crypto` 为非 root `10001:10001` | ✅ 已对齐 |
| **Compose 独立项目隔离** | 已移除旧默认 `deploy` 项目同名容器并按独立项目名构建 `sop-us-v4`（网络 `sop-us-v4_default`）与 `sop-crypto-v7`（网络 `sop-crypto-v7_default`） | ✅ 已隔离 |
| **美股线双容器** | `sop-us-v4-bot` `Up 37 seconds (healthy)`<br>`sop-us-v4-web` `Up 37 seconds (healthy)`（仅绑 `127.0.0.1:8080`，`/health` 返回 `{"ok":true,"readonly":true,"db":"ok"}`） | ✅ 正常 |
| **加密线双容器** | `sop-crypto-v7-bot` `Up 35 seconds (healthy)`<br>`sop-crypto-v7-web` `Up 35 seconds (healthy)`（仅绑 `127.0.0.1:8081`，`/health` 返回 `{"ok":true,"readonly":true,"db":"ok"}`） | ✅ 正常 |
| **生产容器内第四轮单测** | `sudo docker exec sop-us-v4-bot python -m pytest -o cache_dir=/tmp/pytest_cache -p no:cacheprovider bot/tests/test_audit_round4_cleanroom_and_h1.py -v` → **`8 passed in 1.05s`** | ✅ 通过 |
