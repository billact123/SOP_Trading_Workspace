# Stage 2C 分阶段验收审计单（03_AUDIT_P4_R1）

- **任务编号**：`20261228_vwap_complement_study`
- **审计阶段**：Stage 2C（四合一 FWL 归因 + `run_vwap_complement_cert.py` 全量离线认证与 `--verify` + 2C 单测）· 第 1 轮
- **审计角色**：架构师（Neon High）
- **验收结论**：**放行（`P0 = 0, P1 = 0, P2 = 2`；`P2-01` 与 `P2-02` 纳入 Stage 3 写报告前顺手闭合并刷新 `--verify`）**

## 1. 核验范围与实测证据
- **文件边界**：仅新增 `backtest/run_vwap_complement_cert.py`（359 行）、`backtest/results_vwap_complement_cert.json`（2,743,337 B），并更新 `backtest/vwap_complement_engine.py`、`backtest/test_vwap_complement.py`、`02_HANDOFF.md`；零触碰任何既有冻结文件，主仓 `main @ 1de7852` / `bot/` / `pine/` 零改动。
- **架构师独立复跑**：
  - `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_vwap_complement.py -v` → **`112 passed in 115.13s`**（退出码 `0`）；
  - `..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe backtest/run_vwap_complement_cert.py --verify` → **`独立全量重放校验通过 vwap_complement_v1`**（退出码 `0`）；
  - `BASE_A1` / `BASE` 双基线 `20` 项校验误差 `0.0`，`6` 截点 `24` 组物理截断误差 `0.0`，8 个正式中心均为 `No-Go`（`VWAP_US_SWING_BAND` 与 `VWAP_US_CAL_POC` 过 1/6，其余 6 个过 0/6），`US_CR_COMBO` 跳过记录为 `fewer_than_2_markets_passed`。

## 2. 逐项源码审计核对
| 核对维度 | 审计结论 | 源码位置 |
| :--- | :--- | :--- |
| FWL / HC3 / Freedman-Lane / BH-FDR / 按日稳健性 | 通过：QR 正交化与完整设计矩阵杠杆值 `h_ii` 的 HC3 标准误公式代数等价，Freedman-Lane 残差置换、退化拦截与双家族 BH-FDR 正确 | `vwap_complement_engine.py:1066-1273` |
| 全量离线认证脚本与 Schema 硬计数校验 | 通过：`8 / 240 / 232 / 44 / 4 / 125 / 20 / 24` 硬计数、严格 JSON、防篡改单测与独立重放均闭合 | `run_vwap_complement_cert.py:1-359` |
| 四合一归因样本提取与双滞后 BPI | 通过：原生 10 组、互补 24 组，赢家按 `net/equity`、归因 R 按 `net/used` 严格分离，美股 `PIT/Q4 × SIGNAL/PRIOR` 全覆盖，加密显式 `us_only_breadth` | `vwap_complement_engine.py:1164-1255` |

## 3. 分级缺陷列表
- **P0 / P1**：无。
- **P2-01（Stage 3 写报告前顺手修复）**：`run_vwap_complement_cert.py:42` 计算源码指纹使用 `f.read_bytes()`，在 `core.autocrlf=true` 环境下跨平台检出可能因 CRLF/LF 差异导致 `--verify` 失败；改为 `f.read_bytes().replace(b"\r\n", b"\n")` 与 `run_chan_complement_phase3_cert.py:66` 对齐。
- **P2-02（Stage 3 写报告前顺手修复）**：`vwap_complement_engine.py:1143` `_feature_report` 各分层 `groups[label]` 未记录 `win_rate`（SPEC §3.2 要求输出胜率），补充 `win_rate=sum(v > 0 for v in values) / len(values) if values else None` 并补齐单测断言，随即重跑生成与 `--verify`。

## 4. 放行决定
Stage 2C 核心归因与全量认证重放闭环，**正式放行，进入 Stage 3（先闭合 `P2-01`/`P2-02` 并刷新 `--verify`，再撰写全中文终审研究报告 `docs/vwap_complement_cert_20261228.md`）**。
