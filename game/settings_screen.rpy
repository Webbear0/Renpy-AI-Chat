## ============================================================================
## settings_screen.rpy — 精简版设置界面（SillyTavern 风格）
## ============================================================================
## 仅保留与 AI 聊天相关的设置：API 连接 / 生成参数 / 提示词 / 显示模式。
## 由聊天顶栏「设置」与标题菜单「设置」通过 ShowMenu("preferences") 打开。
## ============================================================================

style pref_card is frame:
    background Frame("ui/rounded_panel.png", 16, 16)
    xfill True
    xpadding 26
    ypadding 20

style pref_label is text:
    color "#8a8a8a"
    size 16
    yalign 0.5

style pref_field is button:
    background "#24262a"
    hover_background "#2a2c30"
    xminimum 0
    yminimum 0
    xpadding 12
    ypadding 5
    ysize 40

style pref_input is input:
    color "#f0f0f0"
    size 17
    yalign 0.5
    adjust_spacing False

screen preferences():

    tag menu

    default pref_url_value = FieldInputValue(persistent, "api_url")
    default pref_key_value = FieldInputValue(persistent, "api_key")

    add "#131415"
    key "game_menu" action Return()

    ## --- 顶栏 ---
    frame:
        xfill True
        ysize 56
        background "#1c1d1f"
        xpadding 24
        ypadding 0

        fixed:
            xfill True
            yfill True

            hbox:
                xalign 0.0
                yalign 0.5
                spacing 10
                text "设置" color "#f0f0f0" size 21 bold True
                text "API 与提示词" color "#6f6f6f" size 13 yalign 0.75

            textbutton "返回":
                style "st_ghost_button"
                text_style "st_ghost_button_text"
                xalign 1.0
                yalign 0.5
                action Return()

    frame:
        background "#2b2c2f"
        area (0, 56, config.screen_width, 1)

    viewport:
        xalign 0.5
        ypos 74
        xsize 1000
        ysize config.screen_height - 104
        mousewheel True
        draggable True
        scrollbars "vertical"

        vbox:
            xsize 958
            spacing 14

            ## --- API 连接 ---
            frame:
                style "pref_card"
                vbox:
                    spacing 10
                    xfill True
                    text "API 连接" color "#8fd694" size 18 bold True

                    hbox:
                        spacing 12
                        text "API 地址" style "pref_label" xsize 96
                        button:
                            style "pref_field"
                            xsize 700
                            key_events True
                            action pref_url_value.Enable()
                            input:
                                value pref_url_value
                                style "pref_input"
                                xsize 674
                        textbutton "粘贴":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            yalign 0.5
                            action Function(paste_to_persistent, "api_url")

                    hbox:
                        spacing 12
                        text "API Key" style "pref_label" xsize 96
                        button:
                            style "pref_field"
                            xsize 700
                            key_events True
                            action pref_key_value.Enable()
                            input:
                                value pref_key_value
                                style "pref_input"
                                xsize 674
                                mask "*"
                        textbutton "粘贴":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            yalign 0.5
                            action Function(paste_to_persistent, "api_key")

                    hbox:
                        spacing 12
                        text "模型" style "pref_label" xsize 96
                        textbutton "deepseek-flash":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            text_size 15
                            text_color ("#8fd694" if persistent.api_model == "deepseek-flash" else "#808080")
                            text_hover_color "#ffffff"
                            yalign 0.5
                            action SetField(persistent, "api_model", "deepseek-flash")
                        textbutton "deepseek-v4-pro":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            text_size 15
                            text_color ("#8fd694" if persistent.api_model == "deepseek-v4-pro" else "#808080")
                            text_hover_color "#ffffff"
                            yalign 0.5
                            action SetField(persistent, "api_model", "deepseek-v4-pro")

                    hbox:
                        spacing 12
                        text "生成参数" style "pref_label" xsize 96 yalign 0.0
                        vbox:
                            spacing 4
                            xsize 720
                            text summarize_generation_params() color "#9c9c9c" size 13
                            textbutton "调整生成参数":
                                style "st_link_button"
                                text_style "st_link_button_text"
                                text_color "#8fd694"
                                text_hover_color "#ffffff"
                                xalign 0.0
                                action Show("generation_params_panel")

            ## --- 提示词 ---
            frame:
                style "pref_card"
                vbox:
                    spacing 10
                    xfill True
                    text "提示词" color "#8fd694" size 18 bold True

                    hbox:
                        spacing 14
                        text ("System Prompt · " + str(len((persistent.system_prompt or "").strip())) + " 字") color "#9a9a9a" size 15
                        if (persistent.prompt_source or "").strip():
                            text escape_ui_text("来源：" + persistent.prompt_source) color "#7f7f7f" size 14 yalign 0.5 substitute False
                        else:
                            text "来源：未选择" color "#6f6f6f" size 14 yalign 0.5

                    frame:
                        background "#24262a"
                        xfill True
                        ysize 112
                        xpadding 12
                        ypadding 8
                        viewport:
                            mousewheel True
                            draggable True
                            scrollbars "vertical"
                            xfill True
                            ysize 96
                            vbox:
                                xsize 900
                                if (persistent.system_prompt or "").strip():
                                    text escape_ui_text(persistent.system_prompt or "") color "#cccccc" size 15 line_spacing 3 substitute False
                                else:
                                    text "（尚未提供提示词。可以导入 .md、选用提示词库 / 角色卡，或点击下方「编辑」。）" color "#777777" size 15

                    hbox:
                        box_wrap True
                        spacing 4
                        textbutton "导入 .md":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            action Function(import_prompt_from_markdown)
                        textbutton "提示词库":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            action Show("prompt_library")
                        textbutton "角色卡":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            action Show("character_card_library")
                        textbutton "人设":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            action Show("persona_manager")
                        textbutton "编辑":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            action Show("prompt_editor")
                        textbutton "粘贴":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            action Function(paste_to_persistent, "system_prompt")
                        textbutton "清空":
                            style "st_link_danger_button"
                            text_style "st_link_danger_button_text"
                            action Function(clear_system_prompt)
                        textbutton "提示词组装器":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            action Show("prompt_assembler")
                        textbutton "宏系统":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            action Show("macro_system_panel")
                    hbox:
                        spacing 16
                        textbutton "应用到当前游戏":
                            style "st_link_button"
                            text_style "st_link_button_text"
                            text_color "#8fd694"
                            text_hover_color "#ffffff"
                            action Function(apply_system_prompt)
                        text ("组装器：" + ("已启用" if prompt_assembler_is_active() else "未启用")) size 13 color ("#8fd694" if prompt_assembler_is_active() else "#6f6f6f") yalign 0.5

            ## --- 显示模式 ---
            frame:
                style "pref_card"
                hbox:
                    spacing 12
                    text "显示模式" style "pref_label" xsize 96
                    textbutton "窗口":
                        style "st_link_button"
                        text_style "st_link_button_text"
                        text_size 15
                        text_color ("#8fd694" if not preferences.fullscreen else "#808080")
                        text_hover_color "#ffffff"
                        yalign 0.5
                        action Preference("display", "window")
                    textbutton "全屏":
                        style "st_link_button"
                        text_style "st_link_button_text"
                        text_size 15
                        text_color ("#8fd694" if preferences.fullscreen else "#808080")
                        text_hover_color "#ffffff"
                        yalign 0.5
                        action Preference("display", "fullscreen")

            null height 6
