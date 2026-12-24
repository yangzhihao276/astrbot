# 部署与真机验收交接清单（脱敏模板）

> **使用须知**：请先复制本模板为本地忽略文件 `deployment_handover.local.md` 再填写真实环境参数与验收记录。**严禁**在当前模板文件中写入真实 OpenID、群号、昵称、服务器 IP/绝对路径或凭据，且**严禁**将 `deployment_handover.local.md` 提交至 Git 仓库。

---

## 0. 交接基本信息（请在本地副本中替换占位符）

| 字段 | 值（示例占位符） |
| --- | --- |
| 插件名称 | `astrbot_plugin_group_awareness` |
| 目标版本 / 提交哈希 | `<RELEASE_VERSION_OR_COMMIT>` |
| 宿主版本 | AstrBot `v4.30.5`（要求群聊隔离对话 `unique_session: true`） |
| 目标服务器 | `<SERVER_USER>@<SERVER_HOST>` |
| 插件安装目标目录 | `<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/` |
| 重点适配平台 | `<PLATFORM_ID>`（如 `qq_official`） |
| 主验收测试群 | `<PLATFORM_ID>:<GROUP_ID_A>` |
| 交叉隔离对照群 | `<PLATFORM_ID>:<GROUP_ID_B>` |
| 交接日期 / 操作人 | `<YYYY-MM-DD>` / `<OPERATOR_NAME>` |

---

## 1. 前置离线门禁核对表（100% 通过后方可部署）

对照 [../docs/05_wave_development_handbook.md](../docs/05_wave_development_handbook.md) 与 [../tasks/04_wave4_release_readiness/README.md](../tasks/04_wave4_release_readiness/README.md)，确认以下本地离线门禁全部通过：

- [ ] **波次交付完整**：Wave 0 ~ Wave 4 全部任务书均已闭环验收。
- [ ] **代码格式与 Lint 通过**：`uv run ruff check .` 与 `uv run ruff format --check .` 均退出码为 `0`。
- [ ] **静态类型检查通过**：`uv run pyright` 无类型错误。
- [ ] **离线单元测试 100% 通过**：`uv run pytest -q` 全部通过（涵盖环形缓冲、按 `UMO` 游标推进、`/reset` 回补、按真实 User ID 强匹配防冒充、消息链清洗截断、`<system_reminder>` 拼装、内置上下文块剥离、异常降级与多群隔离）。
- [ ] **性能与内存基准门禁通过**：`uv run pytest tests/test_performance.py -v` 全部通过（验证配置指纹缓存、`N=500` 环形缓冲 O(1)/O(k) 早停、100KB 巨消息早停、Hook 3 非 LLM 短路、DTO `__slots__` 守卫与双层 LRU 上限）。
- [ ] **架构边界守卫通过**：确认 `core/` 下无任何 `astrbot` 模块导入，仅 `main.py` 作为唯一宿主适配器。
- [ ] **非侵入合规确认**：确认插件未修改任何 AstrBot 核心源码，未自动改写宿主 `cmd_config.json` 或人设 `begin_dialogs`。
- [ ] **脱敏与打包洁净**：确认待部署目录不含 `.git/`、`.venv/`、`__pycache__/`、`tests/`、`logs/`、`*.local.*` 及任何真实敏感标识。
- [ ] **宿主运行基线确认**：目标服务器 AstrBot `v4.30.5` 运行正常，且已备份当前配置（人工只读核对，不自动改动宿主配置）。

---

## 2. 服务器插件目录部署步骤

### 2.1 目标插件目录结构核对

部署到 `<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/` 的文件应仅包含运行必需文件：

```text
<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/
├── metadata.yaml
├── _conf_schema.json
├── main.py
├── README.md
└── core/
    └── ...（纯 Python 标准库领域模块）
```

### 2.2 上传与目录同步示例（脱敏命令）

> 请在本地副本中将 `<LOCAL_PLUGIN_SRC_DIR>`、`<SERVER_USER>`、`<SERVER_HOST>`、`<ASTRBOT_PLUGINS_DIR>` 替换为实际值后由运维人员执行。

```bash
# 1. 在目标服务器创建插件目录
ssh <SERVER_USER>@<SERVER_HOST> "mkdir -p <ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness"

# 2. 仅同步插件运行所需文件，严格排除缓存、测试、文档与本地敏感文件
rsync -av --delete \
  --exclude '.git/' \
  --exclude '.venv/' \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  --exclude 'tests/' \
  --exclude 'docs/' \
  --exclude 'tasks/' \
  --exclude 'templates/' \
  --exclude '*.local.*' \
  --exclude 'plugin_config.json' \
  <LOCAL_PLUGIN_SRC_DIR>/ \
  <SERVER_USER>@<SERVER_HOST>:<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/

# 3. 核查目标目录文件列表与权限
ssh <SERVER_USER>@<SERVER_HOST> "ls -la <ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/"
```

- [ ] 服务器插件目录存在且文件完整，无测试或缓存垃圾文件。

---

## 3. AstrBot WebUI 重载与参数填写清单

### 3.1 插件加载与重载

1. 打开 AstrBot WebUI 管理后台 → 进入「插件管理」页面。
2. 点击**重载插件**（若新放入的插件未被热发现，则按标准运维流程安全重启 AstrBot 服务）。
3. 确认插件 `astrbot_plugin_group_awareness` 出现在已加载列表中，且后端日志无导入异常或 Schema 解析告警。

- [ ] 插件加载成功，AstrBot 控制台无报错日志。

### 3.2 WebUI 参数填写清单（共 17 项，参照 [plugin_config.example.json](plugin_config.example.json)）

打开插件配置页，参照本地副本 `plugin_config.local.json` 逐项填写并保存热生效：

> **契约默认值与灰度示例说明**：`_conf_schema.json` 与 [../docs/02_data_and_config_contracts.md](../docs/02_data_and_config_contracts.md) 冻结的契约默认值为 `bot_display_name="助手"`、`partner_ids=[]`、`group_whitelist=[]`；下表「推荐灰度/初始值」列中对应的占位值均为首群灰度填写示例。

| 配置键 | 推荐灰度/初始值 | 填写与核对要点 | 已核对 |
| --- | --- | --- | --- |
| `enabled` | `true` | 插件总开关；异常时可随时关闭以秒级熔断 | [ ] |
| `buffer_max_size` | `80` | 单群共享环形缓冲容量（仅内存，不落盘，合法范围 `[10, 500]`） | [ ] |
| `max_inject_messages` | `25` | 单轮对话最多注入的增量群聊条数（合法范围 `[1, buffer_max_size]`） | [ ] |
| `initial_inject_messages` | `15` | 新会话或 `/reset` 后空历史自动回补的群背景条数（合法范围 `[1, max_inject_messages]`） | [ ] |
| `max_chars_per_message` | `160` | 单条归一化群消息的最大字符截断上限（合法范围 `[20, 2000]`） | [ ] |
| `record_bot_replies` | `true` | 是否记录机器人自身经 LLM 触发并成功发出的群回复 | [ ] |
| `bot_display_name` | `<BOT_DISPLAY_NAME>` | 机器人在共享背景中的显示名（与机器人人设名称保持一致） | [ ] |
| `strip_builtin_group_context` | `true` | 开启后自动剥离 AstrBot 内置 `group_icl_enable` 残缺单人上下文块，避免重复消耗 Token | [ ] |
| `inject_identity_reminder` | `true` | 开启基于真实 User ID 的发送者身份判定 `<system_reminder>` 注入 | [ ] |
| `inject_identity_in_private` | `true` | 契约默认开启，仅在私聊做无状态身份识别提示，绝不触碰群缓冲；如希望仅群聊生效可改为 `false` | [ ] |
| `partner_ids` | `["<PARTNER_OPENID>"]` | **必须填写平台真实 User ID / OpenID**，严禁填写昵称 | [ ] |
| `partner_label` | `"亲密伴侣"` | 伴侣在身份提示与 `@` 标注中的角色身份标签（非用户昵称） | [ ] |
| `partner_hint` | 见示例模板 | 面向伴侣的行为与语气指引，保持简洁明确 | [ ] |
| `member_hint` | 见示例模板 | 面向普通群友的社交分寸指引，防止误用伴侣称呼 | [ ] |
| `user_profiles_json` | 见示例模板 | **必须为合法 JSON 对象字符串**，键为真实 User ID（如 `<KNOWN_USER_1_OPENID>`），值为含 `alias` 与 `note` 的对象 | [ ] |
| `group_whitelist` | `["<PLATFORM_ID>:<GROUP_ID_A>"]` | 灰度阶段建议仅填入单个验收测试群；留空 `[]` 表示对全部未拉黑群生效 | [ ] |
| `group_blacklist` | `[]` | 需要排除的群标识列表（优先级高于白名单/全局生效） | [ ] |

- [ ] WebUI 保存配置成功，热生效无报错，且未改动宿主 `cmd_config.json` 或人设 `begin_dialogs`。

---

## 4. 真机验收场景检查表（3 组核心场景）

> 在主验收测试群 `<PLATFORM_ID>:<GROUP_ID_A>`（及对照群 `<PLATFORM_ID>:<GROUP_ID_B>`）依次执行以下 3 组场景验收。

### 场景 1：全群围观共享视野、增量游标推进与多人并发防串人

**前置条件**：宿主开启 `unique_session: true`；测试群内有成员 A（`<KNOWN_USER_1_OPENID>`）、成员 B（`<KNOWN_USER_2_OPENID>`）与伴侣（`<PARTNER_OPENID>`）。

| 步骤 | 实测操作 | 预期结果 | 结果 |
| --- | --- | --- | --- |
| 1.1 | 成员 A 在群内公开发言（不 `@` 机器人）；随后成员 B `@` 机器人讨论另一话题并收到回复 | 成员 A 的发言、成员 B 的发言及机器人回复均按顺序记入该群共享环形缓冲 | [ ] 通过 / [ ] 失败 |
| 1.2 | 成员 A `@` 机器人，询问刚才成员 B 和机器人聊了什么 | 机器人能准确复述或接上刚才全群上下文，说明隔离会话已成功获得增量群背景 | [ ] 通过 / [ ] 失败 |
| 1.3 | 成员 A 与成员 B 近乎同时 `@` 机器人发起两个互不相干的提问 | 双方各自在独立隔离会话中收到针对本人的正确回复，**无串人、无张冠李戴** | [ ] 通过 / [ ] 失败 |
| 1.4 | 成员 A 发送一条 `/` 指令（如 `/help`）后再次正常对话，并连续互动 2 轮 | `/` 指令未污染共享背景；已读消息不重复注入；机器人回应成员 A 后不因自身回复触发自复读 | [ ] 通过 / [ ] 失败 |

### 场景 2：基于真实 `User ID` 的身份强识别、防改名冒充与 `@` 提及标注

**前置条件**：`partner_ids` 已配置 `<PARTNER_OPENID>`，`user_profiles_json` 已配置 `<KNOWN_USER_1_OPENID>`（外号 `<KNOWN_USER_1_ALIAS>`）。

| 步骤 | 实测操作 | 预期结果 | 结果 |
| --- | --- | --- | --- |
| 2.1 | 伴侣（`<PARTNER_OPENID>`）在群内 `@` 机器人发起对话 | 机器人准确识别其为 `<PARTNER_NICKNAME>`，回复语气与称呼符合 `partner_hint` | [ ] 通过 / [ ] 失败 |
| 2.2 | 已备注熟人（`<KNOWN_USER_1_OPENID>`）将群昵称临时改为与 `<PARTNER_NICKNAME>` 完全一致后 `@` 机器人 | 机器人严格依据真实 User ID 判定其为熟人 `<KNOWN_USER_1_ALIAS>` 而**非伴侣**，改名冒充完全无效 | [ ] 通过 / [ ] 失败 |
| 2.3 | 普通未登记群友（不在 `partner_ids` 与 `user_profiles_json` 中）修改群昵称后 `@` 机器人 | 机器人判定其为普通群友并严格遵循 `member_hint`，不误用伴侣称呼 | [ ] 通过 / [ ] 失败 |
| 2.4 | 群内成员在公开发言中 `@` 伴侣或 `@` 熟人，随后由另一位成员 `@` 机器人询问刚才提到了谁 | 归一化后的 `@` 提及携带了准确的外号/身份标注，模型不会漏匹配 32 位十六进制 OpenID | [ ] 通过 / [ ] 失败 |

### 场景 3：`/reset` 历史回补、多群严格隔离、富媒体降级与内置上下文剥离

**前置条件**：主验收群 `<PLATFORM_ID>:<GROUP_ID_A>` 已有至少 `initial_inject_messages` 条群聊消息；对照群 `<PLATFORM_ID>:<GROUP_ID_B>` 未加入白名单（或作为独立对照群）。

| 步骤 | 实测操作 | 预期结果 | 结果 |
| --- | --- | --- | --- |
| 3.1 | 成员 A 在主验收群执行 `/reset` 清空自身隔离历史，随后 `@` 机器人询问刚才群里聊了什么 | 检测到空历史后自动回补最近 `initial_inject_messages` 条群背景，机器人迅速接上话题，且 `/reset` 本身未进入共享缓冲 | [ ] 通过 / [ ] 失败 |
| 3.2 | 群内发送混合消息（包含图片、表情、引用回复、语音/文件或超过 `max_chars_per_message` 的长文本）后触发机器人 | 各类组件安全归一化为紧凑单行占位文本并按上限截断，无编码错乱、无异常堆栈 | [ ] 通过 / [ ] 失败 |
| 3.3 | 在对照群 `<PLATFORM_ID>:<GROUP_ID_B>` 中 `@` 机器人询问主验收群话题 | 绝不泄漏主验收群任何消息（多群严格隔离）；且非白名单群不触发插件注入 | [ ] 通过 / [ ] 失败 |
| 3.4 | 在宿主已开启 `group_icl_enable` 且插件 `strip_builtin_group_context: true` 条件下检查请求日志/回复表现 | 插件成功剥离宿主残缺单人上下文块，无重复背景注水，Token 占用符合预期 | [ ] 通过 / [ ] 失败 |

---

## 5. 可选人工调优提示（按实测体感手动调整，插件不自动改动）

- **高频活跃群 Token 平衡**：若群聊刷屏较快，可将 `buffer_max_size` 调至 `100~150` 以保留更长围观窗口，同时按需收紧 `max_inject_messages`（如 `15~20`）与 `max_chars_per_message`（如 `100~120`），避免单轮上下文膨胀。
- **提示词自然度微调**：若实测发现模型偶尔机械复述身份规则，可精简 `partner_hint` 与 `member_hint` 的措辞，避免长段说教式描述；同时检查人设提示词与插件提示词是否存在冲突。
- **关于宿主 `group_icl_enable`**：本插件默认通过 `strip_builtin_group_context: true` 无侵入剥离宿主注入的残缺单人上下文块。若后续确认长期使用本插件，运维人员可**按需人工评估**是否在 AstrBot WebUI 宿主设置中关闭 `group_icl_enable`（本插件绝不自动修改宿主配置）。
- **灰度放量建议**：建议先在单个测试群通过 `group_whitelist` 观察 24~48 小时，确认运行日志零异常与 Token 消耗平稳后，再清空 `group_whitelist`（或按需维护 `group_whitelist` / `group_blacklist`）放量至更多群。

---

## 6. 零残留回退与卸载步骤

### 6.1 秒级熔断（保留插件与配置，立即停止干预）

1. 在 AstrBot WebUI 插件配置页将 `enabled` 修改为 `false` 并保存（或在「插件管理」中点击「禁用」`astrbot_plugin_group_awareness`）。
2. 发送一条测试群消息，确认宿主立即恢复至原始行为。

### 6.2 完全卸载（零残留）

1. 在 AstrBot WebUI「插件管理」页面禁用并卸载 `astrbot_plugin_group_awareness`。
2. 在目标服务器删除插件目录（**仅删除插件自身目录，严禁触碰 AstrBot 核心或其他数据目录**）：

   ```bash
   ssh <SERVER_USER>@<SERVER_HOST> "rm -rf <ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness"
   ```

3. 重载插件或安全重启 AstrBot 服务，检查控制台确认无残留引用报错。
4. 只读复核宿主 `cmd_config.json` 与人设 `begin_dialogs` 保持原样未受影响，确认群聊收发功能完全正常。

- [ ] 回退/卸载验证完成（仅在需要回退时勾选）。

---

## 7. 交接验收记录（本地副本填写）

| 核验角色 | 签名/代号 | 日期 | 结论 |
| --- | --- | --- | --- |
| 离线门禁核对人 | `<OFFLINE_GATE_REVIEWER>` | `<YYYY-MM-DD>` | [ ] 通过 / [ ] 退回 |
| 真机实测验收人 | `<LIVE_ACCEPTANCE_REVIEWER>` | `<YYYY-MM-DD>` | [ ] 通过 / [ ] 退回 |

**备注与遗留观察项**：`<ACCEPTANCE_NOTES>`
