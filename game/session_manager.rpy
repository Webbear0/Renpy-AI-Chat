## ============================================================================
## session_manager.rpy — 多会话存储、切换、分支与界面
## ============================================================================
## 每个会话保存为 config.savedir/chat_sessions/<id>.json：
##   id / title / custom_title / created / updated / messages /
##   player_name / persona_id / prompt / prompt_source /
##   character_name / character_first_message / character_card_file
## ============================================================================

default persistent.current_session_id = ""


init python:
    import builtins
    import json
    import os
    import re
    import tempfile
    import time
    import uuid

    def get_sessions_dir():
        dirpath = os.path.join(config.savedir, "chat_sessions")
        os.makedirs(dirpath, exist_ok=True)
        return dirpath

    def _session_path(session_id):
        return os.path.join(get_sessions_dir(), sanitize_filename(session_id, "session.json") + ".json")

    def _now_text():
        return time.strftime("%Y-%m-%d %H:%M:%S")

    def copy_messages(messages):
        """深拷贝消息列表（含候选回复字段），用于会话保存 / 载入 / 分支。"""
        out = []
        for m in (messages or []):
            if not isinstance(m, builtins.dict):
                continue
            role = m.get("role") or "user"
            item = {"role": role, "content": m.get("content") or ""}
            if m.get("_auto"):
                item["_auto"] = True
            if m.get("speaker"):
                item["speaker"] = str(m.get("speaker"))
            if m.get("speaker_card"):
                item["speaker_card"] = str(m.get("speaker_card"))
            # 群聊错误气泡上的“本轮预定发言者”：随会话保存，重载后仍能正确重试
            if m.get("intent_speaker"):
                item["intent_speaker"] = str(m.get("intent_speaker"))
            if m.get("intent_speaker_card"):
                item["intent_speaker_card"] = str(m.get("intent_speaker_card"))
            # 群聊错误气泡标记“失败的是一个新回合”：重新生成时不替换上一条助手回复
            if m.get("fresh_turn"):
                item["fresh_turn"] = True
            if "is_error" in m:
                item["is_error"] = bool(m.get("is_error"))
            cands = m.get("candidates")
            if isinstance(cands, builtins.list) and cands:
                copied = [str(c) for c in cands]
                try:
                    idx = int(m.get("cand_index", 0))
                except Exception:
                    idx = 0
                idx = max(0, min(idx, len(copied) - 1))
                item["candidates"] = copied
                item["cand_index"] = idx
                item["content"] = copied[idx]
            out.append(item)
        return out

    def _session_int(value, default=0):
        try:
            return int(value)
        except Exception:
            return default

    def _normalize_session_record_data(data, fallback_id=""):
        if not isinstance(data, builtins.dict):
            return None
        raw_messages = data.get("messages")
        if not isinstance(raw_messages, builtins.list):
            return None
        msgs = copy_messages(raw_messages)
        if not msgs:
            return None
        return {
            "id": str(data.get("id") or fallback_id or ("s_" + uuid.uuid4().hex[:12])),
            "title": str(data.get("title") or "新对话"),
            "custom_title": bool(data.get("custom_title", False)),
            "created": str(data.get("created") or ""),
            "updated": str(data.get("updated") or ""),
            "messages": msgs,
            "player_name": str(data.get("player_name") or "冒险者"),
            "persona_id": str(data.get("persona_id") or "default"),
            "persona_description": str(data.get("persona_description") or ""),
            "persona_description_present": ("persona_description" in data),
            "prompt": str(data.get("prompt") or ""),
            "prompt_source": str(data.get("prompt_source") or ""),
            "character_name": str(data.get("character_name") or "AI"),
            "character_first_message": str(data.get("character_first_message") or ""),
            "character_card_file": str(data.get("character_card_file") or ""),
            "character_post_history_instructions": str(data.get("character_post_history_instructions") or ""),
            "memory_summary": str(data.get("memory_summary") or ""),
            "memory_summary_count": max(0, _session_int(data.get("memory_summary_count", 0), 0)),
            "memory_summary_updated": str(data.get("memory_summary_updated") or ""),
            "is_group": bool(data.get("is_group", False)),
            "group_id": str(data.get("group_id") or ""),
            "group_name": str(data.get("group_name") or ""),
            "group_desc": str(data.get("group_desc") or ""),
            "group_mode": str(data.get("group_mode") or "round_robin"),
            "group_members": copy_group_members(data.get("group_members") if isinstance(data.get("group_members"), builtins.list) else []),
            "group_turn_index": max(0, _session_int(data.get("group_turn_index", 0), 0)),
            "group_auto_reply": bool(data.get("group_auto_reply", False)),
            "group_auto_limit": _group_clamp_auto_limit(data.get("group_auto_limit", GROUP_AUTO_LIMIT_DEFAULT)),
        }

    def _read_session_record(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception:
            return None
        return _normalize_session_record_data(data, os.path.splitext(os.path.basename(path))[0])

    def _write_session_record(record):
        path = _session_path(record["id"])
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(record, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        # 写入后让标题缓存失效，避免依赖文件时间戳精度
        try:
            _SESSION_TITLE_CACHE.pop(record["id"], None)
        except Exception:
            pass

    def _all_session_records():
        records = []
        try:
            dirpath = get_sessions_dir()
            for filename in os.listdir(dirpath):
                if filename.lower().endswith(".tmp"):
                    continue
                if not filename.lower().endswith(".json"):
                    continue
                rec = _read_session_record(os.path.join(dirpath, filename))
                if rec:
                    records.append(rec)
        except Exception:
            pass
        records.sort(key=lambda r: r.get("updated") or "", reverse=True)
        return records

    def list_chat_sessions():
        """会话列表摘要，供会话管理界面显示。"""
        out = []
        active_id = persistent.current_session_id or ""
        for rec in _all_session_records():
            preview = ""
            for m in reversed(rec["messages"]):
                if is_dialog_visible_msg(m):
                    text = re.sub(r"\s+", " ", m.get("content") or "").strip()
                    if text:
                        preview = text[:40] + ("…" if len(text) > 40 else "")
                        break
            count = sum(1 for m in rec["messages"] if is_dialog_visible_msg(m))
            out.append({
                "id": rec["id"],
                "title": rec["title"],
                "updated": rec["updated"],
                "created": rec["created"],
                "message_count": count,
                "character_name": (rec["group_name"] or "群聊") if rec.get("is_group") else rec["character_name"],
                "preview": preview,
                "is_active": rec["id"] == active_id,
                "has_summary": bool(rec["memory_summary"].strip()),
                "is_group": bool(rec.get("is_group")),
            })
        return out

    def _default_session_title():
        existing = set(r["title"] for r in _all_session_records())
        base = "新对话"
        if base not in existing:
            return base
        index = 2
        while ("%s %d" % (base, index)) in existing:
            index += 1
        return "%s %d" % (base, index)

    def _auto_session_title(title, messages):
        """未自定义且仍是“新对话”样式时，用第一条可见玩家消息做标题。"""
        if not (title or "").startswith("新对话"):
            return title
        for m in messages or []:
            if m.get("role") == "user" and not m.get("_auto"):
                text = re.sub(r"\s+", " ", m.get("content") or "").strip()
                if text:
                    text = text[:18] + ("…" if len(text) > 18 else "")
                    return text
        return title

    def _build_session_record(session_id, title, custom_title, created, messages):
        now = _now_text()
        rec_messages = copy_messages(messages if messages is not None else getattr(store, "messages", []))
        if not custom_title:
            title = _auto_session_title(title or "新对话", rec_messages)
        active_prompt = getattr(store, "active_system_prompt", None)
        if active_prompt is None:
            active_prompt = persistent.system_prompt or ""
        active_source = getattr(store, "active_prompt_source", None)
        if active_source is None:
            active_source = persistent.prompt_source or ""
        return {
            "id": session_id,
            "title": (title or "新对话")[:40],
            "custom_title": bool(custom_title),
            "created": created or now,
            "updated": now,
            "messages": rec_messages,
            "player_name": getattr(store, "player_name", "") or "冒险者",
            "persona_id": persistent.current_persona_id or "default",
            "persona_description": getattr(store, "active_persona_description", "") or "",
            "prompt": active_prompt or "",
            "prompt_source": active_source or "",
            "character_name": persistent.character_name or "AI",
            "character_first_message": persistent.character_first_message or "",
            "character_card_file": persistent.character_card_file or "",
            "character_post_history_instructions": getattr(persistent, "character_post_history_instructions", "") or "",
            "memory_summary": getattr(store, "memory_summary", "") or "",
            "memory_summary_count": max(0, _session_int(getattr(store, "memory_summary_count", 0), 0)),
            "memory_summary_updated": getattr(store, "memory_summary_updated", "") or "",
            "is_group": bool(getattr(store, "is_group_chat", False)),
            "group_id": getattr(store, "group_id", "") or "",
            "group_name": getattr(store, "group_name", "") or "",
            "group_desc": getattr(store, "group_desc", "") or "",
            "group_mode": getattr(store, "group_mode", "round_robin") or "round_robin",
            "group_members": copy_group_members(getattr(store, "group_members", []) or []),
            "group_turn_index": max(0, _session_int(getattr(store, "group_turn_index", 0), 0)),
            "group_auto_reply": bool(getattr(store, "group_auto_reply", False)),
            "group_auto_limit": _group_clamp_auto_limit(getattr(store, "group_auto_limit", GROUP_AUTO_LIMIT_DEFAULT)),
        }

    def start_new_session():
        """为当前对话创建新的会话记录，并设为当前会话。"""
        title = _default_session_title()
        sid = "s_" + uuid.uuid4().hex[:12]
        rec = _build_session_record(sid, title, False, _now_text(), getattr(store, "messages", []))
        ## 先清掉旧 id：写入失败时后续 save 绝不能把新状态写进旧会话文件。
        ## （旧会话文件本身仍在磁盘上，不会丢。）
        persistent.current_session_id = ""
        try:
            _write_session_record(rec)
        except Exception as e:
            renpy.notify("创建会话失败：" + str(e))
            return None
        persistent.current_session_id = sid
        return rec

    def save_current_session():
        """把当前 messages / 提示词 / 角色卡 / 人设写入当前会话文件。"""
        sid = persistent.current_session_id or ""
        if not sid:
            return start_new_session()

        path = _session_path(sid)
        existing = _read_session_record(path) if os.path.isfile(path) else None
        if existing:
            title = existing["title"]
            custom_title = existing["custom_title"]
            created = existing["created"]
        else:
            title = _default_session_title()
            custom_title = False
            created = _now_text()

        rec = _build_session_record(sid, title, custom_title, created, getattr(store, "messages", []))
        try:
            _write_session_record(rec)
        except Exception as e:
            renpy.notify("保存会话失败：" + str(e))
        return rec

    # 当前会话标题缓存：chat_ui 每次重绘都会读取标题，不能每次都解析整份会话 JSON。
    # key: 会话 id；value: ((mtime_ns, size), title, checked_at)
    # 同一会话 1 秒内直接命中，不必每帧 os.stat；写会话时会清掉对应缓存。
    _SESSION_TITLE_CACHE = {}
    _SESSION_TITLE_TTL = 1.0

    def get_current_session_title():
        sid = persistent.current_session_id or ""
        if not sid:
            return "新对话"
        cached = _SESSION_TITLE_CACHE.get(sid)
        now = time.monotonic()
        if cached and len(cached) >= 3 and (now - cached[2]) < _SESSION_TITLE_TTL:
            return cached[1]
        path = _session_path(sid)
        try:
            st = os.stat(path)
        except OSError:
            _SESSION_TITLE_CACHE.pop(sid, None)
            return "新对话"
        key = (st.st_mtime_ns, st.st_size)
        if cached and cached[0] == key:
            _SESSION_TITLE_CACHE[sid] = (key, cached[1], now)
            return cached[1]
        rec = _read_session_record(path)
        if rec:
            _SESSION_TITLE_CACHE[sid] = (key, rec["title"], now)
            return rec["title"]
        return "新对话"

    def rename_current_session(new_title):
        title = (new_title or "").strip()[:30]
        if not title:
            renpy.notify("会话标题不能为空")
            return
        if not (persistent.current_session_id or ""):
            renpy.notify("当前没有可重命名的会话（已删除的会话不会自动恢复）")
            return
        rec = save_current_session()
        if not rec:
            return
        rec["title"] = title
        rec["custom_title"] = True
        try:
            _write_session_record(rec)
        except Exception as e:
            renpy.notify("重命名失败：" + str(e))
            return
        renpy.notify("会话标题已更新")
        renpy.restart_interaction()

    def load_chat_session(session_id):
        """载入会话：恢复消息、玩家名、提示词、角色卡与人设快照。"""
        ## 生成 / 整理记忆期间禁止切换会话：后台线程仍在写当前 messages，切换会造成串台
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        ## 切换前先把当前会话落盘，避免“应用提示词 / 切换人设”后的内存改动
        ## 被随后的 load 直接覆盖掉。当前会话已被删除（id 为空）时不要复活它。
        if (persistent.current_session_id or "") and getattr(store, "messages", None):
            save_current_session()
        rec = _read_session_record(_session_path(session_id))
        if not rec:
            renpy.notify("读取会话失败")
            return
        store.messages = copy_messages(rec["messages"])
        store.player_name = rec["player_name"] or "冒险者"
        if rec.get("is_group"):
            store.is_group_chat = True
            store.group_id = rec["group_id"]
            store.group_name = rec["group_name"]
            store.group_desc = rec["group_desc"]
            store.group_mode = rec["group_mode"]
            store.group_members = copy_group_members(rec["group_members"])
            store.group_turn_index = rec["group_turn_index"]
            store.group_auto_reply = rec["group_auto_reply"]
            store.group_auto_limit = rec["group_auto_limit"]
            store.group_auto_remaining = 0
            store.group_auto_pending = False
            ## 群聊会话只恢复群聊状态；不要用群聊场景覆盖 persistent 里的单聊
            ## System Prompt / 角色卡身份，避免切回单聊时提示词丢失。
        else:
            store.is_group_chat = False
            store.group_id = ""
            store.group_name = ""
            store.group_desc = ""
            store.group_mode = "round_robin"
            store.group_members = []
            store.group_turn_index = 0
            store.group_auto_reply = False
            store.group_auto_limit = GROUP_AUTO_LIMIT_DEFAULT
            store.group_auto_remaining = 0
            store.group_auto_pending = False
            persistent.system_prompt = rec["prompt"]
            persistent.prompt_source = rec["prompt_source"]
            persistent.prompt_sync_locked = True
            store.active_system_prompt = rec["prompt"]
            store.active_prompt_source = rec["prompt_source"]
            persistent.character_name = rec["character_name"] or "AI"
            persistent.character_first_message = rec["character_first_message"]
            persistent.character_card_file = rec["character_card_file"]
            persistent.character_post_history_instructions = rec["character_post_history_instructions"]
        store.memory_summary = rec["memory_summary"]
        store.memory_summary_count = rec["memory_summary_count"]
        store.memory_summary_updated = rec["memory_summary_updated"]
        store.memory_summary_error = ""
        if rec["persona_id"]:
            persistent.current_persona_id = rec["persona_id"]
        persona_snapshot = rec.get("persona_description") or ""
        ## 新会话即使快照为空也写了 persona_description 字段：空就是空，
        ## 不能回退到当前人设文件的最新描述（那会悄悄改变旧会话）。
        if not rec.get("persona_description_present"):
            ## 兼容旧会话 JSON（没有 persona_description 字段）：只能回退到当前人设文件。
            try:
                persona_snapshot = (get_active_persona().get("description") or "").strip()
            except Exception:
                persona_snapshot = ""
        store.active_persona_description = persona_snapshot
        persistent.current_session_id = rec["id"]
        store.is_thinking = False
        store.is_streaming = False
        store.pending_swipe = None
        store.generating_speaker = None
        store.cancel_generation = False
        renpy.notify("已载入会话：%s" % rec["title"])
        renpy.restart_interaction()

    def delete_chat_session(session_id):
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return
        path = _session_path(session_id)
        try:
            if os.path.isfile(path):
                os.remove(path)
        except Exception as e:
            renpy.notify("删除会话失败：" + str(e))
            return
        if (persistent.current_session_id or "") == session_id:
            persistent.current_session_id = ""
            ## 删除当前会话时取消尚未触发的自动连发，防止 timer 启动新回复又把
            ## 已删除会话经 save_current_session 自动另存复活。
            try:
                group_cancel_auto_chain()
            except Exception:
                pass
            renpy.notify("已删除当前会话；继续聊天时会自动另存为新会话")
        else:
            renpy.notify("已删除会话")
        renpy.restart_interaction()

    CHAT_EXPORT_FORMAT = "renpy_ai_chat_session"
    CHAT_BACKUP_FORMAT = "renpy_ai_chat_backup"
    CHAT_IMPORT_MAX_BYTES = 64 * 1024 * 1024

    def _unique_import_title(title, used_titles):
        base = (title or "导入会话").strip()[:40] or "导入会话"
        if base not in used_titles:
            return base
        index = 2
        while True:
            suffix = " (%d)" % index
            candidate = base[:40 - len(suffix)] + suffix
            if candidate not in used_titles:
                return candidate
            index += 1

    def _write_portable_chat_json(save_path, payload):
        save_path = ensure_file_extension(save_path, "json")
        encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        if len(encoded) > CHAT_IMPORT_MAX_BYTES:
            raise ValueError("导出内容超过 %d MB 上限，无法保证之后能重新导入；请拆分会话导出" % (CHAT_IMPORT_MAX_BYTES // (1024 * 1024)))
        target_dir = os.path.dirname(save_path) or "."
        fd, tmp = tempfile.mkstemp(prefix=".chat_export_", suffix=".tmp", dir=target_dir)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(encoded)
            os.replace(tmp, save_path)
        except Exception:
            try:
                os.remove(tmp)
            except Exception:
                pass
            raise
        return save_path

    def export_chat_session(session_id=""):
        """导出一个会话（含消息、快照与摘要）为可移植 JSON。"""
        sid = str(session_id or persistent.current_session_id or "").strip()
        if not sid:
            renpy.notify("当前没有可导出的会话")
            return
        rec = _read_session_record(_session_path(sid))
        if not rec:
            renpy.notify("读取要导出的会话失败")
            return
        try:
            base = sanitize_filename(rec.get("title") or "会话记录", "chat")[:60]
            save_path = choose_save_file(
                base + ".json", "导出会话记录",
                "聊天记录 JSON (*.json)\0*.json\0所有文件 (*.*)\0*.*\0\0", "json",
            )
        except Exception as e:
            renpy.notify("打开导出文件对话框失败：" + str(e))
            return
        if not save_path:
            return
        payload = {
            "format": CHAT_EXPORT_FORMAT, "version": 1,
            "exported_at": _now_text(), "session": rec,
        }
        try:
            save_path = _write_portable_chat_json(save_path, payload)
        except Exception as e:
            renpy.notify("导出会话失败：" + str(e))
            return
        renpy.notify("已导出会话：%s" % os.path.basename(save_path))

    def export_all_chat_sessions_backup():
        """把所有会话打包为一个可恢复的备份 JSON。"""
        recs = _all_session_records()
        if not recs:
            renpy.notify("暂无历史会话可备份")
            return
        try:
            default_name = "renpy_ai_chat_backup_%s.json" % time.strftime("%Y%m%d_%H%M%S")
            save_path = choose_save_file(
                default_name, "备份全部会话",
                "会话备份 JSON (*.json)\0*.json\0所有文件 (*.*)\0*.*\0\0", "json",
            )
        except Exception as e:
            renpy.notify("打开备份文件对话框失败：" + str(e))
            return
        if not save_path:
            return
        payload = {
            "format": CHAT_BACKUP_FORMAT, "version": 1,
            "exported_at": _now_text(), "sessions": recs,
        }
        try:
            save_path = _write_portable_chat_json(save_path, payload)
        except Exception as e:
            renpy.notify("备份全部会话失败：" + str(e))
            return
        try:
            all_files = [fn for fn in os.listdir(get_sessions_dir()) if fn.lower().endswith(".json")]
            missing = max(0, len(all_files) - len(recs))
        except Exception:
            missing = 0
        extra = ("；另有 %d 个会话文件无法读取，未包含在备份中" % missing) if missing else ""
        renpy.notify("已备份 %d 个会话：%s%s" % (len(recs), os.path.basename(save_path), extra))

    def import_chat_sessions_dialog():
        """导入本程序导出的单个会话 JSON 或全量备份 JSON；总是合并为新会话。"""
        try:
            path = choose_file(
                get_export_dir(), "导入聊天记录 / 会话备份",
                "聊天记录或备份 JSON (*.json)\0*.json\0所有文件 (*.*)\0*.*\0\0",
                "json", '{"json"}', "聊天记录或备份 JSON (*.json) | *.json",
            )
        except Exception as e:
            renpy.notify("打开导入文件对话框失败：" + str(e))
            return
        if not path:
            return
        try:
            with open(path, "rb") as f:
                raw = f.read(CHAT_IMPORT_MAX_BYTES + 1)
            if len(raw) > CHAT_IMPORT_MAX_BYTES:
                raise ValueError("备份文件超过 %d MB 上限" % (CHAT_IMPORT_MAX_BYTES // (1024 * 1024)))
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("gb18030")
            data = json.loads(text)
            if isinstance(data, builtins.dict) and data.get("format") == CHAT_EXPORT_FORMAT:
                raw_sessions = [data.get("session")]
            elif isinstance(data, builtins.dict) and data.get("format") == CHAT_BACKUP_FORMAT:
                raw_sessions = data.get("sessions")
                if not isinstance(raw_sessions, builtins.list):
                    raise ValueError("备份文件缺少 sessions 列表")
            else:
                raise ValueError("无法识别的聊天记录格式（请选择本程序导出的会话 JSON 或全量备份）")
            if not isinstance(raw_sessions, builtins.list):
                raise ValueError("聊天记录格式无效")
        except Exception as e:
            renpy.notify("导入聊天记录失败：" + str(e))
            return

        existing = _all_session_records()
        used_titles = set(r["title"] for r in existing)
        imported = 0
        skipped = 0
        for raw_rec in raw_sessions:
            try:
                rec = _normalize_session_record_data(raw_rec)
            except Exception:
                rec = None
            if not rec:
                skipped += 1
                continue
            ## 导入文件可能被第三方转发/修改：只保留首条 system 与可见 user/assistant
            ## 对话，丢弃额外隐藏 system、_auto 指令等不可见内容，避免静默注入提示词。
            clean_messages = []
            for mi, msg in enumerate(rec["messages"]):
                role = msg.get("role")
                if mi == 0 and role == "system":
                    clean_messages.append(msg)
                elif role in ("user", "assistant") and not msg.get("_auto"):
                    clean_messages.append(msg)
            rec["messages"] = clean_messages
            if not rec["messages"]:
                skipped += 1
                continue
            rec["id"] = "s_" + uuid.uuid4().hex[:12]
            rec["title"] = _unique_import_title(rec.get("title"), used_titles)
            used_titles.add(rec["title"])
            if not rec.get("created"):
                rec["created"] = _now_text()
            rec["updated"] = _now_text()
            eligible = sum(1 for m in rec["messages"] if is_dialog_visible_msg(m))
            rec["memory_summary_count"] = min(rec["memory_summary_count"], eligible)
            try:
                _write_session_record(rec)
                imported += 1
            except Exception:
                skipped += 1
        if imported:
            renpy.notify("已导入 %d 个会话%s" % (imported, ("，跳过 %d 个无效/失败记录" % skipped) if skipped else ""))
        else:
            renpy.notify("没有导入任何会话（跳过 %d 个无效记录）" % skipped)
        renpy.restart_interaction()

    def create_branch_session(messages_prefix, title):
        """从一段消息前缀创建分支会话；不修改当前会话的磁盘文件。"""
        sid = "s_" + uuid.uuid4().hex[:12]
        rec = _build_session_record(sid, title or "新对话 / 分支", True, _now_text(), messages_prefix)
        try:
            _write_session_record(rec)
        except Exception as e:
            renpy.notify("创建分支失败：" + str(e))
            return None
        persistent.current_session_id = sid
        return rec

    def start_new_session_from_current():
        """
        用当前提示词 / 角色卡 / 人设开启一个全新的会话（不改设置）。
        有角色卡开场白时直接使用；否则照旧让模型生成开场。
        """
        if chat_busy():
            renpy.notify("请稍候：AI 正在生成或整理记忆")
            return

        if getattr(store, "is_group_chat", False):
            if persistent.current_session_id or "":
                save_current_session()
            store.messages = [{"role": "system", "content": _group_overview_text()}]
            store.is_thinking = False
            store.is_streaming = False
            store.pending_swipe = None
            store.generating_speaker = None
            store.memory_summary = ""
            store.memory_summary_count = 0
            store.memory_summary_updated = ""
            store.memory_summary_error = ""
            store.group_turn_index = 0
            rec = start_new_session()
            if not rec:
                renpy.restart_interaction()
                return
            renpy.restart_interaction()
            if group_active_members():
                start_group_opening()
            return
        ## 之前若刚删除了当前会话，current_session_id 为空；不要在这里先
        ## save_current_session()，否则旧消息会被自动另存为一份“复活”的会话。
        if persistent.current_session_id or "":
            save_current_session()
        gm = persistent.character_name or "AI"
        user = getattr(store, "player_name", "") or "冒险者"
        sp = getattr(store, "active_system_prompt", None)
        if sp is None:
            sp = persistent.system_prompt or ""
        persona_desc = getattr(store, "active_persona_description", "") or ""
        sys_content = compose_system_content(sp, user, gm, persona_desc)
        msgs = [{"role": "system", "content": sys_content}]

        store.messages = msgs
        store.is_thinking = False
        store.is_streaming = False
        store.pending_swipe = None
        store.memory_summary = ""
        store.memory_summary_count = 0
        store.memory_summary_updated = ""
        store.memory_summary_error = ""

        ## 先创建新会话，再展开开场白：{{pick}} 必须绑定新 session_id，
        ## {{lastMessage}} 也绝不能读到上一局的最后一条消息。
        rec = start_new_session()
        if not rec:
            renpy.restart_interaction()
            return
        opening = render_macros(persistent.character_first_message or "", user, gm).strip()

        if opening:
            msgs.append({"role": "assistant", "content": opening, "candidates": [opening], "cand_index": 0})
            save_current_session()
        else:
            msgs.append({"role": "user", "content": "你好，游戏开始了，请开始吧。", "_auto": True})
            save_current_session()
            store.cancel_generation = False
            store.is_thinking = True
            launch_llm_thread()

        renpy.restart_interaction()


## ---------------------------------------------------------------------------
## 会话管理界面
## ---------------------------------------------------------------------------

screen session_manager():
    modal True
    zorder 195

    add "#161616"

    default rename_text = get_current_session_title()
    default rename_value = ScreenVariableInputValue("rename_text")

    ## 打开时把键盘焦点切到标题输入框，避免按键落到背后的聊天输入框。
    on "show" action rename_value.Enable()

    $ sessions = list_chat_sessions()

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

            text "会话管理" color "#4caf50" size 36 bold True
            text "每段会话独立保存；载入会话会恢复当时的 System Prompt、角色卡、人设与消息。分支会创建一份新会话。" color "#aaaaaa" size 17

            fixed:
                xfill True
                ysize 96
                hbox:
                    spacing 10
                    xalign 0.0
                    yalign 0.0
                    text "当前标题" color "#bdbdbd" size 17 yalign 0.5
                    frame:
                        background "#2a2a2a"
                        xsize 400
                        ysize 40
                        xpadding 12
                        ypadding 5
                        button:
                            style "st_input_focus_button"
                            xfill True
                            ysize 30
                            xpadding 0
                            ypadding 0
                            key_events True
                            action rename_value.Enable()
                            input:
                                value rename_value
                                xsize 374
                                color "#ffffff"
                                size 18
                                copypaste True
                    textbutton "保存标题":
                        text_size 18
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action Function(rename_current_session, rename_text)
                textbutton "新建会话":
                    xalign 1.0
                    yalign 0.0
                    text_size 18
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action [Function(start_new_session_from_current), Hide("session_manager"), Return("__session_loaded__")]
                hbox:
                    spacing 18
                    xalign 0.0
                    yalign 1.0
                    textbutton "导入记录 / 备份":
                        text_size 17
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action Function(import_chat_sessions_dialog)
                    textbutton "备份全部会话":
                        text_size 17
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action Function(export_all_chat_sessions_backup)
                    text "导入会作为新会话合并，不覆盖现有记录；备份文件包含所有会话快照。" color "#888888" size 14 yalign 0.5

            frame:
                background "#2a2a2a"
                xfill True
                ysize 496
                xpadding 14
                ypadding 10

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 472

                    vbox:
                        spacing 10
                        xfill True

                        if not sessions:
                            text "暂无历史会话。\n\n点击上方「新建会话」开始一段新对话；每次从主菜单开始游戏也会自动新建会话。" color "#8a8a8a" size 20 line_spacing 6
                        else:
                            for sess in sessions:
                                frame:
                                    background "#242424"
                                    xfill True
                                    xpadding 14
                                    ypadding 10

                                    hbox:
                                        spacing 14
                                        vbox:
                                            xsize 850
                                            spacing 3
                                            hbox:
                                                spacing 10
                                                text escape_ui_text(sess["title"]) color "#ffffff" size 20 bold True substitute False
                                                if sess["is_active"]:
                                                    text "当前" color "#bdbdbd" size 14 yalign 0.5
                                            $ _who = ("群聊：" if sess.get("is_group") else "角色：") + (sess["character_name"] or "AI")
                                            text escape_ui_text("更新：" + str(sess["updated"]) + " / " + str(sess["message_count"]) + " 条消息 / " + _who + (" / 含记忆摘要" if sess["has_summary"] else "")) color "#bdbdbd" size 13.5 substitute False
                                            text escape_ui_text("摘要：" + (sess["preview"] or "（暂无可见消息）")) color "#b5b5b5" size 14 substitute False

                                        vbox:
                                            yalign 0.5
                                            hbox:
                                                spacing 14
                                                textbutton "导出":
                                                    text_size 18
                                                    text_color "#bdbdbd"
                                                    text_hover_color "#ffffff"
                                                    action Function(export_chat_session, sess["id"])
                                                textbutton "载入":
                                                    text_size 18
                                                    text_color "#bdbdbd"
                                                    text_hover_color "#ffffff"
                                                    action [Function(load_chat_session, sess["id"]), Hide("session_manager"), Return("__session_loaded__")]
                                                textbutton "删除":
                                                    text_size 18
                                                    text_color "#e57373"
                                                    text_hover_color "#ffffff"
                                                    action Function(delete_chat_session, sess["id"])

            fixed:
                xfill True
                ysize 40
                text "会话文件位于本机用户数据目录的 chat_sessions/ 下；重命名当前会话后请点「保存标题」。" color "#888888" size 14 xalign 0.0 yalign 0.5
                textbutton "关闭":
                    text_size 22
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    xalign 1.0
                    yalign 0.5
                    action Hide("session_manager")
