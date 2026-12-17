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

# 数字自检未通过时，页面会出现 faultbar —— 那不算结构错误，
# 但要在报告里显式提一句（避免"能打开=一切正常"的错觉）。
has_fault = 'class="faultbar"' in h

checks = {
    "三段骨架（状态条/指标带/双栏/源站条）": all(
        k in h for k in ('class="statusbar"', 'class="kpis"', 'col-l"',
                         'col-r"', 'class="sources"')),
    "无 emoji 作结构图标": not re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", h),
    "有源站直达按钮（≥6）": h.count('class="src"') >= 6,
    "有区块跳转来源（≥4 个 ↗）": h.count("↗") >= 4,
    # 2026-12-17 修复：右上角跳转必须是真的 <a>，曾误写成纯文本导致点不动
    "右上角跳转是可点链接（≥6 个）": h.count('class="srcjump"') >= 6,
    "无不可点的纯文本 ↗（stamp 里）": not re.search(
        r'<span class="stamp">[^<]*↗', h),
    "有数据日期说明": ("数据缺失" in h or "class=\"stale\"" in h
                  or "statusbar" in h),
    "有指标带（≥4 格）": h.count('class="kpi') >= 4,
    "持仓提醒已渲染": ('class="hrow"' in h),
    "无残留旧类名": not any(k in h for k in ('class="metric', 'class="sec-h"',
                                          'class="wrap"', "<footer")),
    "无未替换占位符": "{" not in re.sub(r"<style[\s\S]*?</style>|<script[\s\S]*?</script>", "", h),
}

bad = [k for k, v in checks.items() if not v]
for k, v in checks.items():
    print(("  [OK]   " if v else "  [FAIL] ") + k)
print(f"\n{len(checks) - len(bad)} 通过 / {len(bad)} 失败")
if has_fault:
    print("  [NOTE] 页面含 faultbar：本次有降级/自检未通过，详情见页面底部")
sys.exit(1 if bad else 0)
