#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交易日判据（纯标准库，无第三方依赖）

用途
----
晚报每天 20:30 由 Cloudflare Worker 触发。Worker 的 weekdays 已挡掉周末，
但挡不住「周一~周五的法定假日」（如 2027-01-01 元旦周五）——那天晚报照样跑了，
拿 12-31 的旧数据生成了一篇「2027-01-01 的晚报」。本模块提供门控判据。

判据来源（与项目内 xiaoxu-fear / qiugecaozuo 的假期表同源，已双源核实）
------------------------------------------------------------------------
国务院办公厅《关于2026年部分节假日安排的通知》《关于2027年部分节假日安排的通知》。

判据
----
① 周六/周日 → 非交易日（A股周末从不交易，调休上班的周末也不开市）
② 落在内置法定假期表 → 非交易日
③ 其余 → 交易日

⚠️ 只覆盖 2026、2027 两个年度。每年 11 月国务院公布次年放假安排后，需补下一年。
   缺年度的后果：该年法定假日会被误判成交易日（2027-01-01 事故的根因）。
"""
import datetime

# 内置法定假期表（区间含首尾）。来源：国务院办公厅放假通知
HOLIDAYS = [
    # ---- 2026（国办发明电〔2025〕7 号，2025-11-04）----
    ("2026-01-01", "2026-01-03", "元旦"),
    ("2026-02-15", "2026-02-23", "春节"),
    ("2026-04-04", "2026-04-06", "清明"),
    ("2026-05-01", "2026-05-05", "劳动节"),
    ("2026-06-19", "2026-06-21", "端午"),
    ("2026-09-25", "2026-09-27", "中秋"),
    ("2026-10-01", "2026-10-07", "国庆"),
    # ---- 2027（国办发明电，2026-11-05）----
    ("2027-01-01", "2027-01-03", "元旦"),
    ("2027-02-05", "2027-02-13", "春节"),
    ("2027-04-03", "2027-04-05", "清明"),
    ("2027-05-01", "2027-05-05", "劳动节"),
    ("2027-06-09", "2027-06-09", "端午"),
    ("2027-09-15", "2027-09-15", "中秋"),
    ("2027-10-01", "2027-10-07", "国庆"),
]

# 展开成日期集合，判据 O(1)
_HOLIDAY_DAYS = {}
for _a, _b, _name in HOLIDAYS:
    _cur = datetime.date.fromisoformat(_a)
    _end = datetime.date.fromisoformat(_b)
    while _cur <= _end:
        _HOLIDAY_DAYS[_cur.isoformat()] = _name
        _cur += datetime.timedelta(days=1)

# 覆盖年度（用于"超出范围"提醒——否则新年度会被静默当作全是交易日）
COVERED_YEARS = {int(h[0][:4]) for h in HOLIDAYS}


def _norm(d):
    """接受 'YYYY-MM-DD' / date / datetime / None（北京今天）→ 'YYYY-MM-DD'"""
    if d is None:
        d = datetime.datetime.now(
            datetime.timezone(datetime.timedelta(hours=8))).date()
    if isinstance(d, datetime.datetime):
        d = d.date()
    if isinstance(d, datetime.date):
        return d.isoformat()
    return str(d)[:10]


def is_trade_day(d=None):
    """A 股交易日？"""
    s = _norm(d)
    dt = datetime.date.fromisoformat(s)
    if dt.weekday() >= 5:          # 周末（含调休上班日——交易所一律休市）
        return False
    return s not in _HOLIDAY_DAYS


def holiday_name(d=None):
    """若该日是法定假日，返回假日名（如 '元旦'）；否则 None。"""
    return _HOLIDAY_DAYS.get(_norm(d))


def year_covered(y):
    """该年度是否有内置假期表（False 说明表待补，门控会退化成「只看周几」）"""
    return int(y) in COVERED_YEARS


if __name__ == "__main__":
    import sys
    for _x in (sys.argv[1:] or ["2026-12-31", "2027-01-01", "2027-01-02"]):
        _n = holiday_name(_x)
        print(f"{_x}  {'交易日' if is_trade_day(_x) else '非交易日'}"
              + (f"（{_n}）" if _n else ""))
