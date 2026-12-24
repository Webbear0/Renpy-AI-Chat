## ============================================================================
## llm_api.rpy — LLM API 调用模块
## ============================================================================
## 本文件封装了与大语言模型 API 交互的所有 Python 逻辑。
## 使用 Python 内置的 urllib.request 和 json 库，无需额外依赖。
## ============================================================================

## ---------------------------------------------------------------------------
## persistent 变量声明（跨存档持久化保存）
## ---------------------------------------------------------------------------
## persistent 变量存储在 Ren'Py 的全局持久化数据中，不随单个存档变化。
## 玩家设置一次 API Key 后，所有存档都可共享。

# API 请求地址，默认使用 DeepSeek AI
default persistent.api_url = "https://api.deepseek.com/chat/completions"

# API 密钥，玩家需在设置中填写
default persistent.api_key = ""

# 使用的模型名称
# 官方现役模型：deepseek-flash（当前由 DeepSeek-V4.1-Flash-1214 服务）
default persistent.api_model = "deepseek-flash"


init 999 python:
    # 官方已把 deepseek-v4-flash 降为兼容别名（自动路由到新模型），
    # 这里把旧配置里保存的旧模型名一次性迁移到现役名称。
    if getattr(persistent, "api_model", None) == "deepseek-v4-flash":
        persistent.api_model = "deepseek-flash"


init python:
    import builtins
    import urllib.request
    import urllib.parse
    import json
    import socket
    import ssl
    import threading
    import time
    import sys
    import types

    # 流式输出时界面刷新的最小间隔（秒）：分片只更新数据，按此节流重绘界面，
    # 避免每个分片都整屏重建导致长对话卡顿。
    STREAM_REFRESH_INTERVAL = 0.05

    # 防御异常/恶意网关的资源上限（正常模型回复远小于这些值）。
    SSE_MAX_LINE_BYTES = 1024 * 1024
    SSE_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
    SSE_MAX_EVENT_CHARS = 1024 * 1024

    # 仅存在于当前进程的运行态标记：挂在独立模块上（sys.modules），不进入 Ren'Py 存档、
    # 不受读档回滚影响，用来区分“确实有后台线程在跑”与“存档里残留的生成中状态”。
    _chat_runtime = sys.modules.get("renpy_ai_chat_runtime")
    if _chat_runtime is None:
        _chat_runtime = types.ModuleType("renpy_ai_chat_runtime")
        _chat_runtime.gen_active = False
        _chat_runtime.mem_active = False
        # 生成任务令牌：每次发起生成或作废旧线程时递增；线程只在自己持有最新令牌时才允许写 store
        _chat_runtime.gen_token = 0
        sys.modules["renpy_ai_chat_runtime"] = _chat_runtime

    def validate_api_url(raw_url):
        """校验 API 地址：只允许 http(s)；远程地址必须使用 https，避免 API Key 明文传输。"""
        url = (raw_url or "").strip()
        if not url:
            raise ValueError("API 地址为空，请在「设置」中填写。")
        if any(ord(ch) < 0x20 or ch == " " for ch in url):
            raise ValueError("API 地址不能包含空格或换行，请检查后重试。")
        try:
            parts = urllib.parse.urlsplit(url)
            host = (parts.hostname or "").strip().lower()
        except Exception:
            raise ValueError("API 地址格式无效。")
        scheme = (parts.scheme or "").lower()
        if scheme not in ("http", "https") or not host:
            raise ValueError("API 地址格式无效，需为 https:// 开头的完整地址（例如 https://api.deepseek.com/chat/completions）。")
        if scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("出于安全考虑，远程 API 地址必须使用 https://（仅本机地址允许 http://）。")
        return url

    def get_clipboard_text():
        """
        从系统剪贴板获取文本内容（跨平台）。
        Windows: ctypes Win32 API
        macOS: subprocess pbpaste
        Linux: subprocess xclip
        """
        import platform
        system = platform.system()

        # ---- Windows ----
        if system == "Windows":
            try:
                import ctypes
                from ctypes import wintypes
                CF_UNICODETEXT = 13
                # 必须显式声明 64 位句柄的 argtypes/restype，
                # 否则默认 c_int 会截断 HANDLE，导致 GlobalLock 失败、永远读到空串。
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

                user32.OpenClipboard.argtypes = [wintypes.HWND]
                user32.OpenClipboard.restype = wintypes.BOOL
                user32.GetClipboardData.argtypes = [wintypes.UINT]
                user32.GetClipboardData.restype = wintypes.HANDLE
                user32.CloseClipboard.restype = wintypes.BOOL
                kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
                kernel32.GlobalLock.restype = ctypes.c_void_p
                kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
                kernel32.GlobalUnlock.restype = wintypes.BOOL

                if not user32.OpenClipboard(None):
                    return ""
                try:
                    handle = user32.GetClipboardData(CF_UNICODETEXT)
                    if not handle:
                        return ""
                    ptr = kernel32.GlobalLock(handle)
                    if not ptr:
                        return ""
                    try:
                        return ctypes.wstring_at(ptr)
                    finally:
                        kernel32.GlobalUnlock(handle)
                finally:
                    user32.CloseClipboard()
            except Exception:
                return ""

        # ---- macOS ----
        elif system == "Darwin":
            try:
                import subprocess
                result = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3)
                return result.stdout if result.returncode == 0 else ""
            except Exception:
                return ""

        # ---- Linux ----
        else:
            try:
                import subprocess
                result = subprocess.run(["xclip", "-selection", "clipboard", "-o"], capture_output=True, text=True, timeout=3)
                return result.stdout if result.returncode == 0 else ""
            except Exception:
                return ""

    def paste_to_persistent(field_name):
        """
        将剪贴板内容粘贴到指定的 persistent 字段。
        用于屏幕中的"粘贴"按钮 action。
        """
        text = get_clipboard_text().strip()
        if not text:
            return
        if field_name in ("api_url", "api_key"):
            # 地址与密钥是单行值：去掉粘贴进来的换行 / 制表符，避免写入请求头或 URL 时出错
            text = "".join(ch for ch in text if ch not in "\r\n\t")
        if field_name == "system_prompt" and len(text) > MAX_PROMPT_CHARS:
            text = text[:MAX_PROMPT_CHARS]
            renpy.notify("提示词超过 %d 字符上限，已截取前 %d 字符" % (MAX_PROMPT_CHARS, MAX_PROMPT_CHARS))
        setattr(persistent, field_name, text)
        if field_name == "system_prompt":
            # 整段替换提示词后，不再沿用旧角色卡的名字与开场白
            persistent.prompt_source = "剪贴板"
            persistent.prompt_sync_locked = False
            reset_character_identity_for_draft()

    def apply_system_prompt():
        """
        将设置中修改的 System Prompt 立即应用到当前游戏存档。
        更新 messages[0] 的内容。本软件不内置任何提示词：
        主提示词为空且没有其他可用组装器条目时不应用，也不会自动补默认设定。
        注意：主菜单也能打开「设置」，此时 default 变量尚未初始化，
        所以用 getattr 安全取值。
        """
        msgs = getattr(store, "messages", None)
        if not msgs:
            renpy.notify("当前没有进行中的游戏")
            return
        if getattr(store, "is_group_chat", False):
            renpy.notify("当前是群聊会话：请通过「群聊」管理场景与成员")
            return

        sp = persistent.system_prompt or ""
        if len(sp) > MAX_PROMPT_CHARS:
            renpy.notify("System Prompt 超过 %d 字符上限，请精简后再应用" % MAX_PROMPT_CHARS)
            return
        if not sp.strip() and not prompt_assembler_has_prompt():
            renpy.notify("System Prompt 为空：请先导入 .md 或填写设定")
            return

        ## 草稿里的提示词来源变了（库文件 / Markdown / 剪贴板 / 清空）：现在才
        ## 真正提交角色身份重置；单纯编辑同一角色卡的提示词不会换掉角色名。
        new_source = persistent.prompt_source or ""
        if (new_source != (getattr(store, "active_prompt_source", "") or "")
                and not new_source.startswith("角色卡：")):
            reset_character_identity()

        name = getattr(store, "player_name", "") or "冒险者"
        char_name = persistent.character_name or "AI"
        desc = getattr(store, "active_persona_description", "") or ""
        if not desc:
            desc = get_current_persona_description()

        ## 组装器读取的是“当前会话已提交的快照”，而不是设置页里正在
        ## 编辑的 persistent.system_prompt 草稿；点“应用”才更新快照。
        store.active_system_prompt = sp
        store.active_prompt_source = persistent.prompt_source or ""
        store.active_persona_description = desc
        msgs[0] = {"role": "system", "content": compose_system_content(sp, name, char_name, desc)}
        sync_current_prompt_to_library()
        try:
            if getattr(persistent, "current_session_id", "") or "":
                save_current_session()
        except Exception:
            pass
        try:
            if prompt_assembler_is_active():
                renpy.notify("System Prompt 已应用到当前会话；提示词组装器将按新快照组装")
            else:
                renpy.notify("System Prompt 已应用到当前游戏")
        except Exception:
            renpy.notify("System Prompt 已应用到当前游戏")

    def is_error_assistant_msg(msg):
        """判断消息是否为错误提示气泡。错误气泡只用于界面提示，不参与后续
        请求上下文、也不作为重新生成的候选。

        新消息用显式 is_error 字段标记；只有加载旧会话（没有该字段）时才回退
        到旧的 [错误] 前缀判断，避免把恰好以“[错误]”开头的正常模型回复误判。
        """
        if not isinstance(msg, builtins.dict):
            return False
        if msg.get("role") != "assistant":
            return False
        if "is_error" in msg:
            return bool(msg.get("is_error"))
        return (msg.get("content") or "").lstrip().startswith("[错误]")

    def is_dialog_visible_msg(msg):
        """计入「可见对话」统计与长期记忆摘要的消息：
        user / assistant，排除隐藏的 _auto 指令与错误提示气泡。
        记忆摘要覆盖条数、裁剪与顶栏用量都按这个统一口径计数。"""
        if not isinstance(msg, builtins.dict):
            return False
        if msg.get("role") not in ("user", "assistant"):
            return False
        if msg.get("_auto"):
            return False
        if is_error_assistant_msg(msg):
            return False
        return True

    class _LLMStreamError(str):
        """流式请求的错误提示（str 子类）：工作线程据此识别错误，
        不会把报错文本拼进已输出的 AI 回复正文。"""
        pass

    class _LLMRetryableStreamError(_LLMStreamError):
        """未收到任何正文的空回复：群聊自动重试有限次数，已有半截正文不重发。"""
        pass

    def _format_api_error_payload(err):
        """把 API / 网关返回的 error 字段（字符串或对象）整理成一行错误提示。"""
        if isinstance(err, builtins.dict):
            msg = err.get("message") or err.get("msg") or ""
            code = err.get("code") or err.get("type") or ""
            if msg and code:
                return "[错误] API 返回错误（%s）：%s" % (code, msg)
            if msg:
                return "[错误] API 返回错误：%s" % msg
            try:
                return "[错误] API 返回错误：%s" % json.dumps(err, ensure_ascii=False)[:200]
            except Exception:
                return "[错误] API 返回错误：%s" % err
        return "[错误] API 返回错误：%s" % (err or "未知错误")

    def build_character_post_history_block(messages=None):
        """把当前角色卡的 post_history_instructions 作为 system 末段注入。"""
        raw = (getattr(persistent, "character_post_history_instructions", "") or "").strip()
        if not raw:
            return ""
        try:
            rendered = render_macros(
                raw, getattr(store, "player_name", "") or "冒险者",
                getattr(persistent, "character_name", "") or "AI", messages=messages,
            ).strip()
        except Exception:
            rendered = raw
        if not rendered:
            return ""
        return "【后置角色指令】\n" + rendered

    def clean_messages_for_api(messages, return_meta=False):
        """
        组装本次发往 API 的消息列表：
          若提示词组装器已启用且有条目，交给 build_assembled_messages：
            - 启用条目按来源解析（现有 System Prompt / 人设 / 世界书 / 记忆摘要 / 自定义文本）；
            - 系统区条目按顺序合并进 system 消息；
            - 对话内注入条目按深度插入聊天历史；
            - 同样遵循历史窗口与摘要跳过规则。
          否则沿用旧版拼接逻辑，保证兼容。
        return_meta=True 时返回 (api_messages, meta)，meta 字段：
          - sent_dialog：实际发送的可见对话条数（不含 system、_auto、错误气泡与注入条目）
          - injected：对话内注入条数（用于诊断）
          - injected_non_system：角色不是 system 的注入条数
        """
        meta = {"injected": 0, "injected_non_system": 0, "sent_dialog": 0}
        try:
            if getattr(store, "is_group_chat", False) and messages is getattr(store, "messages", None):
                return build_group_api_messages(messages, return_meta=True) if return_meta else build_group_api_messages(messages)
        except Exception:
            pass
        try:
            if prompt_assembler_is_active():
                return build_assembled_messages(messages, return_meta=True) if return_meta else build_assembled_messages(messages)
        except Exception:
            pass
        return clean_messages_for_api_legacy(messages, return_meta=True) if return_meta else clean_messages_for_api_legacy(messages)

    def clean_messages_for_api_legacy(messages, return_meta=False):
        """
        旧版组装逻辑（组装器未启用或条目为空时使用）：
          1) 跳过错误提示气泡（[错误] ...），避免错误文本污染后续上下文；
          2) 按长期记忆摘要跳过已被摘要覆盖的早期可见消息；
          3) 世界书按最近可见消息触发，命中段落追加到 system；
          4) 长期记忆摘要段落追加到 system；
          5) 按历史窗口保留最近 N 条；返回的字典只含 role / content。
        本地 messages 本身不会被裁剪或修改。
        """
        meta = {"injected": 0, "injected_non_system": 0, "sent_dialog": 0}
        limit = get_history_limit()
        clean = []
        for m in (messages or []):
            if is_error_assistant_msg(m):
                continue
            item = {"role": m.get("role") or "user", "content": m.get("content") or ""}
            if m.get("_auto"):
                item["_auto"] = True
            clean.append(item)
        if not clean:
            return ([], meta) if return_meta else []

        system_msg = clean[0]
        rest = clean[1:]

        ## 只要摘要有内容就随 system 发送（短对话里覆盖条数可能为 0：只注入不跳过）；
        ## 覆盖条数 > 0 时才跳过已被摘要覆盖的早期消息。
        summary_active = False
        summary_covers = False
        summary_text = ""
        summary_count = 0
        if messages is getattr(store, "messages", None):
            summary_text = (getattr(store, "memory_summary", "") or "").strip()
            if summary_text:
                summary_active = True
                try:
                    summary_count = int(getattr(store, "memory_summary_count", 0) or 0)
                except Exception:
                    summary_count = 0
                summary_covers = summary_count > 0

        if summary_covers:
            skipped = 0
            remaining = []
            for m in rest:
                if skipped < summary_count and m["role"] in ("user", "assistant") and not m.get("_auto"):
                    skipped += 1
                    continue
                remaining.append(m)
            rest = remaining

        suffix_parts = []
        if summary_active:
            try:
                mem_block = build_memory_summary_block(summary_text)
            except Exception:
                mem_block = ""
            if mem_block:
                suffix_parts.append(mem_block)
        try:
            wi_block = build_world_info_block(messages)
        except Exception:
            wi_block = ""
        if wi_block:
            suffix_parts.append(wi_block)
        try:
            post_block = build_character_post_history_block(messages)
        except Exception:
            post_block = ""
        if post_block:
            ## 只保留唯一的 leading system：部分 OpenAI 兼容网关（含 DeepSeek）
            ## 会拒绝历史末尾的第二条 system 消息。
            suffix_parts.append(post_block)

        if suffix_parts:
            base = system_msg.get("content") or ""
            system_msg["content"] = (base.rstrip() + "\n\n" + "\n\n".join(suffix_parts)).strip()

        trimmed = False
        if len(rest) > limit:
            rest = rest[-limit:]
            trimmed = True
        # token 预算：system（含人设/摘要/世界书）之外，按上下文预算从最旧的历史开始裁
        try:
            sys_tokens = message_tokens(system_msg)
            rest, budget_dropped = fit_history_to_budget(rest, get_prompt_token_budget() - sys_tokens)
            if budget_dropped > 0:
                trimmed = True
        except Exception:
            pass
        if trimmed or summary_covers:
            while rest and rest[0].get("role") == "assistant":
                rest.pop(0)

        meta["sent_dialog"] = sum(1 for m in rest if is_dialog_visible_msg(m))
        out = [{"role": system_msg["role"], "content": system_msg["content"]}]
        for m in rest:
            out.append({"role": m["role"], "content": m["content"]})
        return (out, meta) if return_meta else out

    def get_context_usage(messages):
        """返回当前上下文用量：发送条数、本地条数、粗估 token、摘要覆盖数、裁掉条数、世界书命中数。"""
        msgs = messages or []
        api_msgs, api_meta = clean_messages_for_api(msgs, return_meta=True)
        start_index = 1 if (msgs and isinstance(msgs[0], builtins.dict) and msgs[0].get("role") == "system") else 0
        # 可见对话总数：排除 system、隐藏 _auto 指令与错误提示气泡（与记忆摘要统计口径一致）
        total = sum(1 for m in msgs[start_index:] if is_dialog_visible_msg(m))
        # 已发送的对话条数：由组装 / 裁剪过程精确给出（不含对话内注入、_auto、错误气泡；
        # 对话内注入无论角色是 system 还是 user/assistant 都不算真实对话条数）
        try:
            sent = int(api_meta.get("sent_dialog", 0) or 0)
        except Exception:
            sent = 0
        sent = max(0, min(sent, total))
        joined = "\n".join((m.get("content") or "") for m in api_msgs)

        summarized = 0
        try:
            if msgs is getattr(store, "messages", None):
                summary_text = (getattr(store, "memory_summary", "") or "").strip()
                if summary_text:
                    cover = int(getattr(store, "memory_summary_count", 0) or 0)
                    eligible = sum(1 for m in msgs if is_dialog_visible_msg(m))
                    summarized = max(0, min(cover, eligible))
        except Exception:
            summarized = 0

        wi_count = 0
        try:
            if getattr(persistent, "world_info_enabled", True):
                wi_count = int(world_info_status(msgs).get("injected", 0))
        except Exception:
            wi_count = 0

        tokens = 0
        try:
            tokens = sum(message_tokens(m) for m in api_msgs)
        except Exception:
            tokens = estimate_tokens(joined)

        try:
            prompt_budget = get_prompt_token_budget()
            context_budget = get_context_budget()
        except Exception:
            prompt_budget = 0
            context_budget = 0

        return {
            "sent": sent,
            "total": total,
            "tokens": tokens,
            "chars": len(joined),
            "limit": get_history_limit(),
            "budget": context_budget,
            "prompt_budget": prompt_budget,
            "over_budget": bool(prompt_budget and tokens > prompt_budget),
            "dropped": max(0, total - sent),
            "summarized": summarized,
            "has_summary": summarized > 0,
            "trimmed": max(0, total - summarized - sent),
            "world_info": wi_count,
        }

    def context_usage_summary(messages):
        u = get_context_usage(messages)
        text = "上下文：发送 %d/%d 条 / 约 %d tokens（提示词预算 %d）" % (
            u["sent"], u["total"], u["tokens"], u.get("prompt_budget", 0))
        if getattr(store, "is_group_chat", False):
            text += " / 群聊 %d 人" % len(group_active_members())
        if u.get("summarized", 0) > 0:
            text += " / 已摘要 %d 条" % u["summarized"]
        if u.get("trimmed", 0) > 0:
            text += " / 已裁掉 %d 条早期消息" % u["trimmed"]
        if u.get("world_info", 0) > 0:
            text += " / 世界书命中 %d 条" % u["world_info"]
        if u.get("over_budget"):
            text += " / 超预算，请精简提示词或调大预算"
        # 上一次流式请求 API 返回的真实用量（仅同一会话）
        try:
            last_pt = int(getattr(store, "last_prompt_tokens", 0) or 0)
            last_ct = int(getattr(store, "last_completion_tokens", 0) or 0)
            same_session = (getattr(store, "last_usage_session", "") or "") == (getattr(persistent, "current_session_id", "") or "")
            if last_pt > 0 and same_session:
                text += " / 上次实际 %d+%d tokens" % (last_pt, last_ct)
        except Exception:
            pass
        return text

    def _compact_token_count(n):
        try:
            n = int(n)
        except Exception:
            n = 0
        if n < 1000:
            return str(n)
        return "%.1fk" % (n / 1000.0)

    def context_usage_compact(messages):
        """输入栏状态行使用的一行式用量：对话条数 + 粗估 tokens，必要时追加摘要/世界书/裁减。"""
        try:
            u = get_context_usage(messages)
        except Exception:
            return ""
        parts = ["对话 %d/%d" % (u.get("sent", 0), u.get("total", 0))]
        if getattr(store, "is_group_chat", False):
            try:
                parts.append("群聊 %d 人" % len(group_active_members()))
            except Exception:
                pass
        budget = u.get("prompt_budget", 0) or 0
        if budget:
            parts.append("≈%s/%s tokens" % (_compact_token_count(u.get("tokens", 0)), _compact_token_count(budget)))
        else:
            parts.append("≈%s tokens" % _compact_token_count(u.get("tokens", 0)))
        if u.get("summarized", 0) > 0:
            parts.append("摘要 %d" % u["summarized"])
        if u.get("world_info", 0) > 0:
            parts.append("世界书 %d" % u["world_info"])
        if u.get("trimmed", 0) > 0:
            parts.append("裁减 %d" % u["trimmed"])
        if u.get("over_budget"):
            parts.append("超预算")
        return " · ".join(parts)

    def _restore_pending_swipe():
        """重新生成失败时，把被暂时移出的旧 AI 回复放回 messages。"""
        pending = getattr(store, "pending_swipe", None)
        if pending:
            old_msg = pending.get("old_message")
            if old_msg:
                store.messages.append(old_msg)
        store.pending_swipe = None

    def launch_llm_thread():
        """统一入口：先标记生成线程运行态，再启动后台线程。
        标记与令牌都在启动前同步置位，避免 chat_ui 的读档恢复把刚发起的生成误判为过期状态。"""
        _chat_runtime.gen_token = getattr(_chat_runtime, "gen_token", 0) + 1
        _chat_runtime.gen_active = True
        renpy.invoke_in_thread(run_llm_thread, _chat_runtime.gen_token)

    def cancel_all_generation():
        """作废仍在运行的生成线程（回主菜单重新开始新游戏时调用）。
        递增令牌后，旧线程在下一处分片 / 循环出口发现自己已过期，直接退出且不写 store；
        同时中断正在阻塞的连接，避免旧线程在新一局里继续追加内容或保存会话。"""
        _chat_runtime.gen_token = getattr(_chat_runtime, "gen_token", 0) + 1
        if getattr(_chat_runtime, "gen_active", False):
            try:
                store.cancel_generation = True
            except Exception:
                pass
            _abort_active_stream()
        _chat_runtime.gen_active = False

    def recover_stale_chat_state():
        """清理存档中残留的“生成中 / 整理中”状态（读档 / 进入聊天界面时调用）。

        只有 store 标记为 busy 而当前进程没有对应后台线程时才清理，返回是否清理过。
        场景：旧版 Ren'Py 内置存档 / 自动存档保存于流式生成期间，读档后没有线程继续运行，
        界面会永久显示“正在生成回复…”。"""
        cleaned = False
        if getattr(store, "is_thinking", False) and not getattr(_chat_runtime, "gen_active", False):
            try:
                _restore_pending_swipe()
            except Exception:
                store.pending_swipe = None
            store.is_thinking = False
            store.is_streaming = False
            store.cancel_generation = False
            store.generating_speaker = None
            cleaned = True
        if getattr(store, "is_summarizing", False) and not getattr(_chat_runtime, "mem_active", False):
            store.is_summarizing = False
            cleaned = True
        return cleaned

    # 最近一次流式请求由 API 返回的 usage（include_usage）；None 表示没收到
    _STREAM_USAGE = {"usage": None, "token": None}
    # 当前正在读取的流式响应对象；点「停止」时由 stop_generation 主动中断，避免卡到超时
    _ACTIVE_STREAM = {"resp": None, "token": None}
    # 服务端是否接受 stream_options.include_usage；按 (API 地址, 模型) 记录，
    # 不因某个端点不支持而让同一进程里其他端点也永久失去 usage。
    _STREAM_USAGE_OPT_SUPPORTED = {}

    class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
        """安全的重定向策略：urllib 默认会把 Authorization 请求头原样转发给重定向目标，
        网关/恶意 302 可以把 API Key 引到别的站点或明文 HTTP。这里只允许
        同站点且通过 validate_api_url 校验的重定向，否则中止请求。"""

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            new_req = urllib.request.HTTPRedirectHandler.redirect_request(
                self, req, fp, code, msg, headers, newurl)
            if new_req is None:
                return None
            try:
                validate_api_url(new_req.full_url)
            except ValueError:
                raise ValueError("API 地址发生了不安全的重定向，已拒绝请求以保护 API Key。")
            old_netloc = urllib.parse.urlsplit(req.full_url).netloc.lower()
            new_netloc = urllib.parse.urlsplit(new_req.full_url).netloc.lower()
            if old_netloc != new_netloc:
                raise ValueError("API 地址发生了跨站重定向，已拒绝请求以保护 API Key。")
            return new_req

    def _safe_urlopen(req, timeout, ctx=None):
        """统一出口：默认校验证书，并对重定向做同站 + https 校验。"""
        if ctx is None:
            ctx = ssl.create_default_context()
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx), _SafeRedirectHandler())
        return opener.open(req, timeout=timeout)

    def _open_stream_request(api_url, api_key, body_dict, timeout):
        """构造并发送一次流式 POST 请求，返回可迭代的 response。"""
        api_url = validate_api_url(api_url)
        data = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url=api_url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Bearer " + api_key)
        # 保留证书校验，避免中间人攻击窃取 API Key
        ctx = ssl.create_default_context()
        return _safe_urlopen(req, timeout, ctx)

    def _open_stream_request_interruptible(api_url, api_key, body_dict, timeout, deadline=None, token=None):
        """在辅助线程中执行会阻塞的 urlopen，主流程每 50ms 检查一次「停止」标记。
        连接阶段（尚未拿到 response）点停止也能立刻让工作线程退出，不必等到 timeout；
        辅助线程拿到迟到的响应后按标记自行关闭，避免连接泄漏。
        返回值：response；若期间用户点了停止则返回 None；连接异常照常抛出。"""
        state = {"lock": threading.Lock(), "cancelled": False, "resp": None, "err": None}

        def _worker():
            try:
                resp = _open_stream_request(api_url, api_key, body_dict, timeout)
            except BaseException as e:
                with state["lock"]:
                    if not state["cancelled"]:
                        state["err"] = e
                return
            with state["lock"]:
                if state["cancelled"]:
                    try:
                        resp.close()
                    except Exception:
                        pass
                else:
                    state["resp"] = resp

        t = threading.Thread(target=_worker, name="renpy_ai_chat_open_stream", daemon=True)
        t.start()
        while t.is_alive():
            is_stale = token is not None and token != getattr(_chat_runtime, "gen_token", token)
            is_timed_out = deadline is not None and time.monotonic() >= deadline
            if getattr(store, "cancel_generation", False) or is_stale or is_timed_out:
                with state["lock"]:
                    state["cancelled"] = True
                if is_timed_out and not is_stale and not getattr(store, "cancel_generation", False):
                    raise TimeoutError("连接 API 超过总等待时限（%d 秒）" % timeout)
                return None
            t.join(0.05)
        with state["lock"]:
            err = state["err"]
            resp = state["resp"]
        if err is not None:
            raise err
        return resp

    def _apply_stream_usage(token=None):
        """把 API 返回的真实 usage 写入 store（用于顶栏「上次实际 … tokens」）。"""
        if token is not None and _STREAM_USAGE.get("token") != token:
            return
        usage = _STREAM_USAGE.get("usage")
        if not isinstance(usage, builtins.dict) or not usage:
            return
        try:
            pt = int(usage.get("prompt_tokens") or 0)
            ct = int(usage.get("completion_tokens") or 0)
        except Exception:
            return
        if pt <= 0 and ct <= 0:
            return
        store.last_prompt_tokens = pt
        store.last_completion_tokens = ct
        store.last_usage_session = persistent.current_session_id or ""

    def _abort_active_stream():
        """主动中断当前流式请求：shutdown 底层 socket 并关闭响应，让阻塞中的读取立刻返回。"""
        resp = _ACTIVE_STREAM.get("resp")
        _ACTIVE_STREAM["resp"] = None
        _ACTIVE_STREAM["token"] = None
        if resp is None:
            return
        try:
            fp = getattr(resp, "fp", None)
            raw = getattr(fp, "raw", None)
            sock = getattr(raw, "_sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
        except Exception:
            pass
        try:
            resp.close()
        except Exception:
            pass

    def stop_generation():
        """界面动作：请求停止当前生成，并立刻中断正在阻塞读取的流式连接。"""
        if not getattr(store, "is_thinking", False):
            return
        if getattr(store, "cancel_generation", False):
            return
        store.cancel_generation = True
        _abort_active_stream()
        renpy.notify("正在停止生成…")
        renpy.restart_interaction()

    def _assistant_msg(content, group_ctx=False, sp_name="", sp_card="", candidates=None, cand_index=0):
        """构造 assistant 消息；群聊时为消息标注发言者与头像来源。"""
        cands = list(candidates) if candidates is not None else [content]
        msg = {
            "role": "assistant",
            "content": content,
            "candidates": cands,
            "cand_index": cand_index,
            "is_error": False,
        }
        if group_ctx:
            msg["speaker"] = sp_name or "成员"
            msg["speaker_card"] = sp_card or ""
        return msg

    def _error_assistant_msg(text, group_ctx=False, sp_name="", sp_card="", fresh_turn=False):
        """错误提示气泡（仅界面展示，不参与上下文）。
        群聊时把本轮预定发言者记录到气泡上：错误气泡显示为“系统”，
        但重试 / 继续 / 轮询时据此恢复真正的发言者，避免把“系统”当成成员。
        fresh_turn=True 表示失败的是上一轮助手回复之后的新回合（如点击成员名指定发言）；
        重新生成时不应把上一条助手回复当成被替换的旧回复。"""
        msg = _assistant_msg(text, group_ctx, "系统", "")
        msg["is_error"] = True
        if group_ctx and (sp_name or sp_card):
            msg["intent_speaker"] = sp_name or ""
            msg["intent_speaker_card"] = sp_card or ""
            if fresh_turn:
                msg["fresh_turn"] = True
        return msg

    def _stream_with_empty_retry(messages, token, allow_retry=False, max_retries=2):
        """群聊成员偶尔收到 200 空流时，同一位成员自动重试（最多两次）。

        只有“完全没有正文”的错误才重发；一旦已经输出任何片段，绝不重试，
        否则会把半截回复与重试结果重复拼接。每次尝试仍受 token/cancel 控制。
        """
        retries = 0
        while True:
            got_content = False
            retry = False
            for chunk in call_llm_api_stream(messages, token):
                if isinstance(chunk, _LLMStreamError):
                    if (allow_retry and not got_content
                            and isinstance(chunk, _LLMRetryableStreamError)
                            and retries < max_retries):
                        retries += 1
                        retry = True
                        break
                    yield chunk
                    return
                got_content = True
                yield chunk
            if not retry:
                return
            if (token != getattr(_chat_runtime, "gen_token", token)
                    or getattr(store, "cancel_generation", False)):
                return

    def run_llm_thread(token=None):
        """
        后台线程工作函数 — 调用 API 并更新游戏状态。
        支持候选回复（Swipe）：若存在 pending_swipe，新回复会追加为旧回复的下一个候选。
        token：发起本次生成时的任务令牌；令牌过期（玩家退回主菜单重新开局）后
        线程不得再写入 store / 保存会话，必须在每一处分片与出口自行退出。
        """
        if token is None:
            token = getattr(_chat_runtime, "gen_token", 0)

        def _stale():
            return token != getattr(_chat_runtime, "gen_token", token)

        if _stale():
            # 线程还没真正开始就已经被作废（玩家已退回主菜单重开新局）：什么都不做
            return
        _chat_runtime.gen_active = True
        store.is_streaming = False
        first_chunk = True
        stopped = False
        last_restart = 0.0
        # 记下发起本次生成的会话：结束时若会话已切换，不用新会话触发自动摘要
        job_session_id = getattr(persistent, "current_session_id", "") or ""
        group_ctx = bool(getattr(store, "is_group_chat", False))
        _spk = getattr(store, "generating_speaker", None) if group_ctx else None
        if not isinstance(_spk, builtins.dict):
            _spk = None
        sp_name = (_spk or {}).get("name") or ""
        sp_card = (_spk or {}).get("card") or ""
        try:
            if _stale():
                return
            for chunk in _stream_with_empty_retry(store.messages, token, bool(group_ctx)):
                if _stale():
                    return
                if getattr(store, "cancel_generation", False):
                    stopped = True
                    break
                is_err_chunk = isinstance(chunk, _LLMStreamError)
                if first_chunk:
                    pending = getattr(store, "pending_swipe", None)
                    if is_err_chunk:
                        # 尚未输出任何内容就报错（含重新生成失败 / 群聊开场失败）：
                        # 恢复旧回复（若有），把错误单独显示为一条气泡；不进入候选。
                        if pending is not None:
                            _restore_pending_swipe()
                        err_text = (chunk or "").strip()
                        prev_msgs = getattr(store, "messages", None) or []
                        prev_last = prev_msgs[-1] if prev_msgs else None
                        fresh = bool(group_ctx and pending is None and prev_last
                                     and prev_last.get("role") == "assistant"
                                     and not prev_last.get("_auto")
                                     and not is_error_assistant_msg(prev_last))
                        store.messages.append(_error_assistant_msg(err_text, group_ctx, sp_name, sp_card, fresh))
                        first_chunk = False
                        break

                    store.is_streaming = True
                    if pending is not None:
                        old_cands = list(pending.get("old_candidates") or [""])
                        new_cands = old_cands + [chunk]
                        store.messages.append(_assistant_msg(chunk, group_ctx, sp_name, sp_card, new_cands, len(new_cands) - 1))
                        store.pending_swipe = None
                    else:
                        store.messages.append(_assistant_msg(chunk, group_ctx, sp_name, sp_card))
                    if group_ctx:
                        try:
                            group_note_speaker_spoke(sp_name, sp_card)
                        except Exception:
                            pass
                    first_chunk = False
                elif is_err_chunk:
                    # 流式中途断开 / 超时 / 异常：报错文本不能拼进已输出的 AI 回复正文；
                    # 保留已生成的部分，另起一条错误提示气泡（只提供重新生成 / 删除）。
                    err_text = (chunk or "").strip()
                    store.messages.append(_error_assistant_msg(err_text, group_ctx, sp_name, sp_card))
                    break
                else:
                    msg = store.messages[-1]
                    msg["content"] = (msg.get("content") or "") + chunk
                    cands = msg.get("candidates")
                    if isinstance(cands, builtins.list) and cands:
                        try:
                            idx = int(msg.get("cand_index", 0))
                        except Exception:
                            idx = 0
                        idx = max(0, min(idx, len(cands) - 1))
                        msg["cand_index"] = idx
                        cands[idx] = msg["content"]

                now = time.monotonic()
                if now - last_restart >= STREAM_REFRESH_INTERVAL:
                    last_restart = now
                    renpy.restart_interaction()

            if _stale():
                return
            if getattr(store, "cancel_generation", False):
                stopped = True
            if first_chunk:
                if stopped or getattr(store, "cancel_generation", False):
                    # 用户主动停止，且还没收到任何内容：恢复旧回复（若有），并追加一条
                    # 系统提示气泡，让玩家能点「重新生成」重试；隐藏的自动指令保留，
                    # 重新生成时可在原有的请求基础上再次发送。
                    stopped = True
                    pending = getattr(store, "pending_swipe", None)
                    if pending is not None:
                        _restore_pending_swipe()
                    msgs_now = getattr(store, "messages", None) or []
                    prev_last = msgs_now[-1] if msgs_now else None
                    fresh = bool(group_ctx and pending is None and prev_last
                                 and prev_last.get("role") == "assistant"
                                 and not prev_last.get("_auto")
                                 and not is_error_assistant_msg(prev_last))
                    store.messages.append(_error_assistant_msg(
                        "[错误] 已停止生成，本轮尚未收到 AI 回复；可点「重新生成」重试。",
                        group_ctx, sp_name, sp_card, fresh))
                else:
                    pending = getattr(store, "pending_swipe", None)
                    if pending:
                        _restore_pending_swipe()
                    msgs_now = getattr(store, "messages", None) or []
                    prev_last = msgs_now[-1] if msgs_now else None
                    fresh = bool(group_ctx and pending is None and prev_last
                                 and prev_last.get("role") == "assistant"
                                 and not prev_last.get("_auto")
                                 and not is_error_assistant_msg(prev_last))
                    store.messages.append(_error_assistant_msg(
                        "[错误] 本轮没有收到任何 AI 回复，请检查网关是否支持流式输出后重试。",
                        group_ctx, sp_name, sp_card, fresh))
        except Exception as e:
            if _stale():
                return
            pending = getattr(store, "pending_swipe", None)
            msgs_now = getattr(store, "messages", None) or []
            prev_last = msgs_now[-1] if msgs_now else None
            fresh = bool(group_ctx and first_chunk and pending is None and prev_last
                         and prev_last.get("role") == "assistant"
                         and not prev_last.get("_auto")
                         and not is_error_assistant_msg(prev_last))
            if pending is not None:
                _restore_pending_swipe()
            err = "[错误] 生成回复时异常: " + str(e)
            store.messages.append(_error_assistant_msg(err, group_ctx, sp_name, sp_card, fresh))
        finally:
            if _stale():
                # 已过期：新一局已经开始，不能再用旧线程的状态覆盖 store 或写会话文件
                return
            store.pending_swipe = None
            store.cancel_generation = False
            store.is_streaming = False
            try:
                _apply_stream_usage(token)
            except Exception:
                pass
            try:
                save_current_session()
            except Exception:
                pass
            # 自动摘要的触发与结算都在 is_thinking 仍为 True（聊天忙锁仍持有）
            # 时完成；否则清掉 busy 到设置 is_summarizing 之间，主线程可以重入，
            # 新发送的 is_thinking 会被旧收尾错误清掉。
            last_err = True
            try:
                msgs_now = getattr(store, "messages", None)
                last_msg = msgs_now[-1] if msgs_now else None
                last_err = bool(last_msg and is_error_assistant_msg(last_msg))
                if not last_err and not stopped and not getattr(store, "cancel_generation", False):
                    maybe_auto_summarize(job_session_id)
            except Exception:
                store.is_summarizing = False
                _chat_runtime.mem_active = False
            if _stale():
                return
            try:
                if group_ctx:
                    group_auto_after_reply(
                        bool(not last_err and not stopped and not getattr(store, "cancel_generation", False))
                    )
            except Exception:
                pass
            store.is_thinking = False
            store.is_streaming = False
            store.generating_speaker = None
            _chat_runtime.gen_active = False
            renpy.restart_interaction()

    def call_llm_api_stream(messages, token=None):
        """
        调用兼容 OpenAI 格式的流式 (Streaming) LLM API。
        这是一个包含 yield 的迭代器。

        返回 (Yields):
            str: 每次从网络读取到的正文碎片。
            _LLMStreamError: 明确错误（调用方据此保留半截正文并另起错误气泡）。
        """
        if token is None:
            token = getattr(_chat_runtime, "gen_token", 0)

        def _is_stale():
            return token != getattr(_chat_runtime, "gen_token", token)

        # ---- 检查 API Key 是否已配置 ----
        api_key = (persistent.api_key or "").strip()
        api_url = persistent.api_url or "https://api.deepseek.com/chat/completions"
        api_model = persistent.api_model or "deepseek-flash"

        if not api_key:
            yield _LLMStreamError("[错误] API Key 未配置，请在「设置」菜单中填写你的 API Key。")
            return

        try:
            api_url = validate_api_url(api_url)
        except ValueError as e:
            yield _LLMStreamError("[错误] " + str(e))
            return

        # 用户已经点了「停止」：不再发请求
        if getattr(store, "cancel_generation", False):
            return

        # 上下文裁剪与请求参数都来自「生成参数」面板（可在设置中调整）
        gen = get_generation_params()
        api_messages = clean_messages_for_api(messages)
        prompt_budget = get_prompt_token_budget()
        prompt_cost = sum(message_tokens(m) for m in api_messages)
        if prompt_cost > prompt_budget:
            yield _LLMStreamError(
                "[错误] 上下文预算不足：本次请求约 %d tokens，提示词预算只有 %d"
                "（上下文 %d − 回复预留 %d）。请精简提示词 / 角色卡 / 世界书，"
                "或调大上下文预算后再试。"
                % (prompt_cost, prompt_budget, get_context_budget(), gen["max_tokens"])
            )
            return
        if not any((m.get("role") != "system") for m in api_messages):
            yield _LLMStreamError(
                "[错误] 没有可发送的对话内容：上下文预算不足或对话为空。请精简提示词或调大预算后重试。"
            )
            return

        request_body = {
            "model": api_model,
            "messages": api_messages,
            "temperature": gen["temperature"],
            "top_p": gen["top_p"],
            "max_tokens": gen["max_tokens"],
            "frequency_penalty": gen["frequency_penalty"],
            "presence_penalty": gen["presence_penalty"],
            "stream": True,
        }
        try:
            seed_val = int(gen.get("seed", -1))
        except Exception:
            seed_val = -1
        if seed_val >= 0:
            request_body["seed"] = seed_val
        try:
            stops = parse_stop_strings(gen.get("stop", ""))
        except Exception:
            stops = []
        if stops:
            request_body["stop"] = stops

        _STREAM_USAGE["usage"] = None
        _STREAM_USAGE["token"] = token

        timeout_seconds = gen["timeout"]
        deadline = time.monotonic() + timeout_seconds
        opts_key = (api_url, api_model)
        usage_opt_supported = bool(_STREAM_USAGE_OPT_SUPPORTED.get(opts_key, True))

        def _usage_snapshot(usage_obj):
            if isinstance(usage_obj, builtins.dict) and _STREAM_USAGE.get("token") == token:
                _STREAM_USAGE["usage"] = usage_obj

        try:
            body = dict(request_body)
            if usage_opt_supported:
                body["stream_options"] = {"include_usage": True}
            try:
                response = _open_stream_request_interruptible(
                    api_url, api_key, body, timeout_seconds, deadline=deadline, token=token
                )
            except urllib.error.HTTPError as e:
                err_body = ""
                try:
                    err_body = e.read(4096).decode("utf-8", "replace")
                except Exception:
                    pass
                if (usage_opt_supported and e.code in (400, 422)
                        and "stream_options" in (err_body or "").lower()):
                    # 该端点不支持 stream_options：只记住它的能力并重试一次。
                    _STREAM_USAGE_OPT_SUPPORTED[opts_key] = False
                    usage_opt_supported = False
                    body.pop("stream_options", None)
                    response = _open_stream_request_interruptible(
                        api_url, api_key, body, timeout_seconds, deadline=deadline, token=token
                    )
                else:
                    yield _LLMStreamError(
                        "[错误] API 请求失败 (HTTP %s): %s"
                        % (e.code, err_body[:200] if err_body else e.reason)
                    )
                    return

            # 连接阶段用户点了「停止」或任务已失效：辅助线程会关闭迟到的响应。
            if response is None:
                return
            if _is_stale() or getattr(store, "cancel_generation", False):
                try:
                    response.close()
                except Exception:
                    pass
                return

            _ACTIVE_STREAM["resp"] = response
            _ACTIVE_STREAM["token"] = token

            with response:
                bytes_read = [0]

                def _remaining_time():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            "等待 API 回复超过总时限（%d 秒），已中止本次生成。" % timeout_seconds
                        )
                    return remaining

                def _prepare_socket_read():
                    remaining = _remaining_time()
                    try:
                        response.fp.raw._sock.settimeout(max(0.05, remaining))
                    except Exception:
                        pass

                def _readline_bounded():
                    """一次带总 deadline、单行和总字节上限的读取。

                    必须在原始行读取层设置剩余 socket 超时，不能只在完整 SSE
                    事件之间检查：否则只发 data: 行却不发空行时事件永不出队。
                    """
                    _prepare_socket_read()
                    raw_line = response.readline(SSE_MAX_LINE_BYTES + 1)
                    if not raw_line:
                        return b""
                    if len(raw_line) > SSE_MAX_LINE_BYTES:
                        raise RuntimeError("SSE 单行超过 1 MB 上限，已中止读取。")
                    bytes_read[0] += len(raw_line)
                    if bytes_read[0] > SSE_MAX_RESPONSE_BYTES:
                        raise RuntimeError("SSE 响应超过 4 MB 上限，已中止读取。")
                    _remaining_time()
                    return raw_line

                first_line = None
                while True:
                    raw = _readline_bounded()
                    if not raw:
                        break
                    if _is_stale() or getattr(store, "cancel_generation", False):
                        return
                    text_line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if text_line.strip():
                        first_line = text_line.lstrip("\ufeff").strip()
                        break

                if first_line is None:
                    yield _LLMRetryableStreamError("[错误] API 返回了空响应（没有可读取的流式内容）。")
                    return

                # 兼容 HTTP 200 但网关忽略 stream:true，直接返回普通 OpenAI JSON 的情况。
                if not first_line.startswith(("data:", "event:", "id:", "retry:", ":")):
                    chunks = []
                    remaining_bytes = 1024 * 1024 + 1
                    while remaining_bytes > 0:
                        _prepare_socket_read()
                        reader = getattr(response, "read1", None)
                        part = reader(min(65536, remaining_bytes)) if reader is not None else response.read(1)
                        if not part:
                            break
                        chunks.append(part)
                        remaining_bytes -= len(part)
                        _remaining_time()
                    raw_rest = b"".join(chunks)
                    if len(raw_rest) > 1024 * 1024:
                        yield _LLMStreamError("[错误] 网关返回了过大的非流式响应，已中止读取。")
                        return
                    combined = (first_line + "\n" + raw_rest.decode("utf-8", "replace")).strip()
                    try:
                        plain_obj = json.loads(combined)
                    except Exception:
                        yield _LLMStreamError("[错误] API 返回了 HTTP 200，但内容既不是 SSE 也不是合法 JSON。")
                        return
                    if not isinstance(plain_obj, builtins.dict):
                        yield _LLMStreamError("[错误] API 返回了无法识别的 JSON 响应。")
                        return
                    if plain_obj.get("error"):
                        yield _LLMStreamError(_format_api_error_payload(plain_obj.get("error")))
                        return
                    _usage_snapshot(plain_obj.get("usage"))
                    choices = plain_obj.get("choices") or []
                    plain_text = ""
                    if choices and isinstance(choices[0], builtins.dict):
                        plain_text = ((choices[0].get("message") or {}).get("content") or "")
                    if plain_text and str(plain_text).strip():
                        yield str(plain_text)
                    else:
                        yield _LLMRetryableStreamError("[错误] API 返回了 HTTP 200 的普通 JSON，但其中没有回复正文。")
                    return

                def _lines():
                    yield first_line
                    while True:
                        raw = _readline_bounded()
                        if not raw:
                            return
                        if _is_stale() or getattr(store, "cancel_generation", False):
                            return
                        yield raw.decode("utf-8", "replace").rstrip("\r\n")

                def _events():
                    pending = []
                    pending_chars = 0
                    for line in _lines():
                        if line == "":
                            if pending:
                                yield "\n".join(pending)
                                pending = []
                                pending_chars = 0
                            continue
                        if line.startswith(":"):
                            continue
                        if line.startswith("data:"):
                            value = line[5:]
                            if value.startswith(" "):
                                value = value[1:]
                            pending.append(value)
                            pending_chars += len(value) + 1
                            if pending_chars > SSE_MAX_EVENT_CHARS:
                                raise RuntimeError("单个 SSE 事件的数据超过 1 MB 上限，已中止读取。")
                    if pending:
                        yield "\n".join(pending)

                saw_terminator = False
                saw_content = False
                pending_ws = ""

                for event_text in _events():
                    if _is_stale() or getattr(store, "cancel_generation", False):
                        return
                    if time.monotonic() > deadline:
                        yield _LLMStreamError(
                            "[错误] 等待 API 回复超过总时限（%d 秒），已中止本次生成。" % timeout_seconds
                        )
                        return
                    if not event_text.strip():
                        continue
                    if event_text.strip() == "[DONE]":
                        saw_terminator = True
                        break

                    try:
                        chunk_data = json.loads(event_text)
                    except Exception:
                        yield _LLMStreamError(
                            "[错误] API 的 SSE 数据块不是合法 JSON，已停止以免拼出缺字回复。"
                        )
                        return
                    if not isinstance(chunk_data, builtins.dict):
                        continue
                    if chunk_data.get("error"):
                        yield _LLMStreamError(_format_api_error_payload(chunk_data.get("error")))
                        return

                    _usage_snapshot(chunk_data.get("usage"))
                    choices = chunk_data.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0] if isinstance(choices[0], builtins.dict) else {}
                    delta = choice.get("delta") or {}
                    piece = delta.get("content")
                    if piece:
                        piece = str(piece)
                        if not saw_content:
                            if not piece.strip():
                                pending_ws += piece
                                continue
                            saw_content = True
                            if pending_ws:
                                piece = pending_ws + piece
                                pending_ws = ""
                        yield piece
                    if choice.get("finish_reason"):
                        saw_terminator = True

                if _is_stale() or getattr(store, "cancel_generation", False):
                    return
                if time.monotonic() > deadline:
                    yield _LLMStreamError(
                        "[错误] 等待 API 回复超过总时限（%d 秒），已中止本次生成。" % timeout_seconds
                    )
                    return
                if not saw_terminator:
                    if saw_content:
                        yield _LLMStreamError(
                            "[错误] 流提前结束：没有收到 [DONE] 或 finish_reason，已保留收到的片段。"
                        )
                    else:
                            yield _LLMRetryableStreamError(
                                "[错误] API 返回了空回复（流提前结束）。请检查网关兼容性后重试。"
                            )
                    return
                if not saw_content:
                    yield _LLMRetryableStreamError("[错误] API 返回了空回复（只有空白或没有正文）。请检查网关兼容性后重试。")
                    return

        except TimeoutError as e:
            if _is_stale() or getattr(store, "cancel_generation", False):
                return
            yield _LLMStreamError("[错误] %s" % e)

        except urllib.error.HTTPError as e:
            error_body = ""
            try:
                error_body = e.read(4096).decode("utf-8", "replace")
            except Exception:
                pass
            yield _LLMStreamError(
                "[错误] API 请求失败 (HTTP %s): %s"
                % (e.code, error_body[:200] if error_body else e.reason)
            )

        except urllib.error.URLError as e:
            if _is_stale() or getattr(store, "cancel_generation", False):
                return
            yield _LLMStreamError("[错误] 无法连接到 API 服务器: %s" % (e.reason,))

        except Exception as e:
            if _is_stale() or getattr(store, "cancel_generation", False):
                return
            yield _LLMStreamError("[错误] 调用流式 API 异常: %s" % str(e))

        finally:
            if _ACTIVE_STREAM.get("token") == token:
                _ACTIVE_STREAM["resp"] = None
                _ACTIVE_STREAM["token"] = None
