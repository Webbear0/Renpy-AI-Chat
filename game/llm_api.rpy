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
    import urllib.request
    import json
    import ssl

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
        if text:
            setattr(persistent, field_name, text)

    def apply_system_prompt():
        """
        将设置中修改的 System Prompt 立即应用到当前游戏存档。
        更新 messages[0] 的内容。
        注意：主菜单也能打开「设置」，此时 default 变量尚未初始化，
        所以用 getattr 安全取值。
        """
        msgs = getattr(store, "messages", None)
        if msgs:
            sp = persistent.system_prompt or ""
            name = getattr(store, "player_name", "") or "冒险者"
            if sp.strip():
                content = sp.replace("{player_name}", name)
            else:
                content = "你是一个 AI 助手。玩家的名字是" + name + "。请根据玩家的输入进行对话。"
            msgs[0] = {"role": "system", "content": content}
            renpy.notify("System Prompt 已应用到当前游戏")
        else:
            renpy.notify("当前没有进行中的游戏")

    def run_llm_thread():
        """
        后台线程工作函数 — 调用 API 并更新游戏状态。
        定义在 init python 中以避免被存档序列化。
        由 script.rpy 中的 renpy.invoke_in_thread() 调用。
        """
        store.is_streaming = False
        first_chunk = True
        try:
            # 遍历 API 返回的流式生成器
            for chunk in call_llm_api_stream(store.messages):
                if first_chunk:
                    # 收到第一个字时，更新状态：隐藏构思动画、表示流式输出开始
                    store.is_streaming = True
                    # 先追加一个空的助手消息槽，后续把字拼进去
                    store.messages.append({"role": "assistant", "content": chunk})
                    first_chunk = False
                else:
                    # 正常叠加新字块
                    store.messages[-1]["content"] += chunk

                # 强制主线程刷新界面，让玩家看到字一个一个长出来的过程
                renpy.restart_interaction()

            if first_chunk:
                # 整条流没有收到任何正文分片（空响应、或思考耗尽 max_tokens 等）
                store.messages.append({
                    "role": "assistant",
                    "content": "（本轮没有收到 AI 回复，请重新发送一次。）",
                })
        except Exception as e:
            # 兜底：任何未预期异常都要变成可见提示，不能让 is_thinking 卡在 True
            store.messages.append({
                "role": "assistant",
                "content": "[错误] 生成回复时异常: " + str(e),
            })
        finally:
            # 无论成功、失败还是异常，都恢复闲置状态
            store.is_thinking = False
            store.is_streaming = False
            renpy.restart_interaction()

    def call_llm_api_stream(messages):
        """
        调用兼容 OpenAI 格式的流式 (Streaming) LLM API。
        这是一个包含 yield 的迭代器。

        参数:
            messages (list): 对话历史列表

        返回 (Yields):
            str: 每次从网络读取到的微小碎语（单个字或词组片段）。如果发生错误，生成错误字符串。
        """

        # ---- 检查 API Key 是否已配置 ----
        api_key = persistent.api_key or ""
        api_url = persistent.api_url or "https://api.deepseek.com/chat/completions"
        api_model = persistent.api_model or "deepseek-flash"

        if not api_key.strip():
            yield "[错误] API Key 未配置，请在「设置」菜单中填写你的 API Key。"
            return

        # 上下文截断：保留 system prompt + 最近 20 条对话
        # 本地 messages 列表不截断（历史记录仍可查看），仅在发送时裁剪
        MAX_CONTEXT_MESSAGES = 20
        # 只发送 API 需要的字段，去掉 _auto 等内部标记
        clean = [{"role": m["role"], "content": m["content"]} for m in messages]
        if len(clean) > MAX_CONTEXT_MESSAGES + 1:
            # 第一条是 system，剩下的取最后 N 条
            recent = clean[-(MAX_CONTEXT_MESSAGES):]
            # 裁剪后若首条是 assistant，丢掉它，保证 system 之后第一条是 user
            while recent and recent[0]["role"] == "assistant":
                recent.pop(0)
            api_messages = [clean[0]] + recent
        else:
            api_messages = clean

        request_body = {
            "model": api_model,
            "messages": api_messages,
            "temperature": 0.8,
            "max_tokens": 4096,
            "stream": True   # 开启流式 SSE 输出
        }

        # 将 Python 字典转为 JSON 字符串，再编码为 bytes
        data = json.dumps(request_body, ensure_ascii=False).encode("utf-8")

        # ---- 构建并发送 HTTP 请求 ----
        # Request 构造、请求头与 urlopen 全部放进 try：
        # 非法 API 地址（如缺少 https://）会抛 ValueError，放在 try 外会逃出生成器，
        # 使工作线程异常退出、is_thinking 永远为 True，界面卡死。
        try:
            req = urllib.request.Request(
                url=api_url,
                data=data,
                method="POST"
            )
            req.add_header("Content-Type", "application/json")
            req.add_header("Authorization", "Bearer " + api_key)

            # 保留证书校验，避免中间人攻击窃取 API Key（不再关闭 CERT 校验）
            ctx = ssl.create_default_context()

            # 阻塞发起请求，但 response 本身相当于一个可按行迭代的读取器
            with urllib.request.urlopen(req, timeout=60, context=ctx) as response:
                for line in response:
                    # 读取出来是 bytes，解码去重空行
                    line_str = line.decode("utf-8").strip()
                    
                    if not line_str:
                        continue
                        
                    # SSE 规定的标准数据头：data: 
                    if line_str.startswith("data: "):
                        json_str = line_str[6:]
                        
                        # [DONE] 标志流结束
                        if json_str == "[DONE]":
                            break
                            
                        try:
                            chunk_data = json.loads(json_str)
                            if "choices" in chunk_data and len(chunk_data["choices"]) > 0:
                                delta = chunk_data["choices"][0].get("delta", {})
                                if "content" in delta and delta["content"] is not None:
                                    # 利用 yield 将剥除好的片段抛回给上层的 run_llm_thread 处理
                                    yield delta["content"]
                        except Exception:
                            # 忽略偶发的 JSON 解析异常块（有时候流中断）
                            pass

        except urllib.error.HTTPError as e:
            error_body = ""
            try:
                error_body = e.read().decode("utf-8")
            except Exception:
                pass
            yield f"\n[错误] API 请求失败 (HTTP {e.code}): {error_body[:200] if error_body else e.reason}"

        except urllib.error.URLError as e:
            yield f"\n[错误] 无法连接到 API 服务器: {e.reason}"

        except Exception as e:
            yield f"\n[错误] 调用流式 API 异常: {str(e)}"
