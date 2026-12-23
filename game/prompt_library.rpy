## ============================================================================
## prompt_library.rpy — 提示词库与参数预设界面
## ============================================================================

screen prompt_library():
    modal True
    zorder 180

    add "#161616"

    default new_preset_name = ""
    default new_preset_value = ScreenVariableInputValue("new_preset_name")

    ## 打开时把键盘焦点切到预设名输入框，避免按键落到背后的输入框。
    on "show" action new_preset_value.Enable()

    $ entries = get_prompt_library_entries()
    $ param_presets = get_parameter_presets()

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1240
        background "#1e1e1e"
        xpadding 28
        ypadding 22

        vbox:
            spacing 8
            xfill True

            text "提示词库与预设" color "#4caf50" size 36 bold True

            text "导入过的 .md 提示词会自动存入本机提示词库，可在这里预览、切换和删除。" color "#aaaaaa" size 18

            hbox:
                spacing 18
                xfill True

                ## ---- 左：提示词库 ----
                vbox:
                    xsize 716
                    spacing 8

                    fixed:
                        xfill True
                        ysize 40
                        text ("提示词库 / " + str(len(entries)) + " 份") color "#bdbdbd" size 20 bold True xalign 0.0 yalign 0.5
                        textbutton "导入 .md 到库":
                            text_size 19
                            text_color "#bdbdbd"
                            text_hover_color "#ffffff"
                            xalign 1.0
                            yalign 0.5
                            action Function(import_prompt_from_markdown)

                    frame:
                        background "#2a2a2a"
                        xsize 716
                        ysize 480
                        xpadding 12
                        ypadding 10

                        viewport:
                            mousewheel True
                            draggable True
                            scrollbars "vertical"
                            xfill True
                            ysize 456

                            vbox:
                                spacing 10
                                xfill True

                                if not entries:
                                    text "提示词库为空。\n\n点击上方「导入 .md 到库」添加第一份提示词；\n软件不内置任何提示词或预设内容。" color "#8a8a8a" size 20 line_spacing 6
                                else:
                                    for entry in entries:
                                        frame:
                                            background "#242424"
                                            xfill True
                                            xpadding 14
                                            ypadding 10

                                            hbox:
                                                spacing 12
                                                vbox:
                                                    xsize 500
                                                    spacing 3
                                                    hbox:
                                                        spacing 10
                                                        text escape_ui_text(entry["filename"]) color "#ffffff" size 19 bold True substitute False
                                                        if entry["is_active"]:
                                                            text "当前使用" color "#bdbdbd" size 14 yalign 0.5
                                                    text escape_ui_text(str(entry["chars"]) + " 字 / " + entry["preview"]) color "#b5b5b5" size 14 substitute False

                                                vbox:
                                                    yalign 0.5
                                                    hbox:
                                                        spacing 14
                                                        textbutton "使用":
                                                            text_size 18
                                                            text_color "#bdbdbd"
                                                            text_hover_color "#ffffff"
                                                            action Function(use_prompt_from_library, entry["filename"])
                                                        textbutton "删除":
                                                            text_size 18
                                                            text_color "#e57373"
                                                            text_hover_color "#ffffff"
                                                            action Function(delete_prompt_from_library, entry["filename"])

                ## ---- 右：参数预设（只保存玩家自己的预设，不内置） ----
                vbox:
                    xsize 450
                    spacing 8

                    fixed:
                        xfill True
                        ysize 40
                        text "预设" color "#bdbdbd" size 20 bold True xalign 0.0 yalign 0.5
                        text "参数预设" color "#888888" size 15 xalign 1.0 yalign 0.5

                    frame:
                        background "#2a2a2a"
                        xsize 450
                        ysize 480
                        xpadding 14
                        ypadding 12

                        vbox:
                            spacing 8
                            xfill True

                            text ("当前参数：" + summarize_generation_params()) color "#b5b5b5" size 14

                            hbox:
                                spacing 10
                                frame:
                                    background "#242424"
                                    xsize 235
                                    ysize 38
                                    xpadding 10
                                    ypadding 4
                                    button:
                                        style "st_input_focus_button"
                                        xfill True
                                        ysize 30
                                        xpadding 0
                                        ypadding 0
                                        key_events True
                                        action new_preset_value.Enable()
                                        fixed:
                                            xfill True
                                            yfill True
                                            if new_preset_name == "":
                                                text "输入预设名称…" color "#6f6f6f" size 16 yalign 0.5 substitute False
                                            input:
                                                value new_preset_value
                                                xsize 212
                                                color "#ffffff"
                                                size 16
                                                yalign 0.5
                                                copypaste True
                                textbutton "保存当前参数":
                                    text_size 17
                                    text_color "#bdbdbd"
                                    text_hover_color "#ffffff"
                                    yalign 0.5
                                    action Function(save_parameter_preset, new_preset_name)

                            hbox:
                                spacing 16
                                textbutton "打开生成参数":
                                    text_size 17
                                    text_color "#bdbdbd"
                                    text_hover_color "#ffffff"
                                    action Show("generation_params_panel")
                                text "不内置预设，只保存自己的参数组合。" color "#888888" size 13 yalign 0.5

                            viewport:
                                mousewheel True
                                draggable True
                                scrollbars "vertical"
                                xfill True
                                ## 上方参数摘要最多会占 3–4 行，必须给它和输入行留出
                                ## 高度；原来的 326 会把滚动条挤出 480px 的右侧面板。
                                ysize 282

                                vbox:
                                    spacing 8
                                    xfill True

                                    if not param_presets:
                                        text "暂无参数预设。\n\n在上方输入名称后点「保存当前参数」，即可把当前 temperature、top_p、最大回复、历史窗口、超时保存为一套预设。" color "#8a8a8a" size 15 line_spacing 5
                                    else:
                                        for preset in param_presets:
                                            frame:
                                                background "#242424"
                                                xfill True
                                                xpadding 10
                                                ypadding 8

                                                vbox:
                                                    spacing 3
                                                    text escape_ui_text(preset["name"]) color "#ffffff" size 17 bold True substitute False
                                                    text summarize_generation_params(preset["params"]) color "#b5b5b5" size 13
                                                    hbox:
                                                        spacing 14
                                                        textbutton "使用":
                                                            text_size 16
                                                            text_color "#bdbdbd"
                                                            text_hover_color "#ffffff"
                                                            action Function(apply_parameter_preset, preset["id"])
                                                        textbutton "删除":
                                                            text_size 16
                                                            text_color "#e57373"
                                                            text_hover_color "#ffffff"
                                                            action Function(delete_parameter_preset, preset["id"])

            fixed:
                xfill True
                ysize 40
                text "提示词库位于本机用户数据目录；参数预设只保存玩家自己的参数组合。" color "#888888" size 14 xalign 0.0 yalign 0.5
                textbutton "关闭":
                    text_size 22
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    xalign 1.0
                    yalign 0.5
                    action Hide("prompt_library")
