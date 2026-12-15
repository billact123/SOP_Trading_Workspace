# 实盘前整改批次 1 + 批次 2 联合终审签发单 (`04_SIGNOFF.md`)

- **目标分支**：`feat/pre-live-batch1-2-hardening`（未合并 `main`，保留 `main` 供次日人工审阅合并）
- **批次 1 本地提交**：`438b8b7c1c90cd3d0a0d7457d1d71997ac44f55f`
- **批次 2 本地提交**：`b51b2c258e83227e1756d00da083c6c89e01014f`
- **联合签发状态**：**通过（美股主线（关闭 Simple Earn）与加密主线均已达成代码级实盘前安全门禁整改闭环）**

---

## 一、 闭环覆盖总览

| 批次 | 覆盖范围 | 关闭缺陷项 | 实测单测规模 | 冻结回放状态 |
| --- | --- | --- | --- | --- |
| 批次 1 | 美股主线（`bot/runner.py`、`binance_equity_spot.py`、`capital_ledger.py`、`state_db.py`） | `P0-01`、`P0-05`（美股）、`P1-05`（美股）、`P1-06`、`P1-07`、`P1-08`、`P1-13`、`P1-14`、`P2-07` | `241/241` 通过 | R5 冻结回放 `69 通过 / 0 失败 / 1 待核 (B11-01) / 0 回归`（退出码 `2`） |
| 批次 2 | 加密主线（`bot/crypto_runner.py`、`binance_futures.py`、`state_db.py`） | `P0-02`、`P0-03`、`P0-04`、`P0-05`（加密+禁回退 example）、`P1-01`、`P1-02`、`P1-03`、`P1-04`、`P1-05`（加密）、`P1-08`、`P1-12` | `360/360` 通过（含加密专项 `119/119`） | R5 冻结回放 `69 通过 / 0 失败 / 1 待核 (B11-01) / 0 回归`（退出码 `2`，`b51b2c25`） |

---

## 二、 红线与边界核验

- 策略信号、止损/止盈倍数、仓位乘数、`bot/config/universe_34.yaml`、`bot/config/settings.example.yaml`（`simple_earn_auto_sweep.enabled: false`）、`bot/config/crypto_settings.example.yaml`、`pine/`、`backups/`、`.agents/`、`.env*` 与 `专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/` 均 **0 改动**。
- 未执行远程 VPS 部署或触发任何实盘下单脚本；`main` 分支保持原状未动。

---

## 三、 次日人工校检与下一步建议

1. 在本地或 GitHub 审阅 `main..origin/feat/pre-live-batch1-2-hardening` 改动并确认合并至 `main`。
2. 切 `live` 前按批次 3 运维清单推进：确认加密子账号已开启 `multiAssetsMargin=true`（若用 BFUSD/LDUSDT）、严格按灰度资金物理隔离与新库首启人工核验放行，美股继续保持 `simple_earn_auto_sweep.enabled: false` 直至主线灰度稳定后再单独审批 Simple Earn。
