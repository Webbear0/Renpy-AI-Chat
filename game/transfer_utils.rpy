## ============================================================================
## transfer_utils.rpy — 跨平台文件对话框与导出路径工具
## ============================================================================
## 提供跨平台的「打开 / 另存为」对话框与导出目录，供提示词导入、角色卡 PNG、
## 世界书与提示词组装器配置的导入导出使用。
## ============================================================================

init python:
    import os
    import platform
    import subprocess

    def get_export_dir():
        """默认导出目录（用户数据目录，可写）。"""
        dirpath = os.path.join(config.savedir, "exports")
        os.makedirs(dirpath, exist_ok=True)
        return dirpath

    def ensure_file_extension(path, ext):
        ext = (ext or "").lstrip(".")
        if not ext:
            return path
        base, current = os.path.splitext(path)
        if current.lower() == "." + ext.lower():
            return path
        return path + "." + ext

    def _win_file_dialog(save, initial_dir, title, filter_text, default_ext, default_name=""):
        """
        Windows 原生文件对话框（comdlg32）。
        save=True 使用 GetSaveFileNameW（另存为），False 使用 GetOpenFileNameW（打开）。
        filter_text 需包含双 NUL 结尾，例如：
          "PNG (*.png)\\0*.png\\0所有文件 (*.*)\\0*.*\\0\\0"
        取消时返回空字符串。
        """
        import ctypes
        from ctypes import wintypes

        class OPENFILENAMEW(ctypes.Structure):
            _fields_ = [
                ("lStructSize", wintypes.DWORD),
                ("hwndOwner", wintypes.HWND),
                ("hInstance", wintypes.HINSTANCE),
                ("lpstrFilter", ctypes.c_void_p),
                ("lpstrCustomFilter", ctypes.c_void_p),
                ("nMaxCustFilter", wintypes.DWORD),
                ("nFilterIndex", wintypes.DWORD),
                ("lpstrFile", ctypes.c_void_p),
                ("nMaxFile", wintypes.DWORD),
                ("lpstrFileTitle", ctypes.c_void_p),
                ("nMaxFileTitle", wintypes.DWORD),
                ("lpstrInitialDir", ctypes.c_void_p),
                ("lpstrTitle", ctypes.c_void_p),
                ("Flags", wintypes.DWORD),
                ("nFileOffset", wintypes.WORD),
                ("nFileExtension", wintypes.WORD),
                ("lpstrDefExt", ctypes.c_void_p),
                ("lCustData", wintypes.LPARAM),
                ("lpfnHook", ctypes.c_void_p),
                ("lpTemplateName", ctypes.c_void_p),
                ("pvReserved", ctypes.c_void_p),
                ("dwReserved", wintypes.DWORD),
                ("FlagsEx", wintypes.DWORD),
            ]

        file_buf = ctypes.create_unicode_buffer(32768)
        if default_name:
            file_buf.value = default_name
        filter_buf = ctypes.create_unicode_buffer(filter_text)
        title_buf = ctypes.create_unicode_buffer(title or ("另存为" if save else "选择文件"))
        initial_buf = ctypes.create_unicode_buffer(initial_dir or "")
        ext_buf = ctypes.create_unicode_buffer(default_ext or ("txt" if save else "md"))

        ofn = OPENFILENAMEW()
        ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
        ofn.lpstrFilter = ctypes.addressof(filter_buf)
        ofn.nFilterIndex = 1
        ofn.lpstrFile = ctypes.addressof(file_buf)
        ofn.nMaxFile = 32768
        ofn.lpstrInitialDir = ctypes.addressof(initial_buf) if initial_dir else None
        ofn.lpstrTitle = ctypes.addressof(title_buf)
        ofn.lpstrDefExt = ctypes.addressof(ext_buf)
        # OFN_EXPLORER | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_HIDEREADONLY
        flags = 0x00080000 | 0x00000800 | 0x00000008 | 0x00000004
        if save:
            flags |= 0x00000002   # OFN_OVERWRITEPROMPT
            api_name = "GetSaveFileNameW"
        else:
            flags |= 0x00001000   # OFN_FILEMUSTEXIST
            api_name = "GetOpenFileNameW"
        ofn.Flags = flags

        comdlg32 = ctypes.WinDLL("comdlg32", use_last_error=True)
        dialog = getattr(comdlg32, api_name)
        dialog.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
        dialog.restype = wintypes.BOOL

        if dialog(ctypes.byref(ofn)):
            return file_buf.value
        return ""

    def _osa_quote(text):
        return (text or "").replace("\\", "\\\\").replace('"', '\\"')

    def choose_file(initial_dir, title, filter_text, default_ext, mac_types, linux_filter):
        """
        跨平台「打开」文件对话框；取消或失败返回空字符串。
        Windows 使用原生对话框；macOS 使用 osascript；Linux 使用 zenity。
        """
        system = platform.system()

        if system == "Windows":
            try:
                return _win_file_dialog(False, initial_dir, title, filter_text, default_ext)
            except Exception as e:
                renpy.notify("打开文件选择框失败：" + str(e))
                return ""

        elif system == "Darwin":
            try:
                script = 'POSIX path of (choose file with prompt "%s" of type %s)' % (
                    _osa_quote(title), mac_types)
                cp = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=300)
                return cp.stdout.strip() if cp.returncode == 0 else ""
            except Exception:
                return ""

        else:
            try:
                cp = subprocess.run(
                    ["zenity", "--file-selection", "--title=" + title,
                     "--filename=" + initial_dir + os.sep,
                     "--file-filter=" + linux_filter],
                    capture_output=True, text=True, timeout=300,
                )
                if cp.returncode == 0:
                    return cp.stdout.strip()
            except Exception:
                pass
            renpy.notify("未找到可用的文件选择框，请直接用「编辑」粘贴内容")
            return ""

    def choose_save_file(default_name, title, filter_text, default_ext="txt", initial_dir=None):
        """
        跨平台「另存为」对话框。取消或不可用时返回空字符串。
        filter_text 为 Windows 过滤器（双 NUL 结尾），例如：
          "PNG 角色卡 (*.png)\\0*.png\\0所有文件 (*.*)\\0*.*\\0\\0"
        """
        if initial_dir is None:
            initial_dir = get_export_dir()
        system = platform.system()

        if system == "Windows":
            try:
                path = _win_file_dialog(True, initial_dir, title, filter_text, default_ext, default_name)
            except Exception as e:
                renpy.notify("打开保存对话框失败：" + str(e))
                return ""
            if not path:
                return ""
            return ensure_file_extension(path, default_ext)

        elif system == "Darwin":
            try:
                script = 'POSIX path of (choose file name with prompt "%s" default name "%s")' % (
                    _osa_quote(title), _osa_quote(default_name))
                cp = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=300)
                if cp.returncode != 0:
                    return ""
                path = cp.stdout.strip()
                if not path:
                    return ""
                return ensure_file_extension(path, default_ext)
            except Exception:
                return ""

        else:
            try:
                target = os.path.join(initial_dir, default_name or ("export." + default_ext))
                cp = subprocess.run(
                    ["zenity", "--file-selection", "--save", "--confirm-overwrite",
                     "--title=" + (title or "另存为"), "--filename=" + target],
                    capture_output=True, text=True, timeout=300,
                )
                if cp.returncode == 0:
                    path = cp.stdout.strip()
                    if path:
                        return ensure_file_extension(path, default_ext)
            except Exception:
                pass
            renpy.notify("未找到可用的保存对话框，可将导出文件直接保存到用户数据目录 exports/")
            return ""
