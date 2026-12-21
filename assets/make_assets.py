#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成蛙找的头像与图标（纯标准库，不依赖 PIL）。

仓库里不存放二进制图片，运行本脚本会在 assets/ 下生成：
- frog.png   像素蛙头像（黄色圆肚子、戴耳机，512x512）
- wafind.ico Windows 图标（内嵌 PNG，256x256）

build_exe.bat 会在打包前自动运行本脚本；源码运行时头像缺失
界面会退化为黄色圆圈，不影响使用。
"""
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))

# 16x16 像素蛙：. 透明  Y 蛙黄  D 深塘青(耳机)  K 黑  W 白  P 粉
PIXELS = [
    "................",
    ".....DDDDDD.....",
    "...DD......DD...",
    "..D..........D..",
    "..D.YY....YY.D..",
    ".DDYYYYYYYYYYDD.",
    ".DYYYYYYYYYYYYD.",
    ".DYWWKYYYYKWWYD.",
    ".DYWWKYYYYKWWYD.",
    ".DYYYYYYYYYYYYD.",
    "..DYYPPYYPPYYD..",
    "..DYYYYKKYYYYD..",
    "...YYYYYYYYYY...",
    "..YYYYYYYYYYYY..",
    "..YYYYYYYYYYYY..",
    "...YYYYYYYYYY...",
]
COLORS = {
    ".": (233, 240, 228),   # 塘边浅绿底
    "Y": (255, 201, 60),    # 蛙小满黄
    "D": (11, 61, 57),      # 深塘青
    "K": (22, 33, 28),      # 墨绿黑
    "W": (255, 255, 255),
    "P": (244, 164, 164),
}


def png_bytes(size):
    scale = size // 16
    rows = []
    for row in PIXELS:
        line = b"\x00" + b"".join(bytes(COLORS[ch]) * scale for ch in row)
        rows.extend([line] * scale)
    raw = b"".join(rows)

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def ico_bytes(png, size=256):
    # Vista+ ICO：单条目内嵌 PNG
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32,
                        len(png), len(header) + 16)
    return header + entry + png


def main():
    with open(os.path.join(HERE, "frog.png"), "wb") as f:
        f.write(png_bytes(512))
    with open(os.path.join(HERE, "wafind.ico"), "wb") as f:
        f.write(ico_bytes(png_bytes(256)))
    print("已生成 assets/frog.png 与 assets/wafind.ico")


if __name__ == "__main__":
    main()
