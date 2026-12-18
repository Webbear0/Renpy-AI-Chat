## ============================================================================
## chat_screen.rpy — 聊天 UI 界面
## ============================================================================
## 本文件定义游戏核心的聊天交互界面 (chat_ui)。
## 包含：对话历史滚动区 + 底部输入区 + 发送按钮
## ============================================================================

## ---------------------------------------------------------------------------
## 初始化 — 定义聊天界面用到的样式
## ---------------------------------------------------------------------------

init offset = -1

## ---------------------------------------------------------------------------
## 样式定义
## ---------------------------------------------------------------------------

## 聊天消息容器样式（每条消息的外框）
style chat_msg_frame is empty:
    xfill True
    yminimum 10
    xpadding 20
    ypadding 8

## AI（GM）消息文本样式
style chat_gm_text:
    color "#e0e0e0"
    size 26
    line_spacing 6

## 玩家消息文本样式
style chat_player_text:
    color "#90caf9"
    size 26
    line_spacing 6

## 角色名称标签样式 — AI
style chat_gm_name:
    color "#ffab40"
    size 22
    bold True

## 角色名称标签样式 — 玩家
style chat_player_name:
    color "#64b5f6"
    size 22
    bold True

## "思考中" 提示文本样式
style chat_thinking_text:
    color "#aaaaaa"
    size 24
    italic True

## 输入框样式
style chat_input:
    color "#ffffff"
    size 26

## 发送按钮样式
style chat_send_button is button:
    xminimum 120
    yminimum 50
    background Frame("gui/frame.png", gui.frame_borders, tile=gui.frame_tile)

style chat_send_button_text is button_text:
    color "#ffffff"
    hover_color "#e94560"
    size 28
    xalign 0.5
    yalign 0.5

## 系统提示文本样式
style chat_system_text:
    color "#ff5252"
    size 24


## ---------------------------------------------------------------------------
## 聊天界面屏幕定义
## ---------------------------------------------------------------------------
## chat_ui 是整个游戏的核心交互界面。
##
## 参数：
##   messages — 对话历史列表，每条记录为 {"role": "...", "content": "..."}
##   player_name — 玩家名字，用于显示

screen chat_ui(messages, player_name):

    tag menu

    ## 屏幕变量：当前输入框内容
    default current_input = ""

    ## 跟踪消息数量，有新消息时自动滚动到底部
    default _msg_count = 0
    default chat_adj = ui.adjustment()

    ## 检测消息数量变化或流式输出时，保持滚动在底部
    if len(messages) != _msg_count or is_streaming:
        $ _msg_count = len(messages)
        $ chat_adj.value = float('inf')

    ## --- 整体布局 ---
    add "#1a1a2e"

    ## 顶部标题栏
    frame:
        xfill True
        ysize 60
        yalign 0.0
        background "#16213e"
        xpadding 30
        ypadding 10

        hbox:
            xfill True
            yalign 0.5

            text "AI 文字冒险" color "#e94560" size 30 bold True yalign 0.5

            ## 右侧设置按钮
            textbutton "设置":
                yalign 0.5
                text_color "#aaaaaa"
                text_hover_color "#ffffff"
                text_size 24
                sensitive (not is_thinking)
                action ShowMenu("preferences")

    ## --- 对话历史区域 ---
    frame:
        background "#1a1a2e"
        xpadding 30
        ypadding 15
        area (0, 60, config.screen_width, config.screen_height - 180)

        viewport:
            yadjustment chat_adj
            mousewheel True
            draggable True
            scrollbars "vertical"
            yinitial 1.0

            vbox:
                spacing 12
                xfill True

                for msg in messages:

                    if msg["role"] == "system" or msg.get("_auto", False):
                        pass

                    elif msg["role"] == "assistant":
                        frame:
                            style "chat_msg_frame"
                            background "#1a1a3e"
                            xpadding 20
                            ypadding 12

                            vbox:
                                spacing 4
                                text "AI" style "chat_gm_name"
                                text (msg["content"] or "") style "chat_gm_text" substitute False

                    elif msg["role"] == "user":
                        frame:
                            style "chat_msg_frame"
                            background "#162447"
                            xpadding 20
                            ypadding 12

                            vbox:
                                spacing 4
                                text "[player_name]" style "chat_player_name"
                                text (msg["content"] or "") style "chat_player_text" substitute False

                ## 如果 AI 正在思考且未开始流式输出文字，则显示提示
                if is_thinking and not is_streaming:
                    frame:
                        style "chat_msg_frame"
                        background "#1a1a3e"
                        xpadding 20
                        ypadding 12

                        vbox:
                            spacing 4
                            text "AI" style "chat_gm_name"
                            text "AI 正在思考中..." style "chat_thinking_text" at thinking_blink

    ## --- 底部输入区 ---
    frame:
        background "#16213e"
        xfill True
        ysize 120
        yalign 1.0
        xpadding 30
        ypadding 15

        hbox:
            spacing 20
            yalign 0.5

            frame:
                background "#0f3460"
                xsize (config.screen_width - 250)
                ysize 70
                xpadding 20
                ypadding 10

                input:
                    id "chat_input"
                    style "chat_input"
                    value ScreenVariableInputValue("current_input")
                    yalign 0.5
                    copypaste True

            textbutton "发送":
                style "chat_send_button"
                text_style "chat_send_button_text"
                yalign 0.5
                sensitive (len(current_input.strip()) > 0 and not is_thinking)
                action Return(current_input)

    ## 绑定 Enter 键为发送操作
    if len(current_input.strip()) > 0 and not is_thinking:
        key "input_enter" action Return(current_input)


## ---------------------------------------------------------------------------
## 动画变换 — "思考中" 文字闪烁效果
## ---------------------------------------------------------------------------
transform thinking_blink:
    alpha 1.0
    block:
        linear 0.8 alpha 0.3
        linear 0.8 alpha 1.0
        repeat
