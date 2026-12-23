# 研究归档交接单

归档日期按 2026-12-23 的研究批次，次日整理。基础提交 `1de78522b6166d084758c1aa56c3299b5e81c98d`，目标独立分支 `codex/exploration-20261223`。用户已确认允许在现有公开仓库公开研究发现。分支交付用 GitHub 接口，不运行 `git push`，不修改主分支。

## 本轮内容

| 文件 | 用途 |
|---|---|
| [README.md](README.md) | 另机启动步骤、研究顺序、可粘贴的次日任务 |
| [FINDINGS.md](FINDINGS.md) | 九个方向、历史数据、反证、最大回撤与修复归因 |
| [01_SPEC.md](01_SPEC.md) | 探索任务、建议对照、历史排除项与拟定验收条件 |
| [02_HANDOFF.md](02_HANDOFF.md) | 本轮交接及复现结果 |
| [reproduce.py](reproduce.py) | 独立离线入口，读取历史回测模块，不启动交易程序 |
| [inputs.json](inputs.json) | 142 份相对路径及换行规范化后的 SHA-256 指纹 |
| [expected.json](expected.json) | 基础提交上的冻结数值，供下次逐字段复核 |

没有修改生产、Pine、密钥、备份或已有研究结论。没有带入旧任务的本地会话记录。仓库分支沿用基线已跟踪的引擎和行情。另附本地精简包，只放复现需要的文件、上下文及对应参考材料，压缩包不入库。

## 实测记录

工作区根目录，Windows PowerShell，Python 3.12.15，NumPy 2.5.5。初次运行 `--json` 生成并审阅冻结数值，随后执行下列只读复核。

```powershell
.\bot\.venv\Scripts\python.exe -B -X utf8 docs/explorations/20261223_us_crypto/reproduce.py --verify
```

```text
输入校验通过 142 份，复算与冻结快照一致
美股已平仓 242 355 568
加密已平仓 862 分钟窗口 2221
Q4_NEW34 年化 31.38%  回撤 17.61%  夏普 1.55
PIT_TOP30_27Y 年化 33.59%  回撤 15.99%  夏普 1.69
```

同时回归复用的两个研究模块。该步骤需要 pytest，日常复现无需安装 pytest。

```powershell
.\bot\.venv\Scripts\python.exe -B -X utf8 -m pytest -q -p no:cacheprovider backtest/test_dir_b_us_alpha_expansion.py backtest/test_crypto_1m_maker_microstructure.py
```

```text
139 passed in 34.57s
```

独立复核从基础提交按清单提取旧文件，加入新研究材料，在无工作区依赖的临时目录解压，用同一解释器运行 `python -B -I -X utf8 docs/explorations/20261223_us_crypto/reproduce.py --verify`。首次打包清单检查发现交接单尚未生成，临时排除该链接后，试包内复算输出与上文一致，退出码 0。另在临时副本给 `cleanroom_core.py` 追加空行，确认输入检查拒绝差异，退出码 1。最后交付包包含本交接单。

## 次日边界

先核对分支和复算结果。优先分别冻结甲一、甲二，乙一先整理需要的时间戳。本轮只做旧成交分组、历史事件统计和存量净值归因，没有执行新策略网格、完整双期限认证或实际订单试验。现有数据缺五只最新美股的长期序列、真实盘口到达时刻、同步现货订单流、时点行业关系和历史候补池。现有观察值均不能作为生产调整依据。后续正式开发请另立任务并遵守根目录协作规范。
