# Renpy-AI-Chat

《Ren'Py 游戏开发实践》课程示例：一款接入大语言模型作为 Game Master（GM）的互动文字冒险游戏。

玩家自定义角色名、世界观与 System Prompt，GM 根据对话历史即兴推进剧情；回复通过 SSE 流式输出，逐字显示在聊天界面中。

## 功能

- 聊天式文字冒险界面：对话历史、思考中提示、流式回复、自动滚动
- 自定义 System Prompt（支持 `{player_name}` 占位符）
- API 地址、API Key、模型名称可配置，设置保存在 `persistent` 中
- 出错时在对话中显示错误提示，不会卡死界面
- 上下文只发送 system 消息与最近 20 条对话，本地历史完整保留

## 环境要求

- Windows
- Ren'Py 8.6.2 SDK（本仓库上层目录已提供 `renpy-8.6.2-sdk/`）
- 可用的 DeepSeek API Key


## 首次配置

1. 启动后如未配置 API Key，会先进入 API 配置界面：填写 API 地址、API Key，选择模型（`deepseek-flash` 或 `deepseek-v4-pro`）。
2. 进入游戏后输入角色名，填写或粘贴 System Prompt，点击「确认并开始」。
3. 收到 AI 开场白后，在底部输入行动并发送即可。

默认 API 地址为 `https://api.deepseek.com/chat/completions`。进入游戏后，可在右上角「设置」→「AI 设置」中修改配置；修改 System Prompt 后点击「应用到当前游戏」生效。

## 项目结构

```
Renpy-AI-Chat/game/
├── script.rpy        游戏入口、角色名与设定引导、主对话循环 chat_loop
├── chat_screen.rpy   聊天界面 chat_ui 与消息样式
├── llm_api.rpy       API 配置、后台线程、SSE 流式解析、剪贴板粘贴
├── screens.rpy       默认菜单系统与「设置」中的 AI 配置区
├── options.rpy       游戏名称、版本、构建配置
└── gui.rpy           默认 GUI 主题与字体
```

## 注意

- API Key 仅保存在本机 `persistent` 数据中，**不要**写入代码、截图或提交到 Git。
- 本项目为课堂原型：如果要公开发布，应改为由后端代理保存 API Key，或让玩家自带 Key。
- 修改 `.rpy` 文件后，可回到游戏窗口按 `Shift+R` 热重载；启动报错时优先查看工程根目录的 `traceback.txt`。
