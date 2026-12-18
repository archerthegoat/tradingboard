# 部署指南（v8.0 Linux `systemd` 单口回环 Caddy、Active Sidecar 与 Gmail 晨报闭环）

状态：**现行生效（v8.0）**。当前推荐在常开轻量 Linux 云主机（实测基线：Ubuntu 24.04 LTS `x86_64`、`2 vCPU / 8 GB RAM + 2 GB swap`、50 GB 磁盘）上以**单口回环 Caddy 反代（`127.0.0.1:4200`）+ 四层资源与权限隔离**方式运行：入口层 `tb-caddy-proxy.service`（`127.0.0.1:4200`）按路径将 `/ai/*` 无缓冲 SSE 反代至 Active Sidecar（`127.0.0.1:4201`）、将 `/*` 反代至 Core 量化核心（`127.0.0.1:4202`，未装 Caddy 时仍向后兼容直绑 `:4200`），并辅以开源标准 SMTP / Gmail 盘前摘要（`tb-daily-digest.{timer,service}`）、Loop (b) 量化研究与 Loop (a) `tb-agent` PR 工厂；全部服务**严格仅监听本机回环**，公网零暴露；本机 Mac 仅需单条 `-L 4200` SSH 隧道，移动端直接通过 Tailscale HTTPS 代理 `:4200` 即可零 CORS 全通全站与 `/ai/*` SSE。

> 原 2026-11-06 的 Cloudflare Workers / Containers 调研结论已保留在文末「附录：历史备选方案（Cloudflare 调研）」，代码约束持续有效。

---

## 1. 架构、四层隔离排班与安全边界

### 1.1 GCP 同机单口回环 Caddy + 四层资源与权限隔离拓扑（`2 vCPU / 8 GB RAM + 2 GB swap`）

```text
[Mac 单条隧道 ssh -N -L 127.0.0.1:4200:127.0.0.1:4200]  或  [Tailscale HTTPS -> 127.0.0.1:4200]
                                      │
                                      ▼
           ┌───────────────────────────────────────────────────┐
           │  tb-caddy-proxy.service (127.0.0.1:4200)          │  零公网端口 · auto_https off · 零注入 Token
           │   ├─ /ai/*  (flush_interval -1 SSE) ─▶ 127.0.0.1:4201 (tb-ai-sidecar.service)
           │   └─ /*     ─────────────────────────▶ 127.0.0.1:4202 (tradingboard-server.service)
           └───────────────────────────────────────────────────┘
```

| 隔离层 | 服务 / 定时器单元 | 运行账号与网络边界 | 资源上限与凭据边界 |
| --- | --- | --- | --- |
| **入口层 · 单口回环 Caddy 反代** | `tb-caddy-proxy.service`（[`ops/systemd/tb-caddy-proxy.service.tmpl`](../ops/systemd/tb-caddy-proxy.service.tmpl)、[`ops/caddy/Caddyfile.tmpl`](../ops/caddy/Caddyfile.tmpl)） | 主运维账号，仅监听 `127.0.0.1:4200`（`auto_https off`） | `MemoryMax=128M`、`NoNewPrivileges=true`、`ProtectSystem=strict`、`PrivateTmp=true`；**零任何 Token 或凭据**（严禁在 `Caddyfile` 注入 `X-TB-*` 鉴权头）；`/ai/*` 强制 `flush_interval -1` 无缓冲 SSE |
| **Layer 1 · Core 量化核心** | `tradingboard-server.service` + `tradingboard-refresh{,-catchup,-weekly}` | 主运维账号，启用 Caddy 时仅监听 `127.0.0.1:4202`（未装 Caddy 时向后兼容 `:4200`） | `MemoryMax=3G`、单线程 BLAS、`0 LLM`、`0 个人持仓`、浏览器侧 `0 useMutation` / `0 /api/*` 写；读写 `data/tradingboard.sqlite`（Migration #28 WAL + `screen_snapshots` 持久化快照） |
| **Layer 2 · Active Sidecar & Gmail Notifier** | `tb-ai-sidecar.service`（[`ops/systemd/tb-ai-sidecar.service.tmpl`](../ops/systemd/tb-ai-sidecar.service.tmpl)）+ `tb-daily-digest.{service,timer}`（[`ops/systemd/tb-daily-digest.service.tmpl`](../ops/systemd/tb-daily-digest.service.tmpl)、[`ops/systemd/tb-daily-digest.timer`](../ops/systemd/tb-daily-digest.timer)） | 独立隔离服务，仅监听 `127.0.0.1:4201` | `Nice=5`、`MemoryMax=512M`、`ProtectSystem=strict`、`ProtectHome=read-only`、`NoNewPrivileges=true`、`UMask=0077`、`UV_CACHE_DIR=__STATE_DIR__/uv-cache`；`sidecar.env` **仅持** `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`/`DEEPSEEK_KEY_FILE` + 可选只读纯百分比 `TB_PRIVATE_HOLDINGS_FILE` + 可选标准库 SMTP/Gmail 凭据（零 `TB_HUMAN_TOKEN`、零 `GITHUB_TOKEN`、零 SQLite 直写） |
| **Layer 3 · Loop (b) DeepSeek Quant R&D** | `tb-research-loop.{service,timer}`（[`ops/systemd/tb-research-loop.service.tmpl`](../ops/systemd/tb-research-loop.service.tmpl)） | 隔离研究账号，仅访问 Core 回环端口与 DeepSeek API（零 GitHub 写权限） | `Nice=15`、`IOSchedulingClass=idle`、`CPUQuota=75%`、`MemoryMax=1536M`；`research.env` 仅持 `TB_AGENT_TOKEN` + `DEEPSEEK_KEY_FILE`（Role-3 批判子进程额外剥离 `TB_AGENT_TOKEN`，零 `TB_HUMAN_TOKEN`） |
| **Layer 4 · Loop (a) Mode B PR 工厂** | `tb-agent-pr-worker.{service,timer}`（[`ops/systemd/tb-agent-pr-worker.service.tmpl`](../ops/systemd/tb-agent-pr-worker.service.tmpl)） | 无 `sudo` 专用账号 `tb-agent`，内核防火墙阻断 `:4200`/`:4201`/`:4202` 与云元数据 | `Nice=19`、`IOSchedulingClass=idle`、`CPUQuota=75%`、`MemoryMax=2G`、`PYTEST_ADDOPTS=-n 1`、`TB_MODE_B_DAILY_CAP=2`；仅持最小权限非 Owner GitHub App（关 `workflows`/`administration`） |

### 1.2 CST（`Asia/Shanghai`）与美股盘前零碰撞错峰排班表

| 时间窗口 | 周期 | 触发单元 / 动作 | 资源与目标 |
| --- | --- | --- | --- |
| **`02:00 CST`** | 每日 | `tb-research-loop.timer`（**Loop b**） | DeepSeek 夜间错峰优惠时段生成 3–5 组低自由度 `strategy/3` 候选、跑两阶段 `qualify` 与 Role-3 零上下文证伪并产出 Daily Human OOS Review Inbox（`Nice=15`, `CPUQuota=75%`, `MemoryMax=1536M`） |
| **`03:30` / `04:30 CST`** | 每日 | `tb-agent-pr-worker.timer`（**Loop a**，`tb-agent`） | 避开 Loop b 与早间刷新窗口，单核 `PYTEST_ADDOPTS=-n 1`、`TB_MODE_B_DAILY_CAP=2` 处理 Owner `agent-ok` Issue 与 Draft PR 自修（`Nice=19`, `CPUQuota=75%`, `MemoryMax=2G`） |
| **`07:00 CST`** | 周二–周六 | `tradingboard-refresh.timer`（**Core 日刷 + 快照预热**） | 美股收盘后执行全量数据刷新 → 备份（保留 14 天）→ `tb warm` 持久化预压缩 `screen_snapshots` 至 SQLite |
| **`07:15 CST`** | 周二–周六 | **Sidecar Morning Brief 预热** | 在 `07:00` 刷新递增 `meta.generation` 后预热 `GET http://127.0.0.1:4201/ai/morning-brief`，使早间打开 `/radar` 命中代际缓存（`<50ms`） |
| **`08:15` / `13:15 CST`** | 周二–周六 | `tradingboard-refresh-catchup.timer`（**幂等补拉**） | 补齐延迟源与 `13:15`（美东午夜后）Massive 免费档 EOD 全量 SPX/FX 并刷新 `tb warm`；全量新鲜时零外部请求 |
| **`10:00 CST`** | 每周六 | `tradingboard-refresh-weekly.timer`（**周度维护**） | CFTC COT + SSGA 免费 ETF 持仓 + 全市场 EDGAR + Shiller + 分红同步 + `tb warm` |
| **`12:30 UTC`（`08:30 ET` / `20:30 CST`）** | 周一–周五 | `tb-daily-digest.timer`（**开源 SMTP/Gmail 盘前晨报**） | 调用 `sidecar/notifier.py --mode morning` 汇总宏观态势、`State 1/2/3`、`vol_term` 门控、触发告警、待审 `pending_review` 研报与 DeepSeek 摘要，经严格脱敏后通过标准 SMTP/Gmail 发送（可按需自定 `OnCalendar` 并增配 `--mode alerts` 24h 去重告警） |

- **Web / API 常驻服务**：`tradingboard-server.service`（模板：[`ops/systemd/tradingboard-server.service.tmpl`](../ops/systemd/tradingboard-server.service.tmpl)）
  - 启用单口回环 Caddy（`tb-caddy-proxy.service`）时，Caddy 占用 `127.0.0.1:4200` 并将 `/*` 转发至 Core `127.0.0.1:4202`、`/ai/*` 转发至 Sidecar `127.0.0.1:4201`；未启用 Caddy 时 Core 仍向后兼容直绑 `127.0.0.1:4200`（`--timeout-keep-alive 75` + `/assets` `immutable` 强缓存 + `Cache-Control: private, max-age=60, stale-while-revalidate=3600`）；
  - `Restart=always`、`RestartSec=5`，日志追加至 `data/logs/server.log`。
- **每日盘后定时刷新与备份**：`tradingboard-refresh.timer` + `tradingboard-refresh.service`（模板：[`ops/systemd/tradingboard-refresh.timer`](../ops/systemd/tradingboard-refresh.timer)、[`ops/systemd/tradingboard-refresh.service.tmpl`](../ops/systemd/tradingboard-refresh.service.tmpl)、运行脚本 [`ops/systemd/refresh-job.sh`](../ops/systemd/refresh-job.sh)）
  - 每周二至周六 **`07:00:00 Asia/Shanghai`**（`Persistent=true`，关机错过后开机补跑）；
  - 依次执行 `make refresh`（零 FMP；`.env` 配有 `MASSIVE_API_KEY` 时自动走 Massive + 长桥指数 + FRED 利率/WTI，否则默认 Yahoo v8 + Nasdaq 日历 + FRED + CBOE + CFTC + 长桥资金流，含 65 只自定义赛道成分股核心流向）→ `make refresh-spx SOURCE=<massive|yahoo>`（自动按 `MASSIVE_API_KEY` 切换，可由 `TB_SPX_SOURCE` 覆盖）→ 若已配置 `SEC_USER_AGENT` 则执行 `make refresh-fundamentals`（观察池 EDGAR `submissions` 门控检查）→ `make backup` → 清理超过 14 天的本地 `data/backups/*.sqlite` → `tb warm` 预热核心屏并持久化预压缩 `screen_snapshots`（保留 SLA/刷新非 0 退出码供 `systemd` 监控）；
  - 可选异地备份：在 `.env` 中设置 `TB_GCS_BACKUP_BUCKET=gs://<your-backup-bucket>/tradingboard` 且主机已登录 `gcloud` 时，自动上传最新 `.sqlite` 备份。
- **发布闭环（方案 1：CI 离线守门 + 只读 Deploy Key + 本地一键 `make deploy`）**：
  - GitHub Secrets 中**不存放任何服务器 SSH 私钥**；
  - 云端 VM 仅持有一把 GitHub **只读 Deploy Key**（不可写回仓库）；
  - 本地合入 `main` 并 `git push origin main`、确认 `.github/workflows/ci.yml` 全绿后，在本机运行 `TB_DEPLOY_HOST=<ssh-alias> make deploy`，通过云端 [`scripts/deploy-linux.sh`](../scripts/deploy-linux.sh) 完成带 3 层护栏与重启后自动 `tb warm` 的安全上线。

---

## 2. 云主机环境前置（Ubuntu 24.04 LTS）

1. **安装核心运行时**：
   - `uv`（托管 Python 3.12）、`Node.js 24`（`npm`）、`sqlite3`、`longbridge` CLI；
   - **⚠️ 关键避坑（Ubuntu 24.04 系统 Python 3.12.3 `sqlite3` 兼容问题）**：Ubuntu 24.04 自带 `/usr/bin/python3.12`（`3.12.3`）会对 `backend/app/data/store.py` 中的 `?1` 编号参数触发 `DeprecationWarning`，在 `pytest` `filterwarnings = ["error"]` 门控下会报错。**务必设置 `UV_PYTHON_PREFERENCE=managed`**（仓库中的 `systemd` 模板、`scripts/deploy-linux.sh` 与 `.github/workflows/ci.yml` 均已内置该变量），让 `uv` 自动使用托管的 Python `3.12.5+`：
     ```bash
     export UV_PYTHON_PREFERENCE=managed
     uv python install 3.12
     ```
2. **长桥无头认证（Headless VM）**：
   ```bash
   LONGBRIDGE_REGION=global longbridge auth login --auth-code
   ```
   按终端提示在浏览器完成授权码登录，并用 `LONGBRIDGE_REGION=global longbridge quote SPY.US` 验证美股行情可达。
3. **环境变量 `.env`**：
   ```bash
   cp .env.example .env
   chmod 600 .env
   # 按需填入 MASSIVE_API_KEY、SEC_USER_AGENT、TB_AGENT_TOKEN、TB_HUMAN_TOKEN、可选 TB_GCS_BACKUP_BUCKET 等
   # ⚠️ 注意：若不自定义数据库路径，请删除或注释 `.env` 中留空的 `TRADINGBOARD_DB=` 行
   # （否则空字符串会被解析为当前目录导致 SQLite 无法打开）；纯长桥模式下无 `.env` 亦可正常启动
   ```
4. **`2 GB swap` 内存缓冲（同机运行 4 层服务推荐配置）**：
   ```bash
   sudo fallocate -l 2G /swapfile
   sudo chmod 600 /swapfile
   sudo mkswap /swapfile
   sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
   echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-tb-swap.conf >/dev/null
   sudo sysctl -p /etc/sysctl.d/99-tb-swap.conf
   ```

---

## 3. SQLite WAL 在线无损迁移（源机 → 云端）

请勿直接 `scp` 运行中的 `data/tradingboard.sqlite`（WAL 模式下可能丢失未 checkpoint 的写入）。请使用 `.backup` 生成一致性快照并校验 SHA-256：

```bash
# 1) 在源机（如本机 Mac）生成一致性快照并计算摘要
sqlite3 data/tradingboard.sqlite ".backup /tmp/tb-mig.sqlite"
shasum -a 256 /tmp/tb-mig.sqlite

# 2) 传输到云端临时路径后停服落盘并核对完整性
scp /tmp/tb-mig.sqlite <ssh-alias>:/tmp/tb-mig.sqlite
ssh <ssh-alias> '
  set -euo pipefail
  sha256sum /tmp/tb-mig.sqlite
  sqlite3 /tmp/tb-mig.sqlite "PRAGMA integrity_check;"
  mkdir -p ~/tradingboard/data
  mv /tmp/tb-mig.sqlite ~/tradingboard/data/tradingboard.sqlite
  chmod 600 ~/tradingboard/data/tradingboard.sqlite
'
```

---

## 4. `systemd` 安装与受限 `sudoers` 配置

在云主机仓库根目录执行：

```bash
# 1) 安装依赖并构建前端
UV_PYTHON_PREFERENCE=managed make install
cd frontend && npm run build && cd ..

# 2) 预览渲染后的 unit 文件（默认写入 data/systemd/）
make systemd-render

# 3) 安装到 /etc/systemd/system/ 并启用服务与定时器
make systemd-install

# 可选：手动启用 08:15 幂等补拉与周六 10:00 周度维护定时器（不改动受门控的 Makefile）
SYSTEMD_PATH="$(dirname "$(command -v uv 2>/dev/null || echo /usr/local/bin/uv)"):$(dirname "$(command -v node 2>/dev/null || echo /usr/local/bin/node)"):$(dirname "$(command -v longbridge 2>/dev/null || echo /usr/local/bin/longbridge)"):/usr/local/bin:/usr/bin:/bin"
for unit in tradingboard-refresh-catchup tradingboard-refresh-weekly; do
  sed -e "s#__USER__#$USER#g" -e "s#__REPO__#$PWD#g" -e "s#__PATH__#$SYSTEMD_PATH#g" \
    "ops/systemd/${unit}.service.tmpl" \
    | sudo tee "/etc/systemd/system/${unit}.service" >/dev/null
  sudo cp "ops/systemd/${unit}.timer" /etc/systemd/system/
done
sudo systemctl daemon-reload
sudo systemctl enable --now tradingboard-refresh-catchup.timer tradingboard-refresh-weekly.timer

# 4) 验证服务状态与回环探活
systemctl status tradingboard-server.service tradingboard-refresh.timer
curl -sf http://127.0.0.1:4200/api/screens/market >/dev/null && echo "OK"
```

如需在非交互 SSH 下执行 `make deploy` 而无需手动输入 sudo 密码，可在云端用 `sudo visudo -f /etc/sudoers.d/tradingboard-deploy` 配置**最小权限白名单（仅放行明确服务重启）**：

```sudoers
<user> ALL=(root) NOPASSWD: /usr/bin/systemctl restart tradingboard-server.service
<user> ALL=(root) NOPASSWD: /usr/bin/systemctl restart tb-ai-sidecar.service
```

卸载命令：`make systemd-uninstall`。

---

## 5. GitHub 只读 Deploy Key 与一键发布闭环

### 5.1 一次性配置云端只读 Deploy Key

在云主机上为 GitHub 生成专用只读密钥（切勿使用个人主 SSH Key）：

```bash
ssh-keygen -t ed25519 -f ~/.ssh/tradingboard_deploy_ro -N "" -C "tradingboard-vm-readonly"
cat ~/.ssh/tradingboard_deploy_ro.pub
```

1. 将公钥添加到 GitHub 仓库 `Settings → Deploy keys`（**不要勾选 Allow write access**）；
2. 在云主机 `~/.ssh/config` 为该仓库绑定专用 Host 别名，切换 `origin` 为 SSH 并测通只读拉取：
   ```bash
   git remote set-url origin git@github-tb:<owner>/tradingboard.git
   git fetch origin main
   ```

> **远程代理开发机（模式 B，如 `gcp-dev`）身份隔离注意**：生产运行机仅持上述只读 Deploy Key；若后续配置可发 PR 的远程代理开发机（`gcp-dev`），**严禁写入仓库 Owner 个人 PAT 或 Admin 凭据**，必须按 [`docs/GOVERNANCE.md §5.5`](GOVERNANCE.md#55-远程代理--模式-b-身份隔离与-bot-pr-守卫bot-path-guard) 使用专用最小权限 GitHub App（`[bot]`，不授 `workflows: write`）或独立机器账号，并配合 GitHub Ruleset 锁死仅允许推送 `agent/**` 分支。

### 5.2 日常发布（`make deploy`）

本地合入 `main` 并推送、确认 GitHub Actions `ci.yml` 全绿后，在本机终端运行：

```bash
git push origin main
TB_DEPLOY_HOST=<ssh-alias> make deploy
# 若云端仓库不在 ~/tradingboard 或需自定义 SSH 参数：
# TB_DEPLOY_HOST=<ssh-alias> TB_DEPLOY_DIR=/opt/tradingboard TB_SSH_OPTS="-p 443" make deploy
```

[`scripts/deploy-linux.sh`](../scripts/deploy-linux.sh) 内置 **3 层安全护栏**：
1. **工作区与刷新锁保护**：校验 `git status --porcelain` 为空、当前分支为 `main`；若 `tradingboard-refresh.service` 正在跑盘后刷新，轮询等待其结束（超时则中止，避免写锁冲突）；仅允许 `git pull --ff-only origin main`。
2. **构建成功再重启**：在 `UV_PYTHON_PREFERENCE=managed UV_FROZEN=1` 下执行 `make install` 与 `cd frontend && npm run build`（绝不改写远端 `uv.lock`）；任意一步失败立即非零退出，**绝不重启仍在正常服务的旧进程**。重启前再次确认刷新定时器未在构建期间启动。
3. **重启后实测探活、快照预热与 Sidecar 联动**：自动检测主机是否已激活 `tb-caddy-proxy.service`（活跃则探活 Core `http://127.0.0.1:4202/api/screens/market`，否则向后兼容探活 `http://127.0.0.1:4200/api/screens/market`）；在构建全绿后执行 `systemctl restart tradingboard-server.service`，确认 Core 返回 HTTP `200` 并调用 `tb warm` 落盘 `screen_snapshots`；若主机已启用 `tb-ai-sidecar.service`，自动重启并探活 `http://127.0.0.1:4201/ai/health`（未配置 DeepSeek Key 仅打印非致命提示，进程异常崩溃则阻断部署），最终输出 `DEPLOY PASS`。

### 5.3 故障回滚与可选演进（方案 2）

- **快速回滚**：若新版本探活失败，可在云主机查看 `journalctl -u tradingboard-server.service -n 50` 与 `data/logs/server.log`，或在本地对 `main` 执行 `git revert -m 1 HEAD && git push origin main` 后再次 `TB_DEPLOY_HOST=<ssh-alias> make deploy`。
- **演进为 GitHub Actions 自动部署（可选方案 2）**：后续若需在手机端通过 GitHub Actions 按钮触发上线，可复用同一份 `scripts/deploy-linux.sh`，但必须在云主机配置独立低权限密钥并在 `~/.ssh/authorized_keys` 中加上 `command="<home-dir>/tradingboard/scripts/deploy-linux.sh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding`（`ForceCommand` 锁死仅可执行固定部署脚本，绝不开放交互 shell），且所有主机/端口/用户名/密钥均走 GitHub Secrets。

---

## 6. 本机与移动端安全访问

- **Mac 本机（v8.0 单口 Caddy 模式下仅需单条 `-L 4200` SSH 隧道！）**：
  - 停用旧 macOS LaunchAgents：`make serve-uninstall && make schedule-uninstall`；
  - 启用 `tb-caddy-proxy.service` 后，现有单条保活 SSH 隧道 **`ssh -N -L 127.0.0.1:4200:127.0.0.1:4200 <ssh-alias>`** 即可同源贯通 Web UI、Core `/api/*` 与 Active Sidecar `/ai/*`（含无缓冲 SSE，零 CORS）；
  - 若尚未启用 Caddy，仍向后兼容双端口隧道 `ssh -N -L 127.0.0.1:4200:127.0.0.1:4200 -L 127.0.0.1:4201:127.0.0.1:4201 <ssh-alias>`。
- **移动端 / 多设备（Tailscale 私网 HTTPS）**：
  - 在云主机启用 `tailscale serve` 将 Tailscale 私网 HTTPS 代理至 `http://127.0.0.1:4200`：在 Caddy 单口拓扑下自动同时覆盖 Web UI、Core API 与 Active Sidecar `/ai/*` SSE，保持公网防火墙零入站业务端口且零跨源问题。

---

## 7. Mode B 7×24 隔离 PR 工厂运维指南

用于运行 Loop (a) 无人值守公仓 Draft PR 工厂（详见 [`docs/GOVERNANCE.md §5.5`](GOVERNANCE.md#55-远程代理--模式-b-身份隔离与-bot-pr-守卫bot-path-guard)），与生产 `:4200` 服务及外部私有研究闭环严格物理/权限隔离。仓内已完整版本化全部运行件与模板：

- **工作器脚本**：[`scripts/mode_b_worker.py`](../scripts/mode_b_worker.py)（纯 Python 3.12 标准库，支持 `--once`、`--auto-fix-open-prs`、`--fix-open-prs`、`--dry-run` 与 `--sync-open-prs`；内置 `fcntl.flock` 状态锁、GitHub App 60 分钟 JWT 签发、瞬态 `chmod 700` `GIT_ASKPASS`、worktree 只读依赖复用、CI 失败与 Owner 评审有界自修闭环、孤儿分支 `--force-with-lease` 重试及事件分页，仓库内零厂商 SDK 与密钥）；
- **统一编码代理适配模板**：[`scripts/mode_b_runner.sh`](../scripts/mode_b_runner.sh)（供应商无关非交互包装器，读取 `TB_ISSUE_SPEC_FILE` 与可选 `TB_REVIEW_FEEDBACK_FILE`，自动内嵌 Mode B 硬边界 `<= 8` 文件 / `<= 200` 生产行 / `<= 400` 测试行 / `BARE_IF_LIMIT = 0`，并在 runner 内仅跑快速定向检查，把权威全量 `make check` 收口至 `mode_b_worker.py` 单次执行以减半 2-vCPU 峰值负载）；
- **`systemd` 模板**：[`ops/systemd/tb-agent-pr-worker.service.tmpl`](../ops/systemd/tb-agent-pr-worker.service.tmpl) 与 [`ops/systemd/tb-agent-pr-worker.timer`](../ops/systemd/tb-agent-pr-worker.timer)（CST `03:30,04:30` 错峰触发）；
- **Issue 表单模板**：[`.github/ISSUE_TEMPLATE/agent_task.yml`](../.github/ISSUE_TEMPLATE/agent_task.yml)（默认仅挂 `agent-candidate`，**绝不自动挂 `agent-ok`**）；
- **周度高信噪比只读候选扫描器**：[`scripts/scan_agent_issues.py`](../scripts/scan_agent_issues.py)（严格排除 `T1` / `gate_infra` / `backend/app/domain/**` / 锁文件 / `docs/PRD.md` 与治理热点文件锁，优先排序外科手术式 `oxlint_warning` / `todo_shortcut_comment` 与 AST 校验后的真实未测模块，输出含一键 Owner `gh issue create` 命令的 Markdown/JSON 候选清单）。

### 7.1 安全、凭据与资源隔离边界

- **低权运行账号与 `systemd` 沙箱加固**：以独立无 `sudo` 系统账号 `tb-agent`（模板占位 `__USER__`）运行于隔离工作目录（`<agent-home>/tradingboard`），`systemd` 服务强制 `UMask=0077`、`Nice=19`、`IOSchedulingClass=idle`、`CPUQuota=75%`、`MemoryMax=2G`、`TasksMax=256`、`NoNewPrivileges=true`、`ProtectSystem=strict`、`ProtectHome=read-only`、`PrivateTmp=true`、`RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6` 与受限 `ReadWritePaths=__STATE_DIR__ __REPO__`；通过 `HOME=__STATE_DIR__/home`、`XDG_CONFIG_HOME`、`XDG_CACHE_HOME`、`npm_config_cache=__STATE_DIR__/npm-cache`、`PYTEST_ADDOPTS=-n 1` 与 `TB_MODE_B_DAILY_CAP=2` 避免 `ProtectSystem=strict` 下 `$HOME` 只读崩溃与 2-vCPU/OOM 抖动；主机内核防火墙阻断该账号访问本机 `:4200`/`:4201`/`:4202` 与云元数据服务，绝不接触生产数据库或私有 `.env`。
- **最小权限 GitHub App 短时签发与零泄露 `GIT_ASKPASS`**：仅持有专用非 Owner GitHub App（`[bot]` 身份），在 `<worker-state-dir>/worker.env`（`chmod 600`）配置 `TB_GITHUB_APP_ID`、`TB_GITHUB_APP_INSTALLATION_ID` 与 `TB_GITHUB_APP_PRIVATE_KEY_FILE`（私钥 `chmod 600`，由工作器每轮通过 `openssl` 本地签发 RS256 JWT 换取 60 分钟短时安装令牌；无 App 配置时可回退环境变量 `GITHUB_TOKEN`）。仓库权限限定 `contents: write`、`pull_requests: write`、`issues: read`（如需自动写状态评论可授 `issues: write`），**严禁授予 `workflows` 或 `administration`**，绝不配置 Owner PAT 或 `TB_HUMAN_TOKEN`。远端 `git fetch`/`push` 仅通过瞬态 `chmod 700` `GIT_ASKPASS` 注入令牌并在命令结束后立即删除，绝不落盘凭据或写入 `~/.git-credentials`。
- **非信任 Runner 环境变量彻底清洗**：调用 `TB_MODE_B_RUNNER_CMD` 前，`_sanitized_runner_env()` 默认剥离 `GITHUB_TOKEN`、`GH_TOKEN`、`TB_WRITE_TOKEN`、`TB_AGENT_TOKEN`、`TB_HUMAN_TOKEN`、`TB_GITHUB_APP_*`、`GIT_ASKPASS` 与全部 `*_API_KEY` / `*_TOKEN` / `*_SECRET` / `*PRIVATE_KEY*` 变量，使编码代理无法直接 `git push` 或调用 GitHub API 绕过本地门控；若外部编码 CLI 需单一模型供应商密钥，可在 `worker.env` 显式设置 `TB_MODE_B_RUNNER_PASS_ENV=<KEY_NAME>` 精确放行（GitHub 与 `TB_*` 鉴权变量永久硬阻断，不可放行）。
- **Worktree 只读依赖复用与预检硬锁**：每次 `git worktree add` 后自动将主仓已安装的 `frontend/node_modules` 与 `backend/.venv` 只读软链/映射（`UV_PROJECT_ENVIRONMENT` + `UV_NO_SYNC=1`）进隔离 worktree，确保默认 `make check` 开箱通过，并在 `git status`/`commit` 及 worktree 清理前强制解除软链（绝不暂存或修改主仓依赖）。配合 GitHub Repository Ruleset 仅允许推送 `agent/issue-*`（`agent/**`）分支并提交 **Draft PR**（`main` 零 Bypass，须经全部 4 项 Required CI 且仅允许 `--no-ff` 合入），本地强制预检 `make check` 与 `scripts/check_bot_pr_guard.py --force`（**≤ 8 个非生成/非夹具文件、≤ 200 生产代码净增行、≤ 400 测试代码净增行**，永久阻断 `T1` / `gate_infra` / `backend/app/domain/**` / `docs/PRD.md` / 依赖锁文件与反自评弱化）。

### 7.2 模板渲染、`worker.env`、日常巡检与自修闭环

以下运维命令在主机管理员会话下执行（状态与逐单日志目录以占位路径 `<worker-state-dir>` 表示，切勿在文档或脚本中硬编码真实账号路径、主机名、IP、App ID 或私钥路径）：

```bash
# 0) 配置受限 worker.env（chmod 600，绝不入库）
cat <<'EOF' | sudo tee <worker-state-dir>/worker.env >/dev/null
TB_MODE_B_REPO_SLUG=<owner>/tradingboard
TB_GITHUB_APP_ID=<app-id>
TB_GITHUB_APP_INSTALLATION_ID=<installation-id>
TB_GITHUB_APP_PRIVATE_KEY_FILE=<worker-state-dir>/github-app.pem
TB_MODE_B_RUNNER_CMD=<agent-home>/tradingboard/scripts/mode_b_runner.sh
TB_AGENT_CLI_CMD=<non-interactive-coding-cli-reading-stdin>
# 可选：仅精确放行编码 CLI 所需的单个模型供应商 API Key
# TB_MODE_B_RUNNER_PASS_ENV=<PROVIDER_API_KEY>
# <PROVIDER_API_KEY>=<secret>
EOF
sudo chmod 600 <worker-state-dir>/worker.env

# 1) 渲染并安装加固版 systemd 模板（将 __USER__/__REPO__/__STATE_DIR__/__PATH__ 替换为目标隔离环境）
sed \
  -e "s#__USER__#<agent-user>#g" \
  -e "s#__REPO__#<agent-home>/tradingboard#g" \
  -e "s#__STATE_DIR__#<worker-state-dir>#g" \
  -e "s#__PATH__#<agent-path>#g" \
  ops/systemd/tb-agent-pr-worker.service.tmpl \
  | sudo tee /etc/systemd/system/tb-agent-pr-worker.service >/dev/null
sudo cp ops/systemd/tb-agent-pr-worker.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tb-agent-pr-worker.timer

# 2) 查看 7×24 定时器与服务状态
systemctl status tb-agent-pr-worker.timer tb-agent-pr-worker.service

# 3) 手动立即触发一次单轮巡检（含无新单时自动执行有界 CI/评审自修）
sudo systemctl start tb-agent-pr-worker.service

# 4) 查看最近 100 行 systemd 执行日志、状态锁与逐单运行日志（只读）
journalctl -u tb-agent-pr-worker.service -n 100 --no-pager
cat <worker-state-dir>/state.json
ls -lt <worker-state-dir>/logs | head -n 20

# 5) 独立运行 CI 失败与 Owner 评审自修闭环（仅消费 Owner 评论与失败 check-runs，单 PR 最多 2 轮）
cd backend && uv run python ../scripts/mode_b_worker.py \
  --fix-open-prs --repo-dir .. --state-dir <worker-state-dir>

# 6) 同步落后于 origin/main 的开放 agent/issue-* Draft PR（遇冲突自动 abort 并留言提示）
cd backend && uv run python ../scripts/mode_b_worker.py \
  --sync-open-prs --repo-dir .. --state-dir <worker-state-dir>

# 7) 周度高信噪比只读扫描安全 T2 候选（输出含一键 Owner `gh issue create` 命令；绝不自动挂 agent-ok）
cd backend && uv run python ../scripts/scan_agent_issues.py --format md --limit 10
```

> **关于 `scan_agent_issues.py` 作者身份契约**：`mode_b_worker.py` 与 `check_bot_pr_guard.py` 均强校验 `issue.user.id == owner_id`。请直接复制扫描器摘要中的一键 Owner `gh issue create` 命令在本人终端创建 Issue；切勿以 GitHub App `[bot]` 凭据执行 `--create-draft`（Bot 创建的 Issue 即使后续由 Owner 打标 `agent-ok` 也会被 `author_not_owner` 永久拒绝）。

### 7.3 紧急暂停与恢复

- **软熔断（推荐，不改 systemd 状态）**：通过状态目录下的 `PAUSE` 熔断文件即时暂停派单与自修，定时触发将直接输出 `PAUSED` 并以 `0` 退出（零 GitHub API 调用）：
  ```bash
  # 暂停派单
  touch <worker-state-dir>/PAUSE

  # 恢复派单
  rm -f <worker-state-dir>/PAUSE
  ```
- **停用定时器（彻底停止定时唤醒）**：
  ```bash
  # 紧急停止定时器
  sudo systemctl stop tb-agent-pr-worker.timer

  # 恢复定时唤醒
  sudo systemctl start tb-agent-pr-worker.timer
  ```

### 7.4 认领门槛、并发锁、幂等防重与有界自修

- **并发锁与原子落盘**：`--once`、`--fix-open-prs` 与 `--sync-open-prs` 统一抢占 `<worker-state-dir>/worker.lock` 非阻塞排他 `fcntl.flock` 锁，并发重叠时安全返回 `LOCKED` 不改写 `state.json`，避免状态竞争。
- **Owner 白名单认领（分页校验）**：仅认领由仓库 Owner 创建**且**分页事件核验由 Owner 亲自打标 `agent-ok` 的开放 Issue，且仅在隔离 `git worktree` 干净拉取最新 `origin/main` 后开工；若前次推送成功但创建 PR 失败留下孤儿 `agent/issue-<N>` 远端分支，重试时在确认无开放 PR 后以 `--force-with-lease` 安全覆写。
- **幂等防重与有界自修**：若仓库已存在对应 `agent/issue-<N>` 开放 PR，派单阶段以 `open_pr_exists` 跳过；当开启 `--auto-fix-open-prs`（默认随 `systemd` 模板启用）或独立运行 `--fix-open-prs` 时，工作器仅针对失败的已完成 CI check-runs 或**严格匹配 `owner_id`** 的新评审意见触发有界自修（默认 `max_fix_rounds=2` 持久化于 `state.json`），经本地 `make check` 与 `check_bot_pr_guard.py --force` 全绿后推送修复提交并在 PR 留存简洁状态记录。
- **每日配额与失败上限**：受每日最大派单配额上限（模板默认 `TB_MODE_B_DAILY_CAP=2`，触顶返回 `DAILY_CAP_REACHED` 待次日 UTC 归零）与单 Issue 失败重试次数上限约束，避免异常环境（如测试超时）引发死循环重试。

---

## 8. 单口回环 Caddy、Active Sidecar（`:4201`）、Gmail 晨报推送与单向同步桥（v8.0）

### 8.1 单口回环 Caddy 反代（`tb-caddy-proxy.service`）与一键幂等安装（`scripts/install-sidecar-linux.sh`）

- **Caddy 模板**：[`ops/caddy/Caddyfile.tmpl`](../ops/caddy/Caddyfile.tmpl) 与 [`ops/systemd/tb-caddy-proxy.service.tmpl`](../ops/systemd/tb-caddy-proxy.service.tmpl)（`MemoryMax=128M`、`NoNewPrivileges=true`、`ProtectSystem=strict`、`PrivateTmp=true`、`auto_https off`）：
  - 仅监听 `http://127.0.0.1:4200`（零公网端口，**严禁注入任何 `X-TB-*` 鉴权头**）；
  - `/ai/*` 转发至 `127.0.0.1:4201` 并显式启用 `flush_interval -1` 实现真无缓冲 SSE；
  - `/*` 转发至 `127.0.0.1:__CORE_PORT__`（启用 Caddy 时默认 `4202`）。
- **幂等安装脚本（`T1` 保护）**：[`scripts/install-sidecar-linux.sh`](../scripts/install-sidecar-linux.sh)（亦可通过 `make sidecar-install` 调用）：
  - 渲染并安装 `tb-ai-sidecar.service`，按需叠加 `--with-caddy`（渲染 `Caddyfile` + 安装 `tb-caddy-proxy.service`）与 `--with-digest`（安装 `tb-daily-digest.{service,timer}`）；
  - 创建 `chmod 700` 状态/缓存/收件箱目录（含 `uv-cache`）；若 `<sidecar-state-dir>/sidecar.env` 尚不存在，自动从 Core `.env` **仅安全抽取 `TB_AGENT_TOKEN`** 写入 `chmod 600` 的 `sidecar.env`（**硬拒绝复制 `TB_HUMAN_TOKEN` 或 `TB_WRITE_TOKEN`**），并输出 1 行指引告知操作者放置 `DEEPSEEK_KEY_FILE` 与可选 `smtp.env`。

```bash
# 在云主机安装 Active Sidecar + 单口回环 Caddy (:4200 -> :4201 / :4202) + 盘前 Gmail 晨报定时器
sudo apt-get install -y caddy   # 仅需单二进制 caddy（若启用 --with-caddy）
./scripts/install-sidecar-linux.sh --with-caddy --with-digest

# 验证三服务状态与同源无 CORS 探活
systemctl status tb-caddy-proxy.service tradingboard-server.service tb-ai-sidecar.service tb-daily-digest.timer
curl -sf http://127.0.0.1:4200/api/screens/market >/dev/null && echo "CORE OK"
curl -sf http://127.0.0.1:4200/ai/health && echo
```

### 8.2 Active DeepSeek Command Harness（`tb-ai-sidecar.service`，Layer 2）

- **模板**：[`ops/systemd/tb-ai-sidecar.service.tmpl`](../ops/systemd/tb-ai-sidecar.service.tmpl)（绑定 `127.0.0.1:4201`，`Nice=5`、`MemoryMax=512M`、`ProtectSystem=strict`、`ProtectHome=read-only`、`NoNewPrivileges=true`、`UMask=0077`、`Environment=UV_CACHE_DIR=__STATE_DIR__/uv-cache`、`ReadWritePaths=__STATE_DIR__`，修复只读家目录下 `uv run --no-sync` 缓存写入失败问题）。
- **最小凭据 `sidecar.env`（`chmod 600`，绝不入库）**：
  ```bash
  # 启用 Caddy 时直指 Core 127.0.0.1:4202（未启用 Caddy 时指向 127.0.0.1:4200）
  TB_API_URL=http://127.0.0.1:4202
  TB_AGENT_TOKEN=<agent-token>
  DEEPSEEK_API_BASE=https://api.deepseek.com
  DEEPSEEK_KEY_FILE=<sidecar-state-dir>/deepseek.key
  DEEPSEEK_FAST_MODEL=deepseek-chat
  DEEPSEEK_DEEP_MODEL=deepseek-reasoner
  # 可选：只读纯百分比私有权重 JSON（严禁包含美元净值/现金/成本/股数/账号字段）
  TB_PRIVATE_HOLDINGS_FILE=<sidecar-state-dir>/holdings_weights.json
  # 可选：Loop (b) 每日只读收件箱目录（供 GET /ai/research-inbox 读取）
  TB_RESEARCH_INBOX_DIR=<research-state-dir>/inbox
  ```
- **三环权限与安全边界**：Sidecar 硬拒绝/忽略 `TB_HUMAN_TOKEN`、`GITHUB_TOKEN` 与 SQLite 直写；除 GET 只读接口（`/ai/health`、`/ai/morning-brief`、`/ai/synthesize`、`/ai/research-inbox`、`/ai/jobs/{id}`）外，提供受 CSRF/Origin 守卫保护的 `POST /ai/chat`（SSE）与 `POST /ai/actions/{id}/{confirm,cancel}`（Ring 1 须经人类 1-Click 确认卡与 `confirm_nonce` 后方可经 `TB_AGENT_TOKEN` 代调白名单 Core 接口）。每日 `07:15 CST` 在 `07:00` 日刷后预热 `GET http://127.0.0.1:4201/ai/morning-brief` 保持 `<50ms` 代际缓存命中。

### 8.3 开源标准 SMTP / Gmail 盘前晨报与实时告警推送（`sidecar/notifier.py` & `tb-daily-digest.{timer,service}`）

- **零闭源推送锁定**：[`sidecar/notifier.py`](../sidecar/notifier.py) 100% 基于 Python 标准库 `smtplib` / `email`，原生兼容 Gmail App Password（`smtp.gmail.com:587` STARTTLS 或 `465` SSL）及任意标准 SMTP 服务。
- **独立 `smtp.env`（`chmod 600`，绝不入库；亦可在 `sidecar.env` 配置）**：
  ```bash
  TB_SMTP_HOST=smtp.gmail.com
  TB_SMTP_PORT=587
  TB_SMTP_USER=<your-sender-email>
  TB_SMTP_PASSWORD_FILE=<sidecar-state-dir>/smtp_app_password.txt
  TB_NOTIFY_TO=<your-recipient-email>
  ```
- **两种运行模式与硬隐私墙**：
  - **`--mode morning`**（由 [`ops/systemd/tb-daily-digest.timer`](../ops/systemd/tb-daily-digest.timer) + [`ops/systemd/tb-daily-digest.service.tmpl`](../ops/systemd/tb-daily-digest.service.tmpl) 默认在 `Mon..Fri 12:30:00 UTC` = 美东 `08:30 ET` / 北京时间 `20:30 CST` 触发）：拉取 Core `/api/screens/radar`、`/api/screens/market`、`/api/valuation/dossiers/pending`、`/api/watchlist/triggers` 与可选 Sidecar `/ai/morning-brief`，渲染高信噪比 HTML + 纯文本中文作战室晨报（宏观态势 + 抵押品 `State 1/2/3` + `vol_term` 门控 + 活跃风控预警 + 触发器告警 + 待审 AI 增量重估队列 + DeepSeek 摘要）；
  - **`--mode alerts`**：检测已触发 `watchlist_triggers`、`State 2` 向心清算警报与新增 `pending_review` 研报，通过 `<sidecar-state-dir>/notifier_state.json` 持久化状态哈希实行 **24 小时去重防轰炸**，仅在出现新事件时发送即时告警邮件；
  - **硬隐私脱敏防线**：发信前校验/拦截任何美元金额、个人账号 ID 与本地绝对路径，且一旦检测到环境变量存在 `TB_HUMAN_TOKEN` 或 `GITHUB_TOKEN` 立即 fail-closed 拒发。

```bash
# 本地或云端无发信干跑预览（亦可用 make digest-dry-run）
uv run --project backend python -m sidecar.notifier --mode morning --dry-run
uv run --project backend python -m sidecar.notifier --mode alerts --dry-run
```

### 8.4 Loop (b) DeepSeek Quant R&D（`tb-research-loop`，Layer 3）

- **模板与排班**：[`ops/systemd/tb-research-loop.service.tmpl`](../ops/systemd/tb-research-loop.service.tmpl) + [`ops/systemd/tb-research-loop.timer`](../ops/systemd/tb-research-loop.timer)（`OnCalendar=*-*-* 02:00:00 Asia/Shanghai` DeepSeek 夜间错峰时段；`Nice=15`、`IOSchedulingClass=idle`、`CPUQuota=75%`、`MemoryMax=1536M`）。
- **运行脚本**：[`ops/research/loop_b_runner.py`](../ops/research/loop_b_runner.py) 编排 [`ops/research/deepseek_research_agent.py`](../ops/research/deepseek_research_agent.py)（`--mode generate` 产出 3–5 组低自由度 `strategy/3` 候选；`--mode critic` 以零上下文 Role-3 执行反方证伪批判）。`_scrubbed_agent_env()` 安全透传 `DEEPSEEK_KEY_FILE` / `DEEPSEEK_API_BASE` / `DEEPSEEK_FAST_MODEL` / `DEEPSEEK_DEEP_MODEL`，同时硬清洗 `DEEPSEEK_API_KEY`、`TB_HUMAN_TOKEN`、`GITHUB_TOKEN`，并对 Role-3 批判子进程强制剥离 `TB_AGENT_TOKEN`。
- **熔断**：触碰 `<research-state-dir>/PAUSE` 即刻暂停。

### 8.5 单向纯百分比私有同步桥（`scripts/sync_private_bridge.py`）

[`scripts/sync_private_bridge.py`](../scripts/sync_private_bridge.py)（`tier-map.yaml` `T1` 保护，零硬编码本机路径）运行于操作者个人工作站（如本机 Mac），将三类外部私密或本地输入以**严格单向、最小必要信息**同步至云端：

1. **券商账户快照 → 纯百分比权重（仅送往 Sidecar `:4201`）**：在本地彻底剥离所有美元市值、NLV、自由现金、成本价、股数、盈亏与券商账号字段，仅生成 `{as_of, cash_weight_pct, positions: [{ticker, asset_class, weight_pct}]}` 写入 `--out <path>` 或经 `--scp-target <host:path>` 落盘为 Sidecar 只读 `holdings_weights.json`（Core 永不接触）。
2. **TradingView `plan + portfolio` 导出 → Core 观察池**：解析 TradingView TXT/CSV（剥离 `###` 分组头与 `EXCHANGE:` 前缀如 `NASDAQ:NVDA -> NVDA`），经 `X-TB-Agent-Token` 推送 `PUT <TB_API>/api/watchlist/sync`（`portfolio > plan` 优先级，零持仓列；亦支持独立 CLI `tb watchlist sync-tv`）。
3. **本地 GrokBot 催化简报 / 日频指标 → Core 被动新闻接口**：扫描 `--grok-news-dir <dir>` 清洗 JSON/Markdown 简报并维护本地去重哈希状态，经 `X-TB-Agent-Token` 推送 `POST <TB_API>/api/news/briefs` 与可选 `--grok-metrics-file` → `POST <TB_API>/api/news/metrics`（Day-0 T+1 `NEWS_*` 序列，拒绝历史回填）。

```bash
# 示例：在操作者本机运行单向私有同步桥（全部路径通过环境变量或 CLI 参数传入）
python3 scripts/sync_private_bridge.py \
  --ibkr-snapshot "$PRIVATE_BROKER_JSON" \
  --out "$PRIVATE_WEIGHTS_OUT" \
  --scp-target "<ssh-alias>:<sidecar-state-dir>/holdings_weights.json"

TB_API_URL="http://127.0.0.1:4200" TB_AGENT_TOKEN="$TB_AGENT_TOKEN" \
  python3 scripts/sync_private_bridge.py \
  --tv-plan "$TV_PLAN_TXT" \
  --tv-portfolio "$TV_PORTFOLIO_TXT" \
  --grok-news-dir "$GROK_NEWS_INBOX" \
  --grok-metrics-file "$GROK_METRICS_JSON" \
  --state-file "$BRIDGE_STATE_JSON"
```

---

## 附录：历史备选方案（2026-11-06 Cloudflare 调研）

> 以下为早期评估全 Serverless（Cloudflare Workers + D1 + Containers）的调研记录与架构移植约束；当前已选择常开 Linux VM 方案（下表方案 C），但以下纯 Python / D1 SQL 约束仍继续保留以便未来迁移。

### 调研结论（2026-11-06）

| 事项 | 结论 | 来源 |
| --- | --- | --- |
| Python Workers | 官方支持 FastAPI、Pydantic；包只能是纯 Python、Pyodide 自带包或 PyEmscripten wheel | [Python Workers](https://developers.cloudflare.com/workers/languages/python/)、[Packages](https://developers.cloudflare.com/workers/languages/python/packages/) |
| Workers 限制（付费计划） | 每个隔离环境内存 128MB；HTTP 请求 CPU 时间默认 30 秒、最多 5 分钟；Cron 任务 CPU 时间最多 15 分钟（间隔不少于 1 小时）。等待网络和数据库不计入 CPU 时间 | [Limits](https://developers.cloudflare.com/workers/platform/limits/) |
| 长桥资金分布 | 没有 HTTP 接口，只能走 WebSocket/TCP 长连接加 Protobuf；官方 SDK 是 Rust 原生扩展，在 Python Workers 里不能运行 | [Longbridge OpenAPI](https://open.longbridge.com/docs/api) |
| Cloudflare Containers | 能运行任意 Docker 镜像，由 Worker 启动；磁盘不持久；需要 Workers 付费计划 | [Containers](https://developers.cloudflare.com/containers/) |

### 历史方案对比

| 方案 | 做法 | 主要代价 |
| --- | --- | --- |
| A. Cloudflare 原生 | Python Worker 跑 FastAPI 并托管前端静态文件；D1 做数据库；Cron Triggers 每日更新 FMP 和 FRED；长桥资金分布用一个小容器，由 Cron 每天启动一次，写回 D1；Cloudflare Access 做登录保护 | 数据访问改为 D1；部署单元有两个（Worker 和容器）；Python Workers 加 FastAPI 加 D1 的组合需要先实测 |
| B. 整个后端放进 Containers | FastAPI 原样打成镜像；数据库用 D1；前面放一个 Worker | 容器闲置后休眠，打开时有冷启动；容器访问 D1 需要经由 Worker 或 REST API |
| **C. 常开轻量 Linux 云主机（当前采用）** | 在 Linux VM 上原样运行 SQLite、`systemd`、长桥 CLI，通过 SSH 隧道 / Tailscale 私网访问 | 需维护单台轻量云主机 |

### 持续保留的架构移植约束

- 计算层（`backend/app/domain/`）保持纯 Python，不依赖 `pandas`、`numpy`、`exchange-calendars`。
- 所有数据库访问集中在 `backend/app/data/store.py`，SQL 保持 SQLite / D1 兼容。
- 定时刷新逻辑封装在标准命令与普通函数中，本机由 `launchd`、Linux 由 `systemd` 调用。
- 处理 HTTP 请求时不读写额外本机文件（SQLite 数据库除外），密钥只从环境变量读取。
