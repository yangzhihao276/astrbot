# 子任务书 `T4.2`：全量离线质量门禁复核与人工上线确认交接

## 1. 任务元信息

- **任务 ID**：`T4.2`
- **所属波次**：Wave 4（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（发布前最终离线终审）
- **建议子代理角色**：`Release Gate & Handover Auditor`
- **权威契约与规范引用**：
  - [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)（全量离线门禁、仓库卫生与人工发布确认流程）
  - [../../templates/deployment_handover.example.md](../../templates/deployment_handover.example.md)（脱敏上线部署、回滚与线上 3 项热验证模板）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（架构边界、零第三方依赖与非侵入红线）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：作为开发收口前的最终离线门禁，补齐/运行性能与内存基准测试 `tests/test_performance.py`，全量执行静态检查、类型检查、单元测试、离线 E2E 测试、性能基准测试、AST 架构边界与脱敏扫描以及仓库卫生审计；核验 `templates/deployment_handover.example.md` 与实际交付物口径完全一致，并产出清晰可审阅的**人工上线确认清单**提交给主会话与运维者。
- **不在范围内**：**严禁擅自部署到真实服务器**（禁止 SSH、禁止拷贝至真实宿主插件目录、禁止操作远端服务）；不在本终审任务中越权修改任何业务源码或既有功能测试。

---

## 3. 前置依赖

- **阻塞前置**：`T4.1`（[01_runtime_readme_and_troubleshooting.md](./01_runtime_readme_and_troubleshooting.md)）100% 通过验收，前置 Wave 0 ~ Wave 3 及 `T4.1` 全部交付物已集成就位。
- **最小上下文读取清单**：本任务书、[../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)、[../../templates/deployment_handover.example.md](../../templates/deployment_handover.example.md)、`README.md`、`pyproject.toml`、`metadata.yaml`、`_conf_schema.json`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - 全仓库全部已交付文件（`main.py`、`core/*`、`tests/*`、`metadata.yaml`、`_conf_schema.json`、`pyproject.toml`、`README.md`、`.gitignore`、`docs/*`、`tasks/**/*`、`templates/deployment_handover.example.md`、`AGENTS.md`）
- **允许创建/修改**：
  - `tests/test_performance.py`（若尚未创建，可在此任务中按 `v1.1` 契约补齐纯离线性能与内存基准测试）；
  - 其余文件默认**只读验收**；仅当核验发现 `templates/deployment_handover.example.md` 存在与最终代码/配置键不一致的脱敏占位符或步骤描述时，经主会话确认后才允许修订 `templates/deployment_handover.example.md`。
- **禁止触碰边界**：
  - 严禁直接修改 `main.py`、`core/*`、除 `tests/test_performance.py` 外的其他 `tests/*`、`metadata.yaml`、`_conf_schema.json`、`pyproject.toml`、`README.md`、`docs/*`、`tasks/*`（若终审发现任何代码/测试 Bug，须立刻中止并按 [../../AGENTS.md](../../AGENTS.md) 第 5 节先登记 GitHub Issue 后再派发修复任务）。
  - 严禁接触任何真实线上服务器环境或真实运行态凭据。

---

## 5. 核心交付物与实现要点

1. **全量本地离线门禁执行与证据采集（含 `tests/test_performance.py`）**：
   - 依次执行 `uv run ruff check .`、`uv run ruff format --check .`、`uv run pyright`、`uv run pytest -v` 与 `uv run pytest tests/test_performance.py -v`，确保全部 9 个测试文件（`test_architecture_boundaries.py`、`test_models.py`、`test_config.py`、`test_identity.py`、`test_buffer.py`、`test_formatter.py`、`test_prompt_builder.py`、`test_main_integration.py`、`test_performance.py`）100% 通过且零跳过；
   - `tests/test_performance.py` 须在纯离线环境下验证 `v1.1` 核心性能与内存界限：DTO `slots=True` 内存约束、`ConfigSnapshotCache` 高频命中零重解析、`GroupRingBuffer` 高基数 LRU 游标/群有界内存与 O(1) 空增量早退、`MessageFormatter` 100KB 超长文本早停截断耗时，以及 `PromptBuilder` 预渲染消费延迟。
2. **仓库卫生与安全审计**：
   - 检查 `git status` 与跟踪文件清单，确认无 `.venv/`、`__pycache__/`、`.pytest_cache/`、临时日志、运行态快照或未授权锁文件误入版本库；
   - 复核 `pyproject.toml` 运行态 `dependencies == []`；
   - 执行全仓库脱敏扫描，确保零真实 32 位十六进制 OpenID、零真实个人昵称/外号/人设名、零真实群号与零真实服务器路径。
3. **核验 `templates/deployment_handover.example.md`**：
   - 逐项比对交接模板中的插件目录占位符（`<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/`）、WebUI 必填脱敏配置项（`partner_ids`、`user_profiles_json` 等）、回滚方式、可选人工优化提示与线上 3 项实测场景（身份强识别确认、全群围观不串人确认、防双份上下文重复注入确认）是否与最终实现 100% 吻合。
4. **产出人工上线确认清单（于回报中交付，待人工审批）**：
   - 清晰列出：
     - 本地离线门禁全绿摘要（各项命令结果与用例总数）；
     - 交付文件清单与架构红线复核结论；
     - 人工上线前需填写的真实运行态配置项（仅列字段名与脱敏占位说明，不填真实值）；
     - 上线后 3 项群聊热验证检查项与一键无残留回滚步骤；
     - 明确提示：**等待人工确认后方可执行真实服务器部署**。

---

## 6. 红线检查项

- **绝不越权线上部署**：严禁在本任务中执行任何真实服务器连接、文件传输或线上进程操作。
- **终审零妥协**：任何 1 条 Lint Error、类型检查 Error、单测/E2E 失败、AST 边界违例或脱敏扫描命中，均直接判定门禁不通过（FAIL），禁止忽略或放宽门槛。
- **Bug 修复流程红线**：如终审发现代码或测试缺陷，须按 [../../AGENTS.md](../../AGENTS.md) 第 5 节先报备并登记 GitHub Issue，再由主会话委派修复子代理，不得在终审任务中私自改代码掩盖问题。
- **全仓强制脱敏**：汇报内容与核验产物中同样严禁出现任何真实敏感信息。

---

## 7. 本地离线验收命令与通过标准

```bash
# 1. 全量代码规范、格式与静态类型门禁
uv run ruff check .
uv run ruff format --check .
uv run pyright

# 2. 全量单元测试、离线 E2E 仿真、性能与内存基准及 AST 边界/脱敏守卫
uv run pytest -v
uv run pytest tests/test_performance.py -v

# 3. 仓库卫生、运行态零依赖与全仓脱敏复核
git status --short
python3 - <<'PY'
import re, tomllib
from pathlib import Path

pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
assert pyproject.get("project", {}).get("dependencies", []) == [], "运行态必须零第三方依赖"

handover = Path("templates/deployment_handover.example.md")
assert handover.exists() and handover.stat().st_size > 0, "缺少脱敏部署交接模板"

targets = [
    p for p in Path(".").rglob("*")
    if p.is_file()
    and not any(part in {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"} for part in p.parts)
    and p.suffix in {".py", ".md", ".json", ".yaml", ".yml", ".toml"}
]
for p in targets:
    text = p.read_text(encoding="utf-8")
    assert not re.search(r"\b[0-9A-Fa-f]{32}\b", text), f"检测到疑似 32 位十六进制 OpenID: {p}"
print(f"OK: audited {len(targets)} repository files with 0 sanitization violations")
PY
```

- **必须覆盖的终审检查清单**：
  1. `ruff check`、`ruff format --check`、`pyright` 全部 0 Error、0 Warning；
  2. `pytest -v` 与 `pytest tests/test_performance.py -v` 全量通过（涵盖全部 9 个测试文件：Wave 0~3 功能/E2E/AST 守卫 + Wave 4 性能与内存基准 `tests/test_performance.py`，0 Failed / 0 Error / 0 Skipped）；
  3. 运行态零第三方依赖、AST 依赖边界与全仓脱敏扫描 0 违规；
  4. `git status` 洁净无构建缓存或未授权文件残留；
  5. `templates/deployment_handover.example.md` 与 `README.md`、`_conf_schema.json` 口径完全一致。
- **通过标准**：上述全部命令退出码为 `0`，终审结论为 `PASS — Ready for Human Go-Live Approval`。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 全量离线验收命令执行汇总表（命令、退出码、用例数与核心输出摘要）；
2. 仓库卫生、AST 边界与全仓脱敏审计结论；
3. `templates/deployment_handover.example.md` 核验结果（一致项及如有偏差的建议修订项）；
4. 面向运维者的完整**人工上线确认清单**（含上线前脱敏配置项、3 项热验证点与一键回滚说明，并明确声明未触碰任何真实服务器）。
