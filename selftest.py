# -*- coding: utf-8 -*-
"""离线自测：去重 / 数字校验 / 单位换算"""
import sys

sys.path.insert(0, ".")
import build_evening as B   # noqa: E402

ok, fail = 0, 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [PASS] {name}")
    else:
        fail += 1
        print(f"  [FAIL] {name} {extra}")


print("[1] AI 同事件去重")
items = [
    {"titleCn": "刚刚，Claude 又解决了一个世纪数学难题，发现希尔伯特空间不变子空间问题反例",
     "level": "top", "score": {"rel": 9, "info": 9}, "summary": "A"},
    {"titleCn": "AI改写数学史，Claude再破世纪难题，证伪不变子空间问题",
     "level": "top", "score": {"rel": 9, "info": 8}, "summary": "B"},
    {"titleCn": "[开源] NearSide：或许首个纯手机本地闭环的 Personal Agent（iOS / Android）",
     "level": "top", "score": {"rel": 8, "info": 9}, "summary": "C"},
    {"titleCn": "Motubrain 2.0 全家桶开源：模型、真机数据外，生数科技连训练经验都公开了",
     "level": "top", "score": {"rel": 8, "info": 8}, "summary": "D"},
]
res = B.ai_top(items, 5)
check("同一事件两条只留一条", len(res) == 3, f"got {len(res)}: {[r['title'][:12] for r in res]}")
check("不同事件不被误杀", any("NearSide" in r["title"] for r in res) and any("Motubrain" in r["title"] for r in res))

print("[2] AI 排序：top 优先、isRepeat 降权")
items2 = [
    {"titleCn": "普通条目标题甲乙丙丁", "level": "normal", "score": {"rel": 5}},
    {"titleCn": "重复条目标题戊己庚辛", "level": "top", "isRepeat": True, "score": {"rel": 9}},
    {"titleCn": "重点条目标题子丑寅卯", "level": "top", "score": {"rel": 7}},
]
res2 = B.ai_top(items2, 5)
check("非 repeat 的 top 排第一", res2[0]["title"].startswith("重点"), res2[0]["title"])

print("[3] 数字校验器")
packet = "上证 3,656.07 -0.32% 成交额 18,182.8 亿元 XXFI 33.0"
good = {"lede": ["上证 3,656.07，跌 0.32%"], "sentiment": "XXFI 33.0",
        "ai": "", "xueqiu": "", "douban": "", "watch": ""}
check("合规叙述不误报", B.verify_numbers(good, packet) == [],
      str(B.verify_numbers(good, packet)))
bad = {"lede": ["上证跌了 1.87%，成交 1.63 万亿"], "sentiment": "XXFI 22.5",
       "ai": "", "xueqiu": "", "douban": "", "watch": ""}
v = [x[0] for x in B.verify_numbers(bad, packet)]
check("编造数字被抓（1.63/22.5）", "1.63" in v and "22.5" in v, str(v))
check("千分位不被拆碎（656.07 不算违规）", "656.07" not in v, str(v))

print("[4] 单位换算")
check("pct 零值不带箭头", "—" not in B.pct(0) and "0.00%" in B.pct(0), B.pct(0))
check("pct 正值用 ▲", "▲" in B.pct(1.25), B.pct(1.25))
check("pct 负值用 ▼", "▼" in B.pct(-0.83), B.pct(-0.83))

print("[5] 交易日历门控")
import trade_calendar as TC   # noqa: E402

# 已知交易日（两个不同年份的工作日）
check("2026-12-31 是交易日", TC.is_trade_day("2026-12-31") is True)
check("2027-12-31 是交易日", TC.is_trade_day("2027-12-31") is True)
# 周末
check("2027-01-02 周六非交易日", TC.is_trade_day("2027-01-02") is False)
check("2026-12-26 周六非交易日", TC.is_trade_day("2026-12-26") is False)
# 法定假日（核心：这是 2027-01-01 事故的回归测试）
check("2027-01-01 元旦非交易日", TC.is_trade_day("2027-01-01") is False,
      f"holiday={TC.holiday_name('2027-01-01')}")
check("2027-02-05 春节非交易日", TC.is_trade_day("2027-02-05") is False)
check("2027-06-09 端午非交易日", TC.is_trade_day("2027-06-09") is False)
check("2027-10-01 国庆非交易日", TC.is_trade_day("2027-10-01") is False)
check("2026-10-01 国庆非交易日", TC.is_trade_day("2026-10-01") is False)
# 假日边界
check("假日首尾都算（2027-01-03）", TC.is_trade_day("2027-01-03") is False)
check("假日次日是交易日（2027-01-04 周一）", TC.is_trade_day("2027-01-04") is True)
# 覆盖年度
check("2026/2027 都在内置表内", TC.year_covered(2026) and TC.year_covered(2027))
check("2028 未覆盖会被识别（防静默漏判）", TC.year_covered(2028) is False)

print(f"\n结果：{ok} 通过 / {fail} 失败")
sys.exit(1 if fail else 0)
