# `SOP_US_v4` 阿里云 / 腾讯云海外 VPS 手把手部署与灰度上线手册

> **适用版本**：`SOP_US_v4`（稳健全能王：`+648.7%` / 回撤 `12.49%` / 夏普 `1.35` / 纯多头 + 深熊空仓避险）  
> **灰度路线**：`1,000U` 币安独立子账号 → 云端 `paper`（3~5 天）→ `semi_auto`（Telegram 按钮确认开仓，1~2 周）→ `live` 全自动 → 扩容至 `5,000~10,000U+`

---

## 第一步：选购海外轻量应用服务器（阿里云 / 腾讯云）

| 选购项目 | 推荐参数 | 避坑红线 |
| :--- | :--- | :--- |
| **云服务商** | 阿里云轻量应用服务器 / 腾讯云轻量应用服务器 | 均支持支付宝/微信付款、全中文控制台 |
| **地域节点** | **日本（东京）首推**，其次 **新加坡** | **严禁选香港、美国、加拿大**（币安合约 API 地域限制） |
| **规格配置** | **2 核 2G 内存** · 40GB SSD（约 ¥40~60/月） | 足够同时运行美股 + 后续加密两套机器人与只读 Web 看板 |
| **操作系统** | **Ubuntu 24.04 LTS**（纯净系统镜像） | 不要选带宝塔/WordPress 的臃肿镜像 |
| **网络与安全组** | 开通固定公网 IP；防火墙**仅放行 TCP 22（SSH）**，关闭公网 8080/8081 | 看板默认绑定 `127.0.0.1:8080` / `127.0.0.1:8081`，通过 `ssh -L` 隧道安全访问 |

---

## 第二步：服务器一键初始化与获取固定公网 IP

通过 SSH 登录刚买好的服务器后，依次执行：

```bash
# 1. 拉取你的私有 Git 仓库（替换为你的仓库地址）
git clone <你的Git私有仓库URL> ~/SOP_Trading_Workspace
cd ~/SOP_Trading_Workspace

# 2. 运行一键初始化脚本（自动装 Docker、2G Swap、UFW 防火墙、每日 SQLite 备份、生成权限 600 的密钥模板）
chmod +x bot/deploy/init_vps.sh
sudo bash bot/deploy/init_vps.sh
```

脚本最后会直接打印：**`本机公网 IP: xxx.xxx.xxx.xxx`**，记下这个 IP 用于下一步绑定币安 API 白名单。

---

## 第三步：创建币安独立合约子账号与 API Key（安全红线）

1. 登录币安主账号 → **子账户管理** → 新建一个独立子账号（例如命名 `sop-us-v4`），仅向其 U 本位合约钱包划转 **`1,000 USDT`** 作为灰度资金。
2. 切换到该子账号，进入 U 本位合约设置：
   - 持仓模式设为：**单向持仓（`One-way Mode`）**；
   - 保证金模式设为：**全仓（`CROSSED`）**；
   - 默认杠杆设为：**`5x`**（真实组合风险由机器人代码锁死单笔 `1%`、总名义杠杆 `≤ 2.5x`）。
3. 进入子账号 **API 管理** → 创建系统生成的 API Key：
   - **IP 访问限制**：选择「**限制只对受信任的 IP 访问**」，填入第二步获取的服务器固定公网 IP；
   - **权限勾选**：仅勾选 **「允许读取」** 与 **「允许合约」**；
   - **绝对禁止勾选**：提现、万向划转、现货杠杆借贷。

---

## 第四步：填入密钥与启动双容器（交易容器 + 物理只读看板）

```bash
cd ~/SOP_Trading_Workspace

# 1. 填入币安子账号 API、Telegram Bot Token / Chat ID 与 TELEGRAM_ALLOWED_USER_IDS
nano bot/.env

# 2. 为只读 Web 看板设置至少 12 位强密码（该容器不加载币安密钥，非 root 10001:10001 + 127.0.0.1 隔离）
nano bot/.env.web

# 3. 确认 settings.yaml 处于 paper 纸面模式且 proxy_url 为空 ""
cat bot/config/settings.yaml | grep -E "mode:|proxy_url:|capital_cap_usdt:"
```

---

## 第五步：阶段 0 币安现网合约摸底（必做！）

在正式启动前，先在 VPS 免代理直连核查 34 只标的哪些已在币安上线、24H 成交额/点差及 `1,000U` 最小下单精度兼容性：

```bash
cd ~/SOP_Trading_Workspace/bot/deploy
docker compose run --rm sop-us-v4-bot python -m bot.runner --job inspect_equity
```

输出会同步保存到 `bot/data/binance_inspect_latest.json`，重点核对 `online=true`、`liq_ok=true`、`compat_1k=true` 的标的清单。

---

## 第六步：启动 7×24H 守护进程与渐进灰度验收

```bash
cd ~/SOP_Trading_Workspace/bot/deploy
docker compose up -d --build
# 若同时启用加密双引擎，请显式指定 --env-file ../.env.crypto：
docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml up -d --build

# 查看主机器人与只读看板日志
docker logs -f sop-us-v4-bot
```

| 灰度阶段 | 建议时长 | `settings.yaml` 设置 | 验收标准（全部达标才进下一阶段） |
| :--- | :---: | :--- | :--- |
| **1. 纸面模拟 (`paper`)** | 3~5 个交易日 | `mode: "paper"` | ① 手机 Telegram 正常收 `16:05` 战报并能响应 `/status` `/positions` `/pause` `/resume`；② 本地 `ssh -L 8080:127.0.0.1:8080` 打开 `http://127.0.0.1:8080` 输入账号密码可正常看只读看板；③ 无任何报错与漏调度 |
| **2. 半自动实盘 (`semi_auto`)** | 1~2 周 | `mode: "semi_auto"` · `capital_cap_usdt: 0.0`（全额复利，或先小额封顶 `1000.0`） | ① 收盘后收到 Telegram 内联审批卡片，点击「✅ 确认下单」后 `09:32` 精准成交；② 美股现货核对已启用 15s 客户端实时止损守护，加密永续核对已挂出 Algo 条件单；③ 引擎 A 追踪上移与 `QQQ` 核卫联动无报错 |
| **3. 全自动实盘 (`live`)** | 持续运行 | `mode: "live"` · `capital_cap_usdt: 0.0` | 连续 2 周全自动零异常后，按需把小额资金扩仓至目标规模并持续全额自动复利 |

> 每次修改 `bot/config/settings.yaml` 后，只需执行 `docker compose restart sop-us-v4-bot` 即可秒级生效。
