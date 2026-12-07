# 开发规范与门控

## 工作方式

- 一次只做一个版本里的一个纵向切片：页面、接口、计算一起完成，能实际打开使用才算完成。
- 动手前确认这个切片属于 PRD 中的哪个版本；不在 PRD 里的功能，先改 PRD 再做。
- 切片做到一半发现需要改变产品行为、数据含义或范围，先停下说明影响，确认后再继续。

### 一个切片的完成标准

1. 该切片在 PRD、对应 `docs/modules/<模块>.md` 与 [GOVERNANCE.md](GOVERNANCE.md) 中的完成标准逐条满足。
2. `make check` 全部通过（且同步自最新 `main`）。
3. 通过异构模型 Fresh Read-Only 独立 PR 审计，全部 `Blocker` 与 `Material` 问题清零并复验。
4. 涉及页面的切片在浏览器里实际走一遍用户路径，确认状态写入 PR 说明。
5. PR / 合并说明按 `.github/PULL_REQUEST_TEMPLATE.md` 写清楚：做了什么、怎么查看、已知限制、下一片是什么。

## 分支与工作树

- `main` 始终保持 `make check` 通过、可以直接启动使用。不在 `main` 上直接改代码。
- 新切片每个切片一个分支，v2.3 统一命名为 `<type>/tb-p<x>-<short-slug>`（例如 `feat/tb-p1-core-data-cli`、`fix/tb-p0-5-spx-rate-limit`），历史 v2.0 分支使用 `<type>/v2-<nn>-<short-slug>`，并与 [GOVERNANCE.md](GOVERNANCE.md) 中的 PR 序列注册表一一对应；历史/已登记分支（如 `feat/tb2-slice-a-refresh-slim`、`fix/structure-support-test`、`feat/longbridge-daily-fallback`、`docs/v2-init`）按注册表映射保留兼容。
- 分支内小步提交，提交信息用 `feat:`、`fix:`、`docs:`、`test:`、`chore:` 开头，一次提交只做一件事。
- 合并：双门控（`make check` + 异构模型独立 PR 审计）全部通过并由人工确认后，用 `git merge --no-ff` 合入 `main`（有远端发 PR 时，CI 跑同一条 `make check`）。合并后保留远程和本地分支，不用 `--delete-branch`。
- 不改写已合并的历史：不对 `main` 做 force push、rebase 或 reset。
- **工作树默认不用**，只在满足 [GOVERNANCE.md](GOVERNANCE.md) 热点文件串行锁条件、确需两路并行开发时才建：`git worktree add ../tradingboard-wt/<分支名> <分支名>`。同时最多两棵；分支合并后立即 `git worktree remove`，分支名保留。每棵工作树只由一个 agent 使用。
- 每个切片开始前和合并前，用 `git status` 与 `git worktree list` 确认没有遗留的改动和工作树。

## 数据安全

- `data/tradingboard.sqlite` 不入库。改表结构或批量导入前，先运行 `make backup`，把数据库复制到 `data/backups/<时间>.sqlite`。
- 旧项目 `mars-quant-lab` 和 4192 的数据只读：导入脚本以只读方式打开（SQLite 用 `mode=ro`），不在旧目录里写任何文件。
- 测试使用临时数据库，不读写正式数据库。

## 开发技能

仓库内置三个技能，放在 `.cursor/skills/`：

| 技能 | 什么时候用 |
| --- | --- |
| `tdd` | 写 `domain/` 里的算法时（周线、均线、RRG、风险状态、分析核对、规则信号），先写标准答案测试，再写实现 |
| `diagnosing-bugs` | 问题在两轮尝试内没有定位时，按其流程复现、缩小范围、找根因 |
| `codebase-design` | 新增模块或调整模块边界时，用它的术语判断接口深浅和测试边界 |

`tdd` 中提到的 `GLOSSARY.md`、ADR 和 `code-review` 技能，本仓库没有，可以忽略；需要代码审查时使用 Cursor 自带的 Bugbot。不使用会强制改变工作流程的插件。

## 门控

合并进 `main` 实行**风险分层门控与异构盲审**（详见 [GOVERNANCE.md](GOVERNANCE.md)）：
1. **自动门控**：`make check`，本地和远端 CI（`.github/workflows/ci.yml`，在每个 PR 和 `main` 上运行）执行同一条命令，全部通过才能提交审计与合并；涉及 `TB-P0b` 安装后的 T2/T1 变更须同步通过 `verify-tradingboard` 与离线 `make verify-smoke`。
2. **独立盲审与分层放行（`T1`/`T2`/`T3`）**：日常开发默认由 Gemini 4 Neon 主导，**严禁在未获人工本轮明确点名时调用任何 Claude 模型**。T1 与 T2 均须通过**全新只读会话 + 异构非 Claude 高推理 Gemini 变体**（`auditor_model != author_model`）第一遍盲审并独立重跑验证，清零全部 `Blocker` / `Act On` / `Material`。T1 永须人工哈希放行（`land <branch> <patch-id8>`）；T2/T3 在 `TB-P0b` 底座落地并获批后受 `tier-map.yaml` 与 `make land` 保险丝约束。

| 步骤 | 命令 | 拦截什么 |
| --- | --- | --- |
| 工作流 YAML 校验 | `make check-workflows` | `.github/workflows/*.{yml,yaml}` 语法错误、重复键与非法结构 |
| 后端静态检查 | `ruff check` 与 `ruff format --check` | 风格、明显错误 |
| 后端测试 | `pytest`（含 `tests/test_style.py`） | 算法、接口行为回归与零裸 `if` 风格检查 |
| 契约漂移 | 导出 `openapi.json` 并生成前端类型，与工作区比对一致 | 后端改了接口，前端类型没更新 |
| 前端类型检查 | `tsc --noEmit` | 前端用错接口字段 |
| 前端测试 | `vitest run` | 关键交互回归 |
| 构建 | `vite build` | 前端无法打包 |

证据汇报按 [GOVERNANCE.md](GOVERNANCE.md) 分项标注状态，需要人工确认的事项（例如图表视觉核对）写在 PR 说明里。

pytest 配置为"警告即失败"；ruff 会跳过被 git 忽略的文件，所以新增目录时要确认它没有被 `.gitignore` 误伤。

### 常用命令

| 命令 | 用途 |
| --- | --- |
| `make install` | 安装后端（uv）和前端（npm）依赖 |
| `make check` | 门控 |
| `make api` | 后端接口变更后，重新生成 `openapi.json` 和前端类型 |
| `make dev` / `make start` | 开发 / 日常使用，见 [架构](architecture.md#运行方式) |
| `make import-legacy` | 一次性导入旧项目历史数据（只读，先自动备份） |
| `make seed` | 首次写入名单 |
| `make refresh` | 命令行更新数据（有标的失败时退出码非 0） |
| `make schedule-install` / `make schedule-uninstall` | 安装 / 卸载每日定时更新（launchd） |
| `make serve-install` / `make serve-restart` / `make serve-uninstall` | 安装 / 重启 / 卸载常驻服务（launchd），见 [架构](architecture.md#运行方式) |
| `make backup` | 备份数据库到 `data/backups/` |

## 测试

只测可观察的行为，分四类：

1. **算法标准答案**：`domain/` 的每个规则都有固定输入（K 线 CSV）和期望输出（JSON）。改规则必须同时更新标准答案，并在提交说明中解释差异。
2. **页面接口**：每个 `screens/` 接口用小型测试数据库测一次返回内容，覆盖正常、空名单、缺数据三种情况。
3. **前端交互**：只测容易出错的交互，例如快速切股不串图、分析价位与图上水平线一致。
4. **LLM 输出核对**：用录制的 DeepSeek 响应测试解析与核对逻辑，至少覆盖正常结果、价位与 K 线不符、日期不是交易日、JSON 为空这几种情况。

不测：私有函数的实现细节、生成的代码、第三方库本身。外部来源（FMP、FRED、DeepSeek）在测试中用录制好的响应代替，`make check` 不联网，也不产生 API 费用。

改提示词时，用 `make eval` 在固定的 10 个标的上实际调用一次，人工对比新旧分析后再提交。它不属于门控。

## 代码取舍

改写自 [ponytail](https://github.com/DietrichGebert/ponytail)（MIT）。

- 动手前列出改动必须触及的所有地方：调用方、测试、测试数据、配置、导出。这就是范围，额外功能不算。
- 按顺序选第一个能完整解决问题的办法：不做是否可以 → 仓库里已有的代码 → 标准库或平台自带功能 → 已安装的依赖 → 最少的新代码。不为几行代码新增依赖。
- 不写没人要的抽象、包装、选项、配置和"以后可能用到"的代码；能删就不加。
- 修 bug 先找出被改函数的所有调用方，在共享代码里一次修好根因。
- 有分支、循环、解析或计算的新逻辑，至少带一个小测试。
- 已知有局限的捷径，在代码里写一行注释：`shortcut: <局限>，<什么时候升级>`。
- 不能省：外部输入的校验、防止数据丢失的错误处理、密钥与隐私保护。

## 代码

- 后端每个路由都声明 Pydantic 返回模型；前端需要分支处理的枚举字段用 `Literal`。
- `domain/` 不做 I/O；时间与日期一律用交易日 `YYYY-MM-DD`。
- 数据缺失就是缺失：不补零，不沿用前值；图上留空，状态行写明原因。
- 界面只显示业务内容，例如名称、价格、日期、来源、限制；不显示内部 ID、路径、堆栈。
- 提示词放在 `backend/app/analysis/prompts/`，文件名带版本号；改内容就新建版本，不覆盖旧文件。
- LLM 调用只在用户点击时发生，不放进后台任务或页面加载。
- 单文件超过约 400 行时考虑拆分。

## 文档

- `docs/PRD.md` 只放定位、原则、模块索引、版本路线、不做清单和全局决定，控制在一页内。
- 每个模块一份 `docs/modules/<模块>.md`，统一七节：用户结果、页面、规则与计算、数据、接口与表、完成标准、待定。模块的细节只写在这里，PRD 只放链接。
- 新增模块时先在 PRD 模块表里加一行，再建模块文档。
- `docs/architecture.md` 只放跨模块约定，在技术栈、分层或接口约定变化时更新。
- 版本完成后，更新相关模块文档的"待定"，并删去已经解决的条目；不追加过程史。
- 研究结论写在 `docs/research/`，一题一篇，写明数据、方法、结论和限制。
- 不写授权记录、采用记录和逐日执行日志。

## 环境

- Python 统一使用 `uv` 管理的 3.12；本机系统自带的 `python3` 和 `gh` 是旧架构二进制，无法运行，不要使用。
- 密钥只放在 `.env`；`data/`、`.local/` 不入库。
