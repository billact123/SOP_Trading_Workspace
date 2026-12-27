# Stage 4 第 1 轮老法师复核打回指令（03_AUDIT_P4_R1）— 严格只修 `P1-01`

- **老法师复核结果**：`P0 = 0, P1 = 1, P2 = 1, P3 = 3`（详见同目录 `03_GLOBAL_REVIEW_ELDER.md`）
- **第四阶段返工纪律**：**本轮严格只修 `P1-01`，严禁顺手打包 P2-01 或 P3-01..03**。

## `P1-01` 精准修复要求（跨平台 / `core.autocrlf=true` 正常 Git 检出后离线认证 100% 通过）
1. 在 `.gitattributes` 追加三行 `text eol=lf`（不改动既有第 1 行）：
   ```
   backtest/data/crypto_sfp_5m_windows/*.csv text eol=lf
   backtest/data/crypto_sfp_5m_windows/manifest.json text eol=lf
   backtest/results_rt19_sfp_complement_cert.json text eol=lf
   ```
2. 在 `backtest/fetch_crypto_sfp_5m_windows.py`（仅对既有的 12 份原始 4H CSV 计算 `source_sha256`）与 `backtest/run_rt19_sfp_complement_cert.py`（仅对既有的 125 份原始输入文件计算 `inputs["fingerprints"]`，不修改 Phase 1/2/3 模块）统一按 `path.read_bytes().replace(b"\r\n", b"\n")` 计算 SHA-256，确保 Windows `core.autocrlf=true`、Linux LF 与原始 Git 对象三者指纹完全一致；新冻结的 12 份 `5m` CSV、`manifest.json` 与 `results_rt19_sfp_complement_cert.json` 保持严格 UTF-8 无 BOM + LF 零放宽校验；
3. 离线重建 `backtest/data/crypto_sfp_5m_windows/manifest.json`（复用已落盘的 12 份完好 5m CSV，零 HTTP 请求）与 `backtest/results_rt19_sfp_complement_cert.json`（若认证文件 SHA-256 变化，同步更新 `docs/rt19_sfp_complement_cert_20261227.md` 文末对应 SHA-256）；
4. 在 `backtest/test_rt19_sfp_complement.py` 补充正常 Git 检出过滤（CRLF 原始 4H + LF 冻结 5m，以及 `.gitattributes` 规则核验）的离线 `--verify` 回归单测，跑通 `fetch_crypto_sfp_5m_windows.py --verify`、`run_rt19_sfp_complement_cert.py --verify` 与五文件全套 pytest，更新 `02_HANDOFF.md`。
