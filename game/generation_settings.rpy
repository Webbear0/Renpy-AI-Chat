## ============================================================================
## generation_settings.rpy — 生成参数面板与参数预设
## ============================================================================
## 生成参数保存在 persistent 中，下一次 API 请求立即生效。
## 参数预设保存在用户数据目录 presets/parameter_presets.json 中。
## 软件不内置任何参数预设；预设只能由玩家自己保存。
## ============================================================================

default persistent.api_temperature = 0.8
default persistent.api_top_p = 0.95
default persistent.api_max_tokens = 4096
default persistent.api_history_limit = 20
default persistent.api_timeout = 60
default persistent.api_frequency_penalty = 0.0
default persistent.api_presence_penalty = 0.0
default persistent.api_seed = -1
default persistent.api_stop = ""
default persistent.api_context_budget = 8192


init python:
    import builtins
    import hashlib
    import json
    import os
    import random
    import uuid

    GEN_PARAM_SPECS = {
        # 字段: (步长, 最小值, 最大值, 默认值)
        "temperature": (0.10, 0.00, 2.00, 0.8),
        "top_p": (0.05, 0.05, 1.00, 0.95),
        "max_tokens": (256, 256, 8192, 4096),
        "history_limit": (2, 4, 40, 20),
        "timeout": (5, 15, 120, 60),
        "frequency_penalty": (0.10, -2.00, 2.00, 0.0),
        "presence_penalty": (0.10, -2.00, 2.00, 0.0),
        "context_budget": (1024, 1024, 131072, 8192),
    }

    GEN_SEED_MAX = 2147483647
    GEN_MIN_PROMPT_BUDGET = 256

    def _gen_float(value, lo, hi, default):
        try:
            v = float(value)
        except Exception:
            v = default
        return max(lo, min(hi, v))

    def _gen_int(value, lo, hi, default):
        try:
            v = int(round(float(value)))
        except Exception:
            v = default
        return max(lo, min(hi, v))

    def _gen_budget_pair(context_budget, max_tokens):
        """保证 context_budget - max_tokens 至少留 256，绝不靠抬高预算绕过上限。"""
        ctx = _gen_int(context_budget, 1024, 131072, 8192)
        allowed = max(256, ctx - GEN_MIN_PROMPT_BUDGET)
        mt = min(_gen_int(max_tokens, 256, 8192, 4096), allowed)
        return ctx, mt

    def _enforce_generation_budget():
        """把互相矛盾的持久化参数夹回合法组合（用于按钮调整/应用预设后）。"""
        try:
            ctx, mt = _gen_budget_pair(
                getattr(persistent, "api_context_budget", 8192),
                getattr(persistent, "api_max_tokens", 4096),
            )
            persistent.api_context_budget = ctx
            persistent.api_max_tokens = mt
        except Exception:
            pass

    def get_generation_params():
        """读取并夹紧当前生成参数，返回统一格式的字典。"""
        temp = _gen_float(getattr(persistent, "api_temperature", 0.8), 0.0, 2.0, 0.8)
        top_p = _gen_float(getattr(persistent, "api_top_p", 0.95), 0.05, 1.0, 0.95)
        max_tokens = _gen_int(getattr(persistent, "api_max_tokens", 4096), 256, 8192, 4096)
        history_limit = _gen_int(getattr(persistent, "api_history_limit", 20), 4, 40, 20)
        timeout = _gen_int(getattr(persistent, "api_timeout", 60), 15, 120, 60)
        freq = _gen_float(getattr(persistent, "api_frequency_penalty", 0.0), -2.0, 2.0, 0.0)
        pres = _gen_float(getattr(persistent, "api_presence_penalty", 0.0), -2.0, 2.0, 0.0)
        context_budget = _gen_int(getattr(persistent, "api_context_budget", 8192), 1024, 131072, 8192)
        max_tokens = min(max_tokens, max(256, context_budget - GEN_MIN_PROMPT_BUDGET))
        seed = _gen_int(getattr(persistent, "api_seed", -1), -1, GEN_SEED_MAX, -1)
        stop = str(getattr(persistent, "api_stop", "") or "")
        return {
            "temperature": round(temp, 2),
            "top_p": round(top_p, 2),
            "max_tokens": max_tokens,
            "history_limit": history_limit,
            "timeout": timeout,
            "frequency_penalty": round(freq, 2),
            "presence_penalty": round(pres, 2),
            "context_budget": context_budget,
            "seed": seed,
            "stop": stop,
        }

    def get_history_limit():
        return get_generation_params()["history_limit"]

    def adjust_generation_param(name, delta):
        """界面按钮动作：按步长增减一个生成参数。"""
        if name not in GEN_PARAM_SPECS:
            return
        step, lo, hi, default = GEN_PARAM_SPECS[name]
        params = get_generation_params()
        current = params[name]

        if name in ("temperature", "top_p", "frequency_penalty", "presence_penalty"):
            value = current + step * delta
            value = _gen_float(value, lo, hi, default)
            setattr(persistent, "api_" + name, round(value, 2))
        else:
            value = int(round(current + step * delta))
            value = max(lo, min(hi, int(value)))
            setattr(persistent, "api_" + name, value)

        if name in ("max_tokens", "context_budget"):
            _enforce_generation_budget()
        renpy.restart_interaction()

    def reset_generation_params():
        """界面按钮动作：恢复默认生成参数。"""
        for name, (step, lo, hi, default) in GEN_PARAM_SPECS.items():
            setattr(persistent, "api_" + name, default)
        persistent.api_seed = -1
        persistent.api_stop = ""
        renpy.notify("生成参数已恢复默认")
        renpy.restart_interaction()

    def randomize_generation_seed():
        """界面动作：随机生成一个新的 seed（0 ~ 2^31-1）。"""
        persistent.api_seed = random.randint(0, GEN_SEED_MAX)
        renpy.notify("已生成新种子：%d" % persistent.api_seed)
        renpy.restart_interaction()

    def clear_generation_seed():
        """界面动作：把 seed 设回「随机」（-1，不随请求发送）。"""
        persistent.api_seed = -1
        renpy.notify("seed 已设为随机")
        renpy.restart_interaction()

    def parse_stop_strings(stop_text):
        """把多行停止词文本解析为列表：每行一个，去空去重，最多 4 个。"""
        out = []
        text = str(stop_text or "").replace("\r\n", "\n").replace("\r", "\n")
        for line in text.split("\n"):
            s = line.strip()
            if s and s not in out:
                out.append(s)
            if len(out) >= 4:
                break
        return out

    def save_stop_strings(stop_text):
        """界面动作：保存停止词文本（每行一个，最多 4 个生效）。"""
        persistent.api_stop = str(stop_text or "")[:500]
        renpy.notify("停止词已保存（生效 %d 个）" % len(parse_stop_strings(persistent.api_stop)))
        renpy.restart_interaction()

    def summarize_generation_params(params=None):
        p = params or get_generation_params()
        stops = parse_stop_strings(p.get("stop", ""))
        try:
            seed_val = int(p.get("seed", -1))
        except Exception:
            seed_val = -1
        seed_txt = "随机" if seed_val < 0 else str(seed_val)
        return ("temperature %.2f / top_p %.2f / 最大回复 %d / 历史窗口 %d 条 / 超时 %d 秒 / "
                "上下文预算 %d / 频率惩罚 %.2f / 存在惩罚 %.2f / seed %s / 停止词 %d 个") % (
            p["temperature"], p["top_p"], p["max_tokens"], p["history_limit"], p["timeout"],
            p.get("context_budget", 8192), p.get("frequency_penalty", 0.0), p.get("presence_penalty", 0.0),
            seed_txt, len(stops))

    # ------------------------------------------------------------------------
    # 参数预设（用户自建；不内置任何预设）
    # ------------------------------------------------------------------------

    def get_parameter_presets_path():
        dirpath = os.path.join(config.savedir, "presets")
        os.makedirs(dirpath, exist_ok=True)
        return os.path.join(dirpath, "parameter_presets.json")

    def _load_parameter_presets_raw():
        path = get_parameter_presets_path()
        if not os.path.isfile(path):
            return []
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if not isinstance(data, builtins.list):
                return []
        except Exception:
            return []

        presets = []
        for idx, item in enumerate(data):
            if not isinstance(item, builtins.dict):
                continue
            name = str(item.get("name") or "").strip()
            params = item.get("params") or {}
            if not name or not isinstance(params, builtins.dict):
                continue
            context_budget = _gen_int(params.get("context_budget", 8192), 1024, 131072, 8192)
            max_tokens = _gen_int(params.get("max_tokens", 4096), 256, 8192, 4096)
            max_tokens = min(max_tokens, max(256, context_budget - GEN_MIN_PROMPT_BUDGET))
            normalized = {
                "temperature": round(_gen_float(params.get("temperature", 0.8), 0.0, 2.0, 0.8), 2),
                "top_p": round(_gen_float(params.get("top_p", 0.95), 0.05, 1.0, 0.95), 2),
                "max_tokens": max_tokens,
                "history_limit": _gen_int(params.get("history_limit", 20), 4, 40, 20),
                "timeout": _gen_int(params.get("timeout", 60), 15, 120, 60),
                "frequency_penalty": round(_gen_float(params.get("frequency_penalty", 0.0), -2.0, 2.0, 0.0), 2),
                "presence_penalty": round(_gen_float(params.get("presence_penalty", 0.0), -2.0, 2.0, 0.0), 2),
                "context_budget": context_budget,
                "seed": _gen_int(params.get("seed", -1), -1, GEN_SEED_MAX, -1),
                "stop": str(params.get("stop", "") or "")[:500],
            }
            preset_id = str(item.get("id") or "").strip()
            if not preset_id:
                ## 缺 id 的旧/手写预设要能稳定地“应用/删除”：用名称+位置生成
                ## 确定性 id，而不是每次读取都换一个随机值。
                preset_id = "preset_" + hashlib.md5((name + "|" + str(idx)).encode("utf-8")).hexdigest()[:10]
            presets.append({
                "id": preset_id,
                "name": name[:40],
                "params": normalized,
            })
        return presets

    def _write_parameter_presets(presets):
        path = get_parameter_presets_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(presets, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    def get_parameter_presets():
        return _load_parameter_presets_raw()

    def save_parameter_preset(name):
        """界面动作：把当前生成参数保存为预设；同名则更新。"""
        presets = _load_parameter_presets_raw()
        title = (name or "").strip()[:40]
        if not title:
            index = 1
            existing = set(p["name"] for p in presets)
            while ("参数预设 %d" % index) in existing:
                index += 1
            title = "参数预设 %d" % index

        params = get_generation_params()
        updated = False
        for preset in presets:
            if preset["name"] == title:
                preset["params"] = params
                updated = True
                break
        if not updated:
            presets.append({"id": uuid.uuid4().hex[:10], "name": title, "params": params})

        try:
            _write_parameter_presets(presets)
        except Exception as e:
            renpy.notify("保存预设失败：" + str(e))
            return

        renpy.notify("已保存参数预设：%s" % title)
        renpy.restart_interaction()

    def apply_parameter_preset(preset_id):
        """界面动作：应用一套参数预设。"""
        for preset in _load_parameter_presets_raw():
            if preset["id"] == preset_id:
                p = preset["params"]
                persistent.api_temperature = p["temperature"]
                persistent.api_top_p = p["top_p"]
                persistent.api_max_tokens = p["max_tokens"]
                persistent.api_history_limit = p["history_limit"]
                persistent.api_timeout = p["timeout"]
                persistent.api_frequency_penalty = p.get("frequency_penalty", 0.0)
                persistent.api_presence_penalty = p.get("presence_penalty", 0.0)
                persistent.api_context_budget = p.get("context_budget", 8192)
                persistent.api_seed = p.get("seed", -1)
                persistent.api_stop = p.get("stop", "")
                _enforce_generation_budget()
                renpy.notify("已应用参数预设：%s" % preset["name"])
                renpy.restart_interaction()
                return
        renpy.notify("找不到该参数预设")

    def delete_parameter_preset(preset_id):
        presets = _load_parameter_presets_raw()
        remaining = [p for p in presets if p["id"] != preset_id]
        if len(remaining) == len(presets):
            renpy.notify("找不到该参数预设")
            return
        try:
            _write_parameter_presets(remaining)
        except Exception as e:
            renpy.notify("删除预设失败：" + str(e))
            return
        renpy.notify("已删除参数预设")
        renpy.restart_interaction()


## ---------------------------------------------------------------------------
## 生成参数面板
## ---------------------------------------------------------------------------

screen gp_param_row(title, desc, name, value_text):
    frame:
        background "#242424"
        xfill True
        ysize 54
        xpadding 14
        ypadding 4
        hbox:
            xfill True
            yalign 0.5
            vbox:
                xsize 600
                yalign 0.5
                text title color "#ffffff" size 18 bold True
                text desc color "#aaaaaa" size 12
            textbutton "-":
                text_size 24
                text_color "#bdbdbd"
                text_hover_color "#ffffff"
                action Function(adjust_generation_param, name, -1)
            text value_text color "#ffffff" size 19 xminimum 104 text_align 0.5 yalign 0.5
            textbutton "+":
                text_size 24
                text_color "#bdbdbd"
                text_hover_color "#ffffff"
                action Function(adjust_generation_param, name, 1)


screen generation_params_panel():
    modal True
    zorder 195

    add "#161616"

    $ gp = get_generation_params()
    $ seed_now = int(gp["seed"])
    $ seed_text = "随机" if seed_now < 0 else str(seed_now)
    default stop_text = (getattr(persistent, "api_stop", "") or "")
    default stop_value = ScreenVariableInputValue("stop_text")

    ## 打开时把键盘焦点切到停止词输入框，避免按键落到背后的输入框。
    on "show" action stop_value.Enable()

    frame:
        xalign 0.5
        yalign 0.5
        xsize 1020
        background "#1e1e1e"
        xpadding 32
        ypadding 18

        vbox:
            spacing 5
            xfill True

            text "生成参数" color "#4caf50" size 32 bold True
            text "修改后下一次 API 请求立即生效，并自动保存。预设可在「提示词库 / 预设」中保存与切换。" color "#aaaaaa" size 14

            use gp_param_row("温度 temperature", "范围 0.00 - 2.00；越高越发散，越低越稳定", "temperature", "%.2f" % gp["temperature"])
            use gp_param_row("核采样 top_p", "范围 0.05 - 1.00；与温度一起控制多样性", "top_p", "%.2f" % gp["top_p"])
            use gp_param_row("最大回复 max_tokens", "范围 256 - 8192；会限制为不超过上下文预算 - 256", "max_tokens", str(gp["max_tokens"]))
            use gp_param_row("上下文预算 context_budget", "范围 1024 - 131072；提示词预算 = 预算 - max_tokens，超出时从最旧历史开始裁并在发送前校验", "context_budget", str(gp["context_budget"]))
            use gp_param_row("历史窗口 history_limit", "范围 4 - 40 条；最多发送最近 N 条消息（与 token 预算同时生效）", "history_limit", str(gp["history_limit"]))
            use gp_param_row("网络超时 timeout", "范围 15 - 120 秒；等待 API 响应的最长时间", "timeout", str(gp["timeout"]))
            use gp_param_row("频率惩罚 frequency_penalty", "范围 -2.00 - 2.00；正值降低逐词重复", "frequency_penalty", "%.2f" % gp["frequency_penalty"])
            use gp_param_row("存在惩罚 presence_penalty", "范围 -2.00 - 2.00；正值鼓励引入新话题", "presence_penalty", "%.2f" % gp["presence_penalty"])

            ## seed 行
            frame:
                background "#242424"
                xfill True
                ysize 54
                xpadding 14
                ypadding 4
                hbox:
                    spacing 12
                    xfill True
                    yalign 0.5
                    vbox:
                        xsize 600
                        yalign 0.5
                        text "随机种子 seed" color "#ffffff" size 18 bold True
                        text "固定 seed 可复现回复；随机时不发送该参数" color "#aaaaaa" size 12
                    text seed_text color "#ffffff" size 19 xminimum 130 text_align 0.5 yalign 0.5
                    textbutton "随机":
                        text_size 18
                        text_color ("#4caf50" if seed_now < 0 else "#bdbdbd")
                        text_hover_color "#ffffff"
                        yalign 0.5
                        action Function(clear_generation_seed)
                    textbutton "换一个种子":
                        text_size 18
                        text_color "#bdbdbd"
                        text_hover_color "#ffffff"
                        yalign 0.5
                        action Function(randomize_generation_seed)

            ## 停止词
            text "停止词 stop：每行一个，最多 4 个；API 输出命中即停止生成（空则不发送该参数）" color "#bdbdbd" size 14
            frame:
                background "#2a2a2a"
                xfill True
                ysize 92
                xpadding 10
                ypadding 6
                hbox:
                    spacing 10
                    xfill True
                    viewport:
                        mousewheel True
                        draggable True
                        scrollbars "vertical"
                        xsize 850
                        ysize 78
                        vbox:
                            xsize 830
                            button:
                                style "st_input_focus_button"
                                xfill True
                                xpadding 0
                                ypadding 0
                                key_events True
                                action stop_value.Enable()
                                input:
                                    value stop_value
                                    xsize 830
                                    color "#ffffff"
                                    size 17
                                    multiline True
                                    copypaste True
                    textbutton "保存停止词":
                        yalign 0.5
                        text_size 18
                        text_color "#4caf50"
                        text_hover_color "#ffffff"
                        action Function(save_stop_strings, stop_text)

            hbox:
                spacing 36
                xalign 0.5
                textbutton "恢复默认":
                    text_size 21
                    text_color "#bdbdbd"
                    text_hover_color "#ffffff"
                    action [Function(reset_generation_params), SetScreenVariable("stop_text", "")]
                textbutton "完成":
                    text_size 23
                    text_color "#ffffff"
                    text_hover_color "#4caf50"
                    action Hide("generation_params_panel")
