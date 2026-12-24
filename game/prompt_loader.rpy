## ============================================================================
## prompt_loader.rpy — 提示词导入、提示词库与占位符替换
## ============================================================================
## 本模块不内置任何提示词，只提供：
##   1. 系统文件选择框，选择 .md / .markdown 文件；
##   2. 读取（UTF-8 / UTF-8 BOM / UTF-16 / GB18030）并校验内容；
##   3. 把导入的提示词保存到本机提示词库（用户数据目录）；
##   4. 提示词库的列出、使用、删除与同步；
##   5. {player_name} / {{user}} / {{char}} 占位符替换。
##
## 预设（preset）区域目前只保留占位，不包含任何预设内容。
## ============================================================================

# 最近一次导入 / 选用的提示词来源（文件名或“角色卡：名称”）
default persistent.prompt_source = ""
## 载入旧会话时锁住“自动回写提示词库”：旧快照不能覆盖用户后来更新的库正文。
default persistent.prompt_sync_locked = False

# 当前角色卡身份；未使用角色卡时角色名为 AI，开场白为空
default persistent.character_name = "AI"
default persistent.character_first_message = ""
default persistent.character_card_file = ""
default persistent.character_post_history_instructions = ""

# 预设内容预留：目前为空，界面只显示占位说明
define PROMPT_PRESETS = []

# 「宏系统」面板的测试输出（临时界面状态）
default macro_test_output = ""


init python:
    import builtins
    import datetime
    import hashlib
    import os
    import random
    import re

    # 单个提示词的内容上限：避免超大文件拖慢界面或挤爆模型上下文
    MAX_PROMPT_CHARS = 30000
    # Markdown 文件大小上限
    MAX_PROMPT_FILE_BYTES = 256 * 1024
    MARKDOWN_EXTENSIONS = (".md", ".markdown")

    def get_prompt_dir():
        """
        默认的提示词投放目录：工程根目录下的 prompts/。
        目录不存在时退回工程根目录。
        """
        path = os.path.join(config.basedir, "prompts")
        if os.path.isdir(path):
            return path
        return config.basedir

    def get_prompt_library_dir():
        """本机提示词库目录（用户数据目录，打包后仍可写）。"""
        path = os.path.join(config.savedir, "prompt_library")
        os.makedirs(path, exist_ok=True)
        return path

    _WIN_RESERVED_NAMES = set(
        ["CON", "PRN", "AUX", "NUL"]
        + ["COM%d" % i for i in range(1, 10)]
        + ["LPT%d" % i for i in range(1, 10)]
    )

    def sanitize_filename(name, default_name="prompt.md"):
        """清洗用户文件名：去掉路径与 Windows 非法字符，限制长度，并规避 Windows 保留设备名。"""
        base = os.path.basename((name or "").replace("\\", "/")).strip()
        base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
        if not base:
            base = default_name
        base = base[:96]
        ## Windows 下 CON / NUL / COM1 等名字（含带扩展名）无法创建文件，统一加前缀
        if base.split(".")[0].strip().upper() in _WIN_RESERVED_NAMES:
            base = "_" + base
        return base

    MACRO_TOKEN_RE = re.compile(r"\{\{([^{}]*)\}\}")
    MACRO_MAX_PASSES = 8
    ## 防御性上限：禁止一张 30KB 的角色卡用许多 {{lastUserMessage}} 把结果放大
    ## 成几十 MB。正常提示词远小于 60000 字符；超限时截断并附显式提示。
    MACRO_MAX_OUTPUT_CHARS = 60000
    MACRO_TRUNCATION_NOTE = "\n…（宏展开超过上限，已截断）"
    MACRO_ROLL_RE = re.compile(r"^\s*(\d*)\s*[dD]\s*(\d+)\s*(?:([+-])\s*(\d+))?\s*$")
    MACRO_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

    def _macro_last_message(messages, role=None):
        """取最近一条可见聊天消息内容（跳过 system、_auto、错误提示气泡与空消息）。"""
        for m in reversed(messages or []):
            try:
                if not hasattr(m, "get"):
                    continue
                r = m.get("role")
                if r not in ("user", "assistant"):
                    continue
                if role and r != role:
                    continue
                if m.get("_auto"):
                    continue
                ## 错误提示气泡不是 RPG 回复，不参与最近消息类宏（用结构化字段，
                ## 不凭正文前缀误伤恰好以“[错误]”开头的正常回复）
                if r == "assistant" and is_error_assistant_msg(m):
                    continue
                content = (m.get("content") or "").strip()
                if content:
                    return content
            except Exception:
                continue
        return ""

    def _macro_options(args):
        """解析 random / pick 的候选项：默认逗号分隔，含 :: 时改用 :: 分隔。"""
        text = args or ""
        if "::" in text:
            parts = text.split("::")
        else:
            parts = text.split(",")
        return [p.strip() for p in parts if p.strip()]

    def _expand_macro_token(inner, user, char, messages, session_id, now, holdout=None):
        """展开单个双花括号宏；无法识别时返回原样。
        holdout：提供时，最近消息类宏的原文交给它暂存（不进入后续轮次的宏展开）。"""
        body = (inner or "").strip()
        if not body:
            return "{{" + (inner or "") + "}}"
        low = body.lower()

        if low in ("user", "player_name", "username"):
            return user
        if low in ("char", "charname", "character"):
            return char
        if low == "newline":
            return "\n"
        if low == "space":
            return " "
        if low == "date":
            return now.strftime("%Y-%m-%d")
        if low == "time":
            return now.strftime("%H:%M")
        if low == "isotime":
            return now.strftime("%H:%M:%S")
        if low == "datetime":
            return now.strftime("%Y-%m-%d %H:%M")
        if low == "isodate":
            return now.strftime("%Y-%m-%d")
        if low == "timestamp":
            return str(int(now.timestamp()))
        if low == "weekday":
            return MACRO_WEEKDAYS[now.weekday()]
        if low in ("lastmessage", "last_message"):
            value = _macro_last_message(messages, None)
            return holdout(value) if holdout else value
        if low in ("lastusermessage", "last_user_message"):
            value = _macro_last_message(messages, "user")
            return holdout(value) if holdout else value
        if low in ("lastcharmessage", "last_char_message"):
            value = _macro_last_message(messages, "assistant")
            return holdout(value) if holdout else value

        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*[:：]\s*(.*)$", body, re.DOTALL)
        if not match:
            return "{{" + inner + "}}"
        name = match.group(1).lower()
        args = match.group(2)

        if name in ("random", "pick"):
            options = _macro_options(args)
            if not options:
                return "{{" + inner + "}}"
            if name == "random":
                return random.choice(options)
            digest = hashlib.md5(((session_id or "") + "|" + body).encode("utf-8")).hexdigest()
            return options[int(digest[:8], 16) % len(options)]

        if name == "roll":
            m = MACRO_ROLL_RE.match(args)
            if not m:
                return "{{" + inner + "}}"
            ## 在 int() 之前限制位数：Python 3.12 对超过 4300 位的大整数会抛
            ## ValueError，不能让一条 30K 的提示词把整个开局渲染打断。
            if any(len(group or "") > 4 for group in (m.group(1), m.group(2), m.group(4))):
                return "{{" + inner + "}}"
            count = int(m.group(1) or "1")
            sides = int(m.group(2))
            count = max(1, min(100, count))
            sides = max(1, min(1000, sides))
            total = sum(random.randint(1, sides) for _ in range(count))
            sign = m.group(3)
            mod = int(m.group(4) or "0")
            if sign == "-":
                total -= mod
            elif sign == "+":
                total += mod
            return str(total)

        return "{{" + inner + "}}"

    def render_macros(text, user_name, char_name="AI", messages=None, session_id=None):
        """
        展开提示词 / 开场白 / 世界书 / 自定义条目中的宏（占位符）。
        兼容旧写法：
          {player_name}、{{player_name}}、{{user}} -> 玩家角色名
          {char}、{{char}} -> 当前角色名
        另支持时间日期、随机/稳定抽取、骰子、最近消息、换行/空格；
        宏可嵌套（先展开内层，最多 8 轮），无法识别的宏保持原样。
        完整清单见 get_macro_help_groups()。
        """
        s = text or ""
        if not s:
            return ""
        user = (user_name or "").strip() or "冒险者"
        char = (char_name or "").strip() or "AI"
        if messages is None:
            try:
                messages = getattr(store, "messages", None)
            except Exception:
                messages = None
        if session_id is None:
            try:
                session_id = getattr(persistent, "current_session_id", "") or ""
            except Exception:
                session_id = ""
        now = datetime.datetime.now()

        holdouts = []
        ## 暂存标记由本次文本、会话与玩家/角色名确定性派生：既不会与用户写的
        ## 旧占位符（\x00M0\x00）碰撞，又能让 {{pick:{{lastUserMessage}},x}}
        ## 这类嵌套抽取在同一会话内保持稳定结果。
        token_seed = "%s|%s|%s|%s" % (s, session_id, user, char)
        token_prefix = "\x00R%s_M" % hashlib.sha1(token_seed.encode("utf-8", "surrogatepass")).hexdigest()[:16].upper()
        while token_prefix in s:
            token_prefix += "X"
        holdout_re = re.compile(re.escape(token_prefix) + r"(\d+)\x00")

        def _holdout(value):
            holdouts.append(value or "")
            return token_prefix + "%d\x00" % (len(holdouts) - 1)

        for _ in range(MACRO_MAX_PASSES):
            def _replace(match):
                return _expand_macro_token(match.group(1), user, char, messages or [], session_id, now, _holdout)

            replaced = MACRO_TOKEN_RE.sub(_replace, s)
            if replaced == s:
                break
            s = replaced
            if len(s) > MACRO_MAX_OUTPUT_CHARS:
                break

        # 旧式单花括号占位符（放在双花括号展开之后，避免误伤）
        s = s.replace("{player_name}", user).replace("{char}", char)
        # 最近消息类宏的原文最后还原：不再被当作宏 / 占位符二次展开
        if holdouts:
            matches = list(holdout_re.finditer(s))
            total_len = len(s)
            for mo in matches:
                idx = int(mo.group(1))
                value = holdouts[idx] if idx < len(holdouts) else mo.group(0)
                total_len += len(value) - len(mo.group(0))

            if total_len <= MACRO_MAX_OUTPUT_CHARS:
                s = holdout_re.sub(lambda mo: holdouts[int(mo.group(1))], s)
            else:
                ## 有界还原：绝不让 1578 个 {{lastUserMessage}} 在最后一步被
                ## re.sub 一口气替换成几十 MB 的字符串。
                budget = max(0, MACRO_MAX_OUTPUT_CHARS - len(MACRO_TRUNCATION_NOTE))
                parts = []
                used = 0
                last = 0
                stopped = False
                for mo in matches:
                    literal = s[last:mo.start()]
                    room = budget - used
                    if len(literal) > room:
                        parts.append(literal[:max(0, room)])
                        used = budget
                        stopped = True
                        break
                    parts.append(literal)
                    used += len(literal)
                    idx = int(mo.group(1))
                    value = holdouts[idx] if idx < len(holdouts) else mo.group(0)
                    room = budget - used
                    if len(value) > room:
                        parts.append(value[:max(0, room)])
                        used = budget
                        stopped = True
                        break
                    parts.append(value)
                    used += len(value)
                    last = mo.end()
                if not stopped:
                    tail = s[last:][:max(0, budget - used)]
                    parts.append(tail)
                s = "".join(parts) + MACRO_TRUNCATION_NOTE
        elif len(s) > MACRO_MAX_OUTPUT_CHARS:
            s = s[:max(0, MACRO_MAX_OUTPUT_CHARS - len(MACRO_TRUNCATION_NOTE))] + MACRO_TRUNCATION_NOTE
        return s

    def run_macro_test(text):
        """「宏系统」面板的测试按钮：展开测试文本并显示结果。"""
        try:
            user = getattr(store, "player_name", "") or "冒险者"
        except Exception:
            user = "冒险者"
        try:
            char = persistent.character_name or "AI"
        except Exception:
            char = "AI"
        result = render_macros(text or "", user, char)
        store.macro_test_output = result if result else "（展开结果为空）"
        renpy.restart_interaction()

    def get_macro_help_groups():
        """宏系统帮助数据：供「宏系统」面板显示（仅说明，不是提示词内容）。"""
        return [
            {
                "title": "角色名（兼容旧写法）",
                "items": [
                    {"macro": "{{user}} / {player_name}", "desc": "玩家角色名", "example": "{{user}} 推开了门"},
                    {"macro": "{{char}} / {char}", "desc": "当前角色名", "example": "{{char}} 抬起头"},
                ],
            },
            {
                "title": "时间与日期",
                "items": [
                    {"macro": "{{date}}", "desc": "当前日期 YYYY-MM-DD", "example": "今天是 {{date}}。"},
                    {"macro": "{{time}}", "desc": "当前时间 HH:MM", "example": "现在 {{time}}。"},
                    {"macro": "{{datetime}}", "desc": "日期 + 时间 YYYY-MM-DD HH:MM", "example": "{{datetime}}"},
                    {"macro": "{{weekday}}", "desc": "星期几（星期一 到 星期日）", "example": "今天是 {{weekday}}。"},
                    {"macro": "{{timestamp}}", "desc": "Unix 时间戳（秒）", "example": "{{timestamp}}"},
                ],
            },
            {
                "title": "随机与判定",
                "items": [
                    {"macro": "{{random:a,b,c}}", "desc": "每次展开随机选一项；选项含逗号时可用 :: 分隔", "example": "{{random: 剑, 盾, 法杖}}"},
                    {"macro": "{{pick:a,b,c}}", "desc": "在同一会话内结果保持稳定（按会话与宏内容抽取）", "example": "{{pick: 红色, 蓝色, 绿色}}"},
                    {"macro": "{{roll:2d6+3}}", "desc": "掷骰并输出总点数，支持 1d20、2d6+3、1d20-2", "example": "{{roll:1d20}}"},
                ],
            },
            {
                "title": "最近消息",
                "items": [
                    {"macro": "{{lastMessage}}", "desc": "最近一条可见聊天消息的内容", "example": "{{lastMessage}}"},
                    {"macro": "{{lastUserMessage}}", "desc": "最近一条玩家消息的内容", "example": "{{lastUserMessage}}"},
                    {"macro": "{{lastCharMessage}}", "desc": "最近一条 AI 消息的内容", "example": "{{lastCharMessage}}"},
                ],
            },
            {
                "title": "排版辅助",
                "items": [
                    {"macro": "{{newline}}", "desc": "插入换行", "example": "第一行{{newline}}第二行"},
                    {"macro": "{{space}}", "desc": "插入一个空格", "example": "A{{space}}B"},
                ],
            },
            {
                "title": "嵌套与未识别",
                "items": [
                    {"macro": "嵌套", "desc": "先展开内层再展开外层，最多 8 轮", "example": "{{random:{{char}},{{user}}}}"},
                    {"macro": "未知宏", "desc": "无法识别的宏保持原样输出，不会被清空", "example": "{{unknown}}"},
                ],
            },
        ]

    def build_system_content(sp, name, char_name="AI"):
        """构造发给模型的 system 内容；不提供任何兜底提示词。"""
        return render_macros(sp, name, char_name)

    def escape_ui_text(s):
        """
        把提示词安全地显示在只读 Text 上：
        Ren'Py 会把单个 { 当作文字标签解析，这里转义成 {{，避免 {player_name} 等被误解析。
        """
        return (s or "").replace("{", "{{")

    def reset_character_identity():
        """
        清空当前角色卡身份（回到普通提示词模式）。
        不修改 persistent.system_prompt 本身。
        """
        persistent.character_name = "AI"
        persistent.character_first_message = ""
        persistent.character_card_file = ""
        persistent.character_post_history_instructions = ""

    def reset_character_identity_for_draft():
        """草稿操作只改设置；当前单聊里要等“应用到当前游戏”才换角色身份。

        否则在设置里点“使用/导入/粘贴/清空”但没点应用时，顶部角色名、头像和
        {{char}} 已经变成 AI，而活跃提示词快照还是旧角色卡。
        """
        if getattr(store, "messages", None) and not getattr(store, "is_group_chat", False):
            return
        reset_character_identity()

    def choose_markdown_file():
        """弹出文件选择框，只让用户选择 Markdown 提示词。"""
        return choose_file(
            get_prompt_dir(),
            "选择 Markdown 提示词",
            "Markdown 提示词 (*.md;*.markdown)\0*.md;*.markdown\0所有文件 (*.*)\0*.*\0\0",
            "md",
            '{"md", "markdown"}',
            "Markdown (*.md;*.markdown) | *.md *.markdown",
        )

    def read_prompt_markdown(path):
        """
        读取 .md / .markdown 文件并返回清洗后的文本。
        校验失败时抛出 ValueError，由调用方转成界面提示。
        """
        ext = os.path.splitext(path)[1].lower()
        if ext not in MARKDOWN_EXTENSIONS:
            raise ValueError("只支持 .md / .markdown 文件")
        if not os.path.isfile(path):
            raise ValueError("找不到所选文件")
        if os.path.getsize(path) > MAX_PROMPT_FILE_BYTES:
            raise ValueError("文件超过 %d KB 上限，请精简后再导入" % (MAX_PROMPT_FILE_BYTES // 1024))

        with open(path, "rb") as f:
            raw = f.read()

        if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
            text = raw.decode("utf-16")
        else:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                try:
                    text = raw.decode("gb18030")
                except UnicodeDecodeError:
                    raise ValueError("无法识别文件编码，请另存为 UTF-8 后再导入")

        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            raise ValueError("文件内容为空")
        if len(text) > MAX_PROMPT_CHARS:
            raise ValueError("提示词超过 %d 字符上限，请精简后再导入" % MAX_PROMPT_CHARS)
        return text

    # ------------------------------------------------------------------------
    # 提示词库
    # ------------------------------------------------------------------------

    def _library_path(filename):
        return os.path.join(get_prompt_library_dir(), sanitize_filename(filename))

    def save_prompt_to_library(text, filename, overwrite=False):
        """把提示词写入本机提示词库，返回实际保存的文件名。

        导入时默认不覆盖同名库文件（内容不同则另存为 name_2.md）；只有
        “同步当前使用中的提示词”才显式 overwrite=True 写回原文件。
        """
        name = sanitize_filename(filename, "prompt.md")
        if os.path.splitext(name)[1].lower() not in MARKDOWN_EXTENSIONS:
            name += ".md"
        content = (text or "").strip()
        path = os.path.join(get_prompt_library_dir(), name)
        if not overwrite and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    if f.read() == content:
                        return name
            except Exception:
                pass
            stem, ext = os.path.splitext(name)
            index = 2
            while True:
                candidate = "%s_%d%s" % (stem[:80], index, ext)
                if not os.path.exists(os.path.join(get_prompt_library_dir(), candidate)):
                    name = candidate
                    break
                index += 1
            path = os.path.join(get_prompt_library_dir(), name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        return name

    def sync_current_prompt_to_library():
        """
        把当前编辑后的提示词同步回它对应的库文件。
        只对来源是 .md / .markdown 的提示词生效；角色卡不在这里同步。
        """
        if getattr(persistent, "prompt_sync_locked", False):
            return
        source = (persistent.prompt_source or "").strip()
        if os.path.splitext(source)[1].lower() not in MARKDOWN_EXTENSIONS:
            return
        if not (persistent.system_prompt or "").strip():
            return
        try:
            save_prompt_to_library(persistent.system_prompt, source, overwrite=True)
        except Exception as e:
            renpy.notify("同步提示词库失败：" + str(e))

    def get_prompt_library_entries():
        """返回提示词库条目列表，供提示词库界面展示。"""
        entries = []
        try:
            dirpath = get_prompt_library_dir()
            for filename in sorted(os.listdir(dirpath), key=lambda s: s.lower()):
                if os.path.splitext(filename)[1].lower() not in MARKDOWN_EXTENSIONS:
                    continue
                path = os.path.join(dirpath, filename)
                if not os.path.isfile(path):
                    continue
                try:
                    text = read_prompt_markdown(path)
                except Exception:
                    continue
                first_line = ""
                for line in text.splitlines():
                    line = line.strip().lstrip("#").strip()
                    if line:
                        first_line = line
                        break
                first_line = re.sub(r"\s+", " ", first_line)
                if len(first_line) > 30:
                    first_line = first_line[:30] + "…"
                entries.append({
                    "filename": filename,
                    "chars": len(text),
                    "preview": first_line,
                    "is_active": filename == (persistent.prompt_source or ""),
                })
        except Exception:
            pass
        return entries

    def use_prompt_from_library(filename):
        """选用提示词库中的一份提示词，并清空角色卡身份。"""
        path = _library_path(filename)
        try:
            text = read_prompt_markdown(path)
        except Exception as e:
            renpy.notify("读取提示词失败：" + str(e))
            return
        persistent.system_prompt = text
        persistent.prompt_source = filename
        persistent.prompt_sync_locked = False
        reset_character_identity_for_draft()
        renpy.notify("已选用提示词 %s（%d 字）" % (filename, len(text)))
        renpy.restart_interaction()

    def delete_prompt_from_library(filename):
        """删除提示词库中的一份提示词；若正在使用，保留当前正文但标记来源失效。"""
        path = _library_path(filename)
        try:
            if os.path.isfile(path):
                os.remove(path)
        except Exception as e:
            renpy.notify("删除失败：" + str(e))
            return
        if (persistent.prompt_source or "") == filename:
            persistent.prompt_source = "（库文件已删除）"
        renpy.notify("已删除库文件 %s" % filename)
        renpy.restart_interaction()

    def import_prompt_from_markdown():
        """
        界面按钮动作：选择 .md 提示词，读取后自动存入提示词库并设为当前提示词。
        只替换 persistent.system_prompt，不自动开始游戏；
        设置页中修改后仍需点击「应用到当前游戏」。
        """
        path = choose_markdown_file()
        if not path:
            # 用户取消或没有可用的选择框
            return
        try:
            text = read_prompt_markdown(path)
        except Exception as e:
            renpy.notify("导入失败：" + str(e))
            return

        try:
            saved_name = save_prompt_to_library(text, os.path.basename(path))
        except Exception:
            saved_name = os.path.basename(path)

        persistent.system_prompt = text
        persistent.prompt_source = saved_name
        persistent.prompt_sync_locked = False
        reset_character_identity_for_draft()
        renpy.notify("已导入 %s（%d 字，已存入提示词库）" % (saved_name, len(text)))
        renpy.restart_interaction()

    def clear_system_prompt():
        """
        界面按钮动作：清空提示词、来源与角色卡身份。
        本软件没有内置提示词，清空后需要重新导入或填写才能开始。
        """
        persistent.system_prompt = ""
        persistent.prompt_source = ""
        persistent.prompt_sync_locked = False
        reset_character_identity_for_draft()
        renpy.notify("提示词已清空")
        renpy.restart_interaction()
