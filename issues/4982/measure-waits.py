"""#4982 の設計書の「実測」の値を出す測定のスクリプト（製品のコードではない。設計の根拠を同じ値へ辿り直すために置く）。

使い方:
    python3 issues/4982/measure-waits.py \
        --transcripts /persistent/group/.claude/projects/-work-ai-plugins \
        --db /work/ai-plugins/.ndf/var/state/progress.sqlite \
        --since 2026-11-01 --until 2026-12-11

- transcripts: Claude Code の会話の記録（`~/.claude/ndf/accounts/*/projects` はこのディレクトリへのリンク）。レーンの conductor の会話は、
  最初の `/goal` の引数に「ndf lanes row end」を含む会話とする（行を始める起動・続きの起動の `/goal` の文がこの語を持つ）
- db: 計画の状態の保存先（SQLite）。読み取り専用で開く
- 期間: 会話は最初の記録の時刻、計画の事象は `at` で絞る（UTC）
- モデルは claude-opus-5-5 の呼び出しだけを数える（レーンの conductor の既定）
- 費用は入力の token に換算する: 入力 1・1 時間の書き込み 2.0・5 分の書き込み 1.25・読み出し 0.05（Opus 5.5）・出力 5
- M5 は、期間の終わり（`--until`）までに解けなかった待ちも、その時点までの長さで持つ。ある 50 分の区間で解けたかの割合の分母には、
  区間の終わりまで観測できた未解消の待ちを入れる（解けた待ちだけを分母にすると、長い待ちが落ちて割合が高く出る）
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import json
import os
import sqlite3

MODEL = "claude-opus-5-5"
WINDOW = 3000  # キャッシュの寿命 3600 秒 − 余白 600 秒（`cache.wake` の seconds）


def ts(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T"))


def cost(u: dict) -> float:
    return u["i"] + 2.0 * u["w1h"] + 1.25 * u["w5m"] + 0.05 * u["cr"] + 5 * u["o"]


def quant(v, ps=(10, 25, 50, 75, 90), scale=1.0):
    v = sorted(v)
    return [round(v[int(p / 100 * (len(v) - 1))] / scale, 1) for p in ps] if v else []


def load(path: str):
    """会話の記録 1 つを、呼び出し（同じ message.id をまとめる）と入力の列にする。"""
    ev, seen, goal = [], {}, None
    for line in open(path, errors="replace"):
        try:
            o = json.loads(line)
        except ValueError:
            continue
        t = o.get("type")
        if t == "assistant":
            m = o["message"]
            u = m.get("usage") or {}
            cc = u.get("cache_creation") or {}
            tools = [c.get("name") for c in m["content"] if c.get("type") == "tool_use"]
            inputs = [json.dumps(c.get("input"), ensure_ascii=False) for c in m["content"] if c.get("type") == "tool_use"]
            if m.get("id") in seen:
                e = seen[m["id"]]
                e["tools"] += tools
                e["inputs"] += inputs
                e["stop"] = m.get("stop_reason") or e["stop"]
                e["end"] = o["timestamp"]
                continue
            e = dict(
                k="A",
                t=o["timestamp"],
                end=o["timestamp"],
                stop=m.get("stop_reason"),
                tools=tools,
                inputs=inputs,
                model=m.get("model"),
                u=dict(
                    i=u.get("input_tokens", 0),
                    w1h=cc.get("ephemeral_1h_input_tokens", 0),
                    w5m=cc.get("ephemeral_5m_input_tokens", 0),
                    cr=u.get("cache_read_input_tokens", 0),
                    cw=u.get("cache_creation_input_tokens", 0),
                    o=u.get("output_tokens", 0),
                ),
            )
            seen[m["id"]] = e
            ev.append(e)
        elif t == "user" and o.get("timestamp"):
            c = o["message"]["content"]
            s = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
            if goal is None and "command-name>/goal" in s:
                goal = (s, o["timestamp"])
            ev.append(dict(k="U", t=o["timestamp"]))
    return ev, goal


def ctx(e):
    return e["u"]["i"] + e["u"]["cw"] + e["u"]["cr"]


def transcripts(root: str, since: str, until: str):
    out = []
    for path in glob.glob(os.path.join(root, "*.jsonl")):
        ev, goal = load(path)
        if goal is None or "ndf lanes row end" not in goal[0]:
            continue
        if not (since <= goal[1][:10] < until):
            continue
        out.append((path, ev, goal))
    return out


def measure_transcripts(sessions):
    asks, resumes, rereads = [], [], []
    for _path, ev, goal in sessions:
        calls = [e for e in ev if e["k"] == "A" and e["model"] == MODEL]
        # (1) 承認の質問（AskUserQuestion）の直前の文脈と、回答の後の最初の呼び出しのキャッシュ
        for a, b in zip(calls, calls[1:]):
            if "AskUserQuestion" in a["tools"]:
                asks.append(dict(gap=(ts(b["t"]) - ts(a["end"])).total_seconds(), ctx=ctx(a), cr=b["u"]["cr"]))
        # (2) 5 分以上静かだった後の入力から最初の応答までの秒（キャッシュの当たり外れ別）
        prev, last_u = None, None
        for e in ev:
            if e["k"] == "U":
                last_u = e
                continue
            if e["model"] != MODEL:
                continue
            if prev and last_u and (ts(last_u["t"]) - ts(prev["t"])).total_seconds() >= 300:
                resumes.append(
                    dict(prev=ctx(prev), hit=e["u"]["cr"] >= 0.9 * ctx(prev), lat=(ts(e["t"]) - ts(last_u["t"])).total_seconds())
                )
            prev, last_u = e, None
        # (3) 新しい会話の読み直し: 既存のスプリントを続ける起動（`progress new` を持たない）で、最初の `progress next` の結果を読む呼び出しまで
        new_sprint = '"progress", "new' in goal[0] or 'progress\\", \\"new' in goal[0]
        if new_sprint or not calls or calls[0]["model"] != MODEL:
            continue
        k = next((j for j, e in enumerate(calls) if any("progress next" in c or 'progress\\", \\"next' in c for c in e["inputs"])), None)
        if k is None or k + 1 >= len(calls):
            continue
        pre = calls[: k + 2]
        rereads.append(
            dict(
                calls=len(pre), secs=(ts(pre[-1]["t"]) - ts(goal[1])).total_seconds(), cost=sum(cost(e["u"]) for e in pre), ctx=ctx(pre[-1])
            )
        )
    return asks, resumes, rereads


def measure_plan(db: str, since: str, until: str):
    """待ちの種類ごとに (長さの秒, 解けたか) の一覧を返す。解けなかった待ちの長さは期間の終わりまで。"""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    end = ts(until)
    waits = collections.defaultdict(list)
    open_ = {}
    rows = c.execute(
        "select machine_id,row_key,kind,at,payload from ndf_progress_events where kind in "
        "('request_opened','request_answered','request_closed','release_recorded') and at >= ? and at < ? order by machine_id,seq",
        (since, until),
    )
    for mid, key, kind, at, payload in rows:
        p = json.loads(payload) if payload else {}
        if kind == "request_opened":
            body = p.get("body") or {}
            what = body.get("kind")
            if what == "lane_question":
                headers = " ".join(q.get("header", "") for q in body.get("questions", []))
                what = "承認ゲートの質問" if "承認" in headers else "そのほかの質問"
            elif what == "lane-release":
                what = "リリースの結果"
            open_[(mid, key)] = (what, at)
        elif (mid, key) in open_:
            what, opened = open_.pop((mid, key))
            waits[what].append(((ts(at) - ts(opened)).total_seconds(), True))
    for what, opened in open_.values():
        waits[what].append(((end - ts(opened)).total_seconds(), False))
    for (mid,) in c.execute("select id from ndf_progress_machines where level='lane'"):
        ev = c.execute(
            "select kind,row_key,at from ndf_progress_events where machine_id=? and at >= ? and at < ? and kind in "
            "('row_held','row_resumed','row_entered','row_ended','row_cancelled') order by seq",
            (mid, since, until),
        ).fetchall()
        for i, (kind, row, at) in enumerate(ev):
            if kind == "row_held":
                nxt = next((e for e in ev[i + 1 :] if e[1] == row), None)
                if nxt:
                    waits["フェーズの待ち"].append(((ts(nxt[2]) - ts(at)).total_seconds(), True))
                else:
                    waits["フェーズの待ち"].append(((end - ts(at)).total_seconds(), False))
    return waits


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--transcripts", required=True)
    ap.add_argument("--db", required=True)
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", required=True)
    a = ap.parse_args()
    sessions = transcripts(a.transcripts, a.since, a.until)
    asks, resumes, rereads = measure_transcripts(sessions)
    print(f"# レーンの conductor の会話 {len(sessions)} 件")
    print(f"## M1 承認の質問の直前の文脈の大きさ（token）: n={len(asks)} 分位(10/25/50/75/90)={quant([x['ctx'] for x in asks])}")
    print("## M2 質問から回答の後の最初の呼び出しまでの間隔と、キャッシュに当たった数（読み出し ≥ 直前の文脈の 0.9）")
    for lo, hi in [(0, 300), (300, 900), (900, 1800), (1800, 3600), (3600, 3 * 3600), (3 * 3600, 1e12)]:
        s = [x for x in asks if lo <= x["gap"] < hi]
        h = [x for x in s if x["cr"] >= 0.9 * x["ctx"]]
        print(f"   {lo // 60:>4.0f}〜{min(hi, 1e9) // 60:<8.0f}分: n={len(s):4d} 当たり={len(h):4d}")
    print("## M3 5 分以上静かだった後の、入力から最初の応答までの秒（直前の文脈の大きさ別、分位 25/50/75/90）")
    for lo, hi in [(0, 1e5), (1e5, 2e5), (2e5, 3e5), (3e5, 4e5), (4e5, 1e9)]:
        h = [x["lat"] for x in resumes if x["hit"] and lo <= x["prev"] < hi]
        m = [x["lat"] for x in resumes if not x["hit"] and lo <= x["prev"] < hi]
        print(
            f"   {lo / 1e3:.0f}〜{hi / 1e3:.0f}k: 当たり n={len(h)} {quant(h, (25, 50, 75, 90))} / 外れ n={len(m)} {quant(m, (25, 50, 75, 90))}"
        )
    print(f"## M4 新しい会話の読み直し: n={len(rereads)}")
    for k in ("calls", "secs", "cost", "ctx"):
        print(f"   {k} 分位(10/25/50/75/90)={quant([x[k] for x in rereads])}")
    half = sorted(x["cost"] for x in rereads)[len(rereads) // 2] / 2
    print(
        f"   読み直しの中央値の半分 {half:.0f} より小さい文脈で質問した割合: {sum(x['ctx'] < half for x in asks) / max(1, len(asks)):.3f}"
    )
    waits = measure_plan(a.db, a.since, a.until)
    print("## M5 待ちの種類ごとの長さ（分、分位 10/25/50/75/90）と、次の 50 分で終わる割合")
    print("   （長さの分位は解けた待ちだけ。割合の分母には、その区間の終わりまで観測できた未解消の待ちも入れる）")
    for what in ("承認ゲートの質問", "リリースの結果", "フェーズの待ち", "そのほかの質問"):
        v = waits.get(what, [])
        done = [x for x, ok in v if ok]
        print(f"   {what}: 解けた n={len(done)} 未解消 n={len(v) - len(done)} {quant(done, scale=60)}")
        for t in range(4):
            lo, hi = t * WINDOW, (t + 1) * WINDOW
            ended = [x for x, ok in v if ok and lo < x <= hi]
            base = [x for x, ok in v if (ok and x > lo) or (not ok and x >= hi)]
            if base:
                print(
                    f"      {t * 50:>3}分を越えた {len(base):4d} 件のうち次の 50 分で終わる {len(ended):4d} 件 = {len(ended) / len(base):.2f}"
                )


if __name__ == "__main__":
    main()
