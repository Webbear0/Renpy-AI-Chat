## ============================================================================
## group_chat.rpy - 群聊（多角色同场对话）
## ============================================================================
## 类似 SillyTavern 的 Group Chats：
##   - 一个群聊由若干角色卡组成，每位成员保留自己的角色设定；
##   - 发言顺序支持：轮询（round_robin）、随机（按健谈度加权）、手动指定；
##   - 成员可静音、可设置健谈度；聊天界面点击成员名可指定其发言；
##   - 每次请求只为当前发言者组装 system（群聊场景 + 成员列表 + 该角色设定
##     + 玩家设定 + 世界书 + 长期记忆摘要），历史消息按「发言者：内容」标注；
##   - 群聊定义保存在 config.savedir/groups/<id>.json；
##     进行中的会话把成员快照写入会话 JSON，角色卡被修改或删除后旧会话仍可运行。
##
## 说明：群聊使用本文件自己的提示词组装（不经过单聊的提示词组装器）。
## ============================================================================

default is_group_chat = False
default group_id = ""
default group_name = ""
default group_desc = ""
default group_mode = "round_robin"
default group_members = []
default group_turn_index = 0
default generating_speaker = None


init python:
    import builtins
    import json
    import os
    import random
    import time
    import uuid

    GROUP_MAX_MEMBERS = 12
    GROUP_MAX_DESC_CHARS = 8000
    GROUP_TALK_MIN = 10
    GROUP_TALK_MAX = 100
    GROUP_MODES = {"round_robin": "轮询", "random": "随机（按健谈度）", "manual": "手动指定"}
    GROUP_MODES_SHORT = {"round_robin": "轮询", "random": "随机", "manual": "手动"}
    GROUP_CUE_PREFIX = "（现在是「"
    GROUP_NEXT_CUE_TEMPLATE = (
        "（现在是「%s」的回合：请以「%s」的身份直接输出其发言内容，自然接续上文；"
        "不要加「名字：」前缀，不要替其他角色或玩家发言，也不要重复上一条内容。）"
    )

    def get_groups_dir():
        dirpath = os.path.join(config.savedir, "groups")
        os.makedirs(dirpath, exist_ok=True)
        return dirpath

    def _group_path(group_id):
        return os.path.join(get_groups_dir(), sanitize_filename(group_id, "group.json") + ".json")

    def _group_now():
        return time.strftime("%Y-%m-%d %H:%M:%S")

    def _group_clamp_talk(value):
        try:
            v = int(round(float(value)))
        except Exception:
            v = 50
        return max(GROUP_TALK_MIN, min(GROUP_TALK_MAX, v))

    def _group_normalize_member(item):
        if not isinstance(item, builtins.dict):
            return None
        raw_card = str(item.get("card") or "").strip()
        card = sanitize_filename(raw_card, "") if raw_card else ""
        name = str(item.get("name") or "").strip()[:40]
        if not card and not name:
            return None
        desc = str(item.get("description") or "")[:CARD_MAX_DESCRIPTION_CHARS]
        return {
            "card": card,
            "name": name or card,
            "description": desc,
            "muted": bool(item.get("muted", False)),
            "talkativeness": _group_clamp_talk(item.get("talkativeness", 50)),
        }

    def _normalize_group(data):
        if not isinstance(data, builtins.dict):
            return None
        gid = str(data.get("id") or "").strip()
        name = str(data.get("name") or "").strip()[:30]
        if not name:
            return None
        desc = str(data.get("description") or "").strip()[:GROUP_MAX_DESC_CHARS]
        mode = str(data.get("mode") or "round_robin").strip().lower()
        if mode not in GROUP_MODES:
            mode = "round_robin"
        members = []
        seen = set()
        raw_members = data.get("members")
        if isinstance(raw_members, builtins.list):
            for raw in raw_members:
                m = _group_normalize_member(raw)
                if not m:
                    continue
                key = m["card"] or ("name:" + m["name"])
                if key in seen:
                    continue
                seen.add(key)
                members.append(m)
                if len(members) >= GROUP_MAX_MEMBERS:
                    break
        if not gid:
            gid = "g_" + uuid.uuid4().hex[:10]
        return {
            "id": gid, "name": name, "description": desc, "mode": mode,
            "members": members,
            "created": str(data.get("created") or ""),
            "updated": str(data.get("updated") or ""),
        }

    def _read_group_file(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception:
            return None
        return _normalize_group(data)

    def _read_group(group_id):
        if not group_id:
            return None
        return _read_group_file(_group_path(group_id))

    def _write_group(group):
        path = _group_path(group["id"])
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(group, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    def get_groups():
        """返回全部群聊，按更新时间倒序。"""
        groups = []
        try:
            dirpath = get_groups_dir()
            for filename in os.listdir(dirpath):
                if not filename.lower().endswith(".json"):
                    continue
                g = _read_group_file(os.path.join(dirpath, filename))
                if g:
                    groups.append(g)
        except Exception:
            pass
        groups.sort(key=lambda g: g.get("updated") or "", reverse=True)
        return groups

    def delete_group(group_id):
        path = _group_path(group_id)
        try:
            if os.path.isfile(path):
                os.remove(path)
        except Exception as e:
            renpy.notify("删除群聊失败：" + str(e))
            return
        renpy.notify("已删除群聊；进行中的会话仍保留成员快照")
        renpy.restart_interaction()

    def copy_group_members(members):
        out = []
        for m in (members or []):
            if not isinstance(m, builtins.dict):
                continue
            item = _group_normalize_member(m)
            if item:
                out.append(item)
            if len(out) >= GROUP_MAX_MEMBERS:
                break
        return out

    def build_group_session_members(group):
        """把群聊定义展开为会话运行用的成员快照（从角色卡读取当前设定）。"""
        out = []
        if not isinstance(group, builtins.dict):
            return out
        for m in (group.get("members") or []):
            card_fn = str(m.get("card") or "")
            name = str(m.get("name") or "").strip()
            desc = ""
            if card_fn:
                try:
                    card = load_character_card(card_fn)
                    desc = card.get("description") or ""
                    if card.get("name"):
                        name = card["name"]
                except Exception:
                    desc = ""
            out.append({
                "card": card_fn,
                "name": name or "未命名",
                "description": desc,
                "muted": bool(m.get("muted", False)),
                "talkativeness": _group_clamp_talk(m.get("talkativeness", 50)),
            })
            if len(out) >= GROUP_MAX_MEMBERS:
                break
        return out

    # ------------------------------------------------------------------------
    # 群聊编辑状态辅助
    # ------------------------------------------------------------------------

    def build_group_editor_members(group=None):
        existing = {}
        if isinstance(group, builtins.dict):
            for m in (group.get("members") or []):
                if isinstance(m, builtins.dict) and m.get("card"):
                    existing[m["card"]] = m
        out = {}
        for card in get_character_cards():
            fn = card["filename"]
            old = existing.get(fn)
            out[fn] = {
                "selected": bool(old),
                "muted": bool(old.get("muted", False)) if old else False,
                "talk": _group_clamp_talk(old.get("talkativeness", 50)) if old else 50,
            }
        return out

    def _group_editor_selected_count(flags):
        if not isinstance(flags, builtins.dict):
            return 0
        return sum(
            1 for state in flags.values()
            if isinstance(state, builtins.dict) and state.get("selected")
        )

    def group_editor_toggle_member(flags, key):
        if not (isinstance(flags, builtins.dict) and isinstance(flags.get(key), builtins.dict)):
            return
        if flags[key].get("selected"):
            flags[key]["selected"] = False
        else:
            if _group_editor_selected_count(flags) >= GROUP_MAX_MEMBERS:
                renpy.notify("群聊最多 %d 位成员，请先取消一位已选角色。" % GROUP_MAX_MEMBERS)
                renpy.restart_interaction()
                return
            flags[key]["selected"] = True
        renpy.restart_interaction()

    def group_editor_toggle_mute(flags, key):
        if isinstance(flags, builtins.dict) and isinstance(flags.get(key), builtins.dict):
            flags[key]["muted"] = not bool(flags[key].get("muted"))
        renpy.restart_interaction()

    def group_editor_adjust_talk(flags, key, delta):
        if isinstance(flags, builtins.dict) and isinstance(flags.get(key), builtins.dict):
            flags[key]["talk"] = _group_clamp_talk(int(flags[key].get("talk", 50) or 50) + delta)
        renpy.restart_interaction()

    def save_group_from_editor(group_id, name, desc, mode, flags):
        clean_name = (name or "").strip()[:30]
        if not clean_name:
            renpy.notify("群聊名称不能为空")
            return
        clean_desc = (desc or "").strip()[:GROUP_MAX_DESC_CHARS]
        if mode not in GROUP_MODES:
            mode = "round_robin"
        cards = {}
        for card in get_character_cards():
            cards[card["filename"]] = card
        selected_keys = []
        if isinstance(flags, builtins.dict):
            selected_keys = [
                fn for fn, st in flags.items()
                if isinstance(st, builtins.dict) and st.get("selected")
            ]
        if len(selected_keys) > GROUP_MAX_MEMBERS:
            ## 不静默截断用户的勾选：先拒绝保存并提示，让玩家自己取消多余成员。
            renpy.notify("群聊最多 %d 位成员，请先取消部分已选角色后再保存。" % GROUP_MAX_MEMBERS)
            return
        members = []
        for fn in selected_keys:
            st = flags[fn]
            card = cards.get(fn)
            if not card:
                continue
            members.append({
                "card": fn,
                "name": card["name"],
                "muted": bool(st.get("muted", False)),
                "talkativeness": _group_clamp_talk(st.get("talk", 50)),
            })
        if not members:
            renpy.notify("请至少勾选一位成员角色")
            return
        existing = _read_group(group_id) if group_id else None
        gid = (existing or {}).get("id") or (group_id or ("g_" + uuid.uuid4().hex[:10]))
        group = {
            "id": gid,
            "name": clean_name,
            "description": clean_desc,
            "mode": mode,
            "members": members,
            "created": (existing or {}).get("created") or _group_now(),
            "updated": _group_now(),
        }
        try:
            _write_group(group)
        except Exception as e:
            renpy.notify("保存群聊失败：" + str(e))
            return
        applied = _apply_group_to_active_session(group)
        if applied:
            renpy.notify("群聊已保存并应用到当前群聊会话：%s" % clean_name)
        else:
            renpy.notify("群聊已保存：%s（%d 位成员）" % (clean_name, len(members)))
        ## 保存成功才关闭编辑弹窗；失败时保留弹窗，避免丢失已输入内容
        try:
            renpy.hide_screen("group_editor")
        except Exception:
            pass
        renpy.restart_interaction()

    def _apply_group_to_active_session(group):
        if not getattr(store, "is_group_chat", False):
            return False
        if (getattr(store, "group_id", "") or "") != group["id"]:
            return False
        store.group_name = group["name"]
        store.group_desc = group["description"]
        store.group_mode = group["mode"]
        store.group_members = build_group_session_members(group)
        ## 不再改写 persistent.system_prompt / character_name 等字段：
        ## 它们是单聊的提示词与角色卡身份，群聊场景只保存在 store.group_* 与会话 JSON 中。
        try:
            msgs = getattr(store, "messages", None)
            if msgs and isinstance(msgs[0], builtins.dict) and msgs[0].get("role") == "system":
                msgs[0]["content"] = _group_overview_text()
        except Exception:
            pass
        try:
            save_current_session()
        except Exception:
            pass
        return True

    def _group_overview_text():
        gname = getattr(store, "group_name", "") or "群聊"
        gdesc = (getattr(store, "group_desc", "") or "").strip()
        members = getattr(store, "group_members", []) or []
        names = [m.get("name") or "未命名" for m in members if isinstance(m, builtins.dict)]
        text = "【群聊】%s\n【成员】%s" % (gname, "、".join(names) if names else "（无）")
        if gdesc:
            text += "\n【场景】\n" + gdesc
        return text

    def group_active_members(members=None):
        src = getattr(store, "group_members", []) if members is None else members
        out = []
        for m in (src or []):
            if not isinstance(m, builtins.dict) or m.get("muted"):
                continue
            if m.get("name") or m.get("card"):
                out.append(m)
        return out

    def pick_group_speaker(explicit=None):
        """选择下一位发言者；manual 模式未指定时返回 None。"""
        members = group_active_members()
        if not members:
            return None
        if explicit:
            ex_card = ""
            ex_name = ""
            if isinstance(explicit, builtins.dict):
                ex_card = str(explicit.get("card") or "")
                ex_name = str(explicit.get("name") or "")
            else:
                ex_name = str(explicit)
            for m in members:
                if (ex_card and m.get("card") == ex_card) or (ex_name and m.get("name") == ex_name):
                    return m
            return None
        mode = getattr(store, "group_mode", "round_robin") or "round_robin"
        if mode == "manual":
            return None
        if mode == "random":
            weights = []
            for m in members:
                try:
                    weights.append(max(1, int(m.get("talkativeness", 50))))
                except Exception:
                    weights.append(50)
            try:
                return random.choices(members, weights=weights, k=1)[0]
            except Exception:
                return random.choice(members)
        last_name = ""
        last_card = ""
        for m in reversed(getattr(store, "messages", []) or []):
            if not isinstance(m, builtins.dict):
                continue
            if m.get("role") != "assistant" or m.get("_auto"):
                continue
            if is_error_assistant_msg(m):
                continue
            last_name = m.get("speaker") or ""
            last_card = m.get("speaker_card") or ""
            if last_name or last_card:
                break
        if last_name or last_card:
            for i, m in enumerate(members):
                if last_card and m.get("card") == last_card:
                    return members[(i + 1) % len(members)]
                if not last_card and last_name and m.get("name") == last_name:
                    return members[(i + 1) % len(members)]
        all_members = getattr(store, "group_members", []) or []
        if all_members:
            try:
                idx = int(getattr(store, "group_turn_index", 0) or 0) % len(all_members)
            except Exception:
                idx = 0
            for step in range(len(all_members)):
                cand = all_members[(idx + step) % len(all_members)]
                if not cand.get("muted"):
                    return cand
        return members[0]

    def enter_group_chat(group_id, auto_start=True):
        """进入指定群聊：保存当前会话，创建新的群聊会话并让第一位成员开场。
        界面按钮动作，始终返回 None（避免结束调用它的 call screen）。"""
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        group = _read_group(group_id)
        if not group:
            renpy.notify("找不到群聊")
            return
        members = build_group_session_members(group)
        if not members:
            renpy.notify("群聊里还没有成员角色，请先编辑群聊并勾选角色卡")
            return
        try:
            if (persistent.current_session_id or "") and getattr(store, "messages", None):
                save_current_session()
        except Exception:
            pass
        store.is_group_chat = True
        try:
            store.active_persona_description = get_current_persona_description()
        except Exception:
            pass
        store.group_id = group["id"]
        store.group_name = group["name"]
        store.group_desc = group["description"]
        store.group_mode = group["mode"]
        store.group_members = members
        store.group_turn_index = 0
        store.generating_speaker = None
        ## 群聊不覆盖 persistent.system_prompt / character_name / 角色卡字段，
        ## 否则玩家为单聊准备的提示词与角色卡身份会被群聊场景冲掉。
        store.messages = [{"role": "system", "content": _group_overview_text()}]
        store.memory_summary = ""
        store.memory_summary_count = 0
        store.memory_summary_updated = ""
        store.memory_summary_error = ""
        store.pending_swipe = None
        store.is_thinking = False
        store.is_streaming = False
        store.cancel_generation = False
        store.is_summarizing = False
        rec = start_new_session()
        if not rec:
            renpy.restart_interaction()
            return
        renpy.notify("已进入群聊：%s（%d 位成员）" % (group["name"], len(members)))
        renpy.restart_interaction()
        if auto_start and group_active_members():
            start_group_reply()

    def start_group_reply(explicit=None):
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return False
        if not getattr(store, "is_group_chat", False):
            return False
        members = group_active_members()
        if not members:
            renpy.notify("群聊中没有可发言的成员（全部静音或为空）")
            return False
        speaker = pick_group_speaker(explicit)
        if speaker is None:
            if not explicit and (getattr(store, "group_mode", "") or "") == "manual":
                renpy.notify("手动模式：请点击上方成员名，指定下一位发言者")
            else:
                renpy.notify("找不到可发言的成员")
            return False
        store.generating_speaker = {
            "name": speaker.get("name") or "成员",
            "card": speaker.get("card") or "",
        }
        ## 不在请求发出前推进 group_turn_index：首轮若在首字前失败，用户直接
        ## 发送新消息而不是点重试时，不应跳过还没成功发过言的成员。
        try:
            msgs = getattr(store, "messages", None)
            if msgs and isinstance(msgs[0], builtins.dict) and msgs[0].get("role") == "system":
                msgs[0]["content"] = _group_overview_text()
        except Exception:
            pass
        store.cancel_generation = False
        store.is_streaming = False
        store.pending_swipe = None
        store.is_thinking = True
        try:
            save_current_session()
        except Exception:
            pass
        launch_llm_thread()
        renpy.restart_interaction()
        return True

    def group_note_speaker_spoke(name, card):
        """只在成员真正产出首个正文片段后推进轮询索引。

        start_group_reply 不再预先把索引推到下一位：首轮在首字前失败时，
        玩家直接发新消息应当仍从原成员开始，而不是跳过 TA。
        """
        try:
            full = list(getattr(store, "group_members", []) or [])
            for i, m in enumerate(full):
                if m.get("card") == card and m.get("name") == name:
                    store.group_turn_index = (i + 1) % max(1, len(full))
                    return
        except Exception:
            pass

    def group_speak_as(card="", name=""):
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        ## 界面按钮动作：必须返回 None。Ren'Py 的 Function 动作一旦返回非 None，
        ## 会直接结束当前 call screen 并把返回值写进 _return，导致聊天循环崩溃。
        start_group_reply(explicit={"card": card or "", "name": name or ""})

    def _find_group_member(name, card, members=None):
        src = members if members is not None else (getattr(store, "group_members", []) or [])
        for m in src:
            if not isinstance(m, builtins.dict):
                continue
            if card and m.get("card") == card:
                return m
        for m in src:
            if isinstance(m, builtins.dict) and name and m.get("name") == name:
                return m
        return None

    def _group_speaker_info(speaker=None):
        if isinstance(speaker, builtins.dict) and speaker:
            return speaker.get("name") or "", speaker.get("card") or ""
        sp = getattr(store, "generating_speaker", None)
        if isinstance(sp, builtins.dict) and sp:
            return sp.get("name") or "", sp.get("card") or ""
        for m in reversed(getattr(store, "messages", []) or []):
            if not (isinstance(m, builtins.dict) and m.get("role") == "assistant" and not m.get("_auto")):
                continue
            if is_error_assistant_msg(m):
                # 错误气泡不是成员发言：优先采用气泡记录的预定发言者（重试时由他发言）；
                # 旧会话没有记录则跳过，绝不把“系统”当成角色。
                nm = m.get("intent_speaker") or ""
                cd = m.get("intent_speaker_card") or ""
                if nm or cd:
                    return nm, cd
                continue
            nm = m.get("speaker") or ""
            cd = m.get("speaker_card") or ""
            if nm or cd:
                return nm, cd
        active = group_active_members()
        if active:
            return active[0].get("name") or "", active[0].get("card") or ""
        return (getattr(store, "group_name", "") or "成员"), ""

    def build_group_api_messages(messages=None, speaker=None, return_meta=False):
        """为群聊当前发言者组装本次发往 API 的消息列表。"""
        msgs = messages if messages is not None else (getattr(store, "messages", []) or [])
        members = getattr(store, "group_members", []) or []
        gname = getattr(store, "group_name", "") or "群聊"
        gdesc = (getattr(store, "group_desc", "") or "").strip()
        user = getattr(store, "player_name", "") or "冒险者"
        sp_name, sp_card = _group_speaker_info(speaker)
        sp_member = _find_group_member(sp_name, sp_card, members)
        ## 优先使用会话里的成员快照（保证旧会话的角色设定稳定、不被之后的角色卡编辑影响）；
        ## 只有快照缺失（旧会话 / 旧数据）时才回退去读角色卡文件。
        sp_desc = ((sp_member or {}).get("description") or "").strip()
        if not sp_desc and sp_card:
            try:
                card = load_character_card(sp_card)
                sp_desc = (card.get("description") or "").strip()
                if not sp_name and card.get("name"):
                    sp_name = card["name"]
            except Exception:
                sp_desc = ""
        if not sp_name:
            sp_name = (sp_member or {}).get("name") or gname
        parts = []
        scene = "【群聊场景】\n群聊名称：%s" % gname
        if gdesc:
            scene += "\n" + render_macros(gdesc, user, sp_name, messages=msgs)
        parts.append(scene)
        member_lines = []
        for m in members:
            if not isinstance(m, builtins.dict):
                continue
            suffix = "（静音，不发言）" if m.get("muted") else ""
            member_lines.append("- %s%s" % (m.get("name") or "未命名", suffix))
        parts.append("【群成员】\n" + "\n".join(member_lines) + "\n当前轮到你（%s）发言。" % sp_name)
        parts.append(
            "【你的身份】\n你现在扮演「%s」。请严格按以下角色设定说话与行动，不要把设定原样复述给玩家：\n%s"
            % (sp_name, (render_macros(sp_desc, user, sp_name, messages=msgs) if sp_desc else "") or "（未提供角色设定，请依据名字与上下文合理扮演。）")
        )
        try:
            persona_desc = (getattr(store, "active_persona_description", "") or "").strip()
        except Exception:
            persona_desc = ""
        if persona_desc:
            parts.append("【玩家设定】\n" + render_macros(persona_desc, user, sp_name, messages=msgs))
        parts.append(
            "【群聊规则】\n"
            "1. 只以「%s」的身份发言，只写 %s 自己的台词、动作与心理；不要替玩家或其他角色说话、行动或下结论。\n"
            "2. 直接输出发言正文，不要加「%s：」之类的前缀，也不要输出角色名标题。\n"
            "3. 紧扣上一条消息自然接续，不重复别人已经说过的内容；可以回应其他角色，但把她们的后续反应留给她们自己。\n"
            "4. 保持角色设定与既有剧情一致。" % (sp_name, sp_name, sp_name)
        )
        try:
            wi_block = build_world_info_block(msgs, sp_name)
        except Exception:
            wi_block = ""
        if wi_block:
            parts.append(wi_block)
        summary_active = False
        summary_covers = False
        summary_text = ""
        summary_count = 0
        if msgs is getattr(store, "messages", None):
            summary_text = (getattr(store, "memory_summary", "") or "").strip()
            if summary_text:
                ## 摘要非空即注入（短对话覆盖条数可能为 0：只注入不跳过早期消息）
                summary_active = True
                try:
                    summary_count = int(getattr(store, "memory_summary_count", 0) or 0)
                except Exception:
                    summary_count = 0
                summary_covers = summary_count > 0
        if summary_active:
            try:
                mem_block = build_memory_summary_block(summary_text, char_name=sp_name)
            except Exception:
                mem_block = ""
            if mem_block:
                parts.append(mem_block)
        system_content = "\n\n".join(parts).strip()
        start_index = 1 if (msgs and isinstance(msgs[0], builtins.dict) and msgs[0].get("role") == "system") else 0
        ## 错误提示气泡只用于界面展示：先排除，再按摘要覆盖条数跳过早期消息，
        ## 否则错误气泡会占用摘要名次，导致多跳过真实对话。
        raw = [m for m in msgs[start_index:]
               if isinstance(m, builtins.dict) and not is_error_assistant_msg(m)]
        if summary_covers:
            skipped = 0
            remaining = []
            for m in raw:
                if skipped < summary_count and m.get("role") in ("user", "assistant") and not m.get("_auto"):
                    skipped += 1
                    continue
                remaining.append(m)
            raw = remaining
        formatted = []
        for m in raw:
            if m.get("_auto"):
                continue
            role = m.get("role")
            content = m.get("content") or ""
            if role == "user":
                formatted.append({"role": "user", "content": "%s：%s" % (user, content)})
            elif role == "assistant":
                spk = m.get("speaker") or sp_name or "成员"
                formatted.append({"role": "assistant", "content": "%s：%s" % (spk, content)})
        trimmed = False
        try:
            limit = get_history_limit()
        except Exception:
            limit = 0
        if limit > 0 and len(formatted) > limit:
            formatted = formatted[-limit:]
            trimmed = True
        try:
            cue = GROUP_NEXT_CUE_TEMPLATE % (sp_name, sp_name)
            ## 为结尾的“现在轮到 X”提示预留完整消息成本；否则预算会在
            ## 追加 cue 之后被悄悄突破（cue 是在 fit_history_to_budget 之后加的）。
            fixed = message_tokens({"role": "system", "content": system_content}) + message_tokens({"role": "user", "content": cue})
            formatted, dropped = fit_history_to_budget(formatted, get_prompt_token_budget() - fixed)
            if dropped > 0:
                trimmed = True
        except Exception:
            pass
        if (trimmed or summary_covers) and formatted:
            while formatted and formatted[0].get("role") == "assistant":
                formatted.pop(0)
        sent_dialog = len(formatted)
        cue = GROUP_NEXT_CUE_TEMPLATE % (sp_name, sp_name)
        if formatted and formatted[-1].get("role") == "user":
            formatted[-1]["content"] = (formatted[-1].get("content") or "") + "\n\n" + cue
        else:
            formatted.append({"role": "user", "content": cue})
        out = [{"role": "system", "content": system_content}]
        out.extend(formatted)
        if return_meta:
            return out, {"injected": 0, "injected_non_system": 0, "sent_dialog": sent_dialog}
        return out


## ---------------------------------------------------------------------------
## 群聊管理界面
## ---------------------------------------------------------------------------

screen group_manager(entry_mode=False):
    modal True
    zorder 190

    add "#161616"

    $ groups = get_groups()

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

            text "群聊" color "#4caf50" size 36 bold True
            text "群聊让多张角色卡同处一个场景：按轮询 / 随机（健谈度）/ 手动指定发言；每位成员保留自己的角色设定。" color "#aaaaaa" size 17

            fixed:
                xfill True
                ysize 40
                text ("群聊库 / " + str(len(groups)) + " 个") color "#bdbdbd" size 18 xalign 0.0 yalign 0.5
                hbox:
                    spacing 18
                    xalign 1.0
                    yalign 0.5
                    textbutton "新建群聊":
                        text_size 19
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action Show("group_editor", group_id="")
                    textbutton "角色卡":
                        text_size 19
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action Show("character_card_library")

            frame:
                background "#2a2a2a"
                xfill True
                ysize 510
                xpadding 14
                ypadding 10

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 486

                    vbox:
                        spacing 10
                        xfill True

                        if not groups:
                            text "还没有群聊。\n\n点击「新建群聊」，勾选参与群聊的角色卡（建议 2 位以上）即可开始多人同场对话。\n软件不内置任何群聊或角色卡。" color "#8a8a8a" size 20 line_spacing 6
                        else:
                            for grp in groups:
                                $ _mnames = "、".join([(m.get("name") or "未命名") + ("（静音）" if m.get("muted") else "") for m in grp["members"]])
                                $ _preview = (grp.get("description") or "").replace("\n", " ").strip()
                                frame:
                                    background "#242424"
                                    xfill True
                                    xpadding 14
                                    ypadding 10

                                    hbox:
                                        spacing 14
                                        vbox:
                                            xsize 820
                                            spacing 3
                                            hbox:
                                                spacing 10
                                                text escape_ui_text(grp["name"]) color "#ffffff" size 20 bold True substitute False
                                                if getattr(store, "is_group_chat", False) and (getattr(store, "group_id", "") or "") == grp["id"]:
                                                    text "当前" color "#bdbdbd" size 14 yalign 0.5
                                            text escape_ui_text("模式：" + GROUP_MODES_SHORT.get(grp["mode"], grp["mode"]) + " / " + str(len(grp["members"])) + " 位成员：" + _mnames) color "#b5b5b5" size 14 substitute False
                                            $ _scene_line = ("场景：" + _preview[:40] + ("…" if len(_preview) > 40 else "")) if _preview else "场景：未填写（可只靠角色卡互动）"
                                            text escape_ui_text(_scene_line) color "#888888" size 14 substitute False
                                            text escape_ui_text("更新：" + str(grp.get("updated") or "")) color "#777777" size 13 substitute False

                                        vbox:
                                            yalign 0.5
                                            hbox:
                                                spacing 12
                                                $ _enter = [Function(enter_group_chat, grp["id"]), Hide("group_manager")]
                                                if entry_mode:
                                                    $ _enter.append(Return("__group_entered__"))
                                                textbutton "进入群聊":
                                                    text_size 19
                                                    text_color "#4caf50"
                                                    text_hover_color "#ffffff"
                                                    action _enter
                                                textbutton "编辑":
                                                    text_size 19
                                                    text_color "#bdbdbd"
                                                    text_hover_color "#ffffff"
                                                    action Show("group_editor", group_id=grp["id"])
                                                textbutton "删除":
                                                    text_size 19
                                                    text_color "#e57373"
                                                    text_hover_color "#ffffff"
                                                    action Function(delete_group, grp["id"])

            fixed:
                xfill True
                ysize 40
                text "群聊保存在本机用户数据目录 groups/ 下；进行中的会话保存成员快照。" color "#888888" size 14 xalign 0.0 yalign 0.5
                if entry_mode:
                    textbutton "关闭":
                        text_size 22
                        text_color "#ffffff"
                        text_hover_color "#4caf50"
                        xalign 1.0
                        yalign 0.5
                        action Return(None)
                else:
                    textbutton "关闭":
                        text_size 22
                        text_color "#ffffff"
                        text_hover_color "#4caf50"
                        xalign 1.0
                        yalign 0.5
                        action Hide("group_manager")


## ---------------------------------------------------------------------------
## 群聊编辑界面
## ---------------------------------------------------------------------------

screen group_editor(group_id=""):
    modal True
    zorder 210

    add "#121212"

    $ cards = get_character_cards()

    default g_name = ((_read_group(group_id) or {}).get("name", "") if group_id else "")
    default g_desc = ((_read_group(group_id) or {}).get("description", "") if group_id else "")
    default g_mode = ((_read_group(group_id) or {}).get("mode", "round_robin") if group_id else "round_robin")
    default g_members = build_group_editor_members(_read_group(group_id) if group_id else None)
    default g_name_value = ScreenVariableInputValue("g_name")
    default g_desc_value = ScreenVariableInputValue("g_desc")
    $ g_selected_count = _group_editor_selected_count(g_members)

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1240
        background "#1e1e1e"
        xpadding 36
        ypadding 22

        vbox:
            spacing 8
            xsize 1168

            text ("编辑群聊" if group_id else "新建群聊") color "#4caf50" size 32 bold True
            text "填写群聊名称、场景设定，勾选参与成员并设置发言模式；成员保留各自角色卡里的设定与头像。" color "#aaaaaa" size 17

            text "群聊名称（必填）" color "#bdbdbd" size 18
            frame:
                background "#2a2a2a"
                xfill True
                ysize 44
                xpadding 10
                ypadding 4
                button:
                    style "st_input_focus_button"
                    xfill True
                    ysize 36
                    xpadding 8
                    ypadding 4
                    key_events True
                    action g_name_value.Enable()
                    input:
                        value g_name_value
                        xsize 1120
                        color "#ffffff"
                        size 20
                        copypaste True
                        yalign 0.5

            text "场景 / 群聊规则（可选，支持多行）" color "#bdbdbd" size 18
            frame:
                background "#2a2a2a"
                xfill True
                ysize 136
                xpadding 10
                ypadding 8
                button:
                    style "st_input_focus_button"
                    xfill True
                    ysize 120
                    xpadding 8
                    ypadding 4
                    key_events True
                    action g_desc_value.Enable()
                    viewport:
                        mousewheel True
                        draggable True
                        scrollbars "vertical"
                        xfill True
                        ysize 112
                        vbox:
                            xsize 1080
                            input:
                                value g_desc_value
                                xsize 1080
                                color "#ffffff"
                                size 19
                                line_spacing 3
                                multiline True
                                copypaste True

            hbox:
                spacing 14
                yalign 0.5
                text "发言模式：" color "#bdbdbd" size 18 yalign 0.5
                for _mk in ("round_robin", "random", "manual"):
                    textbutton GROUP_MODES.get(_mk, _mk):
                        text_size 18
                        text_color ("#4caf50" if g_mode == _mk else "#888888")
                        text_hover_color "#ffffff"
                        action SetScreenVariable("g_mode", _mk)

            fixed:
                xfill True
                ysize 28
                text ("成员（勾选参与群聊的角色卡；可设置静音与健谈度，最多 %d 位）" % GROUP_MAX_MEMBERS) color "#bdbdbd" size 18 yalign 0.5
                text "已选 %d / %d" % (g_selected_count, GROUP_MAX_MEMBERS) color ("#8fd694" if g_selected_count < GROUP_MAX_MEMBERS else "#e0b252") size 18 bold True xalign 1.0 yalign 0.5
            frame:
                background "#2a2a2a"
                xfill True
                ysize 220
                xpadding 10
                ypadding 8

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 200

                    vbox:
                        spacing 6
                        xfill True

                        if not cards:
                            text "角色卡库为空。请先关闭本窗口，在「角色卡」中新建或导入角色卡。" color "#8a8a8a" size 19
                        else:
                            for card in cards:
                                $ _fn = card["filename"]
                                $ _st = g_members.get(_fn) or {"selected": False, "muted": False, "talk": 50}
                                $ _dprev = (card.get("description") or "").replace("\n", " ").strip()
                                frame:
                                    background "#1f1f1f"
                                    xfill True
                                    xpadding 8
                                    ypadding 6

                                    hbox:
                                        spacing 10
                                        yalign 0.5
                                        textbutton ("已选" if _st.get("selected") else "选择"):
                                            text_size 16
                                            text_color ("#4caf50" if _st.get("selected") else "#bdbdbd")
                                            text_hover_color "#ffffff"
                                            sensitive ((not _st.get("selected") and g_selected_count < GROUP_MAX_MEMBERS) or _st.get("selected"))
                                            action Function(group_editor_toggle_member, g_members, _fn)

                                        fixed:
                                            xysize (36, 36)
                                            yalign 0.5
                                            $ _cav = get_character_avatar_displayable(_fn, 36)
                                            if _cav is not None:
                                                add _cav
                                            else:
                                                add "ui/avatar_ai.png"
                                                text escape_ui_text((card["name"] or "A").strip()[:1] or "A") style "st_avatar_text" xalign 0.5 yalign 0.5 substitute False

                                        vbox:
                                            xsize 420
                                            yalign 0.5
                                            spacing 2
                                            text escape_ui_text(card["name"]) color ("#ffffff" if _st.get("selected") else "#9a9a9a") size 18 bold True substitute False
                                            $ _dline = _dprev[:30] + ("…" if len(_dprev) > 30 else "")
                                            text escape_ui_text(_dline) color "#8a8a8a" size 13 substitute False

                                        if _st.get("selected"):
                                            hbox:
                                                spacing 8
                                                yalign 0.5
                                                textbutton ("静音中" if _st.get("muted") else "静音"):
                                                    text_size 15
                                                    text_color ("#e57373" if _st.get("muted") else "#bdbdbd")
                                                    text_hover_color "#ffffff"
                                                    action Function(group_editor_toggle_mute, g_members, _fn)
                                                text "健谈度" color "#9a9a9a" size 14 yalign 0.5
                                                textbutton "-":
                                                    text_size 17
                                                    text_color "#bdbdbd"
                                                    text_hover_color "#ffffff"
                                                    action Function(group_editor_adjust_talk, g_members, _fn, -10)
                                                text str(_st.get("talk", 50)) color "#ffffff" size 16 xminimum 34 text_align 0.5 yalign 0.5
                                                textbutton "+":
                                                    text_size 17
                                                    text_color "#bdbdbd"
                                                    text_hover_color "#ffffff"
                                                    action Function(group_editor_adjust_talk, g_members, _fn, 10)

            hbox:
                spacing 36
                xalign 0.5
                textbutton "保存":
                    text_size 24
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action Function(save_group_from_editor, group_id, g_name, g_desc, g_mode, g_members)
                textbutton "取消":
                    text_size 24
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Hide("group_editor")
