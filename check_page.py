# -*- coding: utf-8 -*-
"""发布前页面自检：结构、图标规范、跳转与数据日期是否都在。
用法：python check_page.py [docs/index.html]
"""
import re
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "docs/index.html"
try:
    h = open(path, encoding="utf-8").read()
except FileNotFoundError:
    print(f"[FAIL] 找不到 {path}")
    sys.exit(1)

checks = {
    "4 个区块": h.count("<section>") == 4,
    "无 emoji 作结构图标": not re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", h),
    "有源站直达按钮": h.count('class="src"') >= 6,
    "有区块跳转链接": h.count('class="jump"') >= 3,
    "有数据日期说明": "非今日" in h or "market-live" in h,
    "有指标卡": h.count('class="metric') >= 4,
    "无未替换占位符": "{" not in re.sub(r"<style[\s\S]*?</style>|<script[\s\S]*?</script>", "", h),
}

bad = [k for k, v in checks.items() if not v]
for k, v in checks.items():
    print(("  [OK]   " if v else "  [FAIL] ") + k)
print(f"\n{len(checks) - len(bad)} 通过 / {len(bad)} 失败")
sys.exit(1 if bad else 0)
