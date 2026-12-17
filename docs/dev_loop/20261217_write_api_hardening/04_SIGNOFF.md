# 终审签发单（04_SIGNOFF）

- **任务编号**：`20261217_write_api_hardening`
- **签发日期**：`2026-12-17`
- **功能分支**：`feat/write-api-hardening-20261217`（基线 `main` `1f46a34`）
- **协作闭环**：Neon High（立项 / 洁净室审计 / 终审签发） ↔ Codex `gpt-6.3-astra` (`xhigh`)（R1 落地 + R2 `-Resume` 返工）
- **终审结论**：**签发通过（PASS）** — `P0 = 0`、`P1 = 0`、采纳 `P2 = 0`、全套本地单测 `474 passed / 0 failed`。

---

## 一、 轮次闭环摘要

| 轮次 | 执行方与档位 | 耗时 | 审计/验收结论 | 核心产出 |
|---|---|---|---|---|
| `R1` | Codex `gpt-6.3-astra` (`xhigh`) | 1209.13s | **打回 R2**（`P0=0`、`P1=1`、采纳 `P2=7`、`P3=5`；独立复测 `458 passed / 1 failed`） | 完成批次 1+2 全部 4 项 P0、9 项 P1、9 项 P2 及 P3 主体实现与真实 HTTP 层单测；唯一失败为既有用例 `test_pre_live_batch2_crypto.py:194` 静态 Mock 冲突 |
| `R2` | Codex `gpt-6.3-astra` (`xhigh`, `-Resume`) | 489.33s | **通过（PASS）**（`P0=0`、`P1=0`、`P2=0`；独立复测 `474 passed / 0 failed`） | 定向销项全部 1 项 P1 与 7 项 P2（含实测额外暴露并修复的 `_protect` 归零前误暂停边界），增量补齐 15 项回归测试 |

---

## 二、 终审独立复测与红线核查

### 2.1 独立验证命令与实测结果
1. 专项回归：
   ```powershell
   bot\.venv\Scripts\python.exe -m pytest bot/tests/test_write_api_hardening.py bot/tests/test_futures_account_settings.py bot/tests/test_pre_live_batch2_crypto.py -v
   ```
   - 结果：**`224 passed, 0 failed`**（`test_write_api_hardening.py` 83 项、`test_futures_account_settings.py` 21 项、`test_pre_live_batch2_crypto.py` 120 项）
2. 全量回归：
   ```powershell
   bot\.venv\Scripts\python.exe -m pytest bot/tests -v
   ```
   - 结果：**`474 passed, 0 failed`**（含 `test_simple_earn_auto_sweep.py` 42 项及全部历史审计回归，较立项前 `385 passed` 净增 **+89 项**契约级与真实 HTTP 层测试）
3. 格式与范围检查：
   - `git diff --check main`：退出码 `0`（无尾随空格/冲突标记）。
   - `git diff --name-only main`：严格限定于 `bot/core/models.py`、`bot/exchange/binance_futures.py`、`bot/crypto_runner.py`、`bot/exchange/binance_equity_spot.py`、`bot/runner.py`、3 个测试文件及 `docs/dev_loop/20261217_write_api_hardening/`。
   - **禁改红线核查**：零修改策略信号/止损/仓位乘数公式、`pine/`、`backtest/`、`bot/config/*.yaml`、`backups/`、`.env*`、`.agents/`、`GEMINI.md`；未执行 `git push`、未触碰 VPS 或真实下单脚本。

---

## 三、 覆盖范围总核对（批次 1 + 批次 2）

| 赛道 | 已闭环规格编号 | 核心防线 |
|---|---|---|
| 加密线（`SOP_Crypto_v7`） | `C-P0-1`、`C-P1-1..4`、`C-P2-1..4`、`C-P3-2/3/4` | 确定性 4xx 拒单不锁死 `crypto_intent`（补传 `http_status`）；开/平仓二档 `min_notional`/实仓复核；`leverage`/`marginType` 先 `GET positionRisk` 后 `POST`；`-2021` 分流与 `MARK_PRICE` 预检；看门狗撤单异常隔离；旧 Algo 残留清理；步长归一化与 5xx 读重试 |
| 美股线（`SOP_US_v4`） | `U-P0-1..3`、`U-P1-1..5`、`U-P2-1..5`、`U-P3` | 15s 止损异常分级 + 卖单 `clientOrderId` 自愈；`status=="F"` 传 `400` + `pending_buy` 查 `order/history`；收盘移损与看门狗试运行二次锁存移出全局 `_op_lock` + 退出锁防并发双卖；全入口统一未决卖单追踪（含孤儿仓核销）；两档卖单 `last_order_filled_qty` 与撤单后防覆写成交；RTH 市价兜底重检时段与 10s 终态判定；卖 `QQQ` 腾挪有界等待 Funding USDC 收敛；`/flatten` 先核销 `pending_buy` 防复活幽灵仓；历史回看窗扩展、夜盘能力位与只读 POST 钱包重试 |

---

## 四、 留档技术债（P3，不阻断放行）

`03_AUDIT_R1.md` 第二节所列 5 项非阻断 `P3` 细节（`R1-P3-1` 至 `R1-P3-5`）已留档备查，不影响实盘安全性与全套测试通过。

---

## 五、 合并与上线核对清单（待用户确认）

1. [ ] 确认将 `feat/write-api-hardening-20261217` 合并至 `main` 并推送远端仓库。
2. [ ] 确认在东京 VPS 拉取合并后的 `main`，分别重建并热升级 `sop-us-v4` 与 `sop-crypto-v7` 双线四容器（升级前先确认无在途平仓/挂单，升级后核验四容器 `healthy`、`:8080/:8081 /health` 及 Telegram `/status`）。
3. [ ] 同步更新 `GEMINI.md` 与 `.agents/rules/sop-trading-context.md` 记录最新实盘基线提交与 `474/474` 单测基线。
