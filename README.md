# Renpy-AI-Chat

基于 **Ren'Py 8.6.2** 的 AI 互动文字冒险游戏。大语言模型通过兼容 OpenAI 的 Chat Completions API 充当 Game Master（GM），根据玩家设定与对话历史即兴推进剧情；回复通过 SSE 流式显示在聊天界面中。

软件**不内置任何提示词、预设、角色卡或世界书**，所有设定由玩家自行导入或编写。

## 功能

| 模块 | 能力 |
|---|---|
| 对话与生成 | 流式回复、停止生成、重新生成与候选 Swipe、继续、编辑、删除、会话分支、错误气泡 |
| 提示词与人设 | System Prompt 草稿与「应用到当前游戏」、提示词库、参数预设、人设库、提示词组装器、宏系统 |
| 角色与世界观 | Character Card V2/V3 JSON/PNG 导入导出、PNG 头像、备用开场白选择、`post_history_instructions`、内嵌 `character_book`、世界书递归/互斥分组/角色绑定 |
| 会话与群聊 | 多会话 JSON、自动标题、载入/删除/分支、聊天记录导入导出与全量备份；群聊支持轮询、随机、自然顺序（点名优先）、手动指定、静音、连续自动发言 |
| 记忆与预算 | 长期记忆摘要（手动/自动）、上下文预算、历史窗口、token 用量提示、API 实际 usage 显示 |
| 连接与参数 | API 地址/Key/模型、温度/top_p/最大回复/超时/惩罚项/seed/停止词等生成参数 |

### 使用流程

1. 在 Ren'Py 启动器中添加项目目录并运行（或 `renpy.exe <项目目录>`）。
2. 首次运行填写 API 地址、API Key 与模型；默认地址为 `https://api.deepseek.com/chat/completions`，模型可选 `deepseek-flash`、`deepseek-v4-pro`。
3. 选择或新建人设 → 导入/填写 System Prompt（也可用角色卡或提示词组装器）→ 开始游戏。
4. 在聊天框输入行动；生成中可点「停止」，完成后可重新生成、继续、编辑、删除或分支。

修改设置中的 System Prompt 后，需点击「应用到当前游戏」才会更新当前会话；未应用的草稿不会进入请求。切换人设或使用角色卡时，当前单聊会立即同步。

会话、提示词库、参数预设、角色卡、世界书、人设、群聊定义与摘要等均保存在用户数据目录，不写入 `game/`。

## 环境要求

- Windows 10/11；本仓库**不包含** Ren'Py SDK，请自行安装 **Ren'Py 8.6.2 SDK**
- 可用的 API Key（默认 DeepSeek；也可填写兼容 OpenAI 流式接口的 API 地址）
- 提示词可放在 `prompts/`，支持 `.md` / `.markdown`；单个文件不超过 256 KB，正文不超过 30000 字符

## 提示词与宏

- **角色卡**：支持 Character Card V2/V3 JSON 和带 `chara` / `ccv3` 元数据的 PNG；导入 PNG 时图片会自动作为头像，编辑器可导入 PNG 头像。卡片的 `system_prompt`、`description`、`personality`、`scenario`、`mes_example` 会合并为 System Prompt；`post_history_instructions` 会作为本条回复的后置角色指令。角色卡列表的「开场白」按钮可选择主开场白或 `alternate_greetings` 中的备用开场白（新会话生效）。
- **世界书**：支持关键词、次要关键词、常驻、优先级、概率、扫描深度、注入预算；可导入 SillyTavern World Info JSON。支持递归触发（全局 0–5 层，条目可设「可被递归触发」「其正文继续触发」）、互斥分组（同组每轮只注入优先级最高的一条）以及角色绑定（留空=所有角色，可绑定角色卡文件名/角色名）。
- **提示词组装器**：按顺序拼装 System 消息，或按深度将条目插入对话历史；来源可引用主提示词、人设、世界书、长期记忆摘要或自定义文本。
- **聊天记录与备份**：会话管理中可单独导出任意会话，也可把全部会话备份为一个 JSON；「导入记录 / 备份」会校验后合并为新的会话（不覆盖现有记录）。导出包含完整消息、分支候选、提示词/角色卡/人设快照、记忆摘要和群聊设置。
- **常用宏**：`{{user}}` / `{{player_name}}`、`{{char}}`、`{{date}}`、`{{time}}`、`{{datetime}}`、`{{weekday}}`、`{{timestamp}}`、`{{random:a,b}}`、`{{pick:a,b}}`、`{{roll:2d6+3}}`、`{{lastMessage}}`、`{{lastUserMessage}}`、`{{lastCharMessage}}`、`{{newline}}`、`{{space}}`。宏最多展开 8 轮，未知宏原样保留。
- 旧式占位符 `{player_name}` / `{char}` 仍可用；`{{char}}` 会替换为当前角色名。

## 生成参数与上下文

主要参数默认值：

| 参数 | 默认 | 说明 |
|---|---:|---|
| temperature / top_p | 0.80 / 0.95 | 生成随机性 |
| max_tokens | 4096 | 单次回复上限；系统会限制为不超过 `context_budget - 256` |
| context_budget | 8192 | 提示词 + 回复的总预算 |
| history_limit | 20 | 发送给模型的历史消息条数上限（4–40） |
| timeout | 60 秒 | 单次 API 请求总等待上限（15–120） |
| frequency_penalty / presence_penalty | 0 / 0 | 频率惩罚 / 存在惩罚 |
| seed / stop | -1（随机）/ 空 | 固定种子；停止词每行一个、最多 4 个 |

提示词预算为 `context_budget - max_tokens`。系统会按历史窗口和 token 预算从最旧的历史开始裁剪本次请求，**本地聊天记录不删除**；如果 system、注入条目或最后一条消息仍放不下，本次发送会被拒绝并显示错误，不会发出超预算请求。token 数字为估算值：优先使用环境中的 `tiktoken`，否则按中文约 0.7 token/字、其他约 4 字符/token 估算，并加上每条消息约 4 token 的开销。

长期记忆摘要会按批把超出「保留最近 K 条」之外的可见消息压缩为摘要，只把**实际完整进入摘要输入**的消息计入已覆盖条数；摘要覆盖的早期消息之后不再重复发送。默认自动摘要阈值为 30 条未摘要消息，保留最近 10 条原文。

## 项目结构

```text
game/
├── script.rpy            入口、开局引导、主对话循环
├── chat_screen.rpy       聊天界面与消息样式
├── chat_actions.rpy      重新生成 / 继续 / 编辑 / 删除 / Swipe / 分支
├── llm_api.rpy           API 请求、后台线程、SSE 解析、错误处理与上下文组装
├── token_budget.rpy      token 计数、预算与历史裁剪
├── generation_settings.rpy 生成参数与参数预设
├── personas.rpy          人设与 Prompt Persona 组装
├── prompt_loader.rpy     Markdown 导入、提示词库、宏
├── prompt_assembler.rpy  提示词组装器
├── prompt_library.rpy    提示词库与预设界面
├── character_cards.rpy   Character Card V2/V3、PNG 导入导出
├── png_card_io.rpy       PNG 文本块读写
├── world_info.rpy        世界书
├── memory_summary.rpy    长期记忆摘要
├── group_chat.rpy        群聊
├── session_manager.rpy   会话保存、载入与分支
├── settings_screen.rpy   设置界面
├── screens.rpy / gui.rpy / options.rpy  Ren'Py 菜单、样式与项目配置
├── transfer_utils.rpy    文件选择与导出
└── ui/ / gui/            界面素材与字体
prompts/                  自行放置的 Markdown 提示词（默认只有说明）
```

## 数据与运行说明

Windows 用户数据目录通常为：

```text
%APPDATA%\RenPy\AIchat-1776452408\
```

其中包含 `persistent`、`chat_sessions/`、`character_cards/`、`world_info/`、`personas/`、`groups/`、`prompt_library/`、`presets/`、`prompt_assembler/`。

- 本游戏不使用 Ren'Py 内置存档，Esc / 右键不会打开默认存档菜单；返回标题请点聊天顶栏「标题」。
- `game/saves/`、`game/cache/`、`*.rpyc`、`*.rpymc` 与根目录日志属于运行产物，已被 `.gitignore` 忽略，**不应提交到 Git**。
- **API Key 仅保存在本机 `persistent` 中（压缩存储，可逆向还原）**。不要把 `game/saves/`、`%APPDATA%\RenPy\...`、截图或日志上传或发给他人；若曾泄露，请立即到服务商后台吊销并更换 Key。
- **聊天记录导出/备份是未加密 JSON**，包含完整消息、提示词、角色卡/人设快照和群聊设置；请私密保存，不要上传到公开仓库或分享给他人。
- 对外发布的长期方案应使用后端代理保存 API Key，或让玩家使用自己的 Key。
- 本项目为课堂原型。启动报错时先查看项目根目录的 `traceback.txt`；修改 `.rpy` 后可在游戏窗口按 `Shift+R` 热重载。
- Noto Sans SC 字体按 SIL Open Font License 分发，许可文本见 `game/NotoSansSC-OFL.txt`。
