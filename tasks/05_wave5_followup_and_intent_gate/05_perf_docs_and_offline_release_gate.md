# 子任务书 `T5.5`：性能基准同步、运维文档更新与 v0.2.0 全量离线发布门禁

## 1. 任务元信息

- **任务 ID**：`T5.5`
- **所属波次**：Wave 5（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（Wave 5 最终收口终审；**严禁擅自线上部署**）
- **建议子代理角色**：`Performance, Docs & Release Gate Auditor`
- **权威契约与规范引用**：
  - [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)（v0.2.0 全量离线质量门禁、性能阈值、仓库卫生与人工灰度确认流程）
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（27 项配置键事实源、4 个新增 `slots` DTO 与 `v0.2.0` / 契约 `v1.2` 口径）
  - [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)（自然追问、意图门禁、流式输出限制与运维排错口径）
  - [../../templates/deployment_handover.example.md](../../templates/deployment_handover.example.md)（脱敏部署、分阶段灰度与一键回退交接模板）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：完成 Wave 5（`v0.2.0` / 契约 `v1.2`）发布前最终收口：
  1. 按需对齐 `core/__init__.py` 公开导出（保持零循环依赖与零 `astrbot` 依赖）；
  2. 同步升级 `tests/test_performance.py` 至 27 项配置与契约 `v1.2`，校验新增 4 个 DTO `slots` 内存、`FollowupTracker` 双层 LRU 有界内存与 `peek_recent` 只读基准，同时严格守住既有 6 组性能与内存阈值不回退；
  3. 更新 `README.md`（补充 `v0.2.0` 功能说明、27 项配置表、WebUI 下拉直选模型指引、流式输出限制与排错指南）与 `templates/deployment_handover.example.md`（更新 `v0.2.0` 灰度与回退检查项）；
  4. 执行全仓库离线质量门禁（`ruff check`、`ruff format --check`、`pyright`、全量 `pytest`、仓库卫生与脱敏审计），并向主会话提交可审阅的 **`v0.2.0` 人工灰度确认清单**。
- **不在范围内**：**严禁擅自部署到真实服务器**（禁止 SSH、禁止拷贝至真实宿主插件目录、禁止重启远端服务或改动线上配置）；严禁在本收口任务中修改业务实现或既有功能测试（若终审暴露 Bug，须立即停止并按 [../../AGENTS.md](../../AGENTS.md) 第 5 节先登记 Issue 后再派发修复）。

---

## 3. 前置依赖

- **阻塞前置**：`T5.4`（[04_main_async_generator_and_e2e.md](./04_main_async_generator_and_e2e.md)）100% 通过验收，`main.py` 异步生成器改造与离线 E2E 仿真全绿。
- **最小上下文读取清单**：本任务书、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)、[../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)、`core/__init__.py`、`tests/test_performance.py`、`README.md`、`templates/deployment_handover.example.md`、`_conf_schema.json`、`metadata.yaml`、`pyproject.toml`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - 全仓库全部已交付文件（`main.py`、`core/*`、`tests/*`、`metadata.yaml`、`_conf_schema.json`、`pyproject.toml`、`README.md`、`.gitignore`、`docs/*`、`tasks/**/*`、`templates/*`、`AGENTS.md`）
- **允许创建/修改（严格仅限）**：
  - `core/__init__.py`（仅在需要对齐 `v1.2` 公开导出时微调，严禁引入循环依赖或 `astrbot`）
  - `tests/test_performance.py`
  - `README.md`
  - `templates/deployment_handover.example.md`
- **禁止触碰边界**：
  - 严禁修改 `main.py`、除 `core/__init__.py` 外的其他 `core/*.py`、除 `tests/test_performance.py` 外的其他 `tests/*.py`、`metadata.yaml`、`_conf_schema.json`、`pyproject.toml`、`docs/*`、`tasks/*`、`templates/plugin_config.example.json`。
  - 严禁接触任何真实线上服务器环境或真实运行态凭据。

---

## 5. 核心交付物与实现要点

1. **`core/__init__.py`（按需对齐导出）**：
   - 审阅现有导出约定：若仅作为纯净包声明文件则保持简洁不破坏原有约定；若存在显式 `__all__` 重导出，则按契约 `v1.2` 同步对齐新增公开符号，且严格满足 AST 边界测试与零循环导入。
2. **`tests/test_performance.py`（性能与内存基准升级至 `v0.2.0` / 27 项配置）**：
   - **27 键配置与对照类同步**：将 `_UnslottedPluginSettings` 及性能基准夹具同步更新为完整 27 项配置字段，保持与 `core/models.py`、`core/config.py` 完全一致；
   - **守住既有 6 组性能与内存基准阈值不回退**：确保原有 6 组核心基准（`slots` 内存节省、`ConfigSnapshotCache` 零重解析热路径、`GroupRingBuffer` 高基数 LRU 有界内存与 O(1) 空增量早退、`MessageFormatter` 超长文本早停截断、`PromptBuilder` 预渲染消费延迟等）在升级 27 键后仍全部稳定达标；
   - **新增 Wave 5 专项离线性能与内存验证**：
     - 校验新增 4 个不可变 DTO（`FollowupState`、`FollowupCandidateInput`、`FollowupDecision`、`IntentGateDecision`）启用 `slots=True` 无 `__dict__` 且满足紧凑内存占用；
     - 校验 `FollowupTracker` 双层 LRU（`1024×512` 语义验证及有界容量压测）与 `stale_ttl_seconds` 惰性过期清理的内存有界性；
     - 校验 `GroupRingBuffer.peek_recent(group_key, limit=5)` 高频只读基准（耗时达标且零游标变更副作用）。
3. **`README.md`（同步更新 `v0.2.0` 使用、配置与排错指南）**：
   - 保留原有架构蓝图与 `docs/`、`tasks/`、`templates/`、`AGENTS.md` 导航结构；
   - 补充 `v0.2.0`（契约 `v1.2`）核心新增能力说明：群聊自然追问免 @ 粘性窗口（功能 2）与可选轻量 LLM 意图门禁（功能 3），突出默认关闭（`followup_enable=false`）零侵入向后兼容特性；
   - 将 WebUI 配置参考表同步扩充至全部 **27 项冻结配置键**（与 `_conf_schema.json` 100% 对齐），重点补充 **`followup_intent_provider_id` 在 AstrBot WebUI 中通过下拉控件（`_special: select_provider`）直选轻量模型的配置指引**，示例占位符统一使用 `<FAST_INTENT_PROVIDER_ID>`；
   - 明确说明异步生成器 `yield event.request_llm(...)` 触发路径下的**流式输出限制与预期行为**（严格对齐 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md) 与 [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)）；
   - 增补 `v0.2.0` 常见排错条目：未触发免 @ 追问（排查开关、范围 `partner_only`/`all`、窗口/轮次、排除前缀、`@他人`/引用他人、纯标点或无文本非图媒体拦截）、意图门禁始终不放行或超时降级、连续快发消息触发并发防重入、`record_bot_replies=false` 与追问窗口解耦生效说明、`/reset` 清除粘性状态说明等。
4. **`templates/deployment_handover.example.md`（更新 `v0.2.0` 灰度与回退检查项）**：
   - 同步版本号至 `v0.2.0`（契约 `v1.2`），补充三阶段推荐灰度验证路径：
     1. 阶段一（零变更回归）：更新代码重启后保持 `followup_enable=false`，验证原有群聊共享视野与身份识别零回归；
     2. 阶段二（功能 2 伴侣灰度）：开启 `followup_enable=true`、`followup_scope="partner_only"`、关闭意图门禁，实测窗口内免 @ 追问、纯图片追问、轮次上限与 `/reset` 清理；
     3. 阶段三（功能 3 意图门禁灰度）：在 WebUI 下拉选择轻量模型（`<FAST_INTENT_PROVIDER_ID>`）并开启意图门禁，实测插话过滤、超时降级不抢话与响应延迟；
   - 补充无残留分层回退检查项（WebUI 即时热关闭意图门禁 / 热关闭 `followup_enable` 回退至 `v0.1.0` 行为，或禁用/移除插件目录彻底回退），全程保持严格脱敏。
5. **全量离线发布门禁与 `v0.2.0` 人工灰度确认清单**：
   - 执行全量 `ruff check`、`ruff format --check`、`pyright`、`pytest -v`、`pytest tests/test_performance.py -v`、仓库卫生与脱敏审计，全部退出码 `0`；
   - 于回报中输出完整的 **`v0.2.0` 人工灰度确认清单**（含离线全绿摘要、架构红线复核、灰度配置脱敏检查项、回退路径，并明确声明未触碰任何真实服务器）。

---

## 6. 红线检查项

- **绝不越权线上部署**：严禁执行任何 SSH、服务器文件拷贝、远端服务重启或修改真实线上配置文件。
- **终审零妥协**：任何 1 条 Lint Error、类型检查 Error、单测/E2E/性能阈值失败、AST 边界违例或脱敏扫描命中，均直接判定门禁不通过（FAIL），严禁放宽既有 6 组性能阈值或跳过测试。
- **Bug 修复流程红线**：若终审中暴露任何业务或既有测试缺陷，须立即中止并按 [../../AGENTS.md](../../AGENTS.md) 第 5 节先登记 GitHub Issue 后再由主会话委派修复，不得越权修改业务源码掩盖问题。
- **全仓强制脱敏**：文档、基准测试、交接模板与汇报文本严禁出现 32 位十六进制字符串、真实个人昵称/人设名、真实群号或硬编码宿主绝对路径。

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

# 3. 仓库卫生、版本一致性、27 项配置文档对齐与全仓脱敏复核
git status --short
python3 - <<'PY'
import json, re, tomllib
from pathlib import Path

pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
assert pyproject.get("project", {}).get("version") == "0.2.0", "pyproject.toml 版本必须为 0.2.0"
assert pyproject.get("project", {}).get("dependencies", []) == [], "运行态必须零第三方依赖"

schema = json.loads(Path("_conf_schema.json").read_text(encoding="utf-8"))
assert len(schema) == 27, f"_conf_schema.json 应为 27 项，实际 {len(schema)}"

example_cfg = json.loads(Path("templates/plugin_config.example.json").read_text(encoding="utf-8"))
assert set(example_cfg.keys()) == set(schema.keys()), "plugin_config.example.json 与 _conf_schema.json 键不一致"

readme = Path("README.md").read_text(encoding="utf-8")
missing = [k for k in schema.keys() if k not in readme]
assert not missing, f"README.md 缺少配置项说明: {missing}"
for link in re.findall(r"\]\(([^)#]+)\)", readme):
    if link.startswith(("http://", "https://", "mailto:")):
        continue
    assert Path(link).exists(), f"README.md 存在失效相对链接: {link}"

handover = Path("templates/deployment_handover.example.md")
assert handover.exists() and handover.stat().st_size > 0, "缺少脱敏部署交接模板"

host_path_re = re.compile(r"/(?:" + "opt|root|home|Users" + r")/")
targets = [
    p for p in Path(".").rglob("*")
    if p.is_file()
    and not any(part in {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"} for part in p.parts)
    and p.suffix in {".py", ".md", ".json", ".yaml", ".yml", ".toml"}
]
for p in targets:
    text = p.read_text(encoding="utf-8")
    assert not re.search(r"\b[0-9A-Fa-f]{32}\b", text), f"检测到疑似 32 位十六进制字符串: {p}"
    assert not host_path_re.search(text), f"检测到硬编码宿主绝对路径: {p}"
print(f"OK: audited {len(targets)} repository files, 27 config keys aligned, 0 sanitization violations")
PY
```

- **必须覆盖的终审检查清单**：
  1. `ruff check .`、`ruff format --check .`、`pyright` 全部 0 Error、0 Warning；
  2. `pytest -v` 与 `pytest tests/test_performance.py -v` 全量通过（涵盖全部 10 个测试文件，含 `tests/test_followup.py`、`tests/test_main_integration.py` 与升级后的 `tests/test_performance.py`，0 Failed / 0 Error / 0 Skipped），既有 6 组性能阈值与新增 Wave 5 基准全部达标；
  3. `README.md` 覆盖全部 27 项配置键、WebUI 下拉直选模型指引、流式限制与排错，且全部站内相对链接有效；
  4. `templates/deployment_handover.example.md` 已同步 `v0.2.0` 灰度与回退检查项；
  5. 运行态零第三方依赖、AST 依赖边界、仓库卫生与全仓脱敏扫描 0 违规。
- **通过标准**：上述全部命令退出码为 `0`，终审结论为 `PASS — v0.2.0 Ready for Human Gray-Release Approval`。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际修改文件清单（`core/__init__.py` 变更说明、`tests/test_performance.py`、`README.md`、`templates/deployment_handover.example.md`）及新增基准/文档摘要；
2. 全量离线门禁命令执行汇总表（命令、退出码、测试文件数/用例数与核心性能指标摘要）；
3. 仓库卫生、AST 边界与全仓脱敏审计结论；
4. 面向运维者的完整 **`v0.2.0` 人工灰度确认清单**（含分阶段灰度步骤、脱敏配置项、回退路径，并明确声明未触碰任何真实服务器）。
