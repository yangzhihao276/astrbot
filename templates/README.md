# 脱敏配置与部署交接模板（`templates/`）

本目录仅存放**完全脱敏**的配置示例与部署交接清单模板，不包含任何真实用户身份标识、群号、服务器地址或凭据。

---

## 1. 模板索引

| 模板文件 | 用途说明 | 推荐本地工作副本（已被 `.gitignore` 忽略） |
| --- | --- | --- |
| [plugin_config.example.json](plugin_config.example.json) | 覆盖全部 17 项插件配置的合法 JSON 脱敏示例，可作为 AstrBot WebUI 参数填写与本地离线配置校验对照参考 | `plugin_config.local.json` 或 `plugin_config.json` |
| [deployment_handover.example.md](deployment_handover.example.md) | 离线门禁核对、服务器插件目录部署、WebUI 重载与参数填写、3 组真机验收场景、人工调优提示与零残留回退交接清单 | `deployment_handover.local.md` |

---

## 2. 关联权威文档

在使用模板前，建议对照以下文档核实配置契约、提示词格式与发布门禁：

- [../README.md](../README.md) — 项目根目录总览与导航
- [../AGENTS.md](../AGENTS.md) — AI 协作分工规范
- [../.gitignore](../.gitignore) — 仓库忽略规则（确认本地真实副本不会被纳入版本控制）
- [../docs/02_data_and_config_contracts.md](../docs/02_data_and_config_contracts.md) — 17 项配置键定义、类型校验与边界兜底契约
- [../docs/04_prompt_and_interaction_spec.md](../docs/04_prompt_and_interaction_spec.md) — 身份提示词与 `<system_reminder>` 注入规范
- [../docs/05_wave_development_handbook.md](../docs/05_wave_development_handbook.md) — 波次推进与离线验收门禁
- [../tasks/04_wave4_release_readiness/README.md](../tasks/04_wave4_release_readiness/README.md) — Wave 4 发布就绪与实测交接任务书

---

## 3. 本地使用步骤

请勿直接修改 `templates/*.example.*` 填入真实环境信息。推荐在仓库根目录复制出本地忽略副本后再填写：

```bash
# 1. 复制插件配置示例到本地忽略文件
cp templates/plugin_config.example.json plugin_config.local.json

# 2. 复制部署与实测交接清单到本地忽略文件
cp templates/deployment_handover.example.md deployment_handover.local.md
```

填写真实参数后：
- 在本地可用 `python3 -m json.tool plugin_config.local.json > /dev/null` 校验 JSON 合法性（尤其是 `user_profiles_json` 字段内部转义后的 JSON 字符串）；
- 将确认无误的配置参数逐项录入 AstrBot WebUI 的插件设置页；
- 依据 `deployment_handover.local.md` 逐步完成离线门禁核对、服务器部署与真机场景验收。

---

## 4. 统一脱敏占位符说明

| 占位符 | 含义与替换要求 |
| --- | --- |
| `<PARTNER_OPENID>` | 亲密伴侣在目标平台（如 `qq_official`）的真实 `User ID` / OpenID（严禁填写昵称） |
| `<PARTNER_NICKNAME>` | 伴侣在提示词与身份标注中使用的称呼/标签 |
| `<KNOWN_USER_1_OPENID>` / `<KNOWN_USER_2_OPENID>` | 已备注熟人在目标平台的真实 `User ID` / OpenID |
| `<KNOWN_USER_1_ALIAS>` / `<KNOWN_USER_2_ALIAS>` | 对应熟人的外号或常用称呼（同步用于 `@` 提及标注） |
| `<BOT_DISPLAY_NAME>` | 机器人在全群共享背景时间线中的显示名称 |
| `<PLATFORM_ID>` | AstrBot 平台实例标识（例如 `qq_official` 适配器对应的平台 ID） |
| `<GROUP_ID>` / `<GROUP_ID_A>` / `<GROUP_ID_B>` | 平台真实群标识（多群严格按 `<PLATFORM_ID>:<GROUP_ID>` 隔离） |
| `<ASTRBOT_PLUGINS_DIR>` | 目标服务器上 AstrBot 插件目录绝对路径（如 `.../data/plugins`） |
| `<SERVER_HOST>` / `<SERVER_USER>` | 部署目标服务器主机地址与登录账号 |

---

## 5. 安全提醒（严禁触碰红线）

> **严禁提交真实敏感信息回仓库！**
>
> - 严禁将真实 32 位十六进制 OpenID、真实群号、真实个人昵称/外号、真实服务器 IP/绝对路径或凭据写入 `templates/` 下的任何受跟踪文件。
> - `plugin_config.json`、`*.local.json`、`deployment_handover.local.md` 及 `secrets/` 均已在 [../.gitignore](../.gitignore) 中默认忽略，请勿使用 `git add -f` 强制暂存。
> - 每次提交前建议执行 `git status` 与 `git diff --cached` 复核变更内容，确保零敏感数据泄漏。
