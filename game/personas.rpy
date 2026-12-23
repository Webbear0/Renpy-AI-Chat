## ============================================================================
## personas.rpy — 用户人设 Persona（名字 + 玩家设定）
## ============================================================================
## 人设保存在用户数据目录 personas/personas.json。
## 软件不内置人设内容；首次运行只创建默认空白人设（名字：冒险者）。
## ============================================================================

default persistent.current_persona_id = "default"


init python:
    import builtins
    import json
    import os
    import re
    import uuid

    def get_personas_path():
        dirpath = os.path.join(config.savedir, "personas")
        os.makedirs(dirpath, exist_ok=True)
        return os.path.join(dirpath, "personas.json")

    def _default_persona():
        return {"id": "default", "name": "冒险者", "description": ""}

    def _normalize_persona(item):
        if not isinstance(item, builtins.dict):
            return None
        pid = str(item.get("id") or "").strip() or ("p_" + uuid.uuid4().hex[:10])
        name = str(item.get("name") or "").strip() or "冒险者"
        desc = str(item.get("description") or "").strip()
        return {"id": pid, "name": name[:20], "description": desc[:4000]}

    def _write_personas(personas):
        path = get_personas_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(personas, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    def get_personas():
        """读取全部人设；文件不存在时创建默认空人设。"""
        path = get_personas_path()
        personas = []
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                if isinstance(data, builtins.list):
                    for item in data:
                        p = _normalize_persona(item)
                        if p and all(x["id"] != p["id"] for x in personas):
                            personas.append(p)
            except Exception:
                personas = []

        if not personas:
            personas = [_default_persona()]
            try:
                _write_personas(personas)
            except Exception:
                pass

        ids = set(p["id"] for p in personas)
        if (persistent.current_persona_id or "") not in ids:
            persistent.current_persona_id = personas[0]["id"]
        return personas

    def get_active_persona():
        personas = get_personas()
        pid = persistent.current_persona_id or ""
        for p in personas:
            if p["id"] == pid:
                return p
        return personas[0]

    def get_current_persona_description():
        try:
            return (get_active_persona().get("description") or "").strip()
        except Exception:
            return ""

    def compose_system_content(prompt, user_name, char_name="AI", persona_desc=None):
        """
        在 System Prompt 后追加当前 Persona 的描述（如果有）。
        人设描述同样会替换 {player_name} / {{user}} / {{char}} 占位符。
        persona_desc 为显式快照；未提供时读取当前人设（开局/应用时使用）。
        """
        text = build_system_content(prompt, user_name, char_name)
        desc = get_current_persona_description() if persona_desc is None else (persona_desc or "").strip()
        if desc:
            text += "\n\n【玩家设定】\n" + build_system_content(desc, user_name, char_name)
        return text

    def use_persona(persona_id, message=None):
        """切换当前人设；若已有对话且提示词存在，同时刷新 system 消息与玩家名。"""
        personas = get_personas()
        found = None
        for p in personas:
            if p["id"] == persona_id:
                found = p
                break
        if not found:
            renpy.notify("找不到该人设")
            return

        persistent.current_persona_id = found["id"]
        store.player_name = found["name"]
        desc = (found.get("description") or "").strip()
        try:
            store.active_persona_description = desc
        except Exception:
            pass

        msgs = getattr(store, "messages", None)
        if getattr(store, "is_group_chat", False):
            ## 群聊的 system 每次请求都由群聊逻辑重新组装，不能把 msgs[0]（群聊总览）改写成单聊提示词
            renpy.notify(message or ("已切换人设：%s（下一条群聊消息生效）" % found["name"]))
        elif msgs and isinstance(msgs[0], builtins.dict) and msgs[0].get("role") == "system":
            char_name = persistent.character_name or "AI"
            active_sp = getattr(store, "active_system_prompt", getattr(persistent, "system_prompt", "")) or ""
            msgs[0] = {"role": "system", "content": compose_system_content(active_sp, found["name"], char_name, desc)}
            renpy.notify(message or ("已切换人设并应用到当前游戏：%s" % found["name"]))
        else:
            renpy.notify(message or ("已切换人设：%s" % found["name"]))

        ## 人设切换要立刻写入当前会话，否则下一步“载入会话”会把切换回滚。
        try:
            if msgs and (getattr(persistent, "current_session_id", "") or ""):
                save_current_session()
        except Exception:
            pass
        renpy.restart_interaction()

    def save_persona_fields(name, description, persona_id=""):
        """界面动作：新建或编辑人设，保存后立即切换使用。"""
        clean_name = (name or "").strip()[:20]
        if not clean_name:
            renpy.notify("人设名字不能为空")
            return
        desc = (description or "").strip()[:4000]
        personas = get_personas()
        target_id = (persona_id or "").strip()

        if target_id:
            updated = False
            for p in personas:
                if p["id"] == target_id:
                    p["name"] = clean_name
                    p["description"] = desc
                    updated = True
                    break
            if not updated:
                target_id = "p_" + uuid.uuid4().hex[:10]
                personas.append({"id": target_id, "name": clean_name, "description": desc})
        else:
            target_id = "p_" + uuid.uuid4().hex[:10]
            personas.append({"id": target_id, "name": clean_name, "description": desc})

        try:
            _write_personas(personas)
        except Exception as e:
            renpy.notify("保存人设失败：" + str(e))
            return

        use_persona(target_id, "已保存并切换人设：%s" % clean_name)
        ## 保存成功才关闭编辑弹窗；失败时保留弹窗，避免丢失已输入内容
        try:
            renpy.hide_screen("persona_editor")
        except Exception:
            pass

    def select_persona_for_start(persona_id):
        """开局人设选择界面：选中已有人设，写入当前人设与玩家名。"""
        personas = get_personas()
        for p in personas:
            if p["id"] == persona_id:
                persistent.current_persona_id = p["id"]
                store.player_name = p["name"]
                store.active_persona_description = (p.get("description") or "").strip()
                renpy.notify("已选择人设：%s" % p["name"])
                return p["name"]
        renpy.notify("找不到该人设")
        return ""

    def apply_custom_persona_for_start(name, description):
        """
        开局人设选择界面：手动输入人设。
        同名已有人设且填写了不同设定时更新它；同名但设定留空则沿用原设定；不同名则新建。
        """
        clean_name = (name or "").strip()[:20]
        if not clean_name:
            renpy.notify("请输入角色名")
            return ""
        desc = (description or "").strip()[:4000]
        personas = get_personas()
        target = None
        for p in personas:
            if p["name"] == clean_name:
                target = p
                break
        if target:
            target_id = target["id"]
            old_desc = target.get("description") or ""
            if desc and desc != old_desc:
                target["description"] = desc
                try:
                    _write_personas(personas)
                except Exception as e:
                    renpy.notify("保存人设失败：" + str(e))
                    return ""
                renpy.notify("已使用并更新人设：%s" % clean_name)
            else:
                renpy.notify("已选择人设：%s" % clean_name)
        else:
            target_id = "p_" + uuid.uuid4().hex[:10]
            personas.append({"id": target_id, "name": clean_name, "description": desc})
            try:
                _write_personas(personas)
            except Exception as e:
                renpy.notify("保存人设失败：" + str(e))
                return ""
            renpy.notify("已创建并选择人设：%s" % clean_name)
        persistent.current_persona_id = target_id
        store.player_name = clean_name
        store.active_persona_description = (desc if desc else (target.get("description") or "" if target else "")).strip()
        renpy.restart_interaction()
        return clean_name

    def delete_persona(persona_id):
        personas = get_personas()
        if len(personas) <= 1:
            renpy.notify("至少保留一个人设")
            return
        remaining = [p for p in personas if p["id"] != persona_id]
        if len(remaining) == len(personas):
            renpy.notify("找不到该人设")
            return
        try:
            _write_personas(remaining)
        except Exception as e:
            renpy.notify("删除人设失败：" + str(e))
            return

        if (persistent.current_persona_id or "") == persona_id:
            use_persona(remaining[0]["id"], "已删除原人设并切换到：%s" % remaining[0]["name"])
        else:
            renpy.notify("已删除人设")
            renpy.restart_interaction()


## ---------------------------------------------------------------------------
## 人设管理界面
## ---------------------------------------------------------------------------

screen persona_manager():
    modal True
    zorder 185

    add "#161616"

    $ personas = get_personas()
    $ active_persona = get_active_persona()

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

            text "用户人设 Persona" color "#4caf50" size 36 bold True
            text "人设 = 玩家名字 + 玩家设定。设定会追加到 System Prompt 之后发送；切换后当前对话立即生效。" color "#aaaaaa" size 18

            fixed:
                xfill True
                ysize 40
                text ("人设库 / " + str(len(personas)) + " 个") color "#bdbdbd" size 19 bold True xalign 0.0 yalign 0.5
                textbutton "新建人设":
                    text_size 19
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    xalign 1.0
                    yalign 0.5
                    action Show("persona_editor", persona=None)

            frame:
                background "#2a2a2a"
                xfill True
                ysize 512
                xpadding 14
                ypadding 10

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 488

                    vbox:
                        spacing 10
                        xfill True

                        for persona in personas:
                            frame:
                                background "#242424"
                                xfill True
                                xpadding 16
                                ypadding 12

                                hbox:
                                    spacing 14
                                    vbox:
                                        xsize 840
                                        spacing 4
                                        hbox:
                                            spacing 12
                                            text escape_ui_text(persona["name"]) color "#ffffff" size 21 bold True substitute False
                                            if persona["id"] == (persistent.current_persona_id or ""):
                                                text "当前使用" color "#bdbdbd" size 15 yalign 0.5
                                        if persona["description"]:
                                            $ pdesc = re.sub(r"\s+", " ", persona["description"]).strip()
                                            text escape_ui_text("设定：" + pdesc[:52] + ("…" if len(pdesc) > 52 else "")) color "#b5b5b5" size 14 substitute False
                                        else:
                                            text "设定：未填写（只使用名字）" color "#888888" size 14

                                    vbox:
                                        yalign 0.5
                                        hbox:
                                            spacing 14
                                            textbutton "使用":
                                                text_size 19
                                                text_color "#bdbdbd"
                                                text_hover_color "#ffffff"
                                                action Function(use_persona, persona["id"])
                                            textbutton "编辑":
                                                text_size 19
                                                text_color "#bdbdbd"
                                                text_hover_color "#ffffff"
                                                action Show("persona_editor", persona=persona)
                                            textbutton "删除":
                                                text_size 19
                                                text_color "#e57373"
                                                text_hover_color "#ffffff"
                                                action Function(delete_persona, persona["id"])

            fixed:
                xfill True
                ysize 40
                text "人设保存在本机用户数据目录；修改后新会话与当前对话都会使用新人设。" color "#888888" size 14 xalign 0.0 yalign 0.5
                textbutton "关闭":
                    text_size 22
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    xalign 1.0
                    yalign 0.5
                    action Hide("persona_manager")


## ---------------------------------------------------------------------------
## 人设编辑界面
## ---------------------------------------------------------------------------

screen persona_editor(persona=None):
    modal True
    zorder 225

    add "#121212"

    default p_name = (persona or {}).get("name", "")
    default p_desc = (persona or {}).get("description", "")
    default p_name_value = ScreenVariableInputValue("p_name")
    default p_desc_value = ScreenVariableInputValue("p_desc")
    $ p_id = (persona or {}).get("id", "")

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1080
        background "#1e1e1e"
        xpadding 36
        ypadding 26

        vbox:
            spacing 10
            xfill True

            text ("编辑人设" if p_id else "新建人设") color "#4caf50" size 32 bold True
            text "名字是必填项；设定可留空。描述支持玩家名与角色名占位符，写法见 README。点击输入区域即可输入。" color "#aaaaaa" size 17

            text "名字" color "#bdbdbd" size 18
            frame:
                background "#2a2a2a"
                xfill True
                ysize 46
                xpadding 10
                ypadding 4
                button:
                    style "st_input_focus_button"
                    xfill True
                    ysize 38
                    xpadding 8
                    ypadding 4
                    key_events True
                    action p_name_value.Enable()
                    input:
                        value p_name_value
                        xsize 980
                        color "#ffffff"
                        size 20
                        copypaste True
                        yalign 0.5

            text "玩家设定（可选，支持多行；Shift+Enter 换行，可粘贴）" color "#bdbdbd" size 18
            frame:
                background "#2a2a2a"
                xfill True
                ysize 330
                xpadding 10
                ypadding 8
                button:
                    style "st_input_focus_button"
                    xfill True
                    ysize 314
                    xpadding 8
                    ypadding 4
                    key_events True
                    action p_desc_value.Enable()
                    viewport:
                        mousewheel True
                        draggable True
                        scrollbars "vertical"
                        xfill True
                        ysize 302
                        vbox:
                            xsize 930
                            input:
                                value p_desc_value
                                xsize 930
                                color "#ffffff"
                                size 20
                                line_spacing 4
                                multiline True
                                copypaste True

            hbox:
                spacing 36
                xalign 0.5
                textbutton "保存并使用":
                    text_size 24
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action Function(save_persona_fields, p_name, p_desc, p_id)
                textbutton "取消":
                    text_size 24
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Hide("persona_editor")


## ---------------------------------------------------------------------------
## 开局人设选择界面（选择已有人设 或 手动输入新的人设）
## ---------------------------------------------------------------------------

screen start_persona_setup():
    modal True
    zorder 100

    add "#141414"

    default custom_name = ""
    default custom_desc = ""
    default custom_name_value = ScreenVariableInputValue("custom_name")
    default custom_desc_value = ScreenVariableInputValue("custom_desc")
    $ personas = get_personas()
    $ active_id = persistent.current_persona_id or ""
    $ manual_ready = bool(custom_name.strip())

    frame:
        style "st_panel_frame"
        xalign 0.5
        yalign 0.5
        xsize 1220
        xpadding 32
        ypadding 26

        vbox:
            spacing 10
            xfill True

            text "开始冒险：选择或输入人设" color "#4caf50" size 32 bold True
            text "从已有的人设中选择一个，或在右侧手动输入角色名与玩家设定。人设用于称呼玩家，并把【玩家设定】追加在 System Prompt 之后发送。" color "#aaaaaa" size 17

            hbox:
                spacing 24
                xfill True

                ## ---- 左：已有人设 ----
                vbox:
                    xsize 560
                    spacing 8
                    text ("已有人设 / " + str(len(personas)) + " 个") color "#bdbdbd" size 20 bold True
                    frame:
                        background "#2a2a2a"
                        xsize 560
                        ysize 522
                        xpadding 12
                        ypadding 10
                        viewport:
                            mousewheel True
                            draggable True
                            scrollbars "vertical"
                            xfill True
                            ysize 500
                            vbox:
                                spacing 10
                                xfill True
                                for persona in personas:
                                    frame:
                                        background "#242424"
                                        xfill True
                                        xpadding 14
                                        ypadding 11
                                        hbox:
                                            spacing 8
                                            vbox:
                                                xsize 386
                                                spacing 3
                                                hbox:
                                                    spacing 8
                                                    text escape_ui_text(persona["name"]) color "#f0f0f0" size 20 bold True substitute False
                                                    if persona["id"] == active_id:
                                                        text "上次使用" color "#8fd694" size 13 yalign 0.5
                                                if persona["description"]:
                                                    $ pdesc = re.sub(r"\s+", " ", persona["description"]).strip()
                                                    $ pdesc_show = pdesc[:32] + ("…" if len(pdesc) > 32 else "")
                                                    text escape_ui_text("设定：" + pdesc_show) color "#9a9a9a" size 14 substitute False
                                                else:
                                                    text "设定：未填写（只使用名字）" color "#7a7a7a" size 14
                                            textbutton "选择":
                                                style "st_action_button"
                                                text_style "st_action_button_text"
                                                yalign 0.5
                                                action [Function(select_persona_for_start, persona["id"]), Return()]

                ## ---- 右：手动输入 ----
                vbox:
                    xsize 570
                    spacing 6
                    text "手动输入人设" color "#bdbdbd" size 20 bold True

                    text "角色名（必填，最多 20 字）" color "#8a8a8a" size 15
                    frame:
                        background Frame("ui/rounded_input.png", 16, 16)
                        xfill True
                        ysize 50
                        xpadding 10
                        ypadding 4
                        button:
                            style "st_input_focus_button"
                            xfill True
                            ysize 42
                            xpadding 8
                            ypadding 4
                            key_events True
                            action custom_name_value.Enable()
                            input:
                                value custom_name_value
                                xsize 500
                                color "#ffffff"
                                size 20
                                copypaste True
                                yalign 0.5

                    text "玩家设定（可选，可多行；Shift+Enter 换行，可粘贴）" color "#8a8a8a" size 15
                    frame:
                        background Frame("ui/rounded_input.png", 16, 16)
                        xfill True
                        ysize 282
                        xpadding 10
                        ypadding 8
                        button:
                            style "st_input_focus_button"
                            xfill True
                            ysize 266
                            xpadding 8
                            ypadding 4
                            key_events True
                            action custom_desc_value.Enable()
                            viewport:
                                mousewheel True
                                draggable True
                                scrollbars "vertical"
                                xfill True
                                ysize 258
                                vbox:
                                    xsize 486
                                    input:
                                        value custom_desc_value
                                        xsize 486
                                        color "#ffffff"
                                        size 19
                                        line_spacing 4
                                        multiline True
                                        copypaste True

                    text "与已有人设同名时：填写了不同设定会更新该人设，留空则沿用原设定；不同名会新建人设。" color "#7a7a7a" size 13
                    null height 2

                    if manual_ready:
                        textbutton "使用此人设并开始":
                            style "st_send_button"
                            text_style "st_send_button_text"
                            xalign 0.0
                            action [Function(apply_custom_persona_for_start, custom_name, custom_desc), Return()]
                    else:
                        textbutton "使用此人设并开始":
                            style "st_send_button"
                            text_style "st_send_button_text"
                            xalign 0.0
                            sensitive False
                            action NullAction()

            text "人设保存在本机用户数据目录 personas/personas.json；开始后可在「设置」的「用户人设」中继续管理。" color "#7a7a7a" size 14
