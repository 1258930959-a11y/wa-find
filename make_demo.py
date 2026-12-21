#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成演示文件夹 demo/，并把文件修改时间设成有区分度的时间，
方便演示「上个月海岸的图片」这类带时间词的搜索。"""
import os
import struct
import time
import zlib
from datetime import datetime, timedelta

DEMO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo")


def write_png(path, w, h, rgb_top, rgb_bottom):
    """用标准库写一张渐变 PNG（占位图，不依赖 PIL）。"""
    rows = []
    for y in range(h):
        t = y / max(h - 1, 1)
        r = int(rgb_top[0] + (rgb_bottom[0] - rgb_top[0]) * t)
        g = int(rgb_top[1] + (rgb_bottom[1] - rgb_top[1]) * t)
        b = int(rgb_top[2] + (rgb_bottom[2] - rgb_top[2]) * t)
        rows.append(b"\x00" + bytes([r, g, b]) * w)
    raw = b"".join(rows)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def set_mtime(path, dt):
    ts = dt.timestamp()
    os.utime(path, (ts, ts))


def main():
    os.makedirs(DEMO, exist_ok=True)
    now = datetime.now()
    last_month = (now.replace(day=1) - timedelta(days=1)).replace(day=15)

    files = []

    # 1) 海岸图片（上个月）——「上个月海岸的图片」应排第一
    p = os.path.join(DEMO, "欧洲北部海岸悬崖.png")
    write_png(p, 1920, 1080, (135, 190, 220), (30, 90, 130))
    set_mtime(p, last_month)
    files.append(p)

    # 2) 另一张图片（今天，城市夜景）——干扰项
    p = os.path.join(DEMO, "城市夜景截图.png")
    write_png(p, 1280, 720, (20, 20, 60), (90, 40, 110))
    set_mtime(p, now)
    files.append(p)

    # 3) 额度文档——「讲额度的文档」应排第一
    p = os.path.join(DEMO, "Muse额度使用记录.md")
    with open(p, "w", encoding="utf-8") as f:
        f.write("# Muse 额度使用记录\n\n"
                "本周免费额度剩余约 43%，12 月 25 日重置。\n"
                "额度主要花在生成视频和每日选题搜集上。\n"
                "省额度计划：选题从 5 个减到 3 个，图片视频先备脚本再生成。\n"
                "额度条小组件会实时显示剩余百分比，避免超支。\n")
    set_mtime(p, now - timedelta(days=2))
    files.append(p)

    # 4) 音乐小组件说明——「音乐小组件的说明」应排第一
    p = os.path.join(DEMO, "windows-music-widget-说明.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write("Windows 桌面音乐小组件使用说明\n\n"
                "Apple Music 在 Windows 上不提供专辑封面，"
                "本小组件用五源并行补封面：QQ音乐、酷狗、网易云、Deezer、iTunes。\n"
                "背景色跟随专辑主色，收藏按钮支持 Apple Music、汽水音乐、Spotify。\n"
                "已开源到 GitHub，版本 v2.3.2。\n")
    set_mtime(p, now - timedelta(days=5))
    files.append(p)

    # 5) 账单表格（csv）——「昨天的表格」干扰/命中项
    p = os.path.join(DEMO, "本月账单.csv")
    with open(p, "w", encoding="utf-8") as f:
        f.write("日期,项目,金额\n2026-12-18,云服务器,29\n"
                "2026-12-19,B站改名硬币,6\n2026-12-20,域名续费,55\n")
    set_mtime(p, now - timedelta(days=1))
    files.append(p)

    # 6) 代码文件
    p = os.path.join(DEMO, "quota_bar.py")
    with open(p, "w", encoding="utf-8") as f:
        f.write("# 桌面额度条：读取 quota.json 并在右下角置顶显示剩余百分比\n"
                "import json\n\n"
                "def load_quota():\n"
                "    with open('quota.json', encoding='utf-8') as f:\n"
                "        return json.load(f)['remaining_percent']\n")
    set_mtime(p, now - timedelta(days=3))
    files.append(p)

    # 7) 无关文档（干扰项）
    p = os.path.join(DEMO, "会议纪要-产品评审.md")
    with open(p, "w", encoding="utf-8") as f:
        f.write("# 产品评审会议纪要\n\n讨论了新版首页改版方案和上线排期，"
                "下周三前给出设计稿。\n")
    set_mtime(p, now - timedelta(days=1))
    files.append(p)

    print(f"demo 文件夹已生成：{DEMO}（{len(files)} 个文件）")
    for p in files:
        print(" -", os.path.basename(p))


if __name__ == "__main__":
    main()
