## ============================================================================
## character_cards.rpy — 角色卡存储、V2/PNG 导入导出、头像与界面
## ============================================================================
## 角色卡保存在用户数据目录（config.savedir/character_cards/*.json），
## 头像保存为同目录同名的 .png；不内置任何角色卡，也不内置任何提示词。
##
## 支持格式：
##   - Character Card V2 / V3（spec = chara_card_v2 / chara_card_v3，内容在 data 字段）
##   - SillyTavern 常见扁平字段（name / description / personality / scenario /
##     system_prompt / first_mes / alternate_greetings / mes_example / tags / creator）
##   - PNG 角色卡（tEXt / iTXt 中的 chara / ccv3：Base64 JSON）
##   - 内嵌世界书 character_book（导入时写入世界书）
##
## 项目内卡片字段（JSON）：
##   name             角色 / 世界名（必填，用作气泡名称与 {{char}}）
##   description      System Prompt 正文（必填；由 system_prompt / description /
##                    personality / scenario / mes_example 合并而来）
##   first_message    开场白（可选；first_mes 兼容；留空则开始时由模型生成）
##   alternate_greetings  备用开场白列表
##   tags             标签列表
##   author / version / creator_notes / post_history_instructions / character_book
## ============================================================================

init python:
    import builtins
    import copy
    import hashlib
    import json
    import os
    import re

    CARD_FILE_MAX_BYTES = 512 * 1024
    CARD_PNG_MAX_BYTES = 4 * 1024 * 1024
    # 字段长度上限：角色卡正文会直接成为 System Prompt，需与 .md 导入保持同样的上限，
    # 防止超长角色卡把模型上下文撑爆（导致 API 400 / 413）。
    CARD_MAX_NAME_CHARS = 120
    CARD_MAX_DESCRIPTION_CHARS = 30000
    CARD_MAX_FIRST_MESSAGE_CHARS = 8000
    CARD_MAX_ALT_GREETINGS = 20
    CARD_MAX_EXTRA_CHARS = 4000

    def get_character_cards_dir():
        """角色卡库目录（用户数据目录，打包后仍可写）。"""
        path = os.path.join(config.savedir, "character_cards")
        os.makedirs(path, exist_ok=True)
        return path

    def _card_path(filename):
        return os.path.join(get_character_cards_dir(), sanitize_filename(filename, "card.json"))

    def get_card_avatar_path(card_filename):
        """卡片头像路径：与卡片 JSON 同目录、同文件名主干 + .png。"""
        if not card_filename:
            return ""
        base = sanitize_filename(card_filename, "card.json")
        stem = os.path.splitext(base)[0]
        return os.path.join(get_character_cards_dir(), stem + ".png")

    def normalize_character_card(data):
        """
        把任意来源（V2/V3 嵌套 data、ST 扁平字段、项目内格式）的 JSON 字典整理成统一格式。
        缺少必填字段时抛出 ValueError。
        """
        if not isinstance(data, builtins.dict):
            raise ValueError("角色卡必须是一个 JSON 对象")

        # V2 / V3：正文在 data 字段里；没有 spec 时，只要顶层缺 name 也按嵌套处理
        src = data
        spec = str(data.get("spec") or "").lower()
        inner = data.get("data")
        if isinstance(inner, builtins.dict) and (spec.startswith("chara_card") or ("name" not in data and "char_name" not in data)):
            src = inner

        def _get(*keys):
            for k in keys:
                v = src.get(k)
                if v not in (None, ""):
                    return v
            for k in keys:
                v = data.get(k)
                if v not in (None, ""):
                    return v
            return ""

        name = str(_get("name", "char_name") or "").strip()[:CARD_MAX_NAME_CHARS]
        system_prompt = str(_get("system_prompt") or "").strip()
        desc = str(_get("description") or "").strip()
        personality = str(_get("personality") or "").strip()
        scenario = str(_get("scenario") or "").strip()
        mes_example = str(_get("mes_example") or "").strip()

        parts = []
        if system_prompt:
            parts.append(system_prompt)
        if desc:
            parts.append(desc)
        if personality:
            parts.append("【性格】" + personality)
        if scenario:
            parts.append("【场景】" + scenario)
        if mes_example:
            parts.append("【对话示例】\n" + mes_example)
        description = "\n\n".join(parts)[:CARD_MAX_DESCRIPTION_CHARS]

        if not name:
            raise ValueError("缺少角色名称（name）")
        if not description:
            raise ValueError("缺少 System Prompt 内容（description / system_prompt）")

        first = str(_get("first_message", "first_mes") or "").strip()[:CARD_MAX_FIRST_MESSAGE_CHARS]
        alts_raw = _get("alternate_greetings") or []
        alts = []
        if isinstance(alts_raw, builtins.list):
            for item in alts_raw[:CARD_MAX_ALT_GREETINGS]:
                item = str(item).strip()[:CARD_MAX_FIRST_MESSAGE_CHARS]
                if item:
                    alts.append(item)
        if not first and alts:
            first = alts[0]

        tags_raw = _get("tags") or []
        tags = []
        if isinstance(tags_raw, builtins.str):
            tags = [t.strip()[:40] for t in re.split(r"[,，、]", tags_raw) if t.strip()][:30]
        elif isinstance(tags_raw, builtins.list):
            tags = [str(t).strip()[:40] for t in tags_raw if str(t).strip()][:30]

        # 内嵌世界书 character_book：保留条目（导入时写入世界书；导出 PNG 时原样带回）
        book_raw = _get("character_book")
        character_book = None
        if isinstance(book_raw, builtins.dict):
            raw_entries = book_raw.get("entries")
            entries = []
            if isinstance(raw_entries, builtins.list):
                for raw in raw_entries:
                    if isinstance(raw, builtins.dict) and str(raw.get("content") or "").strip():
                        entries.append(raw)
            if entries:
                character_book = {"entries": entries}
        extensions_raw = _get("extensions")
        extensions = copy.deepcopy(extensions_raw) if isinstance(extensions_raw, builtins.dict) else {}

        return {
            "name": name,
            "description": description,
            "first_message": first,
            "alternate_greetings": alts,
            "tags": tags,
            "author": str(_get("author", "creator") or "").strip()[:CARD_MAX_NAME_CHARS],
            "version": str(_get("version", "character_version") or "").strip()[:CARD_MAX_NAME_CHARS],
            "creator_notes": str(_get("creator_notes") or "").strip()[:CARD_MAX_EXTRA_CHARS],
            "post_history_instructions": str(_get("post_history_instructions") or "").strip()[:CARD_MAX_EXTRA_CHARS],
            "character_book": character_book,
            "extensions": extensions,
        }

    def _decode_json_file(path):
        with open(path, "rb") as f:
            raw = f.read()
        if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
            text = raw.decode("utf-16")
        else:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("gb18030")
        return json.loads(text)

    def load_character_card(filename):
        """读取并规范化指定角色卡，返回带 filename 的字典。"""
        path = _card_path(filename)
        if not os.path.isfile(path):
            raise ValueError("找不到角色卡文件")
        data = normalize_character_card(_decode_json_file(path))
        data["filename"] = os.path.basename(path)
        return data

    def get_character_cards():
        """返回角色卡库中的全部有效角色卡，按名称排序。"""
        cards = []
        try:
            dirpath = get_character_cards_dir()
            for filename in os.listdir(dirpath):
                if not filename.lower().endswith(".json"):
                    continue
                try:
                    cards.append(load_character_card(filename))
                except Exception:
                    continue
        except Exception:
            pass
        cards.sort(key=lambda c: c["name"].lower())
        return cards

    def character_card_content_signature(card):
        """按规范化后的卡片内容生成稳定指纹（不包含文件名与头像文件）。

        同一张卡从 JSON 或 PNG 导入、文件名叫什么，都不影响指纹；dict 键顺序
        与标签顺序不计入内容差异。
        """
        if not isinstance(card, builtins.dict):
            return ""
        data = {k: v for k, v in card.items() if k != "filename"}
        ## 标签是无序集合；仅顺序不同不应被当成另一张卡。
        if isinstance(data.get("tags"), builtins.list):
            data["tags"] = sorted(str(tag) for tag in data["tags"])
        try:
            canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            return hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()
        except Exception:
            return ""

    def find_duplicate_character_card(card, exclude_filename=""):
        """返回内容相同的已有角色卡；exclude_filename 用于编辑时排除自身。"""
        signature = character_card_content_signature(card)
        if not signature:
            return None
        for existing in get_character_cards():
            if exclude_filename and existing.get("filename") == exclude_filename:
                continue
            if character_card_content_signature(existing) == signature:
                return existing
        return None

    # ------------------------------------------------------------------------
    # 头像显示（PNG 角色卡图片 / 导入的 PNG）
    # ------------------------------------------------------------------------
    _AVATAR_DISPLAY_CACHE = {}
    _AVATAR_DISPLAY_CACHE_MAX = 64
    _CARD_AVATAR_PENDING = {"bytes": b"", "name": ""}
    _CARD_AVATAR_PREVIEW = {"digest": None, "disp": None, "dims": None}

    def _avatar_png_dimensions(data):
        """从 PNG IHDR 读宽高；只需用于决定中心方形裁切区域。"""
        try:
            if (len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n"
                    and data[12:16] == b"IHDR"):
                width = int.from_bytes(data[16:20], "big")
                height = int.from_bytes(data[20:24], "big")
                if width > 0 and height > 0:
                    return width, height
        except Exception:
            pass
        return None

    def _square_avatar_transform(disp, dims, size):
        """把任意比例的图片中心裁成正方形并缩到 size×size。"""
        try:
            size = int(size)
            if dims:
                width, height = dims
                side = min(width, height)
                left = (width - side) // 2
                top = (height - side) // 2
                return renpy.display.transform.Transform(
                    disp, crop=(left, top, side, side), xysize=(size, size)
                )
            ## 未知图片格式：至少保证完整显示在框内，绝不溢出。
            return renpy.display.transform.Transform(disp, xysize=(size, size), fit="contain")
        except Exception:
            return None

    def get_character_avatar_displayable(card_filename=None, size=44):
        """
        返回卡片头像的 Ren'Py 可显示对象（正方形裁切）；没有头像时返回 None。
        不传 card_filename 时使用当前角色卡（persistent.character_card_file）。
        注意 Ren'Py 的 fit="cover" 只放大/缩小、不裁切；非正方形头像必须先
        计算中心 square 的 crop，再缩到 size×size，否则会溢出固定尺寸框。
        """
        if card_filename is None:
            card_filename = getattr(persistent, "character_card_file", "") or ""
        path = get_card_avatar_path(card_filename) if card_filename else ""
        if not path or not os.path.isfile(path):
            return None
        try:
            st = os.stat(path)
            key = (st.st_mtime_ns, st.st_size)
            cached = _AVATAR_DISPLAY_CACHE.get(path)
            if cached is None or cached[0] != key:
                with open(path, "rb") as f:
                    data = f.read()
                disp = renpy.display.im.Data(data, os.path.basename(path))
                dims = _avatar_png_dimensions(data)
                if path not in _AVATAR_DISPLAY_CACHE and len(_AVATAR_DISPLAY_CACHE) >= _AVATAR_DISPLAY_CACHE_MAX:
                    _AVATAR_DISPLAY_CACHE.pop(next(iter(_AVATAR_DISPLAY_CACHE)))
                _AVATAR_DISPLAY_CACHE[path] = (key, disp, dims)
                cached = _AVATAR_DISPLAY_CACHE[path]
            dims = cached[2] if len(cached) > 2 else None
            return _square_avatar_transform(cached[1], dims, size)
        except Exception:
            return None

    def reset_card_avatar_pending():
        """关闭/重新打开编辑器时丢弃尚未保存的头像选择。"""
        _CARD_AVATAR_PENDING["bytes"] = b""
        _CARD_AVATAR_PENDING["name"] = ""
        _CARD_AVATAR_PREVIEW.update({"digest": None, "disp": None, "dims": None})

    def get_card_avatar_pending_bytes():
        return _CARD_AVATAR_PENDING.get("bytes") or b""

    def get_card_avatar_pending_name():
        return _CARD_AVATAR_PENDING.get("name") or ""

    def get_card_avatar_pending_displayable(size=64):
        """编辑器里的待保存头像预览；没有选择时返回 None。"""
        data = get_card_avatar_pending_bytes()
        if not data:
            return None
        try:
            digest = hashlib.sha256(data).hexdigest()
            if _CARD_AVATAR_PREVIEW.get("digest") != digest:
                disp = renpy.display.im.Data(data, "card_avatar_pending.png")
                _CARD_AVATAR_PREVIEW.update({
                    "digest": digest, "disp": disp, "dims": _avatar_png_dimensions(data),
                })
            return _square_avatar_transform(
                _CARD_AVATAR_PREVIEW["disp"], _CARD_AVATAR_PREVIEW["dims"], size
            )
        except Exception:
            return None

    def choose_character_card_avatar_png():
        """界面动作：只选择并校验 PNG 头像，先预览；保存角色卡时才写盘。"""
        try:
            path = choose_file(
                get_character_cards_dir(),
                "选择 PNG 头像",
                "PNG 图片 (*.png)\0*.png\0所有文件 (*.*)\0*.*\0\0",
                "png",
                '{"png"}',
                "PNG 图片 (*.png) | *.png",
            )
        except Exception as e:
            renpy.notify("打开头像文件选择框失败：" + str(e))
            return
        if not path:
            return
        try:
            if os.path.splitext(path)[1].lower() != ".png":
                raise ValueError("头像只支持 .png 文件")
            if os.path.getsize(path) > CARD_PNG_MAX_BYTES:
                raise ValueError("PNG 头像超过 4 MB 上限")
            with open(path, "rb") as f:
                data = f.read(CARD_PNG_MAX_BYTES + 1)
            if len(data) > CARD_PNG_MAX_BYTES:
                raise ValueError("PNG 头像超过 4 MB 上限")
            ## 与角色卡 PNG 共用结构校验：PNG 签名、IHDR、CRC、IEND、像素上限。
            _png_parse_chunks(data)
            if not _avatar_png_dimensions(data):
                raise ValueError("不是有效的 PNG 图片")
        except Exception as e:
            renpy.notify("导入 PNG 头像失败：" + str(e))
            return
        _CARD_AVATAR_PENDING["bytes"] = data
        _CARD_AVATAR_PENDING["name"] = os.path.basename(path)
        renpy.notify("已选择 PNG 头像，保存角色卡后生效")
        renpy.restart_interaction()

    def _unique_card_filename(name):
        # 只去掉真正的 .json 后缀；名字里的点（如 "Dr. Smith"）要保留
        stem = sanitize_filename(name, "card")
        if stem.lower().endswith(".json"):
            stem = stem[:-5]
        stem = re.sub(r'[<>:"/\\|?*]', "_", stem).strip(" .") or "card"
        candidate = stem[:64] + ".json"
        dirpath = get_character_cards_dir()
        index = 2
        while os.path.exists(os.path.join(dirpath, candidate)):
            candidate = "%s_%d.json" % (stem[:60], index)
            index += 1
        return candidate

    def get_character_greetings(card):
        """返回角色卡的可用开场白列表：首个正常开场白 + 备用开场白（去重）。"""
        if not isinstance(card, builtins.dict):
            return []
        out = []
        first = str(card.get("first_message") or "").strip()
        if first:
            out.append(first)
        for raw in (card.get("alternate_greetings") or []):
            text = str(raw or "").strip()
            if text and text not in out:
                out.append(text)
        return out

    def use_character_card(filename, message=None, first_message_override=None):
        """
        使用一张角色卡：把它的 description 设为当前 System Prompt，
        并记录角色名、开场白、头像来源（character_card_file）与当前角色卡文件名。
        """
        try:
            card = load_character_card(filename)
        except Exception as e:
            renpy.notify("读取角色卡失败：" + str(e))
            return
        persistent.system_prompt = card["description"]
        persistent.prompt_source = "角色卡：" + card["name"]
        persistent.prompt_sync_locked = False
        persistent.character_name = card["name"]
        persistent.character_first_message = (first_message_override if first_message_override is not None
                                              else card["first_message"])
        persistent.character_card_file = card["filename"]
        persistent.character_post_history_instructions = card.get("post_history_instructions") or ""
        ## 使用角色卡是明确的“换人设/换提示词”动作：当前正在单聊时立即把
        ## 新提示词提交进会话快照，避免角色名已换、system 还是旧卡的半分裂状态。
        try:
            if getattr(store, "messages", None) and not getattr(store, "is_group_chat", False):
                apply_system_prompt()
        except Exception:
            pass
        renpy.notify(message or ("已使用角色卡《%s》" % card["name"]))
        renpy.restart_interaction()

    def choose_character_greeting(filename, index):
        """选用一张角色卡的某个开场白（主开场白或备用开场白）并启用该卡。"""
        try:
            card = load_character_card(filename)
        except Exception as e:
            renpy.notify("读取角色卡失败：" + str(e))
            return
        greetings = get_character_greetings(card)
        try:
            idx = int(index)
        except Exception:
            idx = -1
        if idx < 0 or idx >= len(greetings):
            renpy.notify("找不到该开场白")
            return
        chosen = greetings[idx]
        use_character_card(
            filename,
            "已使用角色卡《%s》，并选用第 %d 个开场白（新会话生效）" % (card["name"], idx + 1),
            first_message_override=chosen,
        )

    def save_character_card_fields(name, tags, description, first_message, filename=""):
        """
        界面动作：保存角色卡（新建或编辑），随后立即设为当前角色卡。
        编辑已有角色卡时保留导入的扩展字段（creator_notes / character_book 等）；
        若编辑器里选择了 PNG 头像，则写入/替换同名 .png 头像。
        """
        raw = {}
        if filename:
            try:
                existing = load_character_card(filename)
                for k in ("alternate_greetings", "author", "version", "creator_notes",
                          "post_history_instructions", "character_book", "extensions"):
                    if k in existing:
                        raw[k] = existing[k]
            except Exception:
                raw = {}
        raw.update({
            "name": name,
            "tags": tags,
            "description": description,
            "first_message": first_message,
        })
        try:
            card = normalize_character_card(raw)
        except Exception as e:
            renpy.notify("保存失败：" + str(e))
            return

        exclude_name = sanitize_filename(filename, "card.json") if filename else ""
        duplicate = find_duplicate_character_card(card, exclude_filename=exclude_name)
        if duplicate and filename:
            ## 允许继续保存“本来就已经重复”的旧数据（内容未变）；把一张卡改成
            ## 与另一张完全相同，或新建重复卡，都不能再增加重复。
            try:
                old_sig = character_card_content_signature(load_character_card(filename))
            except Exception:
                old_sig = ""
            if old_sig and old_sig == character_card_content_signature(card):
                duplicate = None
        if duplicate:
            renpy.notify("已存在相同内容的角色卡《%s》，未重复保存" % duplicate.get("name", "未命名"))
            return

        dirpath = get_character_cards_dir()
        if filename:
            target = os.path.join(dirpath, sanitize_filename(filename, "card.json"))
        else:
            target = os.path.join(dirpath, _unique_card_filename(card["name"]))

        try:
            with open(target, "w", encoding="utf-8", newline="\n") as f:
                json.dump(card, f, ensure_ascii=False, indent=2)
        except Exception as e:
            renpy.notify("写入角色卡失败：" + str(e))
            return

        base = os.path.basename(target)
        avatar_bytes = get_card_avatar_pending_bytes()
        avatar_warning = ""
        if avatar_bytes:
            if _save_card_avatar(base, avatar_bytes):
                reset_card_avatar_pending()
            else:
                avatar_warning = "；但 PNG 头像写入失败，请检查用户数据目录"
        else:
            reset_card_avatar_pending()
        use_character_card(base, "已保存并使用角色卡《%s》%s" % (card["name"], avatar_warning))
        ## 保存成功才关闭编辑弹窗；失败时保留弹窗，避免丢失已输入内容
        try:
            renpy.hide_screen("character_card_editor")
        except Exception:
            pass

    # ------------------------------------------------------------------------
    # Character Card V2 / PNG 导入导出 + 内嵌世界书
    # ------------------------------------------------------------------------

    def character_card_to_v2_dict(card):
        """把项目内角色卡转成 Character Card V2 结构（供导出 PNG 使用；同时保留旧顶层字段）。"""
        data = {
            "name": card.get("name") or "",
            "description": card.get("description") or "",
            "personality": "",
            "scenario": "",
            "first_mes": card.get("first_message") or "",
            "mes_example": "",
            "creator_notes": card.get("creator_notes") or "",
            "system_prompt": "",
            "post_history_instructions": card.get("post_history_instructions") or "",
            "alternate_greetings": list(card.get("alternate_greetings") or []),
            "tags": list(card.get("tags") or []),
            "creator": card.get("author") or "",
            "character_version": card.get("version") or "",
            "extensions": copy.deepcopy(card.get("extensions") or {}),
        }
        book = card.get("character_book")
        if isinstance(book, builtins.dict) and book.get("entries"):
            data["character_book"] = book
        return {
            "spec": "chara_card_v2",
            "spec_version": "2.0",
            "data": data,
            "name": data["name"],
            "description": data["description"],
            "first_mes": data["first_mes"],
            "tags": data["tags"],
        }

    def _save_card_avatar(card_filename, png_bytes):
        """把 PNG 字节写成卡片头像文件。"""
        if not png_bytes:
            return False
        try:
            path = get_card_avatar_path(card_filename)
            if not path:
                return False
            with open(path, "wb") as f:
                f.write(png_bytes)
            try:
                _AVATAR_DISPLAY_CACHE.pop(path, None)
            except Exception:
                pass
            return True
        except Exception:
            return False

    def _card_import_embedded_book(card, card_filename=""):
        """把角色卡内嵌的 character_book 写入世界书；返回 (added, skipped)。"""
        book = card.get("character_book")
        entries = book.get("entries") if isinstance(book, builtins.dict) else None
        if not isinstance(entries, builtins.list) or not entries:
            return 0, 0
        try:
            return import_world_info_data(
                {"entries": entries}, character=card_filename or card.get("filename") or card.get("name") or ""
            )
        except Exception:
            return 0, 0

    def import_character_card_dialog():
        """
        界面动作：选择角色卡文件（JSON 或 PNG）导入到本机角色卡库并立即使用。
        - PNG 中的 chara / ccv3 数据会解析为 V2/V3 卡片，PNG 本身保存为角色头像；
        - 内嵌世界书 character_book 会一并写入世界书（重复条目自动跳过）。
        """
        path = choose_file(
            get_character_cards_dir(),
            "选择角色卡（JSON / PNG）",
            "角色卡 (*.json;*.png)\0*.json;*.png\0所有文件 (*.*)\0*.*\0\0",
            "json",
            '{"json", "png"}',
            "角色卡 (*.json;*.png) | *.json *.png",
        )
        if not path:
            return
        ext = os.path.splitext(path)[1].lower()
        if ext not in (".json", ".png"):
            renpy.notify("导入角色卡失败：只支持 .json 与 .png 文件")
            return
        try:
            if ext == ".png":
                if os.path.getsize(path) > CARD_PNG_MAX_BYTES:
                    raise ValueError("PNG 角色卡超过 4 MB 上限")
                with open(path, "rb") as f:
                    png_bytes = f.read()
                card = normalize_character_card(png_extract_embedded_card(png_bytes))
            else:
                if os.path.getsize(path) > CARD_FILE_MAX_BYTES:
                    raise ValueError("角色卡文件超过 512 KB 上限")
                png_bytes = None
                card = normalize_character_card(_decode_json_file(path))
        except Exception as e:
            renpy.notify("导入角色卡失败：" + str(e))
            return

        duplicate = find_duplicate_character_card(card)
        if duplicate:
            renpy.notify(
                "角色卡库已有相同内容：《%s》（%s），已跳过重复导入。"
                % (duplicate.get("name", "未命名"), duplicate.get("filename", ""))
            )
            return

        filename = _unique_card_filename(card["name"])
        target = os.path.join(get_character_cards_dir(), filename)
        try:
            with open(target, "w", encoding="utf-8", newline="\n") as f:
                json.dump(card, f, ensure_ascii=False, indent=2)
        except Exception as e:
            renpy.notify("保存角色卡失败：" + str(e))
            return

        if png_bytes:
            _save_card_avatar(filename, png_bytes)
        added, skipped = _card_import_embedded_book(card, filename)
        msg = "已导入并使用角色卡《%s》" % card["name"]
        if added:
            msg += "，并导入 %d 条内嵌世界书" % added
        elif skipped:
            msg += "（内嵌世界书 %d 条已存在，自动跳过）" % skipped
        use_character_card(filename, msg)

    def export_character_card_png(card_filename):
        """界面动作：把角色卡导出为 PNG（V2 数据写入 tEXt chara；有头像则作为底图）。"""
        try:
            card = load_character_card(card_filename)
        except Exception as e:
            renpy.notify("读取角色卡失败：" + str(e))
            return
        base_png = b""
        try:
            apath = get_card_avatar_path(card_filename)
            if apath and os.path.isfile(apath):
                with open(apath, "rb") as f:
                    base_png = f.read()
        except Exception:
            base_png = b""
        try:
            png_bytes = png_embed_card_bytes(base_png, character_card_to_v2_dict(card), "chara")
        except Exception as e:
            renpy.notify("生成 PNG 角色卡失败：" + str(e))
            return
        if len(png_bytes) > CARD_PNG_MAX_BYTES:
            renpy.notify("导出的 PNG 角色卡超过 4 MB 上限，请更换较小头像后重试")
            return

        base_name = sanitize_filename(card.get("name") or "card", "card")
        if not base_name.lower().endswith(".png"):
            base_name += ".png"
        save_path = choose_save_file(
            base_name,
            "导出角色卡 PNG",
            "PNG 角色卡 (*.png)\0*.png\0所有文件 (*.*)\0*.*\0\0",
            "png",
        )
        if not save_path:
            return
        try:
            with open(save_path, "wb") as f:
                f.write(png_bytes)
        except Exception as e:
            renpy.notify("写入 PNG 角色卡失败：" + str(e))
            return
        renpy.notify("已导出 PNG 角色卡：%s" % os.path.basename(save_path))

    def delete_character_card(filename):
        """删除角色卡库中的一张卡（含头像）；若正在使用，保留正文但清除角色卡身份。"""
        path = _card_path(filename)
        try:
            if os.path.isfile(path):
                os.remove(path)
            apath = get_card_avatar_path(filename)
            if apath and os.path.isfile(apath):
                os.remove(apath)
        except Exception as e:
            renpy.notify("删除角色卡失败：" + str(e))
            return
        if (persistent.character_card_file or "") == filename:
            reset_character_identity()
            persistent.prompt_source = "（角色卡已删除）"
        renpy.notify("已删除角色卡 %s" % filename)
        renpy.restart_interaction()


## ---------------------------------------------------------------------------
## 角色卡库界面
## ---------------------------------------------------------------------------

screen character_card_library():
    modal True
    zorder 198

    add "#161616"

    $ cards = get_character_cards()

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

            text "角色卡" color "#4caf50" size 36 bold True

            text "角色卡 = 名称 + System Prompt + 开场白。支持 JSON 与 PNG（角色卡 V2/V3），PNG 同时作为头像；内嵌世界书导入时一并写入。" color "#aaaaaa" size 17

            fixed:
                xfill True
                ysize 40
                text ("角色卡库 / " + str(len(cards)) + " 张") color "#bdbdbd" size 18 xalign 0.0 yalign 0.5
                hbox:
                    spacing 18
                    xalign 1.0
                    yalign 0.5
                    textbutton "新建角色卡":
                        text_size 19
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action [Function(reset_card_avatar_pending), Show("character_card_editor", card=None, filename="")]
                    textbutton "导入 JSON / PNG":
                        text_size 19
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        action Function(import_character_card_dialog)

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

                        if not cards:
                            text "角色卡库为空。\n\n点击「新建角色卡」手动填写，或点「导入 JSON / PNG」导入角色卡文件。\n软件不内置任何角色卡或提示词。" color "#8a8a8a" size 20 line_spacing 6
                        else:
                            for card in cards:
                                frame:
                                    background "#242424"
                                    xfill True
                                    xpadding 16
                                    ypadding 12

                                    hbox:
                                        spacing 14

                                        fixed:
                                            xysize (48, 48)
                                            yalign 0.5
                                            $ cav = get_character_avatar_displayable(card["filename"], 48)
                                            if cav is not None:
                                                add cav
                                            else:
                                                add "ui/avatar_ai.png"
                                                text escape_ui_text((card["name"] or "A").strip()[:1] or "A") style "st_avatar_text" xalign 0.5 yalign 0.5 substitute False

                                        vbox:
                                            xsize 720
                                            spacing 4
                                            hbox:
                                                spacing 12
                                                text escape_ui_text(card["name"]) color "#ffffff" size 21 bold True substitute False
                                                if (persistent.character_card_file or "") == card["filename"]:
                                                    text "当前使用" color "#bdbdbd" size 15 yalign 0.5
                                            if card["tags"]:
                                                text escape_ui_text("标签：" + " / ".join(card["tags"])) color "#bdbdbd" size 14 substitute False
                                            $ desc_preview = re.sub(r"\s+", " ", card["description"]).strip()
                                            text escape_ui_text("System Prompt " + str(len(card["description"])) + " 字 / " + desc_preview[:36] + ("…" if len(desc_preview) > 36 else "")) color "#b5b5b5" size 14 substitute False
                                            if card["first_message"]:
                                                $ first_preview = re.sub(r"\s+", " ", card["first_message"]).strip()
                                                text escape_ui_text("开场白：" + first_preview[:34] + ("…" if len(first_preview) > 34 else "")) color "#888888" size 14 substitute False
                                            else:
                                                text "开场白：未填写（开始时由模型生成）" color "#888888" size 14
                                            if card.get("character_book"):
                                                text ("内嵌世界书：" + str(len(card["character_book"].get("entries") or [])) + " 条（导入时已写入世界书）") color "#8fd694" size 13

                                        vbox:
                                            yalign 0.5
                                            hbox:
                                                spacing 12
                                                if len(get_character_greetings(card)) > 1:
                                                    textbutton "开场白":
                                                        text_size 19
                                                        text_color "#bdbdbd"
                                                        text_hover_color "#ffffff"
                                                        action Show("character_greeting_picker", card=card, filename=card["filename"])
                                                textbutton "使用":
                                                    text_size 19
                                                    text_color "#bdbdbd"
                                                    text_hover_color "#ffffff"
                                                    action [Function(use_character_card, card["filename"]), Hide("character_card_library")]
                                                textbutton "编辑":
                                                    text_size 19
                                                    text_color "#bdbdbd"
                                                    text_hover_color "#ffffff"
                                                    action [Function(reset_card_avatar_pending), Show("character_card_editor", card=card, filename=card["filename"])]
                                            hbox:
                                                spacing 12
                                                textbutton "导出 PNG":
                                                    text_size 19
                                                    text_color "#4caf50"
                                                    text_hover_color "#ffffff"
                                                    action Function(export_character_card_png, card["filename"])
                                                textbutton "删除":
                                                    text_size 19
                                                    text_color "#e57373"
                                                    text_hover_color "#ffffff"
                                                    action Function(delete_character_card, card["filename"])

            fixed:
                xfill True
                ysize 40
                text "角色卡保存在本机用户数据目录（JSON + 同名 PNG 头像）；删除仅影响本机。" color "#888888" size 14 xalign 0.0 yalign 0.5
                textbutton "关闭":
                    text_size 22
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    xalign 1.0
                    yalign 0.5
                    action Hide("character_card_library")


## ---------------------------------------------------------------------------
## 备用开场白选择
## ---------------------------------------------------------------------------

screen character_greeting_picker(card=None, filename=""):
    modal True
    zorder 225

    add "#121212"

    $ _card = card or {}
    $ _greetings = get_character_greetings(_card)
    $ _card_name = _card.get("name") or "未命名"
    $ _fn = filename or _card.get("filename") or ""

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1120
        background "#1e1e1e"
        xpadding 32
        ypadding 24

        vbox:
            spacing 8
            xfill True

            text "选择开场白" color "#4caf50" size 32 bold True
            text escape_ui_text("角色卡《" + _card_name + "》共 " + str(len(_greetings)) + " 个开场白。选择后会同时使用这张角色卡；当前进行中的会话不会被替换开场白，新开场白在开始新会话时生效。") color "#aaaaaa" size 16 substitute False

            frame:
                background "#2a2a2a"
                xfill True
                ysize 560
                xpadding 12
                ypadding 10

                viewport:
                    mousewheel True
                    draggable True
                    scrollbars "vertical"
                    xfill True
                    ysize 540

                    vbox:
                        spacing 10
                        xfill True

                        if not _greetings:
                            text "这张角色卡还没有填写开场白。" color "#888888" size 20
                        else:
                            for gi, greeting in enumerate(_greetings):
                                frame:
                                    background "#242424"
                                    xfill True
                                    xpadding 14
                                    ypadding 10

                                    hbox:
                                        spacing 16
                                        vbox:
                                            xsize 830
                                            spacing 4
                                            text ("主开场白" if gi == 0 else "备用开场白 %d" % gi) color ("#8fd694" if gi == 0 else "#e0b252") size 16 bold True
                                            $ _gprev = greeting[:260] + ("…" if len(greeting) > 260 else "")
                                            text escape_ui_text(_gprev) color "#dddddd" size 18 line_spacing 3 substitute False
                                            text ("%d 字" % len(greeting)) color "#777777" size 13
                                        textbutton ("使用此开场白"):
                                            yalign 0.5
                                            text_size 18
                                            text_color "#4caf50"
                                            text_hover_color "#ffffff"
                                            action [Function(choose_character_greeting, _fn, gi), Hide("character_greeting_picker"), Hide("character_card_library")]

            hbox:
                xfill True
                spacing 20
                text "主开场白始终是第一个选项；备用开场白来自角色卡的 alternate_greetings。" color "#888888" size 14 yalign 0.5
                textbutton "返回":
                    xalign 1.0
                    yalign 0.5
                    text_size 22
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action Hide("character_greeting_picker")


## ---------------------------------------------------------------------------
## 角色卡编辑界面
## ---------------------------------------------------------------------------

screen character_card_editor(card=None, filename=""):
    modal True
    zorder 220

    add "#121212"
    on "show" action Function(reset_card_avatar_pending)

    default c_name = (card or {}).get("name", "")
    default c_tags = "，".join((card or {}).get("tags", []))
    default c_desc = (card or {}).get("description", "")
    default c_first = (card or {}).get("first_message", "")
    default c_name_value = ScreenVariableInputValue("c_name")
    default c_tags_value = ScreenVariableInputValue("c_tags")
    default c_desc_value = ScreenVariableInputValue("c_desc")
    default c_first_value = ScreenVariableInputValue("c_first")

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1240
        background "#1e1e1e"
        xpadding 36
        ypadding 24

        vbox:
            spacing 8
            xsize 1168

            text ("编辑角色卡" if filename else "新建角色卡") color "#4caf50" size 32 bold True
            text "必填：名称 + System Prompt；开场白可留空（留空则开始时由模型生成）。可导入 PNG 作为头像。" color "#aaaaaa" size 17

            $ c_avatar_pending = get_card_avatar_pending_bytes()
            $ c_avatar_preview = get_card_avatar_pending_displayable(64) if c_avatar_pending else (get_character_avatar_displayable(filename, 64) if filename else None)
            hbox:
                spacing 14
                fixed:
                    xysize (64, 64)
                    yalign 0.5
                    if c_avatar_preview is not None:
                        add c_avatar_preview
                    else:
                        add "ui/avatar_ai.png"
                        text escape_ui_text((c_name or "A").strip()[:1] or "A") style "st_avatar_text" xalign 0.5 yalign 0.5 substitute False
                vbox:
                    spacing 3
                    yalign 0.5
                    text "头像（可选，PNG）" color "#bdbdbd" size 18
                    text "选择 PNG 后先预览；保存角色卡时才写入或替换头像。" color "#888888" size 15
                    hbox:
                        spacing 14
                        textbutton "导入 PNG 头像":
                            text_size 18
                            text_color "#bdbdbd"
                            text_hover_color "#8fd694"
                            action Function(choose_character_card_avatar_png)
                        if c_avatar_pending:
                            text escape_ui_text("待保存：" + get_card_avatar_pending_name()) color "#8fd694" size 15 yalign 0.5 substitute False
                        elif filename and c_avatar_preview is not None:
                            text "当前头像" color "#888888" size 15 yalign 0.5

            text "名称" color "#bdbdbd" size 18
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
                    action c_name_value.Enable()
                    input:
                        value c_name_value
                        xsize 1120
                        color "#ffffff"
                        size 20
                        copypaste True
                        yalign 0.5

            text "标签（用逗号分隔，可留空）" color "#bdbdbd" size 18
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
                    action c_tags_value.Enable()
                    input:
                        value c_tags_value
                        xsize 1120
                        color "#ffffff"
                        size 20
                        copypaste True
                        yalign 0.5

            text "System Prompt（必填，支持 Markdown 与多行；Shift+Enter 换行）" color "#bdbdbd" size 18
            frame:
                background "#2a2a2a"
                xfill True
                ysize 160
                xpadding 10
                ypadding 8
                button:
                    style "st_input_focus_button"
                    xfill True
                    ysize 144
                    xpadding 8
                    ypadding 4
                    key_events True
                    action c_desc_value.Enable()
                    viewport:
                        mousewheel True
                        draggable True
                        scrollbars "vertical"
                        xfill True
                        ysize 136
                        vbox:
                            xsize 1080
                            input:
                                value c_desc_value
                                xsize 1080
                                color "#ffffff"
                                size 19
                                line_spacing 3
                                multiline True
                                copypaste True

            text "开场白（可选，支持多行）" color "#bdbdbd" size 18
            frame:
                background "#2a2a2a"
                xfill True
                ysize 104
                xpadding 10
                ypadding 8
                button:
                    style "st_input_focus_button"
                    xfill True
                    ysize 88
                    xpadding 8
                    ypadding 4
                    key_events True
                    action c_first_value.Enable()
                    viewport:
                        mousewheel True
                        draggable True
                        scrollbars "vertical"
                        xfill True
                        ysize 80
                        vbox:
                            xsize 1080
                            input:
                                value c_first_value
                                xsize 1080
                                color "#ffffff"
                                size 19
                                line_spacing 3
                                multiline True
                                copypaste True

            hbox:
                spacing 36
                xalign 0.5
                textbutton "保存并使用":
                    text_size 24
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action Function(save_character_card_fields, c_name, c_tags, c_desc, c_first, filename)
                textbutton "取消":
                    text_size 24
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action [Function(reset_card_avatar_pending), Hide("character_card_editor")]
