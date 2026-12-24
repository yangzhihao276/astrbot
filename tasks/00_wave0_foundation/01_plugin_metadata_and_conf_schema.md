# 子任务书 `T0.1`：插件元数据与 WebUI 配置 Schema

## 1. 任务元信息

- **任务 ID**：`T0.1`
- **所属波次**：Wave 0（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（推荐先于 `T0.2` 完成）
- **建议子代理角色**：`Foundation Config Implementer`
- **权威契约与规范引用**：
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（17 项配置键、类型、默认值、描述与 `metadata.yaml` 契约）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（非侵入与脱敏原则）
  - [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)（Wave 0 门禁要求）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：创建 AstrBot v4.30.5 插件根目录所需的 `metadata.yaml` 与 `_conf_schema.json`，固化插件基础元信息与 WebUI 可视化配置的 17 项脱敏配置 Schema，为 `T1.2` 配置解析器与 AstrBot 宿主加载提供契约载体。
- **不在范围内**：不创建 `pyproject.toml` 或任何 `.py` 业务/测试源码；不改动根目录 `README.md`、`docs/` 或 `templates/`；不连接真实 AstrBot 宿主。

---

## 3. 前置依赖

- **阻塞前置**：蓝图设计文档（特别是 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)）已冻结。
- **最小上下文读取清单**：仅需阅读本任务书与 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/00_wave0_foundation/01_plugin_metadata_and_conf_schema.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/01_architecture_and_boundaries.md`
  - `AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `metadata.yaml`
  - `_conf_schema.json`
- **禁止触碰边界**：
  - 严禁创建或修改 `pyproject.toml`、`main.py`、`core/*`、`tests/*`、`docs/*`、`tasks/*`、`templates/*`、`README.md` 或任何锁文件。
  - 严禁修改任何 AstrBot 宿主配置或源码。

---

## 5. 核心交付物与实现要点

1. **`metadata.yaml`**（AstrBot v4.30.5 插件元信息）：
   - 包含 `name`（`astrbot_plugin_group_awareness`）、`desc`、`help`、`version`（如 `v0.1.0`）、`author`、`repo` 等标准字段，精确字段集合与文案以 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 为准。
   - 保持标准 UTF-8 编码、合法 YAML 语法，无制表符缩进，描述清晰体现「隔离对话下全群共享视野与基于 User ID 的身份强识别」。
2. **`_conf_schema.json`**（AstrBot WebUI 配置 Schema，共 17 项冻结配置）：
   - 完整定义 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 规定的全部 **17 个冻结配置键**（严禁增删或改名）：
     - `enabled`、`buffer_max_size`、`max_inject_messages`、`initial_inject_messages`、`max_chars_per_message`、`record_bot_replies`、`bot_display_name`、`strip_builtin_group_context`、`inject_identity_reminder`、`inject_identity_in_private`、`partner_ids`、`partner_label`、`partner_hint`、`member_hint`、`user_profiles_json`、`group_whitelist`、`group_blacklist`。
   - 每项配置的 `description`、`type`（对齐 AstrBot WebUI 支持的 `bool` / `int` / `string` / `text` / `list` 等类型）、`default` 与 `hint` 严格与 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 保持一致。
   - **脱敏默认值强制要求**：
     - `partner_ids` 默认值**必须为空列表 `[]`**，严禁写入任何真实或疑似真实 OpenID；
     - `user_profiles_json` 默认值**必须为 `"{}"`**，其 `hint` 示例仅允许使用 `<KNOWN_USER_1_OPENID>`、`<KNOWN_USER_1_ALIAS>` 等显式占位符；
     - `bot_display_name` 默认值为中性通用名称 `"助手"`（严禁出现真实个人人设名）；
     - `group_whitelist` 与 `group_blacklist` 默认值均为 `[]`。

---

## 6. 红线检查项

- **强制脱敏**：`metadata.yaml` 与 `_conf_schema.json` 中严禁出现任何 32 位十六进制真实 OpenID、真实个人昵称/外号/人设名、真实群号或真实服务器路径。
- **契约一致性**：17 项配置键名称、类型、默认值与 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 100% 一致，不得私自增删或改名字段；如发现契约存在歧义，先向主会话汇报并等待事实源修订。
- **非侵入与零副作用**：不触碰宿主 `cmd_config.json` 或人设 `begin_dialogs` 配置。
- **文件范围纪律**：不提前创建 `.py` 源码或锁文件。

---

## 7. 本地离线验收命令与通过标准

> 说明：`T0.1` 执行时尚未建立 `T0.2` 的 `pyproject.toml` 与 `pytest` 环境，因此使用 Python 3.11+ 标准库完成离线结构与脱敏校验；`T0.2` 完成后将把这两个文件纳入 `tests/test_architecture_boundaries.py` 自动化回归门禁。

```bash
# 1. 校验 _conf_schema.json 为合法 JSON、恰好包含 17 项配置且默认值完全脱敏
python3 - <<'PY'
import json, re
from pathlib import Path

EXPECTED_17_KEYS = {
    "enabled",
    "buffer_max_size",
    "max_inject_messages",
    "initial_inject_messages",
    "max_chars_per_message",
    "record_bot_replies",
    "bot_display_name",
    "strip_builtin_group_context",
    "inject_identity_reminder",
    "inject_identity_in_private",
    "partner_ids",
    "partner_label",
    "partner_hint",
    "member_hint",
    "user_profiles_json",
    "group_whitelist",
    "group_blacklist",
}

raw = Path("_conf_schema.json").read_text(encoding="utf-8")
schema = json.loads(raw)
assert isinstance(schema, dict), "_conf_schema.json 顶层必须为 JSON 对象"
assert set(schema.keys()) == EXPECTED_17_KEYS, (
    f"配置键集合不匹配: 缺少 {EXPECTED_17_KEYS - set(schema.keys())}, 多余 {set(schema.keys()) - EXPECTED_17_KEYS}"
)
for k, v in schema.items():
    assert isinstance(v, dict), f"配置项 {k} 必须为对象"
    assert {"description", "type", "default"} <= v.keys(), f"配置项 {k} 缺少必要键"
assert schema["partner_ids"]["default"] == [], "partner_ids 默认值必须为空列表"
assert schema["user_profiles_json"]["default"] == "{}", "user_profiles_json 默认值必须为 '{}'"
assert schema["bot_display_name"]["default"] == "助手", "bot_display_name 默认值必须为 '助手'"
assert not re.search(r"\b[0-9A-Fa-f]{32}\b", raw), "检测到疑似真实 32 位十六进制 OpenID"
assert not re.search(r"/(?:" + "opt|root|home" + r")/", raw), "检测到疑似真实服务器路径"
print(f"OK: _conf_schema.json verified ({len(schema)} keys exact match)")
PY

# 2. 校验 metadata.yaml 基础结构、必填键与脱敏（若环境含 PyYAML 则同步做完整解析）
python3 - <<'PY'
import re
from pathlib import Path

raw = Path("metadata.yaml").read_text(encoding="utf-8")
assert "\t" not in raw, "metadata.yaml 禁止使用 Tab 缩进"
assert not re.search(r"\b[0-9A-Fa-f]{32}\b", raw), "检测到疑似真实 32 位十六进制 OpenID"
assert not re.search(r"/(?:" + "opt|root|home" + r")/", raw), "检测到疑似真实服务器路径"
try:
    import yaml  # type: ignore
    data = yaml.safe_load(raw)
    assert isinstance(data, dict) and data.get("name") == "astrbot_plugin_group_awareness"
    for key in ("name", "desc", "version", "author"):
        assert key in data and isinstance(data[key], str) and data[key].strip(), f"缺少字段: {key}"
except ModuleNotFoundError:
    for prefix in ("name:", "desc:", "version:", "author:"):
        assert any(line.startswith(prefix) for line in raw.splitlines()), f"缺少字段前缀: {prefix}"
    assert "name: astrbot_plugin_group_awareness" in raw
print("OK: metadata.yaml verified")
PY
```

- **必须覆盖的验收检查点**：
  1. `_conf_schema.json` 合法 JSON 解析、缩进整洁且恰好 17 项，与 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 字段清单逐项核对无遗漏；
  2. `partner_ids` 默认 `[]`、`user_profiles_json` 默认 `"{}"`、`group_whitelist` 与 `group_blacklist` 默认 `[]`；
  3. `metadata.yaml` 插件名称、版本、描述与帮助文案合法完整；
  4. 两个文件脱敏扫描 0 命中。
- **通过标准**：上述离线校验命令均以退出码 `0` 通过（100% 无报错）。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际创建的文件清单（`metadata.yaml`、`_conf_schema.json`）及 17 项配置键摘要；
2. 本地离线验收命令的完整执行结果与退出码；
3. 红线检查项（17 项契约一致性、强制脱敏、零越界文件修改）的逐条自检结论；
4. 若发现配置契约中存在任何字段定义模糊点，明确列出并停止猜测，交由主会话确认。
