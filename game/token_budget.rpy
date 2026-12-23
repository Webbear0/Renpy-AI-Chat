## ============================================================================
## token_budget.rpy — token 计数与上下文预算（真实 token 预算）
## ============================================================================
## 提供的函数：
##   - estimate_tokens(text)              本地估算（CJK 约 0.7 token/字，其余约 4 字符/token）
##   - count_tokens(text)                 优先使用运行环境自带的 tiktoken（若存在），否则本地估算
##   - message_tokens(msg)                单条消息成本（正文 + 约 4 token 的角色/格式开销）
##   - get_context_budget()               上下文总预算（提示词 + 回复，tokens）
##   - get_prompt_token_budget()          提示词可用预算 = 上下文总预算 - max_tokens
##   - fit_history_to_budget(rest, budget) 从最旧的历史开始丢弃，直到不超过预算（严格遵守预算）
##
## 另外：流式请求会带 stream_options.include_usage，由 API 返回真实 usage，
## 由 llm_api.rpy 记录并在聊天顶栏「上次实际 …」显示。
## ============================================================================

init python:
    import builtins

    # 本地估算权重：DeepSeek / 常见 BPE 中文约 1 token ≈ 1.4~1.6 个汉字
    TOKEN_CJK_WEIGHT = 0.7
    # 每条消息的角色标记、分隔符等格式开销（经验值）
    MESSAGE_TOKEN_OVERHEAD = 4

    _TIKTOKEN_CACHE = {"tried": False, "enc": None}
    # token 计数缓存：流式输出时界面每帧都会重新估算上下文用量，未变化的文本直接命中缓存
    _TOKEN_CACHE = {}
    _TOKEN_CACHE_MAX = 512

    def _get_tiktoken_encoder():
        """尝试加载 tiktoken（cl100k_base）。环境里没有或加载失败时返回 None。"""
        if not _TIKTOKEN_CACHE["tried"]:
            _TIKTOKEN_CACHE["tried"] = True
            try:
                import tiktoken
                _TIKTOKEN_CACHE["enc"] = tiktoken.get_encoding("cl100k_base")
            except Exception:
                _TIKTOKEN_CACHE["enc"] = None
        return _TIKTOKEN_CACHE["enc"]

    def estimate_tokens(text):
        """本地估算 token：中日韩约 0.7 token/字，其余约 4 字符/token。

        没有随附对应模型的 tokenizer；对韩文、假名、emoji 等容易被 BPE 拆成
        更多 token 的字符给更保守的权重，避免明显低估预算。数字仍只是估算。
        """
        cjk = 0
        other = 0
        wide = 0
        for ch in (text or ""):
            o = ord(ch)
            if o >= 0x10000:
                wide += 1
            elif ((0x2E80 <= o <= 0x9FFF) or (0xAC00 <= o <= 0xD7AF)
                  or (0xF900 <= o <= 0xFAFF) or (0xFF00 <= o <= 0xFFEF)
                  or (0x3000 <= o <= 0x30FF)):
                cjk += 1
            else:
                other += 1
        return int(cjk * TOKEN_CJK_WEIGHT + other / 4.0 + wide * 1.5 + 0.5)

    def count_tokens(text):
        """尽量准确地统计文本 token：环境里有 tiktoken 用 tiktoken，否则本地估算。"""
        s = text or ""
        if not s:
            return 0
        cached = _TOKEN_CACHE.get(s)
        if cached is not None:
            return cached
        n = None
        enc = _get_tiktoken_encoder()
        if enc is not None:
            try:
                n = len(enc.encode(s, disallowed_special=()))
            except Exception:
                n = None
        if n is None:
            n = estimate_tokens(s)
        ## 流式输出时每个前缀都是一条新字符串；只缓存短文本，避免把整段长回复
        ## 的历史前缀全部留在内存里（512 条不断增长的长消息会迅速放大内存）。
        if len(s) <= 8000:
            if len(_TOKEN_CACHE) >= _TOKEN_CACHE_MAX:
                _TOKEN_CACHE.clear()
            _TOKEN_CACHE[s] = n
        return n

    def message_tokens(msg):
        """单条消息的 token 成本（正文 + 角色/格式开销）。"""
        if not hasattr(msg, "get"):
            return 0
        return count_tokens(msg.get("content") or "") + MESSAGE_TOKEN_OVERHEAD

    def get_context_budget():
        """上下文总预算（提示词 + 回复），来自生成参数 context_budget。"""
        return get_generation_params()["context_budget"]

    def get_prompt_token_budget():
        """提示词可用预算：上下文总预算减去为回复预留的 max_tokens。

        get_generation_params() 会先交叉约束 max_tokens（至少给提示词留 256），
        因此这里不再用 max(256, ...) 强行抬高到会破坏总预算的值。
        """
        gen = get_generation_params()
        return max(0, int(gen["context_budget"]) - int(gen["max_tokens"]))

    def fit_history_to_budget(rest, budget_tokens):
        """
        按 token 预算裁剪历史：从最新的消息往前保留，直到放不下为止。
        预算连一条消息也放不下时返回空列表；调用方应据此提示预算不足，
        而不是继续把超预算的请求发给 API。返回 (kept, dropped_count)。
        """
        items = list(rest or [])
        if not items:
            return [], 0
        try:
            budget = int(budget_tokens)
        except Exception:
            budget = 0
        used = 0
        keep = []
        for m in reversed(items):
            cost = message_tokens(m)
            if used + cost > budget:
                break
            keep.append(m)
            used += cost
        keep.reverse()
        return keep, len(items) - len(keep)
