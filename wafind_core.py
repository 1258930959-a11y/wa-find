#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
蛙找 WaFind 核心引擎：本地语义找文件
- 全本地运行，不联网，不需要 API Key
- 中文分词：jieba 可用时用 jieba，否则字符 n-gram（开箱即跑，零依赖）
- 排序：BM25，字段加权（文件名 > 元信息 > 路径/内容）
- 自然语言意图：类型词（图片/文档/表格/代码/音乐/视频）+ 时间词（今天/上周/上个月…）
- 索引缓存：sqlite 增量索引，重复打开不全量重扫
"""
import hashlib
import json
import math
import os
import re
import sqlite3
import shutil
import struct
import subprocess
import threading
import time
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------- 文件类型
TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".log", ".json", ".csv", ".tsv", ".ini",
    ".cfg", ".conf", ".yaml", ".yml", ".toml", ".xml", ".html", ".htm",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp", ".h",
    ".cs", ".go", ".rs", ".php", ".rb", ".sh", ".bat", ".ps1", ".css",
    ".sql", ".vue", ".srt", ".ass",
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".tif"}
DOC_EXTS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt",
            ".txt", ".md", ".rtf", ".odt"}
SHEET_EXTS = {".xlsx", ".xls", ".csv", ".tsv"}
CODE_EXTS = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp",
             ".h", ".cs", ".go", ".rs", ".php", ".rb", ".sh", ".bat",
             ".ps1", ".css", ".html", ".vue", ".sql"}
AUDIO_EXTS = {".mp3", ".flac", ".wav", ".m4a", ".ogg", ".aac"}
VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv"}

CATEGORY_OF_EXT = {}
for _cat, _exts in [("image", IMAGE_EXTS), ("sheet", SHEET_EXTS),
                    ("code", CODE_EXTS), ("audio", AUDIO_EXTS),
                    ("video", VIDEO_EXTS), ("doc", DOC_EXTS)]:
    for _e in _exts:
        CATEGORY_OF_EXT.setdefault(_e, _cat)

SKIP_DIRS = {".git", ".svn", "node_modules", "__pycache__", ".idea",
             ".vscode", "$recycle.bin", "system volume information",
             "appdata", ".cache", "venv", ".venv"}
# 无论用户怎么改忽略规则都跳过的系统目录（防误扫回收站/AppData）
ALWAYS_SKIP_DIRS = {"$recycle.bin", "system volume information", "appdata"}


def parse_ignore_dirs(text):
    """忽略文件夹名文本 -> 小写集合。逗号/分号/空格分隔，如 'node_modules,.git'。"""
    if isinstance(text, (list, tuple, set)):
        parts = list(text)
    else:
        parts = re.split(r"[,;，；\s]+", str(text or ""))
    return {p.strip().lower() for p in parts if p and p.strip()}


def parse_ignore_exts(text):
    """忽略扩展名文本 -> 小写集合（带点）。如 '.tmp,.log'，写 'tmp' 也行。"""
    if isinstance(text, (list, tuple, set)):
        parts = list(text)
    else:
        parts = re.split(r"[,;，；\s]+", str(text or ""))
    out = set()
    for p in parts:
        p = p.strip().lower()
        if p:
            out.add(p if p.startswith(".") else "." + p)
    return out
MAX_TEXT_BYTES = 256 * 1024      # 单文件最多读 256KB 文本
MAX_CONTENT_CHARS = 20000        # 索引里存的内容上限

# ---------------------------------------------------------------- 分词
try:
    import jieba  # type: ignore
    jieba.setLogLevel(60)
    _HAS_JIEBA = True
except Exception:
    _HAS_JIEBA = False

_CJK = re.compile(r"[一-鿿]+")
_WORD = re.compile(r"[a-zA-Z0-9]+")
STOPWORDS = {"的", "了", "是", "在", "和", "与", "或", "一个", "这个",
             "那个", "我", "你", "他", "她", "它", "有", "把", "被",
             "找", "找找", "帮我", "请", "一下", "关于", "讲", "说"}


def tokenize(text):
    """中文：jieba 或字符 bigram+unigram；英文/数字：小写词。"""
    if not text:
        return []
    text = text.lower()
    tokens = []
    if _HAS_JIEBA:
        for tok in jieba.cut(text):
            tok = tok.strip()
            if tok and (len(tok) > 1 or _CJK.match(tok) or _WORD.match(tok)):
                tokens.append(tok)
        # bigram 兜底，提高召回
        for run in _CJK.findall(text):
            tokens += [run[i:i + 2] for i in range(len(run) - 1)]
    else:
        for run in _CJK.findall(text):
            if len(run) == 1:
                tokens.append(run)
            else:
                tokens += [run[i:i + 2] for i in range(len(run) - 1)]
                tokens += list(run)  # unigram 兜底
        tokens += _WORD.findall(text)
    return [t for t in tokens if t not in STOPWORDS]


# ---------------------------------------------------------------- 内容提取
def _read_text_file(path):
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_TEXT_BYTES)
    except OSError:
        return ""
    for enc in ("utf-8", "gbk", "utf-16", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return ""


def _extract_docx(path):
    """docx 是 zip+xml，标准库就能抽正文。"""
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml")
        root = ET.fromstring(xml)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        return " ".join(t.text or "" for t in root.iter(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"))
    except Exception:
        return ""


def _extract_xlsx(path):
    """xlsx 抽 sharedStrings 里的文本。"""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "xl/sharedStrings.xml" not in names:
                return ""
            xml = z.read("xl/sharedStrings.xml")
        root = ET.fromstring(xml)
        return " ".join(t.text or "" for t in root.iter()
                        if t.tag.endswith("}t"))
    except Exception:
        return ""


def _extract_pdf(path):
    """pdf 优先用 pypdf/PyPDF2（可选依赖），没有就跳过并在 meta 里记录。"""
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(path)
            parts = []
            for page in reader.pages[:30]:
                try:
                    parts.append(page.extract_text() or "")
                except Exception:
                    pass
            return " ".join(parts), ""
        except ImportError:
            continue
        except Exception as e:
            return "", f"pdf 提取失败: {e}"
    return "", "pdf 未提取（未安装 pypdf，可 pip install pypdf 增强）"


def _image_size(path, ext):
    """图片尺寸：PIL 可用时用 PIL，否则解析 PNG/JPEG/GIF 文件头。"""
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as im:
            return im.size
    except Exception:
        pass
    try:
        with open(path, "rb") as f:
            head = f.read(64 * 1024)
        if ext == ".png" and head[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", head[16:24])
            return w, h
        if ext == ".gif" and head[:6] in (b"GIF87a", b"GIF89a"):
            w, h = struct.unpack("<HH", head[6:10])
            return w, h
        if ext in (".jpg", ".jpeg"):
            i = 2
            while i < len(head) - 9:
                if head[i] != 0xFF:
                    i += 1
                    continue
                marker = head[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    h, w = struct.unpack(">HH", head[i + 5:i + 9])
                    return w, h
                seg_len = struct.unpack(">H", head[i + 2:i + 4])[0]
                i += 2 + seg_len
    except Exception:
        pass
    return None


def extract_file(path, options=None):
    """返回 (content_text, meta_dict)。meta 含 category/尺寸/跳过原因等。
    options（v0.6.0 索引内容设置，缺省全开）：
      extract_docs   docx/xlsx 正文；extract_pdf  PDF 正文
      extract_code   代码正文；    extract_text 文本/日志/表格文本正文
      image_meta     图片尺寸/方向/高清标记
    关掉的分组只索引文件名/路径/元信息，不读正文。"""
    opts = options or {}
    ext = os.path.splitext(path)[1].lower()
    meta = {"ext": ext, "category": CATEGORY_OF_EXT.get(ext, "other")}
    content = ""
    if ext in (".docx", ".xlsx"):
        if opts.get("extract_docs", True):
            content = (_extract_docx(path) if ext == ".docx"
                       else _extract_xlsx(path))
    elif ext == ".pdf":
        if opts.get("extract_pdf", True):
            content, note = _extract_pdf(path)
            if note:
                meta["note"] = note
    elif ext in CODE_EXTS:
        if opts.get("extract_code", True):
            content = _read_text_file(path)
    elif ext in TEXT_EXTS:
        if opts.get("extract_text", True):
            content = _read_text_file(path)
    elif ext in IMAGE_EXTS:
        if opts.get("image_meta", True):
            size = _image_size(path, ext)
            if size:
                meta["width"], meta["height"] = size
                meta["orientation"] = ("横图" if size[0] > size[1]
                                       else "竖图" if size[1] > size[0]
                                       else "方图")
                if size[0] >= 1920:
                    meta["quality"] = "高清大图"
    return content[:MAX_CONTENT_CHARS], meta


# 索引内容设置键（传给 Index/BackgroundIndexer 的 extract_options）
EXTRACT_OPTION_KEYS = ("extract_docs", "extract_pdf", "extract_code",
                       "extract_text", "image_meta", "index_hidden",
                       "follow_symlinks")


def extract_options_from_config(cfg):
    return {k: bool(cfg.get(k, True)) for k in EXTRACT_OPTION_KEYS}


# ---------------------------------------------------------------- 索引
class Index:
    def __init__(self, db_path=None):
        if db_path is None:
            base = os.path.join(os.path.expanduser("~"), ".wafind")
            os.makedirs(base, exist_ok=True)
            db_path = os.path.join(base, "index.db")
        self.db_path = db_path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS files (
                path TEXT PRIMARY KEY,
                root TEXT, name TEXT, ext TEXT, category TEXT,
                size INTEGER, mtime REAL,
                content TEXT, meta TEXT
            )""")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_root ON files(root)")
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY, value TEXT)""")
        self.conn.commit()

    def index_folder(self, root, progress=None, ignore_dirs=None,
                     ignore_exts=None, max_file_bytes=None,
                     extract_options=None):
        """增量索引一个文件夹。progress(done, total, path) 可选回调。
        只 stat 全部文件、只重读 mtime/size 变化的文件内容（预读盘的基础）。
        ignore_dirs/ignore_exts：自定义忽略规则（文本或集合，None=默认规则）；
        max_file_bytes：超过此体积的文件只索引文件名/元信息，不读正文；
        extract_options：v0.6.0 索引内容设置（正文提取分组/图片元数据/
        隐藏文件/符号链接）。选项指纹变化时强制重读全部文件，
        保证关掉正文提取后旧正文不会残留在索引里。"""
        with self._lock:
            return self._index_folder_locked(
                root, progress, ignore_dirs, ignore_exts, max_file_bytes,
                extract_options)

    def _index_folder_locked(self, root, progress=None, ignore_dirs=None,
                             ignore_exts=None, max_file_bytes=None,
                             extract_options=None):
        root = os.path.abspath(root)
        opts = extract_options or {}
        index_hidden = bool(opts.get("index_hidden", False))
        follow_symlinks = bool(opts.get("follow_symlinks", False))
        skip_dirs = (SKIP_DIRS if ignore_dirs is None
                     else parse_ignore_dirs(ignore_dirs) | ALWAYS_SKIP_DIRS)
        skip_exts = parse_ignore_exts(ignore_exts) if ignore_exts else set()
        seen = {}
        for dirpath, dirnames, filenames in os.walk(
                root, followlinks=follow_symlinks):
            kept = []
            for d in dirnames:
                if d.lower() in skip_dirs:
                    continue
                if d.startswith(".") and not index_hidden:
                    continue
                if not follow_symlinks and os.path.islink(
                        os.path.join(dirpath, d)):
                    continue
                kept.append(d)
            dirnames[:] = kept
            for fn in filenames:
                if fn.startswith("~$"):
                    continue
                if fn.startswith(".") and not index_hidden:
                    continue
                if os.path.splitext(fn)[1].lower() in skip_exts:
                    continue
                p = os.path.join(dirpath, fn)
                if not follow_symlinks and os.path.islink(p):
                    continue
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                seen[p] = (st.st_mtime, st.st_size)

        existing = {row[0]: (row[1], row[2]) for row in self.conn.execute(
            "SELECT path, mtime, size FROM files WHERE root=?", (root,))}

        removed = [p for p in existing if p not in seen]
        if removed:
            self.conn.executemany("DELETE FROM files WHERE path=?",
                                  [(p,) for p in removed])

        # 索引内容选项指纹：变化则全部重读（正文开关/隐藏/符号链接即时生效）
        fingerprint = json.dumps(
            {k: bool(opts.get(k, True)) for k in EXTRACT_OPTION_KEYS},
            sort_keys=True)
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key='index_options_fp'").fetchone()
        # 旧版索引没有指纹：已有记录时强制重读一次，保证新设置真生效
        options_changed = (row[0] != fingerprint) if row else bool(existing)
        if options_changed:
            todo = list(seen)
        else:
            todo = [p for p, sig in seen.items() if existing.get(p) != sig]
        for i, p in enumerate(todo):
            mtime, size = seen[p]
            if max_file_bytes and size > max_file_bytes:
                ext = os.path.splitext(p)[1].lower()
                content = ""
                meta = {"ext": ext,
                        "category": CATEGORY_OF_EXT.get(ext, "other"),
                        "note": f"超过单文件索引上限"
                                f"（{max_file_bytes // (1024 * 1024)} MB），"
                                "只索引文件名"}
            else:
                content, meta = extract_file(p, opts)
            self.conn.execute(
                "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?)",
                (p, root, os.path.basename(p), meta["ext"], meta["category"],
                 size, mtime, content, json.dumps(meta, ensure_ascii=False)))
            if progress:
                progress(i + 1, len(todo), p)
        self.conn.execute(
            "INSERT OR REPLACE INTO meta VALUES ('index_options_fp', ?)",
            (fingerprint,))
        self.conn.execute(
            "INSERT OR REPLACE INTO meta VALUES ('last_update', ?)",
            (str(time.time()),))
        self.conn.commit()
        return {"root": root, "total": len(seen), "updated": len(todo),
                "removed": len(removed),
                "skipped_unchanged": len(seen) - len(todo)}

    def roots(self):
        with self._lock:
            return [r[0] for r in self.conn.execute(
                "SELECT DISTINCT root FROM files")]

    def all_files(self):
        with self._lock:
            rows = self.conn.execute(
                "SELECT path, name, category, size, mtime, content, meta "
                "FROM files").fetchall()
        out = []
        for path, name, cat, size, mtime, content, meta in rows:
            out.append({"path": path, "name": name, "category": cat,
                        "size": size, "mtime": mtime, "content": content or "",
                        "meta": json.loads(meta or "{}")})
        return out

    def count(self):
        with self._lock:
            return self.conn.execute(
                "SELECT COUNT(*) FROM files").fetchone()[0]

    def last_update(self):
        """上次索引更新时间戳（秒），没有则 None。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT value FROM meta WHERE key='last_update'").fetchone()
        return float(row[0]) if row else None

    def clear(self):
        """清除全部索引缓存（文件记录+元信息），返回清除条数。"""
        with self._lock:
            n = self.count()
            self.conn.execute("DELETE FROM files")
            self.conn.execute("DELETE FROM meta")
            self.conn.commit()
            return n

    def poll_changes(self, roots, progress=None, ignore_dirs=None,
                     ignore_exts=None, max_file_bytes=None,
                     extract_options=None):
        """轮询增量检测：对每个已索引目录只做 stat 比对，
        内容只重读 mtime/size 变化的文件。返回汇总 stats。"""
        total = updated = removed = 0
        for root in roots:
            if not os.path.isdir(root):
                continue
            st = self.index_folder(root, progress=progress,
                                   ignore_dirs=ignore_dirs,
                                   ignore_exts=ignore_exts,
                                   max_file_bytes=max_file_bytes,
                                   extract_options=extract_options)
            total += st["total"]; updated += st["updated"]
            removed += st["removed"]
        return {"total": total, "updated": updated, "removed": removed,
                "changed": bool(updated or removed)}


# ---------------------------------------------------------------- 查询理解
TYPE_INTENT = {
    "image": ["图片", "照片", "图", "截图", "壁纸", "相片", "海报", "封面"],
    "doc": ["文档", "文章", "笔记", "报告", "稿子", "说明", "资料"],
    "sheet": ["表格", "excel", "账单", "清单表", "数据表"],
    "code": ["代码", "脚本", "程序", "源码"],
    "audio": ["音乐", "歌", "歌曲", "音频", "录音"],
    "video": ["视频", "影片", "录像", "短片"],
}


def parse_time_intent(query, now=None):
    """把 今天/昨天/上周/上个月/今年… 转成 (start_ts, end_ts, label)。"""
    now = now or datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def rng(start, end, label):
        return start.timestamp(), end.timestamp(), label

    if "今天" in query or "今日" in query:
        return rng(today, today + timedelta(days=1), "今天")
    if "昨天" in query or "昨日" in query:
        return rng(today - timedelta(days=1), today, "昨天")
    if "前天" in query:
        return rng(today - timedelta(days=2), today - timedelta(days=1), "前天")
    if "上周" in query or "上星期" in query:
        monday = today - timedelta(days=today.weekday())
        return rng(monday - timedelta(days=7), monday, "上周")
    if "本周" in query or "这周" in query or "这个星期" in query:
        monday = today - timedelta(days=today.weekday())
        return rng(monday, monday + timedelta(days=7), "本周")
    if "上个月" in query or "上月" in query:
        first = today.replace(day=1)
        prev_first = (first - timedelta(days=1)).replace(day=1)
        return rng(prev_first, first, "上个月")
    if "这个月" in query or "本月" in query:
        first = today.replace(day=1)
        nxt = (first + timedelta(days=32)).replace(day=1)
        return rng(first, nxt, "这个月")
    if "今年" in query:
        return rng(today.replace(month=1, day=1),
                   today.replace(month=1, day=1) + timedelta(days=366), "今年")
    if "去年" in query:
        return rng(today.replace(year=today.year - 1, month=1, day=1),
                   today.replace(month=1, day=1), "去年")
    if "最近" in query:
        return rng(today - timedelta(days=7), today + timedelta(days=1), "最近一周")
    return None


# 同义词组（v0.6.0 同义词扩展）：搜组内任一词，自动扩展到同组词（降权）
SYNONYM_GROUPS = [
    ["图片", "照片", "相片", "图像", "图"],
    ["文档", "文件", "资料", "稿子"],
    ["表格", "清单", "账表"],
    ["代码", "脚本", "源码", "程序"],
    ["音乐", "歌曲", "音频"],
    ["视频", "影片", "录像", "短片"],
    ["说明", "手册", "指南", "教程"],
    ["会议", "纪要", "会谈"],
    ["账单", "发票", "票据", "报销"],
    ["截图", "截屏", "抓图"],
    ["壁纸", "背景图", "桌面图"],
    ["海岸", "海边", "海滩", "海滨"],
    ["额度", "限额", "配额"],
    ["报告", "汇报", "总结"],
    ["计划", "规划", "方案"],
    ["合同", "协议"],
    ["简历", "履历"],
    ["备份", "存档"],
    ["下载", "下栽"],
    ["夜景", "夜色"],
    ["风景", "景色", "风光"],
    ["旅行", "旅游", "出游"],
    ["工作", "办公"],
    ["学习", "课程", "课件"],
    ["项目", "工程"],
    ["数据", "资料库"],
]
_SYNONYMS = {}
for _group in SYNONYM_GROUPS:
    for _w in _group:
        _SYNONYMS.setdefault(_w, set()).update(
            w for w in _group if w != _w)


def expand_synonyms(query, terms):
    """查询原文含同义词组词时，返回扩展词 token 列表（不含原词）。"""
    extra = []
    for word, syns in _SYNONYMS.items():
        if len(word) >= 2 and word in query:
            for syn in syns:
                if syn not in query:
                    extra += tokenize(syn)
    return [t for t in extra if t not in terms]


# 拼音（v0.6.0）：装了 pypinyin 用它，否则用内置常用字简表（零依赖）。
# 简表覆盖 demo 与常见文件名用字；生僻字不在表内时该字跳过，
# 其余字的首字母/全拼仍可匹配。
_PINYIN_TABLE = dict(pair.split(":") for pair in (
    "欧:ou 洲:zhou 北:bei 部:bu 海:hai 岸:an 悬:xuan 崖:ya 城:cheng "
    "市:shi 夜:ye 景:jing 截:jie 图:tu 会:hui 议:yi 纪:ji 要:yao "
    "产:chan 品:pin 评:ping 审:shen 本:ben 月:yue 账:zhang 单:dan "
    "额:e 度:du 使:shi 用:yong 记:ji 录:lu 音:yin 乐:le 小:xiao "
    "组:zu 件:jian 说:shuo 明:ming 文:wen 档:dang 照:zhao 片:pian "
    "表:biao 格:ge 代:dai 码:ma 视:shi 频:pin 歌:ge 曲:qu 报:bao "
    "告:gao 笔:bi 笔记:bi 资:zi 料:liao 项:xiang 目:mu 计:ji "
    "划:hua 总:zong 结:jie 工:gong 作:zuo 学:xue 习:xi 生:sheng "
    "活:huo 旅:lv 行:xing 风:feng 人:ren 物:wu 动:dong 植:zhi "
    "食:shi 建:jian 筑:zhu 交:jiao 通:tong 科:ke 技:ji 电:dian "
    "脑:nao 手:shou 机:ji 软:ruan 硬:ying 网:wang 络:luo 数:shu "
    "据:ju 分:fen 析:xi 设:she 计:ji 开:kai 发:fa 测:ce 试:shi "
    "布:bu 版:ban 更:geng 新:xin 日:ri 志:zhi 备:bei 份:fen 下:xia "
    "载:zai 上:shang 传:chuan 桌:zhuo 面:mian 合:he 同:tong 协:xie "
    "简:jian 历:li 发票:fa 票:piao 据:ju 报:bao 销:xiao 清:qing "
    "手:shou 册:ce 指:zhi 南:nan 教:jiao 程:cheng 壁:bi 纸:zhi "
    "背:bei 景:jing 屏:ping 录:lu 像:xiang 影:ying 剧:ju 电:dian "
    "视:shi 游:you 戏:xi 书:shu 籍:ji 课:ke 程:cheng 考:kao 试:shi "
    "成:cheng 绩:ji 家:jia 庭:ting 孩:hai 子:zi 父:fu 母:mu 朋:peng "
    "友:you 同:tong 事:shi 客:ke 户:hu 销:xiao 售:shou 市:shi 场:chang "
    "营:ying 销:xiao 广:guang 告:gao 设:she 计:ji 原:yuan 型:xing "
    "需:xu 求:qiu 功:gong 能:neng 测:ce 试:shi 上:shang 线:xian "
    "维:wei 护:hu 安:an 全:quan 隐:yin 私:si 权:quan 限:xian "
    "账:zhang 号:hao 密:mi 码:ma 登:deng 录:lu 注:zhu 册:ce "
    "订:ding 单:dan 支:zhi 付:fu 银:yin 行:hang 卡:ka 信:xin "
    "用:yong 贷:dai 款:kuan 房:fang 租:zu 车:che 票:piao 机:ji "
    "酒:jiu 店:dian 餐:can 厅:ting 菜:cai 单:dan 食:shi 谱:pu "
    "健:jian 康:kang 医:yi 院:yuan 药:yao 运:yun 动:dong 健:jian "
    "身:shen 跑:pao 步:bu 游:you 泳:yong 瑜:yu 伽:jia 山:shan "
    "水:shui 河:he 湖:hu 森:sen 林:lin 草:cao 花:hua 鸟:niao "
    "鱼:yu 猫:mao 狗:gou 蛙:wa 小:xiao 满:man 找:zhao 搜:sou "
    "索:suo 查:cha 询:xun 历:li 史:shi 最:zui 近:jin 打:da 开:kai "
    "重:chong 复:fu 疑:yi 似:si 隐:yin 藏:cang 系:xi 统:tong "
    "正:zheng 文:wen 摘:zhai 要:yao 长:chang 短:duan 模:mo 糊:hu "
    "匹:pi 配:pei 拼:pin 音:yin 同:tong 义:yi 词:ci 扩:kuo 展:zhan "
    "时:shi 间:jian 类:lei 型:xing 意:yi 图:tu 精:jing 确:que "
    "短:duan 语:yu 优:you 先:xian 权:quan 重:zhong 新:xin 加:jia "
    "索:suo 引:yin 内:nei 容:rong 提:ti 取:qu 图:tu 片:pian "
    "元:yuan 数:shu 据:ju 链:lian 接:jie 符:fu 号:hao 随:sui "
    "结:jie 果:guo 行:hang 为:wei 双:shuang 击:ji 动:dong 确:que "
    "认:ren 搜:sou 索:suo 历:li 史:shi 条:tiao 数:shu 上:shang "
    "限:xian 空:kong 状:zhuang 态:tai 显:xian 示:shi 提:ti 示:shi "
    "今:jin 天:tian 昨:zuo 天:tian 前:qian 天:tian 周:zhou "
    "星:xing 期:qi 去:qu 年:nian 今:jin 年:nian 上:shang 个:ge "
    "这:zhe 个:ge 最:zui 近:jin 一:yi 周:zhou 海:hai 边:bian "
    "滩:tan 滨:bin 限:xian 配:pei 汇:hui 规:gui 方:fang 案:an "
    "履:lv 存: cun"
).replace("存: cun", "存:cun").split())


def pinyin_of(text):
    """返回 (全拼连写, 首字母连写)。pypinyin 可用时优先用它。"""
    try:
        from pypinyin import lazy_pinyin  # type: ignore
        parts = [p for p in lazy_pinyin(text)
                 if p and all(c.isascii() and c.isalpha() for c in p)]
        return "".join(parts), "".join(p[0] for p in parts)
    except Exception:
        pass
    parts = [_PINYIN_TABLE[c] for c in text if c in _PINYIN_TABLE]
    return "".join(parts), "".join(p[0] for p in parts)


def _edit_distance_le1(a, b):
    """编辑距离 <=1（替换/插入/删除一个字）快速判定。"""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(1 for x, y in zip(a, b) if x != y) <= 1
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = j = diff = 0
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            diff += 1
            j += 1
            if diff > 1:
                return False
    return True


def parse_query(query, time_intent_enabled=True, type_intent_enabled=True):
    """返回 dict：terms（检索词）、category（类型意图或 None）、
    time（时间意图或 None）、phrase（引号精确短语或 None）。
    意图开关关闭时不识别对应意图，词本身保留参与检索。"""
    phrase = None
    m = re.search(r"[\"“「](.+?)[\"”」]", query)
    if m:
        phrase = m.group(1).strip()
    category = None
    cleaned = query
    if type_intent_enabled:
        for cat, words in TYPE_INTENT.items():
            for w in sorted(words, key=len, reverse=True):
                if w in cleaned:
                    category = cat
                    cleaned = cleaned.replace(w, " ")
                    break
            if category:
                break
    time_intent = parse_time_intent(query) if time_intent_enabled else None
    if time_intent:
        for w in ("今天", "今日", "昨天", "昨日", "前天", "上周", "上星期",
                  "本周", "这周", "这个星期", "上个月", "上月", "这个月",
                  "本月", "今年", "去年", "最近"):
            cleaned = cleaned.replace(w, " ")
    terms = tokenize(cleaned)
    return {"terms": terms, "category": category, "time": time_intent,
            "phrase": phrase, "raw": query}


# ---------------------------------------------------------------- 搜索 (BM25)
SNIPPET_WIDTHS = {"short": 50, "medium": 90, "long": 160}


class Searcher:
    K1, B = 1.5, 0.75

    def __init__(self, files, options=None):
        """options（v0.6.0 搜索内容设置，缺省为默认行为）：
        synonyms_enabled / pinyin_enabled / fuzzy_enabled
        name_weight / body_weight（字段权重）
        recent_boost_enabled（新文件加权）
        time_intent_enabled / type_intent_enabled
        exact_phrase_enabled / snippet_length / duplicate_hint_enabled
        也可直接传完整 config dict，多余键忽略。"""
        self.files = files
        self.opts = options or {}
        name_w = float(self.opts.get("name_weight", 4) or 4)
        body_w = float(self.opts.get("body_weight", 1) or 1)
        self.docs = []          # 每篇的加权词频 Counter
        self.doc_len = []
        self.pinyin = []        # (全拼, 首字母) 文件名拼音
        df = Counter()
        for f in files:
            tf = Counter()
            for t in tokenize(os.path.splitext(f["name"])[0]):
                tf[t] += name_w                   # 文件名权重（可调）
            for t in tokenize(f["path"]):
                tf[t] += 1.0
            meta_text = " ".join(str(v) for v in f["meta"].values())
            for t in tokenize(meta_text):
                tf[t] += 2.0
            for t in tokenize(f["content"]):
                tf[t] += body_w                   # 正文权重（可调）
            self.docs.append(tf)
            self.doc_len.append(sum(tf.values()) or 1)
            self.pinyin.append(pinyin_of(
                os.path.splitext(f["name"])[0]))
            for t in tf:
                df[t] += 1
        n = max(len(files), 1)
        self.avg_len = sum(self.doc_len) / n if self.doc_len else 1
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5))
                    for t, c in df.items()}

    def _weighted_terms(self, query, q):
        """原词权重 1.0；同义词扩展 0.55；模糊纠错词 0.5。"""
        weighted = {}
        for t in q["terms"]:
            if t in self.idf:
                weighted[t] = max(weighted.get(t, 0), 1.0)
        if self.opts.get("synonyms_enabled", True):
            for t in expand_synonyms(query, q["terms"]):
                if t in self.idf:
                    weighted[t] = max(weighted.get(t, 0), 0.55)
        if self.opts.get("fuzzy_enabled", True):
            for t in q["terms"]:
                if len(t) < 2 or t in self.idf:
                    continue
                # 打错一个字：找编辑距离 1 的词表词（同长度优先）
                found = 0
                for cand in self.idf:
                    if abs(len(cand) - len(t)) <= 1 \
                            and _edit_distance_le1(t, cand):
                        weighted[cand] = max(weighted.get(cand, 0), 0.75)
                        found += 1
                        if found >= 20:
                            break
        return weighted

    def _pinyin_score(self, idx, query):
        """拼音首字母/全拼匹配文件名：纯字母查询才触发。"""
        if not self.opts.get("pinyin_enabled", True):
            return 0.0
        q = re.sub(r"[^a-z]", "", query.lower())
        if len(q) < 2:
            return 0.0
        full, initials = self.pinyin[idx]
        if not full:
            return 0.0
        if initials.startswith(q):
            return 3.0
        if q in initials:
            return 2.0
        if full.startswith(q):
            return 2.5
        if q in full:
            return 1.5
        return 0.0

    def search(self, query, limit=30, min_relevance=0, category_filter=None):
        q = parse_query(
            query,
            time_intent_enabled=self.opts.get("time_intent_enabled", True),
            type_intent_enabled=self.opts.get("type_intent_enabled", True))
        weighted = self._weighted_terms(query, q)
        pinyin_query = bool(re.fullmatch(r"[a-zA-Z\s]+", query.strip())) \
            and self.opts.get("pinyin_enabled", True)
        if not weighted and not q["category"] and not q["time"] \
                and not pinyin_query:
            return [], q
        now = time.time()
        results = []
        for idx, f in enumerate(self.files):
            tf = self.docs[idx]
            score = 0.0
            for t, w in weighted.items():
                freq = tf.get(t, 0)
                if not freq:
                    continue
                denom = freq + self.K1 * (1 - self.B +
                                          self.B * self.doc_len[idx] / self.avg_len)
                score += w * self.idf[t] * freq * (self.K1 + 1) / denom
            score += self._pinyin_score(idx, query)
            if score <= 0 and not q["category"]:
                continue
            # 类型意图：命中加权，不命中大幅降权（不硬过滤，避免漏）
            if q["category"]:
                if f["category"] == q["category"]:
                    score = score * 2.0 + 0.5
                else:
                    score *= 0.25
            # 时间意图：范围内加权，范围外降权
            if q["time"]:
                start, end, _ = q["time"]
                score *= 1.8 if start <= f["mtime"] < end else 0.6
            # 精确短语优先：引号短语或整句在文件名/正文中完整命中则置顶加权
            if self.opts.get("exact_phrase_enabled", True):
                phrase = q["phrase"] or (
                    query.strip() if len(query.strip()) >= 4 else None)
                if phrase and (phrase in f["name"]
                               or phrase in (f["content"] or "")):
                    score = score * 2.0 + 1.0
            # 新文件加权：越新加得越多（30 天衰减），关掉则纯按相关度
            if self.opts.get("recent_boost_enabled", False):
                age_days = max(0.0, (now - f["mtime"]) / 86400)
                score *= 1.0 + 0.6 * math.exp(-age_days / 30)
            if score <= 0:
                continue
            width = SNIPPET_WIDTHS.get(
                self.opts.get("snippet_length", "medium"), 90)
            results.append({**f, "score": score,
                            "snippet": self._snippet(f, q["terms"],
                                                     width=width)})
        results.sort(key=lambda r: r["score"], reverse=True)
        # 设置项：默认类型过滤（硬过滤，先于相关度归一化）
        if category_filter and category_filter != "all":
            results = [r for r in results
                       if r["category"] == category_filter]
        top = results[0]["score"] if results else 1
        for r in results:
            r["relevance"] = round(r["score"] / top * 100) if top else 0
        if min_relevance:
            results = [r for r in results
                       if r["relevance"] >= min_relevance]
        results = results[:limit]
        # 重复文件提示：结果中同名同大小标「疑似重复」
        if self.opts.get("duplicate_hint_enabled", True):
            counts = Counter((r["name"], r["size"]) for r in results)
            for r in results:
                r["duplicate"] = counts[(r["name"], r["size"])] > 1
        return results, q

    @staticmethod
    def _snippet(f, terms, width=90):
        content = re.sub(r"\s+", " ", f["content"] or "")
        if not content:
            meta = f["meta"]
            bits = []
            if "width" in meta:
                bits.append(f"{meta['width']}×{meta['height']} "
                            f"{meta.get('orientation', '')} "
                            f"{meta.get('quality', '')}".strip())
            bits.append(datetime.fromtimestamp(f["mtime"]).strftime("%Y-%m-%d"))
            bits.append(f"{f['size'] / 1024:.0f} KB")
            return " · ".join(bits)
        # 找第一个命中的词，截取上下文
        best = None
        for t in terms:
            pos = content.lower().find(t.lower())
            if pos >= 0 and (best is None or pos < best):
                best = pos
        if best is None:
            return content[:width] + ("…" if len(content) > width else "")
        start = max(0, best - width // 3)
        end = min(len(content), start + width)
        return ("…" if start > 0 else "") + content[start:end] + \
               ("…" if end < len(content) else "")


# ---------------------------------------------------------------- 配置
def config_path():
    base = os.path.join(os.path.expanduser("~"), ".wafind")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "config.json")


# 设置集中管理（v0.5.0）：全部设置项的默认值都在这里，
# load_config 负责旧配置兼容迁移（缺键补默认）与取值校验（非法值回退默认）。
DEFAULT_CONFIG = {
    # 索引与读盘
    "folders": [],              # 预索引目录（多选，保存后下次启动自动恢复）
    "poll_interval": 30,        # 轮询增量检测间隔（秒）：10/30/60/300
    "watch_enabled": True,      # 后台监听开关
    "auto_preindex": True,      # 启动时自动预索引
    "max_file_mb": 50,          # 单文件最大索引体积（MB），超限只索引文件名
    "ignore_dirs": "node_modules,.git,.svn,__pycache__,.idea,.vscode,"
                   ".cache,venv,.venv",   # 忽略文件夹名（逗号分隔）
    "ignore_exts": ".tmp,.log",  # 忽略扩展名（逗号分隔）
    # 搜索
    "everything_enabled": False,  # Everything 文件名补充（可选插件）
    "result_limit": 20,         # 每页结果数：10/20/50
    "debounce_ms": 320,         # 输入防抖延迟（毫秒）0-1000
    "min_relevance": 0,         # 相关度最低阈值（%）0-90
    "default_category": "all",  # 默认类型过滤：all/image/doc/sheet/code/audio/video
    # 外观
    "theme": "dark",            # dark 深塘青暗色 / light 浅色档案柜 / system 跟随系统
    "accent": "yellow",         # yellow 蛙黄 / moss 苔藓绿 / amber 琥珀 / sky 天空蓝
    "font_size": "medium",      # small / medium / large
    "card_density": "comfortable",  # comfortable 舒适 / compact 紧凑
    "show_snippet": True,       # 结果卡片显示摘要
    "show_full_path": True,     # 显示完整路径（关=只显示所在文件夹名）
    "show_relevance": True,     # 显示相关度条
    "show_mtime": True,         # 显示修改时间
    # 快捷键
    "focus_shortcut": "Ctrl+K",  # 聚焦搜索框：Ctrl+K / Ctrl+F / Alt+Space
    # ---- v0.6.0 搜索内容
    "synonyms_enabled": True,   # 同义词扩展（照片≈图片、文档≈文件…）
    "pinyin_enabled": True,     # 拼音搜索（首字母/全拼匹配中文文件名）
    "fuzzy_enabled": True,      # 模糊匹配（打错一个字也能找到）
    "name_weight": 4,           # 文件名权重 1-10
    "body_weight": 1,           # 正文权重 1-5
    "recent_boost_enabled": False,  # 新文件加权（最近修改优先）
    "time_intent_enabled": True,    # 时间意图识别（上个月/昨天…）
    "type_intent_enabled": True,    # 类型意图识别（图片/文档…）
    "exact_phrase_enabled": True,   # 精确短语优先（引号/整句完整命中置顶）
    # ---- v0.6.0 索引内容
    "extract_docs": True,       # 提取 docx/xlsx 正文
    "extract_pdf": True,        # 提取 PDF 正文
    "extract_code": True,       # 提取代码正文
    "extract_text": True,       # 提取文本/日志正文
    "image_meta": True,         # 图片元数据（尺寸/方向/高清标记）
    "snippet_length": "medium",  # 摘要长度：short/medium/long
    "snippet_lines": 2,         # 摘要显示行数 1-4
    "index_hidden": False,      # 索引隐藏文件/文件夹
    "follow_symlinks": False,   # 跟随符号链接
    # ---- v0.6.0 结果与行为
    "double_click_action": "open_file",  # open_file/open_folder/copy_path
    "confirm_before_open": False,        # 打开文件前确认
    "search_history_enabled": True,      # 搜索历史
    "search_history_limit": 20,          # 历史条数上限 10/20/50
    "recent_open_enabled": True,         # 最近打开记录（空状态显示）
    "duplicate_hint_enabled": True,      # 重复文件提示（疑似重复标记）
}

_ENUMS = {
    "theme": ("dark", "light", "system"),
    "accent": ("yellow", "moss", "amber", "sky"),
    "font_size": ("small", "medium", "large"),
    "card_density": ("comfortable", "compact"),
    "default_category": ("all", "image", "doc", "sheet", "code",
                         "audio", "video"),
    "focus_shortcut": ("Ctrl+K", "Ctrl+F", "Alt+Space"),
    "snippet_length": ("short", "medium", "long"),
    "double_click_action": ("open_file", "open_folder", "copy_path"),
}
_BOOLS = ("watch_enabled", "auto_preindex", "everything_enabled",
          "show_snippet", "show_full_path", "show_relevance", "show_mtime",
          "synonyms_enabled", "pinyin_enabled", "fuzzy_enabled",
          "recent_boost_enabled", "time_intent_enabled",
          "type_intent_enabled", "exact_phrase_enabled",
          "extract_docs", "extract_pdf", "extract_code", "extract_text",
          "image_meta", "index_hidden", "follow_symlinks",
          "confirm_before_open", "search_history_enabled",
          "recent_open_enabled", "duplicate_hint_enabled")
# 数值项：(最小, 最大, 允许值集合或 None)
_NUMS = {
    "poll_interval": (5, 3600, (10, 30, 60, 300)),
    "result_limit": (1, 200, (10, 20, 50)),
    "debounce_ms": (0, 1000, None),
    "min_relevance": (0, 90, None),
    "max_file_mb": (1, 2048, None),
    "name_weight": (1, 10, None),
    "body_weight": (1, 5, None),
    "snippet_lines": (1, 4, (1, 2, 3, 4)),
    "search_history_limit": (1, 200, (10, 20, 50)),
}


def _validate_config(cfg):
    cfg["folders"] = [f for f in cfg.get("folders", [])
                      if isinstance(f, str)]
    for key, allowed in _ENUMS.items():
        if cfg.get(key) not in allowed:
            cfg[key] = DEFAULT_CONFIG[key]
    for key in _BOOLS:
        cfg[key] = bool(cfg.get(key, DEFAULT_CONFIG[key]))
    for key, (lo, hi, allowed) in _NUMS.items():
        try:
            value = int(cfg.get(key, DEFAULT_CONFIG[key]))
        except (TypeError, ValueError):
            value = DEFAULT_CONFIG[key]
        if allowed and value not in allowed:
            # 旧配置里的非标准值（如 poll_interval=45）就近吸附到允许档位
            value = min(allowed, key=lambda a: abs(a - value))
        cfg[key] = max(lo, min(hi, value))
    for key in ("ignore_dirs", "ignore_exts"):
        if not isinstance(cfg.get(key), str):
            cfg[key] = DEFAULT_CONFIG[key]
    return cfg


def load_config(path=None):
    """读取配置：旧版 config.json 缺的新键自动补默认值（兼容迁移），
    非法取值回退默认，永不抛错。"""
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(path or config_path(), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update({k: data[k] for k in DEFAULT_CONFIG if k in data})
    except (OSError, ValueError):
        pass
    return _validate_config(cfg)


def save_config(cfg, path=None):
    data = _validate_config(
        {k: cfg.get(k, DEFAULT_CONFIG[k]) for k in DEFAULT_CONFIG})
    with open(path or config_path(), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return data


# ------------------------------------------------- 搜索历史 / 最近打开
# 存 ~/.wafind/state.json（与 config 分开：这是使用记录不是设置）。
def state_path():
    base = os.path.join(os.path.expanduser("~"), ".wafind")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "state.json")


def load_state(path=None):
    state = {"search_history": [], "recent_open": []}
    try:
        with open(path or state_path(), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for key in state:
                if isinstance(data.get(key), list):
                    state[key] = [x for x in data[key]
                                  if isinstance(x, str)]
    except (OSError, ValueError):
        pass
    return state


def save_state(state, path=None):
    with open(path or state_path(), "w", encoding="utf-8") as f:
        json.dump({"search_history": list(state.get("search_history", [])),
                   "recent_open": list(state.get("recent_open", []))},
                  f, ensure_ascii=False, indent=2)


def record_search(query, limit=20, path=None):
    """记一条搜索历史（去重、最新在前、截断到上限），返回历史列表。"""
    query = (query or "").strip()
    state = load_state(path)
    if query:
        history = [q for q in state["search_history"] if q != query]
        history.insert(0, query)
        state["search_history"] = history[:max(1, int(limit))]
        save_state(state, path)
    return state["search_history"]


def clear_search_history(path=None):
    state = load_state(path)
    state["search_history"] = []
    save_state(state, path)
    return []


def record_recent_open(file_path, limit=10, path=None):
    """记一条最近打开（去重、最新在前），返回列表。"""
    state = load_state(path)
    if file_path:
        recent = [p for p in state["recent_open"] if p != file_path]
        recent.insert(0, file_path)
        state["recent_open"] = recent[:max(1, int(limit))]
        save_state(state, path)
    return state["recent_open"]


# ------------------------------------------------- Everything 可选插件
# Everything (voidtools) 读 NTFS MFT + USN Journal 做实时文件名索引，
# 提供 es.exe CLI 与 Everything64.dll SDK。蛙找只把它当可选加速：
# 检测到才显示可用，启用后用 es.exe 补文件名结果；没有也不报错。
_EVERYTHING_CANDIDATES = [
    r"C:\Program Files\Everything\es.exe",
    r"C:\Program Files (x86)\Everything\es.exe",
    r"C:\Program Files\Everything 1.5a\es.exe",
]


def detect_everything():
    """探测本机 Everything 的 es.exe。返回 dict(found, path, hint)。"""
    for name in ("es.exe", "es"):
        found = shutil.which(name)
        if found:
            return {"found": True, "path": found,
                    "hint": "已检测到 Everything（es.exe）"}
    for cand in _EVERYTHING_CANDIDATES:
        if os.path.isfile(cand):
            return {"found": True, "path": cand,
                    "hint": "已检测到 Everything（es.exe）"}
    return {"found": False, "path": None,
            "hint": "未检测到 Everything（可选插件，不装也能用）"}


def everything_search(query, es_path=None, limit=20):
    """用 es.exe 按文件名快速补充结果。失败/未装返回 []，不抛错。"""
    info = detect_everything() if es_path is None else {
        "found": bool(es_path), "path": es_path}
    if not info["found"] or not query.strip():
        return []
    # 只取查询里的实词做文件名匹配，避免把整句自然语言丢给 es
    terms = [t for t in tokenize(query) if len(t) >= 2][:4]
    if not terms:
        return []
    try:
        out = subprocess.run(
            [info["path"], "-n", str(limit), " ".join(terms)],
            capture_output=True, text=True, timeout=5,
            encoding="utf-8", errors="ignore")
    except (OSError, subprocess.TimeoutExpired):
        return []
    results = []
    for line in out.stdout.splitlines():
        path = line.strip()
        if not path or not os.path.isfile(path):
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        ext = os.path.splitext(path)[1].lower()
        results.append({
            "path": path, "name": os.path.basename(path),
            "category": CATEGORY_OF_EXT.get(ext, "other"),
            "size": st.st_size, "mtime": st.st_mtime, "content": "",
            "meta": {"source": "everything"}, "score": 0.0,
            "relevance": 30, "snippet": "Everything 文件名补充结果"})
    return results


# ------------------------------------------------- 后台预索引 + 监听
class BackgroundIndexer:
    """启动即在后台线程预读盘建索引，之后增量监听变化。

    - 预索引：对配置里的每个目录增量索引（只 stat、只重读变化文件），
      不阻塞界面，搜索可先用已完成部分。
    - 监听：装了 watchdog 就用文件系统事件（变化即标脏、尽快增量），
      没装就标准库轮询（默认 30 秒只 stat 比对）。零依赖默认可跑。
    - on_status(status_dict) 回调在后台线程触发，GUI 需自行切回主线程。
      status: phase(preindex/watching/paused/stopped), indexed, total_hint,
              updated, last_update, watch_mode(watchdog/polling), message
    """

    def __init__(self, index, folders, poll_interval=30, on_status=None,
                 auto_preindex=True, ignore_dirs=None, ignore_exts=None,
                 max_file_mb=None, extract_options=None):
        self.index = index
        self.folders = list(folders)
        self.poll_interval = max(5, int(poll_interval))
        self.on_status = on_status
        self.auto_preindex = bool(auto_preindex)
        self.ignore_dirs = ignore_dirs
        self.ignore_exts = ignore_exts
        self.max_file_bytes = (int(max_file_mb) * 1024 * 1024
                               if max_file_mb else None)
        self.extract_options = extract_options
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._dirty = threading.Event()
        self._preindex_requested = threading.Event()
        self._armed = self.auto_preindex  # 未预索引前不轮询读盘
        self._thread = None
        self._observer = None
        self.watch_mode = "polling"
        self.phase = "idle"
        self.last_stats = {}

    def _index_kwargs(self):
        return {"ignore_dirs": self.ignore_dirs,
                "ignore_exts": self.ignore_exts,
                "max_file_bytes": self.max_file_bytes,
                "extract_options": self.extract_options}

    def set_options(self, poll_interval=None, ignore_dirs=None,
                    ignore_exts=None, max_file_mb=None, reindex=False,
                    extract_options=None):
        """设置页改动实时生效；reindex=True 时立即按新规则增量重扫。"""
        if poll_interval is not None:
            self.poll_interval = max(5, int(poll_interval))
        if ignore_dirs is not None:
            self.ignore_dirs = ignore_dirs
        if ignore_exts is not None:
            self.ignore_exts = ignore_exts
        if max_file_mb is not None:
            self.max_file_bytes = int(max_file_mb) * 1024 * 1024
        if extract_options is not None:
            self.extract_options = extract_options
        if reindex:
            self.request_preindex()
        else:
            self._dirty.set()

    def request_preindex(self):
        """手动触发一轮预索引（启动时关了自动预索引时用）。"""
        self._armed = True
        self._preindex_requested.set()
        self._dirty.set()

    # ---- 状态
    def _emit(self, message=""):
        if not self.on_status:
            return
        try:
            self.on_status({
                "phase": self.phase,
                "indexed": self.index.count(),
                "updated": self.last_stats.get("updated", 0),
                "last_update": self.index.last_update(),
                "watch_mode": self.watch_mode,
                "paused": self._paused.is_set(),
                "message": message,
            })
        except Exception:
            pass

    # ---- 生命周期
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="wafind-preindex")
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._dirty.set()
        if self._observer is not None:
            try:
                self._observer.stop()
            except Exception:
                pass
            self._observer = None

    def pause(self):
        self._paused.set()
        self.phase = "paused"
        self._emit("监听已暂停")

    def resume(self):
        self._paused.clear()
        self._dirty.set()
        if self.phase == "paused":
            self.phase = "watching"
        self._emit("监听中")

    def set_folders(self, folders):
        self.folders = list(folders)
        # 用户主动增删文件夹 = 明确意图，立即预读（不受自动预索引开关影响）
        self.request_preindex()

    def poll_once(self):
        """手动跑一轮增量检测（自测/立即刷新用）。"""
        stats = self.index.poll_changes(self.folders, **self._index_kwargs())
        self.last_stats = stats
        self._emit()
        return stats

    # ---- watchdog（可选）
    def _start_watchdog(self):
        try:
            from watchdog.observers import Observer
            from watchdog.events import FileSystemEventHandler
        except Exception:
            return False

        dirty = self._dirty

        class _Handler(FileSystemEventHandler):
            def on_any_event(self, event):
                dirty.set()

        try:
            observer = Observer()
            for folder in self.folders:
                if os.path.isdir(folder):
                    observer.schedule(_Handler(), folder, recursive=True)
            observer.daemon = True
            observer.start()
            self._observer = observer
            self.watch_mode = "watchdog"
            return True
        except Exception:
            self._observer = None
            return False

    # ---- 主循环
    def _do_preindex(self):
        self.phase = "preindex"
        self._emit("预读盘建索引中…")
        for folder in self.folders:
            if self._stop.is_set():
                break
            if not os.path.isdir(folder):
                continue
            def prog(done, total, path, _f=folder):
                if done % 50 == 0 or done == total:
                    self._emit(f"预读中 {os.path.basename(_f)} "
                               f"{done}/{total}")
            try:
                self.last_stats = self.index.index_folder(
                    folder, progress=prog, **self._index_kwargs())
            except Exception:
                pass
            self._emit()

    def _run(self):
        # 1) 预索引：启动即后台读盘，搜索不等它（设置里可关，改手动触发）
        if self.auto_preindex:
            self._do_preindex()
        else:
            self.phase = "idle"
            self._emit("自动预索引已关闭，点「立即预索引」开始读盘")
        # 2) 监听：watchdog 事件优先，否则轮询
        self._start_watchdog()
        if self.phase != "idle":
            self.phase = "paused" if self._paused.is_set() else "watching"
            self._emit("预索引完成，监听中" if not self._paused.is_set()
                       else "预索引完成，监听已暂停")
        while not self._stop.is_set():
            # watchdog 模式：事件标脏后尽快增量；轮询模式：到间隔 stat 比对
            timeout = 2 if self.watch_mode == "watchdog" \
                else self.poll_interval
            self._dirty.wait(timeout)
            self._dirty.clear()
            if self._stop.is_set():
                break
            if self._preindex_requested.is_set():
                self._preindex_requested.clear()
                self._do_preindex()
                self.phase = "paused" if self._paused.is_set() else "watching"
                self._emit("预索引完成，监听中"
                           if not self._paused.is_set()
                           else "预索引完成，监听已暂停")
                continue
            if self._paused.is_set() or not self._armed:
                continue
            try:
                stats = self.index.poll_changes(self.folders,
                                                **self._index_kwargs())
            except Exception:
                continue
            if stats["changed"]:
                self.last_stats = stats
                self._emit(f"增量更新 {stats['updated']} 个文件")
        self.phase = "stopped"
        self._emit()
