# 开发规范与门控

## 工作方式与分支

- 一次只做一个纵向切片（页面、接口、计算齐备，能实际打开使用）；不在 `docs/PRD.md` 里的功能先改 PRD 再做。
- `main` 始终保持 `make check` 全绿，不在 `main` 上直接改代码；按 `<type>/v5-<wave><n>-<short-slug>` 建独立任务分支，小步原子提交（`feat:`/`fix:`/`docs:`/`test:`/`chore:`）。
- 并行开发使用独立 `git worktree` 并遵守 [GOVERNANCE.md](GOVERNANCE.md#4-并行开发与热点文件串行锁) 热点文件串行锁；合并后清理临时 worktree，保留分支名。不对 `main` 做 squash、rebase、reset 或 force-push。

## 数据安全

- `data/tradingboard.sqlite` 不入库；改表结构或批量导入前先运行 `make backup`（备份到 `data/backups/`）。
- 旧项目历史数据一律只读打开（SQLite `mode=ro`）；测试只用临时数据库，不联网、不读写正式库、不产生 API 费用。
- 密钥只放 `.env`；`data/`、`.local/` 不入库；严禁在仓库内写入本机绝对路径或个人持仓信息。

## 门控与常用命令

本地与 GitHub Actions CI（`.github/workflows/ci.yml`）运行同一套门控；公仓合入统一走 GitHub PR + 零 Bypass Ruleset（4 项 Required Checks，含 `bot-path-guard`）+ 高风险 Swarm `@verifier` 盲审 + 人工 1-click 合并（详见 [GOVERNANCE.md](GOVERNANCE.md#5-verification-first-治理独立审计与安全边界)）。

| 步骤 / 命令 | 作用 |
| --- | --- |
| `make install` | 安装后端（`uv`）和前端（`npm`）依赖 |
| `make check` | 全量门控：`check-workflows` + `ruff` + `pytest`（含 `test_style.py` 零裸 `if`）+ `check-api` + 前端 `typecheck`/`vitest`/`vite build` |
| `make verify-smoke` | 离线隔离冒烟验证（非 4200 端口 + 一次性合成库） |
| `make api` | 后端接口变更后重新生成 `openapi.json` 和 `frontend/src/api/schema.d.ts` |
| `make dev` / `make start` | 开发 / 日常启动服务，见 [architecture.md](architecture.md) |
| `make refresh` / `make refresh-spx` | 拉取最新日线与板块数据 |
| `make backup` | 备份数据库到 `data/backups/` |
| `make serve-{install,restart,uninstall}` | macOS `launchd` 常驻服务管理（Linux 见 `systemd-*` 与 `make deploy`） |

`pytest` 配置为警告即失败；`ruff` 会跳过被 `.gitignore` 忽略的文件，新增目录时须确认未被误伤。

## 测试原则

只测可观察行为，覆盖四类：
1. **算法标准答案**：`domain/` 核心规则配固定输入与期望输出；改规则须升级版本号并同步标准答案。
2. **页面/CLI 接口**：用小型合成库覆盖正常、空名单、缺数据与 fail-closed 边界。
3. **前端交互**：覆盖高风险交互回归（切股不串图、价位一致、零写操作）。
4. **外部响应解析**：用录制 fixture 覆盖正常、异常、空响应，严禁联网。

## 代码取舍与约束

改写自 [ponytail](https://github.com/DietrichGebert/ponytail)（MIT）：
- 优先顺序：不做是否可以 → 复用现有代码 → 标准库/平台能力 → 已安装依赖 → 最少新代码；不写无人调用的抽象和配置。
- 修 bug 查清所有调用方，在共享层一次修好根因；有分支、解析或计算的新逻辑必带单测；已知捷径标 `shortcut: <局限>，<升级条件>`。
- 不能省：外部输入校验、防数据丢失错误处理、密钥与隐私保护。
- 后端路由声明 Pydantic 返回模型；前端枚举用 `Literal`；`domain/` 零 I/O，日期统一交易日 `YYYY-MM-DD`，缺失不补零不沿用前值；界面不暴露内部 ID、路径与堆栈；单文件超 ~400 行考虑拆分。

## 文档维护

- `docs/PRD.md` 控制在一页内，模块细节归入 `docs/modules/<模块>.md`（七节结构），跨模块约定归入 `docs/architecture.md`，研究结论写入 `docs/research/`。
- 版本完成后更新模块文档并删去已解决的待定项；历史 PR 记录归档于 [docs/archive/pr-history.md](archive/pr-history.md)，不在活跃文档追加逐日日志。
- 后端 Python 环境统一通过 `uv`（Python 3.12）运行。
