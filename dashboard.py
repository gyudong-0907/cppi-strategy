"""CPPI 대시보드 — 원장 + Cell 11의 weekly 표로 HTML 한 장 생성
외부 라이브러리·인터넷 없이 열림 (차트는 페이지 안의 SVG로 그림)
노트북 Cell 12에서 daily_nav(...) → build_dashboard(...) 순서로 호출
"""
import json
import re
from datetime import date
from pathlib import Path

import pandas as pd


def _f(x, nd=4):
    return None if x is None or pd.isna(x) else round(float(x), nd)


def daily_nav(trades, flows, cycles, close_spy, close_bil, fr, upto, exec_days=()):
    """일간 NAV·floor (각 거래일 종가 기준, 그날 체결·입금·분배락까지 반영)"""
    first = trades["trade_date"].min()
    days = [d for d in close_spy.index if first <= d <= upto and d in close_bil.index]
    ex = set(pd.DatetimeIndex(exec_days)) if len(exec_days) else set()
    out = []
    for d in days:
        t = trades[trades["trade_date"] <= d]
        s = t["side"].map({"BUY": 1, "SELL": -1})
        q = (t["qty"] * s).groupby(t["ticker"]).sum()
        f = flows[flows["date"] <= d]
        cash = f["amount"].sum() - (t["amount"] * s + t["fee"]).sum()
        qs, qb = int(q.get("SPY", 0)), int(q.get("BIL", 0))
        nav = qs * close_spy[d] + qb * close_bil[d] + cash
        cy = cycles[cycles["start"] <= d].iloc[-1]
        mid = flows.loc[(flows["type"] == "투입") & (flows["date"] > cy["start"]) & (flows["date"] <= d), "amount"].sum()
        out.append({"d": str(d.date()), "nav": _f(nav, 2), "floor": _f(fr * (cy["start_nav"] + mid), 2),
                    "contrib": _f(f.loc[f["type"] == "투입", "amount"].sum(), 2),
                    "spy": _f(close_spy[d], 2), "bil": _f(close_bil[d], 2),
                    "qs": qs, "qb": qb, "cyc": int(cy["cycle_id"]), "ex": d in ex})
    return out


def perf(daily, adj_spy, adj_bil, fees=0.0, contributed=0.0, mix=0.40, fee_by_day=None):
    """성과 지표 — 분할 투입이 있어 시간가중수익률(TWR)로 계산
    CPPI 일간 수익률 = 당일 NAV / (전일 NAV + 당일 투입) − 1   (투입은 시가에 들어온다고 봄)
    벤치마크 = KIS 수정주가(MODP=1, 분배금 재투자) 기준, 첫 매매 전날 종가 = 100"""
    import numpy as np
    d = pd.DataFrame(daily)
    d["d"] = pd.to_datetime(d["d"])
    d = d.set_index("d")
    base = adj_spy.index[adj_spy.index < d.index[0]].max()
    days = pd.DatetimeIndex([base]).append(d.index)
    inj = d["contrib"].diff().fillna(d["contrib"].iloc[0])
    r_c = d["nav"] / (d["nav"].shift(1).fillna(0) + inj) - 1
    r_s = adj_spy.reindex(days).pct_change().iloc[1:].values
    r_b = adj_bil.reindex(days).pct_change().iloc[1:].values
    R = pd.DataFrame({"CPPI": r_c.values, "SPY": r_s, f"SPY{mix*100:.0f}/BIL{(1-mix)*100:.0f}": mix * r_s + (1 - mix) * r_b,
                      "BIL": r_b}, index=d.index)
    idx = pd.concat([pd.DataFrame(1.0, index=[base], columns=R.columns), (1 + R).cumprod()]) * 100

    metrics = {}
    for c in R.columns:
        dd = idx[c] / idx[c].cummax() - 1
        metrics[c] = {"cum": float(idx[c].iloc[-1] / 100 - 1), "vol": float(R[c].std(ddof=1) * np.sqrt(252)),
                      "mdd": float(dd.min()), "worst": float(R[c].min()), "best": float(R[c].max())}
    gross = None
    if fee_by_day is not None:   # 수수료를 안 냈다면: NAV + 그날까지 낸 수수료 누계로 같은 TWR 계산
        cf = fee_by_day.groupby(level=0).sum().reindex(d.index, fill_value=0).cumsum()
        g = d["nav"] + cf
        gross = float((g / (g.shift(1).fillna(0) + inj)).prod() - 1)
    down, up = R["SPY"] < 0, R["SPY"] > 0
    cush = (d["nav"] - d["floor"]) / d["nav"]
    w = d["qs"] * d["spy"] / d["nav"]
    extra = {
        "down_cap": float(R.loc[down, "CPPI"].mean() / R.loc[down, "SPY"].mean()) if down.any() else None,
        "up_cap": float(R.loc[up, "CPPI"].mean() / R.loc[up, "SPY"].mean()) if up.any() else None,
        "n_down": int(down.sum()), "n_up": int(up.sum()),
        "min_cush": float(cush.min()), "min_cush_d": str(cush.idxmin().date()),
        "avg_w": float(w.mean()), "fees": float(fees), "gross": gross,
        "mwr": float(d["nav"].iloc[-1] / d["contrib"].iloc[-1] - 1), "fee_pct": float(fees / contributed) if contributed else None,
        "start": str(base.date()), "end": str(d.index[-1].date()), "n_days": int(len(R)),
    }
    return {"dates": [str(x.date()) for x in idx.index], "cols": list(R.columns),
            "idx": {c: [round(float(v), 4) for v in idx[c]] for c in R.columns}, "metrics": metrics, "extra": extra}


def build_dashboard(weekly, flows, cycles, out_path, fr=0.90, m=4.0, daily=None, perf_data=None,
                    title="CPPI 운용 현황", org="", comment="", events=(), notes=(), week_notes=None):
    """토스 테마 대시보드 — 운용 코멘트(이번 주 주문)·차트 주석·특이사항·각주 포함"""
    data = _payload(weekly, flows, cycles, fr, m, daily, perf_data)
    data["fs"] = _memo(flows, daily, title, org, comment, events, notes, week_notes)
    html = TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    Path(out_path).write_text(html, encoding="utf-8")
    return Path(out_path)


def _memo(flows, daily, title, org, comment, events, notes, week_notes, headline="", author=""):
    inj = flows[flows["type"] == "투입"]
    return {
        "title": title, "org": org, "author": author, "headline": headline or "", "comment": comment or "",
        "events": [{"d": str(pd.Timestamp(d).date()), "label": str(l)} for d, l in events],
        "notes": [str(x) for x in notes], "week_notes": {str(pd.Timestamp(k).date()): str(v) for k, v in (week_notes or {}).items()},
        "inception": str(pd.Timestamp(daily[0]["d"]).date()) if daily else "", "n_inj": int(len(inj)),
        "contrib_total": float(inj["amount"].sum()), "today": str(date.today()),
    }


def build_factsheet(weekly, flows, cycles, out_path, fr=0.90, m=4.0, daily=None, perf_data=None,
                    title="CPPI 전략 운용 보고", org="", headline="", comment="",
                    events=(), notes=(), week_notes=None, author=""):
    """제출용 팩트시트 — 헤드라인·코멘트·특이사항은 직접 쓴 글이 들어가는 자리
    events: [("2026-12-15", "cushion 최저"), ...]  차트에 주석으로 표시 (사이클 시작은 자동)
    notes: ["규칙과 다르게 처리한 거래 ...", ...]   운용상 특이사항 (비어 있으면 칸 자체를 숨김)
    week_notes: {"2026-12-04": "사이클 2 시작", ...} 주간 기록 '비고' 칸"""
    data = _payload(weekly, flows, cycles, fr, m, daily, perf_data)
    data["fs"] = _memo(flows, daily, title, org, comment, events, notes, week_notes, headline, author)
    html = TEMPLATE_FS.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    Path(out_path).write_text(html, encoding="utf-8")
    return Path(out_path)


def _payload(weekly, flows, cycles, fr, m, daily, perf_data):
    rows = []
    for _, r in weekly.iterrows():
        rows.append({
            "n": int(r["주차"]), "d": str(r["체결일"]), "sig": str(r["시그널일"]),
            "cyc": int(r["사이클"]), "start": r["사이클 시작"] == "시작",
            "spy_px": _f(r["SPY 종가"]), "bil_px": _f(r["BIL 종가"]),
            "V": _f(r["V (투입 후)"]), "floor": _f(r["floor"]), "cushion": _f(r["cushion"]),
            "contrib": _f(r["투입 누계"]), "tgt": _f(r["SPY 목표 비중"]),
            "w_spy": _f(r["주문 후 SPY 비중"]), "w_bil": _f(r["주문 후 BIL 비중"]), "w_cash": _f(r["주문 후 현금 비중"]),
            "q_spy": int(r["주문 후 SPY"]), "q_bil": int(r["주문 후 BIL"]), "cash1": _f(r["주문 후 현금"]),
            "o_spy": int(r["SPY 주문"]), "o_bil": int(r["BIL 주문"]), "status": r["상태"],
            "ret": _f(r["투입 대비 수익률"]),
        })
    last = weekly.iloc[-1]
    spy_after = last["주문 후 SPY"] * last["SPY 종가"]
    drop = (last["주문 후 NAV"] - last["floor"]) / spy_after if spy_after else None
    cy = cycles.sort_values("start").iloc[-1]
    start, end, asof = pd.Timestamp(cy["start"]).date(), pd.Timestamp(cy["end"]).date(), pd.Timestamp(last["시그널일"]).date()
    contrib_prev = float(last["투입 누계"] - last["투입"])

    kpi = {
        "asof": str(asof), "ex": str(last["체결일"]), "status": last["상태"],
        "nav0": float(last["주문 전 NAV"]), "contrib": contrib_prev, "V": float(last["V (투입 후)"]),
        "floor": float(last["floor"]), "cushion": float(last["cushion"]),
        "cycle": int(cy["cycle_id"]), "cyc_start": str(start), "cyc_end": str(end),
        "start_nav": float(cy["start_nav"]), "dday": (end - date.today()).days,
        "elapsed": max(0.0, min(1.0, (asof - start).days / max(1, (end - start).days))),
        "drop": _f(drop), "drop_px": _f(last["SPY 종가"] * (1 - drop)) if drop is not None else None,
        "spy_px": float(last["SPY 종가"]), "bil_px": float(last["BIL 종가"]),
        "tgt": float(last["SPY 목표 비중"]), "w_spy": float(last["주문 후 SPY 비중"]),
        "o_spy": int(last["SPY 주문"]), "o_bil": int(last["BIL 주문"]), "cash1": float(last["주문 후 현금"]),
        "fr": fr, "m": m,
    }

    hold = []
    for k, px in (("SPY", last["SPY 종가"]), ("BIL", last["BIL 종가"])):
        q = int(last[f"주문 전 {k}"])
        hold.append({"k": k, "q": q, "px": float(px), "val": float(q * px), "avg": float(last[f"{k} 평단"]),
                     **{c: float(last[f"{k} {c}"]) for c in ("실현손익", "평가손익", "분배금 누적", "수수료 누적", "총손익")}})
    hold.append({"k": "현금", "val": float(last["주문 전 현금"])})

    divs = []
    for _, r in flows[flows["type"] == "분배금"].sort_values("date").iterrows():
        note = str(r["note"])
        mk = re.match(r"^\[(\w+) [\d-]+\] 주당 ([\d.]+)(?:\((\S+?)\))?×(\d+)주", note)
        divs.append({"d": str(pd.Timestamp(r["date"]).date()), "k": mk.group(1) if mk else "",
                     "dps": float(mk.group(2)) if mk else None, "src": (mk.group(3) or "") if mk else "",
                     "q": int(mk.group(4)) if mk else None, "amt": float(r["amount"]),
                     "state": "확정" if "확정" in note else "추정"})

    return {"rows": rows, "kpi": kpi, "hold": hold, "divs": divs, "daily": daily or [], "perf": perf_data}


TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CPPI 운용 현황</title>
<meta name="claude:search" content="A portfolio dashboard for a CPPI strategy that splits money between SPY and BIL with a weekly rebalance. It opens with this week's orders, then NAV against the floor with event notes, period returns against benchmarks, holdings, distributions, a weekly log, disclosures and footnotes. Finance-app style rounded cards in light and dark mode.">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/web/variable/pretendardvariable.min.css">
<style>
@font-face { font-family: "Pretendard Local"; src: url("fonts/PretendardVariable.woff2") format("woff2-variations"),
  url("fonts/PretendardVariable.woff2") format("woff2"); font-weight: 45 920; font-display: swap; }
:root { color-scheme: light dark;
  --bg: light-dark(#f2f4f6, #0f0f12); --card: light-dark(#ffffff, #1b1b20); --fill: light-dark(#f9fafb, #24242a); --line: light-dark(#e5e8eb, #2c2c33);
  --t1: light-dark(#191f28, #f2f2f3); --t2: light-dark(#4e5968, #c3c3c6); --t3: light-dark(#8b95a1, #8a8a91); --t4: light-dark(#c4cad1, #4a4a52);
  --blue: light-dark(#3182f6, #4593fc); --blue-weak: light-dark(#e8f3ff, #1d2a40);
  --up: light-dark(#f04452, #f45c6a); --down: light-dark(#3182f6, #4593fc); --mark: light-dark(#fe9800, #ffab2e);
  --sky: light-dark(#90c2ff, #3c6aa8); --cash: light-dark(#d1d6db, #3a3a42); }
.big { font-size: 30px; font-weight: 800; letter-spacing: -0.02em; margin-top: 10px }
.bar.cu { display: flex; gap: 2px; background: none }
.bar.cu div { border-radius: 0 } .bar.cu div:first-child { border-radius: 999px 0 0 999px } .bar.cu div:last-child { border-radius: 0 999px 999px 0 }
.bar-lab { display: flex; justify-content: space-between; font-size: 13px; color: var(--t3) } .bar-lab b { color: var(--t1); font-weight: 600 }
.legend i.sq { width: 10px; height: 10px; border: 0; border-radius: 3px }
:root[data-theme=light] { color-scheme: light } :root[data-theme=dark] { color-scheme: dark }
* { box-sizing: border-box; min-width: 0 }
body { margin: 0; background: var(--bg); color: var(--t1); -webkit-font-smoothing: antialiased; overflow-x: clip;
  font: 15px/1.55 "Pretendard Local", "Pretendard Variable", Pretendard, -apple-system, "Apple SD Gothic Neo", "Malgun Gothic", system-ui, sans-serif;
  letter-spacing: -0.01em; font-variant-numeric: tabular-nums; }
main { max-width: 1120px; margin: 0 auto; padding: 28px 20px 48px; }
.top { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; flex-wrap: wrap; margin-bottom: 20px }
.top .org { color: var(--t3); font-size: 13px; font-weight: 600 }
.top h1 { margin: 2px 0 0; font-size: 30px; font-weight: 800; letter-spacing: -0.03em; line-height: 1.2 }
.top .meta { color: var(--t3); font-size: 13px; text-align: right }
.layout { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: 16px }
.col { display: flex; flex-direction: column; gap: 16px }
.row2 { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 16px }
@media (max-width: 920px) { .layout, .row2 { grid-template-columns: minmax(0, 1fr) } }
.card { background: var(--card); border-radius: 20px; padding: 24px }
.stack > .card, .stack > .row2 { margin-top: 16px }
.card h3 { margin: 0; font-size: 17px; font-weight: 700; display: flex; justify-content: space-between; align-items: baseline; gap: 10px; flex-wrap: wrap }
.card h3 small { color: var(--t3); font-size: 13px; font-weight: 500 }
.desc { color: var(--t3); font-size: 13px; margin: 4px 0 14px }
.hero { display: flex; flex-direction: column }
.hero .lab { color: var(--t2); font-size: 15px; font-weight: 600 }
.hero .num { font-size: 36px; font-weight: 800; letter-spacing: -0.03em; margin: 4px 0 }
.hero .sub { display: flex; gap: 6px 16px; flex-wrap: wrap; font-size: 15px; font-weight: 600 }
.hero .sub .k { color: var(--t3); font-weight: 500; margin-right: 4px }
.hero .risk { margin-top: 14px; padding: 12px 14px; background: var(--fill); border-radius: 12px; font-size: 14px; color: var(--t2); display: flex; gap: 6px 18px; flex-wrap: wrap }
.hero .risk b { color: var(--t1) }
#c-nav { flex: 1; min-height: 300px }
.up { color: var(--up) } .down { color: var(--down) } .flat { color: var(--t2) }
.seg { display: inline-flex; background: var(--fill); border-radius: 10px; padding: 3px }
.seg button { border: 0; background: transparent; color: var(--t3); font: inherit; font-size: 13px; font-weight: 600; padding: 6px 14px; min-height: 32px; border-radius: 8px; cursor: pointer }
.seg button.on { background: var(--card); color: var(--t1); box-shadow: 0 1px 2px rgba(0,0,0,.08) }
.seg button:focus-visible { outline: 2px solid var(--blue) }
.hero .seg { align-self: flex-start; margin: 18px 0 6px }
.chart { position: relative; width: 100% }
.chart svg { display: block; width: 100%; overflow: visible }
.chart text { fill: var(--t3); font-size: 12px }
.chart text.ev { fill: var(--t2); font-weight: 600 }
.legend { display: flex; gap: 14px; flex-wrap: wrap; color: var(--t3); font-size: 12.5px; margin-top: 6px }
.legend i { display: inline-block; width: 14px; height: 0; border-top: 2.5px solid; vertical-align: middle; margin-right: 6px }
.tip { position: absolute; pointer-events: none; background: var(--t1); color: var(--card); border-radius: 10px; padding: 9px 11px; font-size: 12.5px; white-space: nowrap; display: none; z-index: 5; line-height: 1.6 }
.tip .r { display: flex; justify-content: space-between; gap: 18px } .tip .m { opacity: .7 }
ol.orders { margin: 10px 0 0; padding: 0; list-style: none; counter-reset: o }
ol.orders li { counter-increment: o; display: grid; grid-template-columns: 28px minmax(0, 1fr) auto; gap: 12px; align-items: center; padding: 12px 0 }
ol.orders li + li { border-top: 1px solid var(--line) }
ol.orders li::before { content: counter(o); width: 28px; height: 28px; border-radius: 50%; background: var(--blue-weak); color: var(--blue); display: grid; place-items: center; font-weight: 700; font-size: 13px }
ol.orders b { font-size: 17px; font-weight: 700 }
ol.orders small { display: block; color: var(--t3); font-size: 13px; margin-top: 1px }
ol.orders .amt { color: var(--t2); font-weight: 600; font-size: 14px }
.after { color: var(--t3); font-size: 13px; border-top: 1px solid var(--line); padding-top: 12px; margin-top: 4px; line-height: 1.7 }
.after b { color: var(--t1); font-weight: 600 }
.bar { height: 8px; border-radius: 999px; background: var(--fill); overflow: hidden; margin: 14px 0 8px }
.bar div { height: 100%; background: var(--blue); border-radius: 999px }
.kv { display: flex; justify-content: space-between; font-size: 14px; padding: 7px 0 }
.kv + .kv { border-top: 1px solid var(--line) }
.kv span:first-child { color: var(--t3) } .kv span:last-child { font-weight: 600 }
.perf { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 28px; align-items: start }
@media (max-width: 920px) { .perf { grid-template-columns: minmax(0, 1fr) } }
.scroll { overflow-x: auto }
table { border-collapse: collapse; width: 100%; font-size: 13.5px }
th, td { padding: 9px 8px; text-align: right; white-space: nowrap; border-bottom: 1px solid var(--line) }
th { color: var(--t3); font-weight: 600; font-size: 12px; vertical-align: bottom }
th:first-child, td:first-child { text-align: left; padding-left: 0 }
td.l, th.l { text-align: left; white-space: normal; min-width: 9em }
tr.me td { font-weight: 700 } tr.me td:first-child { color: var(--blue) }
tr:last-child td { border-bottom: 0 }
.cap { color: var(--t3); font-size: 13px; margin-top: 12px; line-height: 1.6 }
.cap b { color: var(--t1); font-weight: 600 }
.item { display: flex; align-items: center; gap: 12px; padding: 14px 0 }
.item + .item { border-top: 1px solid var(--line) }
.logo { width: 40px; height: 40px; border-radius: 50%; display: grid; place-items: center; font-weight: 800; font-size: 12px; color: #fff; flex: none }
.item .main { flex: 1 } .item .name { font-weight: 700; font-size: 16px } .item .sub { color: var(--t3); font-size: 13px; margin-top: 2px }
.item .right { text-align: right } .item .right .v { font-weight: 700; font-size: 16px } .item .right .s { font-size: 13px; font-weight: 600; margin-top: 2px }
.break { display: flex; gap: 4px 12px; flex-wrap: wrap; font-size: 12.5px; color: var(--t3); margin: -6px 0 6px 52px }
.tag { font-size: 11.5px; font-weight: 600; padding: 2px 7px; border-radius: 6px; background: var(--fill); color: var(--t3); margin-left: 6px; white-space: nowrap }
.tag.ok { background: var(--blue-weak); color: var(--blue) }
ul.notes { margin: 6px 0 0; padding: 0; list-style: none; font-size: 14.5px }
ul.notes li { padding: 11px 0 11px 18px; position: relative }
ul.notes li + li { border-top: 1px solid var(--line) }
ul.notes li::before { content: ""; position: absolute; left: 2px; top: 19px; width: 7px; height: 7px; border-radius: 50%; background: var(--mark) }
footer { color: var(--t3); font-size: 12.5px; line-height: 1.7; margin-top: 20px; padding: 0 4px }
footer ol { margin: 4px 0 0; padding-left: 18px }
@media (max-width: 600px) { main { padding: 20px 14px 40px } .card { padding: 20px 18px; border-radius: 18px } .top h1 { font-size: 26px } .hero .num { font-size: 30px }
  .scroll .name { position: sticky; inset-inline-start: 0; background: var(--card) } }
@media print { .seg { display: none } }
</style>
</head>
<body>
<main>
  <div class="top">
    <div><div class="org" id="org"></div><h1 id="title">CPPI 운용 현황</h1></div>
    <div class="meta" id="meta"></div>
  </div>

  <div class="layout">
    <div class="card hero">
      <div class="lab" id="hero-lab"></div>
      <div class="num" id="hero-num"></div>
      <div class="sub" id="hero-sub"></div>
      <div class="seg" id="seg"><button data-v="cycle" class="on" id="seg-cyc">이번 사이클</button><button data-v="all" id="seg-all">전체</button></div>
      <div class="chart" id="c-nav"></div>
      <div class="legend"><span><i style="border-color:var(--blue)"></i>NAV</span><span><i style="border-color:var(--t3);border-top-style:dashed"></i>floor</span>
        <span><svg width="10" height="9" style="vertical-align:middle;margin-right:6px"><path d="M5 0L10 9H0Z" fill="var(--t3)"/></svg>분배락</span></div>
    </div>

    <div class="col">
      <div class="card">
        <h3><span>운용 코멘트</span><small id="cmt-when"></small></h3>
        <ol class="orders" id="orders"></ol>
        <div class="after" id="after"></div>
      </div>
      <div class="card">
        <h3><span>floor까지 여유</span><small>주문 후 보유 · SPY 단독 하락 가정</small></h3>
        <div class="big" id="drop"></div>
        <div class="desc" id="drop-sub" style="margin:2px 0 0"></div>
        <div class="bar cu" id="cu-bar"></div>
        <div class="bar-lab" id="cu-lab"></div>
      </div>
      <div class="card">
        <h3><span id="cyc-title"></span><small id="cyc-d"></small></h3>
        <div class="bar"><div id="cyc-prog"></div></div>
        <div id="cyc-kv"></div>
      </div>
    </div>
  </div>

  <div class="stack">
    <div class="card">
      <h3><span>성과</span><small id="perf-when"></small></h3>
      <p class="desc">시간가중수익률 · 벤치마크는 분배금 재투자</p>
      <div class="perf">
        <div class="chart" id="c-perf"></div>
        <div>
          <div class="scroll"><table id="t-ret"></table></div>
          <div class="cap" id="ret-cap"></div>
        </div>
      </div>
    </div>

    <div class="row2">
      <div class="card">
        <h3><span>보유 종목</span><small id="hold-when"></small></h3>
        <div id="hold"></div>
      </div>
      <div class="card">
        <h3><span>분배금</span><small>세후 · 분배락일 반영</small></h3>
        <div id="divs"></div>
      </div>
    </div>

    <div class="card">
      <h3><span>비중 변화</span><span class="seg" id="seg-w"><button data-w="bar" class="on" id="w-bar">주간 막대</button><button data-w="line" id="w-line">주간 선</button></span></h3>
      <p class="desc" id="w-desc"></p>
      <div class="chart" id="c-w"></div>
      <div class="legend"><span><i class="sq" style="background:var(--blue)"></i>SPY</span><span><i class="sq" style="background:var(--sky)"></i>BIL</span>
        <span><i class="sq" style="background:var(--cash)"></i>현금</span><span><i id="lg-tgt" style="border-color:var(--t1)"></i>SPY 목표</span></div>
    </div>

    <div class="card">
      <h3><span>주간 기록</span><small>체결일 기준 · 신호는 전 거래일 종가</small></h3>
      <div class="scroll" style="margin-top:8px"><table id="t-week"></table></div>
    </div>

    <div class="card">
      <h3>운용상 특이사항</h3>
      <ul class="notes" id="notes"></ul>
    </div>
  </div>

  <footer><ol id="fn"></ol></footer>
</main>

<script>
{
const DATA = __DATA__;
const R = DATA.rows, K = DATA.kpi, D = DATA.daily, PF = DATA.perf, FS = DATA.fs, X = PF ? PF.extra : {}, M = PF ? PF.metrics : {};
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const money = (v, d = 2) => v == null ? '–' : (v < 0 ? '−$' : '$') + Math.abs(v).toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
const smoney = (v, d = 2) => v == null ? '–' : (v > 0 ? '+' : '') + money(v, d);
const pct = (v, d = 1) => v == null ? '–' : (v * 100).toFixed(d) + '%';
const spct = (v, d = 2) => v == null ? '–' : (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v * 100).toFixed(d) + '%';
const md = s => (+s.slice(5, 7)) + '/' + (+s.slice(8, 10));
const wd = s => '일월화수목금토'[new Date(s + 'T00:00:00').getDay()];
const dir = v => v > 0.005 ? 'up' : v < -0.005 ? 'down' : 'flat';
const ord = q => q === 0 ? '–' : (q > 0 ? '+' : '−') + Math.abs(q);
const NS = 'http://www.w3.org/2000/svg';
const el = (tag, a = {}, p) => { const e = document.createElementNS(NS, tag); for (const k in a) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; };
const tw = s => [...s].reduce((a, c) => a + (c.charCodeAt(0) > 0x2000 ? 12 : 7), 0);
const BM = PF ? PF.cols.find(c => c.includes('/')) : null;

/* 머리 */
$('#org').textContent = FS.org;
$('#title').textContent = FS.title; document.title = FS.title;
$('#meta').innerHTML = `${esc(K.asof)} 종가 기준<br>작성 ${esc(FS.today)}`;

/* NAV */
const cp = K.cushion / K.V, pnl = K.nav0 - K.contrib;
$('#hero-lab').textContent = `NAV · 사이클 ${K.cycle}`;
$('#hero-num').textContent = money(K.nav0);
const sub = [`<span><span class="k">투입 원금 대비</span><span class="${dir(pnl)}">${smoney(pnl)} (${spct(pnl / K.contrib)})</span></span>`];
if (D.length > 1) { const a = D[D.length - 2], b = D[D.length - 1], c = (b.nav - a.nav) - (b.contrib - a.contrib);
  sub.push(`<span><span class="k">전일 대비</span><span class="${dir(c)}">${smoney(c)} (${spct(c / a.nav)})</span></span>`); }
$('#hero-sub').innerHTML = sub.join('');
/* floor까지 여유 */
$('#drop').innerHTML = K.drop == null ? 'SPY 미보유' : `SPY <span class="down">−${pct(K.drop)}</span>`;
$('#drop-sub').textContent = K.drop == null ? '' : `SPY ${money(K.drop_px, 0)} 이하에서 floor 도달 · 현재 ${money(K.spy_px)}`;
$('#cu-bar').innerHTML = `<div style="width:${(1 - cp) * 100}%;background:var(--cash)"></div><div style="width:${cp * 100}%;background:var(--blue)"></div>`;
$('#cu-lab').innerHTML = `<span>floor <b>${money(K.floor, 0)}</b></span><span>cushion <b>${money(K.cushion, 0)}</b> (${pct(cp)})</span>`;

/* 운용 코멘트 = 이번 주 주문 */
$('#cmt-when').textContent = `${md(K.ex)}(${wd(K.ex)}) 체결 · ${md(K.asof)} 종가`;
const ords = [['SPY', K.o_spy, K.spy_px], ['BIL', K.o_bil, K.bil_px]].filter(o => o[1] !== 0).sort((a, b) => a[1] - b[1]);
$('#orders').innerHTML = ords.length ? ords.map(([k, q, px]) =>
  `<li><div><b>${k} ${Math.abs(q)}주 ${q > 0 ? '매수' : '매도'}</b><small>종가 ${money(px)}</small></div><span class="amt">${money(Math.abs(q) * px, 0)}</span></li>`).join('')
  : '<li><div><b>주문 없음</b><small>목표 대비 차이 1주 미만</small></div><span></span></li>';
$('#after').innerHTML = `SPY 목표 비중 <b>${pct(K.tgt)}</b> → 주문 후 <b>${pct(K.w_spy)}</b> · 예상 현금 <b>${money(K.cash1)}</b>` +
  (FS.comment ? `<br>${esc(FS.comment)}` : '');

/* 사이클 */
$('#cyc-title').textContent = `사이클 ${K.cycle}`;
$('#cyc-d').textContent = K.dday >= 0 ? `만기 D-${K.dday}` : '만기 지남';
$('#cyc-prog').style.width = (K.elapsed * 100) + '%';
$('#cyc-kv').innerHTML = [['기간', `${md(K.cyc_start)} → ${md(K.cyc_end)} 종가`], ['경과', pct(K.elapsed, 0)],
  ['시작 NAV', money(K.start_nav)], [`floor (× ${pct(K.fr, 0)})`, money(K.floor)]]
  .map(([k, v]) => `<div class="kv"><span>${k}</span><span>${v}</span></div>`).join('');

/* 성과 표 */
if (PF) {
  const T = PF.dates, L = T.length - 1;
  let ci = 0; T.forEach((d, i) => { if (d < K.cyc_start) ci = i; });
  const P = [['1주', Math.max(0, L - 5)], [`사이클 ${K.cycle}`, ci], ['설정 이후', 0]];
  const rr = (c, i) => PF.idx[c][L] / PF.idx[c][i] - 1;
  $('#perf-when').textContent = `${md(T[0])} → ${md(T[L])} · ${X.n_days}거래일`;
  $('#t-ret').innerHTML = `<tr><th class="name"></th>${P.map(p => `<th>${p[0]}</th>`).join('')}<th>최대 낙폭</th><th>변동성</th></tr>` +
    PF.cols.map(c => `<tr class="${c === 'CPPI' ? 'me' : ''}"><td class="name">${esc(c)}</td>${P.map(p => `<td>${spct(rr(c, p[1]))}</td>`).join('')}
      <td>${spct(M[c].mdd)}</td><td>${pct(M[c].vol)}</td></tr>`).join('');
  $('#ret-cap').innerHTML = `SPY 하락일 ${X.n_down}일 평균의 <b>${pct(X.down_cap, 0)}</b>, 상승일 ${X.n_up}일 평균의 <b>${pct(X.up_cap, 0)}</b> 반영 · 평균 SPY 비중 ${pct(X.avg_w)}<br>
    수수료 전 CPPI ${spct(X.gross)} · 누적 수수료 ${money(X.fees, 0)}`;
}

/* 보유 */
const H = DATA.hold, tot = H.reduce((a, h) => a + h.val, 0);
$('#hold-when').textContent = `${md(K.asof)} 종가 · 주문 전`;
$('#hold').innerHTML = H.map(h => h.k === '현금' ?
  `<div class="item"><div class="logo" style="background:var(--fill);color:var(--t2)">$</div><div class="main"><div class="name">현금</div><div class="sub">분배금 미수 포함</div></div>
   <div class="right"><div class="v">${money(h.val)}</div><div class="s flat">${pct(h.val / tot)}</div></div></div>` :
  `<div class="item"><div class="logo" style="background:${h.k === 'SPY' ? 'var(--blue)' : 'var(--t3)'}">${h.k}</div>
   <div class="main"><div class="name">${h.k}</div><div class="sub">${h.q}주 · 평단 ${money(h.avg)} · ${pct(h.val / tot)}</div></div>
   <div class="right"><div class="v">${money(h.val)}</div><div class="s ${dir(h['총손익'])}">${smoney(h['총손익'])}</div></div></div>
   <div class="break"><span>평가 ${smoney(h['평가손익'])}</span><span>실현 ${smoney(h['실현손익'])}</span><span>분배금 ${smoney(h['분배금 누적'])}</span><span>수수료 ${smoney(-h['수수료 누적'])}</span></div>`).join('');

/* 분배금 */
const V = DATA.divs;
$('#divs').innerHTML = V.length ? V.map(d => `<div class="item"><div class="logo" style="background:${d.k === 'SPY' ? 'var(--blue)' : 'var(--t3)'}">${esc(d.k)}</div>
  <div class="main"><div class="name">${md(d.d)} <span class="tag ${d.state === '확정' ? 'ok' : ''}">${d.state === '확정' ? '입금 확인' : '미수'}</span></div>
  <div class="sub">주당 $${d.dps == null ? '–' : d.dps.toFixed(4)} × ${d.q ?? '–'}주</div></div>
  <div class="right"><div class="v">${money(d.amt)}</div></div></div>`).join('') +
  `<div class="kv" style="border-top:1px solid var(--line);padding-top:12px"><span>합계</span><span>${money(V.reduce((a, d) => a + d.amt, 0))}</span></div>`
  : '<div class="sub">해당 없음</div>';

/* 주간 기록 */
const WN = FS.week_notes || {};
$('#t-week').innerHTML = `<tr><th class="name">주차</th><th>체결일</th><th>투입</th><th>NAV</th><th>floor</th><th>cushion</th><th>SPY 목표</th><th>SPY</th><th>BIL</th><th>주문 후 SPY</th><th class="l">비고</th></tr>` +
  R.map((r, i) => { const inj = r.contrib - (i ? R[i - 1].contrib : 0);
    const note = [r.start ? `사이클 ${r.cyc} 시작` : '', WN[r.d] || '', r.status && r.status !== '체결' ? r.status : ''].filter(Boolean).join(' · ');
    return `<tr><td class="name">${r.n}</td><td>${md(r.d)}</td><td>${inj > 0.5 ? money(inj, 0) : '–'}</td><td>${money(r.V, 0)}</td><td>${money(r.floor, 0)}</td>
      <td>${pct(r.cushion / r.V)}</td><td>${pct(r.tgt)}</td><td>${ord(r.o_spy)}</td><td>${ord(r.o_bil)}</td><td>${pct(r.w_spy)}</td><td class="l">${esc(note)}</td></tr>`; }).join('');

/* 특이사항 · 각주 */
if (FS.notes.length) $('#notes').innerHTML = FS.notes.map(n => `<li>${esc(n)}</li>`).join('');
else $('#notes').closest('.card').remove();

/* 비중 변화: 주간 막대(주문 후) / 일간 선(종가 기준, 리밸런싱 사이 비중 이동) */
let WV = 'bar';
function weightChart() { $('#w-desc').textContent = WV === 'bar' ? '주문 후 비중 · 가로선 = SPY 목표 비중' : '주문 후 비중 · 점선 = SPY 목표 비중';
  $('#lg-tgt').style.borderTopStyle = WV === 'bar' ? 'solid' : 'dashed';
  return WV === 'bar' ? weightBar() : weightLine(); }
document.querySelectorAll('#seg-w button').forEach(b => b.addEventListener('click', () => {
  WV = b.dataset.w; document.querySelectorAll('#seg-w button').forEach(x => x.classList.toggle('on', x === b)); weightChart(); }));
function weightLine() {
  const n = R.length, box = $('#c-w'), f = frame(box, 240, 8, 44, 10, 26);
  const xs = i => f.x0 + (f.x1 - f.x0) / n * (i + 0.5), ys = v => f.y0 - (f.y0 - f.y1) * v;
  const W = R.map(r => ({d: r.d, spy: r.w_spy, bil: r.w_bil, cash: r.w_cash, tgt: r.tgt, qs: r.q_spy, qb: r.q_bil, cash1: r.cash1, o_spy: r.o_spy, o_bil: r.o_bil, status: r.status}));
  [0, .25, .5, .75, 1].forEach(v => { el('line', {x1: f.x0, x2: f.x1, y1: ys(v), y2: ys(v), style: 'stroke:var(--line)'}, f.svg);
    el('text', {x: f.x1 + 8, y: ys(v) + 4}, f.svg).textContent = (v * 100) + '%'; });
  W.forEach((w, i) => el('text', {x: xs(i), y: f.y0 + 18, 'text-anchor': 'middle'}, f.svg).textContent = md(w.d));
  el('path', {d: 'M' + W.map((x, i) => xs(i) + ',' + ys(x.tgt)).join('L'), fill: 'none', style: 'stroke:var(--t1)', 'stroke-width': 1.5, 'stroke-dasharray': '4 3'}, f.svg);
  [['cash', '--cash', 1.5], ['bil', '--sky', 2.25], ['spy', '--blue', 2.5]].forEach(([k, c, w]) => {
    el('path', {d: 'M' + W.map((x, i) => xs(i) + ',' + ys(x[k])).join('L'), fill: 'none', style: `stroke:var(${c})`, 'stroke-width': w, 'stroke-linejoin': 'round'}, f.svg);
    W.forEach((x, i) => el('circle', {cx: xs(i), cy: ys(x[k]), r: 4, style: `fill:var(${c});stroke:var(--card)`, 'stroke-width': 2}, f.svg)); });
  const cross = el('line', {y1: f.y1, y2: f.y0, style: 'stroke:var(--t4)', visibility: 'hidden'}, f.svg);
  const hit = el('rect', {x: f.x0, y: f.y1, width: f.x1 - f.x0, height: f.y0 - f.y1, fill: 'transparent'}, f.svg);
  hit.addEventListener('mousemove', e => { const b = f.svg.getBoundingClientRect(), px = (e.clientX - b.left) * f.W / b.width;
    const i = Math.max(0, Math.min(n - 1, Math.floor((px - f.x0) / ((f.x1 - f.x0) / n)))), w = W[i];
    cross.setAttribute('x1', xs(i)); cross.setAttribute('x2', xs(i)); cross.setAttribute('visibility', 'visible');
    showTip(box, `<b>${w.d}${w.status && w.status !== '체결' ? ' · ' + esc(w.status) : ''}</b>
      <div class="r"><span class="m">SPY ${w.qs}주</span><span>${pct(w.spy)}</span></div>
      <div class="r"><span class="m">BIL ${w.qb}주</span><span>${pct(w.bil)}</span></div>
      <div class="r"><span class="m">현금 ${money(w.cash1, 0)}</span><span>${pct(w.cash)}</span></div>
      <div class="r"><span class="m">SPY 목표</span><span>${pct(w.tgt)}</span></div>
      <div class="r"><span class="m">주문</span><span>SPY ${ord(w.o_spy)} · BIL ${ord(w.o_bil)}</span></div>`, xs(i) * b.width / f.W, e.clientY - b.top); });
  hit.addEventListener('mouseleave', () => { cross.setAttribute('visibility', 'hidden'); const t = box.querySelector('.tip'); if (t) t.style.display = 'none'; });
}
function weightBar() {
  const box = $('#c-w'), f = frame(box, 240, 8, 44, 10, 26);
  const n = R.length, band = (f.x1 - f.x0) / n, bw = Math.min(28, band * 0.56), xs = i => f.x0 + band * (i + 0.5), ys = v => f.y0 - (f.y0 - f.y1) * v;
  const topR = (x, y, w, h, r) => { r = Math.min(r, h, w / 2); return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`; };
  [0, .25, .5, .75, 1].forEach(v => { el('line', {x1: f.x0, x2: f.x1, y1: ys(v), y2: ys(v), style: 'stroke:var(--line)'}, f.svg);
    el('text', {x: f.x1 + 8, y: ys(v) + 4}, f.svg).textContent = (v * 100) + '%'; });
  R.forEach((r, i) => el('text', {x: xs(i), y: f.y0 + 18, 'text-anchor': 'middle'}, f.svg).textContent = md(r.d));
  const segs = [['w_spy', '--blue'], ['w_bil', '--sky'], ['w_cash', '--cash']];
  R.forEach((r, i) => {
    let acc = 0; const parts = [];
    segs.forEach(([k, c], j) => { const v = Math.max(r[k], 0); if (v <= 0) return;
      const yT = ys(acc + v), yB = ys(acc), gap = acc > 0 ? 2 : 0, h = yB - yT - gap, top = segs.slice(j + 1).every(([kk]) => Math.max(r[kk], 0) <= 0);
      if (h > 0) parts.push(el('path', {d: top ? topR(xs(i) - bw / 2, yT, bw, h, 5) : `M${xs(i) - bw / 2},${yT}h${bw}v${h}h${-bw}Z`, style: `fill:var(${c})`}, f.svg));
      acc += v; });
    el('line', {x1: xs(i) - bw / 2 - 4, x2: xs(i) + bw / 2 + 4, y1: ys(r.tgt), y2: ys(r.tgt), style: 'stroke:var(--t1)', 'stroke-width': 2, 'stroke-linecap': 'round'}, f.svg);
    const h = el('rect', {x: xs(i) - band / 2, y: f.y1, width: band, height: f.y0 - f.y1, fill: 'transparent'}, f.svg);
    h.addEventListener('mousemove', e => { const b = f.svg.getBoundingClientRect(); parts.forEach(p => p.setAttribute('opacity', .75));
      showTip(box, `<b>${r.d}${r.status && r.status !== '체결' ? ' · ' + esc(r.status) : ''}</b>
        <div class="r"><span class="m">SPY ${r.q_spy}주</span><span>${pct(r.w_spy)}</span></div>
        <div class="r"><span class="m">BIL ${r.q_bil}주</span><span>${pct(r.w_bil)}</span></div>
        <div class="r"><span class="m">현금 ${money(r.cash1, 0)}</span><span>${pct(r.w_cash)}</span></div>
        <div class="r"><span class="m">SPY 목표</span><span>${pct(r.tgt)}</span></div>
        <div class="r"><span class="m">주문</span><span>SPY ${ord(r.o_spy)} · BIL ${ord(r.o_bil)}</span></div>`, e.clientX - b.left, e.clientY - b.top); });
    h.addEventListener('mouseleave', () => { parts.forEach(p => p.setAttribute('opacity', 1)); const t = box.querySelector('.tip'); if (t) t.style.display = 'none'; });
  });
}
weightChart();
const roW = new ResizeObserver(() => { clearTimeout(roW.t); roW.t = setTimeout(weightChart, 100); });
roW.observe($('#c-w'));
$('#fn').innerHTML = [
  `수익률: 시간가중(TWR). 일간 수익률 = 당일 NAV ÷ (전일 NAV + 당일 투입) − 1. 투입 원금 대비 손익(금액가중) ${spct(X.mwr)}.`,
  `NAV: SPY·BIL 종가 평가액 + 현금. 분배금은 SSGA 발표 금액, 분배락일에 원천징수 15% 차감 후 미수 반영.`,
  `벤치마크: 한국투자증권 수정주가(분배금 세전 재투자, 매매 비용 없음). ${BM || ''} 매일 리밸런싱 가정.`,
  `운용 기간 ${X.n_days}거래일. 연율 변동성·참여율은 참고용.`,
].map(s => `<li>${esc(s)}</li>`).join('');

/* 차트 공통 */
function tipEl(box) { let t = box.querySelector('.tip'); if (!t) { t = document.createElement('div'); t.className = 'tip'; box.appendChild(t); } return t; }
function showTip(box, html, x, y) { const t = tipEl(box); t.innerHTML = html; t.style.display = 'block';
  t.style.left = Math.min(Math.max(x + 14, 0), box.clientWidth - t.offsetWidth) + 'px'; t.style.top = Math.max(y - 20, 0) + 'px'; }
const hideTip = box => { const t = box.querySelector('.tip'); if (t) t.style.display = 'none'; };
function niceStep(span, n) { const raw = span / n, p = Math.pow(10, Math.floor(Math.log10(raw))); for (const s of [1, 2, 2.5, 5, 10]) if (s * p >= raw) return s * p; }
function frame(box, H, ml, mr, mt, mb) { box.querySelectorAll('svg').forEach(s => s.remove());
  const W = box.clientWidth || 600, svg = el('svg', {viewBox: `0 0 ${W} ${H}`, height: H}); box.prepend(svg);
  return {svg, W, H, x0: ml, x1: W - mr, y0: H - mb, y1: mt}; }
const xlabels = (f, T, xs, k) => { const n = T.length, every = Math.max(1, Math.ceil(n / k));
  T.forEach((d, i) => { if ((i % every === 0 && n - 1 - i >= every * 0.6) || i === n - 1)
    el('text', {x: xs(i), y: f.y0 + 18, 'text-anchor': i === 0 ? 'start' : i === n - 1 ? 'end' : 'middle'}, f.svg).textContent = md(d); }); };

/* NAV 차트 + 주석 */
const EV = [];
D.forEach((s, i) => { if (i === 0) EV.push({d: s.d, label: '운용 시작'}); else if (s.cyc !== D[i - 1].cyc) EV.push({d: s.d, label: `사이클 ${s.cyc} 시작`}); });
FS.events.forEach(e => EV.push(e));
const DIVD = {}; DATA.divs.forEach(v => (DIVD[v.d] = DIVD[v.d] || []).push(v));
let VIEW = 'cycle';
function navChart() {
  const box = $('#c-nav'); box.querySelectorAll('svg').forEach(s => s.remove());
  const S = VIEW === 'cycle' ? D.filter(s => s.cyc === K.cycle) : D, n = S.length;
  if (!n) return;
  const W = box.clientWidth || 700, ml = 8, mr = 60, xs = i => ml + (W - ml - mr) * (n === 1 ? 0.5 : i / (n - 1));
  const ev = EV.map(e => ({...e, i: S.findIndex(s => s.d >= e.d)})).filter(e => e.i >= 0 && e.d >= S[0].d && e.d <= S[n - 1].d).sort((a, b) => a.i - b.i);
  const lanes = [];
  ev.forEach(e => { const x = xs(e.i), w = tw(e.label); e.x = x; e.end = x + 4 + w > W - 4; const a = e.end ? x - 4 - w : x + 4;
    let L = 0; while (lanes[L] != null && lanes[L] > a - 8) L++; lanes[L] = a + w; e.lane = L; });
  const mt = 10 + lanes.length * 18, f = frame(box, Math.max(300, box.clientHeight), ml, mr, mt, 28);
  let lo = Math.min(...S.map(s => Math.min(s.nav, s.floor))), hi = Math.max(...S.map(s => s.nav));
  const pad = (hi - lo) * 0.1 || hi * 0.02; lo -= pad; hi += pad;
  const step = niceStep(hi - lo, 4); lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  const ys = v => f.y0 - (f.y0 - f.y1) * (v - lo) / (hi - lo);
  for (let v = lo; v <= hi + 1e-6; v += step) {
    el('line', {x1: f.x0, x2: f.x1, y1: ys(v), y2: ys(v), style: 'stroke:var(--line)'}, f.svg);
    el('text', {x: f.x1 + 8, y: ys(v) + 4}, f.svg).textContent = '$' + (v / 1000).toFixed(step < 1000 ? 1 : 0) + 'k';
  }
  xlabels(f, S.map(s => s.d), xs, 7);
  ev.forEach(e => { const y = mt - 8 - e.lane * 18;
    el('line', {x1: e.x, x2: e.x, y1: y + 4, y2: f.y0, style: 'stroke:var(--t4)', 'stroke-dasharray': '2 3'}, f.svg);
    el('text', {x: e.end ? e.x - 4 : e.x + 4, y, class: 'ev', 'text-anchor': e.end ? 'end' : 'start'}, f.svg).textContent = e.label; });
  const P = k => S.map((s, i) => xs(i) + ',' + ys(s[k]));
  el('path', {d: 'M' + P('nav').join('L') + 'L' + P('floor').reverse().join('L') + 'Z', style: 'fill:var(--blue-weak)'}, f.svg);
  el('path', {d: 'M' + P('floor').join('L'), fill: 'none', style: 'stroke:var(--t3)', 'stroke-width': 1.5, 'stroke-dasharray': '5 4'}, f.svg);
  el('path', {d: 'M' + P('nav').join('L'), fill: 'none', style: 'stroke:var(--blue)', 'stroke-width': 2.5, 'stroke-linejoin': 'round', 'stroke-linecap': 'round'}, f.svg);
  S.forEach((s, i) => { if (DIVD[s.d]) el('path', {d: `M${xs(i)},${f.y0 - 9}l5,9h-10Z`, style: 'fill:var(--t3)'}, f.svg); });
  el('circle', {cx: xs(n - 1), cy: ys(S[n - 1].nav), r: 5, style: 'fill:var(--blue);stroke:var(--card)', 'stroke-width': 2.5}, f.svg);
  const cross = el('line', {y1: f.y1, y2: f.y0, style: 'stroke:var(--t4)', visibility: 'hidden'}, f.svg);
  const dot = el('circle', {r: 5, style: 'fill:var(--blue);stroke:var(--card)', 'stroke-width': 2, visibility: 'hidden'}, f.svg);
  const hit = el('rect', {x: f.x0, y: f.y1, width: f.x1 - f.x0, height: f.y0 - f.y1, fill: 'transparent'}, f.svg);
  hit.addEventListener('mousemove', e => {
    const b = f.svg.getBoundingClientRect(), px = (e.clientX - b.left) * f.W / b.width;
    const i = Math.max(0, Math.min(n - 1, Math.round((px - f.x0) / ((f.x1 - f.x0) / Math.max(1, n - 1))))), s = S[i], c = s.nav - s.floor;
    cross.setAttribute('x1', xs(i)); cross.setAttribute('x2', xs(i)); cross.setAttribute('visibility', 'visible');
    dot.setAttribute('cx', xs(i)); dot.setAttribute('cy', ys(s.nav)); dot.setAttribute('visibility', 'visible');
    const evs = ev.filter(x => x.i === i).map(x => `<div>${esc(x.label)}</div>`).join('');
    const dv = (DIVD[s.d] || []).map(v => `<div class="r"><span class="m">${esc(v.k)} 분배락</span><span>$${v.dps.toFixed(4)}/주</span></div>`).join('');
    showTip(box, `<b>${s.d} (${wd(s.d)})</b>${evs}<div class="r"><span class="m">NAV</span><span>${money(s.nav)}</span></div>
      <div class="r"><span class="m">floor</span><span>${money(s.floor)}</span></div>
      <div class="r"><span class="m">cushion</span><span>${pct(c / s.nav)}</span></div>
      <div class="r"><span class="m">SPY</span><span>${money(s.spy)}</span></div>${dv}`, xs(i) * b.width / f.W, e.clientY - b.top);
  });
  hit.addEventListener('mouseleave', () => { cross.setAttribute('visibility', 'hidden'); dot.setAttribute('visibility', 'hidden'); hideTip(box); });
}
document.querySelectorAll('#seg button').forEach(b => b.addEventListener('click', () => {
  VIEW = b.dataset.v; document.querySelectorAll('#seg button').forEach(x => x.classList.toggle('on', x === b)); navChart(); }));

/* 누적 수익률 차트 */
const PCOL = {CPPI: ['--blue', 2.75, ''], SPY: ['--t2', 1.5, ''], BIL: ['--t4', 1.5, '2 3']};
const pcol = c => PCOL[c] || ['--t3', 1.5, '6 4'];
function perfChart() {
  if (!PF) return;
  const box = $('#c-perf'), f = frame(box, 260, 34, 104, 10, 26), T = PF.dates, n = T.length, C = PF.cols;
  let lo = Math.min(...C.flatMap(c => PF.idx[c])), hi = Math.max(...C.flatMap(c => PF.idx[c]));
  const pad = (hi - lo) * 0.1 || 1; lo -= pad; hi += pad;
  const step = niceStep(hi - lo, 4); lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  const xs = i => f.x0 + (f.x1 - f.x0) * i / Math.max(1, n - 1), ys = v => f.y0 - (f.y0 - f.y1) * (v - lo) / (hi - lo);
  for (let v = lo; v <= hi + 1e-9; v += step) {
    el('line', {x1: f.x0, x2: f.x1, y1: ys(v), y2: ys(v), style: Math.abs(v - 100) < 1e-9 ? 'stroke:var(--t4)' : 'stroke:var(--line)'}, f.svg);
    el('text', {x: f.x0 - 8, y: ys(v) + 4, 'text-anchor': 'end'}, f.svg).textContent = v.toFixed(step < 1 ? 1 : 0);
  }
  xlabels(f, T, xs, 5);
  [...C].reverse().forEach(c => { const [v, w, dsh] = pcol(c);
    el('path', {d: 'M' + PF.idx[c].map((y, i) => xs(i) + ',' + ys(y)).join('L'), fill: 'none', style: `stroke:var(${v})`, 'stroke-width': w,
      'stroke-dasharray': dsh, 'stroke-linejoin': 'round', 'stroke-linecap': 'round'}, f.svg); });
  const labs = C.map(c => ({c, y: ys(PF.idx[c][n - 1])})).sort((a, b) => a.y - b.y);
  for (let i = 1; i < labs.length; i++) if (labs[i].y - labs[i - 1].y < 15) labs[i].y = labs[i - 1].y + 15;
  labs.forEach(({c, y}) => el('text', {x: f.x1 + 8, y: y + 4, style: c === 'CPPI' ? 'fill:var(--t1);font-weight:700' : ''}, f.svg)
    .textContent = `${c} ${spct(PF.idx[c][n - 1] / 100 - 1, 1)}`);
  const cross = el('line', {y1: f.y1, y2: f.y0, style: 'stroke:var(--t4)', visibility: 'hidden'}, f.svg);
  const hit = el('rect', {x: f.x0, y: f.y1, width: f.x1 - f.x0, height: f.y0 - f.y1, fill: 'transparent'}, f.svg);
  hit.addEventListener('mousemove', e => { const b = f.svg.getBoundingClientRect(), px = (e.clientX - b.left) * f.W / b.width;
    const i = Math.max(0, Math.min(n - 1, Math.round((px - f.x0) / ((f.x1 - f.x0) / Math.max(1, n - 1)))));
    cross.setAttribute('x1', xs(i)); cross.setAttribute('x2', xs(i)); cross.setAttribute('visibility', 'visible');
    showTip(box, `<b>${T[i]}</b>` + C.map(c => `<div class="r"><span class="m">${esc(c)}</span><span>${spct(PF.idx[c][i] / 100 - 1)}</span></div>`).join(''),
      xs(i) * b.width / f.W, e.clientY - b.top); });
  hit.addEventListener('mouseleave', () => { cross.setAttribute('visibility', 'hidden'); hideTip(box); });
}

function draw() { navChart(); perfChart(); }
draw();
const ro = new ResizeObserver(() => { clearTimeout(ro.t); ro.t = setTimeout(draw, 100); });
ro.observe($('main'));
}
</script>
</body>
</html>
"""


TEMPLATE_FS = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CPPI 전략 운용 보고</title>
<meta name="claude:search" content="A one-page fund factsheet for a CPPI strategy holding SPY and BIL with weekly rebalancing. It opens with a written headline and manager comment, then key figures, a NAV versus floor chart with event notes, period returns against benchmarks, holdings, distributions, a weekly trading log, disclosures and footnotes. Print-style layout with thin rules instead of cards.">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/web/variable/pretendardvariable.min.css">
<style>
@font-face { font-family: "Pretendard Local"; src: url("fonts/PretendardVariable.woff2") format("woff2-variations"),
  url("fonts/PretendardVariable.woff2") format("woff2"); font-weight: 45 920; font-display: swap; }
:root { color-scheme: light dark;
  --bg: light-dark(#ffffff, #121316); --ink: light-dark(#191f28, #eceef1); --t2: light-dark(#4e5968, #b4bac2);
  --t3: light-dark(#7d8691, #8d949d); --t4: light-dark(#c4cad1, #4a5058); --line: light-dark(#e5e8eb, #2a2d33);
  --acc: light-dark(#1b64da, #5b9bff); --acc-weak: light-dark(#eef4fd, #18233a); --fill: light-dark(#f6f7f9, #1b1d21);
  --mark: light-dark(#b45309, #f0a35a); }
:root[data-theme=light] { color-scheme: light } :root[data-theme=dark] { color-scheme: dark }
* { box-sizing: border-box; min-width: 0 }
body { margin: 0; background: var(--bg); color: var(--ink); -webkit-font-smoothing: antialiased; overflow-x: clip;
  font: 15px/1.6 "Pretendard Local", "Pretendard Variable", Pretendard, -apple-system, "Apple SD Gothic Neo", "Malgun Gothic", system-ui, sans-serif;
  letter-spacing: -0.01em; font-variant-numeric: tabular-nums; }
main { max-width: 1120px; margin: 0 auto; padding: 36px 24px 56px; }
.mast { display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; flex-wrap: wrap; padding-bottom: 14px; border-bottom: 3px solid var(--ink); }
.mast .org { color: var(--t3); font-size: 13px; font-weight: 600 }
.mast h1 { margin: 2px 0 0; font-size: 34px; line-height: 1.1; font-weight: 800; letter-spacing: -0.035em }
.mast .meta { color: var(--t3); font-size: 13px; text-align: right }
.headline { margin: 26px 0 10px; font-size: 26px; line-height: 1.35; font-weight: 700; letter-spacing: -0.03em; max-width: 920px }
.comment { color: var(--t2); font-size: 16px; max-width: 820px; margin: 0 }
.comment p { margin: 0 0 8px }
section.cmt { margin-top: 18px }
section.cmt h3 { border-top: 0; padding-top: 0 }
ol.orders { margin: 6px 0 0; padding: 0; list-style: none; counter-reset: o }
ol.orders li { counter-increment: o; display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; padding: 10px 0; border-bottom: 1px solid var(--line) }
ol.orders li::before { content: counter(o); width: 22px; height: 22px; border-radius: 50%; background: var(--ink); color: var(--bg); font-size: 12px; font-weight: 700; display: inline-grid; place-items: center; align-self: center }
ol.orders b { font-size: 20px; font-weight: 800; letter-spacing: -0.02em }
ol.orders span { color: var(--t3); font-size: 14px }
.todo-box { border: 1.5px dashed var(--t4); border-radius: 6px; color: var(--t3); padding: 12px 14px; font-size: 15px; font-weight: 500; line-height: 1.5 }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); margin: 26px 0 8px; border-top: 1px solid var(--line); border-bottom: 1px solid var(--line) }
.kpi { padding: 14px 18px 14px 0 }
.kpi + .kpi { padding-left: 18px; border-left: 1px solid var(--line) }
.kpi .l { color: var(--t3); font-size: 13px; font-weight: 600 }
.kpi .v { font-size: 26px; font-weight: 800; letter-spacing: -0.03em; margin: 2px 0 }
.kpi .s { color: var(--t3); font-size: 12.5px; line-height: 1.45 }
section { margin-top: 34px }
h3 { margin: 0 0 4px; padding-top: 10px; border-top: 2px solid var(--ink); font-size: 16px; font-weight: 700; display: flex; justify-content: space-between; align-items: baseline; gap: 12px; flex-wrap: wrap }
.desc { color: var(--t3); font-size: 13px; margin: 0 0 12px }
.g2 { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: 36px }
.g11 { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 36px }
@media (max-width: 900px) { .g2, .g11 { grid-template-columns: minmax(0, 1fr); gap: 0 } .g2 > * + *, .g11 > * + * { margin-top: 34px } }
.seg { display: inline-flex; border: 1px solid var(--line); border-radius: 8px; overflow: hidden }
.seg button { border: 0; background: transparent; color: var(--t3); font: inherit; font-size: 13px; font-weight: 600; padding: 4px 12px; min-height: 32px; cursor: pointer }
.seg button.on { background: var(--ink); color: var(--bg) }
.seg button:focus-visible { outline: 2px solid var(--acc); outline-offset: -2px }
.chart { position: relative; width: 100% }
.chart svg { display: block; width: 100%; overflow: visible }
.chart text { fill: var(--t3); font-size: 12px }
.chart text.ev { fill: var(--t2); font-size: 12px; font-weight: 600 }
.legend { display: flex; gap: 16px; flex-wrap: wrap; color: var(--t3); font-size: 12.5px; margin-top: 8px }
.legend i { display: inline-block; width: 14px; height: 0; border-top: 2.5px solid; vertical-align: middle; margin-right: 6px }
.tip { position: absolute; pointer-events: none; background: var(--ink); color: var(--bg); border-radius: 6px; padding: 8px 10px; font-size: 12.5px; white-space: nowrap; display: none; z-index: 5; line-height: 1.55 }
.tip .r { display: flex; justify-content: space-between; gap: 18px } .tip .m { opacity: .7 }
dl { margin: 0; font-size: 14px }
dl div { display: grid; grid-template-columns: 7.5em minmax(0, 1fr); gap: 10px; padding: 7px 0; border-bottom: 1px solid var(--line) }
dt { color: var(--t3) } dd { margin: 0; font-weight: 500 }
.scroll { overflow-x: auto }
table { border-collapse: collapse; width: 100%; font-size: 14px }
th, td { padding: 8px 10px; text-align: right; white-space: nowrap; border-bottom: 1px solid var(--line) }
th { color: var(--t3); font-weight: 600; font-size: 12.5px; border-bottom: 1px solid var(--ink); vertical-align: bottom }
th:first-child, td:first-child { text-align: left; padding-left: 0 }
td.l, th.l { text-align: left; white-space: normal }
tr.me td { font-weight: 700; background: var(--acc-weak) }
tr.me td:first-child { box-shadow: inset 3px 0 var(--acc); padding-left: 10px }
tr.sum td { font-weight: 700; border-top: 1px solid var(--ink); border-bottom: 0 }
.neg { color: var(--t2) }
.cap { color: var(--t3); font-size: 13px; margin-top: 10px }
.cap b { color: var(--ink) }
ul.notes { margin: 0; padding: 0; list-style: none; font-size: 14.5px }
ul.notes li { padding: 10px 0 10px 18px; border-bottom: 1px solid var(--line); position: relative }
ul.notes li::before { content: ""; position: absolute; left: 2px; top: 18px; width: 7px; height: 7px; background: var(--mark); border-radius: 50% }
.tag { font-size: 12px; font-weight: 600; color: var(--t3); border: 1px solid var(--line); border-radius: 4px; padding: 1px 6px }
.tag.ok { color: var(--acc); border-color: var(--acc) }
footer { margin-top: 40px; padding-top: 10px; border-top: 2px solid var(--ink); color: var(--t3); font-size: 12.5px; line-height: 1.7 }
footer ol { margin: 6px 0 0; padding-left: 18px }
@media (max-width: 600px) { main { padding: 24px 16px 40px } .mast h1 { font-size: 28px } .headline { font-size: 21px }
  .kpi, .kpi + .kpi { padding: 12px 0; border-left: 0 } .kpi + .kpi { border-top: 1px solid var(--line) } table { font-size: 13px }
  .scroll .name { position: sticky; inset-inline-start: 0; background: var(--bg) } }
@media print { .seg { display: none } main { padding: 0 } section { break-inside: avoid } body { font-size: 12px } }
</style>
</head>
<body>
<main>
  <header class="mast">
    <div><div class="org" id="org"></div><h1 id="title">CPPI 전략 운용 보고</h1></div>
    <div class="meta" id="meta"></div>
  </header>

  <section class="cmt">
    <h3><span>운용 코멘트</span><span class="desc" id="cmt-when" style="margin:0;font-weight:500"></span></h3>
    <ol class="orders" id="orders"></ol>
    <p class="desc" id="cmt-sub" style="margin:8px 0 0"></p>
  </section>
  <div class="kpis" id="kpis"></div>

  <section class="g2">
    <div>
      <h3><span>기준가 추이 · NAV와 floor</span>
        <span class="seg" id="seg"><button data-v="cycle" class="on" id="seg-cyc">이번 사이클</button><button data-v="all" id="seg-all">전체</button></span></h3>
      <p class="desc" id="nav-desc"></p>
      <div class="chart" id="c-nav"></div>
      <div class="legend"><span><i style="border-color:var(--acc)"></i>NAV</span><span><i style="border-color:var(--t3);border-top-style:dashed"></i>floor</span>
        <span><svg width="10" height="9" style="vertical-align:middle;margin-right:6px"><path d="M5 0L10 9H0Z" fill="var(--t3)"/></svg>분배락</span></div>
    </div>
    <div>
      <h3>운용 개요</h3>
      <dl id="ov"></dl>
    </div>
  </section>

  <section class="g11">
    <div>
      <h3>기간별 수익률</h3>
      <p class="desc" id="ret-desc"></p>
      <div class="scroll"><table id="t-ret"></table></div>
      <div class="cap" id="ret-cap"></div>
    </div>
    <div>
      <h3>누적 수익률 비교</h3>
      <p class="desc" id="perf-desc"></p>
      <div class="chart" id="c-perf"></div>
    </div>
  </section>

  <section>
    <h3>보유 현황</h3>
    <p class="desc" id="hold-desc"></p>
    <div class="scroll"><table id="t-hold"></table></div>
  </section>

  <section>
    <h3>주간 운용 기록</h3>
    <p class="desc">체결일 기준 · 신호는 전 거래일 종가 · 주문은 매도 먼저, 매수 나중</p>
    <div class="scroll"><table id="t-week"></table></div>
  </section>

  <section class="g11">
    <div>
      <h3>분배금</h3>
      <p class="desc">운용사 발표 금액 · 분배락일에 원천징수 15% 차감 후 NAV에 포함 · 입금 확인 시 확정</p>
      <div class="scroll"><table id="t-div"></table></div>
    </div>
    <div>
      <h3>운용상 특이사항</h3>
      <p class="desc">규칙과 다르게 처리된 거래, 데이터 한계</p>
      <ul class="notes" id="notes"></ul>
    </div>
  </section>

  <footer><b style="color:var(--ink)">주석</b><ol id="fn"></ol></footer>
</main>

<script>
{
const DATA = __DATA__;
const R = DATA.rows, K = DATA.kpi, D = DATA.daily, PF = DATA.perf, FS = DATA.fs, X = PF ? PF.extra : {};
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const money = (v, d = 2) => v == null ? '–' : (v < 0 ? '−$' : '$') + Math.abs(v).toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
const smoney = (v, d = 2) => v == null ? '–' : (v > 0 ? '+' : '') + money(v, d);
const pct = (v, d = 1) => v == null ? '–' : (v * 100).toFixed(d) + '%';
const spct = (v, d = 2) => v == null ? '–' : (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v * 100).toFixed(d) + '%';
const md = s => (+s.slice(5, 7)) + '/' + (+s.slice(8, 10));
const NS = 'http://www.w3.org/2000/svg';
const el = (tag, a = {}, p) => { const e = document.createElementNS(NS, tag); for (const k in a) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; };
const tw = s => [...s].reduce((a, c) => a + (c.charCodeAt(0) > 0x2000 ? 12 : 7), 0);
const ord = q => q === 0 ? '–' : (q > 0 ? '+' : '−') + Math.abs(q);

/* 머리 */
$('#org').textContent = FS.org;
$('#title').textContent = FS.title; document.title = FS.title;
$('#meta').innerHTML = `기준일 ${esc(K.asof)} 종가<br>작성 ${esc(FS.today)}${FS.author ? ' · ' + esc(FS.author) : ''}`;
/* 운용 코멘트 = 이번 주 리밸런싱 (매도 먼저, 매수 나중) */
const wdk = s => '일월화수목금토'[new Date(s + 'T00:00:00').getDay()];
$('#cmt-when').textContent = `${md(K.ex)}(${wdk(K.ex)}) 체결 · ${md(K.asof)} 종가 기준`;
const ords = [['SPY', K.o_spy, K.spy_px], ['BIL', K.o_bil, K.bil_px]].filter(o => o[1] !== 0).sort((a, b) => a[1] - b[1]);
$('#orders').innerHTML = ords.length ? ords.map(([k, q, px]) =>
  `<li><b>${k} ${Math.abs(q)}주 ${q > 0 ? '매수' : '매도'}</b><span>약 ${money(Math.abs(q) * px, 0)} · ${k} 종가 ${money(px)}</span></li>`).join('')
  : '<li><b>이번 주 리밸런싱 없음</b><span>목표 비중과 차이가 1주 미만</span></li>';
$('#cmt-sub').textContent = `SPY 목표 비중 ${pct(K.tgt)} → 주문 후 ${pct(K.w_spy)} · 주문 후 예상 현금 ${money(K.cash1)}` +
  (FS.comment ? ` · ${FS.comment}` : '');

/* 핵심 수치 */
const M = PF ? PF.metrics : {}, BM = PF ? PF.cols.find(c => c.includes('/')) : null, cp = K.cushion / K.V;
const kpi = (l, v, s) => `<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="s">${s}</div></div>`;
$('#kpis').innerHTML = [
  kpi('기준가 (NAV)', money(K.nav0, 0), `투입 원금 ${money(K.contrib, 0)} 대비 ${spct(K.nav0 / K.contrib - 1)}`),
  PF ? kpi('설정 이후 수익률', spct(M.CPPI.cum), `SPY ${spct(M.SPY.cum)} · ${BM} ${spct(M[BM].cum)}`) : '',
  PF ? kpi('최대 낙폭', spct(M.CPPI.mdd), `같은 기간 SPY ${spct(M.SPY.mdd)}`) : '',
  kpi('floor까지 여유', pct(cp), `floor ${money(K.floor, 0)}${K.drop == null ? '' : ` · SPY가 ${pct(K.drop)} 더 빠지면 도달`}`),
  kpi(`사이클 ${K.cycle}`, K.dday >= 0 ? `D-${K.dday}` : '만기', `${md(K.cyc_start)} → ${md(K.cyc_end)} 종가 · ${pct(K.elapsed, 0)} 경과`),
].join('');

/* 운용 개요 */
const ov = [
  ['전략', 'CPPI (Constant Proportion Portfolio Insurance)'],
  ['위험자산', 'SPY · SPDR S&P 500 ETF'],
  ['안전자산', 'BIL · SPDR Bloomberg 1-3 Month T-Bill ETF'],
  ['승수 m', String(K.m)],
  ['floor', `사이클 시작 NAV × ${pct(K.fr, 0)}`],
  ['위험자산 한도', `min(m × cushion, NAV)`],
  ['리밸런싱', '매주 마지막 거래일 · 전 거래일 종가 신호 · 정수 주'],
  ['사이클', `1개월 · 현재 ${K.cycle} (${md(K.cyc_start)} → ${md(K.cyc_end)})`],
  ['설정일', FS.inception],
  ['투입 원금', `${money(FS.contrib_total, 0)} · ${FS.n_inj}회 분할`],
  ['매매 비용', '수수료 0.25% + SEC fee · 호가 1틱 슬리피지 가정'],
  ['벤치마크', PF ? PF.cols.filter(c => c !== 'CPPI').join(' · ') : '–'],
];
$('#ov').innerHTML = ov.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('');

/* 기간별 수익률 */
if (PF) {
  const T = PF.dates, L = T.length - 1;
  let ci = 0; T.forEach((d, i) => { if (d < K.cyc_start) ci = i; });
  const P = [['최근 1주', Math.max(0, L - 5)], [`사이클 ${K.cycle}`, ci], ['설정 이후', 0]];
  const rr = (c, i) => PF.idx[c][L] / PF.idx[c][i] - 1;
  $('#ret-desc').textContent = `${md(T[0])} 종가 기준 · ${md(T[L])}까지 ${X.n_days}거래일 · 시간가중수익률`;
  $('#t-ret').innerHTML = `<tr><th class="name">구분</th>${P.map(p => `<th>${p[0]}</th>`).join('')}<th>변동성<br>연율</th><th>최대<br>낙폭</th></tr>` +
    PF.cols.map(c => `<tr class="${c === 'CPPI' ? 'me' : ''}"><td class="name">${esc(c)}</td>${P.map(p => `<td>${spct(rr(c, p[1]))}</td>`).join('')}
      <td>${pct(M[c].vol)}</td><td>${spct(M[c].mdd)}</td></tr>`).join('');
  $('#ret-cap').innerHTML = `SPY 하락일 ${X.n_down}일 평균의 <b>${pct(X.down_cap, 0)}</b>, 상승일 ${X.n_up}일 평균의 <b>${pct(X.up_cap, 0)}</b>를 따라감 · 평균 SPY 비중 ${pct(X.avg_w)} · 수수료 전 CPPI ${spct(X.gross)}`;
  $('#perf-desc').textContent = `${md(T[0])} 종가 = 100 · 벤치마크는 분배금 재투자`;
}

/* 보유 */
const H = DATA.hold, tot = H.reduce((a, h) => a + h.val, 0), sec = H.filter(h => h.k !== '현금'), cash = H.find(h => h.k === '현금');
const sum = k => sec.reduce((a, h) => a + h[k], 0);
$('#hold-desc').textContent = `${md(K.asof)} 종가 · ${md(K.ex)} 주문 전 · 이동평균 단가 · 손익은 금액 기준`;
$('#t-hold').innerHTML = `<tr><th class="name">종목</th><th>수량</th><th>평균단가</th><th>종가</th><th>평가금액</th><th>비중</th><th>평가손익</th><th>실현손익</th><th>분배금<br>세후</th><th>수수료</th><th>총손익</th></tr>` +
  sec.map(h => `<tr><td class="name"><b>${h.k}</b></td><td>${h.q}</td><td>${money(h.avg)}</td><td>${money(h.px)}</td><td>${money(h.val)}</td><td>${pct(h.val / tot)}</td>
    <td>${smoney(h['평가손익'])}</td><td>${smoney(h['실현손익'])}</td><td>${smoney(h['분배금 누적'])}</td><td>${smoney(-h['수수료 누적'])}</td><td><b>${smoney(h['총손익'])}</b></td></tr>`).join('') +
  `<tr><td class="name">현금 <span class="tag">분배금 미수 포함</span></td><td></td><td></td><td></td><td>${money(cash.val)}</td><td>${pct(cash.val / tot)}</td><td></td><td></td><td></td><td></td><td></td></tr>` +
  `<tr class="sum"><td class="name">합계</td><td></td><td></td><td></td><td>${money(tot)}</td><td>100.0%</td><td>${smoney(sum('평가손익'))}</td><td>${smoney(sum('실현손익'))}</td>
    <td>${smoney(sum('분배금 누적'))}</td><td>${smoney(-sum('수수료 누적'))}</td><td>${smoney(sum('총손익'))}</td></tr>`;

/* 주간 기록 */
const WN = FS.week_notes || {};
$('#t-week').innerHTML = `<tr><th class="name">주차</th><th>체결일</th><th>사이클</th><th>투입</th><th>NAV<br>투입 후</th><th>floor</th><th>cushion</th><th>SPY<br>목표 비중</th><th>SPY<br>주문</th><th>BIL<br>주문</th><th>SPY 비중<br>주문 후</th><th class="l">비고</th></tr>` +
  R.map((r, i) => { const inj = r.contrib - (i ? R[i - 1].contrib : 0);
    const note = [r.start ? `사이클 ${r.cyc} 시작` : '', WN[r.d] || ''].filter(Boolean).join(' · ');
    return `<tr><td class="name">${r.n}</td><td>${md(r.d)}</td><td>${r.cyc}</td><td>${inj > 0.5 ? money(inj, 0) : '–'}</td><td>${money(r.V)}</td><td>${money(r.floor)}</td>
      <td>${pct(r.cushion / r.V)}</td><td>${pct(r.tgt)}</td><td>${ord(r.o_spy)}</td><td>${ord(r.o_bil)}</td><td>${pct(r.w_spy)}</td><td class="l">${esc(note)}</td></tr>`; }).join('');

/* 분배금 */
const V = DATA.divs;
$('#t-div').innerHTML = `<tr><th class="name">분배락일</th><th>종목</th><th>주당 (세전)</th><th>수량</th><th>세후 금액</th><th>상태</th></tr>` +
  (V.length ? V.map(d => `<tr><td class="name">${md(d.d)}</td><td>${esc(d.k)}</td><td>$${d.dps == null ? '–' : d.dps.toFixed(4)}</td><td>${d.q ?? '–'}</td><td>${money(d.amt)}</td>
    <td><span class="tag ${d.state === '확정' ? 'ok' : ''}">${esc(d.state)}</span></td></tr>`).join('') +
    `<tr class="sum"><td class="name">합계</td><td></td><td></td><td></td><td>${money(V.reduce((a, d) => a + d.amt, 0))}</td><td></td></tr>`
  : '<tr><td colspan="6">아직 없음</td></tr>');

/* 특이사항 · 주석 */
if (FS.notes.length) $('#notes').innerHTML = FS.notes.map(n => `<li>${esc(n)}</li>`).join('');
else { const box = $('#notes').parentElement, sec = box.parentElement; box.remove(); sec.style.gridTemplateColumns = '1fr'; }
$('#fn').innerHTML = [
  `수익률은 시간가중수익률(TWR): 일간 수익률 = 당일 NAV ÷ (전일 NAV + 당일 투입) − 1 을 이어 붙여 분할 투입 효과를 제거. 투입 원금 대비 손익(금액가중)은 ${spct(X.mwr)}.`,
  `NAV = SPY·BIL 종가 평가액 + 현금. 분배금은 운용사(SSGA) 발표 금액을 분배락일에 원천징수 15% 차감 후 미수로 반영.`,
  `벤치마크는 한국투자증권 Open API 수정주가(분배금 세전 재투자, 매매 비용 없음). ${BM || ''}는 매일 리밸런싱 가정.`,
  `누적 매매 비용 ${money(X.fees)} (투입 원금의 ${pct(X.fee_pct, 2)}). 초기 분할 투입 구간의 매수 비용이 TWR에 크게 반영됨.`,
  `운용 기간이 ${X.n_days}거래일로 짧아 연율 변동성·참여율은 참고용.`,
].map(s => `<li>${esc(s)}</li>`).join('');

/* 차트 공통 */
function tipEl(box) { let t = box.querySelector('.tip'); if (!t) { t = document.createElement('div'); t.className = 'tip'; box.appendChild(t); } return t; }
function showTip(box, html, x, y) { const t = tipEl(box); t.innerHTML = html; t.style.display = 'block';
  t.style.left = Math.min(Math.max(x + 14, 0), box.clientWidth - t.offsetWidth) + 'px'; t.style.top = Math.max(y - 20, 0) + 'px'; }
const hideTip = box => { const t = box.querySelector('.tip'); if (t) t.style.display = 'none'; };
function niceStep(span, n) { const raw = span / n, p = Math.pow(10, Math.floor(Math.log10(raw))); for (const s of [1, 2, 2.5, 5, 10]) if (s * p >= raw) return s * p; }
function frame(box, H, ml, mr, mt, mb) { box.querySelectorAll('svg').forEach(s => s.remove());
  const W = box.clientWidth || 600, svg = el('svg', {viewBox: `0 0 ${W} ${H}`, height: H}); box.prepend(svg);
  return {svg, W, H, x0: ml, x1: W - mr, y0: H - mb, y1: mt}; }
const xlabels = (f, T, xs, k) => { const n = T.length, every = Math.max(1, Math.ceil(n / k));
  T.forEach((d, i) => { if ((i % every === 0 && n - 1 - i >= every * 0.6) || i === n - 1) {
    const t = el('text', {x: xs(i), y: f.y0 + 18, 'text-anchor': i === 0 ? 'start' : i === n - 1 ? 'end' : 'middle'}, f.svg); t.textContent = md(d); } }); };

/* 기준가 차트 + 사건 주석 */
const EV = [];
D.forEach((s, i) => { if (i === 0) EV.push({d: s.d, label: '운용 시작'}); else if (s.cyc !== D[i - 1].cyc) EV.push({d: s.d, label: `사이클 ${s.cyc} 시작`}); });
FS.events.forEach(e => EV.push(e));
const DIVD = {}; DATA.divs.forEach(v => (DIVD[v.d] = DIVD[v.d] || []).push(v));
let VIEW = 'cycle';
function navChart() {
  const box = $('#c-nav'), S = VIEW === 'cycle' ? D.filter(s => s.cyc === K.cycle) : D, n = S.length;
  if (!n) return;
  $('#nav-desc').textContent = `${md(S[0].d)} → ${md(S[n - 1].d)} 일간 종가 · NAV와 floor 사이가 cushion`;
  const W = box.clientWidth || 700, ml = 8, mr = 62, xs = i => ml + (W - ml - mr) * (n === 1 ? 0.5 : i / (n - 1));
  const ev = EV.map(e => ({...e, i: S.findIndex(s => s.d >= e.d)})).filter(e => e.i >= 0 && e.d >= S[0].d && e.d <= S[n - 1].d).sort((a, b) => a.i - b.i);
  const lanes = [];
  ev.forEach(e => { const x = xs(e.i), w = tw(e.label); e.x = x; e.end = x + 4 + w > W - 4; const a = e.end ? x - 4 - w : x + 4;
    let L = 0; while (lanes[L] != null && lanes[L] > a - 8) L++; lanes[L] = a + w; e.lane = L; });
  const mt = 10 + lanes.length * 18, f = frame(box, 380 + lanes.length * 18, ml, mr, mt, 28);
  let lo = Math.min(...S.map(s => Math.min(s.nav, s.floor))), hi = Math.max(...S.map(s => s.nav));
  const pad = (hi - lo) * 0.1 || hi * 0.02; lo -= pad; hi += pad;
  const step = niceStep(hi - lo, 4); lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  const ys = v => f.y0 - (f.y0 - f.y1) * (v - lo) / (hi - lo);
  for (let v = lo; v <= hi + 1e-6; v += step) {
    el('line', {x1: f.x0, x2: f.x1, y1: ys(v), y2: ys(v), style: 'stroke:var(--line)'}, f.svg);
    el('text', {x: f.x1 + 8, y: ys(v) + 4}, f.svg).textContent = '$' + (v / 1000).toFixed(step < 1000 ? 1 : 0) + 'k';
  }
  xlabels(f, S.map(s => s.d), xs, 7);
  ev.forEach(e => { const y = mt - 8 - e.lane * 18;
    el('line', {x1: e.x, x2: e.x, y1: y + 4, y2: f.y0, style: 'stroke:var(--t4)', 'stroke-dasharray': '2 3'}, f.svg);
    el('text', {x: e.end ? e.x - 4 : e.x + 4, y, class: 'ev', 'text-anchor': e.end ? 'end' : 'start'}, f.svg).textContent = e.label; });
  const P = k => S.map((s, i) => xs(i) + ',' + ys(s[k]));
  el('path', {d: 'M' + P('nav').join('L') + 'L' + P('floor').reverse().join('L') + 'Z', style: 'fill:var(--acc-weak)'}, f.svg);
  el('path', {d: 'M' + P('floor').join('L'), fill: 'none', style: 'stroke:var(--t3)', 'stroke-width': 1.5, 'stroke-dasharray': '5 4'}, f.svg);
  el('path', {d: 'M' + P('nav').join('L'), fill: 'none', style: 'stroke:var(--acc)', 'stroke-width': 2.25, 'stroke-linejoin': 'round'}, f.svg);
  S.forEach((s, i) => { if (DIVD[s.d]) el('path', {d: `M${xs(i)},${f.y0 - 9}l5,9h-10Z`, style: 'fill:var(--t3)'}, f.svg); });
  const Ls = S[n - 1];
  el('circle', {cx: xs(n - 1), cy: ys(Ls.nav), r: 4.5, style: 'fill:var(--acc);stroke:var(--bg)', 'stroke-width': 2}, f.svg);
  const cross = el('line', {y1: f.y1, y2: f.y0, style: 'stroke:var(--t3)', visibility: 'hidden'}, f.svg);
  const hit = el('rect', {x: f.x0, y: f.y1, width: f.x1 - f.x0, height: f.y0 - f.y1, fill: 'transparent'}, f.svg);
  hit.addEventListener('mousemove', e => {
    const b = f.svg.getBoundingClientRect(), px = (e.clientX - b.left) * f.W / b.width;
    const i = Math.max(0, Math.min(n - 1, Math.round((px - f.x0) / ((f.x1 - f.x0) / Math.max(1, n - 1))))), s = S[i], c = s.nav - s.floor;
    cross.setAttribute('x1', xs(i)); cross.setAttribute('x2', xs(i)); cross.setAttribute('visibility', 'visible');
    const evs = ev.filter(x => x.i === i).map(x => `<div class="r"><span>${esc(x.label)}</span></div>`).join('');
    const dv = (DIVD[s.d] || []).map(v => `<div class="r"><span class="m">${esc(v.k)} 분배락</span><span>$${v.dps.toFixed(4)}/주</span></div>`).join('');
    showTip(box, `<b>${s.d}</b>${evs}<div class="r"><span class="m">NAV</span><span>${money(s.nav)}</span></div>
      <div class="r"><span class="m">floor</span><span>${money(s.floor)}</span></div>
      <div class="r"><span class="m">cushion</span><span>${pct(c / s.nav)}</span></div>
      <div class="r"><span class="m">SPY 종가</span><span>${money(s.spy)}</span></div>${dv}`, xs(i) * b.width / f.W, e.clientY - b.top);
  });
  hit.addEventListener('mouseleave', () => { cross.setAttribute('visibility', 'hidden'); hideTip(box); });
}
document.querySelectorAll('#seg button').forEach(b => b.addEventListener('click', () => {
  VIEW = b.dataset.v; document.querySelectorAll('#seg button').forEach(x => x.classList.toggle('on', x === b)); navChart(); }));

/* 누적 수익률 차트 */
const PCOL = {CPPI: ['--acc', 2.5, ''], SPY: ['--ink', 1.5, ''], BIL: ['--t3', 1.5, '2 3']};
const pcol = c => PCOL[c] || ['--t2', 1.5, '6 4'];
function perfChart() {
  if (!PF) return;
  const box = $('#c-perf'), f = frame(box, 280, 34, 104, 10, 26), T = PF.dates, n = T.length, C = PF.cols;
  let lo = Math.min(...C.flatMap(c => PF.idx[c])), hi = Math.max(...C.flatMap(c => PF.idx[c]));
  const pad = (hi - lo) * 0.1 || 1; lo -= pad; hi += pad;
  const step = niceStep(hi - lo, 4); lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  const xs = i => f.x0 + (f.x1 - f.x0) * i / Math.max(1, n - 1), ys = v => f.y0 - (f.y0 - f.y1) * (v - lo) / (hi - lo);
  for (let v = lo; v <= hi + 1e-9; v += step) {
    el('line', {x1: f.x0, x2: f.x1, y1: ys(v), y2: ys(v), style: Math.abs(v - 100) < 1e-9 ? 'stroke:var(--t3)' : 'stroke:var(--line)'}, f.svg);
    el('text', {x: f.x0 - 8, y: ys(v) + 4, 'text-anchor': 'end'}, f.svg).textContent = v.toFixed(step < 1 ? 1 : 0);
  }
  xlabels(f, T, xs, 5);
  [...C].reverse().forEach(c => { const [v, w, dsh] = pcol(c);
    el('path', {d: 'M' + PF.idx[c].map((y, i) => xs(i) + ',' + ys(y)).join('L'), fill: 'none', style: `stroke:var(${v})`, 'stroke-width': w,
      'stroke-dasharray': dsh, 'stroke-linejoin': 'round'}, f.svg); });
  const labs = C.map(c => ({c, y: ys(PF.idx[c][n - 1])})).sort((a, b) => a.y - b.y);
  for (let i = 1; i < labs.length; i++) if (labs[i].y - labs[i - 1].y < 15) labs[i].y = labs[i - 1].y + 15;
  labs.forEach(({c, y}) => el('text', {x: f.x1 + 8, y: y + 4, style: c === 'CPPI' ? 'fill:var(--ink);font-weight:700' : ''}, f.svg)
    .textContent = `${c} ${spct(PF.idx[c][n - 1] / 100 - 1, 1)}`);
  const cross = el('line', {y1: f.y1, y2: f.y0, style: 'stroke:var(--t3)', visibility: 'hidden'}, f.svg);
  const hit = el('rect', {x: f.x0, y: f.y1, width: f.x1 - f.x0, height: f.y0 - f.y1, fill: 'transparent'}, f.svg);
  hit.addEventListener('mousemove', e => { const b = f.svg.getBoundingClientRect(), px = (e.clientX - b.left) * f.W / b.width;
    const i = Math.max(0, Math.min(n - 1, Math.round((px - f.x0) / ((f.x1 - f.x0) / Math.max(1, n - 1)))));
    cross.setAttribute('x1', xs(i)); cross.setAttribute('x2', xs(i)); cross.setAttribute('visibility', 'visible');
    showTip(box, `<b>${T[i]}</b>` + C.map(c => `<div class="r"><span class="m">${esc(c)}</span><span>${spct(PF.idx[c][i] / 100 - 1)}</span></div>`).join(''),
      xs(i) * b.width / f.W, e.clientY - b.top); });
  hit.addEventListener('mouseleave', () => { cross.setAttribute('visibility', 'hidden'); hideTip(box); });
}

function draw() { navChart(); perfChart(); }
draw();
const ro = new ResizeObserver(() => { clearTimeout(ro.t); ro.t = setTimeout(draw, 100); });
ro.observe($('main'));
}
</script>
</body>
</html>
"""
