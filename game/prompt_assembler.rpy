## ============================================================================
## prompt_assembler.rpy — 提示词组装器（Prompt Assembler）
## ============================================================================
## 通过有序条目组装每次发往模型的提示词：
##   - 系统区条目按 order 从小到大合并进 system 消息；
##   - 对话内注入条目按 depth 插入聊天历史（0 = 对话末尾，1 = 倒数第 1 条之前）；
##   - 来源支持现有提示词 / 人设 / 世界书 / 记忆摘要，或自定义文本（支持宏）。
## 配置保存在 config.savedir/prompt_assembler/assembler.json。
## 软件不内置任何提示词正文：默认只创建引用现有内容的空槽位。
## ============================================================================

init python:
    import builtins
    import copy
    import hashlib
    import json
    import os
    import uuid

    PA_MAX_ENTRIES = 80
    PA_MAX_ENTRY_CHARS = 20000
    PA_ROLE_LABELS = {"system": "System", "user": "User", "assistant": "Assistant"}
    PA_POSITION_LABELS = {"system": "并入 System", "in_chat": "插入对话"}
    PA_SOURCE_LABELS = {
        "system_prompt": "主提示词（System Prompt）",
        "persona": "当前玩家设定（Persona）",
        "world_info": "世界书命中段落",
        "memory_summary": "长期记忆摘要",
        "custom": "自定义文本（支持宏）",
    }

    _PA_PREVIEW_CACHE = {"sig": None, "result": {"messages": [], "error": ""}}

    def _pa_bool(value, default=True):
        if isinstance(value, builtins.bool):
            return value
        if isinstance(value, builtins.str):
            text = value.strip().lower()
            if text in ("true", "1", "yes", "on"):
                return True
            if text in ("false", "0", "no", "off", ""):
                return False
            return default
        return bool(value) if value is not None else default

    def _pa_int(value, lo, hi, default):
        try:
            v = int(round(float(value)))
        except Exception:
            v = default
        return max(lo, min(hi, v))

    def get_prompt_assembler_path():
        dirpath = os.path.join(config.savedir, "prompt_assembler")
        os.makedirs(dirpath, exist_ok=True)
        return os.path.join(dirpath, "assembler.json")

    def _pa_default_slots():
        """默认空槽位：只引用现有提示词 / 人设 / 记忆摘要 / 世界书，不含任何提示词正文。"""
        return [
            {"id": "slot_system_prompt", "name": "主提示词", "source": "system_prompt", "content": "",
             "role": "system", "position": "system", "depth": 0, "order": 100, "enabled": True},
            {"id": "slot_persona", "name": "玩家设定", "source": "persona", "content": "",
             "role": "system", "position": "system", "depth": 0, "order": 200, "enabled": True},
            {"id": "slot_memory_summary", "name": "长期记忆摘要", "source": "memory_summary", "content": "",
             "role": "system", "position": "system", "depth": 0, "order": 300, "enabled": True},
            {"id": "slot_world_info", "name": "世界书", "source": "world_info", "content": "",
             "role": "system", "position": "system", "depth": 0, "order": 400, "enabled": True},
        ]

    def _pa_normalize_entry(item):
        if not isinstance(item, builtins.dict):
            return None
        source = str(item.get("source") or "custom").strip().lower()
        if source not in PA_SOURCE_LABELS:
            source = "custom"
        role = str(item.get("role") or "system").strip().lower()
        if role not in PA_ROLE_LABELS:
            role = "system"
        position = str(item.get("position") or "system").strip().lower()
        if position not in PA_POSITION_LABELS:
            position = "system"
        if position != "in_chat":
            role = "system"
        depth = _pa_int(item.get("depth", 0), 0, 20, 0)
        if position != "in_chat":
            depth = 0
        order = _pa_int(item.get("order", 100), 0, 9999, 100)
        name = str(item.get("name") or "").strip()[:40]
        if not name:
            name = PA_SOURCE_LABELS.get(source, "条目")[:40]
        content = ""
        if source == "custom":
            content = str(item.get("content") or "").strip()[:PA_MAX_ENTRY_CHARS]
        entry_id = str(item.get("id") or "").strip()
        if not entry_id:
            entry_id = "pa_" + uuid.uuid4().hex[:12]
        return {
            "id": entry_id,
            "name": name,
            "source": source,
            "content": content,
            "role": role,
            "position": position,
            "depth": depth,
            "order": order,
            "enabled": _pa_bool(item.get("enabled"), True),
        }

    # 组装器配置解析缓存：流式输出时每次界面重绘都会重建请求组装，不能每次都解析文件。
    # key: (mtime_ns, size)；cfg 保存一份“原始”配置，对外始终返回深拷贝，避免调用方就地修改。
    _PA_CONFIG_CACHE = {"key": None, "cfg": None}

    def get_prompt_assembler_config():
        """读取组装器配置；文件不存在时返回只含默认空槽位的配置。按文件 mtime/size 缓存。"""
        path = get_prompt_assembler_path()
        try:
            st = os.stat(path)
            key = (st.st_mtime_ns, st.st_size)
        except OSError:
            _PA_CONFIG_CACHE["key"] = None
            _PA_CONFIG_CACHE["cfg"] = None
            return {"enabled": True, "entries": _pa_default_slots()}
        if _PA_CONFIG_CACHE["key"] == key and _PA_CONFIG_CACHE["cfg"] is not None:
            return copy.deepcopy(_PA_CONFIG_CACHE["cfg"])
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception:
            return {"enabled": True, "entries": _pa_default_slots()}
        if not isinstance(data, builtins.dict):
            return {"enabled": True, "entries": _pa_default_slots()}
        entries = []
        raw_entries = data.get("entries")
        if isinstance(raw_entries, builtins.list):
            seen = set()
            for raw in raw_entries:
                entry = _pa_normalize_entry(raw)
                if not entry:
                    continue
                if entry["id"] in seen:
                    entry["id"] = "pa_" + uuid.uuid4().hex[:12]
                seen.add(entry["id"])
                entries.append(entry)
                if len(entries) >= PA_MAX_ENTRIES:
                    break
        cfg = {"enabled": _pa_bool(data.get("enabled"), True), "entries": entries}
        _PA_CONFIG_CACHE["key"] = key
        _PA_CONFIG_CACHE["cfg"] = cfg
        return copy.deepcopy(cfg)

    def invalidate_prompt_assembler_preview():
        try:
            _PA_PREVIEW_CACHE["sig"] = None
        except Exception:
            pass

    def _write_prompt_assembler_config(cfg):
        path = get_prompt_assembler_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        _PA_CONFIG_CACHE["key"] = None
        _PA_CONFIG_CACHE["cfg"] = None
        invalidate_prompt_assembler_preview()

    def prompt_assembler_is_active():
        cfg = get_prompt_assembler_config()
        return bool(cfg.get("enabled")) and bool(cfg.get("entries"))

    def prompt_assembler_has_prompt():
        """开始游戏前的提示词就绪判断。

        组装器启用且有条目时，游戏实际只使用其中“启用条目”的引用/自定义文本，
        因此不能因为 persistent.system_prompt 非空就放行（可能对应槽位已被停用）。
        组装器关闭或无条目、回退旧版拼接时，才直接看 System Prompt。
        """
        cfg = get_prompt_assembler_config()
        has_entries = bool(cfg.get("entries"))
        if not cfg.get("enabled") or not has_entries:
            return bool((persistent.system_prompt or "").strip())
        for e in cfg.get("entries", []):
            if not e.get("enabled", True):
                continue
            if e.get("source") == "system_prompt" and (persistent.system_prompt or "").strip():
                return True
            if e.get("source") == "custom" and (e.get("content") or "").strip():
                return True
        return False

    def toggle_prompt_assembler():
        cfg = get_prompt_assembler_config()
        cfg["enabled"] = not bool(cfg.get("enabled", True))
        if cfg["enabled"] and not cfg.get("entries"):
            cfg["entries"] = _pa_default_slots()
        try:
            _write_prompt_assembler_config(cfg)
        except Exception as e:
            renpy.notify("切换组装器失败：" + str(e))
            return
        if cfg["enabled"]:
            renpy.notify("提示词组装器已启用")
        else:
            renpy.notify("提示词组装器已关闭，请求改用旧版拼接")
        renpy.restart_interaction()

    def fill_prompt_assembler_slots():
        """补全缺失的默认空槽位（只引用现有内容，不写入任何提示词正文）。"""
        cfg = get_prompt_assembler_config()
        entries = cfg.get("entries", [])
        existing_sources = set(e.get("source") for e in entries)
        added = 0
        for slot in _pa_default_slots():
            if slot["source"] in existing_sources:
                continue
            if len(entries) >= PA_MAX_ENTRIES:
                break
            item = dict(slot)
            item["id"] = "slot_" + uuid.uuid4().hex[:10]
            entries.append(item)
            existing_sources.add(slot["source"])
            added += 1
        if not added:
            renpy.notify("默认槽位已齐全")
            return
        cfg["entries"] = entries
        try:
            _write_prompt_assembler_config(cfg)
        except Exception as e:
            renpy.notify("补全默认槽位失败：" + str(e))
            return
        renpy.notify("已补全 %d 个默认槽位" % added)
        renpy.restart_interaction()

    def get_prompt_assembler_entry(entry_id):
        target = (entry_id or "").strip()
        if not target:
            return None
        for e in get_prompt_assembler_config().get("entries", []):
            if e["id"] == target:
                return e
        return None

    def save_prompt_assembler_entry(name, content, source, role, position, depth, order, entry_id="", enabled=True):
        ## 界面动作：始终返回 None。保存成功时自行 hide_screen("prompt_assembler_editor")；
        ## 若返回 True/False，Ren'Py 的 Function 动作会提前结束 call screen，
        ## 把外层设置页（甚至开局设定页）一起关掉并写入 _return。
        cfg = get_prompt_assembler_config()
        entries = cfg.get("entries", [])
        clean_name = (name or "").strip()[:40]
        if not clean_name:
            renpy.notify("条目名称不能为空")
            return
        source = str(source or "custom").strip().lower()
        if source not in PA_SOURCE_LABELS:
            renpy.notify("未知的条目来源")
            return
        clean_content = (content or "").strip()[:PA_MAX_ENTRY_CHARS]
        if source == "custom" and not clean_content:
            renpy.notify("自定义条目内容不能为空")
            return
        role = str(role or "system").strip().lower()
        if role not in PA_ROLE_LABELS:
            role = "system"
        position = str(position or "system").strip().lower()
        if position not in PA_POSITION_LABELS:
            position = "system"
        if position != "in_chat":
            role = "system"
        depth = _pa_int(depth, 0, 20, 0) if position == "in_chat" else 0
        order = _pa_int(order, 0, 9999, 500)
        target_id = (entry_id or "").strip()
        fields = {
            "name": clean_name,
            "source": source,
            "content": clean_content if source == "custom" else "",
            "role": role,
            "position": position,
            "depth": depth,
            "order": order,
            "enabled": bool(enabled),
        }
        updated = False
        for e in entries:
            if e["id"] == target_id:
                e.update(fields)
                updated = True
                break
        if not updated:
            if len(entries) >= PA_MAX_ENTRIES:
                renpy.notify("提示词组装器最多保存 %d 个条目" % PA_MAX_ENTRIES)
                return
            item = {"id": "pa_" + uuid.uuid4().hex[:12]}
            item.update(fields)
            entries.append(item)
        cfg["entries"] = entries
        try:
            _write_prompt_assembler_config(cfg)
        except Exception as e:
            renpy.notify("保存组装器条目失败：" + str(e))
            return
        renpy.notify("已保存组装器条目：%s" % clean_name)
        ## 保存成功才关闭编辑弹窗；失败时保留弹窗，避免丢失已输入内容
        try:
            renpy.hide_screen("prompt_assembler_editor")
        except Exception:
            pass
        renpy.restart_interaction()

    def delete_prompt_assembler_entry(entry_id):
        cfg = get_prompt_assembler_config()
        entries = cfg.get("entries", [])
        remaining = [e for e in entries if e["id"] != entry_id]
        if len(remaining) == len(entries):
            renpy.notify("找不到该条目")
            return
        cfg["entries"] = remaining
        try:
            _write_prompt_assembler_config(cfg)
        except Exception as e:
            renpy.notify("删除组装器条目失败：" + str(e))
            return
        renpy.notify("已删除组装器条目")
        renpy.restart_interaction()

    def toggle_prompt_assembler_entry(entry_id):
        cfg = get_prompt_assembler_config()
        entries = cfg.get("entries", [])
        found = False
        for e in entries:
            if e["id"] == entry_id:
                e["enabled"] = not bool(e.get("enabled", True))
                found = True
                break
        if not found:
            renpy.notify("找不到该条目")
            return
        cfg["entries"] = entries
        try:
            _write_prompt_assembler_config(cfg)
        except Exception as e:
            renpy.notify("切换条目失败：" + str(e))
            return
        renpy.restart_interaction()

    def get_prompt_assembler_system_entries(entries=None):
        if entries is None:
            entries = get_prompt_assembler_config().get("entries", [])
        out = [e for e in entries if e.get("position") != "in_chat"]
        out.sort(key=lambda e: (_pa_int(e.get("order", 100), 0, 9999, 100), str(e.get("id", ""))))
        return out

    def get_prompt_assembler_inchat_entries(entries=None):
        if entries is None:
            entries = get_prompt_assembler_config().get("entries", [])
        out = [e for e in entries if e.get("position") == "in_chat"]
        out.sort(key=lambda e: (-_pa_int(e.get("depth", 0), 0, 20, 0),
                                _pa_int(e.get("order", 100), 0, 9999, 100),
                                str(e.get("id", ""))))
        return out

    def count_prompt_assembler_enabled(entries=None):
        if entries is None:
            entries = get_prompt_assembler_config().get("entries", [])
        return sum(1 for e in entries if e.get("enabled", True))

    def move_prompt_assembler_entry(entry_id, delta):
        cfg = get_prompt_assembler_config()
        entries = cfg.get("entries", [])
        ordered = get_prompt_assembler_system_entries(entries) + get_prompt_assembler_inchat_entries(entries)
        ids = [e["id"] for e in ordered]
        if entry_id not in ids:
            renpy.notify("找不到该条目")
            return
        idx = ids.index(entry_id)
        j = idx + int(delta)
        if j < 0 or j >= len(ordered):
            return
        current = ordered[idx]
        other = ordered[j]
        same_group = (current.get("position") == other.get("position")
                      and (current.get("position") != "in_chat" or current.get("depth") == other.get("depth")))
        if not same_group:
            renpy.notify("不同区域或不同深度的条目不能直接互换，请编辑「深度 / 顺序」")
            return
        group = [e for e in ordered if e.get("position") == current.get("position")
                 and (current.get("position") != "in_chat" or e.get("depth") == current.get("depth"))]
        for i, e in enumerate(group):
            e["order"] = (i + 1) * 10
        group.sort(key=lambda e: (e["order"], e["id"]))
        a_idx = next(i for i, e in enumerate(group) if e["id"] == current["id"])
        b_idx = next(i for i, e in enumerate(group) if e["id"] == other["id"])
        group[a_idx]["order"], group[b_idx]["order"] = group[b_idx]["order"], group[a_idx]["order"]
        cfg["entries"] = entries
        try:
            _write_prompt_assembler_config(cfg)
        except Exception as e:
            renpy.notify("移动条目失败：" + str(e))
            return
        renpy.restart_interaction()

    def pa_entry_summary(entry):
        source = PA_SOURCE_LABELS.get(entry.get("source"), entry.get("source"))
        role = PA_ROLE_LABELS.get(entry.get("role"), entry.get("role") or "system")
        if entry.get("position") == "in_chat":
            pos = "插入对话 / 深度 %d / 顺序 %d" % (
                _pa_int(entry.get("depth", 0), 0, 20, 0), _pa_int(entry.get("order", 100), 0, 9999, 100))
        else:
            pos = "并入 System / 顺序 %d" % _pa_int(entry.get("order", 100), 0, 9999, 100)
        return "来源：%s / 角色：%s / %s" % (source, role, pos)

    def get_prompt_assembler_source_help(source):
        return {
            "system_prompt": "读取「设置 / System Prompt」的当前正文，并展开其中的宏；内容为空时跳过。",
            "persona": "读取当前使用的玩家人设设定，展开宏后以【玩家设定】段落发送；无设定时跳过。",
            "world_info": "根据最近消息实时匹配世界书条目，命中后生成【世界书】段落；可在「世界书」面板管理。",
            "memory_summary": "读取当前会话的长期记忆摘要；仅在已有摘要且覆盖条数大于 0 时生成【长期记忆摘要】段落。",
            "custom": "直接使用下方填写的文本，并展开其中的宏。",
        }.get(source, "")

    def pa_preview_snippet(text, limit=1600):
        s = text or ""
        if len(s) > limit:
            return s[:limit] + "\n...（预览已截断，实际发送完整内容）"
        return s

    def _pa_summary_state(messages):
        summary_text = ""
        summary_count = 0
        active = False
        if messages is getattr(store, "messages", None):
            summary_text = (getattr(store, "memory_summary", "") or "").strip()
            if summary_text:
                ## 摘要非空即生效（短对话覆盖条数可能为 0：只注入不跳过早期消息）
                active = True
                try:
                    summary_count = int(getattr(store, "memory_summary_count", 0) or 0)
                except Exception:
                    summary_count = 0
        return active, summary_text, summary_count

    def _pa_active_system_prompt(messages):
        """会话内使用“已提交快照”，开局设置/主菜单预览才读取设置草稿。"""
        try:
            if messages is getattr(store, "messages", None) and messages:
                return (getattr(store, "active_system_prompt", "") or "").strip()
        except Exception:
            pass
        return (persistent.system_prompt or "").strip()

    def _pa_active_persona_desc(messages):
        try:
            if messages is getattr(store, "messages", None) and messages:
                return (getattr(store, "active_persona_description", "") or "").strip()
        except Exception:
            pass
        return get_current_persona_description()

    def _pa_resolve_entry_content(entry, messages, user, char, summary_active, summary_text):
        source = entry.get("source") or "custom"
        if source == "system_prompt":
            sp = _pa_active_system_prompt(messages)
            if not sp:
                return ""
            return build_system_content(sp, user, char)
        if source == "persona":
            desc = _pa_active_persona_desc(messages)
            if not desc:
                return ""
            return "【玩家设定】\n" + build_system_content(desc, user, char)
        if source == "world_info":
            return build_world_info_block(messages)
        if source == "memory_summary":
            if not summary_active:
                return ""
            return build_memory_summary_block(summary_text, char_name=char)
        if source == "custom":
            text = (entry.get("content") or "").strip()
            if not text:
                return ""
            return render_macros(text, user, char, messages=messages)
        return ""

    def _pa_copy_message(m):
        item = {"role": m.get("role") or "user", "content": m.get("content") or ""}
        if m.get("_auto"):
            item["_auto"] = True
        return item

    def build_assembled_messages(messages=None, return_meta=False):
        """按组装器配置生成最终发往 API 的消息列表（不修改本地 messages）。

        return_meta=True 时返回 (messages, meta)，meta["injected"] 为对话内注入条数。
        """
        if messages is None:
            messages = getattr(store, "messages", []) or []
        cfg = get_prompt_assembler_config()
        active_entries = [e for e in cfg.get("entries", []) if e.get("enabled", True)]
        user = getattr(store, "player_name", "") or "冒险者"
        char = getattr(persistent, "character_name", "") or "AI"
        char_card = getattr(persistent, "character_card_file", "") or ""
        post_history = getattr(persistent, "character_post_history_instructions", "") or ""
        summary_active, summary_text, summary_count = _pa_summary_state(messages)

        system_items = []
        in_chat_items = []
        memory_block_active = False
        for entry in active_entries:
            content = _pa_resolve_entry_content(entry, messages, user, char, summary_active, summary_text)
            if not (content or "").strip():
                continue
            if entry.get("source") == "memory_summary":
                memory_block_active = True
            order = _pa_int(entry.get("order", 100), 0, 9999, 100)
            if entry.get("position") == "in_chat":
                in_chat_items.append({
                    "id": str(entry.get("id") or ""),
                    "role": entry.get("role") or "system",
                    "content": content.strip(),
                    "order": order,
                    "depth": _pa_int(entry.get("depth", 0), 0, 20, 0),
                })
            else:
                system_items.append((order, str(entry.get("id") or ""), content.strip()))

        system_items.sort(key=lambda x: (x[0], x[1]))
        system_content = "\n\n".join(x[2] for x in system_items).strip()
        try:
            post_block = build_character_post_history_block(messages)
        except Exception:
            post_block = ""
        if post_block:
            ## 兼容只接受单一 leading system 的 API：并入唯一 system 的末段。
            system_content = (system_content + "\n\n" + post_block).strip() if system_content else post_block

        raw_msgs = list(messages or [])
        start_index = 0
        if raw_msgs:
            first = raw_msgs[0]
            try:
                if hasattr(first, "get") and first.get("role") == "system":
                    start_index = 1
            except Exception:
                start_index = 0

        rest = []
        for m in raw_msgs[start_index:]:
            if not hasattr(m, "get"):
                continue
            ## 错误提示气泡只用于界面展示，不发送给模型，也不占用历史窗口 / token 预算
            if is_error_assistant_msg(m):
                continue
            rest.append(_pa_copy_message(m))

        skip_covered = bool(summary_active and memory_block_active and summary_count > 0)
        if skip_covered:
            skipped = 0
            remaining = []
            for m in rest:
                if skipped < summary_count and m["role"] in ("user", "assistant") and not m.get("_auto"):
                    skipped += 1
                    continue
                remaining.append(m)
            rest = remaining

        limit = get_history_limit()
        trimmed = False
        if len(rest) > limit:
            rest = rest[-limit:]
            trimmed = True
        # token 预算：system 与对话内注入之外，按上下文预算从最旧的历史开始裁
        try:
            fixed_tokens = message_tokens({"role": "system", "content": system_content}) if system_content else 0
            for item in in_chat_items:
                fixed_tokens += message_tokens(item)
            rest, budget_dropped = fit_history_to_budget(rest, get_prompt_token_budget() - fixed_tokens)
            if budget_dropped > 0:
                trimmed = True
        except Exception:
            pass
        if trimmed or skip_covered:
            while rest and rest[0].get("role") == "assistant":
                rest.pop(0)

        meta = {
            "injected": len(in_chat_items),
            "injected_non_system": sum(1 for it in in_chat_items if (it.get("role") or "system") != "system"),
            # 实际发送的可见对话条数：排除 system、隐藏 _auto、错误气泡与对话内注入
            "sent_dialog": sum(1 for m in rest if is_dialog_visible_msg(m)),
        }
        out = []
        if system_content:
            out.append({"role": "system", "content": system_content})

        injections = {}
        for item in in_chat_items:
            pos = max(0, len(rest) - item["depth"])
            injections.setdefault(pos, []).append(item)
        for pos in range(len(rest) + 1):
            for item in sorted(injections.get(pos, []), key=lambda x: (x["order"], x["id"])):
                out.append({"role": item["role"], "content": item["content"]})
            if pos < len(rest):
                out.append({"role": rest[pos]["role"], "content": rest[pos]["content"]})
        if return_meta:
            return out, meta
        return out

    def _pa_preview_signature():
        cfg = get_prompt_assembler_config()
        msgs = getattr(store, "messages", []) or []
        user = getattr(store, "player_name", "") or "冒险者"
        char = getattr(persistent, "character_name", "") or "AI"
        summary = getattr(store, "memory_summary", "") or ""
        summary_count = getattr(store, "memory_summary_count", 0)
        persona = _pa_active_persona_desc(msgs)
        sp = _pa_active_system_prompt(msgs)
        try:
            wi_mtime = os.path.getmtime(get_world_info_path())
        except Exception:
            wi_mtime = 0
        try:
            wi_state = (bool(persistent.world_info_enabled),
                        persistent.world_info_scan_depth,
                        persistent.world_info_budget,
                        getattr(persistent, "world_info_recursion_depth", 2))
        except Exception:
            wi_state = None
        try:
            msg_sig = [(m.get("role"), len(m.get("content") or ""),
                        hashlib.md5((m.get("content") or "").encode("utf-8")).hexdigest()[:12])
                       for m in msgs]
        except Exception:
            msg_sig = list(range(len(msgs)))
        try:
            limit = get_history_limit()
            prompt_budget = get_prompt_token_budget()
        except Exception:
            limit = 0
            prompt_budget = 0
        return repr((cfg, user, char, char_card, post_history, summary, summary_count, persona, sp, wi_mtime, wi_state, msg_sig, limit, prompt_budget))

    def get_prompt_assembler_preview():
        """返回组装器预览快照；设置未变化时复用缓存，点「刷新预览」后重建。"""
        sig = _pa_preview_signature()
        if _PA_PREVIEW_CACHE.get("sig") == sig:
            return _PA_PREVIEW_CACHE.get("result") or {"messages": [], "error": ""}
        try:
            msgs = build_assembled_messages(getattr(store, "messages", []) or [])
            result = {"messages": msgs, "error": ""}
        except Exception as e:
            result = {"messages": [], "error": "组装预览失败：" + str(e)}
        _PA_PREVIEW_CACHE["sig"] = sig
        _PA_PREVIEW_CACHE["result"] = result
        return result

    def refresh_prompt_assembler_preview():
        invalidate_prompt_assembler_preview()
        renpy.restart_interaction()


## ---------------------------------------------------------------------------
## 提示词组装器管理界面
## ---------------------------------------------------------------------------

screen prompt_assembler():
    modal True
    zorder 195

    add "#161616"

    $ cfg = get_prompt_assembler_config()
    $ entries = cfg.get("entries", [])
    $ enabled_global = bool(cfg.get("enabled", True))
    $ system_entries = get_prompt_assembler_system_entries(entries)
    $ chat_entries = get_prompt_assembler_inchat_entries(entries)
    $ enabled_count = count_prompt_assembler_enabled(entries)
    $ preview = get_prompt_assembler_preview()
    $ preview_msgs = preview.get("messages", [])
    $ preview_error = preview.get("error", "")

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1280
        background "#1e1e1e"
        xpadding 26
        ypadding 22

        vbox:
            spacing 8
            xfill True

            text "提示词组装器" color "#4caf50" size 34 bold True
            text "把系统提示词、人设、世界书、记忆摘要与自定义条目组织成有序槽位；自定义条目可插入 system，也可按深度插入聊天历史。宏会在组装时展开。" color "#aaaaaa" size 15

            hbox:
                spacing 12
                yalign 0.5
                textbutton ("组装器：已启用（点击关闭）" if enabled_global else "组装器：未启用（点击启用）"):
                    text_size 17
                    text_color ("#8fd694" if enabled_global else "#e5c07b")
                    text_hover_color "#ffffff"
                    action Function(toggle_prompt_assembler)
                textbutton "补全默认槽位":
                    text_size 17
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(fill_prompt_assembler_slots)
                textbutton "新增自定义条目":
                    text_size 17
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action Show("prompt_assembler_editor")
                textbutton "宏系统":
                    text_size 17
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Show("macro_system_panel")
                text ("已启用 " + str(enabled_count) + " / " + str(len(entries)) + " 个条目") color "#8a8a8a" size 14 yalign 0.5

            hbox:
                spacing 16
                xfill True

                ## ---- 左：条目列表 ----
                vbox:
                    xsize 620
                    spacing 6

                    frame:
                        background "#2a2a2a"
                        xsize 620
                        ysize 504
                        xpadding 12
                        ypadding 10

                        viewport:
                            mousewheel True
                            draggable True
                            scrollbars "vertical"
                            xfill True
                            ysize 482

                            vbox:
                                spacing 6
                                xfill True

                                if not entries:
                                    text "组装器中没有条目。\n\n点击上方「补全默认槽位」恢复引用主提示词 / 玩家设定 / 记忆摘要 / 世界书的空槽位，或点击「新增自定义条目」添加自己的内容。\n默认槽位不包含任何内置提示词正文。" color "#8a8a8a" size 17 line_spacing 5

                                else:
                                    text ("系统区（按顺序并入 system）：" + str(len(system_entries)) + " 条") color "#8fd694" size 15 bold True
                                    if not system_entries:
                                        text "（暂无系统区条目）" color "#777777" size 14
                                    else:
                                        for entry in system_entries:
                                            use prompt_assembler_row(entry)

                                    null height 4
                                    text ("对话内注入（按深度插入聊天历史）：" + str(len(chat_entries)) + " 条") color "#e0b0ff" size 15 bold True
                                    if not chat_entries:
                                        text "（暂无对话内注入条目）" color "#777777" size 14
                                    else:
                                        for entry in chat_entries:
                                            use prompt_assembler_row(entry)

                    text "上移 / 下移只在同一区域（对话内注入还需同一深度）生效；跨区域或跨深度请点「编辑」调整位置与深度。" color "#888888" size 13

                ## ---- 右：最终组装预览 ----
                vbox:
                    xsize 592
                    spacing 6

                    hbox:
                        spacing 10
                        text "最终组装预览" color "#bdbdbd" size 18 bold True
                        text ("共 " + str(len(preview_msgs)) + " 条消息") color "#888888" size 14 yalign 0.5

                    if not enabled_global:
                        text "组装器当前已关闭：实际请求仍使用旧的拼接逻辑。" color "#e5c07b" size 14
                    elif not entries:
                        text "组装器已启用但没有条目：实际请求会回退旧的拼接逻辑。" color "#e5c07b" size 14
                    elif enabled_count == 0:
                        text "所有条目都已停用：实际请求只发送聊天历史，不含 system 提示。" color "#e57373" size 14
                    else:
                        text ("组装器已启用：实际请求按本预览组装（" + str(enabled_count) + " 个启用条目）。") color "#8fd694" size 14

                    frame:
                        background "#2a2a2a"
                        xsize 592
                        ysize 448
                        xpadding 12
                        ypadding 10

                        viewport:
                            mousewheel True
                            draggable True
                            scrollbars "vertical"
                            xfill True
                            ysize 428

                            vbox:
                                spacing 7
                                xfill True

                                if preview_error:
                                    text escape_ui_text(preview_error) color "#e57373" size 15 substitute False
                                elif not preview_msgs:
                                    text "（当前没有可发送的消息）\n\n至少需要一个有内容的启用条目，或有聊天历史。" color "#8a8a8a" size 16 line_spacing 4
                                else:
                                    for idx, pm in enumerate(preview_msgs):
                                        frame:
                                            background "#242424"
                                            xfill True
                                            xpadding 10
                                            ypadding 6
                                            vbox:
                                                spacing 2
                                                $ pm_role = pm.get("role") or "user"
                                                text ("[" + str(idx) + "] " + pm_role) color ("#8fd694" if pm_role == "system" else ("#7fb2ee" if pm_role == "user" else "#e0b0ff")) size 13 bold True
                                                text escape_ui_text(pa_preview_snippet(pm.get("content") or "")) color "#d6d6d6" size 14 line_spacing 3 substitute False

                    hbox:
                        xfill True
                        text "预览是快照；修改条目、人设或聊天后点刷新。" color "#888888" size 13 yalign 0.5
                        textbutton "刷新预览":
                            text_size 15
                            text_color "#bdbdbd"
                            text_hover_color "#ffffff"
                            action Function(refresh_prompt_assembler_preview)

            fixed:
                xfill True
                ysize 36
                text "配置保存在本机用户数据目录 prompt_assembler/assembler.json；默认槽位只引用现有内容，不含任何内置提示词。" color "#888888" size 13 xalign 0.0 yalign 0.5
                textbutton "关闭":
                    text_size 22
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    xalign 1.0
                    yalign 0.5
                    action Hide("prompt_assembler")


screen prompt_assembler_row(entry):
    frame:
        background "#242424"
        xfill True
        xpadding 9
        ypadding 7

        vbox:
            spacing 4
            xfill True
            hbox:
                spacing 8
                text escape_ui_text(entry.get("name") or "") color ("#ffffff" if entry.get("enabled", True) else "#777777") size 16 bold True substitute False
                if not entry.get("enabled", True):
                    text "已停用" color "#888888" size 12 yalign 0.5
            text escape_ui_text(pa_entry_summary(entry)) color "#b5b5b5" size 12 substitute False
            if entry.get("source") == "custom":
                text escape_ui_text("内容：" + pa_preview_snippet(entry.get("content") or "", 72).replace("\n", " ")) color "#8f8f8f" size 12 substitute False
            hbox:
                spacing 5
                textbutton ("停用" if entry.get("enabled", True) else "启用"):
                    style "st_action_button"
                    text_style "st_action_button_text"
                    text_size 14
                    action Function(toggle_prompt_assembler_entry, entry["id"])
                textbutton "上移":
                    style "st_action_button"
                    text_style "st_action_button_text"
                    text_size 14
                    action Function(move_prompt_assembler_entry, entry["id"], -1)
                textbutton "下移":
                    style "st_action_button"
                    text_style "st_action_button_text"
                    text_size 14
                    action Function(move_prompt_assembler_entry, entry["id"], 1)
                textbutton "编辑":
                    style "st_action_button"
                    text_style "st_action_button_text"
                    text_size 14
                    action Show("prompt_assembler_editor", entry_id=entry["id"])
                textbutton "删除":
                    style "st_danger_button"
                    text_style "st_danger_button_text"
                    text_size 14
                    action Function(delete_prompt_assembler_entry, entry["id"])

## ---------------------------------------------------------------------------
## 条目编辑界面
## ---------------------------------------------------------------------------

screen prompt_assembler_editor(entry_id=None):
    modal True
    zorder 200

    add "#121212"

    $ existing = get_prompt_assembler_entry(entry_id) if entry_id else None
    $ e_source = existing.get("source") if existing else "custom"

    default f_name = (existing.get("name") if existing else "自定义条目")
    default f_content = (existing.get("content") if existing else "")
    default f_role = (existing.get("role") if existing else "system")
    default f_position = (existing.get("position") if existing else "system")
    default f_depth = (existing.get("depth") if existing else 0)
    default f_order = (existing.get("order") if existing else 500)
    default f_enabled = (existing.get("enabled") if existing else True)

    $ f_name_value = ScreenVariableInputValue("f_name")
    $ f_content_value = ScreenVariableInputValue("f_content")
    $ can_save = bool((f_name or "").strip()) and (e_source != "custom" or bool((f_content or "").strip()))

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1080
        background "#1e1e1e"
        xpadding 30
        ypadding 22

        vbox:
            spacing 6
            xfill True

            text ("编辑组装器条目" if existing else "新增自定义条目") color "#4caf50" size 30 bold True
            text "名称、角色、位置、深度与顺序会决定条目在最终提示词中的位置；自定义内容支持宏，发送时会展开。" color "#aaaaaa" size 15

            hbox:
                spacing 10
                text "名称" color "#bdbdbd" size 17 xsize 70 yalign 0.5
                frame:
                    background "#2a2a2a"
                    xsize 610
                    ysize 40
                    xpadding 12
                    ypadding 4
                    button:
                        style "st_input_focus_button"
                        key_events True
                        action f_name_value.Enable()
                        input:
                            value f_name_value
                            xsize 586
                            color "#ffffff"
                            size 18
                            copypaste True
                textbutton ("状态：启用" if f_enabled else "状态：停用"):
                    style "st_action_button"
                    text_style "st_action_button_text"
                    yalign 0.5
                    text_color ("#8fd694" if f_enabled else "#888888")
                    action SetScreenVariable("f_enabled", not f_enabled)

            hbox:
                spacing 10
                text "来源" color "#bdbdbd" size 17 xsize 70 yalign 0.5
                if e_source == "custom":
                    text "自定义文本（支持宏）" color "#8fd694" size 17
                    text "可直接在下方编辑正文" color "#888888" size 14 yalign 0.5
                else:
                    text PA_SOURCE_LABELS.get(e_source, e_source) color "#8fd694" size 17
                    text "由对应面板动态提供，不在组装器中保存正文" color "#888888" size 14 yalign 0.5

            hbox:
                spacing 10
                text "角色" color "#bdbdbd" size 17 xsize 70 yalign 0.5
                for role_key, role_label in (("system", "System"), ("user", "User"), ("assistant", "Assistant")):
                    textbutton role_label:
                        style "st_action_button"
                        text_style "st_action_button_text"
                        text_size 16
                        text_color ("#4caf50" if f_role == role_key else "#bdbdbd")
                        action SetScreenVariable("f_role", role_key)
                if f_position != "in_chat":
                    text "并入 System 时角色固定为 System" color "#e0b252" size 14 yalign 0.5

            hbox:
                spacing 10
                text "位置" color "#bdbdbd" size 17 xsize 70 yalign 0.5
                for pos_key, pos_label in (("system", "并入 System"), ("in_chat", "插入对话")):
                    textbutton pos_label:
                        style "st_action_button"
                        text_style "st_action_button_text"
                        text_size 16
                        text_color ("#4caf50" if f_position == pos_key else "#bdbdbd")
                        action SetScreenVariable("f_position", pos_key)
                if f_position == "in_chat":
                    text "深度" color "#bdbdbd" size 16 yalign 0.5
                    textbutton "-":
                        style "st_action_button"
                        text_style "st_action_button_text"
                        text_size 16
                        yalign 0.5
                        action SetScreenVariable("f_depth", max(0, int(f_depth) - 1))
                    text str(f_depth) color "#ffffff" size 17 xminimum 34 text_align 0.5 yalign 0.5
                    textbutton "+":
                        style "st_action_button"
                        text_style "st_action_button_text"
                        text_size 16
                        yalign 0.5
                        action SetScreenVariable("f_depth", min(20, int(f_depth) + 1))
                    text "0=末尾，1=倒数第 1 条之前" color "#888888" size 13 yalign 0.5

            hbox:
                spacing 10
                text "顺序" color "#bdbdbd" size 17 xsize 70 yalign 0.5
                textbutton "-10":
                    style "st_action_button"
                    text_style "st_action_button_text"
                    text_size 15
                    yalign 0.5
                    action SetScreenVariable("f_order", max(0, int(f_order) - 10))
                text str(f_order) color "#ffffff" size 17 xminimum 56 text_align 0.5 yalign 0.5
                textbutton "+10":
                    style "st_action_button"
                    text_style "st_action_button_text"
                    text_size 15
                    yalign 0.5
                    action SetScreenVariable("f_order", min(9999, int(f_order) + 10))
                text "数值越小越靠前（系统区按顺序拼接；同深度注入按顺序排列）" color "#888888" size 13 yalign 0.5

            if e_source == "custom":
                text escape_ui_text("内容（支持宏，例如 {{user}} / {{char}} / {{date}} / {{random:a,b}} / {{roll:1d20}}；输入框显示原文）") color "#bdbdbd" size 15 substitute False
                frame:
                    background "#2a2a2a"
                    xsize 1020
                    ysize 296
                    xpadding 12
                    ypadding 8
                    viewport:
                        mousewheel True
                        draggable True
                        scrollbars "vertical"
                        xfill True
                        ysize 280
                        vbox:
                            xsize 984
                            button:
                                style "st_input_focus_button"
                                key_events True
                                action f_content_value.Enable()
                                input:
                                    value f_content_value
                                    xsize 980
                                    color "#ffffff"
                                    size 17
                                    line_spacing 3
                                    multiline True
                                    copypaste True
            else:
                text "动态来源说明" color "#bdbdbd" size 15 bold True
                frame:
                    background "#2a2a2a"
                    xsize 1020
                    ysize 296
                    xpadding 18
                    ypadding 14
                    vbox:
                        spacing 10
                        text escape_ui_text(get_prompt_assembler_source_help(e_source)) color "#d6d6d6" size 17 line_spacing 4 substitute False
                        text "此槽位只保存显示名称、角色、位置、深度、顺序与启用状态；提示词正文来自对应面板，不会复制进 assembler.json。" color "#9a9a9a" size 15 line_spacing 4
                        text "默认槽位只引用现有内容，软件不内置任何提示词。" color "#9a9a9a" size 15

            hbox:
                spacing 24
                xfill True
                textbutton "保存":
                    text_size 23
                    text_color ("#4caf50" if can_save else "#5c5c5c")
                    text_hover_color "#ffffff"
                    sensitive can_save
                    action Function(save_prompt_assembler_entry, f_name, f_content, e_source, f_role, f_position, f_depth, f_order, (entry_id or ""), f_enabled)
                textbutton "取消":
                    text_size 23
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Hide("prompt_assembler_editor")
                text "保存后可在组装器右侧查看最终组装预览。" color "#888888" size 14 yalign 0.5


## ---------------------------------------------------------------------------
## 宏系统说明与测试界面
## ---------------------------------------------------------------------------

screen macro_system_panel():
    modal True
    zorder 196

    add "#161616"

    default macro_test_input = "{{user}} 在 {{date}} {{weekday}} 的 {{time}} 掷出 {{roll:1d20}}，遇到了 {{char}}。"

    $ groups = get_macro_help_groups()
    $ macro_input_value = ScreenVariableInputValue("macro_test_input")

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1160
        background "#1e1e1e"
        xpadding 28
        ypadding 20

        vbox:
            spacing 6
            xfill True

            text "宏系统（Macros）" color "#4caf50" size 32 bold True
            text "宏会在提示词、人设、世界书、记忆摘要、组装器条目与角色卡开场白中自动展开；玩家在聊天框输入的内容不会被改写。未识别的宏保持原样。" color "#aaaaaa" size 15

            frame:
                background "#2a2a2a"
                xfill True
                ysize 330
                xpadding 14
                ypadding 10

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 308

                    vbox:
                        spacing 10
                        xfill True
                        for group in groups:
                            vbox:
                                spacing 4
                                xfill True
                                text group["title"] color "#8fd694" size 18 bold True
                                for item in group["items"]:
                                    hbox:
                                        spacing 12
                                        text escape_ui_text(item["macro"]) color "#ffffff" size 15 xsize 250 yalign 0.5 substitute False
                                        text item["desc"] color "#bdbdbd" size 14 xsize 360 yalign 0.5
                                        text escape_ui_text("例：" + item["example"]) color "#8a8a8a" size 14 xsize 400 yalign 0.5 substitute False

            text "测试展开（点击按钮时执行一次；随机与骰子宏会重新抽取）" color "#bdbdbd" size 16 bold True

            hbox:
                spacing 10
                xfill True
                frame:
                    background "#2a2a2a"
                    xsize 932
                    ysize 68
                    xpadding 10
                    ypadding 5
                    button:
                        style "st_input_focus_button"
                        key_events True
                        action macro_input_value.Enable()
                        input:
                            value macro_input_value
                            xsize 908
                            color "#ffffff"
                            size 16
                            multiline True
                            copypaste True
                textbutton "展开测试":
                    yalign 0.5
                    text_size 18
                    text_color "#4caf50"
                    text_hover_color "#ffffff"
                    action Function(run_macro_test, macro_test_input)

            frame:
                background "#242424"
                xfill True
                ysize 76
                xpadding 12
                ypadding 8

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 60

                    vbox:
                        xsize 1020
                        if (macro_test_output or "").strip():
                            text escape_ui_text(macro_test_output) color "#ffffff" size 16 line_spacing 3 substitute False
                        else:
                            text "（尚无测试结果）" color "#777777" size 15

            fixed:
                xfill True
                ysize 36
                text "随机 / roll 每次展开会重新抽取；pick 在同一会话内保持稳定；时间宏取展开当时的时间。" color "#888888" size 13 xalign 0.0 yalign 0.5
                textbutton "关闭":
                    text_size 22
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    xalign 1.0
                    yalign 0.5
                    action Hide("macro_system_panel")
