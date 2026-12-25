# `v0.2.0` 部署、分阶段灰度与真机验收交接清单（脱敏模板）

> **使用须知**：请先复制本模板为本地忽略文件 `deployment_handover.local.md` 再填写真实环境参数与验收记录。**严禁**在当前模板文件中写入真实 OpenID、群号、昵称、模型提供商真实 ID、服务器 IP/绝对路径或凭据，且**严禁**将 `deployment_handover.local.md` 提交至 Git 仓库。

---

## 0. 交接基本信息（请在本地副本中替换占位符）

| 字段 | 值（示例占位符） |
| --- | --- |
| 插件名称 | `astrbot_plugin_group_awareness` |
| 目标版本 / 契约版本 / 提交哈希 | `v0.2.0` / 契约 `v1.2` / `<RELEASE_VERSION_OR_COMMIT>` |
| 宿主版本与基线要求 | AstrBot `v4.30.5`（群聊隔离对话 `unique_session: true`；启用免唤醒续聊与群回复回写时需保持默认非流式 `streaming_response: false`） |
| 目标服务器 | `<SERVER_USER>@<SERVER_HOST>` |
| 插件安装目标目录 | `<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/` |
| 重点适配平台 | `<PLATFORM_ID>`（如 `qq_official`） |
| 主验收测试群 | `<PLATFORM_ID>:<GROUP_ID_A>` |
| 交叉隔离对照群 | `<PLATFORM_ID>:<GROUP_ID_B>` |
| 可选轻量意图门禁提供商 | `<FAST_INTENT_PROVIDER_ID>`（在 WebUI 通过原生下拉直选） |
| 交接日期 / 操作人 | `<YYYY-MM-DD>` / `<OPERATOR_NAME>` |

---

## 1. 前置离线门禁核对表（100% 通过后方可部署）

对照 [../docs/05_wave_development_handbook.md](../docs/05_wave_development_handbook.md) 与 [../tasks/05_wave5_followup_and_intent_gate/README.md](../tasks/05_wave5_followup_and_intent_gate/README.md)，确认以下本地离线门禁全部通过：

- [ ] **波次交付完整**：Wave 0 ~ Wave 5（含 `T5.1` ~ `T5.5`）全部任务书均已闭环验收，版本号一致为 `v0.2.0`（契约 `v1.2`）。
- [ ] **代码格式与 Lint 通过**：`uv run --frozen ruff check .` 与 `uv run --frozen ruff format --check .` 均退出码为 `0`。
- [ ] **静态类型检查通过**：`uv run --frozen pyright` 0 Error、0 Warning。
- [ ] **全量离线测试 100% 通过**：`uv run --frozen pytest -v` 覆盖全部 10 个测试文件（含 `tests/test_followup.py` 与 `tests/test_main_integration.py`），0 Failed / 0 Error / 0 Skipped。
- [ ] **性能与内存基准门禁通过**：`uv run --frozen pytest tests/test_performance.py -v` 全部通过（覆盖 27 键配置指纹缓存、`N=500` 缓冲早停与 `peek_recent` 只读基准、100KB 巨消息早停、Hook 3 非 LLM 短路、10 个核心 DTO `__slots__` 守卫、`GroupRingBuffer` 与 `FollowupTracker` `1024×512` 双层 LRU + `600s` 惰性过期 + 零后台协程）。
- [ ] **架构边界守卫通过**：确认 `core/`（含 `core/followup.py`）零 `astrbot` 导入、运行态零第三方依赖、仅 `main.py` 作为唯一宿主适配器且零 `stop_event()` 调用。
- [ ] **非侵入合规确认**：确认插件未修改任何 AstrBot 核心源码，未自动改写宿主 `cmd_config.json` 或人设 `begin_dialogs`。
- [ ] **脱敏与打包洁净**：确认全仓脱敏扫描 0 违规，待部署目录不含 `.git/`、`.venv/`、`__pycache__/`、`tests/`、`logs/`、`*.local.*` 及任何真实敏感标识。
- [ ] **宿主运行基线确认**：目标服务器 AstrBot `v4.30.5` 运行正常，已只读核对配置备份，且如需启用 `v0.2.0` 免唤醒续聊已确认宿主未开启流式输出（`streaming_response: false`）。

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
    ├── __init__.py
    ├── models.py
    ├── ports.py
    ├── config.py
    ├── identity.py
    ├── buffer.py
    ├── followup.py
    ├── formatter.py
    └── prompt_builder.py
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
ssh <SERVER_USER>@<SERVER_HOST> "ls -la <ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/ <ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/core/"
```

- [ ] 服务器插件目录存在且 9 个 `core/*.py` 与根运行文件完整，无测试或缓存垃圾文件。

---

## 3. AstrBot WebUI 重载与 27 项参数填写清单

### 3.1 插件加载与重载

1. 打开 AstrBot WebUI 管理后台 → 进入「插件管理」页面。
2. 点击**重载插件**（若新放入的插件或 `v0.2.0` 升级未被热发现，则按标准运维流程安全重启 AstrBot 服务）。
3. 确认插件 `astrbot_plugin_group_awareness`（`v0.2.0`）出现在已加载列表中，且后端日志无导入异常或 Schema 解析告警。

- [ ] 插件加载成功，AstrBot 控制台无报错日志。

### 3.2 WebUI 参数填写清单（共 27 项，参照 [plugin_config.example.json](plugin_config.example.json)）

打开插件配置页，参照本地副本 `plugin_config.local.json` 逐项填写并保存热生效：

> **契约默认值与灰度示例说明**：`_conf_schema.json` 与 [../docs/02_data_and_config_contracts.md](../docs/02_data_and_config_contracts.md) 冻结的契约默认值为 `bot_display_name="助手"`、`partner_ids=[]`、`group_whitelist=[]`、`followup_enable=false`、`followup_intent_gate_enable=false`、`followup_intent_provider_id=""`；下表「初始/灰度推荐值」对应阶段一零变更回归起点。

| # | 配置键 | 初始/灰度推荐值 | 填写与核对要点 | 已核对 |
| --- | --- | --- | --- | --- |
| 1 | `enabled` | `true` | 插件总开关；异常时可随时关闭以秒级熔断 | [ ] |
| 2 | `buffer_max_size` | `80` | 单群共享环形缓冲容量（纯内存，合法范围 `[10, 500]`） | [ ] |
| 3 | `max_inject_messages` | `25` | 单轮对话最多注入的增量群聊条数（合法范围 `[1, buffer_max_size]`） | [ ] |
| 4 | `initial_inject_messages` | `15` | 新会话或 `/reset` 后空历史自动回补的群背景条数（合法范围 `[1, max_inject_messages]`） | [ ] |
| 5 | `max_chars_per_message` | `160` | 单条归一化群消息的最大字符截断上限（合法范围 `[20, 2000]`） | [ ] |
| 6 | `record_bot_replies` | `true` | 是否记录机器人自身经 LLM 触发并成功发出的群回复（与粘性窗口刷新解耦） | [ ] |
| 7 | `bot_display_name` | `<BOT_DISPLAY_NAME>` | 机器人在共享背景与意图门禁中的显示名（与机器人人设名称保持一致） | [ ] |
| 8 | `strip_builtin_group_context` | `true` | 开启后自动剥离 AstrBot 内置 `group_icl_enable` 残缺单人上下文块，避免重复消耗 Token | [ ] |
| 9 | `inject_identity_reminder` | `true` | 开启基于真实 User ID 的发送者身份判定 `<system_reminder>` 注入 | [ ] |
| 10 | `inject_identity_in_private` | `true` | 契约默认开启，仅在私聊做无状态身份识别提示，绝不触碰群缓冲或粘性窗口 | [ ] |
| 11 | `partner_ids` | `["<PARTNER_OPENID>"]` | **必须填写平台真实 User ID / OpenID**，严禁填写昵称 | [ ] |
| 12 | `partner_label` | `"亲密伴侣"` | 伴侣在身份提示与 `@` 标注中的角色身份标签（非用户昵称） | [ ] |
| 13 | `partner_hint` | 见示例模板 | 面向伴侣的行为与语气指引，保持简洁明确 | [ ] |
| 14 | `member_hint` | 见示例模板 | 面向普通群友的社交分寸指引，防止误用伴侣称呼 | [ ] |
| 15 | `user_profiles_json` | 见示例模板 | **必须为合法 JSON 对象字符串**，键为真实 User ID（如 `<KNOWN_USER_1_OPENID>`），值为含 `alias` 与 `note` 的对象 | [ ] |
| 16 | `group_whitelist` | `["<PLATFORM_ID>:<GROUP_ID_A>"]` | 灰度阶段建议仅填入单个验收测试群；留空 `[]` 表示对全部未拉黑群生效 | [ ] |
| 17 | `group_blacklist` | `[]` | 需要排除的群标识列表（优先级高于白名单/全局生效） | [ ] |
| 18 | `followup_enable` | `false`（阶段一保持关闭） | **功能 2 总开关**；阶段一保持 `false` 验证零回归，阶段二热切为 `true` | [ ] |
| 19 | `followup_scope` | `"partner_only"`（下拉框） | WebUI **原生下拉选框**；阶段二建议保持 `partner_only`，稳定后再按需切为 `all` | [ ] |
| 20 | `followup_window_seconds` | `60` | 连续对话粘性窗口时长（秒，合法范围 `[5, 600]`） | [ ] |
| 21 | `followup_max_turns` | `5` | 单次窗口最大连续免唤醒轮次（合法范围 `[1, 20]`） | [ ] |
| 22 | `followup_exclude_prefixes` | `[]` | 排除前缀列表（不区分大小写，按需填写自定义非对话口令前缀） | [ ] |
| 23 | `followup_intent_gate_enable` | `false`（阶段一/二关闭） | **功能 3 开关**；阶段三按需热切为 `true` | [ ] |
| 24 | `followup_intent_provider_id` | `<FAST_INTENT_PROVIDER_ID>`（下拉直选） | WebUI **原生下拉直选（`_special: "select_provider"`）**，直接选取已配置的轻量快速模型，无需手抄 ID | [ ] |
| 25 | `followup_intent_context_messages` | `5` | 意图门禁只读参考的近期群消息条数（合法范围 `[1, 12]`，不改游标） | [ ] |
| 26 | `followup_intent_timeout_seconds` | `3.0` | 轻量小模型意图判定超时阈值（秒，合法范围 `[0.5, 15.0]`） | [ ] |
| 27 | `followup_intent_fallback_allow` | `false` | 保持默认 `false`（Provider 缺失/超时/异常时保守拦截，防群内误插话） | [ ] |

- [ ] WebUI 保存配置成功，热生效无报错，且未改动宿主 `cmd_config.json` 或人设 `begin_dialogs`。

---

## 4. `v0.2.0` 三阶段分步灰度上线与真机验收检查表

> 在主验收测试群 `<PLATFORM_ID>:<GROUP_ID_A>`（及对照群 `<PLATFORM_ID>:<GROUP_ID_B>`）严格按 **Phase 1 → Phase 2 → Phase 3** 顺序推进灰度验收；任一阶段出现异常可立即通过第 6.1 节热开关回退。

### Phase 1：零变更基线回归（`followup_enable = false`）

**配置状态**：`enabled=true`、`followup_enable=false`、`followup_intent_gate_enable=false`、`group_whitelist=["<PLATFORM_ID>:<GROUP_ID_A>"]`。

#### 场景 1：全群围观共享视野、增量游标推进与多人并发防串人

| 步骤 | 实测操作 | 预期结果 | 结果 |
| --- | --- | --- | --- |
| 1.1 | 成员 A 公开发言（不 `@` 机器人）；随后成员 B `@` 机器人讨论另一话题并收到回复 | 成员 A、成员 B 的发言及机器人回复均按顺序记入该群共享环形缓冲；未触发免 `@` 续聊 | [ ] 通过 / [ ] 失败 |
| 1.2 | 成员 A `@` 机器人，询问刚才成员 B 和机器人聊了什么 | 机器人准确复述或接上全群上下文，隔离会话成功获得增量群背景 | [ ] 通过 / [ ] 失败 |
| 1.3 | 成员 A 与成员 B 近乎同时 `@` 机器人发起两个互不相干的提问 | 双方各自在独立隔离会话中收到针对本人的正确回复，**无串人、无张冠李戴** | [ ] 通过 / [ ] 失败 |
| 1.4 | 成员 A 发送 `/` 指令（如 `/help`）后正常对话并连续互动 2 轮 | `/` 指令未污染共享背景；已读消息不重复注入；机器人回应后不自复读 | [ ] 通过 / [ ] 失败 |

#### 场景 2：基于真实 `User ID` 的身份强识别、防改名冒充与 `@` 提及标注

| 步骤 | 实测操作 | 预期结果 | 结果 |
| --- | --- | --- | --- |
| 2.1 | 伴侣（`<PARTNER_OPENID>`）在群内 `@` 机器人发起对话 | 机器人准确识别其为 `<PARTNER_NICKNAME>`，语气与称呼符合 `partner_hint` | [ ] 通过 / [ ] 失败 |
| 2.2 | 已备注熟人（`<KNOWN_USER_1_OPENID>`）将群昵称临时改为与 `<PARTNER_NICKNAME>` 完全一致后 `@` 机器人 | 严格依据真实 User ID 判定为熟人 `<KNOWN_USER_1_ALIAS>` 而**非伴侣**，改名冒充无效 | [ ] 通过 / [ ] 失败 |
| 2.3 | 普通未登记群友修改群昵称后 `@` 机器人 | 判定为普通群友并遵循 `member_hint`，不误用伴侣称呼 | [ ] 通过 / [ ] 失败 |
| 2.4 | 群内成员公开发言 `@` 伴侣或 `@` 熟人，随后另一位成员 `@` 机器人询问刚才提到了谁 | 归一化后的 `@` 提及携带外号/身份标注，模型准确识别对象 | [ ] 通过 / [ ] 失败 |

#### 场景 3：`/reset` 历史回补、多群严格隔离、富媒体降级与内置上下文剥离

| 步骤 | 实测操作 | 预期结果 | 结果 |
| --- | --- | --- | --- |
| 3.1 | 成员 A 在主验收群执行 `/reset` 清空自身隔离历史，随后 `@` 机器人询问刚才群里聊了什么 | 检测到空历史后自动回补最近 `initial_inject_messages` 条群背景，`/reset` 未进入缓冲 | [ ] 通过 / [ ] 失败 |
| 3.2 | 群内发送混合消息（图片、表情、引用、语音/文件或超长文本）后触发机器人 | 组件安全归一化为紧凑单行文本并按上限截断，无编码错乱或异常堆栈 | [ ] 通过 / [ ] 失败 |
| 3.3 | 在对照群 `<PLATFORM_ID>:<GROUP_ID_B>` 中 `@` 机器人询问主验收群话题 | 绝不泄漏主验收群任何消息（多群严格隔离），非白名单群不触发注入 | [ ] 通过 / [ ] 失败 |
| 3.4 | 在宿主开启 `group_icl_enable` 且 `strip_builtin_group_context: true` 下检查请求表现 | 成功剥离宿主残缺单人上下文块，无双份背景重复注水 | [ ] 通过 / [ ] 失败 |

- [ ] **Phase 1 签放**：`followup_enable=false` 下原有全部能力零回归，准许进入 Phase 2。

---

### Phase 2：功能 2 仅伴侣粘性窗口灰度（`followup_enable = true`, `followup_scope = "partner_only"`, `followup_intent_gate_enable = false`）

**前置条件**：确认宿主处于默认非流式模式（`streaming_response: false`，否则 AstrBot `v4.30.5` 不触发 `after_message_sent` 导致窗口无法刷新）；在 WebUI 热开启 `followup_enable=true` 并保存。

| 步骤 | 实测操作 | 预期结果 | 结果 |
| --- | --- | --- | --- |
| 4.1 | 伴侣先 `@` 机器人并收到正常回复；在 `followup_window_seconds`（60 秒）内直接发文字追问（不 `@` 机器人） | 自动免 `@` 触发续聊，复用伴侣独立隔离会话且附带身份与增量群背景，无双回复 | [ ] 通过 / [ ] 失败 |
| 4.2 | 伴侣在有效粘性窗口内发送一张**纯图片**（不带文字、不 `@` 机器人） | 纯图片追问被放行并传入 `image_urls`，机器人自然回复图片内容 | [ ] 通过 / [ ] 失败 |
| 4.3 | 普通/已备注群友先 `@` 机器人收到回复后，在窗口内不 `@` 直接发言 | 因 `followup_scope="partner_only"` 被静默拦截，绝不误触发 | [ ] 通过 / [ ] 失败 |
| 4.4 | 伴侣在有效窗口内依次发送：`@` 其他群友的消息、引用回复他人消息、纯标点/纯表情消息、命中 `followup_exclude_prefixes` 的消息 | 上述消息均被硬规则静默拦截不抢话，但合法公开发言仍正常记入全群共享缓冲 | [ ] 通过 / [ ] 失败 |
| 4.5 | 伴侣在窗口内连续免 `@` 追问至达到 `followup_max_turns`（默认 5 轮）后再发第 6 条；或等待超过 `followup_window_seconds` 后再发 | 超过轮次上限或超时后停止免 `@` 触发；重新 `@` 机器人收到回复后轮次归零、窗口重新激活 | [ ] 通过 / [ ] 失败 |
| 4.6 | 伴侣在有效窗口内瞬间连续快发 2 条消息；以及执行 `/reset` 后紧接着不 `@` 发普通消息 | 连发触发 `in_flight` 防重入不产生双回复；`/reset` 同步清除游标与粘性窗口，重置后不再误触发旧窗口续聊 | [ ] 通过 / [ ] 失败 |

- [ ] **Phase 2 签放**：功能 2 硬规则粘性窗口准确稳定、无误触发与双回复，准许按需进入 Phase 3。

---

### Phase 3：功能 3 可选轻量小模型意图门禁灰度（`followup_intent_gate_enable = true`）

**前置条件**：在 WebUI 的 `followup_intent_provider_id` **原生下拉菜单**直接选择已配置的轻量快速模型（`<FAST_INTENT_PROVIDER_ID>`），将 `followup_intent_gate_enable` 设为 `true`，保持 `followup_intent_fallback_allow=false` 并保存热生效。

| 步骤 | 实测操作 | 预期结果 | 结果 |
| --- | --- | --- | --- |
| 5.1 | 伴侣与机器人对话后，在窗口内不 `@` 继续追问同一话题（例如补充问题细节） | 轻量模型返回 `YES`，主模型顺利续聊，整体延迟可接受，且 `peek_recent` 未扰动任何成员游标 | [ ] 通过 / [ ] 失败 |
| 5.2 | 伴侣在窗口内未 `@` 任何人，但发表明显面向其他群友的闲聊或自言自语感叹 | 轻量模型返回 `NO`，机器人安静不插话，避免打断群友交流 | [ ] 通过 / [ ] 失败 |
| 5.3 | （可选验证）临时将 `followup_intent_timeout_seconds` 调至极低值（如 `0.5`）或留空 Provider 观察降级日志后恢复 | 触发超时/缺失告警日志（全脱敏）并按 `followup_intent_fallback_allow=false` 保守不抢话，主消息流不报错不中断 | [ ] 通过 / [ ] 失败 |
| 5.4 | （可选放量）按需评估将 `followup_scope` 下拉切换为 `"all"` 观察多成员独立窗口互不干扰 | 各成员 `(group_key, sender_id)` 粘性窗口完全独立，无串台、无乱插话 | [ ] 通过 / [ ] 失败 |

- [ ] **Phase 3 签放**：功能 3 意图门禁准确率与延迟达标，可按运维计划继续放量或保持当前范围运行。

---

## 5. 可选人工调优提示（按实测体感手动调整，插件不自动改动）

- **高频活跃群 Token 平衡**：若群聊刷屏较快，可将 `buffer_max_size` 调至 `100~150` 以保留更长围观窗口，同时按需收紧 `max_inject_messages`（如 `15~20`）与 `max_chars_per_message`（如 `100~120`），避免单轮上下文膨胀。
- **粘性窗口与门禁手感微调**：若感觉免 `@` 追问窗口过短或过长，可直接在 WebUI 热调 `followup_window_seconds`（`[5, 600]`）与 `followup_max_turns`（`[1, 20]`）；若小模型偶发超时，优先换用延迟更低的轻量模型或适度放宽 `followup_intent_timeout_seconds`（`[0.5, 15.0]`）。
- **关于宿主 `group_icl_enable`**：本插件默认通过 `strip_builtin_group_context: true` 无侵入剥离宿主注入的残缺单人上下文块。若后续确认长期使用本插件，运维人员可**按需人工评估**是否在 AstrBot WebUI 宿主设置中关闭 `group_icl_enable`（本插件绝不自动修改宿主配置）。
- **灰度放量建议**：建议先在单个测试群通过 `group_whitelist` 观察 24~48 小时，确认运行日志零异常与 Token/小模型调用平稳后，再按需放宽 `group_whitelist` 或 `followup_scope`。

---

## 6. 瞬时分层回退与零残留卸载步骤

### 6.1 瞬时分层热回退（无需卸载、无需重启，保留现有配置）

1. **L1 回退（仅关闭轻量小模型意图门禁）**：
   在 AstrBot WebUI 插件配置页将 `followup_intent_gate_enable` 修改为 `false` 并保存（立即热生效），退回纯内存硬规则粘性窗口模式。
2. **L2 回退（瞬时回退至 `v0.1.0` 行为，关闭全部免唤醒续聊）**：
   在 AstrBot WebUI 插件配置页将 `followup_enable` 修改为 `false` 并保存（立即热生效），Hook 1 恢复零开销纯记录模式，群聊完全恢复为显式 `@` / 唤醒词触发。
3. **L3 回退（全插件秒级熔断）**：
   在 WebUI 插件配置页将 `enabled` 修改为 `false` 并保存（或在「插件管理」中点击「禁用」`astrbot_plugin_group_awareness`），确认宿主立即恢复至原始行为。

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
| Phase 1 基线回归验收人 | `<PHASE1_ACCEPTANCE_REVIEWER>` | `<YYYY-MM-DD>` | [ ] 通过 / [ ] 退回 |
| Phase 2/3 灰度验收人 | `<PHASE23_ACCEPTANCE_REVIEWER>` | `<YYYY-MM-DD>` | [ ] 通过 / [ ] 退回 |

**备注与遗留观察项**：`<ACCEPTANCE_NOTES>`
