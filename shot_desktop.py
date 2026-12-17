# -*- coding: utf-8 -*-
"""桌面视口整页截图（1440 宽，默认一屏一张；长页面自动分段）
用法：python shot_desktop.py <html文件> <输出前缀> [视口宽] [每段高]
"""
import os
import sys
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = sys.argv[1] if len(sys.argv) > 1 else "evening.html"
PREFIX = sys.argv[2] if len(sys.argv) > 2 else "d"
W = int(sys.argv[3]) if len(sys.argv) > 3 else 1440
SEG = int(sys.argv[4]) if len(sys.argv) > 4 else 900
URL = "file:///" + os.path.join(HERE, FILE).replace("\\", "/")

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": W, "height": SEG}, device_scale_factor=1)
    pg.goto(URL)
    pg.wait_for_timeout(500)
    total = pg.evaluate("document.body.scrollHeight")
    print(f"viewport {W}  total height {total}")
    y, i = 0, 0
    while y < total and i < 8:
        pg.evaluate(f"window.scrollTo(0,{y})")
        pg.wait_for_timeout(250)
        path = os.path.join(HERE, f"{PREFIX}_{i}.png")
        pg.screenshot(path=path)
        print(f"  {PREFIX}_{i}.png  y={y}")
        y += SEG
        i += 1
    b.close()
