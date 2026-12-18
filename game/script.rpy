# ============================================================================
# script.rpy — 游戏主脚本
# ============================================================================
# 本文件包含游戏的入口 (label start)、主对话循环 (label chat_loop)，
# 以及相关的 default 变量声明。
# ============================================================================

## ---------------------------------------------------------------------------
## default 变量声明
## ---------------------------------------------------------------------------
## 使用 Ren'Py 的 default 关键字声明游戏变量，确保存档/读档时正确保存和恢复。
## 这些变量的作用域为当前存档，每个存档独立。

# 对话历史列表 — 存储完整的 API 对话上下文
# 格式: [{"role": "system/user/assistant", "content": "..."}, ...]
default messages = []

# 玩家姓名
default player_name = ""

# AI 是否正在思考（用于界面显示状态）
default is_thinking = False

# AI 是否正在流式输出数据（用于控制界面展现模式）
default is_streaming = False

# 玩家自定义的 System Prompt（存入 persistent 以便跨存档共享和在设置中编辑）
default persistent.system_prompt = ""


## ---------------------------------------------------------------------------
## 游戏入口
## ---------------------------------------------------------------------------

label start:

    ## ---- 场景初始化 ----
    scene expression "#1a1a2e"

    ## 隐藏默认的快捷菜单（聊天界面有自己的布局）
    $ quick_menu = False

    ## ---- 检查 API Key 配置 ----
    if not persistent.api_key or persistent.api_key.strip() == "":
        "欢迎来到 AI 文字冒险！"
        "检测到你尚未配置 API Key。"
        "请先在「设置」中填写你的 API Key，然后重新开始游戏。"

        call screen preferences_api_setup

        if not persistent.api_key or persistent.api_key.strip() == "":
            "API Key 仍未配置，游戏无法继续。"
            return

    ## ---- 询问玩家姓名 ----
    $ player_name = renpy.input("请输入你的角色名称：", default="冒险者", length=20)

    $ player_name = player_name.strip()
    if player_name == "":
        $ player_name = "冒险者"

    ## ---- System Prompt 设定 ----
    ## 让玩家输入或确认 System Prompt
    call screen system_prompt_setup

    ## ---- 初始化对话历史 ----
    python:
        sp = persistent.system_prompt or ""
        if sp.strip():
            # 将 {player_name} 占位符替换为实际名字
            system_content = sp.replace("{player_name}", player_name)
        else:
            system_content = "你是一个 AI 助手。玩家的名字是" + player_name + "。请根据玩家的输入进行对话。"

        messages = [
            {"role": "system", "content": system_content}
        ]

    ## ---- 获取 AI 开场白 ----
    $ is_thinking = True

    python:
        messages.append({"role": "user", "content": "你好，游戏开始了，请开始吧。", "_auto": True})
        renpy.invoke_in_thread(run_llm_thread)

    jump chat_loop


## ---------------------------------------------------------------------------
## 主对话循环
## ---------------------------------------------------------------------------

label chat_loop:

    call screen chat_ui(messages, player_name)

    python:
        player_input = _return if _return else ""
        player_input = player_input.strip()

    if player_input == "":
        jump chat_loop

    $ messages.append({"role": "user", "content": player_input})

    $ is_thinking = True
    $ renpy.invoke_in_thread(run_llm_thread)

    jump chat_loop


## ---------------------------------------------------------------------------
## System Prompt 设定界面
## ---------------------------------------------------------------------------
## 游戏开始时让玩家输入 System Prompt（角色设定/世界观/规则等）。
## 内容保存到 persistent.system_prompt，可在设置中随时修改。

screen system_prompt_setup():
    modal True

    add "#1a1a2e"

    default sp_value = FieldInputValue(persistent, "system_prompt")

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1200
        ysize 700
        background "#16213e"
        xpadding 50
        ypadding 40

        vbox:
            spacing 20
            xalign 0.5

            text "设定 System Prompt" color "#e94560" size 32 bold True xalign 0.5

            text "在此输入 AI 的角色设定、世界观、规则等。留空则使用默认设定。" color "#aaaaaa" size 20 xalign 0.5

            text "多行内容请在外部编辑器编写后，使用 Ctrl+V 或下方「粘贴」按钮导入。" color "#888888" size 18 xalign 0.5

            text "提示：可用 {color=#e94560}{{player_name}}{/color} 作为玩家名占位符，运行时会自动替换。" color "#888888" size 18 xalign 0.5

            null height 5

            ## System Prompt 输入区
            ## Ren'Py 的 input 组件不支持回车换行，多行内容请通过粘贴导入
            frame:
                background "#0f3460"
                xsize 1100
                yminimum 350
                xpadding 20
                ypadding 15
                input:
                    value sp_value
                    color "#ffffff"
                    size 22
                    copypaste True

            null height 5

            ## 粘贴 + 确认按钮
            hbox:
                spacing 30
                xalign 0.5

                textbutton "粘贴":
                    text_color "#90caf9"
                    text_hover_color "#ffffff"
                    text_size 24
                    action Function(paste_to_persistent, "system_prompt")

                textbutton "确认并开始":
                    text_color "#ffffff"
                    text_hover_color "#e94560"
                    text_size 28
                    action Return()


## ---------------------------------------------------------------------------
## API 设置引导界面
## ---------------------------------------------------------------------------

screen preferences_api_setup():
    modal True

    add "#1a1a2e"

    default api_url_value = FieldInputValue(persistent, "api_url")
    default api_key_value = FieldInputValue(persistent, "api_key")

    frame:
        xalign 0.5
        yalign 0.5
        xsize 900
        ysize 600
        background "#16213e"
        xpadding 50
        ypadding 40

        vbox:
            spacing 25
            xalign 0.5

            text "API 配置" color "#e94560" size 36 bold True xalign 0.5

            null height 10

            ## API 地址
            vbox:
                spacing 5
                text "API 地址：" color "#aaaaaa" size 22
                hbox:
                    spacing 10
                    button:
                        background "#0f3460"
                        xsize 700
                        ysize 50
                        xpadding 15
                        ypadding 8
                        key_events True
                        action api_url_value.Toggle()
                        input:
                            value api_url_value
                            color "#ffffff"
                            size 22
                            yalign 0.5
                    textbutton "粘贴":
                        yalign 0.5
                        text_color "#90caf9"
                        text_hover_color "#ffffff"
                        text_size 20
                        action Function(paste_to_persistent, "api_url")

            ## API Key
            vbox:
                spacing 5
                text "API Key：" color "#aaaaaa" size 22
                hbox:
                    spacing 10
                    button:
                        background "#0f3460"
                        xsize 700
                        ysize 50
                        xpadding 15
                        ypadding 8
                        key_events True
                        action api_key_value.Toggle()
                        input:
                            value api_key_value
                            color "#ffffff"
                            size 22
                            yalign 0.5
                            mask "*"
                    textbutton "粘贴":
                        yalign 0.5
                        text_color "#90caf9"
                        text_hover_color "#ffffff"
                        text_size 20
                        action Function(paste_to_persistent, "api_key")

            ## 模型名称 — 点选切换
            vbox:
                spacing 5
                text "模型名称：" color "#aaaaaa" size 22
                hbox:
                    spacing 15
                    textbutton "deepseek-flash":
                        yalign 0.5
                        text_size 22
                        text_color ("#e94560" if persistent.api_model == "deepseek-flash" else "#888888")
                        text_hover_color "#ffffff"
                        action SetField(persistent, "api_model", "deepseek-flash")
                    textbutton "deepseek-v4-pro":
                        yalign 0.5
                        text_size 22
                        text_color ("#e94560" if persistent.api_model == "deepseek-v4-pro" else "#888888")
                        text_hover_color "#ffffff"
                        action SetField(persistent, "api_model", "deepseek-v4-pro")

            null height 10

            ## 确认按钮
            textbutton "确认并开始游戏":
                xalign 0.5
                text_color "#ffffff"
                text_hover_color "#e94560"
                text_size 28
                action Return()
