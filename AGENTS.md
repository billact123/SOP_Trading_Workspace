# AGENTS.md — SOP_Trading_Workspace 双模型协作规范

本工作区策略背景、现网配置与历史回测结论均以根目录 `GEMINI.md` 与 `.agents/rules/sop-trading-context.md` 为准，本文仅定义 **Neon（立项/设计/审计） + Codex（终端落地/自测/返工）** 的交接纪律。

## 1. 派单与交接协议

1. **先读契约再编码**：接到 `docs/dev_loop/<任务ID>/` 派单后，首轮必读 `01_SPEC.md`，返工轮必读最新 `03_AUDIT_R*.md`。
2. **严守改动范围**：严格遵循 SPEC 的“非目标与禁改红线”，禁止顺手重构无关模块。
3. **实测交付**：完工前必须亲自执行 SPEC 规定的本地单测或校验命令（如 `bot\.venv\Scripts\python.exe -m pytest bot/tests -v`），严禁虚报测试结果。
4. **必写交接单**：每轮结束必须更新同目录的 `02_HANDOFF.md`，如实记录改动文件、实测命令与真实输出、遗留假设。

## 2. 本工作区安全红线

- 未经 `01_SPEC.md` 明确授权，**禁止修改**实盘交易信号/止损/仓位核心规则、TradingView 生产 Pine 脚本、`backups/` 目录及任何 `.env*` 密钥配置。
- **禁止**执行 `git push`、强推、删除主分支、修改生产 VPS 或触发实盘下单脚本。
- 面向人的汇报文档与 Markdown 表格统一使用中文（标的代码、代码标识符与原始文件名除外）。
