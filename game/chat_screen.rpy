## ============================================================================
## chat_screen.rpy — 聊天 UI 界面（SillyTavern 风格）
## ============================================================================
## 深色布局：顶栏 + 上下文状态条 + 居中聊天列 + 底部输入栏。
## 每条消息带头像、角色名与圆角气泡；操作按钮为紧凑胶囊按钮。
## ============================================================================

init offset = -1

## ---------------------------------------------------------------------------
## 样式定义
## ---------------------------------------------------------------------------

style chat_gm_text:
    color "#e6e6e6"
    size 21
    line_spacing 5

style chat_player_text:
    color "#dbe7f4"
    size 21
    line_spacing 5

style chat_thinking_text:
    color "#8a8a8a"
    size 18
    italic True

style chat_input:
    color "#ececec"
    size 20


## ---------------------------------------------------------------------------
## 聊天界面屏幕定义
## ---------------------------------------------------------------------------
## 对话历史直接读取 store.messages（不再通过 call screen 参数传入），
## 这样进入群聊 / 载入会话导致 store.messages 重新赋值时界面也能同步刷新。
## 每条记录为 {"role": "...", "content": "...", ...}

screen chat_ui():

    tag menu

    ## 读档恢复兜底：清理存档里残留的“生成中 / 整理中”过期状态（无后台线程时）
    $ recover_stale_chat_state()

    ## 派生显示变量
    $ _msgs = getattr(store, "messages", None) or []
    $ is_group = bool(getattr(store, "is_group_chat", False))
    $ group_members_list = list(getattr(store, "group_members", []) or []) if is_group else []
    $ gm_name = ((getattr(store, "group_name", "") or persistent.character_name or "AI") if is_group else (persistent.character_name or "AI"))
    $ player_display = player_name or "你"
    $ gm_initial = gm_name.strip()[:1] or "A"
    $ gm_title = (gm_name or "AI")[:28] + ("…" if len(gm_name or "") > 28 else "")
    $ player_initial = player_display.strip()[:1] or "你"
    $ model_label = persistent.api_model or "AI"
    $ usage_line = context_usage_compact(_msgs)
    $ busy = chat_busy()
    $ summarizing_now = bool(getattr(store, "is_summarizing", False))
    $ stopping_now = bool(getattr(store, "cancel_generation", False))
    $ session_title = get_current_session_title()[:24]
    $ top_bar_h = 56
    $ group_bar_h = 36 if is_group else 0
    $ chat_area_top = top_bar_h + 1 + group_bar_h
    $ input_bar_h = 104

    ## 群聊连续自动发言：后台回复线程只置待办标记，由主线程的低速 timer
    ## 启动下一位成员，避免从工作线程直接再次 invoke_in_thread。
    if is_group:
        timer 0.25 repeat True action Function(group_auto_tick)

    ## 屏幕变量：当前输入框内容
    default current_input = ""

    ## 自动滚动：有新消息 / 开始或结束生成 / 开始整理记忆时滚到底部；
    ## 流式输出期间仅当玩家本来就在底部时跟随，上翻历史时不再被每帧拉回底部。
    default _msg_count = 0
    default _prev_thinking = False
    default _prev_summarizing = False
    default _prev_tail_len = 0
    default _follow_tail = True
    default chat_adj = ui.adjustment()

    $ _tail_len = len((_msgs[-1].get("content") or "")) if _msgs else 0
    $ _stream_grew = bool(is_thinking and _tail_len != _prev_tail_len)
    $ _near_bottom = (chat_adj.range <= 0) or ((chat_adj.value + (chat_adj.page or 0)) >= (chat_adj.range - 8))
    if len(_msgs) != _msg_count or (_prev_thinking and not is_thinking and _near_bottom) or (summarizing_now and not _prev_summarizing):
        $ _msg_count = len(_msgs)
        $ chat_adj.value = float('inf')
        $ _follow_tail = True
    elif _stream_grew and _near_bottom:
        $ chat_adj.value = float('inf')
        $ _follow_tail = True
    elif _stream_grew:
        $ _follow_tail = False
    $ _prev_tail_len = _tail_len if is_thinking else 0
    $ _prev_thinking = is_thinking
    $ _prev_summarizing = summarizing_now

    add "#18191b"

    ## --- 顶栏：角色与会话信息 + 轻量文字导航（SillyTavern 风格薄顶栏） ---
    frame:
        xfill True
        ysize top_bar_h
        background "#1f2023"
        xpadding 22
        ypadding 6

        fixed:
            xfill True
            yfill True

            hbox:
                xalign 0.0
                yalign 0.5
                spacing 10

                fixed:
                    xysize (44, 44)
                    if is_group:
                        add "ui/avatar_ai.png"
                        text escape_ui_text(gm_initial) style "st_avatar_text" xalign 0.5 yalign 0.5 substitute False
                    else:
                        $ _top_av = get_character_avatar_displayable(None, 44)
                        if _top_av is not None:
                            add _top_av
                        else:
                            add "ui/avatar_ai.png"
                            text escape_ui_text(gm_initial) style "st_avatar_text" xalign 0.5 yalign 0.5 substitute False

                vbox:
                    yalign 0.5
                    spacing 1

                    hbox:
                        spacing 8
                        text escape_ui_text(gm_title) color "#f2f2f2" size 20 bold True substitute False
                        frame:
                            background Frame("ui/rounded_chip.png", 8, 8)
                            xpadding 8
                            ypadding 1
                            yalign 0.5
                            text escape_ui_text(str(model_label)) color "#8fd694" size 11 substitute False

                    text escape_ui_text("会话：" + session_title) color "#7a7a7a" size 12 substitute False

            hbox:
                xalign 1.0
                yalign 0.5
                spacing 0

                textbutton "世界书":
                    style "st_ghost_button"
                    text_style "st_ghost_button_text"
                    yalign 0.5
                    sensitive (not busy)
                    action Show("world_info_manager")

                textbutton "记忆":
                    style "st_ghost_button"
                    text_style "st_ghost_button_text"
                    yalign 0.5
                    sensitive (not busy)
                    action Show("memory_summary_panel")

                textbutton "群聊":
                    style "st_ghost_button"
                    text_style "st_ghost_button_text"
                    yalign 0.5
                    sensitive (not busy)
                    action Show("group_manager")

                textbutton "会话":
                    style "st_ghost_button"
                    text_style "st_ghost_button_text"
                    yalign 0.5
                    sensitive (not busy)
                    action Show("session_manager")

                textbutton "设置":
                    style "st_ghost_button"
                    text_style "st_ghost_button_text"
                    yalign 0.5
                    sensitive (not busy)
                    action ShowMenu("preferences")

                ## 返回标题菜单：默认 Esc / 右键菜单已关闭（见 options.rpy），这里提供入口。
                ## 生成 / 整理记忆期间禁用，避免后台线程继续写已被 full_restart 重置的 store。
                textbutton "标题":
                    style "st_ghost_button"
                    text_style "st_ghost_button_text"
                    yalign 0.5
                    sensitive (not busy)
                    action MainMenu(confirm=True, save=False)

    ## 顶栏底部分隔线
    frame:
        background "#2b2c2f"
        area (0, top_bar_h, config.screen_width, 1)

    ## --- 群聊成员条（仅群聊时显示） ---
    if is_group:
        frame:
            background "#1a1b1d"
            area (0, top_bar_h + 1, config.screen_width, group_bar_h)
            xpadding 0
            ypadding 0

            hbox:
                xsize 1120
                xalign 0.5
                yalign 0.5
                spacing 2

                text "成员" color "#6a6a6a" size 12 yalign 0.5

                for m in group_members_list:
                    $ _mn = m.get("name") or "未命名"
                    $ _chip = _mn[:8] + ("…" if len(_mn) > 8 else "") + ("（静音）" if m.get("muted") else "")
                    textbutton escape_ui_text(_chip) substitute False:
                        style "st_ghost_button"
                        text_style "st_ghost_button_text"
                        text_size 14
                        yalign 0.5
                        sensitive (not busy and not m.get("muted"))
                        action Function(group_speak_as, m.get("card") or "", m.get("name") or "")

                textbutton "管理":
                    style "st_ghost_button"
                    text_style "st_ghost_button_text"
                    text_size 14
                    yalign 0.5
                    sensitive (not busy)
                    action Show("group_manager")

    frame:
        background "#18191b"
        xpadding 0
        ypadding 16
        area (0, chat_area_top, config.screen_width, config.screen_height - chat_area_top - input_bar_h)

        viewport:
            yadjustment chat_adj
            mousewheel True
            draggable True
            scrollbars "vertical"
            xfill True
            yfill True

            vbox:
                xfill True
                spacing 16

                for msg_index, msg in enumerate(_msgs):

                    if msg["role"] == "system" or msg.get("_auto", False):
                        pass

                    elif msg["role"] == "assistant":
                        $ msg_speaker = ((msg.get("speaker") or gm_name) if is_group else gm_name)
                        $ msg_is_error = is_error_assistant_msg(msg)
                        hbox:
                            xsize 1120
                            xalign 0.5
                            spacing 12

                            if is_group:
                                use chat_group_avatar(msg.get("speaker_card") or "", msg_speaker)
                            else:
                                use chat_ai_avatar

                            vbox:
                                xsize 1064
                                spacing 3

                                hbox:
                                    spacing 6
                                    text escape_ui_text(msg_speaker) color ("#d98a8a" if msg_is_error else "#8fd694") size 16 bold True substitute False
                                    if msg_index < len(_msgs) - 1 and not busy and not msg_is_error:
                                        textbutton "分支":
                                            style "st_link_button"
                                            text_style "st_link_button_text"
                                            text_size 12
                                            yalign 0.5
                                            action [Function(branch_from_message, msg_index), Return("__session_loaded__")]

                                frame:
                                    style "st_ai_bubble"
                                    xfill True
                                    if msg_is_error:
                                        text escape_ui_text(msg["content"] or "") style "chat_gm_text" color "#d9a0a0" substitute False
                                    else:
                                        text escape_ui_text(msg["content"] or "") style "chat_gm_text" substitute False

                                if msg_index == len(_msgs) - 1 and not busy:
                                    hbox:
                                        xalign 1.0
                                        spacing 0
                                        if not msg_is_error and message_swipe_count(msg) > 1:
                                            textbutton "<":
                                                style "st_link_button"
                                                text_style "st_link_button_text"
                                                action Function(swipe_last_message, -1)
                                            text ("%d/%d" % (message_swipe_index(msg) + 1, message_swipe_count(msg))) color "#8a8a8a" size 13 xminimum 34 text_align 0.5 yalign 0.5
                                            textbutton ">":
                                                style "st_link_button"
                                                text_style "st_link_button_text"
                                                action Function(swipe_last_message, 1)
                                        textbutton "重新生成":
                                            style "st_link_button"
                                            text_style "st_link_button_text"
                                            action Function(regenerate_last_response)
                                        if not msg_is_error:
                                            textbutton "继续":
                                                style "st_link_button"
                                                text_style "st_link_button_text"
                                                action Function(continue_last_response)
                                            textbutton "编辑":
                                                style "st_link_button"
                                                text_style "st_link_button_text"
                                                action Show("message_editor", initial_text=(msg["content"] or ""), is_user=False)
                                        textbutton "删除":
                                            style "st_link_danger_button"
                                            text_style "st_link_danger_button_text"
                                            action Function(delete_last_message)
                                        if not msg_is_error:
                                            textbutton "分支":
                                                style "st_link_button"
                                                text_style "st_link_button_text"
                                                action [Function(branch_from_message, msg_index), Return("__session_loaded__")]

                    elif msg["role"] == "user":
                        hbox:
                            xsize 1120
                            xalign 0.5
                            spacing 12

                            fixed:
                                xysize (44, 44)
                                add "ui/avatar_user.png"
                                text escape_ui_text(player_initial) style "st_avatar_text" xalign 0.5 yalign 0.5 substitute False

                            vbox:
                                xsize 1064
                                spacing 3

                                text escape_ui_text(player_display) color "#8fb4e0" size 16 bold True substitute False

                                frame:
                                    style "st_user_bubble"
                                    xfill True
                                    text escape_ui_text(msg["content"] or "") style "chat_player_text" substitute False

                                if msg_index == len(_msgs) - 1 and not busy:
                                    hbox:
                                        xalign 1.0
                                        spacing 0
                                        textbutton "编辑":
                                            style "st_link_button"
                                            text_style "st_link_button_text"
                                            action Show("message_editor", initial_text=(msg["content"] or ""), is_user=True)
                                        textbutton "删除":
                                            style "st_link_danger_button"
                                            text_style "st_link_danger_button_text"
                                            action Function(delete_last_message)

                ## 正在整理长期记忆
                if summarizing_now:
                    hbox:
                        xsize 1120
                        xalign 0.5
                        spacing 12
                        use chat_ai_avatar
                        vbox:
                            xsize 1064
                            spacing 3
                            text "长期记忆" color "#8fd694" size 16 bold True
                            frame:
                                style "st_ai_bubble"
                                xfill True
                                text "正在整理早期对话，请稍候..." style "chat_thinking_text" at thinking_blink

                ## AI 正在思考且未开始流式输出
                if is_thinking and not is_streaming and not summarizing_now:
                    $ _pending_spk = (getattr(store, "generating_speaker", None) or {}) if is_group else {}
                    $ thinking_name = (_pending_spk.get("name") if is_group else "") or gm_name
                    $ thinking_card = (_pending_spk.get("card") or "") if is_group else ""
                    hbox:
                        xsize 1120
                        xalign 0.5
                        spacing 12
                        if is_group:
                            use chat_group_avatar(thinking_card, thinking_name)
                        else:
                            use chat_ai_avatar
                        vbox:
                            xsize 1064
                            spacing 3
                            text escape_ui_text(thinking_name) color "#8fd694" size 16 bold True substitute False
                            frame:
                                style "st_ai_bubble"
                                xfill True
                                text escape_ui_text(thinking_name + " 正在思考中...") style "chat_thinking_text" at thinking_blink substitute False

    frame:
        background "#2b2c2f"
        area (0, config.screen_height - input_bar_h, config.screen_width, 1)

    ## --- 底部输入栏 ---
    frame:
        background "#1c1d1f"
        xfill True
        ysize input_bar_h
        yalign 1.0
        xpadding 0
        ypadding 0

        vbox:
            xsize 1120
            xalign 0.5
            yalign 0.5
            spacing 6

            fixed:
                xfill True
                ysize 20

                hbox:
                    xalign 0.0
                    yalign 0.5
                    if summarizing_now:
                        text "正在整理长期记忆…" color "#8fd694" size 13
                    elif is_thinking:
                        if stopping_now:
                            text "正在停止生成…" color "#e5c07b" size 13
                        else:
                            text (("群成员" if is_group else "GM") + " 正在生成回复…") color "#8fd694" size 13
                    else:
                        text "就绪 · Enter 发送" color "#666666" size 13

                text escape_ui_text(usage_line) color "#5f5f5f" size 12 xalign 1.0 yalign 0.5 substitute False

            hbox:
                xfill True
                spacing 10

                frame:
                    background Frame("ui/rounded_input.png", 16, 16)
                    xsize 1018
                    ysize 52
                    xpadding 16
                    ypadding 8

                    fixed:
                        xysize (986, 36)
                        if current_input == "":
                            text "输入行动或对话…" color "#666666" size 18 yalign 0.5
                        input:
                            id "chat_input"
                            style "chat_input"
                            xsize 986
                            value ScreenVariableInputValue("current_input")
                            yalign 0.5
                            copypaste True

                if is_thinking and not summarizing_now:
                    textbutton "停止":
                        style "st_stop_button"
                        text_style "st_stop_button_text"
                        text_size 19
                        xsize 92
                        ysize 52
                        yalign 0.5
                        sensitive (not stopping_now)
                        action Function(stop_generation)
                else:
                    textbutton "发送":
                        style "st_send_button"
                        text_style "st_send_button_text"
                        text_size 19
                        xsize 92
                        ysize 52
                        yalign 0.5
                        sensitive (len(current_input.strip()) > 0 and not busy)
                        action Return(current_input)

    if len(current_input.strip()) > 0 and not busy:
        key "input_enter" action Return(current_input)


## ---------------------------------------------------------------------------
## AI 头像：有角色卡 PNG 头像时显示头像，否则回退默认占位图 + 角色名首字
## ---------------------------------------------------------------------------

screen chat_ai_avatar():
    fixed:
        xysize (44, 44)
        $ _av = get_character_avatar_displayable(None, 44)
        if _av is not None:
            add _av
        else:
            add "ui/avatar_ai.png"
            $ _gm = persistent.character_name or "AI"
            text escape_ui_text((_gm or "").strip()[:1] or "A") style "st_avatar_text" xalign 0.5 yalign 0.5 substitute False


screen chat_group_avatar(card, name):
    fixed:
        xysize (44, 44)
        $ _gav = get_character_avatar_displayable(card, 44) if card else None
        if _gav is not None:
            add _gav
        else:
            add "ui/avatar_ai.png"
            text escape_ui_text(((name or "A").strip()[:1]) or "A") style "st_avatar_text" xalign 0.5 yalign 0.5 substitute False


## ---------------------------------------------------------------------------
## 动画变换 — "思考中" 文字闪烁效果
## ---------------------------------------------------------------------------

transform thinking_blink:
    alpha 1.0
    block:
        linear 0.8 alpha 0.35
        linear 0.8 alpha 1.0
        repeat
