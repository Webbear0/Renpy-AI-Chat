## ============================================================================
## chat_actions.rpy — 消息操作：重新生成 / 继续 / 编辑 / 删除 / Swipe / 分支
## ============================================================================
## 重新生成、继续、编辑、删除作用于最后一条可见消息；
## Swipe 切换最后一条 AI 回复的候选；分支可从任意一条 AI 回复创建新会话。
## 所有操作在 is_thinking 为 True 时拒绝执行，避免与流式线程冲突。
## ============================================================================

init python:
    import builtins

    OPENING_PROMPT_TEXT = "你好，游戏开始了，请开始吧。"
    CONTINUE_PROMPT_TEXT = "请从上一条回复结束的地方继续写，不要重复已经写过的内容，不要重新开场。"

    def _chat_messages():
        return getattr(store, "messages", None)

    def _visible_dialog_count(msgs=None):
        source = _chat_messages() if msgs is None else msgs
        return sum(1 for m in (source or []) if is_dialog_visible_msg(m))

    def _clear_summary_after_message_change():
        """改到已被摘要覆盖的消息时，摘要不能再声称“已收录”新内容。"""
        try:
            store.memory_summary = ""
            store.memory_summary_count = 0
            store.memory_summary_updated = ""
            store.memory_summary_error = ""
        except Exception:
            pass

    def ensure_swipe_fields(msg):
        """确保 AI 消息带有 candidates / cand_index 字段，并让 content 与当前候选一致。"""
        if not isinstance(msg, builtins.dict) or msg.get("role") != "assistant":
            return
        cands = msg.get("candidates")
        if isinstance(cands, builtins.list) and cands:
            try:
                idx = int(msg.get("cand_index", 0))
            except Exception:
                idx = 0
            idx = max(0, min(idx, len(cands) - 1))
            msg["cand_index"] = idx
            msg["content"] = cands[idx]
        else:
            content = msg.get("content") or ""
            msg["candidates"] = [content]
            msg["cand_index"] = 0
            msg["content"] = content

    def message_swipe_count(msg):
        cands = msg.get("candidates") if isinstance(msg, builtins.dict) else None
        if isinstance(cands, builtins.list) and cands:
            return len(cands)
        return 1

    def message_swipe_index(msg):
        cands = msg.get("candidates") if isinstance(msg, builtins.dict) else None
        if isinstance(cands, builtins.list) and cands:
            try:
                idx = int(msg.get("cand_index", 0))
            except Exception:
                idx = 0
            return max(0, min(idx, len(cands) - 1))
        return 0

    def regenerate_last_response():
        """
        重新生成最后一条 AI 回复：
        旧回复不会丢失，而是保留为候选；新回复完成后自动切换为最新候选。
        特殊情况：
          - 最后一条是 [错误] 气泡：错误文本不是可保留的回复，移除后直接重试，不进入候选；
          - 上一次是「继续」生成的回复：重新请求前把继续指令补回去，避免请求以 assistant
            结尾、以及历史中出现连续的 assistant 消息。
        """
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        msgs = _chat_messages()
        if not msgs or len(msgs) < 2:
            renpy.notify("没有可重新生成的 AI 回复")
            return

        is_group = bool(getattr(store, "is_group_chat", False))
        if is_group:
            group_cancel_auto_chain()

        # 1) 错误气泡先移除（错误不是可保留的回复，也不作为候选）。
        #    群聊时记下气泡上记录的预定发言者：重试必须仍由该成员发言，
        #    不能被当成“上一位已发言者”（否则会由别的成员复读，或让模型扮演“系统”）。
        had_error_last = is_error_assistant_msg(msgs[-1])
        error_intent = None
        error_fresh_turn = False
        if had_error_last:
            err_msg = msgs.pop()
            if is_group and (err_msg.get("intent_speaker") or err_msg.get("intent_speaker_card")):
                error_intent = {
                    "name": err_msg.get("intent_speaker") or "",
                    "card": err_msg.get("intent_speaker_card") or "",
                }
                error_fresh_turn = bool(err_msg.get("fresh_turn"))

        # 2) 若尾部是正常 AI 回复，把它摘下来作为待定旧回复。
        #    群聊错误气泡标记了 fresh_turn 时（点击成员名开启的新回合失败/被停止），
        #    上一条助手回复属于更早的回合，不能当成“被替换的旧回复”。
        popped = None
        if ((not error_fresh_turn) and msgs and len(msgs) >= 2
                and msgs[-1].get("role") == "assistant"
                and not msgs[-1].get("_auto")
                and not is_error_assistant_msg(msgs[-1])):
            popped = msgs.pop()

        # 3) 清理尾部的隐藏自动消息（开场提示 / 继续指令）
        removed_auto = []
        while len(msgs) > 1 and msgs[-1].get("role") == "user" and msgs[-1].get("_auto"):
            removed_auto.append(msgs.pop())

        if popped is None and not removed_auto and not error_intent and not (had_error_last and msgs and msgs[-1].get("role") == "user" and not msgs[-1].get("_auto")):
            # 没有任何可重新生成 / 可重试的目标：把隐藏指令放回去，避免误删
            for am in reversed(removed_auto):
                msgs.append(am)
            renpy.notify("没有可重新生成的 AI 回复")
            return

        pending = None
        if popped is not None:
            ensure_swipe_fields(popped)
            old_cands = list(popped.get("candidates") or [popped.get("content") or ""])
            old_index = message_swipe_index(popped)
            old_message = {
                "role": "assistant",
                "content": old_cands[old_index],
                "candidates": old_cands,
                "cand_index": old_index,
                "is_error": bool(popped.get("is_error", False)),
            }
            if is_group:
                old_message["speaker"] = popped.get("speaker") or ""
                old_message["speaker_card"] = popped.get("speaker_card") or ""
            pending = {
                "old_candidates": old_cands,
                "old_index": old_index,
                "old_message": old_message,
            }
            # 重新生成的是“开场白”时补回开始提示；是“继续”生成的回复时补回继续指令。
            # 群聊由群聊组装自动补发言提示，不需要追加。
            if not is_group:
                if len(msgs) == 1:
                    msgs.append({"role": "user", "content": OPENING_PROMPT_TEXT, "_auto": True})
                elif msgs and msgs[-1].get("role") == "assistant":
                    msgs.append({"role": "user", "content": CONTINUE_PROMPT_TEXT, "_auto": True})
            store.generating_speaker = ({
                "name": old_message.get("speaker") or "",
                "card": old_message.get("speaker_card") or "",
            } if is_group else None)
        elif removed_auto:
            # 开场 / 继续生成的回复失败（错误气泡或空回复）：恢复原来的隐藏指令再重试
            for am in reversed(removed_auto):
                msgs.append(am)
            if is_group:
                last = msgs[-1] if msgs else None
                store.generating_speaker = {
                    "name": (last or {}).get("speaker") or "",
                    "card": (last or {}).get("speaker_card") or "",
                }
        elif is_group:
            # 群聊普通回复失败：恢复本轮预定发言者重试；没有记录（旧会话 / 空回复）
            # 时置空，由群聊按当前模式重新选发言者
            store.generating_speaker = error_intent

        ## 如果这次替换/移除碰到了“前 N 条已覆盖”的区间，旧摘要必须作废。
        try:
            _cnt = int(getattr(store, "memory_summary_count", 0) or 0)
            if _cnt > _visible_dialog_count(msgs):
                _clear_summary_after_message_change()
        except Exception:
            pass

        store.pending_swipe = pending
        store.cancel_generation = False
        store.is_streaming = False
        store.is_thinking = True
        launch_llm_thread()
        renpy.restart_interaction()

    def swipe_last_message(delta):
        """切换最后一条 AI 回复的候选回复；输入 -1 / +1 循环切换。"""
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        if getattr(store, "is_group_chat", False):
            group_cancel_auto_chain()
        msgs = _chat_messages()
        if not msgs or len(msgs) < 2 or msgs[-1].get("role") != "assistant":
            renpy.notify("只有最后一条 AI 回复可以切换候选")
            return
        last = msgs[-1]
        ensure_swipe_fields(last)
        cands = last["candidates"]
        total = len(cands)
        if total <= 1:
            renpy.notify("当前只有一个候选；点「重新生成」可增加候选")
            return
        eligible_before = _visible_dialog_count(msgs)
        try:
            if eligible_before > 0 and int(getattr(store, "memory_summary_count", 0) or 0) >= eligible_before:
                _clear_summary_after_message_change()
        except Exception:
            pass
        idx = (message_swipe_index(last) + delta) % total
        last["cand_index"] = idx
        last["content"] = cands[idx]
        save_current_session()
        renpy.restart_interaction()

    def continue_last_response():
        """让 AI 紧接着最后一条回复继续写；新内容显示为下一条 AI 气泡。"""
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        msgs = _chat_messages()
        if not msgs or len(msgs) < 2 or msgs[-1].get("role") != "assistant":
            renpy.notify("只有最后一条 AI 回复可以继续")
            return

        is_group = bool(getattr(store, "is_group_chat", False))
        if is_group:
            group_cancel_auto_chain()
        if is_group:
            last = msgs[-1]
            if is_error_assistant_msg(last):
                # 错误气泡不是真实发言：沿用气泡上记录的预定发言者；
                # 旧会话没有记录时回退群聊推断（不会再把“系统”当成角色）。
                sp_name = last.get("intent_speaker") or ""
                sp_card = last.get("intent_speaker_card") or ""
                if not (sp_name or sp_card):
                    store.generating_speaker = None
                    sp_name, sp_card = _group_speaker_info(None)
                store.generating_speaker = {"name": sp_name, "card": sp_card}
            else:
                store.generating_speaker = {
                    "name": last.get("speaker") or "",
                    "card": last.get("speaker_card") or "",
                }
        else:
            msgs.append({
                "role": "user",
                "content": CONTINUE_PROMPT_TEXT,
                "_auto": True,
            })
        store.cancel_generation = False
        store.is_streaming = False
        store.is_thinking = True
        launch_llm_thread()
        renpy.restart_interaction()

    def delete_last_message():
        """删除最后一条可见消息；若删的是 AI 回复，会顺带清理隐藏的自动消息。"""
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        if getattr(store, "is_group_chat", False):
            group_cancel_auto_chain()
        msgs = _chat_messages()
        if not msgs or len(msgs) <= 1:
            renpy.notify("没有可删除的消息")
            return

        eligible_before = _visible_dialog_count(msgs)
        deleting_visible = is_dialog_visible_msg(msgs[-1])
        msgs.pop()
        while len(msgs) > 1 and msgs[-1].get("role") == "user" and msgs[-1].get("_auto"):
            msgs.pop()

        # 消息变少后，摘要覆盖条数不能超过当前可见消息数
        # （统计口径与记忆摘要一致：排除 _auto 与错误提示气泡）
        eligible_count = _visible_dialog_count(msgs)
        if deleting_visible and int(getattr(store, "memory_summary_count", 0) or 0) >= eligible_before:
            _clear_summary_after_message_change()
        if int(getattr(store, "memory_summary_count", 0) or 0) > eligible_count:
            store.memory_summary_count = eligible_count
            if eligible_count == 0:
                store.memory_summary = ""
                store.memory_summary_updated = ""

        save_current_session()
        renpy.notify("已删除最后一条消息")
        renpy.restart_interaction()

    def apply_message_edit(new_text, was_user):
        """
        保存消息编辑：
          - 编辑玩家消息：替换文本，并立刻重新请求 AI 回复；
          - 编辑 AI 回复：替换当前候选文本，不重新请求。
        """
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        if getattr(store, "is_group_chat", False):
            group_cancel_auto_chain()
        text = (new_text or "").strip()
        if not text:
            renpy.notify("消息内容不能为空")
            return
        msgs = _chat_messages()
        if not msgs or len(msgs) <= 1:
            renpy.notify("没有可编辑的消息")
            return

        last = msgs[-1]
        eligible_before = _visible_dialog_count(msgs)
        if was_user:
            if last.get("role") != "user" or last.get("_auto"):
                renpy.notify("只能编辑当前最后一条玩家消息")
                return
            if eligible_before > 0 and int(getattr(store, "memory_summary_count", 0) or 0) >= eligible_before:
                _clear_summary_after_message_change()
            last["content"] = text
            last.pop("_auto", None)
            if getattr(store, "is_group_chat", False):
                save_current_session()
                start_group_reply()
            else:
                store.cancel_generation = False
                store.is_streaming = False
                store.is_thinking = True
                launch_llm_thread()
            renpy.restart_interaction()
        else:
            if last.get("role") != "assistant":
                renpy.notify("只能编辑当前最后一条 AI 回复")
                return
            if eligible_before > 0 and int(getattr(store, "memory_summary_count", 0) or 0) >= eligible_before:
                _clear_summary_after_message_change()
            ensure_swipe_fields(last)
            idx = message_swipe_index(last)
            last["candidates"][idx] = text
            last["content"] = text
            save_current_session()
            renpy.notify("AI 回复已更新")
            renpy.restart_interaction()

        ## 保存成功才关闭编辑弹窗；失败（空内容 / 正在生成）时保留弹窗，避免丢失已输入内容
        try:
            renpy.hide_screen("message_editor")
        except Exception:
            pass

    def branch_from_message(index):
        """
        从指定 AI 回复创建分支会话：复制 messages[0..index] 到新会话并切换过去。
        调用后需要 chat_loop 以 __session_loaded__ 重新进入界面。
        """
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        if getattr(store, "is_group_chat", False):
            group_cancel_auto_chain()
        msgs = _chat_messages() or []
        try:
            index = int(index)
        except Exception:
            return
        if index < 1 or index >= len(msgs) or msgs[index].get("role") != "assistant":
            renpy.notify("只能从 AI 回复处创建分支")
            return

        # 先把当前会话按完整消息保存；当前会话已被删除时不要借 save 自动
        # 创建一个“复活”的父会话，分支只应产生一条新记录。
        if persistent.current_session_id or "":
            save_current_session()
        base_title = get_current_session_title()
        branch_title = (base_title[:20] + " / 分支")[:30]
        prefix = copy_messages(msgs[:index + 1])
        prefix_eligible = sum(1 for m in prefix if is_dialog_visible_msg(m))
        saved_summary = None
        if prefix_eligible < int(getattr(store, "memory_summary_count", 0) or 0):
            saved_summary = (
                store.memory_summary, store.memory_summary_count,
                store.memory_summary_updated, getattr(store, "memory_summary_error", ""),
            )
            store.memory_summary = ""
            store.memory_summary_count = 0
            store.memory_summary_updated = ""
            store.memory_summary_error = ""

        rec = create_branch_session(prefix, branch_title)
        if not rec:
            if saved_summary is not None:
                (store.memory_summary, store.memory_summary_count,
                 store.memory_summary_updated, store.memory_summary_error) = saved_summary
            return
        store.messages = prefix
        store.is_thinking = False
        store.is_streaming = False
        store.pending_swipe = None
        renpy.notify("已创建分支会话：%s" % rec["title"])
        renpy.restart_interaction()


## ---------------------------------------------------------------------------
## 消息操作按钮文字样式
## ---------------------------------------------------------------------------

style chat_action_button is button:
    background None
    padding (0, 0, 0, 0)
    xminimum 0
    yminimum 0

style chat_action_button_text is button_text:
    color "#bdbdbd"
    hover_color "#ffffff"
    size 18

style chat_action_danger_button_text is chat_action_button_text:
    color "#e57373"
    hover_color "#ffffff"


## ---------------------------------------------------------------------------
## 消息编辑界面
## ---------------------------------------------------------------------------

screen message_editor(initial_text, is_user):
    modal True
    zorder 230

    add "#121212"

    default edit_text = initial_text
    default edit_text_value = ScreenVariableInputValue("edit_text")

    ## 打开时把键盘焦点切到本弹窗的输入框，避免按键落到背后的聊天输入框。
    on "show" action edit_text_value.Enable()

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1120
        background "#1e1e1e"
        xpadding 36
        ypadding 26

        vbox:
            spacing 10
            xfill True

            text "编辑消息" color "#4caf50" size 30 bold True

            if is_user:
                text "保存后会用新内容重新请求 AI，并生成新的回复。" color "#aaaaaa" size 17
            else:
                text "保存后只替换当前这段 AI 回复（当前候选）的文本，不会重新请求 API。" color "#aaaaaa" size 17

            frame:
                background "#2a2a2a"
                xfill True
                ysize 420
                xpadding 16
                ypadding 12

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 392

                    vbox:
                        xsize 985
                        button:
                            style "st_input_focus_button"
                            xfill True
                            xpadding 0
                            ypadding 0
                            key_events True
                            action edit_text_value.Enable()
                            input:
                                value edit_text_value
                                xsize 985
                                color "#ffffff"
                                size 20
                                line_spacing 4
                                multiline True
                                copypaste True

            hbox:
                spacing 36
                xalign 0.5

                textbutton "保存":
                    text_size 24
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action Function(apply_message_edit, edit_text, is_user)

                textbutton "取消":
                    text_size 24
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Hide("message_editor")
