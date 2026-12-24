# 子任务书 `T4.1`：补充运行态使用说明、WebUI 配置参考与排错指南（`README.md`）

## 1. 任务元信息

- **任务 ID**：`T4.1`
- **所属波次**：Wave 4（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（阻塞 `T4.2` 最终全量门禁复核）
- **建议子代理角色**：`Runtime Documentation Maintainer`
- **权威契约与规范引用**：
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（17 项配置键、类型、默认值与含义事实源）
  - [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)（提示词注入效果与内置 `group_icl_enable` 防冲突机制）
  - [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)（文档验收与交接标准）
  - [../../templates/deployment_handover.example.md](../../templates/deployment_handover.example.md)（脱敏部署路径与上线验证项口径对齐）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：在保留根目录 `README.md` 原有项目定位与工程蓝图/任务树导航索引的前提下，补充面向运维者的运行态使用章节——包括插件安装与重载步骤、AstrBot WebUI 17 项配置字段说明表、可选人工调优提示与常见排错指南，全程保持严格脱敏并与已实现代码 100% 一致。
- **不在范围内**：不修改任何 `.py` 业务/测试源码、`_conf_schema.json`、`metadata.yaml`、`docs/*` 或 `tasks/*`；不写入任何真实环境凭据、真实 OpenID 或真实服务器地址。

---

## 3. 前置依赖

- **阻塞前置**：Wave 3 退出门禁（`T3.1`、`T3.2`）100% 通过。
- **最小上下文读取清单**：本任务书、`README.md`、`_conf_schema.json`、`metadata.yaml`、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../templates/deployment_handover.example.md](../../templates/deployment_handover.example.md)。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/04_wave4_release_readiness/01_runtime_readme_and_troubleshooting.md`
  - `README.md`、`metadata.yaml`、`_conf_schema.json`
  - `docs/02_data_and_config_contracts.md`
  - `docs/04_prompt_and_interaction_spec.md`
  - `docs/05_wave_development_handbook.md`
  - `templates/deployment_handover.example.md`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `README.md`
- **禁止触碰边界**：
  - 严禁修改 `main.py`、`core/*`、`tests/*`、`metadata.yaml`、`_conf_schema.json`、`pyproject.toml`、`docs/*`、`tasks/*`、`templates/*`。

---

## 5. 核心交付物与实现要点

1. **更新根目录 `README.md`**（增量完善，保留原有导航索引结构）：
   - **安装与启用说明（脱敏）**：
     - 说明运行环境前提（AstrBot v4.30.5、Python 3.11+、运行态零第三方依赖、开启 `unique_session: true`）；
     - 安装目录示例统一使用 `<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/` 占位符；
     - 说明在 AstrBot WebUI「插件管理」重载插件、检查加载日志及在插件设置页完成脱敏配置填入；
     - 说明一键无残留回退方式（WebUI 禁用或移除插件目录即可回退，本插件绝不修改宿主 `cmd_config.json` 或人设 `begin_dialogs`）。
   - **WebUI 17 项配置说明表**：
     - 与 `_conf_schema.json` 及 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 逐项对齐，列出全部 17 个配置键名、类型、默认值、调优建议与 `user_profiles_json` 脱敏示例（仅使用 `<KNOWN_USER_1_OPENID>`、`<KNOWN_USER_1_ALIAS>` 等占位符）；
     - 注明支持 WebUI 修改热生效（含缓冲区容量热调）。
   - **可选人工配合优化（非强制）**：
     - 提示运维者可在确认插件稳定运行后，自行决定是否在 AstrBot WebUI 手动关闭内置 `group_icl_enable` 以节省冗余内存记录开销，以及是否手动精简人设 `begin_dialogs`；强调插件本身绝不自动改动宿主配置。
   - **常见排错指南（Troubleshooting）**：
     - 群内无共享背景注入：排查 `enabled`、`group_whitelist` / `group_blacklist`、群内是否尚无其他成员新增发言、适配器是否返回有效 `group_id`；
     - 伴侣/熟人身份未识别：核对平台真实 `User ID`（严禁填昵称）、检查 `user_profiles_json` 是否为合法 JSON（非法 JSON 会自动安全降级为空并输出告警日志）；
     - 怀疑出现双份群背景块：确认 `strip_builtin_group_context` 开启、核查 `on_llm_request` 优先级（`-10`）；
     - 重启后群背景变空：说明当前插件发布版本 `v0.1.0`（数据与接口契约版本 `v1.1`）采用纯内存环形缓冲、重启自动清空属预期设计；
     - `/reset` 或 `/new` 后丢失上下文：说明插件会自动回补最近 `initial_inject_messages` 条群背景；
     - 私聊未带入群记忆：说明当前版本明确不包含「私聊 ↔ 群聊」跨会话互通以保障单群隐私边界。
   - **本地开发与离线测试快速命令**：附上 `uv run pytest -v`、`uv run ruff check .`、`uv run pyright` 供二次开发者复现验证。

---

## 6. 红线检查项

- **强制脱敏**：`README.md` 严禁出现任何真实 32 位十六进制 OpenID、真实个人昵称/外号/人设名、真实群号、真实服务器 IP 或主机绝对路径。
- **与代码/Schema 单一事实源一致**：17 项配置键名称、类型、默认值必须与 `_conf_schema.json` 100% 匹配，相对链接全部有效不失效。
- **保留原有蓝图导航**：不得破坏根目录 `README.md` 已有的 `docs/`、`tasks/`、`templates/`、`AGENTS.md` 索引入口。
- **非侵入声明准确**：清晰区分「插件行为」与「运维者可选人工操作」，不误导用户以为插件会自动改写宿主配置。

---

## 7. 本地离线验收命令与通过标准

```bash
# 1. 核验 README.md 覆盖 _conf_schema.json 全部 17 项配置键、相对链接均存在且零敏感信息泄露
python3 - <<'PY'
import json, re
from pathlib import Path

readme = Path("README.md").read_text(encoding="utf-8")
schema = json.loads(Path("_conf_schema.json").read_text(encoding="utf-8"))
missing = [k for k in schema.keys() if k not in readme]
assert not missing, f"README.md 缺少配置项说明: {missing}"
assert not re.search(r"\b[0-9A-Fa-f]{32}\b", readme), "README.md 检测到疑似 32 位十六进制 OpenID"
assert not re.search(r"/(?:" + "opt|root|home" + r")/", readme), "README.md 检测到疑似真实服务器路径"
for link in re.findall(r"\]\(([^)#]+)\)", readme):
    if link.startswith(("http://", "https://", "mailto:")):
        continue
    assert Path(link).exists(), f"README.md 存在失效相对链接: {link}"
print(f"OK: README.md verified against all {len(schema)} config keys and relative links")
PY

# 2. 运行架构边界与全仓脱敏守卫测试
uv run pytest tests/test_architecture_boundaries.py -v
```

- **必须覆盖的验收检查点**：
  1. `README.md` 逐项覆盖 `_conf_schema.json` 全部 17 项配置键；
  2. 包含安装与脱敏配置步骤、可选人工优化说明、至少 5 类常见排错场景及本地离线测试命令；
  3. 所有站内相对链接有效且保留原项目架构导航；
  4. 脱敏扫描与 `tests/test_architecture_boundaries.py` 100% 通过。
- **通过标准**：上述两条校验命令均以退出码 `0` 通过（0 Failed / 0 Error）。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. `README.md` 新增与更新章节结构摘要；
2. 离线脚本与 `tests/test_architecture_boundaries.py` 完整执行结果；
3. 红线检查项自检结论（17 项配置一致性、全链接有效、强制脱敏通过、未触碰任何源码或契约文件）；
4. 如发现 `templates/deployment_handover.example.md` 与运行态步骤存在口径差异，记录差异供 `T4.2` 与主会话确认。
