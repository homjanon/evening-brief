#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
晚报生成器 v0.1（原型 · 本地跑）
=================================
把 7 个自建站点的当日数据汇总成一份「今日要点速览」HTML。

数据源（按取数通道）：
  直连 Pages/Worker
    - market-live     https://market-live.hellohopo.dpdns.org/api/data
    - xiaoxu-fear     https://xiaoxu-fear.hellohopo.dpdns.org/xxfi_report.json
    - douban-tracker  https://douban-tracker.hellohopo.dpdns.org/data/latest.json
    - ai-radar        https://ai-radar.hellohopo.dpdns.org/daily/<date>.json
    - xhs-heat        https://xhs-heat.hellohopo.dpdns.org/daily/<date>.json
  经 CF 代理取 GitHub raw（proxy.hellohopo.dpdns.org）
    - xiaoxu-fear     output/{bingdian,guard,ma850}_report.json
    - cmb-tracker     output/cmb_report.json + data/holdings_drawdown.json
    - xueqiu-tracker  data/latest.json
  额外直取
    - 东财 ulist.np   两市成交额（market-live 快照里没有这个字段）

用法：
  python build_evening.py                # 完整版（含 LLM 叙述）
  python build_evening.py --no-llm        # 只出数据，叙述用规则兜底
  python build_evening.py --date 2026-12-03
输出：
  evening.html / facts.json / packet.txt
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

BJ = timezone(timedelta(hours=8))
NOW = datetime.now(BJ)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
PROXY = "https://proxy.hellohopo.dpdns.org/?url="
HERE = os.path.dirname(os.path.abspath(__file__))
RAW = "https://raw.githubusercontent.com/homjanon/"

SITE = {
    "market": "https://market-live.hellohopo.dpdns.org",
    "xiaoxu": "https://xiaoxu-fear.hellohopo.dpdns.org",
    "douban": "https://douban-tracker.hellohopo.dpdns.org",
    "airadar": "https://ai-radar.hellohopo.dpdns.org",
    "xhs": "https://xhs-heat.hellohopo.dpdns.org",
}

# A股 / 港台 / 全球 / 商品 的分组（与 market-live 前端 grp 对齐）
G_A = ["上证指数", "深证成指", "创业板指", "沪深300", "科创50", "北证50",
       "红利低波", "红利低波50", "30年国债ETF", "十年国债ETF", "富时A50期指"]
G_HK = ["恒生指数", "恒生科技", "恒生国企指数", "台湾加权"]
G_GLOBAL = ["日经225", "韩国KOSPI", "德国DAX", "欧洲斯托克600", "法国CAC40",
            "英国富时100", "新加坡STI"]
G_CMDTY = ["WTI原油", "COMEX黄金", "布伦特原油", "白银", "美元指数"]
G_VALUATION = ["沪深300", "创业板指", "科创50", "恒生科技", "中证红利低波",
               "纳指100", "标普500", "中证银行"]

DEGRADED = []   # 收集失败项，进页面「数据说明」


# ────────────────────────── 基础工具 ──────────────────────────
def log(msg):
    print(msg, flush=True)


def http_get(url, timeout=45, retries=2, headers=None):
    last = None
    h = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:      # noqa: BLE001
            last = e
            if i < retries:
                time.sleep(1.2 * (i + 1))
    raise last


def get_text(url, **kw):
    return http_get(url, **kw).decode("utf-8", "replace")


def get_json(url, **kw):
    return json.loads(get_text(url, **kw))


def raw_via_proxy(repo, path):
    """经自建 CF 代理取 GitHub raw（国内首选通道）"""
    target = f"{RAW}{repo}/main/{path}"
    return target, PROXY + urllib.parse.quote(target, safe="")


def fetch_raw_json(repo, path):
    """取 GitHub raw 上的 JSON
    · 本地（国内）：优先自建 CF 代理
    · GitHub Actions（美国 runner）：优先 raw 直连，代理只作兜底
    """
    target, proxied = raw_via_proxy(repo, path)
    order = ([target, proxied] if os.getenv("GITHUB_ACTIONS") == "true"
             else [proxied, target])
    last = None
    for i, url in enumerate(order):
        try:
            return json.loads(get_text(url))
        except Exception as e:      # noqa: BLE001
            last = e
            if i == 0:
                log(f"    通道 1 失败({e.__class__.__name__})，换通道 2")
    raise last


def daily_with_fallback(base, now, days=5):
    """按日期倒推找最近一个可用的 daily/<date>.json"""
    for d in range(days):
        day = (now - timedelta(days=d)).strftime("%Y-%m-%d")
        try:
            data = get_json(f"{base}/daily/{day}.json")
            if d:
                log(f"    回退 {d} 天 → {day}")
            return day, data
        except Exception:           # noqa: BLE001
            continue
    raise FileNotFoundError(f"{base}/daily/ 近 {days} 天均不可用")


def num(v, nd=2, dash="—"):
    if v is None:
        return dash
    try:
        return f"{float(v):,.{nd}f}"
    except (TypeError, ValueError):
        return str(v)


def pct(v, nd=2):
    if v is None:
        return "—"
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "—"
    cls = "up" if n > 0 else ("down" if n < 0 else "flat")
    if abs(n) < 0.005:
        return f'<span class="flat">{abs(n):.2f}%</span>'
    arrow = "▲" if n > 0 else "▼"
    return f'<span class="{cls}">{arrow}{abs(n):.{nd}f}%</span>'


def yi(v):
    """元 → 亿元"""
    try:
        return f"{float(v) / 1e8:,.1f}"
    except (TypeError, ValueError):
        return "—"


# ────────────────────────── 各源取数 ──────────────────────────
def fetch_market():
    d = get_json(f"{SITE['market']}/api/data", timeout=40)
    d = d.get("data") or d
    return {
        "generated_at": d.get("generated_at"),
        "_t": (d.get("generated_at") or "")[:10],
        "indices": d.get("indices") or {},
        "commodities": d.get("commodities") or {},
        "valuation": d.get("valuation") or {},
        "us_quotes": d.get("us_quotes") or [],
        "us_fear": d.get("us_fear") or {},
        "breadth": d.get("breadth") or {},
        "xxfi": d.get("xxfi") or {},
        "bingdian": d.get("bingdian") or {},
        "degraded": d.get("degraded") or [],
        "src_trace": d.get("src_trace") or [],
    }


def fetch_turnover(today):
    """两市成交额 —— 只取 xiaoxu-fear output/_turnover_cache.json
    （与冰点 D4 放量倍数同源，不再额外打新浪/东财）
    """
    try:
        cache = fetch_raw_json("xiaoxu-fear", "output/_turnover_cache.json")
        if not isinstance(cache, dict) or not cache:
            raise ValueError("缓存为空")
        if today in cache and cache[today]:
            return {"total_yuan": cache[today], "source": "xiaoxu-fear",
                    "date": today, "exact": True}
        latest = max(cache.keys())
        log(f"    成交额缓存无 {today}（最近 {latest}）")
        return {"total_yuan": cache[latest], "source": "xiaoxu-fear",
                "date": latest, "exact": False}
    except Exception as e:          # noqa: BLE001
        log(f"    成交额获取失败：{e.__class__.__name__}")
        DEGRADED.append("两市成交额")
        return None


def fetch_xxfi():
    return get_json(f"{SITE['xiaoxu']}/xxfi_report.json", timeout=30)


def fetch_xiaoxu_extra():
    out = {}
    for key, path in (("bingdian", "output/bingdian_report.json"),
                      ("guard", "output/guard_report.json"),
                      ("ma850", "output/ma850_report.json")):
        try:
            out[key] = fetch_raw_json("xiaoxu-fear", path)
        except Exception as e:      # noqa: BLE001
            log(f"    {key} 失败：{e.__class__.__name__}")
            DEGRADED.append(f"xiaoxu-{key}")
    return out


def fetch_cmb():
    out = {}
    try:
        out["report"] = fetch_raw_json("cmb-tracker", "output/cmb_report.json")
    except Exception as e:          # noqa: BLE001
        log(f"    cmb_report 失败：{e.__class__.__name__}")
        DEGRADED.append("cmb-银行五维")
    try:
        out["holdings"] = fetch_raw_json("cmb-tracker", "data/holdings_drawdown.json")
    except Exception as e:          # noqa: BLE001
        log(f"    holdings 失败：{e.__class__.__name__}")
        DEGRADED.append("cmb-持仓回撤")
    return out


def fetch_xueqiu():
    return fetch_raw_json("xueqiu-tracker", "data/latest.json")


def fetch_douban():
    return get_json(f"{SITE['douban']}/data/latest.json", timeout=40)


def fetch_airadar(now):
    day, data = daily_with_fallback(f"{SITE['airadar']}", now)
    data["_date"] = day
    return data


def fetch_xhs(now):
    day, data = daily_with_fallback(f"{SITE['xhs']}", now)
    data["_date"] = day
    return data


# ────────────────────────── 事实包 ──────────────────────────
def pick(items, names):
    out = []
    for n in names:
        if n in items:
            out.append(items[n])
    return out


def build_facts(raw, today):
    f = {"today": today, "sections": {}, "dates": {}}

    # ── 市场 ──
    m = raw.get("market")
    if m:
        f["dates"]["market-live"] = m.get("_t")
        f["ml_generated_at"] = m.get("generated_at")
        idx = m["indices"]
        f["a_shares"] = pick(idx, G_A)
        f["hk"] = pick(idx, G_HK)
        f["global"] = pick(idx, G_GLOBAL)
        f["commodities"] = [m["commodities"][k] for k in G_CMDTY if k in m["commodities"]]
        f["valuation"] = pick(m["valuation"], G_VALUATION)
        f["us_quotes"] = m["us_quotes"]
        f["us_fear"] = m["us_fear"]
        f["breadth"] = m["breadth"]
        f["ml_xxfi"] = m["xxfi"]
        f["ml_bingdian"] = m["bingdian"]
        f["ml_degraded"] = m["degraded"]

    f["turnover"] = raw.get("turnover")

    # ── 情绪三件套 ──
    x = raw.get("xxfi")
    if x:
        f["dates"]["xiaoxu-fear"] = x.get("_data_date")
        f["xxfi"] = x
    xs = raw.get("xiaoxu_extra") or {}
    if xs.get("bingdian"):
        f["bingdian"] = xs["bingdian"]
    if xs.get("guard"):
        f["guard"] = xs["guard"]
    if xs.get("ma850"):
        f["ma850"] = xs["ma850"]

    # ── 持仓与银行 ──
    c = raw.get("cmb") or {}
    if c.get("report"):
        f["dates"]["cmb-tracker"] = c["report"].get("data_date")
        f["banks"] = c["report"]
    if c.get("holdings"):
        f["dates"]["cmb-holdings"] = c["holdings"].get("updated_at")
        f["holdings"] = c["holdings"]

    # ── 信息流 ──
    if raw.get("xueqiu"):
        q = raw["xueqiu"]
        f["dates"]["xueqiu"] = (q.get("fetched_at") or "")[:10]
        f["xueqiu"] = q
    if raw.get("douban"):
        db = raw["douban"]
        f["dates"]["douban"] = (db.get("fetched_at") or "")[:10]
        f["douban"] = db
    if raw.get("airadar"):
        ar = raw["airadar"]
        f["dates"]["ai-radar"] = ar.get("_date")
        f["airadar"] = ar
    if raw.get("xhs"):
        xh = raw["xhs"]
        f["dates"]["xhs-heat"] = xh.get("_date")
        f["xhs"] = xh

    return f


def clip(s, n=90):
    """按句读边界截断，避免把句子切成半截"""
    s = re.sub(r"\s+", " ", (s or "").strip())
    if len(s) <= n:
        return s
    seg = s[:n]
    cut = max(seg.rfind("。"), seg.rfind("；"), seg.rfind("！"), seg.rfind("？"),
              seg.rfind(";"), seg.rfind("，"))
    if cut >= n * 0.55:
        return seg[:cut].rstrip("，、,;；") + "…"
    return seg.rstrip("，、,;；") + "…"


def _score(i):
    """ai-radar 的 score 是 {rel, info, fresh} 字典，转成标量"""
    s = i.get("score")
    if isinstance(s, dict):
        return float(sum(v for v in s.values() if isinstance(v, (int, float))))
    if isinstance(s, (int, float)):
        return float(s)
    return 0.0


def _sig(s):
    """标题里的英文实体词，用于识别同一事件的不同报道"""
    return {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9\-\.]{2,}", s or "")}


def _bigrams(s):
    """中文二字词集合（实测：同一事件的不同报道重合 ≥4，不同事件 ≤1）"""
    t = re.sub(r"[^\u4e00-\u9fa5]", "", s or "")
    return {t[i:i + 2] for i in range(len(t) - 1)}


def ai_top(items, n=5):
    """优先 top 级，其次按 score 排；已重复(isRepeat)的降权；同事件多篇报道去重"""
    ordered = sorted(
        items,
        key=lambda i: (bool(i.get("isRepeat")), i.get("level") != "top", -_score(i)),
    )
    out, sigs, grams, heads = [], [], [], set()
    for i in ordered:
        title = i.get("titleCn") or i.get("title") or ""
        title = re.sub(r"\s+", " ", title).strip()
        if not title:
            continue
        head = re.sub(r"^[\[【][^\]】]{1,8}[\]】]\s*", "", title)[:8]
        if head in heads:
            continue
        g = _bigrams(title)
        if len(g) >= 4 and any(len(g & x) >= 4 for x in grams):
            continue        # 同一事件（中文二字词重合 ≥4）
        sig = _sig(title)
        if sig and any(len(sig & s) >= 2 for s in sigs):
            continue        # 同一事件（英文实体重合 ≥2）
        heads.add(head)
        grams.append(g)
        sigs.append(sig)
        out.append({
            "title": title[:120],
            "summary": clip(i.get("summary"), 90),
            "lane": i.get("lane"),
            "level": i.get("level"),
            "src": i.get("source"),
            "url": i.get("url"),
        })
        if len(out) >= n:
            break
    return out


def build_packet(f):
    """喂给 LLM 的紧凑事实包（纯文本，约 6~10KB）"""
    L = []
    ap = L.append
    ap(f"【报告日期】{f['today']}（各源数据日期见每条标注）")
    ap("")

    # A股收盘
    if f.get("a_shares"):
        ap("【A股收盘】")
        for i in f["a_shares"]:
            ap(f"  {i['name']} {num(i['price'])} {i['chg']:+.2f}% 年内{i.get('ytd'):+.2f}%"
               if i.get("ytd") is not None else
               f"  {i['name']} {num(i['price'])} {i['chg']:+.2f}%")
        if f.get("turnover"):
            _t = f["turnover"]
            if _t.get("exact"):
                ap(f"  两市成交额 {yi(_t['total_yuan'])} 亿元")
            else:
                ap(f"  两市成交额：⚠️ 今日尚未更新（本值 {yi(_t['total_yuan'])} 亿元是 "
                   f"{_t.get('date')} 的旧值）—— 禁止把这句写进叙述，否则会与今日行情混为一天")
        b = f.get("breadth") or {}
        if b:
            ap(f"  涨跌家数 {b.get('up')}/{b.get('down')} 平{b.get('flat')} "
               f"涨停{b.get('limit_up')} 跌停{b.get('limit_down')} 共{b.get('total')}")
        ap("")

    # 港台/全球
    if f.get("hk"):
        ap("【港台】" + " / ".join(f"{i['name']} {i['chg']:+.2f}%" for i in f["hk"]))
    if f.get("global"):
        ap("【全球】" + " / ".join(f"{i['name']} {i['chg']:+.2f}%" for i in f["global"]))
    ap("")

    # 外盘与商品
    # ⚠️ 关键口径（polo 2026-12-03 定）：盘中只有期货在动。
    #   标普500期货 / 纳指100期货 / 富时A50期指 = 实时 → 只能靠这三个预测明天 A 股；
    #   其余美股标的都是「上一个交易日收盘」，属于隔夜旧闻，不得用于预测明日。
    FUTURES = {"标普500期货", "纳指100期货"}
    if f.get("us_quotes"):
        fut = [q for q in f["us_quotes"] if q["name"] in FUTURES]
        old_us = [q for q in f["us_quotes"] if q["name"] not in FUTURES]
        a50 = next((i for i in (f.get("a_shares") or [])
                    if "A50" in (i.get("name") or "")), None)
        ap("【实时期货｜唯一可用于预测明天 A 股的数据】")
        for q in fut:
            ap(f"  {q['name']} {num(q['price'])} {q['chg']:+.2f}%")
        if a50:
            ap(f"  富时A50期指 {num(a50['price'])} {a50['chg']:+.2f}%")
        if not fut and not a50:
            ap("  （期货数据暂不可得）")
        if old_us:
            ap("【美股上一交易日收盘｜隔夜旧闻，禁止用来推断明天 A 股】")
            for q in old_us:
                ap(f"  {q['name']} {num(q['price'])} {q['chg']:+.2f}%")
        ap("")
    if f.get("commodities"):
        ap("【商品汇率】" + " / ".join(
            f"{c['name']} {num(c['price'])} {c['chg']:+.2f}%" for c in f["commodities"]))
    uf = f.get("us_fear") or {}
    if uf:
        vix = (uf.get("vix") or {}).get("price")
        vxn = (uf.get("vxn") or {}).get("price")
        fg = (uf.get("fear_greed") or {})
        ap(f"【波动率】VIX {num(vix)} / VXN {num(vxn)} / "
           f"美股恐惧贪婪 {num(fg.get('score'), 1)}（{fg_cn(fg.get('rating'))}）")
    ap("")

    # 情绪指标
    x = f.get("xxfi") or {}
    if x:
        ap(f"【小旭恐惧指数 XXFI｜数据日 {x.get('_data_date')}】")
        ap(f"  XXFI {num(x.get('XXFI'), 1)}（{x.get('contrarian_signal')}）"
           f"｜贪婪指数 {num(x.get('GreedIndex'), 1)}｜{x.get('level')}")
        ap(f"  建议：{x.get('advice')}")
        inp = x.get("inputs") or {}
        if inp:
            # ⚠️ 这里是小数口径，必须 ×100 再展示，否则会写成「站上MA20比例 0.0165」
            _r20 = inp.get("ret20")
            _dd = inp.get("drawdown")
            _ma20 = inp.get("above_ma20")
            ap("  原始输入：上证近20日 "
               + (f"{_r20 * 100:+.2f}%" if isinstance(_r20, (int, float)) else "—")
               + " / 区间回撤 "
               + (f"{_dd * 100:+.2f}%" if isinstance(_dd, (int, float)) else "—")
               + " / 站上MA20比例 "
               + (f"{_ma20 * 100:.2f}%" if isinstance(_ma20, (int, float)) else "—"))
    bd = f.get("bingdian") or {}
    if bd:
        ap(f"【冰点判定｜数据日 {bd.get('_data_date')}】{bd.get('verdict_text')}"
           f"（{bd.get('verdict_full')}）")
        for d in bd.get("dimensions") or []:
            ap(f"  {d.get('key')} {d.get('name')}：{d.get('value')}"
               f"｜阈值 {d.get('threshold')}｜{'通过' if d.get('pass') else '未过'}")
    gd = f.get("guard") or {}
    if gd:
        ap(f"【国家队护盘（判定规则：三段任一 占比≥50% 且金额≥20亿 且放量≥2.5倍）"
           f"｜数据日 {gd.get('_data_date')}】结论：{gd.get('verdict_text')}"
           f"（{gd.get('verdict_sub')}）")
        top = sorted((gd.get("rows") or []), key=lambda r: -(r.get("all_yi") or 0))[:3]
        for r in top:
            ap(f"  {r.get('label')} 全天 {r.get('all_yi')} 亿，最大时段 "
               f"{r.get('dom_seg')} {r.get('dom_yi')} 亿（{r.get('dom_pct')}%），"
               f"放量 {r.get('mult')} 倍，命中={r.get('hit')}")
    m8 = f.get("ma850") or {}
    if m8:
        ap(f"【850天线抄底坐标】{m8.get('verdict_text')}："
           f"{m8.get('below_count')} 个指数收盘在线上 850 线下，"
           f"{m8.get('touch_count')} 个盘中跌破")
        for i in m8.get("indices") or []:
            ap(f"  {i.get('name')} {i.get('state_text')} {i.get('dev') * 100:+.2f}%"
               f"（850线 {num(i.get('ma850'))}，收盘 {num(i.get('close'))}，"
               f"最低 {num(i.get('low'))}，连续线下 {i.get('days_below')} 日）")
    ap("")

    # 持仓
    h = f.get("holdings") or {}
    if h.get("items"):
        ap(f"【个人持仓回撤｜数据日 {h.get('updated_at')}】")
        for i in h["items"]:
            ap(f"  {i['name']} 当前盈利 {i.get('current_profit_pct')}%"
               f"（年内最高 {i.get('ytd_high_profit_pct')}%，回落 "
               f"{i.get('profit_drawdown_pct')} 点）"
               + (f" ⚠️{i.get('reminder')}" if i.get("reminder") else ""))
        ap("")

    # 银行
    bk = f.get("banks") or {}
    if bk.get("banks"):
        ap(f"【六银行五维｜数据日 {bk.get('data_date')}】"
           f"总分信号分布：强买{bk['summary']['strong_buy']} 买{bk['summary']['buy']} "
           f"持{bk['summary']['hold']} 减{bk['summary']['reduce']}")
        for b in bk["banks"]:
            ap(f"  {b['name']} {b.get('price')} 元｜{b.get('signal_cn')}"
               f"（{b.get('score_total')} 分）｜PE {b.get('pe')} PB {b.get('pb')}"
               f"｜股息 {b.get('div_yield')}%｜区间 {b.get('zone_low')}~{b.get('zone_high')}"
               f"｜{b.get('reason')}")
        ap("")

    # 估值
    if f.get("valuation"):
        ap("【估值水位】")
        for v in f["valuation"]:
            ap(f"  {v['name']} PE {num(v.get('pe'))}（分位 {num((v.get('pe_pct') or 0) * 100, 0)}%）"
               f" PB {num(v.get('pb'))}（分位 {num((v.get('pb_pct') or 0) * 100, 0)}%）"
               f" 股息 {num((v.get('yield') or 0) * 100)}% ｜{v.get('date')}")
        ap("")

    # AI 雷达
    ar = f.get("airadar") or {}
    if ar:
        ap(f"【AI 雷达｜{ar.get('_date')} 08:10】共 {ar['counts']['total']} 条，"
           f"top {ar['counts']['byLevel']['top']} 条；以下为精选前 5：")
        for n, a in enumerate(ai_top(ar.get("items") or [], 8), 1):
            ap(f"  {n}. [{a['lane']}] {a['title']}｜{a['summary']}")
        ap("")

    # 雪球
    xq = f.get("xueqiu") or {}
    if xq:
        ap(f"【雪球大V｜{xq.get('fetched_at')}】")
        ap("  " + (xq.get("daily_summary") or "").replace("\n", "\n  "))
        for p in (xq.get("posts") or [])[:5]:
            _pt = re.sub(r"\s+", " ", p.get("text") or "")[:160]
            ap(f"  · {p.get('user_name')}：{_pt}")
        ap("")

    # 豆瓣
    db = f.get("douban") or {}
    if db:
        ap(f"【豆瓣楼主｜{db.get('fetched_at')}｜今日 {db.get('today_count')} 条】")
        ap(f"  一句话：{db.get('daily_summary')}")
        ov = db.get("overview") or {}
        for k, label in (("market_background", "市场背景"),
                         ("discussion_topics", "讨论议题")):
            if ov.get(k):
                ap(f"  {label}：{re.sub(chr(10), ' ', ov[k])[:900]}")
        ap("")

    # 热度雷达
    xh = f.get("xhs") or {}
    if xh:
        today = f.get("today")
        news = (xh.get("reference") or {}).get("news") or {}
        ap(f"【资产热度雷达｜当日资讯原文｜数据日 {xh.get('_date')}】")
        ap("  口径：「财联社·加红」只表示该条被标为重要，不代表利好或利空；"
           "多空判断必须来自新闻正文内容，不得由「加红」推断。")
        used = 0
        for a in (news.get("by_asset") or []):
            if used >= 6:
                break
            samples = []
            for sm in (a.get("samples") or []):
                t = (sm.get("time") or "")
                if not t.startswith((today or "")[5:]):
                    continue
                if sm.get("kind") == "report":
                    continue
                title = (sm.get("title") or "").strip()
                text = (sm.get("text") or "").strip()
                if not title and not text:
                    continue
                samples.append("[" + t + " " + (sm.get("src") or "") + "] "
                               + title + "｜" + clip(text, 100))
                if len(samples) >= 3:
                    break
            if not samples:
                continue
            used += 1
            inst = ("，机构 " + "、".join((a.get("insts") or [])[:2])) if a.get("insts") else ""
            ap("  ▸ " + str(a.get("name")) + "（当日 " + str(a.get("count")) + " 条"
               + inst + "）")
            for line in samples:
                ap("      " + line)
        if used == 0:
            ap("  （今日无当日资讯）")
        bks = [b for b in (xh.get("breakouts") or []) if (b.get("date") or "") == today][:3]
        if bks:
            ap("  当日出圈热词：" + " / ".join(
                str(b.get("word")) + "（榜第" + str(b.get("rank")) + "）" for b in bks))
        ap("")

    return "\n".join(L)


# ────────────────────────── LLM ──────────────────────────
NARRATIVE_SCHEMA = """{
  "lede": ["第一句", "第二句", "第三句"],
  "sentiment": "100~150 字，四个信号逐个点到",
  "buzz": "资产热度 60~90 字",
  "ai": "100 字以内，一段话",
  "xueqiu": "一句话",
  "douban": "一句话",
  "watch": "一句话"
}"""


def build_prompt(f, packet, violations=None):
    fix = ""
    if violations:
        fix = ("\n【上一轮出现的问题 · 必须修正】\n"
               + "\n".join(f"- 你写了数字 {n}，但数据包里没有这个数字（出现在：{s}）" for n, s in violations[:6])
               + "\n请重新写，数字必须逐字来自数据包。\n")

    return f"""你是 polo 的私人投研助手。下面是今天各站点抓取到的**真实数据包**，请据此写一份 20:00 晚间速览的叙述部分。

【硬性规则 —— 违反即作废】
1. **只能逐字使用数据包里出现过的数字**。包里的数字带千分位（如 3,656.07）就照抄，不要换算单位（不要写「1.63 万亿」，要写「16,282.7 亿元」），不要自己加总、不要推算、不要用「约」「接近」。
2. 包里没有的数字一律不写。宁可句子短，也不许补一个看起来合理的数。
2b. **【美股口径 · 最重要的一条】** 判断「明天 A 股」时，**只能引用数据包里「实时期货」那一块的三项**：
    标普500期货、纳指100期货、富时A50期指。这三项是盘中实时变动的。
    ⚠️ 数据包里「美股上一交易日收盘」那一块（标普500、纳斯达克100、道琼斯、半导体ETF 等）
    全部是**上一个交易日的旧数据**，属于隔夜信息，**严禁用来推断明天的 A 股走势**。
    ❌ 错误示例：「美股半导体ETF -2.55%，明天 A 股科技端少一层外部支撑」
       —— 那是昨天美股的涨跌，跟今晚到明天的外盘走向无关，不能作为预测依据。
    ✅ 正确示例：「纳指100期货 +0.02% 走平、富时A50期指 -0.14%，外盘没给方向」
3. 不要写「综上所述」「值得注意的是」这类废话，不要客套，不要免责声明。
4. 中文简体。**涨跌表述二选一，绝不叠加**：写「涨 1.25%」就不要再带 +，写「+1.25%」就不要再写「涨」。
   ❌ 错误示例：「跌-0.80%」「涨+0.35%」「收报3,664.02点跌-0.10%」——这是把方向词和符号写了两遍。
5. 某个源的数据日期不是今天，就**绝不能把它和今天的行情写进同一句**（典型陷阱：拿昨天的成交额配今天的涨跌家数，读起来像同一天）。标注为「⚠️ 今日尚未更新」的数据一律不要在叙述里引用，改用今天确实有的数据。
6. **sentiment 不得重复 lede 已说过的内容**。
{fix}
【要写的内容】
**字数纪律：三句话合计 200 字以内（这是全篇最重要的一段，写足，但不要超）；sentiment 100~150 字（四信号逐个点到）；buzz 60~90 字；ai 100 字以内；其余各句 ≤60 字。**
判断标准不是「字数少」，而是「每一句都在往前走」——不重复、不铺垫、不复述表格。

- lede：**今天的三个重点**，各有分工，不许互相重复。
  第1句：A股今天什么状态 —— 关键指数涨跌 + 一句结构特征（大小盘分化/成长价值切换/红利抗跌），说清是权重拖累还是普跌。
  第2句：**只讲钱和广度** —— 涨跌家数、涨跌停家数（有成交额就带上并判断放量还是缩量），说明赚钱效应落在哪里。
  ⚠️ 第2句**不得重复第1句已经下过的结论**（第1句说了「涨多跌少 / 普跌 / 分化」，第2句就只报数字和量能，不要再讲一遍结构）。
  第3句：今晚看什么 —— **只用三个实时期货**（标普500期货 / 纳指100期货 / 富时A50期指）的涨跌 + 方向，
  说清它对明天 A 股意味着什么。**禁止引用美股上一交易日的任何标的**（含半导体ETF、道琼斯等）来推明天。
  商品（原油/黄金/美元）和 VIX 可以点，但同样只作氛围参考，不要拿隔夜美股指数说事。
- sentiment：专门写「情绪面判断」。**必须把四个信号全部点到，一个都不能省**，按下面顺序写，共 100~150 字：
  ① **冰点**（A股极端恐慌）：是否触发、几维满足，未触发就明写"非冰点"；
  ② **850 天线**：哪个指数跌破/站上、偏离多少、连续多少日；
  ③ **护盘**（国家队）：有无形态，**必须点明"护盘"二字**并带上关键数字（最大放量倍数 vs 阈值 2.5 倍）；
  ④ **成交/底部区域**：成交额多少亿、冰点 D4 放量倍数，据此说明离底部区域有多远。
  最后用半句下判断：四个信号合起来说明市场处于什么状态（结构性弱势 / 全面恐慌 / 量能修复中…）。
  ⚠️ 用户反馈过「看不到护盘」——原因就是把它省了。**禁止因为"不值得说"就略过任何一项。**
  ⚠️ 如果几项互相打架，直接指出（例如「指数跌但上涨家数占多数」「XXFI 仍红但护盘无形态」）。
- buzz：**资产热度雷达**。素材是**当日资讯原文**（附标题与正文摘要），把它们**提炼**成 60~90 字。要求：
  ① 点名具体资产，并说清**今天关于它实际发生了什么**（例如"DRAM 连涨 10 个月刷新最高价"），不要只说"热度高/被关注"；
  ② **严禁把「财联社·加红」当成利好**——加红只代表这条被标为重要。判断多空必须看新闻正文讲的是什么，
     正文里没有方向就不要给方向，宁可不写；
  ③ 同一资产当日出现相反信号时点出分歧；
  ④ 只能使用**当日**资讯，跨日的旧闻不要写；
  ⑤ 出圈热词若与市场无关（娱乐/社会类）就不要硬塞进来；
  ⑥ 这是参考车道，不是买卖建议，措辞中性，不下结论。
- ai：**汇总成一段话，100 字以内**，归纳 AI 雷达今天 top5 的共同方向。禁止逐条罗列标题、禁止用分号堆砌五件事。
- xueqiu：一句话 —— 谁在说什么、关注什么。
- douban：一句话 —— 楼主今天**讨论了什么话题、持什么态度**。⚠️ 不要写他买卖了什么、仓位多少，那是操作不是观点。
- watch：一句话，今晚或明天最该盯的一个变量。**不得重复 lede 第3句已说过的外盘数字**，要往前看一步（例如待公布的数据、待开盘的板块、待验证的假设）。
- ⚠️ 禁止自相矛盾：如果指数跌但上涨家数占多数，那是「分化」，不要写成「赚钱效应较好」；反过来也一样。判断和事实必须对得上。

只输出 JSON，不要 markdown 代码块，不要解释：
{NARRATIVE_SCHEMA}

【数据包】
{packet}
"""


# ── 数字核对器：narr 里每个数字必须在 packet 里出现过 ──
def _norm_nums(text):
    """提取数字并归一化（去千分位、去掉浮点尾零）"""
    t = (text or "").replace(",", "")
    out = set()
    for m in re.finditer(r"\d+(?:\.\d+)?", t):
        s = m.group(0)
        if "." in s:
            try:
                out.add(f"{float(s):.4f}".rstrip("0").rstrip("."))
            except ValueError:
                out.add(s)
        else:
            out.add(str(int(s)))
    return out


# ── 口径守卫：禁止用隔夜美股标的预测明天 A 股 ──
STALE_US = ["半导体ETF", "半导体", "纳斯达克综合", "道琼斯", "标普500 ", "纳斯达克100 ",
            "SCHD", "红利指数ETF"]
FORWARD_WORDS = ["明天", "明日", "明早", "次日", "今晚开盘", "对A股", "对 A 股"]


def verify_market_scope(narr):
    """lede 第3句（及 watch）里，若同时出现「隔夜美股标的」与「预测明天」的措辞 → 违规。
    只查前瞻性语句，不禁止在描述昨日行情时提到这些标的。"""
    bad = []
    texts = []
    lede = narr.get("lede") or []
    if isinstance(lede, list) and len(lede) >= 3:
        texts.append(("lede 第3句", lede[2]))
    for k in ("watch",):
        if narr.get(k):
            texts.append((k, narr[k]))
    for key, s in texts:
        s = s or ""
        has_forward = any(w in s for w in FORWARD_WORDS)
        if not has_forward:
            continue
        hit = [n for n in STALE_US if n in s]
        if hit:
            bad.append((key, "、".join(hit[:3]), s[:56]))
    return bad


def verify_numbers(narr, packet):
    """返回违规项 [(数字, 上下文)]；只查「带小数的」和「>=30 的整数」，避开序号与月份"""
    allowed = _norm_nums(packet)
    bad = []
    texts = []
    if isinstance(narr.get("lede"), list):
        texts += [("lede", x) for x in narr["lede"]]
    for k in ("sentiment", "buzz", "ai", "xueqiu", "douban", "watch"):
        if narr.get(k):
            texts.append((k, narr[k]))
    for key, s in texts:
        s_clean = (s or "").replace(",", "")   # 去千分位，否则 3,656.07 会被拆成 656.07
        for m in re.finditer(r"-?\d+(?:\.\d+)?", s_clean):
            raw = m.group(0)
            body = raw.lstrip("-")
            if "." not in body:
                try:
                    if int(body) < 30:
                        continue
                except ValueError:
                    continue
            norm = (f"{float(body):.4f}".rstrip("0").rstrip(".") if "." in body
                    else str(int(body)))
            if norm not in allowed:
                # 年份 / 百分比之外的常见豁免
                if body in ("2026", "2027"):
                    continue
                bad.append((raw, s[:48]))
    return bad


# ── LLM 三档降级链（移植 xhs-heat scripts/llm_chain.py，polo 2026-11-26 定稿）──
# Agnes 主力 → Gemini 备份 → SenseNova 末位
# 429 → 换下一档；401/403/404/410 → 永久跳过；超时/5xx → 换下一档；全失败 → 走数据骨架
LLM_CHAIN = [
    {
        "name": "Agnes agnes-3.0-flash",
        "url": "https://apihub.agnes-ai.com/v1/chat/completions",
        "env": "AGNES_API_KEY",
        "model": "agnes-3.0-flash",
        # 免费不限量；必须关内部思考，否则思考内容挤空可见输出
        "thinking_off": True,
    },
    {
        "name": "Gemini 3.5 Flash-Lite",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "env": "GEMINI_API_KEY",
        "model": "gemini-3.5-flash-lite",
    },
    {
        "name": "SenseNova 6.8-flash-lite",
        "url": "https://token.sensenova.cn/v1/chat/completions",
        "env": "SENSENOVA_API_KEY",
        "model": "sensenova-6.8-flash-lite",
        # 商汤 6.8 系列：不关思考会把思维链写进 content 并吃光 max_tokens
        "thinking_disabled": True,
    },
]

PERMANENT_CODES = (401, 403, 404, 410)


def llm_backends():
    """按优先级返回可用后端
    ① 环境变量（Actions / 已配 key 的机器）→ 走 xhs-heat 那条三档链
    ② 都没有 → 回退本地 ~/.workbuddy/models.json（开发用）
    """
    out = []
    for b in LLM_CHAIN:
        k = (os.getenv(b["env"]) or "").strip()
        if k:
            out.append(dict(b, key=k))
    if out:
        return out

    p = os.path.expanduser("~/.workbuddy/models.json")
    if not os.path.exists(p):
        return []
    try:
        items = json.load(open(p, encoding="utf-8"))
    except Exception:               # noqa: BLE001
        return []
    prefer = ["deepseek-ai/DeepSeek-V4.1-Flash", "deepseek-flash",
              "deepseek-ai/DeepSeek-V4-Pro", "agnes-2.5-flash",
              "zai-org/GLM-5.3-Flash"]
    by_id = {i.get("id"): i for i in items if i.get("apiKey")}
    for pid in prefer:
        if pid in by_id:
            c = by_id[pid]
            return [{"name": f"{pid}（本地）", "url": c["url"], "model": c["id"],
                     "key": c["apiKey"], "reasoning_low": "sensenova" in c["url"]}]
    return []


def _call_one(b, prompt, timeout=120):
    """打单个后端。返回文本；抛出带 code 的异常供上层决定是否换档"""
    body = {
        "model": b["model"],
        "temperature": 0.3,
        "max_tokens": 4000,
        "messages": [
            {"role": "system",
             "content": "你是严谨的中文金融数据分析助手，只依据给定数据写作，绝不编造数字。"},
            {"role": "user", "content": prompt},
        ],
    }
    if b.get("thinking_off"):
        body["chat_template_kwargs"] = {"enable_thinking": False}
    if b.get("thinking_disabled"):
        body["thinking"] = {"type": "disabled"}
    if b.get("reasoning_low"):
        body["reasoning_effort"] = "low"

    req = urllib.request.Request(
        b["url"], data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {b['key']}"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}") from e
    except Exception as e:          # noqa: BLE001
        raise RuntimeError(f"{e.__class__.__name__}") from e

    try:
        d = json.loads(raw)
        msg = (d.get("choices") or [{}])[0].get("message") or {}
        txt = (msg.get("content") or msg.get("reasoning_content")
               or msg.get("reasoning") or "").strip()
    except Exception as e:          # noqa: BLE001
        raise RuntimeError(f"解析失败：{raw[:100]}") from e
    if not txt:
        raise RuntimeError("返回空文本")
    return txt


def call_llm(prompt, timeout=120):
    """逐档降级。全失败返回 None（上层降级为数据骨架，不中断发布）"""
    backends = llm_backends()
    if not backends:
        log("    没有可用的 LLM 后端（环境变量与 models.json 均为空）")
        return None
    for i, b in enumerate(backends, 1):
        t0 = time.time()
        try:
            txt = _call_one(b, prompt, timeout=timeout)
            log(f"    [{i}/{len(backends)}] {b['name']} 成功 · {time.time() - t0:.1f}s")
            return txt
        except RuntimeError as e:
            msg = str(e)
            log(f"    [{i}/{len(backends)}] {b['name']} 失败：{msg}")
            if msg.startswith("HTTP "):
                code = int(msg.split()[1])
                if code in PERMANENT_CODES:
                    log(f"        {code} 属永久错误，跳过该档")
            continue
    log("    全部后端失败，本次不生成叙述")
    return None


def parse_json_block(txt):
    if not txt:
        return None
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt)
    cand = m.group(1) if m else txt
    m2 = re.search(r"\{[\s\S]*\}", cand)
    if not m2:
        return None
    try:
        return json.loads(m2.group(0))
    except json.JSONDecodeError:
        return None


# ────────────────────────── 渲染 ──────────────────────────
# 设计参照 nextlevelbuilder/ui-ux-pro-max-skill 的规范：
#   · 语义化 color token（--color-*），浅深双模各自定义，不硬编码
#   · 正文对比度 ≥4.5:1；触控目标 ≥44px；8dp 间距节奏（4/8/12/16/24/32）
#   · 图标一律内联 SVG（Lucide 路径），不用 emoji 作结构图标
#   · hover/focus 过渡 150–250ms，prefers-reduced-motion 下关闭
CSS_LIGHT = """
:root{
  --color-background:#f7f8fa;
  --color-surface:#ffffff;
  --color-surface-2:#f3f5f8;
  --color-foreground:#111418;
  --color-muted-fg:#59616e;
  --color-faint:#8b929e;
  --color-border:#e5e9ef;
  --color-divider:#eef1f5;
  --color-primary:#1e40af;
  --color-primary-soft:#eef3ff;
  --color-up:#c23a34;
  --color-down:#0e7a56;
  --color-warn:#9a5900;
  --color-warn-soft:#fdf6e8;
  --color-shadow:0 1px 2px rgba(16,20,24,.04),0 4px 16px rgba(16,20,24,.04);
  --r-sm:8px;--r-md:12px;--r-lg:16px;
}
/* 深色模式 = 实心卡片方案（polo 2026-12-03 定）：
   卡片不透明、无磨砂反光、无投影；强调靠左侧细竖条 + 数字变色，
   让 90% 是文字的页面不被视觉装饰干扰。 */
@media(prefers-color-scheme:dark){
  :root{
    --color-background:#0b0e14;
    --color-surface:#141922;
    --color-surface-2:#1a2029;
    --color-foreground:#e6edf3;
    --color-muted-fg:#9aa7b8;
    --color-faint:#6e7a8a;
    --color-border:#232a35;
    --color-divider:#1d242e;
    --color-primary:#6ea8fe;
    --color-primary-soft:rgba(110,168,254,.12);
    --color-up:#f07167;
    --color-down:#3fb950;
    --color-warn:#d29922;
    --color-warn-soft:#1b1915;
    --color-shadow:none;
  }
  body{background:radial-gradient(1100px 560px at 50% -18%,#131a26 0%,#0b0e14 68%);
    background-attachment:fixed}
  section{box-shadow:none}
  .sec-h .idx{background:none;padding:0;letter-spacing:.1em;opacity:.8}
  .lede p{color:#dfe7f0}
  .lede p:first-child{color:#eef4fa}
  .metric{border-left:2px solid #232b36;border-color:#202730}
  .metric.warn{border-left-color:var(--color-warn)}
  .metric .v{color:#eaf1f8}
  .metric.warn .v{color:#e3b341}
  .feed p{color:#dbe4ee}
  .ai-item .t{color:#e8eff7}
  .alert .name{color:#eaf1f8}
  a.src{background:var(--color-surface-2);border-color:#202730;color:#dfe7f0}
  a.src:hover,a.src:focus-visible{background:#1f2732;border-color:#33404f;color:#fff}
  .meta b,.sec-h h2{color:#e6edf3}
}
*{margin:0;padding:0;box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB",
    "Microsoft YaHei",system-ui,sans-serif;
  background:var(--color-background);color:var(--color-foreground);
  font-size:15px;line-height:1.7;padding-bottom:32px;
  -webkit-font-smoothing:antialiased;
}
.wrap{max-width:660px;margin:0 auto;padding:0 16px}
.num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1}

/* ── 页头 ── */
header{padding:28px 0 20px}
.brand{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
h1{font-size:20px;font-weight:600;letter-spacing:-.01em}
.brand .tagline{font-size:12px;color:var(--color-faint)}
.meta{margin-top:8px;font-size:12px;color:var(--color-muted-fg);
  display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.meta .sep{color:var(--color-border)}
.meta b{font-weight:500;color:var(--color-foreground)}

/* ── 区块 ── */
section{background:var(--color-surface);border:1px solid var(--color-border);
  border-radius:var(--r-lg);padding:20px 18px;margin-bottom:12px;
  box-shadow:var(--color-shadow)}
.sec-h{display:flex;align-items:center;gap:8px;margin-bottom:14px}
.sec-h .idx{font-size:11px;font-weight:600;color:var(--color-primary);
  background:var(--color-primary-soft);border-radius:6px;padding:2px 7px;
  letter-spacing:.02em;line-height:1.5}
.sec-h h2{font-size:15px;font-weight:600;letter-spacing:-.005em}
.sec-h .link{margin-left:auto}

/* ── 跳转链接（触控 44px 高度，视觉轻量）── */
a.jump{display:inline-flex;align-items:center;gap:3px;min-height:44px;
  padding:0 2px;margin:-12px 0;font-size:11.5px;color:var(--color-faint);
  text-decoration:none;transition:color .18s ease}
a.jump:hover,a.jump:focus-visible{color:var(--color-primary)}
a.jump:focus-visible{outline:2px solid var(--color-primary);outline-offset:2px;
  border-radius:4px}
a.jump svg{flex:none}

/* ── 三句话 ── */
.lede p{font-size:16px;line-height:1.85;letter-spacing:-.003em}
.lede p+p{margin-top:12px}
.lede p:first-child{font-weight:500}
.lede .hl{font-weight:600;color:var(--color-foreground)}

/* ── 指标网格 ── */
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));
  gap:8px;margin-top:18px;padding-top:18px;border-top:1px solid var(--color-divider)}
.metric{background:var(--color-surface-2);border-radius:var(--r-md);
  padding:10px 12px;display:flex;align-items:center;gap:10px;min-height:56px}
.metric .ic{color:var(--color-faint);flex:none}
.metric .body{min-width:0}
.metric .k{font-size:11px;color:var(--color-muted-fg);line-height:1.4;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.metric .v{font-size:13.5px;font-weight:600;line-height:1.45;
  font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.metric.warn{background:var(--color-warn-soft)}
.metric.warn .ic{color:var(--color-warn)}
.metric.warn .v{color:var(--color-warn)}

/* ── 持仓提醒 ── */
.buzz{margin-top:18px;padding-top:18px;border-top:1px solid var(--color-divider)}
.buzz-h{display:flex;align-items:center;gap:7px;margin-bottom:8px}
.buzz-h .ic{color:var(--color-primary);flex:none;opacity:.85}
.buzz-h span{font-size:12.5px;font-weight:600;letter-spacing:.01em;
  color:var(--color-muted-fg)}
.buzz-h .stamp{font-weight:400;font-size:11px;color:var(--color-faint);
  margin-left:4px;letter-spacing:0}
.buzz-h .link{margin-left:auto;display:inline-flex}
.buzz p{font-size:14.5px;line-height:1.78}

.alert{display:flex;gap:10px;padding:11px 0;border-bottom:1px solid var(--color-divider)}
.alert:last-child{border-bottom:none;padding-bottom:0}
.alert:first-child{padding-top:0}
.alert .ic{color:var(--color-warn);flex:none;margin-top:2px}
.alert .txt{flex:1;min-width:0}
.alert .name{font-size:14px;font-weight:600;line-height:1.5}
.alert .name span{font-weight:400;font-size:11.5px;color:var(--color-faint);
  margin-left:5px;font-variant-numeric:tabular-nums;display:inline-block;line-height:1.5}
.alert .name .u{white-space:nowrap}
.alert .desc{font-size:12.5px;color:var(--color-muted-fg);line-height:1.65;margin-top:2px}
.quiet{display:flex;align-items:center;gap:8px;font-size:13.5px;
  color:var(--color-muted-fg);padding:2px 0}
.quiet .ic{color:var(--color-down);flex:none}

/* ── 信息流卡片 ── */
.feed{padding:16px 0;border-bottom:1px solid var(--color-divider)}
.feed:first-of-type{padding-top:0}
.feed:last-of-type{border-bottom:none;padding-bottom:0}
.feed-h{display:flex;align-items:center;gap:7px;margin-bottom:8px}
.feed-h .ic{color:var(--color-primary);flex:none}
.feed-h h3{font-size:12.5px;font-weight:600;letter-spacing:.01em;
  color:var(--color-muted-fg);white-space:nowrap;flex:none}
.feed-h .stamp{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.feed-h .link{margin-left:auto;display:inline-flex;flex:none}
.feed p{font-size:14.5px;line-height:1.78}
.feed p.muted{color:var(--color-muted-fg);font-size:13.5px}

.ai-item{padding:10px 0;border-top:1px dashed var(--color-divider)}
.ai-item:first-of-type{border-top:none;padding-top:2px}
.ai-item .t{font-size:14px;font-weight:500;line-height:1.6;display:block;
  letter-spacing:-.002em}
.ai-item .t .lane{font-size:10px;font-weight:600;color:var(--color-primary);
  background:var(--color-primary-soft);border-radius:4px;padding:1px 5px;
  margin-right:6px;vertical-align:1.5px;letter-spacing:.03em}
.ai-item .s{font-size:12.5px;color:var(--color-muted-fg);line-height:1.7;
  margin-top:3px;display:block}

/* ── 源站直达 ── */
.srclist{display:grid;grid-template-columns:repeat(auto-fit,minmax(138px,1fr));
  gap:8px}
a.src{display:flex;align-items:center;gap:8px;min-height:44px;
  padding:9px 12px;border-radius:var(--r-md);
  background:var(--color-surface-2);text-decoration:none;
  color:var(--color-foreground);font-size:13px;font-weight:500;
  transition:background .18s ease,color .18s ease;border:1px solid transparent}
a.src:hover,a.src:focus-visible{background:var(--color-primary-soft);
  color:var(--color-primary);border-color:var(--color-border)}
a.src:focus-visible{outline:2px solid var(--color-primary);outline-offset:1px}
a.src svg{flex:none;color:var(--color-faint)}
a.src:hover svg,a.src:focus-visible svg{color:var(--color-primary)}
a.src .go{margin-left:auto;color:var(--color-faint)}

/* ── 页脚 ── */
footer{padding:8px 4px 0;font-size:11.5px;line-height:1.85;
  color:var(--color-faint)}
footer b{font-weight:500;color:var(--color-muted-fg)}
footer .row{display:flex;flex-wrap:wrap;gap:4px 10px}
footer .stale{color:var(--color-warn)}
footer .ok{color:var(--color-down)}
footer .bad{color:var(--color-warn)}

@media(prefers-reduced-motion:reduce){*{transition:none!important}}
@media(min-width:768px){
  .wrap{padding:0 24px}
  header{padding:40px 0 24px}
  h1{font-size:23px}
  section{padding:24px 22px}
  .lede p{font-size:16.5px}
}
"""

# ── 玻璃拟态主题（nextlevelbuilder/ui-ux-pro-max-skill 的 --design-system 输出）──
# 它的建议：Glassmorphism / bg #0F172A / primary #1E40AF / accent #059669 / IBM Plex Sans
#   effects: backdrop blur 10-20px + 1px 半透明边框 + 光反射 + Z 轴层次
#   avoid: 纯白背景
# 深色底上原色太暗，主色与强调色按可读性提亮（4.5:1 对比度仍需满足）
CSS_GLASS = """
:root{
  --color-background:#0f172a;
  --color-surface:rgba(22,30,48,.56);
  --color-surface-2:rgba(255,255,255,.045);
  --color-foreground:#ffffff;
  --color-muted-fg:#c3cddb;
  --color-faint:#8e9cb0;
  --color-border:rgba(255,255,255,.12);
  --color-divider:rgba(255,255,255,.07);
  --color-primary:#7dabff;
  --color-primary-soft:rgba(30,64,175,.28);
  --color-up:#f87171;
  --color-down:#34d399;
  --color-warn:#fbbf24;
  --color-warn-soft:rgba(180,83,9,.2);
  --color-shadow:0 10px 34px rgba(0,0,0,.34),inset 0 1px 0 rgba(255,255,255,.07);
  --r-sm:8px;--r-md:12px;--r-lg:18px;
}
*{margin:0;padding:0;box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{
  font-family:"IBM Plex Sans",-apple-system,BlinkMacSystemFont,"PingFang SC",
    "Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif;
  background:
    radial-gradient(1100px 820px at 4% -12%,rgba(37,99,235,.58),transparent 60%),
    radial-gradient(900px 720px at 106% 4%,rgba(16,185,129,.32),transparent 56%),
    radial-gradient(820px 760px at -18% 58%,rgba(99,102,241,.3),transparent 58%),
    radial-gradient(900px 800px at 112% 96%,rgba(45,212,191,.24),transparent 56%),
    radial-gradient(700px 600px at 50% 46%,rgba(59,130,246,.14),transparent 60%),
    #080d17;
  background-attachment:fixed;
  color:var(--color-foreground);font-size:15px;line-height:1.7;
  padding-bottom:32px;-webkit-font-smoothing:antialiased;
  min-height:100dvh;
}
.wrap{max-width:660px;margin:0 auto;padding:0 16px}
.num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1}

header{padding:30px 0 22px}
.brand{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
h1{font-size:21px;font-weight:600;letter-spacing:-.015em}
.brand .tagline{font-size:12px;color:var(--color-faint)}
.meta{margin-top:8px;font-size:12px;color:var(--color-muted-fg);
  display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.meta .sep{color:var(--color-border)}
.meta b{font-weight:500;color:#fff}

/* 玻璃卡：半透明 + 磨砂 + 顶部反光 */
section{position:relative;background:var(--color-surface);
  -webkit-backdrop-filter:blur(26px) saturate(165%);
  backdrop-filter:blur(26px) saturate(165%);
  border:1px solid var(--color-border);border-radius:var(--r-lg);
  padding:20px 18px;margin-bottom:12px;box-shadow:var(--color-shadow);
  overflow:hidden}
section::before{content:"";position:absolute;left:0;right:0;top:0;height:52%;
  background:linear-gradient(180deg,rgba(255,255,255,.08),rgba(255,255,255,.012) 34%,transparent 58%);
  pointer-events:none;border-radius:inherit}
.sec-h{position:relative;display:flex;align-items:center;gap:8px;margin-bottom:14px}
.sec-h .idx{font-size:11px;font-weight:600;color:var(--color-primary);
  background:var(--color-primary-soft);border:1px solid rgba(125,171,255,.22);
  border-radius:6px;padding:2px 7px;letter-spacing:.02em;line-height:1.5}
.sec-h h2{font-size:15px;font-weight:600;letter-spacing:-.005em}
.sec-h .link{margin-left:auto}

a.jump{display:inline-flex;align-items:center;gap:3px;min-height:44px;
  padding:0 2px;margin:-12px 0;font-size:11.5px;color:var(--color-faint);
  text-decoration:none;transition:color .18s ease}
a.jump:hover,a.jump:focus-visible{color:var(--color-primary)}
a.jump:focus-visible{outline:2px solid var(--color-primary);outline-offset:2px;
  border-radius:4px}
a.jump svg{flex:none}

.lede{position:relative}
.lede p{font-size:16px;line-height:1.85;letter-spacing:-.003em;color:#f2f6ff}
.lede p+p{margin-top:12px}
.lede p:first-child{font-weight:500}

.metrics{position:relative;display:grid;
  grid-template-columns:repeat(auto-fit,minmax(148px,1fr));
  gap:8px;margin-top:18px;padding-top:18px;
  border-top:1px solid var(--color-divider)}
.metric{background:var(--color-surface-2);border:1px solid rgba(255,255,255,.06);
  border-radius:var(--r-md);padding:10px 12px;display:flex;align-items:center;
  gap:10px;min-height:56px;
  -webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px)}
.metric .ic{color:var(--color-faint);flex:none}
.metric .body{min-width:0}
.metric .k{font-size:11px;color:var(--color-muted-fg);line-height:1.4;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.metric .v{font-size:13.5px;font-weight:600;line-height:1.45;
  font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.metric.warn{background:var(--color-warn-soft);border-color:rgba(251,191,36,.2)}
.metric.warn .ic{color:var(--color-warn)}
.metric.warn .v{color:var(--color-warn)}

.alert{position:relative;display:flex;gap:10px;padding:11px 0;
  border-bottom:1px solid var(--color-divider)}
.alert:last-child{border-bottom:none;padding-bottom:0}
.alert:first-child{padding-top:0}
.alert .ic{color:var(--color-warn);flex:none;margin-top:2px}
.alert .txt{flex:1;min-width:0}
.alert .name{font-size:14px;font-weight:600;line-height:1.5}
.alert .name span{font-weight:400;font-size:11.5px;color:var(--color-faint);
  margin-left:5px;font-variant-numeric:tabular-nums}
.alert .desc{font-size:12.5px;color:var(--color-muted-fg);line-height:1.65;margin-top:2px}
.quiet{position:relative;display:flex;align-items:center;gap:8px;font-size:13.5px;
  color:var(--color-muted-fg);padding:2px 0}
.quiet .ic{color:var(--color-down);flex:none}

.feed{position:relative;padding:16px 0;border-bottom:1px solid var(--color-divider)}
.feed:first-of-type{padding-top:0}
.feed:last-of-type{border-bottom:none;padding-bottom:0}
.feed-h{display:flex;align-items:center;gap:7px;margin-bottom:8px}
.feed-h .ic{color:var(--color-primary);flex:none}
.feed-h h3{font-size:12.5px;font-weight:600;letter-spacing:.01em;
  color:var(--color-muted-fg)}
.feed-h .link{margin-left:auto;display:inline-flex}
.feed p{font-size:14.5px;line-height:1.78;color:#eef3fb}
.feed p.muted{color:var(--color-muted-fg);font-size:13.5px}

.ai-item{padding:10px 0;border-top:1px dashed var(--color-divider)}
.ai-item:first-of-type{border-top:none;padding-top:2px}
.ai-item .t{font-size:14px;font-weight:500;line-height:1.6;display:block;
  letter-spacing:-.002em;color:#f4f7fd}
.ai-item .t .lane{font-size:10px;font-weight:600;color:var(--color-primary);
  background:var(--color-primary-soft);border-radius:4px;padding:1px 5px;
  margin-right:6px;vertical-align:1.5px;letter-spacing:.03em}
.ai-item .s{font-size:12.5px;color:var(--color-muted-fg);line-height:1.7;
  margin-top:3px;display:block}

.srclist{position:relative;display:grid;
  grid-template-columns:repeat(auto-fit,minmax(138px,1fr));gap:8px}
a.src{display:flex;align-items:center;gap:8px;min-height:44px;padding:9px 12px;
  border-radius:var(--r-md);background:var(--color-surface-2);
  border:1px solid rgba(255,255,255,.07);text-decoration:none;color:#eef3fb;
  font-size:13px;font-weight:500;transition:background .18s ease,
  border-color .18s ease,color .18s ease;
  -webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px)}
a.src:hover,a.src:focus-visible{background:rgba(125,171,255,.16);
  border-color:rgba(125,171,255,.4);color:#fff}
a.src:focus-visible{outline:2px solid var(--color-primary);outline-offset:1px}
a.src svg{flex:none;color:var(--color-faint)}
a.src:hover svg,a.src:focus-visible svg{color:var(--color-primary)}
a.src .go{margin-left:auto;color:var(--color-faint)}

footer{position:relative;padding:10px 4px 0;font-size:11.5px;line-height:1.85;
  color:var(--color-faint)}
footer b{font-weight:500;color:var(--color-muted-fg)}
footer .row{display:flex;flex-wrap:wrap;gap:4px 10px}
footer .stale{color:var(--color-warn)}
footer .ok{color:var(--color-down)}
footer .bad{color:var(--color-warn)}

@media(prefers-reduced-motion:reduce){*{transition:none!important}}
@media(min-width:768px){
  .wrap{padding:0 24px}
  header{padding:44px 0 26px}
  h1{font-size:24px}
  section{padding:24px 22px}
  .lede p{font-size:16.5px}
}
"""
# ── 深色实心卡片主题 ──
# 保留深色在夜间阅读的舒适度，去掉玻璃的磨砂与反光：
#   · 卡片不透明、无 backdrop-filter、无顶部高光
#   · 背景只有一层极淡的顶部渐变，不做彩色光斑（避免与文字抢注意力）
#   · 强调靠「左侧细竖条 + 数字变色」，不用大面积彩色底块
#   · 仍守 4.5:1 对比度与 44px 触控
CSS_SOLID = """
:root{
  --color-background:#0b0e14;
  --color-surface:#141922;
  --color-surface-2:#1a2029;
  --color-foreground:#e6edf3;
  --color-muted-fg:#9aa7b8;
  --color-faint:#6e7a8a;
  --color-border:#232a35;
  --color-divider:#1d242e;
  --color-primary:#6ea8fe;
  --color-primary-soft:rgba(110,168,254,.12);
  --color-up:#f07167;
  --color-down:#3fb950;
  --color-warn:#d29922;
  --color-warn-soft:#1d1a16;
  --color-shadow:none;
  --r-sm:8px;--r-md:10px;--r-lg:14px;
}
*{margin:0;padding:0;box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB",
    "Microsoft YaHei",system-ui,sans-serif;
  background:radial-gradient(1100px 560px at 50% -18%,#131a26 0%,#0b0e14 68%);
  background-attachment:fixed;
  color:var(--color-foreground);font-size:15px;line-height:1.7;
  padding-bottom:32px;-webkit-font-smoothing:antialiased;min-height:100dvh;
}
.wrap{max-width:660px;margin:0 auto;padding:0 16px}
.num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1}

header{padding:30px 0 22px}
.brand{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
h1{font-size:21px;font-weight:600;letter-spacing:-.015em}
.brand .tagline{font-size:12px;color:var(--color-faint)}
.meta{margin-top:8px;font-size:12px;color:var(--color-muted-fg);
  display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.meta .sep{color:#2c3542}
.meta b{font-weight:500;color:#e6edf3}

/* 实心卡片：一条极细描边定形，不加投影、不加反光 */
section{background:var(--color-surface);border:1px solid var(--color-border);
  border-radius:var(--r-lg);padding:20px 18px;margin-bottom:14px}
.sec-h{display:flex;align-items:center;gap:9px;margin-bottom:15px}
.sec-h .idx{font-size:11px;font-weight:600;color:var(--color-primary);
  opacity:.8;letter-spacing:.1em;font-variant-numeric:tabular-nums}
.sec-h h2{font-size:15px;font-weight:600;letter-spacing:-.005em;color:#e9eff6}
.sec-h .link{margin-left:auto}

a.jump{display:inline-flex;align-items:center;gap:3px;min-height:44px;
  padding:0 2px;margin:-12px 0;font-size:11.5px;color:var(--color-faint);
  text-decoration:none;transition:color .18s ease}
a.jump:hover,a.jump:focus-visible{color:var(--color-primary)}
a.jump:focus-visible{outline:2px solid var(--color-primary);outline-offset:2px;
  border-radius:4px}
a.jump svg{flex:none}

.lede p{font-size:16px;line-height:1.88;letter-spacing:-.003em;color:#dfe7f0}
.lede p+p{margin-top:13px}
.lede p:first-child{font-weight:500;color:#eef4fa}

/* 指标区：一条横线隔开，卡片用比容器亮一档的实色 */
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));
  gap:8px;margin-top:20px;padding-top:20px;border-top:1px solid var(--color-divider)}
.metric{background:var(--color-surface-2);border:1px solid #202730;
  border-left:2px solid #232b36;border-radius:var(--r-md);
  padding:10px 12px;display:flex;align-items:center;gap:10px;min-height:56px}
.metric .ic{color:var(--color-faint);flex:none}
.metric .body{min-width:0}
.metric .k{font-size:11px;color:var(--color-muted-fg);line-height:1.4;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.metric .v{font-size:13.5px;font-weight:600;line-height:1.45;
  font-variant-numeric:tabular-nums;overflow-wrap:anywhere;color:#eaf1f8}
.metric.warn{border-left-color:var(--color-warn);background:#1b1915}
.metric.warn .ic{color:var(--color-warn)}
.metric.warn .v{color:#e3b341}

.alert{display:flex;gap:10px;padding:12px 0;
  border-bottom:1px solid var(--color-divider)}
.alert:last-child{border-bottom:none;padding-bottom:0}
.alert:first-child{padding-top:0}
.alert .ic{color:var(--color-warn);flex:none;margin-top:3px}
.alert .txt{flex:1;min-width:0}
.alert .name{font-size:14px;font-weight:600;line-height:1.5;color:#eaf1f8}
.alert .name span{font-weight:400;font-size:11.5px;color:var(--color-faint);
  margin-left:5px;font-variant-numeric:tabular-nums}
.alert .desc{font-size:12.5px;color:var(--color-muted-fg);line-height:1.68;margin-top:2px}
.quiet{display:flex;align-items:center;gap:8px;font-size:13.5px;
  color:var(--color-muted-fg);padding:2px 0}
.quiet .ic{color:var(--color-down);flex:none}

.feed{padding:16px 0;border-bottom:1px solid var(--color-divider)}
.feed:first-of-type{padding-top:0}
.feed:last-of-type{border-bottom:none;padding-bottom:0}
.feed-h{display:flex;align-items:center;gap:7px;margin-bottom:9px}
.feed-h .ic{color:var(--color-primary);opacity:.85;flex:none}
.feed-h h3{font-size:12.5px;font-weight:600;letter-spacing:.01em;
  color:var(--color-muted-fg)}
.feed-h .link{margin-left:auto;display:inline-flex}
.feed p{font-size:14.5px;line-height:1.8;color:#dbe4ee}
.feed p.muted{color:var(--color-muted-fg);font-size:13.5px}

.ai-item{padding:11px 0;border-top:1px solid var(--color-divider)}
.ai-item:first-of-type{border-top:none;padding-top:2px}
.ai-item .t{font-size:14px;font-weight:500;line-height:1.62;display:block;
  letter-spacing:-.002em;color:#e8eff7}
.ai-item .t .lane{font-size:10px;font-weight:600;color:var(--color-primary);
  background:var(--color-primary-soft);border-radius:4px;padding:1px 5px;
  margin-right:6px;vertical-align:1.5px;letter-spacing:.03em}
.ai-item .s{font-size:12.5px;color:var(--color-muted-fg);line-height:1.72;
  margin-top:3px;display:block}

.srclist{display:grid;grid-template-columns:repeat(auto-fit,minmax(138px,1fr));
  gap:8px}
a.src{display:flex;align-items:center;gap:8px;min-height:44px;padding:9px 12px;
  border-radius:var(--r-md);background:var(--color-surface-2);
  border:1px solid #202730;text-decoration:none;color:#dfe7f0;
  font-size:13px;font-weight:500;
  transition:background .18s ease,border-color .18s ease,color .18s ease}
a.src:hover,a.src:focus-visible{background:#1f2732;border-color:#33404f;color:#fff}
a.src:focus-visible{outline:2px solid var(--color-primary);outline-offset:1px}
a.src svg{flex:none;color:var(--color-faint)}
a.src:hover svg,a.src:focus-visible svg{color:var(--color-primary)}
a.src .go{margin-left:auto;color:var(--color-faint)}

footer{padding:10px 4px 0;font-size:11.5px;line-height:1.85;
  color:var(--color-faint)}
footer b{font-weight:500;color:var(--color-muted-fg)}
footer .row{display:flex;flex-wrap:wrap;gap:4px 10px}
footer .stale{color:var(--color-warn)}
footer .ok{color:var(--color-down)}
footer .bad{color:var(--color-warn)}

@media(prefers-reduced-motion:reduce){*{transition:none!important}}
@media(min-width:768px){
  .wrap{padding:0 24px}
  header{padding:44px 0 26px}
  h1{font-size:24px}
  section{padding:24px 22px}
  .lede p{font-size:16.5px}
}
"""

CSS = CSS_LIGHT


def fg_cn(rating):
    """美股恐惧贪婪指数档位的中文名"""
    return {"extreme fear": "极度恐惧", "fear": "恐惧", "neutral": "中性",
            "greed": "贪婪", "extreme greed": "极度贪婪"}.get(
                str(rating or "").lower(), rating or "—")


ICONS = {
    "gauge": '<circle cx="12" cy="12" r="9"/><path d="M12 12l3.6-3.6"/><path d="M12 3.5v1.6M20.5 12h-1.6M12 20.5v-1.6M3.5 12h1.6"/>',    "snow": '<path d="M12 2.5v19M2.5 12h19M5.2 5.2l13.6 13.6M18.8 5.2L5.2 18.8"/>',
    "shield": '<path d="M12 21.5s7.5-3.7 7.5-9.4V5.6L12 2.9 4.5 5.6v6.5c0 5.7 7.5 9.4 7.5 9.4z"/>',
    "trend-down": '<path d="M22 17l-8.5-8.5-5 5L2 7"/><path d="M16 17h6v-6"/>',
    "activity": '<path d="M2.5 12h4l3-8 5 16 3-8h4"/>',
    "coins": '<ellipse cx="12" cy="6" rx="8" ry="3.2"/><path d="M4 6v5c0 1.8 3.6 3.2 8 3.2s8-1.4 8-3.2V6"/><path d="M4 11v5c0 1.8 3.6 3.2 8 3.2s8-1.4 8-3.2v-5"/>',
    "alert": '<path d="M12 9.5v4.2M12 17.2h.01"/><path d="M10.3 3.9L2.2 17.6a2 2 0 001.7 3h16.2a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z"/>',
    "check": '<path d="M20 6.5L9.5 17 4 11.5"/>',
    "spark": '<path d="M12 3l1.9 5.1 5.1 1.9-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>',
    "users": '<circle cx="9" cy="8" r="3.4"/><path d="M2.8 20.2c0-3.4 2.8-5.6 6.2-5.6s6.2 2.2 6.2 5.6"/><path d="M16.2 5a3.4 3.4 0 010 6.6M17.6 14.9c2.1.5 3.6 2.2 3.6 4.5"/>',
    "message": '<path d="M20.5 12c0 4.1-3.8 7.4-8.5 7.4-1 0-2-.15-2.9-.42L4.5 20.5l1.3-3.7C4.4 15.4 3.5 13.8 3.5 12c0-4.1 3.8-7.4 8.5-7.4s8.5 3.3 8.5 7.4z"/>',
    "arrow-ur": '<path d="M7.5 16.5L16.5 7.5M9 7.5h7.5V15"/>',
    "link": '<path d="M10 13.5a4 4 0 006 .5l2.5-2.5a4 4 0 00-5.7-5.7L11.5 7"/><path d="M14 10.5a4 4 0 00-6-.5L5.5 12.5a4 4 0 005.7 5.7L12.5 17"/>',
    "flame": '<path d="M12 2.6s5.2 4.1 5.2 8.6a5.2 5.2 0 01-10.4 0c0-1.4.5-2.6 1.2-3.6.4 1.1 1.1 1.9 2 1.9 1.1 0 1.8-.9 1.8-2.1 0-1.5-.6-3.1-.8-4.8z"/>',
    "house": '<path d="M3.5 10.5L12 3.5l8.5 7v9a1.5 1.5 0 01-1.5 1.5H5a1.5 1.5 0 01-1.5-1.5z"/><path d="M9.5 20.5v-6h5v6"/>',
}


def icon(name, size=16, extra=""):
    return (f'<svg class="ic {extra}" width="{size}" height="{size}" viewBox="0 0 24 24" '
            f'fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>')


SRC = {
    # key: (按钮中文名, 域名标签, url)
    "xueqiu": ("雪球追踪", "cmb-tracker · 雪球块", "https://cmb-tracker.hellohopo.dpdns.org"),
    "market": ("实时行情", "market-live", "https://market-live.hellohopo.dpdns.org"),
    "xiaoxu": ("小旭恐惧", "xiaoxu-fear", "https://xiaoxu-fear.hellohopo.dpdns.org"),
    "cmb": ("银行追踪", "cmb-tracker", "https://cmb-tracker.hellohopo.dpdns.org"),
    "airadar": ("AI 雷达", "ai-radar", "https://ai-radar.hellohopo.dpdns.org"),
    "douban": ("豆瓣追踪", "douban-tracker", "https://douban-tracker.hellohopo.dpdns.org"),
    "xhs": ("资产热度", "xhs-heat", "https://xhs-heat.hellohopo.dpdns.org"),
    "nav": ("工具箱主页", "主页", "https://hellohopo.dpdns.org"),
}


def jump(key, label=None):
    _, domain, url = SRC[key]
    return (f'<a class="jump" href="{url}" target="_blank" rel="noopener" '
            f'title="{esc(domain)}">{esc(label or domain)}{icon("arrow-ur", 11)}</a>')


def _theme_color(theme):
    return "#1e3a8a" if theme == "light" else "#0b0e14"


def _pct_txt(v):
    """当前收益率的纯文本形态，如 -2.34% / +14.85%（不带箭头，供小字说明用）"""
    if v is None:
        return "—"
    try:
        n = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{n:+.2f}%"


def esc(s):
    return (str(s) if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render(f, narr, today, gen_at, theme="light"):
    weekday = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][
        datetime.strptime(today, "%Y-%m-%d").weekday()]
    narr = narr or {}

    css = CSS_GLASS if theme == "glass" else CSS_LIGHT
    # 玻璃版按设计系统建议加载 IBM Plex Sans（仅拉丁字符，中文自动回退系统字体）
    font = ('<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
            '<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:'
            'wght@400;500;600&display=swap" rel="stylesheet">') if theme == "glass" else ""
    scheme = "dark" if theme == "glass" else "light dark"
    body_cls = ""
    out = [f'<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
           f'<meta name="color-scheme" content="{scheme}">'
           f'<link rel="icon" type="image/png" sizes="192x192" href="icons/icon-192.png">'
           f'<link rel="apple-touch-icon" href="apple-touch-icon.png">'
           f'<link rel="manifest" href="manifest.json">'
           f'<meta name="theme-color" content="{_theme_color(theme)}">'
           f'<title>晚报 · 今日要点速览 {today}</title>{font}<style>{css}</style>'
           f'</head><body{body_cls}><div class="wrap">']

    # ── 页头 ──
    out.append(f'<header><div class="brand"><h1>晚报 · 今日要点速览</h1>'
               f'<span class="tagline">20:00 收盘复盘</span></div>'
               f'<div class="meta"><span>{today} {weekday}</span><span class="sep">·</span>'
               f'<span>生成于 <b>{gen_at}</b></span><span class="sep">·</span>'
               f'<span><b>{len(f["dates"])}</b> 个数据源</span></div></header>')

    # ── ① 今日三句话 ──
    lede = narr.get("lede") or []
    body = "".join(f"<p>{esc(x)}</p>" for x in lede) if lede else \
        '<p class="muted" style="color:var(--color-muted-fg);font-size:13.5px">叙述未生成</p>'

    # 指标卡
    cards = []
    x = f.get("xxfi") or {}
    if x:
        sig = x.get("contrarian_signal") or ""
        warn = sig in ("REDUCE", "SELL")
        cards.append(("gauge", "小旭 XXFI", f'{num(x.get("XXFI"), 1)} {sig}', warn))
    bd = f.get("bingdian") or {}
    if bd:
        cards.append(("snow", "冰点", bd.get("verdict_text") or "—", bool(bd.get("verdict"))))
    gd = f.get("guard") or {}
    if gd:
        cards.append(("shield", "国家队护盘", gd.get("verdict_text") or "—",
                      gd.get("verdict") not in ("none", None)))
    m8 = f.get("ma850") or {}
    if m8:
        # 标签已写「850 天线」，值只留判断结论（原话「局部进入 850 抄底区」→「局部进入」）
        v8 = (m8.get("verdict_text") or "—").replace("850 ", "").replace(" 850", "")
        v8 = v8.replace("抄底区", "").strip() or "—"
        cards.append(("trend-down", "850 天线", v8,
                      (m8.get("below_count") or 0) > 0))
    uf = f.get("us_fear") or {}
    if (uf.get("vix") or {}).get("price") is not None:
        cards.append(("activity", "VIX", num(uf["vix"]["price"]), False))
    tn = f.get("turnover")
    if tn:
        label = "两市成交" if tn.get("exact") else f'成交 {esc(tn.get("date"))[5:]}'
        cards.append(("coins", label, f'{yi(tn["total_yuan"])} 亿', not tn.get("exact")))

    metric_html = "".join(
        f'<div class="metric{" warn" if w else ""}">{icon(ic, 18)}'
        f'<div class="body"><div class="k">{esc(k)}</div><div class="v">{esc(v)}</div></div></div>'
        for ic, k, v, w in cards)

    # 资产热度（并入今日重点，作为第四块内容）
    buzz_block = ""
    if narr.get("buzz"):
        xh = f.get("xhs") or {}
        tone_stamp = f'{esc(xh.get("_date") or "")} · 参考车道'
        buzz_block = (f'<div class="buzz"><div class="buzz-h">{icon("flame", 15)}'
                      f'<span>资产热度雷达</span><span class="stamp">{tone_stamp}</span>'
                      f'<span class="link">{jump("xhs")}</span></div>'
                      f'<p>{esc(narr["buzz"])}</p></div>')

    out.append(f'<section><div class="sec-h"><span class="idx">01</span>'
               f'<h2>今日重点</h2></div>'
               f'<div class="lede">{body}</div>'
               f'<div class="metrics">{metric_html}</div>'
               f'{buzz_block}</section>')

    # ── ② 持仓提醒 ──
    h = f.get("holdings") or {}
    items = h.get("items") or []
    warns = [i for i in items if i.get("reminder")]
    if warns:
        rows = "".join(
            f'<div class="alert">{icon("alert", 16)}<div class="txt">'
            f'<div class="name">{esc(i["name"])}<span>'
            f'<span class="u">{esc(i.get("code"))}</span> · '
            f'<span class="u">{_pct_txt(i.get("current_profit_pct"))}</span> · '
            f'<span class="u">回落 {num(i.get("profit_drawdown_pct"), 1)} 点</span>'
            f'</span></div>'
            f'<div class="desc">{esc(i.get("reminder"))}</div></div></div>' for i in warns)
        note = ""
    else:
        n = len(items)
        rows = (f'<div class="quiet">{icon("check", 17)}'
                f'<span>{n} 个持仓标的今日均未触及提醒档位</span></div>' if n
                else f'<div class="quiet">{icon("check", 17)}<span>今日无持仓数据</span></div>')
        note = ""
    out.append(f'<section><div class="sec-h"><span class="idx">02</span><h2>持仓提醒</h2>'
               f'<span class="link">{jump("cmb")}</span></div>{rows}{note}</section>')

    # ── ③ 今日信息流 ──
    feeds = []

    if narr.get("sentiment"):
        feeds.append(
            f'<div class="feed"><div class="feed-h">{icon("gauge", 15)}<h3>情绪面 · 冰点 / 护盘 / 850线</h3>'
            f'<span class="link">{jump("xiaoxu")}</span></div>'
            f'<p>{esc(narr["sentiment"])}</p></div>')

    ar = f.get("airadar") or {}
    if ar.get("items"):
        # 用户定：AI 雷达只留一段汇总（100 字内），不再逐条罗列 top5。
        # 想看具体条目去 ai-radar 源站。
        n_top = ar.get("counts", {}).get("byLevel", {}).get("top") or 0
        cnt = ar.get("counts", {}).get("total") or len(ar["items"])
        stamp = f'{cnt} 条 · top {n_top}'
        if narr.get("ai"):
            feeds.append(
                f'<div class="feed"><div class="feed-h">{icon("spark", 15)}'
                f'<h3>AI 雷达</h3><span class="stamp">{stamp}</span>'
                f'<span class="link">{jump("airadar")}</span></div>'
                f'<p>{esc(narr["ai"])}</p></div>')

    xq = f.get("xueqiu") or {}
    if xq.get("daily_summary"):
        # 源头 xueqiu-tracker 的 daily_summary 本身就是「逐人分行」的 LLM 汇总，
        # 直接照抄，不再让本页的模型二次压缩——二次压缩会丢人（谷子地被挤掉过）。
        lines = [ln.strip() for ln in (xq.get("daily_summary") or "").split("\n") if ln.strip()]
        rows = "".join(
            f'<div class="vitem"><span class="who">{esc(ln.split("：", 1)[0])}</span>'
            f'<span class="say">{esc(ln.split("：", 1)[1] if "：" in ln else ln)}</span></div>'
            for ln in lines)
        fresh = "今日有更新" if (xq.get("new_count") or 0) > 0 else "今日无新发言"
        feeds.append(
            f'<div class="feed"><div class="feed-h">{icon("users", 15)}<h3>雪球大V</h3>'
            f'<span class="stamp">{fresh} · {xq.get("user_count") or len(lines)} 人</span>'
            f'<span class="link">{jump("xueqiu")}</span></div>{rows}</div>')

    if narr.get("douban") or (f.get("douban") or {}).get("daily_summary"):
        txt = narr.get("douban") or f["douban"].get("daily_summary")
        feeds.append(
            f'<div class="feed"><div class="feed-h">{icon("message", 15)}<h3>豆瓣楼主</h3>'
            f'<span class="link">{jump("douban")}</span></div><p>{esc(txt)}</p></div>')

    out.append(f'<section><div class="sec-h"><span class="idx">03</span>'
               f'<h2>今日信息流</h2></div>{"".join(feeds)}</section>')

    # ── ④ 源站直达 ──
    keys = ["market", "xiaoxu", "cmb", "airadar", "douban", "xhs"]
    srcs = "".join(
        f'<a class="src" href="{SRC[k][2]}" target="_blank" rel="noopener" '
        f'title="{esc(SRC[k][1])}">{icon("link", 14)}<span>{esc(SRC[k][0])}</span>'
        f'<span class="go">{icon("arrow-ur", 13)}</span></a>' for k in keys)
    out.append(f'<section><div class="sec-h"><span class="idx">04</span>'
               f'<h2>源站直达</h2><span class="link">{jump("nav", "主页")}</span></div>'
               f'<div class="srclist">{srcs}</div></section>')

    # ── 页脚 ──
    dates = "".join(
        f'<span>{esc(k)} {esc(v or "—")}'
        + (f' <span class="stale">非今日</span>' if v and v != today else "")
        + '</span>'
        for k, v in f["dates"].items())
    deg = f.get("ml_degraded") or []
    extra = f'<div class="row">market-live 降级：{esc("、".join(deg)) if deg else "无"}'
    if DEGRADED:
        extra += f' ｜ 抓取失败：{esc("、".join(DEGRADED))}'
    extra += '</div>'

    chk = f.get("_check") or {}
    if chk.get("passed") is True:
        chk_line = f'<div class="ok">{icon("check", 12)} 数字自检通过：叙述中每个数字都能在数据源中找到</div>'
    elif chk.get("passed") is False:
        chk_line = (f'<div class="bad">数字自检未通过：{esc("、".join(chk.get("violations") or [])[:60])}'
                    f' 未在数据源中找到，请以原始页面为准</div>')
    else:
        chk_line = ""

    out.append(f'<footer><div class="row">{dates}</div>{extra}{chk_line}'
               f'<div style="margin-top:6px">数字由程序直填，判断由模型基于同一份事实包生成。'
               f'要看清单一维度的原始列表，点上面的源站直达。</div></footer>')
    out.append('</div></body></html>')
    return "".join(out)


# ────────────────────────── 主流程 ──────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="报告日期，默认今天")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--reuse-narr", action="store_true", help="渲染时复用已生成的 narr.json")
    ap.add_argument("--theme", default="light", choices=["light", "glass"],
                    help="light=浅色（默认，线上用）；glass=玻璃拟态（设计系统建议方案）")
    args = ap.parse_args()

    today = args.date or NOW.strftime("%Y-%m-%d")
    gen_at = NOW.strftime("%H:%M")
    now = datetime.strptime(today, "%Y-%m-%d").replace(tzinfo=BJ)

    log(f"=== 晚报生成 {today}（生成时刻 {gen_at}）===")

    tasks = {
        "market": fetch_market,
        "xxfi": fetch_xxfi,
        "xiaoxu_extra": fetch_xiaoxu_extra,
        "cmb": fetch_cmb,
        "xueqiu": fetch_xueqiu,
        "douban": fetch_douban,
        "turnover": lambda: fetch_turnover(today),
        "airadar": lambda: fetch_airadar(now),
        # xhs-heat 2026-12-03 恢复：资产热度进「今日重点」（polo 定）
        "xhs": lambda: fetch_xhs(now),
    }
    raw = {}
    with ThreadPoolExecutor(max_workers=9) as ex:
        futs = {k: ex.submit(fn) for k, fn in tasks.items()}
        for k, fu in futs.items():
            try:
                raw[k] = fu.result(timeout=120)
                log(f"  [OK]   {k}")
            except Exception as e:      # noqa: BLE001
                log(f"  [FAIL] {k}: {e.__class__.__name__}: {e}")
                DEGRADED.append(k)

    facts = build_facts(raw, today)
    json.dump(facts, open(os.path.join(HERE, "facts.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    packet = build_packet(facts)
    open(os.path.join(HERE, "packet.txt"), "w", encoding="utf-8").write(packet)
    log(f"  事实包 {len(packet)} 字符")

    narr = None
    check = {"violations": [], "passed": None}
    _np = os.path.join(HERE, "narr.json")
    if args.reuse_narr and os.path.exists(_np):
        narr = json.load(open(_np, encoding="utf-8"))
        log("  复用已有 narr.json（不调 LLM）")
    elif not args.no_llm:
        log("  调用 LLM 生成叙述…")
        narr = parse_json_block(call_llm(build_prompt(facts, packet)))
        if narr:
            bad = verify_numbers(narr, packet)
            if bad:
                log(f"  ⚠️ 数字核对 {len(bad)} 处可疑：{[b[0] for b in bad][:5]}")
                log("  带违规提示重试一次…")
                narr2 = parse_json_block(call_llm(build_prompt(facts, packet, bad)))
                if narr2:
                    bad2 = verify_numbers(narr2, packet)
                    log(f"  重试后剩余 {len(bad2)} 处可疑")
                    if len(bad2) <= len(bad):
                        narr, bad = narr2, bad2
                check["violations"] = [b[0] for b in bad]
                check["passed"] = not bad
            else:
                log("  ✅ 数字核对通过（narr 内所有数字均在事实包中）")
                check["passed"] = True
            json.dump(narr, open(os.path.join(HERE, "narr.json"), "w", encoding="utf-8"),
                      ensure_ascii=False, indent=1)
        else:
            log("  叙述生成失败，降级为数据版")
    facts["_check"] = check

    html = render(facts, narr, today, gen_at, args.theme)
    name = "evening.html" if args.theme == "light" else f"evening_{args.theme}.html"
    out = os.path.join(HERE, name)
    open(out, "w", encoding="utf-8").write(html)
    log(f"=== 完成：{out}（{len(html)} 字符）===")


if __name__ == "__main__":
    main()
