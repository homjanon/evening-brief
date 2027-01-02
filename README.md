# 晚报 · 今日要点速览

工作日每天 20:30 把 7 个自建站点的当日数据汇总成一份「看一眼就够」的速览页。

**线上地址**：https://evening.hellohopo.dpdns.org

## 设计原则

**能让 AI 提炼的就让它提炼，要看原始列表请点源站直达。**

页面上只保留四个区块：**今日重点**（三句话 + 6 个指标卡 + 资产热度雷达）/ 持仓提醒 / 今日信息流 / 源站直达。没有行情表格——那些数据在各自的源站上本来就更全。

## 数据源

| 站点 | 取的是什么 | 取数通道 |
|---|---|---|
| market-live | 指数、商品、估值、美股、XXFI、冰点、广度、VIX | `/api/data`（CF Worker 实时） |
| xiaoxu-fear | XXFI 主表、冰点、国家队护盘、850 天线、两市成交额缓存 | `xxfi_report.json` 直连 + `output/*.json` 经 raw |
| cmb-tracker | 持仓回撤与提醒、六银行五维 | `output/cmb_report.json`、`data/holdings_drawdown.json` |
| xueqiu-tracker | 雪球大V 每日观点汇总（逐人） | `data/latest.json` |
| douban-tracker | 豆瓣楼主今日总览 | `data/latest.json` 直连 |
| ai-radar | AI 雷达（同事件去重后取 top5，最终只输出一段汇总） | `daily/<date>.json` |
| xhs-heat | 资产热度雷达（**只消费当日资讯原文**） | `daily/<date>.json` 的 `reference.news` |

**成交额**取自 xiaoxu-fear 的 `output/_turnover_cache.json`——和冰点 D4 的放量倍数同源，口径一致。

取数通道策略：本地跑优先走自建 CF 代理（`proxy.hellohopo.dpdns.org`），GitHub Actions 上优先 raw 直连。

## 三道防错

1. **数字核对器**：LLM 写完的每个数字必须能在事实包里逐字找到，否则带违规项重试一次；页面底部会显示自检结果。
2. **数据日期标注**：每个源都标数据日期，非今日的在页面和事实包里都标出来；成交额若不是今天的，会写死「今日尚未更新，禁止引用」，防止把昨天的量配今天的价。
3. **AI 条目同事件去重**：中文二字词重合 ≥4 或英文实体重合 ≥2 视为同一事件，只留一条。

## 本地运行

```bash
python build_evening.py               # 完整版（调 LLM）
python build_evening.py --no-llm      # 只出数据骨架
python build_evening.py --reuse-narr  # 复用上次的 narr.json，不调 LLM
python build_evening.py --date 2026-12-03
python selftest.py                    # 离线自测（去重 / 数字校验 / 单位换算）
```

本脚本**只用 Python 标准库**，不需要 pip install。

LLM 后端按环境变量优先级自动选择：`AGNES_API_KEY` → `GEMINI_API_KEY` → `SENSENOVA_API_KEY`；本地没有环境变量时读 `~/.workbuddy/models.json`。详见下方「LLM 三档降级链」。

产物：`evening.html`（页面）、`facts.json`（事实结构）、`packet.txt`（喂给模型的文本）、`narr.json`（模型输出）。

## 部署

- **触发**：无 GitHub schedule。由 Cloudflare Worker `qdii-dispatch` **工作日 20:30（北京）** 调 `workflow_dispatch`（**周末不发**）。

  20:00 → 20:30 的调整理由（2026-12-03）：把上游数据压到最近——xhs-heat 改到 20:10、douban 新增 20:00 一轮，晚报 20:30 拿到的是 20 分钟前和 30 分钟前的产物；market-live 同步从 19:45 那轮变成 20:15 那轮（始终落后 15 分钟）。
- **交易日门控**（2027-01-02 加）：Worker 的 `weekdays` 只挡周末，挡不住法定假日
  ——`2027-01-01`（元旦周五）曾照常跑，拿 12-31 旧数据产出了一篇「当日」晚报。
  现在 workflow 多一个 `交易日门控` 步骤：调 `trade_calendar.is_trade_day()`，
  非交易日写 `trade=0` → 后续步骤全 skip（**job 仍是绿，不是失败**）。
  判据唯一来源 `trade_calendar.py`（纯标准库，内置 2026/2027 法定假期表）。
  手动补跑可勾 `force=true` 绕过门控。
- **Pages**：main 分支 `/docs`，CNAME `evening.hellohopo.dpdns.org`。

### LLM 三档降级链（移植 xhs-heat `scripts/llm_chain.py`，polo 2026-11-26 定稿）

| 顺序 | 模型 | 要点 |
|---|---|---|
| 1 | Agnes `agnes-3.0-flash` | 主力，免费不限量；必须关内部思考（`chat_template_kwargs.enable_thinking=false`），否则思考内容挤空可见输出 |
| 2 | Gemini `gemini-3.5-flash-lite` | 第二档，额度独立 |
| 3 | SenseNova `sensenova-6.8-flash-lite` | 末位兜底；必须 `thinking:{type:disabled}`，否则思维链写进 content 并吃光 max_tokens |

**纪律**：429 / 超时 / 5xx → 换下一档；401/403/404/410 → 永久跳过该档；全部失败 → 页面降级为数据骨架，**不中断发布**（workflow 会给 warning）。

**Secrets**（设一个即可）：`AGNES_API_KEY` / `GEMINI_API_KEY` / `SENSENOVA_API_KEY`。

本地没有环境变量时，回退读 `~/.workbuddy/models.json`（开发用）。

## 目录

```
build_evening.py          取数 → 事实包 → LLM → HTML（单文件，纯标准库）
selftest.py               离线自测
shot.py                   本地截图检查（需要 playwright + 系统 Edge）
.github/workflows/evening.yml
docs/index.html           产物（由 Actions 生成并提交）
```

仅供个人研究，非投资建议。
