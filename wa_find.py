#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
蛙找 WaFind —— 本地语义找文件
不用记文件名，描述就能找：「上个月海岸的图片」「讲额度的文档」

用法：
  python wa_find.py                      打开图形界面
  python wa_find.py --index <文件夹>      索引一个文件夹（命令行）
  python wa_find.py --search "海岸的图片"  命令行搜索
全本地运行，不联网，不需要 API Key。
"""
import argparse
import os
import subprocess
import sys
import threading
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wafind_core import (  # noqa: E402
    BackgroundIndexer, Index, Searcher, detect_everything,
    everything_search, extract_options_from_config, load_config,
    save_config)

VERSION = "0.6.0"


def open_file(path):
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def open_folder_of(path):
    folder = os.path.dirname(path)
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", path])
    else:
        open_file(folder)


# ------------------------------------------------------------------ CLI
def cli(args):
    idx = Index()
    if getattr(args, "everything_check", False):
        info = detect_everything()
        print(info["hint"] + (f"：{info['path']}" if info["path"] else ""))
    if getattr(args, "preindex", False):
        cfg = load_config()
        folders = cfg["folders"] or [
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo")]
        for folder in folders:
            stats = idx.index_folder(
                folder, ignore_dirs=cfg["ignore_dirs"],
                ignore_exts=cfg["ignore_exts"],
                max_file_bytes=cfg["max_file_mb"] * 1024 * 1024,
                extract_options=extract_options_from_config(cfg))
            print(f"预索引：{stats['root']} 共 {stats['total']} 个文件，"
                  f"更新 {stats['updated']}，跳过 "
                  f"{stats['skipped_unchanged']}")
    if args.index:
        cfg = load_config()
        stats = idx.index_folder(
            args.index, ignore_dirs=cfg["ignore_dirs"],
            ignore_exts=cfg["ignore_exts"],
            max_file_bytes=cfg["max_file_mb"] * 1024 * 1024,
            extract_options=extract_options_from_config(cfg))
        print(f"索引完成：{stats['root']} 共 {stats['total']} 个文件，"
              f"本次更新 {stats['updated']}，未变化跳过 "
              f"{stats['skipped_unchanged']}，移除失效 {stats['removed']}")
    if args.search:
        cfg = load_config()
        searcher = Searcher(idx.all_files(), options=cfg)
        results, q = searcher.search(
            args.search, limit=args.limit or cfg["result_limit"],
            min_relevance=cfg["min_relevance"],
            category_filter=cfg["default_category"])
        print(f"查询：{args.search}"
              + (f"（类型意图：{q['category']}）" if q["category"] else "")
              + (f"（时间意图：{q['time'][2]}）" if q["time"] else ""))
        if not results:
            print("没有找到。先用 --index <文件夹> 建索引，或换个描述试试。")
            return
        for i, r in enumerate(results, 1):
            mtime = datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d")
            print(f"{i}. [{r['relevance']:3d}%] {r['name']}  ({mtime})")
            print(f"   {r['path']}")
            print(f"   {r['snippet']}")


# ------------------------------------------------------------------ GUI
# 设计 token（v0.2.0，frontend-design + ui-ux-pro-max）
# 方向：像素蛙的档案柜——扁平、无渐变无阴影，胆量只花在像素蛙与蛙黄上
C_BG = "#E9F0E4"        # 塘边浅绿（背景）
C_CARD = "#FFFFFF"      # 档案卡白（卡片）
C_TEAL = "#0B3D39"      # 深塘青（主色/顶栏）
C_TEAL2 = "#14524B"     # 深塘青·亮（hover）
C_GREEN = "#5C7A5E"     # 苔藓绿（次级/边框强调）
C_YELLOW = "#FFC93C"    # 蛙小满黄（唯一强调色，CTA）
C_AMBER = "#B45309"     # 琥珀（相关度，取自 ui-ux-pro-max 推荐并加深保对比度）
C_INK = "#16211C"       # 墨绿黑（正文，对比度 >12:1）
C_SUB = "#46584D"       # 次级文字（对比度 >7:1）
C_LINE = "#CBD8C4"      # 分隔线
C_SEL = "#FCE9B8"       # 选中态（蛙黄浅 tint）
FONT = "Microsoft YaHei UI"


def _round_rect(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r,
           x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
           x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    idx = Index()
    cfg = load_config()
    script_dir = os.path.dirname(os.path.abspath(__file__))
    first_run = not cfg["folders"]
    if first_run:
        # 首次无配置：只预索引自带 demo，不擅自全盘扫描
        cfg["folders"] = [os.path.join(script_dir, "demo")]
    everything_info = detect_everything()
    state = {"searcher": None, "results": [], "debounce": None,
             "indexing": False, "phase": "preindex", "indexed": 0,
             "indexer": None}

    root = tk.Tk()
    root.title(f"蛙找 WaFind v{VERSION} —— 描述一句，找到文件")
    root.geometry("1020x680")
    root.minsize(820, 540)
    root.configure(bg=C_BG)
    # 高 DPI 意识：按屏幕 DPI 调整缩放
    try:
        dpi = root.winfo_fpixels("1i")
        root.tk.call("tk", "scaling", max(1.0, dpi / 72.0))
    except tk.TclError:
        pass

    style = ttk.Style()
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("Wa.Treeview", background=C_CARD, fieldbackground=C_CARD,
                    foreground=C_INK, rowheight=38, borderwidth=0,
                    font=(FONT, 10))
    style.configure("Wa.Treeview.Heading", background=C_TEAL,
                    foreground="white", font=(FONT, 10, "bold"),
                    relief="flat", padding=(8, 8))
    style.map("Wa.Treeview.Heading", background=[("active", C_TEAL2)])
    style.map("Wa.Treeview", background=[("selected", C_SEL)],
              foreground=[("selected", C_INK)])
    style.configure("Wa.Horizontal.TProgressbar", troughcolor=C_LINE,
                    background=C_GREEN, borderwidth=0, thickness=8)
    style.configure("Wa.Vertical.TScrollbar", troughcolor=C_BG,
                    background="#C4D8BC", borderwidth=0, arrowsize=12)

    # ---------------- 顶部品牌区 ----------------
    header = tk.Canvas(root, height=96, bg=C_TEAL, highlightthickness=0)
    header.pack(fill="x")

    def draw_header(event=None):
        w = header.winfo_width()
        header.delete("all")
        # 扁平深塘青 + 档案柜像素格纹（无渐变，ui-ux-pro-max Flat Design）
        header.create_rectangle(0, 0, w, 96, fill=C_TEAL, outline="")
        for gx in range(w - 260, w, 14):
            for gy in range(8, 96, 14):
                if (gx // 14 + gy // 14) % 3 == 0:
                    header.create_rectangle(gx, gy, gx + 6, gy + 6,
                                            fill="#14524B", outline="")
        header.create_rectangle(0, 92, w, 96, fill=C_YELLOW, outline="")
        # 像素蛙（方块拼：黄身、黑耳机、白肚皮）
        fx, fy, s = 24, 14, 9
        px = [(2, 0), (3, 0), (4, 0), (5, 0), (6, 0),          # 耳机梁
              (1, 1), (7, 1), (1, 2), (7, 2), (1, 3), (7, 3),  # 耳罩
              (2, 1), (3, 1), (4, 1), (5, 1), (6, 1),
              (2, 2), (3, 2), (4, 2), (5, 2), (6, 2),
              (2, 3), (3, 3), (4, 3), (5, 3), (6, 3),
              (2, 4), (3, 4), (4, 4), (5, 4), (6, 4),
              (1, 5), (2, 5), (3, 5), (4, 5), (5, 5), (6, 5), (7, 5),
              (1, 6), (2, 6), (6, 6), (7, 6),
              (1, 7), (2, 7), (6, 7), (7, 7)]
        for gx, gy in px:
            color = "#222222" if gy == 0 or gx in (1, 7) and gy <= 3 \
                else "#FFD93B"
            header.create_rectangle(fx + gx * s, fy + gy * s,
                                    fx + (gx + 1) * s, fy + (gy + 1) * s,
                                    fill=color, outline="")
        for ex in (3, 5):  # 眼睛
            header.create_rectangle(fx + ex * s, fy + 2 * s,
                                    fx + (ex + 1) * s, fy + 3 * s,
                                    fill="#222222", outline="")
        for gx in (3, 4, 5):  # 白肚皮
            for gy in (6, 7):
                header.create_rectangle(fx + gx * s, fy + gy * s,
                                        fx + (gx + 1) * s,
                                        fy + (gy + 1) * s,
                                        fill="#FFF6E0", outline="")
        header.create_text(118, 30, anchor="w", text="蛙找 WaFind",
                           fill="white", font=(FONT, 24, "bold"))
        header.create_text(120, 64, anchor="w",
                           text="描述一句，找到文件。全本地，不联网",
                           fill="#BFE3D8", font=(FONT, 11))
        header.create_text(w - 24, 78, anchor="e",
                           text=f"v{VERSION}", fill="#8FC7B8",
                           font=(FONT, 9))
    header.bind("<Configure>", draw_header)

    # ---------------- 搜索卡片 ----------------
    card = tk.Frame(root, bg=C_CARD, highlightbackground=C_LINE,
                    highlightthickness=1)
    card.pack(fill="x", padx=18, pady=(16, 10))
    inner = tk.Frame(card, bg=C_CARD)
    inner.pack(fill="x", padx=16, pady=14)

    search_row = tk.Frame(inner, bg=C_CARD)
    search_row.pack(fill="x")
    # 圆角感搜索框：Canvas 底 + 内嵌 Entry
    box = tk.Canvas(search_row, height=52, bg=C_CARD,
                    highlightthickness=0)
    box.pack(side="left", fill="x", expand=True)
    query_var = tk.StringVar()
    entry = tk.Entry(box, textvariable=query_var, font=(FONT, 14),
                     relief="flat", bg="#F6FAF2", fg=C_INK,
                     insertbackground=C_TEAL)
    entry_win = box.create_window(18, 26, anchor="w", window=entry)

    focus_state = {"on": False}

    def draw_box(event=None):
        w = box.winfo_width()
        box.delete("bg")
        # 可见焦点环（ui-ux-pro-max 焦点态规则）：聚焦时深青 3px
        _round_rect(box, 2, 3, w - 2, 49, 14, fill="#F6FAF2",
                    outline=C_TEAL if focus_state["on"] else C_GREEN,
                    width=3 if focus_state["on"] else 2, tags="bg")
        box.itemconfigure(entry_win, width=max(80, w - 40))
        box.tag_lower("bg")
    box.bind("<Configure>", draw_box)
    entry.bind("<FocusIn>", lambda e: (focus_state.update(on=True),
                                       draw_box()))
    entry.bind("<FocusOut>", lambda e: (focus_state.update(on=False),
                                        draw_box()))
    box.bind("<Button-1>", lambda e: entry.focus_set())

    btn = tk.Canvas(search_row, width=128, height=52, bg=C_CARD,
                    highlightthickness=0, cursor="hand2")
    btn.pack(side="left", padx=(12, 0))

    def draw_btn(hover=False):
        btn.delete("all")
        _round_rect(btn, 2, 3, 126, 49, 14,
                    fill="#FFD35C" if hover else C_YELLOW, outline="")
        btn.create_text(64, 27, text="找文件", fill="#4A3600",
                        font=(FONT, 13, "bold"))
    draw_btn()
    btn.bind("<Enter>", lambda e: draw_btn(True))
    btn.bind("<Leave>", lambda e: draw_btn(False))
    btn.bind("<Button-1>", lambda e: do_search())

    # 示例 chips
    chips_row = tk.Frame(inner, bg=C_CARD)
    chips_row.pack(fill="x", pady=(12, 0))
    tk.Label(chips_row, text="试试：", bg=C_CARD, fg=C_SUB,
             font=(FONT, 10)).pack(side="left")
    for text in ("上个月海岸的图片", "讲额度的文档", "音乐小组件的说明",
                 "昨天的表格"):
        chip = tk.Label(chips_row, text=text, bg="#EAF4E2", fg=C_TEAL,
                        font=(FONT, 10), padx=12, pady=7, cursor="hand2", takefocus=True)
        chip.pack(side="left", padx=(0, 8))
        chip.bind("<Enter>", lambda e, c=chip: c.config(bg="#D8EDC8"))
        chip.bind("<Leave>", lambda e, c=chip: c.config(bg="#EAF4E2"))
        chip.bind("<Button-1>", lambda e, t=text: (
            query_var.set(t), do_search()))
        chip.bind("<Return>", lambda e, t=text: (
            query_var.set(t), do_search()))

    # 索引行
    idx_row = tk.Frame(inner, bg=C_CARD)
    idx_row.pack(fill="x", pady=(12, 0))
    folder_btn = tk.Label(idx_row, text="添加文件夹（后台预索引）", bg=C_TEAL,
                          fg="white", font=(FONT, 10, "bold"), padx=14,
                          pady=10, cursor="hand2", takefocus=True)
    folder_btn.pack(side="left")
    folder_btn.bind("<Enter>", lambda e: folder_btn.config(bg=C_TEAL2))
    folder_btn.bind("<Leave>", lambda e: folder_btn.config(bg=C_TEAL))
    folder_btn.bind("<Button-1>", lambda e: pick_folder())
    status_var = tk.StringVar()
    tk.Label(idx_row, textvariable=status_var, bg=C_CARD, fg=C_SUB,
             font=(FONT, 10)).pack(side="left", padx=12)
    progress = ttk.Progressbar(idx_row, style="Wa.Horizontal.TProgressbar",
                               mode="determinate", length=220)
    watch_var = tk.BooleanVar(value=bool(cfg["watch_enabled"]))
    tk.Checkbutton(idx_row, text="后台监听", variable=watch_var,
                   bg=C_CARD, fg=C_TEAL, font=(FONT, 10),
                   activebackground=C_CARD, selectcolor=C_CARD,
                   command=lambda: toggle_watch()).pack(side="right")
    everything_var = tk.BooleanVar(
        value=bool(cfg["everything_enabled"]) and everything_info["found"])
    ev_cb = tk.Checkbutton(
        idx_row, text="Everything 补充", variable=everything_var,
        bg=C_CARD, fg=C_TEAL, font=(FONT, 10), activebackground=C_CARD,
        selectcolor=C_CARD,
        state="normal" if everything_info["found"] else "disabled",
        command=lambda: save_cfg())
    ev_cb.pack(side="right", padx=(0, 10))

    # ---------------- 结果区 ----------------
    result_head = tk.Frame(root, bg=C_BG)
    result_head.pack(fill="x", padx=18)
    count_var = tk.StringVar(value="还没有搜索")
    tk.Label(result_head, textvariable=count_var, bg=C_BG, fg=C_TEAL,
             font=(FONT, 11, "bold")).pack(side="left")
    tk.Label(result_head, text="双击打开文件 · 右键更多操作", bg=C_BG,
             fg=C_SUB, font=(FONT, 9)).pack(side="right")

    table_wrap = tk.Frame(root, bg=C_CARD, highlightbackground=C_LINE,
                          highlightthickness=1)
    table_wrap.pack(fill="both", expand=True, padx=18, pady=(6, 10))
    cols = ("name", "relevance", "mtime", "path")
    tree = ttk.Treeview(table_wrap, columns=cols, show="headings",
                        style="Wa.Treeview", height=12)
    tree.heading("name", text="文件名")
    tree.heading("relevance", text="相关度")
    tree.heading("mtime", text="修改时间")
    tree.heading("path", text="路径")
    tree.column("name", width=280, minwidth=160)
    tree.column("relevance", width=150, minwidth=110, anchor="center")
    tree.column("mtime", width=110, minwidth=90, anchor="center")
    tree.column("path", width=460, minwidth=200)
    tree.tag_configure("even", background="#FFFFFF")
    tree.tag_configure("odd", background="#F4F9EF")
    tree.tag_configure("hot", foreground=C_TEAL)
    scroll = ttk.Scrollbar(table_wrap, orient="vertical",
                           style="Wa.Vertical.TScrollbar",
                           command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")

    # 空状态提示（覆盖在表格上方，搜索后隐藏）
    empty = tk.Label(table_wrap,
                     text="还没有结果\n\n蛙找正在后台预读盘，"
                          "在上面描述一句，或点一个示例词试试",
                     bg=C_CARD, fg=C_SUB, font=(FONT, 12), justify="center")
    empty.place(relx=0.5, rely=0.45, anchor="center")

    # 摘要卡片
    snippet_wrap = tk.Frame(root, bg=C_CARD, highlightbackground=C_LINE,
                            highlightthickness=1)
    snippet_wrap.pack(fill="x", padx=18, pady=(0, 14))
    snippet = tk.Text(snippet_wrap, height=4, wrap="word", state="disabled",
                      font=(FONT, 10), bg=C_CARD, fg=C_INK, relief="flat",
                      padx=14, pady=10)
    snippet.pack(fill="x")

    # 底部状态栏：预索引进度 / 已索引数 / 上次更新 / 监听状态
    status_bar = tk.Frame(root, bg=C_TEAL)
    status_bar.pack(fill="x", side="bottom")
    bar_var = tk.StringVar(value="预读盘建索引中…")
    tk.Label(status_bar, textvariable=bar_var, bg=C_TEAL, fg="#D9F2E6",
             font=(FONT, 9), padx=14, pady=6).pack(side="left")
    tk.Label(status_bar, text=everything_info["hint"], bg=C_TEAL,
             fg="#8FC7B8", font=(FONT, 9), padx=14, pady=6).pack(side="right")

    # ---------------- 逻辑 ----------------
    def save_cfg():
        cfg["watch_enabled"] = bool(watch_var.get())
        cfg["everything_enabled"] = bool(everything_var.get())
        save_config(cfg)

    def refresh_status():
        n = idx.count()
        state["indexed"] = n
        if state["phase"] == "preindex":
            status_var.set(f"预读中，已可搜 {n} 个文件")
        elif n:
            status_var.set(f"已索引 {n} 个文件"
                           f"（{len(cfg['folders'])} 个文件夹，搜索秒出）")
        else:
            status_var.set("还没有索引，点「添加文件夹」开始预读")

    def on_index_status(st):
        # 后台线程回调 -> 切回主线程更新状态栏，并刷新内存搜索器
        def apply():
            state["phase"] = st["phase"]
            if st["indexed"] != state["indexed"] or st["updated"]:
                state["searcher"] = Searcher(idx.all_files(), options=cfg)
            refresh_status()
            last = st["last_update"]
            last_txt = (datetime.fromtimestamp(last).strftime("%H:%M:%S")
                        if last else "—")
            phase_txt = {"preindex": "预读盘中", "watching": "监听中",
                         "paused": "监听已暂停", "stopped": "已停止",
                         "idle": "待机"}.get(st["phase"], st["phase"])
            mode_txt = "事件监听" if st["watch_mode"] == "watchdog" \
                else f"轮询 {cfg['poll_interval']} 秒"
            bar_var.set(f"{phase_txt}（{mode_txt}） · 已索引 "
                        f"{st['indexed']} 个文件 · 上次更新 {last_txt}"
                        + (f" · {st['message']}" if st["message"] else ""))
            if st["phase"] == "preindex":
                progress.pack(side="right", padx=(0, 10))
                progress.configure(mode="indeterminate")
                progress.start(12)
            else:
                progress.stop()
                progress.pack_forget()
        root.after(0, apply)

    def toggle_watch():
        save_cfg()
        indexer = state["indexer"]
        if indexer is None:
            return
        if watch_var.get():
            indexer.resume()
        else:
            indexer.pause()

    def set_snippet(text):
        snippet.config(state="normal")
        snippet.delete("1.0", "end")
        snippet.insert("1.0", text)
        snippet.config(state="disabled")

    def pick_folder():
        folder = filedialog.askdirectory(
            title="选择要预索引的文件夹（可多次添加）")
        if not folder:
            return
        folder = os.path.abspath(folder)
        if folder not in cfg["folders"]:
            cfg["folders"].append(folder)
            save_cfg()
        state["phase"] = "preindex"
        refresh_status()
        if state["indexer"] is not None:
            state["indexer"].set_folders(cfg["folders"])

    def relevance_bar(pct):
        filled = max(1, round(pct / 10))
        return "█" * filled + "░" * (10 - filled) + f" {pct}%"

    def do_search():
        query = query_var.get().strip()
        if not query:
            return
        # 搜索只查已建索引，预读未完成也能先搜已完成部分
        if state["searcher"] is None:
            state["searcher"] = Searcher(idx.all_files(), options=cfg)
        results, q = state["searcher"].search(query)
        if everything_var.get() and everything_info["found"]:
            seen_paths = {r["path"] for r in results}
            extra = [r for r in everything_search(
                query, es_path=everything_info["path"])
                if r["path"] not in seen_paths]
            results = results + extra[:10]
        state["results"] = results
        for row in tree.get_children():
            tree.delete(row)
        for i, r in enumerate(results):
            tags = ["even" if i % 2 == 0 else "odd"]
            if r["relevance"] >= 60:
                tags.append("hot")
            tree.insert("", "end", iid=str(i), tags=tags, values=(
                r["name"], relevance_bar(r["relevance"]),
                datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d"),
                r["path"]))
        empty.place_forget() if results else empty.place(
            relx=0.5, rely=0.45, anchor="center")
        hint = ""
        if q["category"] or q["time"]:
            bits = []
            if q["time"]:
                bits.append(f"时间：{q['time'][2]}")
            if q["category"]:
                bits.append(f"类型：{q['category']}")
            hint = " · " + "，".join(bits)
        pre_hint = (f"（预读中，已可搜 {idx.count()} 个文件）"
                    if state["phase"] == "preindex" else "")
        count_var.set(f"找到 {len(results)} 个结果{hint}{pre_hint}"
                      if results else f"没找到结果{pre_hint}")
        set_snippet("双击打开文件，右键可打开所在文件夹 / 复制路径。"
                    if results else
                    "没找到。可以试试：只说类型（「图片」「表格」）、"
                    "只说时间（「昨天的」），或点「添加文件夹」"
                    "把文件所在文件夹加入预索引。")

    def on_key(event):
        if event.keysym == "Return":
            do_search()
            return
        # 输入防抖自动搜索
        if state["debounce"]:
            root.after_cancel(state["debounce"])
        if len(query_var.get().strip()) >= 2:
            state["debounce"] = root.after(450, do_search)
    entry.bind("<KeyRelease>", on_key)

    def selected_result():
        sel = tree.selection()
        if not sel:
            return None
        return state["results"][int(sel[0])]

    def on_select(event):
        r = selected_result()
        if r:
            set_snippet(f"{r['name']}（相关度 {r['relevance']}%）\n"
                        f"{r['path']}\n{r['snippet']}")

    tree.bind("<<TreeviewSelect>>", on_select)
    tree.bind("<Double-1>", lambda e: selected_result()
              and open_file(selected_result()["path"]))

    menu = tk.Menu(root, tearoff=0, font=(FONT, 10),
                   bg=C_CARD, fg=C_INK, activebackground=C_SEL,
                   activeforeground=C_TEAL)

    def on_right(event):
        row = tree.identify_row(event.y)
        if not row:
            return
        tree.selection_set(row)
        r = selected_result()
        menu.delete(0, "end")
        menu.add_command(label="打开文件",
                         command=lambda: open_file(r["path"]))
        menu.add_command(label="打开所在文件夹",
                         command=lambda: open_folder_of(r["path"]))
        menu.add_command(label="复制路径",
                         command=lambda: (root.clipboard_clear(),
                                          root.clipboard_append(r["path"])))
        menu.tk_popup(event.x_root, event.y_root)

    tree.bind("<Button-3>", on_right)
    tree.bind("<Button-2>", on_right)

    root.bind("<Control-k>", lambda e: (entry.focus_set(),
                                        entry.select_range(0, "end")))
    root.bind("<Escape>", lambda e: (query_var.set(""),
                                     entry.focus_set()))
    tree.bind("<Return>", lambda e: selected_result()
              and open_file(selected_result()["path"]))
    root.bind("<Control-k>", lambda e: (entry.focus_set(),
                                        entry.select_range(0, "end")))
    root.bind("<Escape>", lambda e: (query_var.set(""),
                                     entry.focus_set()))
    tree.bind("<Return>", lambda e: selected_result()
              and open_file(selected_result()["path"]))
    refresh_status()
    if first_run:
        set_snippet("首次启动：蛙找先在后台预索引自带 demo 文件夹，"
                    "不会擅自全盘扫描。点「添加文件夹」把你的文档、"
                    "桌面等文件夹加进来，下次启动会自动预读。"
                    "全本地运行，不联网、不需要 API Key。")
    else:
        set_snippet("蛙找已在后台预读盘建索引，搜索只查已建索引、"
                    "输入即出结果。全本地运行，不联网、不需要 API Key。")
    indexer = BackgroundIndexer(
        idx, cfg["folders"], poll_interval=cfg["poll_interval"],
        on_status=on_index_status, auto_preindex=cfg["auto_preindex"],
        ignore_dirs=cfg["ignore_dirs"], ignore_exts=cfg["ignore_exts"],
        max_file_mb=cfg["max_file_mb"],
        extract_options=extract_options_from_config(cfg))
    state["indexer"] = indexer
    if not cfg["watch_enabled"]:
        indexer.pause()
    indexer.start()
    root.protocol("WM_DELETE_WINDOW",
                  lambda: (indexer.stop(), root.destroy()))
    entry.focus_set()
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description="蛙找 WaFind 本地语义找文件")
    parser.add_argument("--index", metavar="文件夹", help="索引一个文件夹")
    parser.add_argument("--search", metavar="描述", help="按自然语言描述搜索")
    parser.add_argument("--limit", type=int, default=None,
                        help="结果条数（默认用设置里的每页结果数）")
    parser.add_argument("--preindex", action="store_true",
                        help="按配置预读盘建索引（无配置时用 demo）")
    parser.add_argument("--everything-check", action="store_true",
                        help="探测可选插件 Everything 是否可用")
    parser.add_argument("--tk", action="store_true",
                        help="用旧版 tkinter 界面（备用，零依赖）")
    parser.add_argument("--version", action="version",
                        version=f"WaFind {VERSION}")
    args = parser.parse_args()
    if args.index or args.search or args.preindex or args.everything_check:
        cli(args)
    elif args.tk:
        gui()
    else:
        try:
            from wa_find_qt import main as qt_main
            sys.exit(qt_main())
        except ImportError:
            print("未安装 PySide6，回退到 tkinter 界面。"
                  "装新版界面：pip install PySide6-Essentials")
            gui()


if __name__ == "__main__":
    main()
