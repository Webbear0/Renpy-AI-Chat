## ============================================================================
## png_card_io.rpy — PNG 角色卡元数据读写（纯 Python，无额外依赖）
## ============================================================================
## 读取 PNG tEXt / iTXt 块中的 chara / ccv3 字段（Base64 JSON）；
## 写入时把角色卡 JSON 以 Base64 存入 tEXt 的 chara 字段。
## ============================================================================

init python:
    import base64
    import builtins
    import json
    import struct
    import zlib

    PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
    PNG_CARD_KEYWORDS = ("ccv3", "chara")
    # 文本块体积上限：防止恶意 PNG 用 iTXt 压缩炸弹把内存耗尽（解压后最多 1 MB）
    PNG_TEXT_MAX_BYTES = 1024 * 1024
    PNG_TEXT_MAX_ENCODED = 1536 * 1024
    ## 防止一张 4MB 以内、但 IHDR 声称超大尺寸的 PNG 在显示头像时耗尽内存。
    PNG_MAX_PIXELS = 4096 * 4096

    def _png_parse_chunks(data):
        if not isinstance(data, (builtins.bytes, builtins.bytearray)) or not data.startswith(PNG_SIGNATURE):
            raise ValueError("不是有效的 PNG 文件")
        chunks = []
        pos = 8
        total = len(data)
        saw_iend = False
        while pos + 12 <= total:
            length = struct.unpack(">I", data[pos:pos + 4])[0]
            if length > total - pos - 12:
                raise ValueError("PNG 数据块长度异常")
            ctype = data[pos + 4:pos + 8]
            payload = data[pos + 8:pos + 8 + length]
            raw = data[pos:pos + 12 + length]
            expected_crc = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])[0]
            if (zlib.crc32(ctype + payload) & 0xffffffff) != expected_crc:
                raise ValueError("PNG 数据块校验失败（CRC 不匹配）")
            if not chunks and ctype != b"IHDR":
                raise ValueError("PNG 缺少 IHDR 头")
            if ctype == b"IHDR":
                if chunks or length != 13:
                    raise ValueError("PNG 的 IHDR 数据块无效")
                width, height = struct.unpack(">II", payload[:8])
                if width <= 0 or height <= 0 or width * height > PNG_MAX_PIXELS:
                    raise ValueError("PNG 尺寸无效或超过像素上限")
            chunks.append((ctype, payload, raw))
            pos += 12 + length
            if ctype == b"IEND":
                saw_iend = True
                break
        if not chunks or not saw_iend:
            raise ValueError("PNG 缺少数据块")
        return chunks

    def _png_text_chunk(keyword, text):
        data = keyword.encode("latin-1") + b"\x00" + text.encode("latin-1")
        return struct.pack(">I", len(data)) + b"tEXt" + data + struct.pack(">I", zlib.crc32(b"tEXt" + data) & 0xffffffff)

    def _png_text_from_itext(payload):
        try:
            keyword, _, rest = payload.partition(b"\x00")
            if len(rest) < 2:
                return None, None
            comp_flag = rest[0]
            rest = rest[2:]
            _lang, _, rest = rest.partition(b"\x00")
            _translated, _, text = rest.partition(b"\x00")
            if comp_flag == 1:
                # 有界解压：最多解出 PNG_TEXT_MAX_BYTES + 1 字节，超限或还有残余数据直接丢弃
                dobj = zlib.decompressobj()
                text = dobj.decompress(text, PNG_TEXT_MAX_BYTES + 1)
                if len(text) > PNG_TEXT_MAX_BYTES or dobj.unconsumed_tail:
                    return None, None
            elif len(text) > PNG_TEXT_MAX_BYTES:
                return None, None
            return keyword.decode("latin-1", "replace"), text.decode("utf-8", "replace")
        except Exception:
            return None, None

    def png_extract_embedded_card(data):
        """
        从 PNG 字节中读取嵌入的角色卡 JSON（ccv3 优先，其次 chara）。
        找不到或解析失败时抛出 ValueError。
        """
        chunks = _png_parse_chunks(data)
        found = {}
        for ctype, payload, _raw in chunks:
            if ctype == b"tEXt":
                keyword, sep, text = payload.partition(b"\x00")
                if not sep:
                    continue
                keyword = keyword.decode("latin-1", "replace").strip().lower()
                text_value = text.decode("latin-1", "replace").strip()
            elif ctype == b"iTXt":
                keyword, text_value = _png_text_from_itext(payload)
                if keyword is None:
                    continue
                keyword = keyword.strip().lower()
                text_value = (text_value or "").strip()
            else:
                continue
            if keyword not in PNG_CARD_KEYWORDS or not text_value:
                continue
            try:
                if len(text_value) > PNG_TEXT_MAX_ENCODED:
                    continue
                raw = base64.b64decode(text_value + "=" * (-len(text_value) % 4))
                if len(raw) > PNG_TEXT_MAX_BYTES:
                    continue
                obj = json.loads(raw.decode("utf-8-sig"))
            except Exception:
                continue
            if isinstance(obj, builtins.dict):
                found[keyword] = obj

        for keyword in PNG_CARD_KEYWORDS:
            if keyword in found:
                return found[keyword]
        raise ValueError("PNG 中没有可识别的角色卡数据（chara / ccv3）")

    def png_placeholder_bytes(width=256, height=256):
        """生成一张简单的占位卡面 PNG（深灰底 + 绿色横带）。"""
        bg = bytes((34, 40, 36))
        accent = bytes((76, 175, 80))
        rows = []
        for y in range(height):
            if height * 3 // 8 <= y < height * 5 // 8:
                row = bg * (width * 3 // 8) + accent * (width // 4) + bg * (width - (width * 3 // 8) - (width // 4))
            else:
                row = bg * width
            rows.append(b"\x00" + row)

        def _chunk(ctype, payload):
            return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xffffffff)

        ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        idat = zlib.compress(b"".join(rows), 9)
        return PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")

    def _png_text_chunk_keyword(ctype, payload):
        """返回 tEXt / iTXt / zTXt 文本块的 keyword（小写去空白）；其他类型返回空字符串。"""
        if ctype not in (b"tEXt", b"iTXt", b"zTXt"):
            return ""
        keyword = payload.partition(b"\x00")[0]
        return keyword.decode("latin-1", "replace").strip().lower()

    def png_embed_card_bytes(base_png_bytes, card_obj, keyword="chara"):
        """
        把 card_obj 以 Base64 JSON 写入 PNG 的 tEXt 块，返回新的 PNG 字节。
        base_png_bytes 为空或不是 PNG 时使用内置占位卡面。
        写入前会移除底图里原有的角色卡文本块（chara / ccv3，tEXt / iTXt / zTXt），
        避免导出后的 PNG 再导入时读到旧卡数据。
        """
        try:
            chunks = _png_parse_chunks(base_png_bytes)
        except Exception:
            chunks = _png_parse_chunks(png_placeholder_bytes())

        payload = base64.b64encode(json.dumps(card_obj, ensure_ascii=False).encode("utf-8")).decode("ascii")
        if len(payload) > PNG_TEXT_MAX_ENCODED:
            raise ValueError("角色卡数据过长，无法写入 PNG 文本块（超过 1.5 MB 编码上限）")
        chunk = _png_text_chunk(keyword, payload)

        out = [PNG_SIGNATURE]
        inserted = False
        for ctype, chunk_payload, raw in chunks:
            if _png_text_chunk_keyword(ctype, chunk_payload) in PNG_CARD_KEYWORDS:
                continue
            if ctype == b"IEND" and not inserted:
                out.append(chunk)
                inserted = True
            out.append(raw)
        if not inserted:
            out.append(chunk)
        return b"".join(out)
