# -*- coding: utf-8 -*-
"""手机视口分段截图（375px 宽，每段 900px）
用法：python shot.py [html文件] [输出前缀]
"""
import os
import sys
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = sys.argv[1] if len(sys.argv) > 1 else "evening.html"
PREFIX = sys.argv[2] if len(sys.argv) > 2 else "seg"
URL = "file:///" + os.path.join(HERE, FILE).replace("\\", "/")

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": 375, "height": 900}, device_scale_factor=2)
    pg.goto(URL)
    pg.wait_for_timeout(400)
    total = pg.evaluate("document.body.scrollHeight")
    print("total height", total)
    y = 0
    i = 0
    while y < total:
        pg.evaluate(f"window.scrollTo(0,{y})")
        pg.wait_for_timeout(220)
        pg.screenshot(path=os.path.join(HERE, f"{PREFIX}_{i}.png"))
        print(f"{PREFIX}_{i}.png  y={y}")
        y += 860
        i += 1
        if i >= 9:
            break
    b.close()
