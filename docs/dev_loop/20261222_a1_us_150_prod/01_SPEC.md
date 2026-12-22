# 立项规格书（01_SPEC · 终版冻结）：`A1_US_150` 美股引擎 A 波动率封顶吊灯生产落地

- **任务编号**：`20261222_a1_us_150_prod`
- **定稿日期**：`2026-12-22`（已全量采纳 Astra 6.3 High R1 只读设计审核 [01_DESIGN_REVIEW.md](./01_DESIGN_REVIEW.md) 全部 `3 P0 / 5 P1` 意见与固定数值样例）
- **认证依据**：[a1_h1_research_cert_20261220.md](../../a1_h1_research_cert_20261220.md) 与 `backtest/results_a1_h1_cert.json`——`A1_US_150 (1.50×A0)` 原始认证结果：`Q4_NEW34 / CRASHED_50 / PIT_TOP30_27Y` 三池年化增厚（`LEGACY_27Y` `13.07% → 13.06%` 基本持平）、前 5% 大赢家 `-1.37% ~ +9.55%`（`1.75×` 邻点 `+3.11% ~ +9.83%`）、65/35 联合 5.9Y 回撤 `Q4 -0.41pp` / `PIT -1.10pp`，6/6 自动化红线全部 `Go`。
- **协同模式**：Neon + Astra 6.3 双系统五阶段闭环（独立 Git Worktree `..\wt_a1_us_150_prod`，分支 `feat/a1-us-150-prod`）
- **交付边界**：本任务交付**源码、配置模板、本地 Pine 源码与全套单测就绪**；现网 VPS 正式 `settings.yaml` 启用与 TradingView 云端预警同步均需另行经用户确认授权。

---

## 1. 目标、架构裁决与禁改红线

### 核心数学与时序裁决
1. **仅对齐 ATR 封顶公式，保留现网既有峰值时序（裁决 `P0-02`）**：
   - 入场信号日记录 `entry_atr = atr14_at_signal`；
   - 持仓期收盘评估引擎 A 移损时，统一调用纯函数 `_effective_trail_atr(cur_atr, entry_atr, cap_mult)`：
     - 若 `cur_atr` 非有限或 `<= 0.0`：返回 `math.nan`（调用方跳过本次移损，禁止生成异常止损）；
     - 若 `cap_mult` 非有限或 `<= 0.0`，或 `entry_atr` 非有限或 `<= 0.0`：返回 `cur_atr`（关闭封顶或存量仓平滑回退）；
     - 否则返回 `min(cur_atr, cap_mult * entry_atr)`；
     - `cand_sl = new_peak - self.dc_trail_atr * eff_atr`，仅当 `cand_sl > pos.cur_sl` 时触发单调上移（绝不下移）。
   - **既有峰值时序裁决**：严格保留 `evaluate_post_close` 现有“入场当日不移损、但更新 `peak_fav`”的实盘行为（不破坏第四轮审计单测），并保留 `simulate_symbol_history` 现有“入场当日忽略最高价”的回测行为；仅在两处统一接入 `_effective_trail_atr`。
   - **固定数值验收样例**：`peak=120, entry_atr=4, dc_trail_atr=3.5`：
     - `cur_atr=8, cap_mult=1.5 → eff_atr=6, cand_sl=99.0`；
     - `cur_atr=6, cap_mult=1.5 → eff_atr=6, cand_sl=99.0`；
     - `cur_atr=4, cap_mult=1.5 → eff_atr=4, cand_sl=106.0`；
     - `cur_atr=8, cap_mult=0.0 → eff_atr=8, cand_sl=92.0`。
2. **防未来函数日期严格对齐（采纳 `P0-03`）**：
   - 在 `evaluate_post_close` 的池内与池外引擎 A 移损路径中，当 `bars[-1].date_str > sig_date`（如 `QQQ` 基准日滞后而个股数据领先）时，严格截断至 `date_str <= sig_date` 的子序列计算 `b` 与 `atr14`（若截断后为空或末根日期 `< sig_date` 则跳过移损），确保绝不读取未来一根个股最高价与 ATR；不改动既有新开仓过滤逻辑。
3. **非有限值确定性防呆契约（采纳 `P1-02`）**：
   - 新增工具函数 `_sanitize_positive_float(val: Any) -> float`：输入为 `None`、不可解析字符串、`NaN`、`Inf` 或 `<= 0.0` 一律归 `0.0`，入库前强制清洗，绝不因异常值触碰 SQLite `NOT NULL` 约束或阻断成交补录。
4. **全链路买单与持仓生命周期透传（采纳 `P1-01` & `P1-03`）**：
   - `bot/core/models.py`：`PositionRecord` 在 `created_at: str = ""` **之后**追加 `entry_atr: float = 0.0`（零破坏位置参数与加密共享调用）；
   - `bot/storage/state_db.py`：明确授权扩展共享表 `positions`（增加 `entry_atr REAL NOT NULL DEFAULT 0.0` 及幂等 `PRAGMA table_info` + `ALTER TABLE` 自动迁移，加密策略行为 100% 不变）；全量覆盖 `get_open_positions`、`upsert_position`、`open_new_position`、`update_open_position` 及 `apply_close_position_atomic` 部分平仓保留 `entry_atr`；保留 `WHERE status='OPEN'` 防止旧对象复活已平仓记录；同标的平仓后重新开仓写入新 `entry_atr`，禁止继承旧仓。
   - `bot/runner.py` 覆盖全部 6 条美股引擎 A 路径：
     1. `_buy_callbacks`（买单提交前持久化）写入清洗后的 `"entry_atr"`；
     2. `_finish_buy_submission` 保留 `"entry_atr"` 并兼容无回调记录与旧版缺字段挂单；
     3. `_reconcile_pending_buy_orders` 增量成交：新建仓传入 `entry_atr`；若已有仓位存在有效 `entry_atr > 0`，禁止被缺失/0 值覆盖；
     4. 全平途中晚到成交 `late_pos` 携带 `entry_atr`；
     5. `_close_late_buy` 保护性平仓失败或部分成交形成的剩余仓位入库保留 `entry_atr`；
     6. 即时成交开仓正常透传信号日 `atr14`。
     - `CORE` 底仓 / 孤儿仓接管默认 `entry_atr=0.0`，共享调用签名保持向后兼容。
5. **配置模板与一键回退说明（采纳 `P1-05` & `O-03`）**：
   - `StrategyUsV3B.__init__` 默认 `dc_trail_atr_cap_mult = 0.0`（保证全部 474 项历史回归单测 100% 零改动通过）；
   - `bot/config/settings.example.yaml` 在 `strategy_us_v4:` 下新增 `dc_trail_atr_cap_mult: 1.5`，注释注明：设 `0.0` 可停止后续封顶，但已单调上移的止损不会自动放宽。
6. **Pine 源码同步与跨端边界（采纳 `P1-04`）**：
   - 更新 `pine/SOP_US_v4_币安24H全自动版.pine`：新增 `dc_trail_atr_cap_mult = input.float(1.5, "引擎A：吊灯ATR封顶倍数 (0=关闭)", minval=0.0, maxval=5.0, step=0.25, group=grp_param)` 与 `var float pos_entry_atr = na`（引擎 A 入场写入 `pend_atr`，平仓清 `na`），引擎 A 追踪轨使用 `eff_atr = (dc_trail_atr_cap_mult > 0.0 and not na(pos_entry_atr) and pos_entry_atr > 0.0) ? math.min(atr14, dc_trail_atr_cap_mult * pos_entry_atr) : atr14`；
   - 保留 Pine 既有 `cnd > pos_sl + syminfo.mintick` 与实盘收盘移损击穿买一价时的保护性平仓机制，不做越界修改；交接单须标注 Pine 仍需后续在 TradingView 云端独立编译与同步预警。

### 绝对禁改红线
- **严禁修改加密策略与加密执行逻辑**：`bot/core/strategy_crypto_v7.py`、`bot/crypto_runner.py`、`bot/config/crypto_settings.example.yaml`、`pine/SOP_Crypto_v7_币安4H双引擎版.pine`；
- **严禁修改**美股开仓信号条件、初始止损 `2.0×ATR`、动态定仓 `U1/U4`、`H1_US`、核卫 `core_sweep`、15s 止损守护、`backups/`、`.env*`、真实 VPS 配置；
- **严禁执行** `git push`、实盘下单脚本或 VPS 操作。

---

## 2. 涉及文件清单

| 文件路径 | 改动范围 |
| :--- | :--- |
| `bot/core/models.py` | `PositionRecord` 在 `created_at` 后新增 `entry_atr: float = 0.0` |
| `bot/core/strategy_us_v3b.py` | 新增 `_sanitize_positive_float`、`_effective_trail_atr`、`dc_trail_atr_cap_mult`（默认 `0.0`），接入池内/池外移损（含 `<= sig_date` 防前瞻裁剪）与 `simulate_symbol_history` |
| `bot/storage/state_db.py` | `positions` 建表与幂等迁移新增 `entry_atr`，全量持仓读写与 `apply_close_position_atomic` 部分平仓保留 `entry_atr` |
| `bot/runner.py` | 6 条买单/晚到/残仓路径透传清洗后的 `entry_atr` |
| `bot/config/settings.example.yaml` | `strategy_us_v4` 下新增 `dc_trail_atr_cap_mult: 1.5` 与回退说明注释 |
| `pine/SOP_US_v4_币安24H全自动版.pine` | 同步 `dc_trail_atr_cap_mult` 与 `pos_entry_atr` 状态机 |
| `bot/tests/test_a1_us_150_trail_cap.py` | 新增完整专项单测套件 |

---

## 3. 分阶段交付与可执行验收命令

- **Stage 1（单阶段完整交付：内部检查点 1A 模型/Schema/透传 → 1B 策略/防前瞻/模拟 → 1C Pine/模板/全量回归）**：
  - `bot/tests/test_a1_us_150_trail_cap.py` 必须覆盖：
    1. 固定数值 4 组样例（`99/99/106/92`）、单调不松、`NaN/Inf/<=0`/非法字符串防呆；
    2. 池内/池外/QQQ 滞后三场景 `<= sig_date` 严格对齐与**物理截断未来日线后移损结果严格不变**测试；
    3. 旧版无 `entry_atr` 列 SQLite 库连续两次初始化幂等迁移、存量仓 `entry_atr=0.0` 回退未封顶、加密空头 `direction=-1` 读写兼容、`apply_close_position_atomic` 部分平仓保留 `entry_atr`、平仓重开不继承旧 `entry_atr`、`WHERE status='OPEN'` 防复活；
    4. `runner.py` 全部 6 条路径（即时成交、`_buy_callbacks`、`_finish_buy_submission`、进程重启后 `_reconcile_pending_buy_orders` 增量与重复对账、旧版缺字段/坏字段挂单降级、全平途中晚到成交 `_close_late_buy` 残仓保留 `entry_atr`）；
    5. 收盘移损触发 A1 封顶后买一价已击穿新轨道（全成交 / 零成交 / 部分成交）保护性平仓模拟测试；
    6. `simulate_symbol_history` 开启 `1.5` 与 `0.0` 对照验证及 `settings.example.yaml` 解析校验。
  - **在 Worktree 根目录执行全部验收命令**（复用主工作区 `.venv` 解释器，禁止以跳过代替通过）：
    ```powershell
    $py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
    & $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -v -rs
    & $py -m pytest bot/tests/test_v3b_parity.py bot/tests/test_v4_parity.py -v -rs
    & $py -m pytest bot/tests -v -rs
    git diff --check main
    git diff --name-status main
    git status --short --untracked-files=all
    ```
