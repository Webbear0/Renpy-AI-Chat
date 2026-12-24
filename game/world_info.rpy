## ============================================================================
## world_info.rpy — 世界书 / World Info（关键词触发的设定注入）
## ============================================================================
## 条目保存在 config.savedir/world_info/world_info.json。
## 软件不内置任何世界书条目；所有条目都由玩家自己新建或导入。
## 触发规则（每次发送 API 请求前计算，不写入本地 messages）：
##   - 常驻条目无需关键词，始终参与注入；
##   - 其他条目在最近 N 条可见消息中匹配任一关键词后触发；
##   - 填写次要关键词时，再按「任一 / 全部 / 全不」匹配；
##   - 概率按「条目 id + 最近一条玩家消息」确定性抽取；
##   - 按 order 从高到低注入，超出 token 预算的低优先级条目被跳过。
## ============================================================================

default persistent.world_info_enabled = True
default persistent.world_info_scan_depth = 4
default persistent.world_info_budget = 1024
default persistent.world_info_recursion_depth = 2


init python:
    import builtins
    import hashlib
    import json
    import os
    import re
    import uuid

    WORLD_INFO_MAX_ENTRIES = 500
    WORLD_INFO_IMPORT_MAX_BYTES = 2 * 1024 * 1024
    WORLD_INFO_LOGIC_LABELS = {"any": "次要关键词任一命中", "all": "次要关键词全部命中", "none": "次要关键词全不命中", "not_all": "次要关键词不全命中"}

    def _wi_bool(value, default=False):
        """JSON/手写配置里的布尔值解析：不要把字符串 'false' 当成 True。"""
        if isinstance(value, builtins.bool):
            return value
        if isinstance(value, builtins.str):
            normalized = value.strip().lower()
            if normalized in ("true", "1", "yes", "on"):
                return True
            if normalized in ("false", "0", "no", "off", ""):
                return False
            return default
        if isinstance(value, (builtins.int, builtins.float)):
            return bool(value)
        return default

    def get_world_info_path():
        dirpath = os.path.join(config.savedir, "world_info")
        os.makedirs(dirpath, exist_ok=True)
        return os.path.join(dirpath, "world_info.json")

    def _wi_int(value, lo, hi, default):
        try:
            v = int(round(float(value)))
        except Exception:
            v = default
        return max(lo, min(hi, v))

    def _wi_split_keys(value, regex=False):
        """把关键词文本（逗号、顿号、分号、换行分隔）或列表清洗成去重列表。"""
        if isinstance(value, builtins.list):
            raw = list(value)
        elif regex:
            ## 正则自身可能包含逗号、分号或括号量词；编辑正则条目时只按换行分隔，
            ## 不能让 “Drag(on|ons), \\d+” 被拆成两个失效的正则。
            raw = str(value or "").splitlines()
        else:
            raw = re.split(r"[,，、;；\n]+", str(value or ""))
        keys = []
        for item in raw:
            k = str(item).strip()[:80]
            if k and k not in keys:
                keys.append(k)
        return keys[:40]

    def _wi_normalize_entry(item):
        if not isinstance(item, builtins.dict):
            return None
        content = str(item.get("content") or "").strip()[:12000]
        if not content:
            return None
        keys = _wi_split_keys(item.get("keys", item.get("key", [])))
        secondary = _wi_split_keys(item.get("secondary_keys", item.get("keysecondary", [])))
        logic = str(item.get("logic") or "any").lower()
        if logic not in WORLD_INFO_LOGIC_LABELS:
            logic = "any"
        enabled = item.get("enabled")
        if enabled is None:
            enabled = not _wi_bool(item.get("disable"), False)
        else:
            enabled = _wi_bool(enabled, True)
        entry_id = str(item.get("id") or "").strip()
        if not entry_id:
            entry_id = "wi_" + uuid.uuid4().hex[:12]
        return {
            "id": entry_id[:40],
            "comment": str(item.get("comment") or "").strip()[:80],
            "keys": keys,
            "secondary_keys": secondary,
            "logic": logic,
            "constant": _wi_bool(item.get("constant"), False),
            "enabled": enabled,
            "use_regex": _wi_bool(item.get("use_regex"), False),
            "case_sensitive": _wi_bool(item.get("case_sensitive"), False),
            "order": _wi_int(item.get("order", 100), 0, 999, 100),
            "probability": _wi_int(item.get("probability", 100), 0, 100, 100),
            "scan_depth": _wi_int(item.get("scan_depth", 0), 0, 40, 0),
            "group": str(item.get("group") or "").strip()[:80],
            "character": str(item.get("character") or "").strip()[:120],
            "prevent_recursion": _wi_bool(item.get("prevent_recursion", item.get("preventRecursion")), False),
            "exclude_recursion": _wi_bool(item.get("exclude_recursion", item.get("excludeRecursion")), False),
            "content": content,
        }

    # 世界书解析缓存：流式输出时界面每次重绘都会计算世界书命中，不能每次都解析文件。
    # key: (mtime_ns, size)；entries: 规范化后的条目列表（对外返回副本，避免调用方就地修改缓存）
    _WORLD_INFO_CACHE = {"key": None, "entries": []}
    def _wi_clone_entry(e):
        return {
            "id": e["id"],
            "comment": e["comment"],
            "keys": list(e["keys"]),
            "secondary_keys": list(e["secondary_keys"]),
            "logic": e["logic"],
            "constant": e["constant"],
            "enabled": e["enabled"],
            "use_regex": bool(e.get("use_regex", False)),
            "case_sensitive": bool(e.get("case_sensitive", False)),
            "order": e["order"],
            "probability": e["probability"],
            "scan_depth": e["scan_depth"],
            "group": str(e.get("group") or ""),
            "character": str(e.get("character") or ""),
            "prevent_recursion": bool(e.get("prevent_recursion", False)),
            "exclude_recursion": bool(e.get("exclude_recursion", False)),
            "content": e["content"],
        }

    def get_world_info_entries():
        """读取全部世界书条目；不创建任何默认条目。按文件 mtime/size 缓存解析结果。"""
        path = get_world_info_path()
        try:
            st = os.stat(path)
        except OSError:
            _WORLD_INFO_CACHE["key"] = None
            _WORLD_INFO_CACHE["entries"] = []
            return []
        key = (st.st_mtime_ns, st.st_size)
        if _WORLD_INFO_CACHE["key"] == key:
            return [_wi_clone_entry(e) for e in _WORLD_INFO_CACHE["entries"]]
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception:
            return []
        if isinstance(data, builtins.dict):
            data = data.get("entries") or []
        if not isinstance(data, builtins.list):
            return []
        entries = []
        seen = set()
        for item in data:
            entry = _wi_normalize_entry(item)
            if not entry or entry["id"] in seen:
                continue
            seen.add(entry["id"])
            entries.append(entry)
        _WORLD_INFO_CACHE["key"] = key
        _WORLD_INFO_CACHE["entries"] = entries
        return [_wi_clone_entry(e) for e in entries]

    def _write_world_info_entries(entries):
        path = get_world_info_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"version": 1, "entries": entries}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        _WORLD_INFO_CACHE["key"] = None
        _WORLD_INFO_CACHE["entries"] = []

    def save_world_info_entry(comment, keys_text, secondary_text, logic, constant, order, probability, scan_depth, content, entry_id="", group="", character="", prevent_recursion=False, exclude_recursion=False):
        """界面动作：新建或更新一条世界书条目。
        必须始终返回 None：Ren'Py 的 Function 动作返回非 None 会提前结束 call screen，
        之前返回条目 id 会被 chat_loop 当成玩家输入发给模型。"""
        body = (content or "").strip()
        if not body:
            renpy.notify("条目内容不能为空")
            return
        entries = get_world_info_entries()
        target = str(entry_id or "").strip()
        existing_target = None
        for existing in entries:
            if target and existing.get("id") == target:
                existing_target = existing
                break
        ## 世界书编辑器没有正则/大小写开关，编辑已导入条目时必须原样保留这些
        ## 匹配设置，并按正则规则解析关键词文本（换行分隔，不在逗号处拆）。
        use_regex = bool((existing_target or {}).get("use_regex", False))
        case_sensitive = bool((existing_target or {}).get("case_sensitive", False))
        keys = _wi_split_keys(keys_text, regex=use_regex)
        secondary = _wi_split_keys(secondary_text, regex=use_regex)
        if not constant and not keys:
            renpy.notify("非常驻条目至少填写一个关键词")
            return

        fields = {
            "comment": comment,
            "keys": keys,
            "secondary_keys": secondary,
            "logic": logic,
            "use_regex": use_regex,
            "case_sensitive": case_sensitive,
            "constant": bool(constant),
            "enabled": True,
            "order": _wi_int(order, 0, 999, 100),
            "probability": _wi_int(probability, 0, 100, 100),
            "scan_depth": _wi_int(scan_depth, 0, 40, 0),
            "group": str(group or "").strip()[:80],
            "character": str(character or "").strip()[:120],
            "prevent_recursion": bool(prevent_recursion),
            "exclude_recursion": bool(exclude_recursion),
            "content": body,
        }

        updated = False
        if target:
            for existing in entries:
                if existing["id"] == target:
                    fields["id"] = target
                    fields["enabled"] = existing.get("enabled", True)
                    normalized = _wi_normalize_entry(fields)
                    if normalized:
                        existing.update(normalized)
                    updated = True
                    break

        new_id = target
        if not updated:
            fields["id"] = "wi_" + uuid.uuid4().hex[:12]
            normalized = _wi_normalize_entry(fields)
            if not normalized:
                renpy.notify("条目内容无效")
                return
            entries.append(normalized)
            new_id = normalized["id"]

        if len(entries) > WORLD_INFO_MAX_ENTRIES:
            renpy.notify("世界书条目已达上限 %d 条" % WORLD_INFO_MAX_ENTRIES)
            return

        try:
            _write_world_info_entries(entries)
        except Exception as e:
            renpy.notify("保存世界书条目失败：" + str(e))
            return

        renpy.notify("世界书条目已保存" if updated else "已新建世界书条目")
        ## 保存成功才关闭编辑弹窗；失败时保留弹窗，避免丢失已输入内容
        try:
            renpy.hide_screen("world_info_editor")
        except Exception:
            pass
        renpy.restart_interaction()

    def toggle_world_info_entry(entry_id):
        entries = get_world_info_entries()
        changed = False
        for entry in entries:
            if entry["id"] == entry_id:
                entry["enabled"] = not entry.get("enabled", True)
                changed = True
                break
        if not changed:
            return
        try:
            _write_world_info_entries(entries)
        except Exception as e:
            renpy.notify("更新世界书条目失败：" + str(e))
            return
        renpy.restart_interaction()

    def delete_world_info_entry(entry_id):
        entries = get_world_info_entries()
        remaining = [e for e in entries if e["id"] != entry_id]
        if len(remaining) == len(entries):
            renpy.notify("找不到该世界书条目")
            return
        try:
            _write_world_info_entries(remaining)
        except Exception as e:
            renpy.notify("删除世界书条目失败：" + str(e))
            return
        renpy.notify("已删除世界书条目")
        renpy.restart_interaction()

    def toggle_world_info_enabled():
        persistent.world_info_enabled = not bool(getattr(persistent, "world_info_enabled", True))
        renpy.notify("世界书已开启" if persistent.world_info_enabled else "世界书已关闭")
        renpy.restart_interaction()

    def adjust_world_info_setting(name, delta):
        if name == "scan_depth":
            step, lo, hi, default = 1, 1, 40, 4
        elif name == "budget":
            step, lo, hi, default = 256, 256, 8192, 1024
        elif name == "recursion_depth":
            step, lo, hi, default = 1, 0, 5, 2
        else:
            return
        current = _wi_int(getattr(persistent, "world_info_" + name, default), lo, hi, default)
        setattr(persistent, "world_info_" + name, _wi_int(current + step * delta, lo, hi, default))
        renpy.restart_interaction()

    def reset_world_info_settings():
        persistent.world_info_enabled = True
        persistent.world_info_scan_depth = 4
        persistent.world_info_budget = 1024
        persistent.world_info_recursion_depth = 2
        renpy.notify("世界书设置已恢复默认")
        renpy.restart_interaction()

    def _wi_visible_texts(messages):
        out = []
        for m in (messages or []):
            if not isinstance(m, builtins.dict):
                continue
            if m.get("role") not in ("user", "assistant"):
                continue
            if m.get("_auto"):
                continue
            if is_error_assistant_msg(m):
                continue
            content = (m.get("content") or "").strip()
            if content:
                out.append(content)
        return out

    def _wi_last_user_text(messages):
        last = ""
        for m in (messages or []):
            if not isinstance(m, builtins.dict):
                continue
            if m.get("role") == "user" and not m.get("_auto"):
                content = (m.get("content") or "").strip()
                if content:
                    last = content
        return last

    def _wi_probability_pass(entry, seed):
        prob = _wi_int(entry.get("probability", 100), 0, 100, 100)
        if prob >= 100:
            return True
        if prob <= 0:
            return False
        digest = hashlib.md5((str(entry.get("id") or "") + "|" + (seed or "")).encode("utf-8")).hexdigest()
        roll = int(digest[:8], 16) % 100
        return roll < prob

    _WI_REGEX_CACHE = {}

    def _wi_regex_is_safe(pattern):
        """对一个本地世界书正则做保守的 ReDoS 限制。

        重点是拒绝把量词作用在分组上（如 (a+)+$、(.*a){20}）以及环视/反向
        引用；它们最容易在 UI 每次重绘时把主线程拖死。只允许不含这些结构的
        常用字面量/字符类/简单分支正则。
        """
        pattern = str(pattern or "")
        if not pattern or len(pattern) > 512:
            return False
        ## 大量相邻量词（如 a*a*a*...b、a?a?a?...）可避开分组黑名单造成
        ## 指数回溯；常见世界书正则只需少量量词，这里设置保守上限。
        if len(re.findall(r"[*+?]|\{\d+(?:,\d*)?\}", pattern)) > 3:
            return False
        if re.search(r"\\[1-9]|\(\?(?:[=!]|<[=!])", pattern):
            return False
        if re.search(r"\)\s*(?:[*+?]|\{\d+(?:,\d*)?\})", pattern):
            return False
        return True

    def _wi_compile_regex(pattern, case_sensitive):
        cache_key = (str(pattern), bool(case_sensitive))
        if cache_key in _WI_REGEX_CACHE:
            return _WI_REGEX_CACHE[cache_key]
        compiled = None
        if _wi_regex_is_safe(pattern):
            try:
                compiled = re.compile(str(pattern), 0 if case_sensitive else re.IGNORECASE)
            except re.error:
                compiled = None
        if len(_WI_REGEX_CACHE) > 512:
            _WI_REGEX_CACHE.clear()
        _WI_REGEX_CACHE[cache_key] = compiled
        return compiled

    def _wi_entry_matches_text(entry, folded_text, raw_text):
        # folded_text 为 casefold 后的窗口文本，raw_text 为原文（正则/区分大小写用）。
        if entry.get("constant"):
            return True
        keys = entry.get("keys") or []
        if not keys:
            return False
        use_regex = bool(entry.get("use_regex", False))
        case_sensitive = bool(entry.get("case_sensitive", False))

        def _hit(key):
            key = str(key)
            if not key:
                return False
            if use_regex:
                compiled = _wi_compile_regex(key, case_sensitive)
                return bool(compiled and compiled.search(raw_text or ""))
            if case_sensitive:
                return key in (raw_text or "")
            return key.casefold() in (folded_text or "")

        if not any(_hit(k) for k in keys):
            return False
        secondary = entry.get("secondary_keys") or []
        if not secondary:
            return True
        hits = [_hit(k) for k in secondary]
        logic = entry.get("logic") or "any"
        if logic == "all":
            return all(hits)
        if logic == "none":
            return not any(hits)
        if logic == "not_all":
            return not all(hits)
        return any(hits)

    def _wi_format_entry(entry, player_name="", char_name="AI", messages=None):
        body = (entry.get("content") or "").strip()
        comment = (entry.get("comment") or "").strip()
        if comment:
            text = "[" + comment + "] " + body
        else:
            text = body
        try:
            return render_macros(text, player_name or "冒险者", char_name or "AI", messages=messages)
        except Exception:
            return text

    def _wi_character_allowed(entry, char_name, char_card):
        """角色绑定：空字符串=所有角色；否则匹配角色名或角色卡文件名。"""
        bound = str(entry.get("character") or "").strip().casefold()
        if not bound:
            return True
        for candidate in (char_card, char_name):
            if str(candidate or "").strip().casefold() == bound:
                return True
        return False

    def world_info_status(messages, char_name=None, char_card=None):
        """计算一次世界书触发结果（含角色绑定、递归触发和互斥分组）。"""
        enabled = bool(getattr(persistent, "world_info_enabled", True))
        result = {
            "enabled": enabled,
            "triggered_entries": [],
            "injected_entries": [],
            "triggered": 0,
            "injected": 0,
            "skipped": 0,
            "recursion_triggered": 0,
            "group_skipped": 0,
            "text": "",
        }
        if not enabled:
            return result

        if char_card is None:
            char_card = ""
            if getattr(store, "is_group_chat", False):
                ## 群聊的统计/世界书面板没有显式传入发言者时，跟随正在生成或
                ## 最近一条有效助手发言的成员，而不是误用单聊持久化的角色卡。
                sp = getattr(store, "generating_speaker", None)
                if isinstance(sp, builtins.dict):
                    if not char_name:
                        char_name = sp.get("name") or ""
                    char_card = sp.get("card") or ""
                if not char_name or not char_card:
                    for hist in reversed(messages or []):
                        if not isinstance(hist, builtins.dict) or hist.get("role") != "assistant":
                            continue
                        if hist.get("_auto") or is_error_assistant_msg(hist):
                            continue
                        if hist.get("speaker") or hist.get("speaker_card"):
                            if not char_name:
                                char_name = hist.get("speaker") or ""
                            if not char_card:
                                char_card = hist.get("speaker_card") or ""
                            break
            else:
                char_card = getattr(persistent, "character_card_file", "") or ""
        if not char_name:
            if getattr(store, "is_group_chat", False):
                sp = getattr(store, "generating_speaker", None)
                if isinstance(sp, builtins.dict):
                    char_name = sp.get("name") or ""
                    if not char_card:
                        char_card = sp.get("card") or ""
            if not char_name:
                char_name = persistent.character_name or "AI"
        wi_char = (char_name or "").strip() or (persistent.character_name or "AI")

        entries = [
            e for e in get_world_info_entries()
            if e.get("enabled", True) and _wi_character_allowed(e, wi_char, char_card)
        ]
        if not entries:
            return result

        global_depth = _wi_int(getattr(persistent, "world_info_scan_depth", 4), 1, 40, 4)
        visible = _wi_visible_texts(messages)
        seed = _wi_last_user_text(messages)
        budget = _wi_int(getattr(persistent, "world_info_budget", 1024), 256, 8192, 1024)
        wi_player = getattr(store, "player_name", "") or "冒险者"
        max_recursion = _wi_int(getattr(persistent, "world_info_recursion_depth", 2), 0, 5, 2)

        window_cache = {}

        def _text_window(depth):
            if depth <= 0:
                return "", ""
            if depth not in window_cache:
                raw = "\n".join(visible[-depth:])
                window_cache[depth] = (raw.casefold(), raw)
            return window_cache[depth]

        triggered = []
        seen = set()
        used_groups = set()
        recursion_texts = []
        recursion_hits = 0

        # 第 0 轮扫描最近消息；之后每一轮只把前几轮已触发条目的正文当作
        # 新的匹配文本，最多走到全局递归深度。内容含 prevent_recursion 的
        # 条目不进入递归池；exclude_recursion 的条目只允许直接匹配触发。
        for pass_index in range(max_recursion + 1):
            recursion_raw = "\n".join(recursion_texts)
            recursion_folded = recursion_raw.casefold()
            new_hits = []
            for entry in entries:
                eid = str(entry.get("id") or "")
                if eid in seen:
                    continue
                if pass_index == 0:
                    depth = _wi_int(entry.get("scan_depth", 0), 0, 40, 0) or global_depth
                    folded_win, raw_win = _text_window(depth)
                    matched = _wi_entry_matches_text(entry, folded_win, raw_win)
                else:
                    if entry.get("exclude_recursion") or not recursion_raw:
                        continue
                    matched = _wi_entry_matches_text(entry, recursion_folded, recursion_raw)
                if not matched:
                    continue
                if not _wi_probability_pass(entry, seed):
                    continue
                new_hits.append(entry)
            if not new_hits:
                break
            ## 同组在本轮只允许 order 最高的条目生效；落选条目的正文
            ## 不进入递归池，否则它会在没有注入上下文的情况下影响后续触发。
            new_hits.sort(key=lambda e: (-int(e.get("order", 100)), str(e.get("id", ""))))
            pass_winners = []
            for entry in new_hits:
                grp = str(entry.get("group") or "").strip().casefold()
                if grp:
                    if grp in used_groups:
                        result["group_skipped"] += 1
                        continue
                    used_groups.add(grp)
                pass_winners.append(entry)
            for entry in pass_winners:
                eid = str(entry.get("id") or "")
                seen.add(eid)
                triggered.append(entry)
                if pass_index > 0:
                    recursion_hits += 1
            ## 预算会被跳过的条目也不能把自己的正文带入递归池；按最终注入的
            ## same order/budget 口径先做一次预检。
            affordable_ids = set()
            try:
                probe_used = estimate_tokens("【世界书】")
                for probe in sorted(triggered, key=lambda e: (-int(e.get("order", 100)), str(e.get("id", "")))):
                    probe_block = _wi_format_entry(probe, wi_player, wi_char, messages=messages)
                    probe_cost = estimate_tokens(probe_block) + 1
                    if probe_used + probe_cost <= budget:
                        probe_used += probe_cost
                        affordable_ids.add(str(probe.get("id") or ""))
            except Exception:
                affordable_ids = set(str(e.get("id") or "") for e in triggered)
            for entry in pass_winners:
                eid = str(entry.get("id") or "")
                if eid in affordable_ids and not entry.get("prevent_recursion"):
                    body = str(entry.get("content") or "").strip()
                    if body:
                        recursion_texts.append(body)

        triggered.sort(key=lambda e: (-int(e.get("order", 100)), str(e.get("id", ""))))
        result["recursion_triggered"] = recursion_hits
        result["triggered_entries"] = triggered
        result["triggered"] = len(triggered)
        if not triggered:
            return result

        header = "【世界书】"
        used = estimate_tokens(header)
        parts = []
        injected = []
        skipped = 0
        for entry in triggered:
            block = _wi_format_entry(entry, wi_player, wi_char, messages=messages)
            cost = estimate_tokens(block) + 1
            if used + cost > budget:
                skipped += 1
                continue
            parts.append(block)
            injected.append(entry)
            used += cost

        result["injected_entries"] = injected
        result["injected"] = len(injected)
        result["skipped"] = skipped
        if parts:
            result["text"] = header + "\n" + "\n\n".join(parts)
        return result

    def build_world_info_block(messages, char_name=None, char_card=None):
        try:
            return world_info_status(messages, char_name, char_card).get("text") or ""
        except Exception:
            return ""

    def _wi_decode_json(path):
        with open(path, "rb") as f:
            raw = f.read(WORLD_INFO_IMPORT_MAX_BYTES + 1)
        if len(raw) > WORLD_INFO_IMPORT_MAX_BYTES:
            raise ValueError("世界书 JSON 超过 %d MB 上限" % (WORLD_INFO_IMPORT_MAX_BYTES // (1024 * 1024)))
        if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
            text = raw.decode("utf-16")
        else:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("gb18030")
        return json.loads(text)

    def _wi_st_import_entry(raw):
        extensions = raw.get("extensions") if isinstance(raw.get("extensions"), builtins.dict) else {}
        keys = raw.get("key")
        if not isinstance(keys, builtins.list):
            keys = raw.get("keys") or keys or []
        secondary = raw.get("keysecondary")
        if not isinstance(secondary, builtins.list):
            secondary = raw.get("secondary_keys") or secondary or []
        ## Character Card V2/V3 规范：selective == false 时 secondary_keys 必须忽略。
        # 某些编辑器会保留被禁用的次要关键词，不处理会让条目错误地漏触发。
        if not _wi_bool(raw.get("selective"), True):
            secondary = []
        logic_map = {0: "any", 1: "not_all", 2: "none", 3: "all"}
        selective_logic = raw.get("selectiveLogic")
        if selective_logic is None:
            selective_logic = extensions.get("selectiveLogic")
        if selective_logic is not None:
            # SillyTavern / Character Card 格式：selectiveLogic 用整数编码
            try:
                logic = logic_map.get(int(selective_logic), "any")
            except Exception:
                logic = "any"
        else:
            # 本程序导出的项目格式直接写 logic 字符串（any / all / none / not_all）
            text_logic = str(raw.get("logic") or "any").strip().lower()
            logic = text_logic if text_logic in WORLD_INFO_LOGIC_LABELS else "any"
        enabled = raw.get("enabled")
        if enabled is None:
            enabled = not _wi_bool(raw.get("disable"), False)
        else:
            enabled = _wi_bool(enabled, True)
        scan_depth = raw.get("scanDepth", raw.get("scan_depth", extensions.get("scan_depth", 0))) or 0
        case_value = raw.get("case_sensitive", raw.get("caseSensitive", extensions.get("case_sensitive")))
        case_sensitive = _wi_bool(case_value, False)
        use_regex = _wi_bool(raw.get("use_regex"), False)

        ## SillyTavern 原生的 /pattern/flags 只在其 key 列表里出现。把所有此类
        ## 关键词转成 Python 正则，并用内联 flag 保持 i/m/s 语义。
        converted_keys = []
        regex_flags_seen = False
        for item in keys:
            text = str(item)
            converted = False
            if len(text) >= 3 and text.startswith("/"):
                close = text.rfind("/")
                if close > 0:
                    flags = text[close + 1:].lower()
                    if all(ch in "ims" for ch in flags):
                        pattern = text[1:close]
                        if flags:
                            pattern = "(?%s:%s)" % (flags, pattern)
                        converted_keys.append(pattern)
                        regex_flags_seen = True
                        converted = True
            if not converted:
                converted_keys.append(text)
        if regex_flags_seen:
            keys = converted_keys
            use_regex = True
            ## 内联 flag 已固定每个正则的 i/m/s；避免外层 IGNORECASE 破坏 /x/ 语义。
            case_sensitive = True
        ## SillyTavern 的 character_book 把很多世界书参数放在 extensions 里；
        ## 本项目自有 JSON 仍优先使用顶层字段。
        probability_raw = raw.get("probability")
        if probability_raw is None:
            probability_raw = extensions.get("probability")
        try:
            probability_value = float(probability_raw) if probability_raw is not None else 100.0
        except Exception:
            probability_value = 100.0
        probability_from_ext = raw.get("probability") is None and extensions.get("probability") is not None
        if 0.0 <= probability_value <= 1.0 and (probability_from_ext or "useProbability" in raw or "useProbability" in extensions):
            probability_value *= 100.0
        probability = _wi_int(probability_value, 0, 100, 100)
        use_probability = raw.get("useProbability", extensions.get("useProbability"))
        if use_probability is not None and not _wi_bool(use_probability, True):
            probability = 100
        return {
            "comment": raw.get("comment") or raw.get("name") or "",
            "keys": keys,
            "secondary_keys": secondary,
            "logic": logic,
            "constant": _wi_bool(raw.get("constant"), False),
            "enabled": enabled,
            "use_regex": use_regex,
            "case_sensitive": case_sensitive,
            "order": _wi_int(raw.get("order", raw.get("insertion_order", 100)), 0, 999, 100),
            "probability": probability,
            "scan_depth": _wi_int(scan_depth, 0, 40, 0),
            "group": str(raw.get("group", extensions.get("group")) or "").strip(),
            "character": str(raw.get("character") or extensions.get("character") or "").strip(),
            "prevent_recursion": _wi_bool(raw.get("prevent_recursion", raw.get("preventRecursion", extensions.get("prevent_recursion"))), False),
            "exclude_recursion": _wi_bool(raw.get("exclude_recursion", raw.get("excludeRecursion", extensions.get("exclude_recursion"))), False),
            "content": raw.get("content") or "",
        }

    def import_world_info_data(data, character=""):
        # 支持通用列表与 SillyTavern World Info / character_book，返回 (新增数, 跳过数)
        if isinstance(data, builtins.dict) and "entries" not in data and isinstance(data.get("character_book"), builtins.dict):
            data = data["character_book"]
        if isinstance(data, builtins.dict):
            raw_entries = data.get("entries", data.get("world_info"))
            if isinstance(raw_entries, builtins.dict):
                raw_entries = list(raw_entries.values())
        elif isinstance(data, builtins.list):
            raw_entries = data
        else:
            raw_entries = None
        if not isinstance(raw_entries, builtins.list):
            raise ValueError("不是有效的世界书 JSON（需要 entries 列表或映射）")

        entries = get_world_info_entries()
        signatures = set()
        def _wi_duplicate_signature(e):
            return (
                tuple(e.get("keys") or []), tuple(e.get("secondary_keys") or []),
                e.get("logic") or "any", bool(e.get("constant", False)),
                bool(e.get("enabled", True)),
                int(e.get("order") if e.get("order") is not None else 100),
                int(e.get("probability", 100) if e.get("probability") is not None else 100),
                int(e.get("scan_depth", 0) or 0), bool(e.get("use_regex", False)),
                bool(e.get("case_sensitive", False)), str(e.get("group") or "").strip().casefold(),
                str(e.get("character") or "").strip().casefold(),
                bool(e.get("prevent_recursion", False)), bool(e.get("exclude_recursion", False)),
                (e.get("content") or "").strip(),
            )

        for e in entries:
            signatures.add(_wi_duplicate_signature(e))

        added = 0
        skipped = 0
        for raw in raw_entries:
            if len(entries) >= WORLD_INFO_MAX_ENTRIES:
                skipped += 1
                continue
            if not isinstance(raw, builtins.dict):
                skipped += 1
                continue
            fields = _wi_st_import_entry(raw)
            if not str(fields.get("character") or "").strip() and character:
                fields["character"] = str(character).strip()
            entry = _wi_normalize_entry(fields)
            if not entry:
                skipped += 1
                continue
            signature = _wi_duplicate_signature(entry)
            if signature in signatures:
                skipped += 1
                continue
            entry["id"] = "wi_" + uuid.uuid4().hex[:12]
            entries.append(entry)
            signatures.add(signature)
            added += 1

        if added:
            _write_world_info_entries(entries)
        return added, skipped

    def import_world_info_dialog():
        try:
            path = choose_file(
                get_prompt_dir(),
                "选择世界书 JSON",
                "世界书 JSON (*.json)\0*.json\0所有文件 (*.*)\0*.*\0\0",
                "json",
                '{"json"}',
                "JSON (*.json) | *.json",
            )
        except Exception as e:
            renpy.notify("打开文件选择框失败：" + str(e))
            return
        if not path:
            return
        try:
            data = _wi_decode_json(path)
            added, skipped = import_world_info_data(data)
        except Exception as e:
            renpy.notify("导入世界书失败：" + str(e))
            return
        if added:
            extra = ("，跳过 %d 条重复/无效" % skipped) if skipped else ""
            renpy.notify("已导入 %d 条世界书条目%s" % (added, extra))
        else:
            renpy.notify("没有新增条目（跳过 %d 条重复/无效条目）" % skipped)
        renpy.restart_interaction()

    def wi_edit_value(entry, key, default):
        if not isinstance(entry, builtins.dict):
            return default
        value = entry.get(key, default)
        try:
            return int(round(float(value)))
        except Exception:
            return default

    def wi_edit_joined(entry, key, regex=False):
        if not isinstance(entry, builtins.dict):
            return ""
        return ("\n" if regex else ", ").join(str(x) for x in (entry.get(key) or []))

    def world_info_character_label(value):
        value = str(value or "").strip()
        if not value:
            return "所有角色"
        try:
            for card in get_character_cards():
                if value in (card.get("filename"), card.get("name")):
                    return card.get("name") or value
        except Exception:
            pass
        return value + "（自定义）"

    def world_info_next_character(value):
        cards = get_character_cards()
        options = [""] + [c["filename"] for c in cards]
        value = str(value or "").strip()
        if not value:
            return options[1] if len(options) > 1 else ""
        for i, card in enumerate(cards):
            if value in (card.get("filename"), card.get("name")):
                return options[(i + 2) % len(options)]
        ## 自定义/已删除卡片的绑定不要在一次点击后悄悄清空；保留为可选项循环。
        if value not in options:
            options.append(value)
        return options[(options.index(value) + 1) % len(options)]



## ---------------------------------------------------------------------------
## 世界书管理界面
## ---------------------------------------------------------------------------

screen world_info_manager():
    modal True
    zorder 185

    add "#161616"

    $ entries = get_world_info_entries()
    $ wi_messages = getattr(store, "messages", []) or []
    $ wi_status = world_info_status(wi_messages)
    $ wi_enabled = bool(getattr(persistent, "world_info_enabled", True))
    if wi_enabled:
        $ wi_state_line = "命中 %d 条 / 已注入 %d 条 / 预算跳过 %d 条" % (wi_status["triggered"], wi_status["injected"], wi_status["skipped"])
    else:
        $ wi_state_line = "世界书已关闭，不会注入任何条目"
    default wi_test_text = ""
    default wi_test_value = ScreenVariableInputValue("wi_test_text")

    ## 打开时把键盘焦点切到「触发测试」输入框，避免按键落到背后的输入框。
    on "show" action wi_test_value.Enable()

    if wi_test_text.strip():
        $ wi_test_status = world_info_status([{"role": "user", "content": wi_test_text}])
    else:
        $ wi_test_status = None

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1240
        background "#1e1e1e"
        xpadding 28
        ypadding 20

        vbox:
            spacing 7
            xfill True

            text "世界书 World Info" color "#4caf50" size 34 bold True
            text "关键词触发式设定注入：命中后追加到请求的 system 内容，不写入本地聊天记录。软件不内置任何条目。" color "#aaaaaa" size 17

            hbox:
                spacing 12
                xfill True
                yalign 0.5

                if wi_enabled:
                    textbutton "世界书：开启":
                        text_size 18
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action Function(toggle_world_info_enabled)
                else:
                    textbutton "世界书：关闭":
                        text_size 18
                        text_color "#888888"
                        text_hover_color "#ffffff"
                        action Function(toggle_world_info_enabled)

                text "扫描最近" color "#b5b5b5" size 16 yalign 0.5
                textbutton "-":
                    text_size 20
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(adjust_world_info_setting, "scan_depth", -1)
                text (str(persistent.world_info_scan_depth)) color "#ffffff" size 18 xminimum 28 text_align 0.5 yalign 0.5
                textbutton "+":
                    text_size 20
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(adjust_world_info_setting, "scan_depth", 1)
                text "条消息" color "#b5b5b5" size 16 yalign 0.5

                null width 6
                text "注入预算" color "#b5b5b5" size 16 yalign 0.5
                textbutton "-":
                    text_size 20
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(adjust_world_info_setting, "budget", -1)
                text (str(persistent.world_info_budget)) color "#ffffff" size 18 xminimum 52 text_align 0.5 yalign 0.5
                textbutton "+":
                    text_size 20
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(adjust_world_info_setting, "budget", 1)
                text "tokens" color "#b5b5b5" size 16 yalign 0.5

                null width 8
                textbutton "导入 JSON":
                    text_size 18
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(import_world_info_dialog)
                textbutton "恢复默认":
                    text_size 18
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(reset_world_info_settings)

            hbox:
                spacing 12
                xfill True
                yalign 0.5
                text "递归深度" color "#b5b5b5" size 16 yalign 0.5
                textbutton "-":
                    text_size 20
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(adjust_world_info_setting, "recursion_depth", -1)
                text (str(persistent.world_info_recursion_depth)) color "#ffffff" size 18 xminimum 28 text_align 0.5 yalign 0.5
                textbutton "+":
                    text_size 20
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Function(adjust_world_info_setting, "recursion_depth", 1)
                text "层（0 = 关闭递归；已触发条目的正文可在后续层继续匹配其他条目）" color "#b5b5b5" size 15 yalign 0.5

            hbox:
                spacing 12
                xfill True
                yalign 0.5

                text "当前对话：" color "#b5b5b5" size 16 yalign 0.5
                text wi_state_line color "#bdbdbd" size 16 yalign 0.5
                null width 12
                text "触发测试：" color "#b5b5b5" size 16 yalign 0.5
                frame:
                    background "#2a2a2a"
                    xsize 360
                    ysize 34
                    xpadding 10
                    ypadding 4
                    button:
                        style "st_input_focus_button"
                        xfill True
                        ysize 26
                        xpadding 0
                        ypadding 0
                        key_events True
                        action wi_test_value.Enable()
                        input:
                            value wi_test_value
                            xsize 340
                            color "#ffffff"
                            size 16
                            copypaste True
                if wi_test_status is not None:
                    $ wi_test_line = "测试文字命中 %d 条" % wi_test_status["injected"]
                    text wi_test_line color "#bdbdbd" size 16 yalign 0.5

            frame:
                background "#2a2a2a"
                xfill True
                ysize 412
                xpadding 12
                ypadding 9

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 394

                    vbox:
                        spacing 8
                        xfill True

                        if not entries:
                            text "世界书为空。\n\n点击下方「新建条目」添加关键词触发的设定，或「导入 JSON」导入 SillyTavern World Info / 通用世界书 JSON。\n软件不内置任何世界书条目。" color "#8a8a8a" size 19 line_spacing 6
                        else:
                            for entry in entries:
                                frame:
                                    background "#242424"
                                    xfill True
                                    xpadding 14
                                    ypadding 9

                                    hbox:
                                        spacing 12
                                        xfill True

                                        vbox:
                                            xsize 870
                                            spacing 3
                                            hbox:
                                                spacing 8
                                                if entry["constant"]:
                                                    text "常驻" color "#e0b252" size 15 yalign 0.5
                                                else:
                                                    text "关键词" color "#bdbdbd" size 15 yalign 0.5
                                                $ wi_title = entry["comment"] or ("条目 " + entry["id"][-6:])
                                                text escape_ui_text(wi_title) color "#ffffff" size 18 bold True substitute False
                                                if not entry["enabled"]:
                                                    text "已停用" color "#e57373" size 14 yalign 0.5
                                            if entry["keys"]:
                                                $ wi_keys_text = "、".join(entry["keys"])
                                            else:
                                                $ wi_keys_text = "无（仅常驻）"
                                            if entry["secondary_keys"]:
                                                $ wi_sec_text = " / 次要：" + "、".join(entry["secondary_keys"])
                                            else:
                                                $ wi_sec_text = ""
                                            text escape_ui_text("关键词：" + wi_keys_text + wi_sec_text) color "#bdbdbd" size 14 substitute False
                                            $ wi_preview = re.sub(r"\s+", " ", entry["content"]).strip()
                                            if len(wi_preview) > 62:
                                                $ wi_preview = wi_preview[:62] + "…"
                                            text escape_ui_text("内容：" + wi_preview) color "#b5b5b5" size 14 substitute False

                                        vbox:
                                            yalign 0.5
                                            spacing 2
                                            hbox:
                                                spacing 12
                                                if entry["enabled"]:
                                                    textbutton "停用":
                                                        text_size 17
                                                        text_color "#bdbdbd"
                                                        text_hover_color "#ffffff"
                                                        action Function(toggle_world_info_entry, entry["id"])
                                                else:
                                                    textbutton "启用":
                                                        text_size 17
                                                        text_color "#bdbdbd"
                                                        text_hover_color "#ffffff"
                                                        action Function(toggle_world_info_entry, entry["id"])
                                                textbutton "编辑":
                                                    text_size 17
                                                    text_color "#bdbdbd"
                                                    text_hover_color "#ffffff"
                                                    action Show("world_info_editor", entry=entry)
                                                textbutton "删除":
                                                    text_size 17
                                                    text_color "#e57373"
                                                    text_hover_color "#ffffff"
                                                    action Function(delete_world_info_entry, entry["id"])
                                            if entry["scan_depth"]:
                                                $ wi_scan_text = str(entry["scan_depth"]) + " 条"
                                            else:
                                                $ wi_scan_text = "全局"
                                            $ wi_meta = "顺序 %d / 概率 %d%% / 扫描 %s" % (entry["order"], entry["probability"], wi_scan_text)
                                            if entry.get("group"):
                                                $ wi_meta += " / 分组 " + str(entry.get("group"))
                                            if entry.get("character"):
                                                $ wi_meta += " / 角色 " + world_info_character_label(entry.get("character"))
                                            if entry.get("prevent_recursion"):
                                                $ wi_meta += " / 不继续递归"
                                            if entry.get("exclude_recursion"):
                                                $ wi_meta += " / 不被递归触发"
                                            text escape_ui_text(wi_meta) color "#8a8a8a" size 13 substitute False

            fixed:
                xfill True
                ysize 40
                hbox:
                    spacing 14
                    xalign 0.0
                    yalign 0.5
                    textbutton "新建条目":
                        text_size 20
                        text_color "#ffffff"
                        text_hover_color "#4caf50"
                        action Show("world_info_editor", entry=None)

                    if wi_status["text"]:
                        $ wi_preview_text = re.sub(r"\s+", " ", wi_status["text"]).strip()
                        if len(wi_preview_text) > 40:
                            $ wi_preview_text = wi_preview_text[:40] + "…"
                        text escape_ui_text("本次注入预览：" + wi_preview_text) color "#8a8a8a" size 14 yalign 0.5 substitute False

                textbutton "关闭":
                    xalign 1.0
                    yalign 0.5
                    text_size 20
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Hide("world_info_manager")



## ---------------------------------------------------------------------------
## 世界书条目编辑界面
## ---------------------------------------------------------------------------

screen world_info_editor(entry=None):
    modal True
    zorder 210

    add "#121212"

    default wi_comment = (entry or {}).get("comment", "")
    default wi_use_regex = bool((entry or {}).get("use_regex", False))
    default wi_keys = wi_edit_joined(entry, "keys", wi_use_regex)
    default wi_secondary = wi_edit_joined(entry, "secondary_keys", wi_use_regex)
    default wi_logic = (entry or {}).get("logic", "any")
    default wi_constant = bool((entry or {}).get("constant", False))
    default wi_order = wi_edit_value(entry, "order", 100)
    default wi_probability = wi_edit_value(entry, "probability", 100)
    default wi_scan = wi_edit_value(entry, "scan_depth", 0)
    default wi_group = (entry or {}).get("group", "")
    default wi_character = (entry or {}).get("character", "")
    default wi_prevent_recursion = bool((entry or {}).get("prevent_recursion", False))
    default wi_exclude_recursion = bool((entry or {}).get("exclude_recursion", False))
    default wi_content = (entry or {}).get("content", "")
    default wi_comment_value = ScreenVariableInputValue("wi_comment")
    default wi_keys_value = ScreenVariableInputValue("wi_keys")
    default wi_secondary_value = ScreenVariableInputValue("wi_secondary")
    default wi_group_value = ScreenVariableInputValue("wi_group")
    default wi_content_value = ScreenVariableInputValue("wi_content")
    $ wi_entry_id = (entry or {}).get("id", "")

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1140
        background "#1e1e1e"
        xpadding 34
        ypadding 20

        vbox:
            spacing 6
            xfill True

            if wi_entry_id:
                text "编辑世界书条目" color "#4caf50" size 30 bold True
            else:
                text "新建世界书条目" color "#4caf50" size 30 bold True
            text "非常驻条目至少填一个关键词；常驻条目勾选后无需关键词始终参与注入。修改后下一次请求生效。" color "#aaaaaa" size 16

            hbox:
                spacing 14
                xfill True
                yalign 0.5

                vbox:
                    xsize 720
                    spacing 3
                    text "备注 / 标题（可选）" color "#bdbdbd" size 16
                    frame:
                        background "#2a2a2a"
                        xfill True
                        ysize 40
                        xpadding 8
                        ypadding 4
                        button:
                            style "st_input_focus_button"
                            xfill True
                            ysize 32
                            xpadding 6
                            ypadding 4
                            key_events True
                            action wi_comment_value.Enable()
                            input:
                                value wi_comment_value
                                xsize 690
                                color "#ffffff"
                                size 18
                                copypaste True
                                yalign 0.5

                vbox:
                    spacing 3
                    yalign 0.5
                    if wi_constant:
                        textbutton "常驻条目：是（无需关键词）":
                            text_size 18
                            text_color "#e0b252"
                            text_hover_color "#ffffff"
                            action ToggleScreenVariable("wi_constant")
                    else:
                        textbutton "常驻条目：否（按关键词触发）":
                            text_size 18
                            text_color "#888888"
                            text_hover_color "#ffffff"
                            action ToggleScreenVariable("wi_constant")

            hbox:
                spacing 12
                xfill True
                yalign 0.5

                vbox:
                    xsize 270
                    spacing 3
                    text "互斥分组（可选，同组每轮只注入 order 最高的一条）" color "#bdbdbd" size 15
                    frame:
                        background "#2a2a2a"
                        xsize 270
                        ysize 36
                        xpadding 8
                        ypadding 4
                        button:
                            style "st_input_focus_button"
                            xfill True
                            ysize 28
                            xpadding 4
                            ypadding 2
                            key_events True
                            action wi_group_value.Enable()
                            input:
                                value wi_group_value
                                xsize 250
                                color "#ffffff"
                                size 17
                                copypaste True
                                yalign 0.5

                vbox:
                    xsize 330
                    spacing 3
                    text "角色绑定（留空 = 所有角色）" color "#bdbdbd" size 15
                    textbutton escape_ui_text("当前：" + world_info_character_label(wi_character) + "（点击切换）") substitute False:
                        text_size 16
                        text_color ("#8fd694" if wi_character else "#bdbdbd")
                        text_hover_color "#ffffff"
                        action SetScreenVariable("wi_character", world_info_next_character(wi_character))

                vbox:
                    spacing 3
                    yalign 0.5
                    text "递归选项" color "#bdbdbd" size 15
                    hbox:
                        spacing 14
                        textbutton ("可被递归触发：" + ("是" if not wi_exclude_recursion else "否")):
                            text_size 15
                            text_color ("#8fd694" if not wi_exclude_recursion else "#888888")
                            text_hover_color "#ffffff"
                            action ToggleScreenVariable("wi_exclude_recursion")
                        textbutton ("其正文继续触发：" + ("否" if wi_prevent_recursion else "是")):
                            text_size 15
                            text_color ("#888888" if wi_prevent_recursion else "#8fd694")
                            text_hover_color "#ffffff"
                            action ToggleScreenVariable("wi_prevent_recursion")

            vbox:
                spacing 3
                if wi_use_regex:
                    text "关键词（正则表达式，每行一个；编辑时保留导入的正则与大小写设置）" color "#bdbdbd" size 16
                else:
                    text "关键词（逗号、顿号或换行分隔；最近消息中任一命中即触发）" color "#bdbdbd" size 16
                frame:
                    background "#2a2a2a"
                    xfill True
                    ysize 40
                    xpadding 8
                    ypadding 4
                    button:
                        style "st_input_focus_button"
                        xfill True
                        ysize 32
                        xpadding 6
                        ypadding 4
                        key_events True
                        action wi_keys_value.Enable()
                        input:
                            value wi_keys_value
                            xsize 1040
                            color "#ffffff"
                            size 18
                            copypaste True
                            yalign 0.5

            hbox:
                spacing 10
                xfill True
                yalign 0.5

                vbox:
                    xsize 680
                    spacing 3
                    text "次要关键词（可选）" color "#bdbdbd" size 16
                    frame:
                        background "#2a2a2a"
                        xfill True
                        ysize 40
                        xpadding 8
                        ypadding 4
                        button:
                            style "st_input_focus_button"
                            xfill True
                            ysize 32
                            xpadding 6
                            ypadding 4
                            key_events True
                            action wi_secondary_value.Enable()
                            input:
                                value wi_secondary_value
                                xsize 650
                                color "#ffffff"
                                size 18
                                copypaste True
                                yalign 0.5

                vbox:
                    spacing 3
                    yalign 0.5
                    text "次要匹配方式" color "#bdbdbd" size 15
                    hbox:
                        spacing 10
                        for logic_key, logic_label in [("any", "任一"), ("all", "全部"), ("none", "全不"), ("not_all", "不全")]:
                            if wi_logic == logic_key:
                                textbutton logic_label:
                                    text_size 17
                                    text_color "#4caf50"
                                    text_hover_color "#ffffff"
                                    action SetScreenVariable("wi_logic", logic_key)
                            else:
                                textbutton logic_label:
                                    text_size 17
                                    text_color "#bdbdbd"
                                    text_hover_color "#ffffff"
                                    action SetScreenVariable("wi_logic", logic_key)

            frame:
                background "#2a2a2a"
                xfill True
                ysize 58
                xpadding 14
                ypadding 6

                hbox:
                    spacing 22
                    yalign 0.5

                    text "优先级" color "#b5b5b5" size 16 yalign 0.5
                    textbutton "-":
                        text_size 20
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action SetScreenVariable("wi_order", max(0, wi_order - 10))
                    text (str(wi_order)) color "#ffffff" size 19 xminimum 42 text_align 0.5 yalign 0.5
                    textbutton "+":
                        text_size 20
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action SetScreenVariable("wi_order", min(999, wi_order + 10))

                    text "概率" color "#b5b5b5" size 16 yalign 0.5
                    textbutton "-":
                        text_size 20
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action SetScreenVariable("wi_probability", max(0, wi_probability - 10))
                    $ wi_prob_text = str(wi_probability) + "%"
                    text wi_prob_text color "#ffffff" size 19 xminimum 58 text_align 0.5 yalign 0.5
                    textbutton "+":
                        text_size 20
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action SetScreenVariable("wi_probability", min(100, wi_probability + 10))

                    text "扫描深度" color "#b5b5b5" size 16 yalign 0.5
                    textbutton "-":
                        text_size 20
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action SetScreenVariable("wi_scan", max(0, wi_scan - 1))
                    if wi_scan == 0:
                        text "跟随全局" color "#ffffff" size 18 xminimum 80 text_align 0.5 yalign 0.5
                    else:
                        $ wi_scan_edit_text = str(wi_scan) + " 条"
                        text wi_scan_edit_text color "#ffffff" size 18 xminimum 80 text_align 0.5 yalign 0.5
                    textbutton "+":
                        text_size 20
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action SetScreenVariable("wi_scan", min(40, wi_scan + 1))

            vbox:
                spacing 3
                text "注入内容（支持玩家名 / 用户 / 角色名占位符，可多行输入）" color "#bdbdbd" size 16
                frame:
                    background "#2a2a2a"
                    xfill True
                    ysize 200
                    xpadding 10
                    ypadding 8
                    button:
                        style "st_input_focus_button"
                        xfill True
                        ysize 184
                        xpadding 8
                        ypadding 4
                        key_events True
                        action wi_content_value.Enable()
                        viewport:
                            mousewheel True
                            draggable True
                            scrollbars "vertical"
                            xfill True
                            ysize 176
                            vbox:
                                xsize 1010
                                input:
                                    value wi_content_value
                                    xsize 1010
                                    color "#ffffff"
                                    size 18
                                    line_spacing 3
                                    multiline True
                                    copypaste True

            hbox:
                spacing 34
                xalign 0.5

                textbutton "保存":
                    text_size 23
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action Function(save_world_info_entry, wi_comment, wi_keys, wi_secondary, wi_logic, wi_constant, wi_order, wi_probability, wi_scan, wi_content, wi_entry_id, wi_group, wi_character, wi_prevent_recursion, wi_exclude_recursion)

                textbutton "取消":
                    text_size 23
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action Hide("world_info_editor")
