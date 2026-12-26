"""セッションのコンテナの中で、計画・質問・会話の今の状態を 1 行ずつ出す。

監視する側が標準入力で送り込んで動かす（コンテナに何も置かない）:
    <コンテナへ届くコマンド> python3 - snap < session_state.py
    <コンテナへ届くコマンド> python3 - talk 20 < session_state.py

snap は計画・動いている Issue・質問・最後の報告、talk は会話の終わりの発言とツールの呼び出しを出す。読むだけで、何も変えない。
"""

import glob
import json
import os
import re
import subprocess
import sys

LIVE = ("running", "asking", "repeated", "stuck", "failed")
REPORT_MIN = 120  # これより短い発言は、作業の途中のひとことなので報告に数えない


def one_line(text, limit):
    # 12 桁の数字は AWS のアカウント ID のことがあるので伏せる
    return re.sub(r"(?<!\d)\d{12}(?!\d)", "<12 桁>", " ".join(text.split()))[:limit]


def ndf(*args):
    """ndf の結果 JSON。読めないか、止まった結果なら、失敗の出力の最後の 1 行を持つ ValueError。"""
    done = subprocess.run(["ndf", *args], capture_output=True, text=True, timeout=60)
    try:
        reply = json.loads(done.stdout.splitlines()[0])
    except (ValueError, IndexError):
        reply = {}
    if not reply or reply.get("status") == "stopped":
        lines = (reply.get("summary") or done.stderr.strip() or done.stdout.strip()).splitlines()
        raise ValueError(lines[-1] if lines else f"終了コード {done.returncode}（出力なし）")
    return reply


def rows(path):
    with open(path, errors="ignore") as f:
        for line in f:
            try:
                yield json.loads(line)
            except ValueError:  # 書いている途中の最後の行
                continue


def blocks(row):
    content = (row.get("message") or {}).get("content")
    return [{"type": "text", "text": content}] if isinstance(content, str) else content or []


def is_organizer(path):
    for row in rows(path):
        text = " ".join(b.get("text", "") for b in blocks(row) if b.get("type") == "text")
        if row.get("type") == "user" and text.strip():
            return "handoff/organizer-" in text[:200]
    return False


def transcript(cwd):
    """いちばん新しいオーガナイザーの会話。無ければ、いちばん新しい会話。"""
    name = re.sub(r"[^A-Za-z0-9]", "-", cwd)
    roots = ["/nd-relay/*", os.path.expanduser("~/.claude")]
    paths = {p for root in roots for p in glob.glob(f"{root}/projects/{name}/*.jsonl")}
    found = sorted(paths, key=os.path.getmtime, reverse=True)
    return next((p for p in found if is_organizer(p)), found[0] if found else None)


def snap(cwd):
    out = []
    try:
        plan = ndf("supervisor", "--status")
        out.append(f"計画 {plan['metrics']['state']}")
        for item in plan.get("items", []):
            if item.get("result") in LIVE:
                out.append(f"Issue {item.get('repo', '').split('/')[-1]}{item.get('name')} {item['result']}")
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
        out.append(f"読めない 計画 {one_line(str(e), 200)}")
    try:
        out += [f"質問 {q['id'][:8]} {one_line(q['question'], 160)}" for q in ndf("ask", "list")["items"]]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
        out.append(f"読めない 質問 {one_line(str(e), 200)}")
    path, report = transcript(cwd), None
    for row in rows(path) if path else ():
        if row.get("type") == "assistant":
            for b in blocks(row):
                if b.get("type") == "text" and len(b["text"].strip()) > REPORT_MIN:
                    report = f"報告 {row.get('timestamp', '')[11:16]} {one_line(b['text'], 500)}"
    return out + ([report] if report else [])


def talk(cwd, count):
    path, out = transcript(cwd), []
    for row in rows(path) if path else ():
        at = (row.get("timestamp") or "")[11:19]
        for b in blocks(row):
            if b.get("type") == "text" and b["text"].strip():
                out.append(f"{at} {row.get('type')}: {one_line(b['text'], 1500)}")
            elif b.get("type") == "tool_use":
                out.append(f"{at}   $ {b.get('name')} {one_line(str(b['input'].get('command') or b['input']), 200)}")
    return [f"会話 {os.path.basename(path)}" if path else "会話が無い", *out[-count:]]


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "snap"
    if mode == "talk":
        print("\n".join(talk(os.getcwd(), int(sys.argv[2]) if len(sys.argv) > 2 else 20)))
    else:
        print("\n".join(snap(os.getcwd())))
