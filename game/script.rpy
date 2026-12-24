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

# 当前会话“已提交”的提示词 / 人设快照。设置页里编辑的是 persistent 草稿，
# 只有点「应用到当前游戏」（或切换人设）才会更新这些会话内快照。
default active_system_prompt = ""
default active_prompt_source = ""
default active_persona_description = ""

# AI 是否正在思考（用于界面显示状态）
default is_thinking = False

# AI 是否正在流式输出数据（用于控制界面展现模式）
default is_streaming = False

# 重新生成时暂存被移出的旧 AI 回复（成功后作为上一个候选保留）
default pending_swipe = None

# 「停止」按钮置 True；后台线程在下一个分片 / SSE 事件处退出生成并复位
default cancel_generation = False

# 上一次流式请求由 API 返回的真实 token 用量（仅用于顶栏展示，按会话 id 匹配）
default last_prompt_tokens = 0
default last_completion_tokens = 0
default last_usage_session = ""

# 玩家自定义的 System Prompt（存入 persistent 以便跨存档共享和在设置中编辑）
default persistent.system_prompt = ""


## ---------------------------------------------------------------------------
## 游戏入口
## ---------------------------------------------------------------------------

label start:

    ## ---- 场景初始化 ----
    scene expression "#181818"

    ## ---- 清理上一局残留的运行态 ----
    ## 从主菜单重新「开始游戏」时，store 里可能还保留着上一局的群聊状态
    ## （is_group_chat / group_members 等）或正在运行的生成线程：
    ##   - 上一局是群聊时，不清理会让本局被当成群聊处理；
    ##   - 上一局还在生成就退回主菜单时，旧线程必须作废，不能继续写本局的 messages。
    $ cancel_all_generation()
    python:
        is_group_chat = False
        group_id = ""
        group_name = ""
        group_desc = ""
        group_mode = "round_robin"
        group_members = []
        group_turn_index = 0
        generating_speaker = None
        group_auto_reply = False
        group_auto_limit = 3
        group_auto_remaining = 0
        group_auto_pending = False
        pending_swipe = None
        is_thinking = False
        is_streaming = False
        cancel_generation = False
        is_summarizing = False
        last_prompt_tokens = 0
        last_completion_tokens = 0
        last_usage_session = ""

    ## ---- 检查 API Key 配置 ----
    if not persistent.api_key or persistent.api_key.strip() == "":
        "欢迎来到 AI 文字冒险！"
        "检测到你尚未配置 API Key。"
        "请先在「设置」中填写你的 API Key，然后重新开始游戏。"

        call screen preferences_api_setup

        if not persistent.api_key or persistent.api_key.strip() == "":
            "API Key 仍未配置，游戏无法继续。"
            return

    ## ---- 选择或手动输入人设 ----
    ## 进入人设选择界面：可点选已有人设，或手动输入角色名与玩家设定
    python:
        player_name = ""
    call screen start_persona_setup
    $ player_name = (player_name or "").strip()
    if player_name == "":
        jump start

    ## ---- System Prompt 设定 ----
    ## 软件不内置提示词：必须导入 .md、使用提示词库 / 角色卡或手动填写后才能开始
    call system_prompt_entry
    python:
        ## 兼容旧版本遗留的“提示词来源已不是角色卡，但角色名仍停在旧卡”的
        ## 草稿状态：开新局时统一回到普通 AI 身份。
        if not (persistent.prompt_source or "").startswith("角色卡："):
            reset_character_identity()
        active_system_prompt = persistent.system_prompt or ""
        active_prompt_source = persistent.prompt_source or ""
        try:
            active_persona_description = (get_active_persona().get("description") or "").strip()
        except Exception:
            active_persona_description = ""
    if _return == "__group__":
        jump chat_loop
    $ sync_current_prompt_to_library()

    ## ---- 初始化对话历史 ----
    python:
        # compose_system_content 会替换占位符并追加已提交 Persona 快照，不提供兜底提示词
        gm_name = persistent.character_name or "AI"
        system_content = compose_system_content(active_system_prompt, player_name, gm_name, active_persona_description)
        messages = [
            {"role": "system", "content": system_content}
        ]
        # 新游戏从空白会话开始，不继承上一局的长期记忆摘要
        memory_summary = ""
        memory_summary_count = 0
        memory_summary_updated = ""
        memory_summary_error = ""
        # 必须先建立新会话，再展开开场白：{{pick}} 要用新 session_id，
        # {{lastMessage}} 也不能读到上一局的聊天记录。
        start_new_session()
        opening_text = render_macros(persistent.character_first_message or "", player_name, gm_name).strip()

    if opening_text != "":
        python:
            messages.append({
                "role": "assistant",
                "content": opening_text,
                "candidates": [opening_text],
                "cand_index": 0,
            })
            save_current_session()
        jump chat_loop

    ## ---- 获取 AI 开场白 ----
    $ cancel_generation = False
    $ is_thinking = True

    python:
        messages.append({"role": "user", "content": "你好，游戏开始了，请开始吧。", "_auto": True})
        save_current_session()
        launch_llm_thread()

    jump chat_loop


## ---------------------------------------------------------------------------
## System Prompt 入口（软件不内置提示词）
## ---------------------------------------------------------------------------

label system_prompt_entry:

    call screen system_prompt_setup

    if _return == "__group__":
        call screen group_manager(entry_mode=True)
        ## 只有真正进入了群聊才继续；进入失败（例如成员为空/文件损坏）留在设定页
        if _return == "__group_entered__" and getattr(store, "is_group_chat", False):
            return "__group__"
        jump system_prompt_entry

    ## 界面上的「确认并开始」在内容为空时是禁用的；这里再兜底一次
    ## 若组装器中有启用的自定义提示词条目，也可视为已提供提示词
    if not prompt_assembler_has_prompt():
        "尚未提供提示词。请导入 .md 文件、填写 System Prompt，或在提示词组装器中添加自定义条目后再开始。"
        jump system_prompt_entry

    return


## ---------------------------------------------------------------------------
## 主对话循环
## ---------------------------------------------------------------------------

label chat_loop:

    ## 兜底：确保 messages 是非空列表且首条为 system 消息。
    ## 正常流程不会走到这里；用于防御群聊入口失败、旧会话文件损坏等异常路径
    ## （否则 messages[0] 会被当成 system 拼接人设/世界书，造成上下文错位）。
    python:
        ## 清理旧版内置存档 / 异常退出残留的“生成中”状态（无后台线程时）
        recover_stale_chat_state()
        if not isinstance(getattr(store, "messages", None), builtins.list) or not messages:
            if getattr(store, "is_group_chat", False):
                _sys_fallback = _group_overview_text()
            else:
                _sys_fallback = compose_system_content(
                    getattr(store, "active_system_prompt", persistent.system_prompt or "") or "",
                    getattr(store, "player_name", "") or "冒险者",
                    persistent.character_name or "AI",
                    getattr(store, "active_persona_description", "") or "",
                )
            store.messages = [{"role": "system", "content": _sys_fallback}]
        elif not isinstance(messages[0], builtins.dict) or messages[0].get("role") != "system":
            if getattr(store, "is_group_chat", False):
                _sys_fallback = _group_overview_text()
            else:
                _sys_fallback = compose_system_content(
                    getattr(store, "active_system_prompt", persistent.system_prompt or "") or "",
                    getattr(store, "player_name", "") or "冒险者",
                    persistent.character_name or "AI",
                    getattr(store, "active_persona_description", "") or "",
                )
            messages.insert(0, {"role": "system", "content": _sys_fallback})

    call screen chat_ui

    ## 载入会话 / 创建分支后界面返回该标记，重新进入聊天循环
    if _return == "__session_loaded__":
        jump chat_loop

    python:
        ## 只有字符串才是玩家输入（Return(current_input)）；防御非字符串返回值
        ## （如误返回的 bool / None），避免 player_input.strip() 崩溃。
        player_input = _return if isinstance(_return, str) else ""
        player_input = player_input.strip()

    if player_input == "":
        jump chat_loop

    $ messages.append({"role": "user", "content": player_input})

    python:
        if getattr(store, "is_group_chat", False):
            save_current_session()
            start_group_reply()
        else:
            cancel_generation = False
            is_thinking = True
            save_current_session()
            launch_llm_thread()

    jump chat_loop


## ---------------------------------------------------------------------------
## System Prompt 设定界面
## ---------------------------------------------------------------------------
## 软件不内置任何提示词：玩家必须导入 .md 文件、粘贴或手动填写后才能开始。
## 内容保存到 persistent.system_prompt，可在设置中随时修改。

screen system_prompt_setup():
    modal True

    add "#181818"

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1200
        background "#1e1e1e"
        xpadding 50
        ypadding 38

        vbox:
            spacing 10
            xalign 0.5

            text "导入或填写 System Prompt" color "#4caf50" size 32 bold True xalign 0.5

            text "本软件不内置提示词。请导入 .md 文件，或粘贴 / 编辑你自己的角色、世界观与规则。" color "#cccccc" size 19 xalign 0.5

            text escape_ui_text("支持 Markdown 与多行文本（UTF-8，最多 30000 字符）；可用 {{user}} / {{char}} / {{player_name}} 及时间、随机、骰子等宏（设置或组装器中可查看宏系统）。") color "#888888" size 17 xalign 0.5 substitute False

            hbox:
                spacing 24
                xalign 0.5
                text ("当前：" + str(len((persistent.system_prompt or "").strip())) + " 字") color "#bdbdbd" size 17
                if (persistent.prompt_source or "").strip():
                    text escape_ui_text("当前来源：" + persistent.prompt_source) color "#bdbdbd" size 17 substitute False
                else:
                    text "当前来源：未选择" color "#888888" size 17

            frame:
                background "#2a2a2a"
                xsize 1100
                ysize 330
                xpadding 20
                ypadding 14

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 300

                    vbox:
                        xsize 1010
                        if (persistent.system_prompt or "").strip():
                            text escape_ui_text(persistent.system_prompt or "") color "#ffffff" size 20 line_spacing 4 substitute False
                        else:
                            text "（尚无提示词）\n\n点击下方「导入 .md 文件」选择 Markdown 提示词，或点「提示词库 / 预设」「角色卡」选用已有内容，也可以点「编辑」手动输入。\n也可以在「组装器」中添加自定义条目；软件不会替你补默认设定；没有可用提示词时无法开始游戏。" color "#8a8a8a" size 20 line_spacing 6

            hbox:
                spacing 20
                xalign 0.5

                textbutton "导入 .md 文件":
                    text_size 22
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(import_prompt_from_markdown)

                textbutton "提示词库 / 预设":
                    text_size 22
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Show("prompt_library")

                textbutton "角色卡":
                    text_size 22
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Show("character_card_library")

                textbutton "世界书":
                    text_size 22
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Show("world_info_manager")

                textbutton "人设":
                    text_size 22
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Show("persona_manager")

                textbutton "组装器":
                    text_size 22
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Show("prompt_assembler")

                textbutton "编辑":
                    text_size 22
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Show("prompt_editor")

                textbutton "粘贴":
                    text_size 22
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(paste_to_persistent, "system_prompt")

                textbutton "清空":
                    text_size 22
                    text_color "#e57373"
                    text_hover_color "#ffffff"
                    action Function(clear_system_prompt)

            hbox:
                spacing 24
                xalign 0.5
                yalign 0.5

                textbutton "进入群聊（多角色）":
                    text_size 24
                    text_color "#8fd694"
                    text_hover_color "#ffffff"
                    action Return("__group__")

                textbutton "确认并开始":
                    text_size 28
                    text_color ("#ffffff" if prompt_assembler_has_prompt() else "#66708a")
                    text_hover_color "#4caf50"
                    sensitive bool(prompt_assembler_has_prompt())
                    action Return()

                if not prompt_assembler_has_prompt():
                    text "请先导入 .md、填写编辑，或在组装器中添加提示词" color "#e57373" size 17 yalign 0.5
                elif not (persistent.system_prompt or "").strip():
                    text "当前 System Prompt 为空；将使用提示词组装器中启用的条目组装请求" color "#8fd694" size 17 yalign 0.5


## ---------------------------------------------------------------------------
## System Prompt 手动编辑界面（多行输入）
## ---------------------------------------------------------------------------
## 通过 Show("prompt_editor") 叠加在设定页或设置页上；内容实时写入 persistent。
## 关闭后回到原界面，由原界面负责「确认并开始」或「应用到当前游戏」。

screen prompt_editor():
    modal True
    zorder 200

    add "#121212"

    default prompt_edit_value = FieldInputValue(persistent, "system_prompt")

    ## 打开时把键盘焦点切到本弹窗的输入框，避免按键落到背后的设置页输入框。
    on "show" action prompt_edit_value.Enable()

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1120
        background "#1e1e1e"
        xpadding 40
        ypadding 28

        vbox:
            spacing 10
            xalign 0.5

            text "编辑 System Prompt" color "#4caf50" size 30 bold True

            text "支持 Markdown 与多行：Shift+Enter 换行，Ctrl+V 粘贴。关闭后，设置页仍需点击「应用到当前游戏」。" color "#aaaaaa" size 17

            frame:
                background "#2a2a2a"
                xsize 1040
                ysize 486
                xpadding 16
                ypadding 12

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 458

                    vbox:
                        xsize 970
                        button:
                            style "st_input_focus_button"
                            xfill True
                            xpadding 0
                            ypadding 0
                            key_events True
                            action prompt_edit_value.Enable()
                            input:
                                value prompt_edit_value
                                xsize 970
                                color "#ffffff"
                                size 20
                                line_spacing 4
                                multiline True
                                length MAX_PROMPT_CHARS
                                copypaste True

            hbox:
                spacing 40
                xalign 0.5

                textbutton "完成":
                    text_size 24
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action Hide("prompt_editor")

                textbutton "清空":
                    text_size 22
                    text_color "#e57373"
                    text_hover_color "#ffffff"
                    action [Function(clear_system_prompt), Hide("prompt_editor")]


## ---------------------------------------------------------------------------
## API 设置引导界面
## ---------------------------------------------------------------------------

screen preferences_api_setup():
    modal True

    add "#181818"

    default api_url_value = FieldInputValue(persistent, "api_url")
    default api_key_value = FieldInputValue(persistent, "api_key")

    frame:
        xalign 0.5
        yalign 0.5
        xsize 900
        background "#1e1e1e"
        xpadding 50
        ypadding 40

        vbox:
            spacing 25
            xalign 0.5

            text "API 配置" color "#4caf50" size 36 bold True xalign 0.5

            null height 10

            ## API 地址
            vbox:
                spacing 5
                text "API 地址：" color "#aaaaaa" size 22
                hbox:
                    spacing 10
                    button:
                        background "#2a2a2a"
                        xsize 700
                        ysize 50
                        xpadding 15
                        ypadding 8
                        key_events True
                        action api_url_value.Enable()
                        input:
                            value api_url_value
                            color "#ffffff"
                            size 22
                            yalign 0.5
                    textbutton "粘贴":
                        yalign 0.5
                        text_color "#bdbdbd"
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
                        background "#2a2a2a"
                        xsize 700
                        ysize 50
                        xpadding 15
                        ypadding 8
                        key_events True
                        action api_key_value.Enable()
                        input:
                            value api_key_value
                            color "#ffffff"
                            size 22
                            yalign 0.5
                            mask "*"
                    textbutton "粘贴":
                        yalign 0.5
                        text_color "#bdbdbd"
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
                        text_color ("#4caf50" if persistent.api_model == "deepseek-flash" else "#888888")
                        text_hover_color "#ffffff"
                        action SetField(persistent, "api_model", "deepseek-flash")
                    textbutton "deepseek-v4-pro":
                        yalign 0.5
                        text_size 22
                        text_color ("#4caf50" if persistent.api_model == "deepseek-v4-pro" else "#888888")
                        text_hover_color "#ffffff"
                        action SetField(persistent, "api_model", "deepseek-v4-pro")

            null height 10

            ## 确认按钮
            textbutton "确认并开始游戏":
                xalign 0.5
                text_color "#ffffff"
                text_hover_color "#4caf50"
                text_size 28
                action Return()
