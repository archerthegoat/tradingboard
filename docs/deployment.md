# 部署指南（Linux `systemd` 现行方案与安全发布闭环）

状态：**现行生效**。当前推荐在常开轻量 Linux 云主机（实测基线：Ubuntu 24.04 LTS `x86_64`、`2 vCPU / 8 GB RAM`、50 GB 磁盘）上直接运行 TradingBoard（SQLite + FastAPI + 静态前端 + `systemd` 定时刷新），服务**严格仅监听 `127.0.0.1:4200`**，公网零暴露；本机 Mac 与移动端分别通过 SSH 隧道或 Tailscale 私网访问。

> 原 2026-11-06 的 Cloudflare Workers / Containers 调研结论已保留在文末「附录：历史备选方案（Cloudflare 调研）」，代码约束持续有效。

---

## 1. 架构与安全边界

- **Web / API 常驻服务**：`tradingboard-server.service`（模板：[`ops/systemd/tradingboard-server.service.tmpl`](../ops/systemd/tradingboard-server.service.tmpl)）
  - 仅绑定 `127.0.0.1:4200`（`--timeout-keep-alive 75` 长连接复用 + `/assets` `immutable` 强缓存），由本机自动保活 SSH 隧道映射回本地 `http://127.0.0.1:4200`（多设备/手机可选 Tailscale 私网）；
  - `Restart=always`、`RestartSec=5`，日志追加至 `data/logs/server.log`。
- **每日盘后定时刷新与备份**：`tradingboard-refresh.timer` + `tradingboard-refresh.service`（模板：[`ops/systemd/tradingboard-refresh.timer`](../ops/systemd/tradingboard-refresh.timer)、[`ops/systemd/tradingboard-refresh.service.tmpl`](../ops/systemd/tradingboard-refresh.service.tmpl)、运行脚本 [`ops/systemd/refresh-job.sh`](../ops/systemd/refresh-job.sh)）
  - 每周二至周六 **`07:00:00 Asia/Shanghai`**（`Persistent=true`，关机错过后开机补跑）；
  - 依次执行 `make refresh`（零 FMP；`.env` 配有 `MASSIVE_API_KEY` 时自动走 Massive + 长桥指数 + FRED 利率/WTI，否则默认 Yahoo v8 + Nasdaq 日历 + FRED + CBOE + CFTC + 长桥资金流）→ `make refresh-spx SOURCE=<massive|yahoo>`（自动按 `MASSIVE_API_KEY` 切换，可由 `TB_SPX_SOURCE` 覆盖）→ 若已配置 `SEC_USER_AGENT` 则执行 `make refresh-fundamentals`（观察池 EDGAR `submissions` 门控检查）→ `make backup` → 清理超过 14 天的本地 `data/backups/*.sqlite` → `tb warm` 预热 6 屏读缓存（保留 SLA/刷新非 0 退出码供 `systemd` 监控）；
  - **幂等补拉定时任务**：`tradingboard-refresh-catchup.timer` + `tradingboard-refresh-catchup.service`（模板：[`ops/systemd/tradingboard-refresh-catchup.timer`](../ops/systemd/tradingboard-refresh-catchup.timer)、[`ops/systemd/tradingboard-refresh-catchup.service.tmpl`](../ops/systemd/tradingboard-refresh-catchup.service.tmpl)），每周二至周六 **`08:15:00`** 与 **`13:15:00 Asia/Shanghai`**（后者对应美东 `00:15 EST / 01:15 EDT`，在 Massive 免费档午夜 EOD 解锁后第一时间 2 次请求补齐全部 510 只 SPX 与外汇/DXY）以 `TB_REFRESH_MODE=catchup` 运行 `python -m scripts.refresh --catchup` 与 `tb warm`，全量新鲜时零外部请求；
  - **周度维护定时任务（v2.4.2b）**：`tradingboard-refresh-weekly.timer` + `tradingboard-refresh-weekly.service`（模板：[`ops/systemd/tradingboard-refresh-weekly.timer`](../ops/systemd/tradingboard-refresh-weekly.timer)、[`ops/systemd/tradingboard-refresh-weekly.service.tmpl`](../ops/systemd/tradingboard-refresh-weekly.service.tmpl)），每周六 **`10:00:00 Asia/Shanghai`** 以 `TB_REFRESH_MODE=weekly` 运行 `python -m scripts.refresh --weekly`（CFTC COT + SSGA 免费 ETF 持仓 + 全市场 EDGAR 扫描）与 `tb warm`；
  - 可选异地备份：在 `.env` 中设置 `TB_GCS_BACKUP_BUCKET=gs://<your-backup-bucket>/tradingboard` 且主机已登录 `gcloud` 时，自动上传最新 `.sqlite` 备份。
- **发布闭环（方案 1：CI 离线守门 + 只读 Deploy Key + 本地一键 `make deploy`）**：
  - GitHub Secrets 中**不存放任何服务器 SSH 私钥**；
  - 云端 VM 仅持有一把 GitHub **只读 Deploy Key**（不可写回仓库）；
  - 本地合入 `main` 并 `git push origin main`、确认 `.github/workflows/ci.yml` 全绿后，在本机运行 `TB_DEPLOY_HOST=<ssh-alias> make deploy`，通过云端 [`scripts/deploy-linux.sh`](../scripts/deploy-linux.sh) 完成带 3 层护栏的安全上线。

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
   # 按需填入 FMP_API_KEY、可选 TB_GCS_BACKUP_BUCKET 等
   # ⚠️ 注意：若不自定义数据库路径，请删除或注释 `.env` 中留空的 `TRADINGBOARD_DB=` 行
   # （否则空字符串会被解析为当前目录导致 SQLite 无法打开）；纯长桥模式下无 `.env` 亦可正常启动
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

如需在非交互 SSH 下执行 `make deploy` 而无需手动输入 sudo 密码，可在云端用 `sudo visudo -f /etc/sudoers.d/tradingboard-deploy` 配置**最小权限白名单（仅放行重启这一条命令）**：

```sudoers
<user> ALL=(root) NOPASSWD: /usr/bin/systemctl restart tradingboard-server.service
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
3. **重启后实测探活**：仅在构建全绿后执行 `systemctl restart tradingboard-server.service`，并轮询 `http://127.0.0.1:4200/api/screens/market` 返回 HTTP `200` 才输出 `DEPLOY PASS`。

### 5.3 故障回滚与可选演进（方案 2）

- **快速回滚**：若新版本探活失败，可在云主机查看 `journalctl -u tradingboard-server.service -n 50` 与 `data/logs/server.log`，或在本地对 `main` 执行 `git revert -m 1 HEAD && git push origin main` 后再次 `TB_DEPLOY_HOST=<ssh-alias> make deploy`。
- **演进为 GitHub Actions 自动部署（可选方案 2）**：后续若需在手机端通过 GitHub Actions 按钮触发上线，可复用同一份 `scripts/deploy-linux.sh`，但必须在云主机配置独立低权限密钥并在 `~/.ssh/authorized_keys` 中加上 `command="/home/<user>/tradingboard/scripts/deploy-linux.sh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding`（`ForceCommand` 锁死仅可执行固定部署脚本，绝不开放交互 shell），且所有主机/端口/用户名/密钥均走 GitHub Secrets。

---

## 6. 本机与移动端安全访问

- **Mac 本机（SSH 隧道映射 `4200`）**：
  - 停用旧 macOS LaunchAgents：`make serve-uninstall && make schedule-uninstall`；
  - 使用本地保活 SSH 隧道（例如 `autossh` 或本机 LaunchAgent 执行 `ssh -N -L 127.0.0.1:4200:127.0.0.1:4200 <ssh-alias>`）将云端回环端口映射至本机 `http://127.0.0.1:4200`。
- **移动端 / 多设备（Tailscale 私网）**：
  - 在云主机启用 `tailscale serve` 将 Tailscale 私网 HTTPS 代理至 `http://127.0.0.1:4200`，保持公网防火墙零入站业务端口。

---

## 7. Mode B 7×24 隔离 PR 工厂运维指南

用于运行 Loop (a) 无人值守公仓 Draft PR 工厂（详见 [`docs/GOVERNANCE.md §5.5`](GOVERNANCE.md#55-远程代理--模式-b-身份隔离与-bot-pr-守卫bot-path-guard)），与生产 `:4200` 服务及外部私有研究闭环严格物理/权限隔离。仓内已完整版本化全部运行件与模板：

- **工作器脚本**：[`scripts/mode_b_worker.py`](../scripts/mode_b_worker.py)（纯 Python 3.12 标准库，支持 `--once`、`--dry-run` 与 `--sync-open-prs` 过期 Draft PR 分支同步，通过 `TB_MODE_B_RUNNER_CMD` 注入外部代理 CLI，仓库内零厂商 SDK 与密钥）；
- **`systemd` 模板**：[`ops/systemd/tb-agent-pr-worker.service.tmpl`](../ops/systemd/tb-agent-pr-worker.service.tmpl) 与 [`ops/systemd/tb-agent-pr-worker.timer`](../ops/systemd/tb-agent-pr-worker.timer)；
- **Issue 表单模板**：[`.github/ISSUE_TEMPLATE/agent_task.yml`](../.github/ISSUE_TEMPLATE/agent_task.yml)（默认仅挂 `agent-candidate`，**绝不自动挂 `agent-ok`**）；
- **周度只读候选扫描器**：[`scripts/scan_agent_issues.py`](../scripts/scan_agent_issues.py)（严格排除 `T1` / `gate_infra` / `backend/app/domain/**` / 锁文件 / `docs/PRD.md`，输出 Markdown/JSON 候选清单供 Owner 审阅后手动打标 `agent-ok`）。

### 7.1 安全与资源隔离边界

- **低权运行账号与资源上限**：以独立无 `sudo` 系统账号（模板占位 `__USER__`）运行于隔离工作目录（`<agent-home>/tradingboard`），`systemd` 服务强制 `MemoryMax=3G`、`NoNewPrivileges=true`、`ProtectSystem=strict`、`PrivateTmp=true` 与受限 `ReadWritePaths=__STATE_DIR__ __REPO__`；主机内核防火墙阻断该账号访问本机 `:4200` 与云元数据服务，绝不接触生产数据库或私有 `.env`。
- **最小权限 GitHub App 身份**：仅持有专用非 Owner GitHub App（`[bot]` 身份），由外部签发的短时 `GITHUB_TOKEN` 与 `TB_MODE_B_RUNNER_CMD` 存放于 `<worker-state-dir>/worker.env`（`chmod 600`），仓库权限限定 `contents: write`、`pull_requests: write`、`issues: read`，**严禁授予 `workflows` 或 `administration`**，绝不配置 `TB_HUMAN_TOKEN`。
- **分支与改动范围硬锁**：配合 GitHub Repository Ruleset 仅允许推送 `agent/issue-*`（`agent/**`）分支并提交 **Draft PR**（`main` 零 Bypass，须经全部 4 项 Required CI 且仅允许 `--no-ff` 合入）；每次推送前工作器先在隔离 worktree 内本地预检 `make check` 与 `scripts/check_bot_pr_guard.py --force`，强制限制单 PR **≤ 8 个非生成/非夹具文件、≤ 200 生产代码净增行、≤ 400 测试代码净增行**（排除 `openapi.json`、`frontend/src/api/schema.d.ts` 及 `backend/tests/fixtures/**` 下非 Python 黄金夹具，但对全量文件持续强校验反自评与隐私卫生），并**永久阻断** `backend/app/domain/**`、`tier-map.yaml` 中 `T1` 与 `gate_infra` 路径、`docs/PRD.md` 及依赖锁文件。

### 7.2 模板渲染、日常巡检与日志排障

以下运维命令在主机管理员会话下执行（状态与逐单日志目录以占位路径 `<worker-state-dir>` 表示，切勿在文档或脚本中硬编码真实账号路径、主机名、IP、App ID 或私钥路径）：

```bash
# 0) 渲染并安装受限 systemd 模板（将 __USER__/__REPO__/__STATE_DIR__/__PATH__ 替换为目标隔离环境）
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

# 1) 查看 7×24 定时器与服务状态
systemctl status tb-agent-pr-worker.timer tb-agent-pr-worker.service

# 2) 手动立即触发一次单轮巡检（无需等待下一次定时窗口）
sudo systemctl start tb-agent-pr-worker.service

# 3) 查看最近 100 行 systemd 执行日志
journalctl -u tb-agent-pr-worker.service -n 100 --no-pager

# 4) 检查工作器状态计数与逐单运行日志（只读）
cat <worker-state-dir>/state.json
ls -lt <worker-state-dir>/logs | head -n 20

# 5) 同步落后于 origin/main 的开放 agent/issue-* Draft PR（遇冲突自动 abort 不强解）
cd backend && uv run python ../scripts/mode_b_worker.py \
  --sync-open-prs --repo-dir .. --state-dir <worker-state-dir>

# 6) 周度只读扫描安全 T2 候选技术债 / 测试缺口（默认只读，绝不自动打标 agent-ok）
cd backend && uv run python ../scripts/scan_agent_issues.py --format md --limit 10
```

### 7.3 紧急暂停与恢复

- **软熔断（推荐，不改 systemd 状态）**：通过状态目录下的 `PAUSE` 熔断文件即时暂停派单，定时触发将直接输出 `PAUSED` 并以 `0` 退出：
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

### 7.4 认领门槛、幂等防重与配额保护

- **Owner 白名单认领**：仅认领由仓库 Owner 创建**且**由 Owner 亲自打标 `agent-ok` 的开放 Issue，且仅在隔离 `git worktree` 干净拉取最新 `origin/main` 后开工；无合规任务时输出 `IDLE` 并以 `0` 退出。
- **幂等防重**：若仓库已存在对应 `agent/issue-<N>` 开放 PR（无论草稿或就绪），自动以 `open_pr_exists` 跳过，绝不重复建分支或重复提 PR。
- **每日配额与失败上限**：受每日最大派单配额上限（触顶返回 `DAILY_CAP_REACHED` 待次日 UTC 归零）与单 Issue 失败重试次数上限约束，避免异常环境（如测试超时）引发死循环重试。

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
