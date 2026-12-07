## 改动摘要

- **Slice ID / 模块文档**：
- **Risk Tier**（`T1` / `T2` / `T3`，按 `tier-map.yaml` 取最高级）：
- **核心变更**：

## 门控元数据（与 `make land` 校验绑定）

- `base_sha`:
- `head_sha`:
- `tree_sha`:
- `patch-id8`（`git diff main..HEAD | git patch-id --verbatim`）:
- **反自评校验**：无删减断言、无新增 `skip`/`xfail`、无删除测试文件、无未授权改动 `verify-*` 场景列表（如有任一项，机械升为 `T1` 人工放行）

## 验证证据

| 检查项 | 状态 (`PASS`/`FAIL`/`NOT RUN`/`PENDING`) | 说明 |
| --- | --- | --- |
| 静态检查与风格门控 (`ruff` + `test_style.py`) | | |
| 后端单测 (`pytest -q`) | | |
| OpenAPI 契约 (`make check-api`) | | |
| 前端检查与构建 (`typecheck` / `vitest` / `vite build`) | | |
| `verify-tradingboard` / `make verify-smoke` / CLI 实测 | | |
| 异构 Gemini 盲审 (`author_model` / `auditor_model` / `open_act_on` / `verify_rerun`) | | |
| 人工验收（T1：`land <branch> <patch-id8>`） | `PENDING` | |

## 四维自检清单

- [ ] **Spec 一致性**：改动严格落在 `docs/PRD.md` 与对应 `docs/modules/*.md` 范围内，规则改动已同步版本号与文档
- [ ] **边界与契约**：关键分支与异常路径有确定性离线单测，零裸 `if`，`openapi.json` / `schema.d.ts` 无漂移
- [ ] **量化与数据防呆**：`domain/` 零 I/O、无未来函数（含点时截断测试）、缺失不补零不沿用前值；遵守广度 ≥95% 门禁、GEX 预留槽、ETF 代理命名与无状态估值铁律
- [ ] **开源纯净**：零个人持仓/券商凭据/API Key/本机绝对路径/私有数据目录入库
