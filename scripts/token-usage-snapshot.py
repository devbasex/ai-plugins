#!/usr/bin/env python3
"""正式版を出すときに、版ごとのトークン消費と所要時間の記録を書き出す（#893）。

`.ndf/release.json` の配布のコマンドとして `release` の手順 3 から呼ばれる。集計は `token-usage.py` の
`collect()` を読み込んで 1 回だけ行い、`docs/metrics/ndf-token-usage/` の `records.jsonl` へ記録を 1 行
足し（同じ版なら書き直し）、`latest.md` を最新の記録の表で書き直す。リリースごとにファイルは増えない（#2976）。

    python3 scripts/token-usage-snapshot.py --released 10.17.9 [--until 2026-09-30T09:00:00Z]
                                            [--min-version 10.17.7] [--out <dir>]

- 表の最初の行は、前の記録（`records.jsonl` の行のうち、`meta.released` が配る版と違い、`meta.until` が
  この打ち切りより前で最も新しいもの）の最後の版。`meta.until` の無い記録は最も古いとみなす
- 記録の名前は打ち切りの UTC の日付。同じ版の記録があればその行を書き直し、別の版の記録が同じ名前を
  持っていれば `-2`・`-3` と進める
- `latest.md` を書き直す前に、そこへ書き足された読み取りを、その記録の行の `reading` へ移す
- 前の行との比が ±30% を超えた版を標準出力に挙げる。その版の読み取りだけをエージェントが書き足す
  （手引きは `docs/metrics/ndf-token-usage/README.md`）

終了コード: 0 書き出した / 1 読み込み・書き出しに失敗した / 2 前の記録が無く `--min-version` も無い /
3 対象の会話が 0 件で、記録を書かなかった（置き場ごとの件数と次に確かめることを標準エラーに出す）。

**出力に会話の本文・ファイルのパス・リポジトリ名・会話の ID を載せない**（`token-usage.py` と同じ）。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RECORDS = "records.jsonl"  # 1 行 1 記録: {"name", "record", "reading"}
LATEST = "latest.md"  # 最新の記録の表。先頭の印で記録の名前を持つ
MARK = "<!-- record: {} -->"
THRESHOLD = 0.30  # 前の行との比がこれを超えた版だけ読み取りを求める（決定 2）
FEW_SESSIONS = 2  # PR を作った会話がこの件数以下の版は、作業の中身の違いが版の違いより大きい
LIVE_WINDOW = 1800  # 打ち切りのこの秒数前以降にも行がある会話は、進行中を含みうる（未確認 U1）
MISSING_LIST = 5  # 表に出ない版がこれより多ければ、並べずに件数と範囲で示す


def load_token_usage():
    """ファイル名にハイフンがあるためパスから読み込む。`@dataclass` がモジュールを引けるよう先に登録する。"""
    name = "token_usage"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name("token-usage.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


tu = load_token_usage()


def safe_key(v: str):
    try:
        return tu.version_key(v)
    except ValueError:
        return None


# ---------- 前の記録と名前 ----------


def read_records(out: Path) -> list[tuple[str, dict]]:
    """`records.jsonl` の行を (名前, 記録) で返す。読めない行は飛ばす。"""
    return [(line["name"], line["record"]) for line in read_lines(out)]


def read_lines(out: Path) -> list[dict]:
    try:
        text = (out / RECORDS).read_text(encoding="utf-8")
    except OSError:
        return []
    lines = []
    for raw in text.splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict) and isinstance(line.get("name"), str) and isinstance(line.get("record"), dict):
            if isinstance(line["record"].get("meta"), dict):
                lines.append(line)
    return lines


def previous_record(records: list[tuple[str, dict]], released: str, until: float) -> tuple[str, dict] | None:
    cands = []
    for name, data in records:
        meta = data["meta"]
        if meta.get("released") == released:
            continue  # 走らせ直しで自分が前に書いた記録を取らない
        t = tu.parse_ts(meta.get("until"))
        t = -math.inf if t is None else t
        if t < until:
            cands.append((t, name, data))
    if not cands:
        return None
    # 同じ打ち切りの記録どうしは、1 組ずつのファイルだった頃の `<名前>.json` の並びで決める
    _, name, data = max(cands, key=lambda c: (c[0], c[1] + ".json"))
    return name, data


def last_version(data: dict) -> str | None:
    versions = [r.get("version") for r in data.get("per_pr") or [] if isinstance(r, dict)]
    keyed = [(safe_key(v), v) for v in versions if isinstance(v, str) and safe_key(v) is not None]
    return max(keyed)[1] if keyed else None


def target_name(records: list[tuple[str, dict]], date: str, released: str) -> str:
    by_name = {name: data for name, data in records}
    n = 1
    while True:
        name = date if n == 1 else f"{date}-{n}"
        if name not in by_name or by_name[name]["meta"].get("released") == released:
            return name
        n += 1


# ---------- 表 ----------


def table(cols: list[str], rows: list[list[str]]) -> list[str]:
    return tu.mdtable.table_markdown(cols, rows).split("\n")  # 包みは token-usage.py が根の lock で読み込み済み


def diff_rows(per_pr: list[dict]) -> list[tuple[dict, float, float | None]]:
    """PR のある版の行と、換算の合計・1 つ上の行との比。"""
    out, prev = [], None
    for r in per_pr:
        if not r["prs"]:
            continue
        total = r["conductor_cost"] + r["supervisor_cost"] + r["worker_cost"]
        ratio = None if not prev else total / prev - 1
        out.append((r, total, ratio))
        prev = total
    return out


def layer_rows(per_role: list[dict]) -> list[list[str]]:
    acc: dict = defaultdict(lambda: defaultdict(float))
    order = {"conductor": 0, "supervisor": 1, "worker": 2}
    for r in per_role:
        a = acc[(r["version"], r["layer"])]
        n = r["count"]
        a["n"] += n
        for k in ("k", "w5", "w1h"):
            a[k] += r[k] * n
        if "p" in r:  # 帳簿の役は呼び出しの並びを持たないため、P・書き直しの分母から外す
            a["pn"] += n
            a["p"] += r["p"] * n
            a["rewrites"] += r["rewrites"]
            a["after"] += r["rewrites_after_5m"]
    rows = []
    for (v, layer), a in sorted(acc.items(), key=lambda x: (tu.version_key(x[0][0]), order.get(x[0][1], 9))):
        n, pn = a["n"], a["pn"]
        rows.append(
            [
                v,
                layer,
                str(int(n)),
                tu._k(a["p"] / pn) if pn else "-",
                f"{a['k'] / n:.1f}",
                tu._m(a["w5"] / n),
                tu._m(a["w1h"] / n),
                str(int(a["rewrites"])) if pn else "-",
                str(int(a["after"])) if pn else "-",
                f"{a['rewrites'] / pn:.2f}" if pn else "-",
            ]
        )
    return rows


@dataclass
class Snapshot:
    released: str
    until_s: str
    until: float
    date: str
    floor: str
    previous: str | None
    diffs: list
    large: list[str]
    by_version: dict
    sessions: list
    tagged: set[str]  # 正式版のタグの版（release_map.load_releases）


def notes(snap: Snapshot) -> list[str]:
    diffs, sessions, until = snap.diffs, snap.sessions, snap.until
    shown = {r["version"] for r, _, _ in diffs}
    few = [f"{r['version']}（{r['sessions_with_pr']} 件）" for r, _, _ in diffs if r["sessions_with_pr"] <= FEW_SESSIONS]
    out = [f"- **PR を作った会話が {FEW_SESSIONS} 件以下の版:** {', '.join(few) or '無し'}。作業の中身の違いが版の違いより大きい"]
    # 配る版のタグは記録を書いた後に打たれるので、配る版を足す
    lo, hi = tu.version_key(snap.floor), tu.version_key(snap.released)
    listed = snap.tagged | {snap.released}
    missing = sorted({v for v in listed if safe_key(v) is not None and lo <= safe_key(v) <= hi and v not in shown}, key=tu.version_key)
    shown_missing = f"{len(missing)} 版（{missing[0]}〜{missing[-1]}）" if len(missing) > MISSING_LIST else ", ".join(missing)
    out.append(
        f"- **正式版のタグにあって表に出ない版:** {shown_missing or '無し'}。"
        "その版で始めた PR つきの会話が無い（会話の版は最初に読んだ版で決まる）"
    )
    live = sorted({s.version for s in sessions if s.end >= until - LIVE_WINDOW}, key=tu.version_key)
    out.append(
        f"- **打ち切りの {LIVE_WINDOW // 60} 分前以降にも行がある会話を含む版:** {', '.join(live) or '無し'}。"
        "進行中だった会話は、値が打ち切りの時刻までの分である"
    )
    return out


def _diff_table_rows(diffs) -> list[list[str]]:
    return [
        [
            r["version"],
            str(r["sessions_with_pr"]),
            str(r["prs"]),
            tu._m(total),
            "-" if ratio is None else f"{ratio:+.0%}",
            tu._m(r["conductor_cost"]),
            tu._m(r["supervisor_cost"]),
            tu._m(r["worker_cost"]),
            tu._m(r["context"]),
            f"{r['minutes']:.1f}",
            tu._m(r["codex_input"]),
        ]
        for r, total, ratio in diffs
    ]


def _reading_lines(large: list[str], diffs: list) -> list[str]:
    """読み取りの節の本文。前の行と比べられた版が無ければ、差が小さいとは書かず、算出できなかったと書く。"""
    if large:
        return [f"差の大きい版: {', '.join(large)}。手引き（README.md）に従い、版ごとに 1〜3 行をここへ書く。"]
    if not any(ratio is not None for _, _, ratio in diffs):
        return [f"前の版と比べられる版が無いため、版ごとの差は算出できなかった（PR を作った会話のある版: {len(diffs)} 件）。"]
    return [f"差の大きい版は無い（すべて ±{THRESHOLD:.0%} の内）。読み取りは要らない。"]


def render(snap: Snapshot, name: str, reading: list[str]) -> str:
    released, until_s, date, floor, previous = snap.released, snap.until_s, snap.date, snap.floor, snap.previous
    diffs, by_version = snap.diffs, snap.by_version
    cmd = f"python3 scripts/token-usage-snapshot.py --released {released} --until {until_s} --min-version {floor}"
    out = [
        MARK.format(name),
        f"# ndf の版ごとのトークン消費と所要時間（{date} 集計・{released} のリリース）",
        "",
        f"**{released} を正式版として出したときの記録である。** 打ち切りの時刻は `{until_s}`。"
        f"表の最初の行は {floor}（前の記録: {previous or 'なし'}）。既定では前の記録の最後の版で、記録どうしが 1 行ずつ重なる。"
        "生の記録・会話の本文・リポジトリ名・会話の ID は残していない。"
        "集計した日時点の記録で、以後の記録の増減には追随しない。",
        "",
        "## 作り方",
        "",
        "同じ打ち切りの時刻で走らせ直すと、記録が残っている間は `records.jsonl` に同じ行ができる。ただし kiro の記録は"
        "ターンに時刻を持たないため、打ち切りをまたいで進行中だった席は credit が変わりうる。",
        "",
        "```bash",
        cmd,
        f"python3 scripts/token-usage.py --min-version {floor} --until {until_s} --by version   # 末尾の「集計の出力」",
        "```",
        "",
        "## 比べるときの注意",
        "",
        *notes(snap),
        "",
        "## 版ごとの差（PR 1 本あたり）",
        "",
        f"換算の合計は conductor・supervisor・worker の換算の和。前の版との差は、表の 1 つ上の行との比である。"
        f"±{THRESHOLD:.0%} を超えた版を下の「読み取り」で扱う。",
        "",
    ]
    out += table(
        ["ndf の版", "会話", "PR", "換算の合計", "前の版との差", "conductor", "supervisor", "worker", "入力", "所要", "codex 入力"],
        _diff_table_rows(diffs),
    )
    out += [
        "",
        "## 版と層ごとの呼び出しとキャッシュ（1 起動あたり）",
        "",
        "P と k と書き込みは 1 起動あたり、書き直しとうち 5 分超は合計の回数である。",
        "",
    ]
    out += table(
        ["ndf の版", "層", "起動", "P", "k", "書き込み 5 分", "書き込み 1 時間", "書き直し", "うち 5 分超", "1 起動あたりの書き直し"],
        layer_rows(by_version["per_role"]),
    )
    out += ["", "## 読み取り", "", *reading]
    body = tu.render_md(by_version, ["version"])
    body = "\n".join("#" + line if line.startswith("## ") else line for line in body.splitlines())
    out += ["", "## 集計の出力", "", body]
    return "\n".join(out) + "\n"


# ---------- 入口 ----------


def parse_until(value: str | None) -> tuple[str, float]:
    if value is None:
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        value = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    t = tu.parse_ts(value)
    if t is None or datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is None:
        raise ValueError(f"--until を時間帯つきの時刻として読めない（例: 2026-09-30T09:00:00Z）: {value}")
    return value, t


def resolve_floor(records: list[tuple[str, dict]], released: str, until: float, min_version: str | None):
    prev = previous_record(records, released, until)
    # 前の記録の行が空（会話の記録の無い CI で書いた記録など）なら、その記録の表の始まりを引き継ぐ
    inherited = (last_version(prev[1]) or prev[1]["meta"].get("min_version")) if prev else None
    return prev, min_version or inherited


def build(args, floor: str, prev, until_s: str, until: float, date: str, name: str) -> tuple[dict, str, list[str], list[str]] | None:
    """記録と latest.md の本文を作る。対象の会話が 0 件なら None（測れなかった記録を残さない）。"""
    sessions, unlinked, skipped = tu.collect(
        args.claude_root, args.codex_root, args.kiro_root, until=until, min_version=floor, usage_root=args.usage_root
    )
    if not sessions:
        return None
    meta = {
        "by": list(tu.AXES),
        "min_version": floor,
        "until": until_s,
        "sessions": len(sessions),
        "sessions_with_pr": sum(1 for s in sessions if s.prs),
        "unlinked_external": unlinked,
        "unlinked_ledger": skipped.pop("帳簿の寄せ先が無い", 0),
        "skipped": skipped,
        "released": args.released,
        "previous": prev[0] if prev else None,
    }
    full = tu.aggregate(sessions, list(tu.AXES)) | {"meta": meta}
    by_version = tu.aggregate(sessions, ["version"]) | {"meta": meta | {"by": ["version"]}}
    diffs = diff_rows(by_version["per_pr"])
    large = [f"{r['version']}（{ratio:+.0%}）" for r, _, ratio in diffs if ratio is not None and abs(ratio) > THRESHOLD]
    reading = _reading_lines(large, diffs)
    snap = Snapshot(
        args.released,
        until_s,
        until,
        date,
        floor,
        prev[0] if prev else None,
        diffs,
        large,
        by_version,
        sessions,
        {r.version for r in tu.release_map.load_releases(args.repo)},
    )
    return full, render(snap, name, reading), large, reading


def empty_reasons(args, floor: str, until: float) -> list[str]:
    """対象の会話が 0 件のときに出す 2 行: 置き場ごとに見つけた件数と、次に確かめること。パスは載せない。"""
    roots = [  # 各読み手（token-usage.py の read_*）が読むファイルの形
        ("--claude-root", args.claude_root, lambda r: r.glob("*/*.jsonl")),
        ("--codex-root", args.codex_root, lambda r: r.glob("**/rollout-*.jsonl")),
        ("--kiro-root", args.kiro_root, lambda r: r.glob("*.json")),
        ("--usage-root", args.usage_root, lambda r: tu.usage_ledger.ledger_files("claude", r)),
    ]
    found = [(opt, root.is_dir(), sum(1 for _ in files(root)) if root.is_dir() else 0) for opt, root, files in roots]
    counts = " / ".join(f"{opt} {n} 件" if exists else f"{opt} 置き場が無い" for opt, exists, n in found)
    ndf, _, _ = tu.read_claude(args.claude_root, tu.IDLE_CAP, until)  # 0 件のときだけ読み直す
    versions = sorted({s.version for s in ndf if safe_key(s.version) is not None}, key=tu.version_key)
    if not found[0][1] or not found[0][2]:
        hint = "--claude-root に会話の記録の置き場を渡す。記録の残る機械で走らせる（会話の記録の無い CI では書けない・手元の記録は 90 日で消える）"
    elif not versions:
        hint = "--claude-root の会話に ndf の Skill を読んだものが無い。置き場と --until の打ち切りを確かめる"
    else:
        hint = f"ndf の会話の版は {versions[0]}〜{versions[-1]} で、表の最初の版 {floor} 以上が無い。--min-version を確かめる"
    return [
        f"対象の会話が 0 件のため、記録を書かなかった。見つけた記録: {counts}（ndf の会話 {len(ndf)} 件）",
        f"次に確かめること: {hint}",
    ]


def latest_reading(md: str) -> tuple[str | None, list[str]]:
    """`latest.md` の印の名前と、「読み取り」の節の行（前後の空行を除く）。"""
    lines = md.splitlines()
    head = lines[0] if lines else ""
    pre, post = MARK.split("{}")
    name = head[len(pre) : -len(post)] if head.startswith(pre) and head.endswith(post) else None
    try:
        start = lines.index("## 読み取り") + 1
    except ValueError:
        return name, []
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    body = lines[start:end]
    while body and not body[0].strip():
        body.pop(0)
    while body and not body[-1].strip():
        body.pop()
    return name, body


def write_record(out: Path, name: str, full: dict, md: str, reading: list[str]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    lines = read_lines(out)
    latest = out / LATEST
    if latest.exists():  # 書き足された読み取りを、書き直す前に記録の行へ移す
        kept, body = latest_reading(latest.read_text(encoding="utf-8"))
        for line in lines:
            if line["name"] == kept and body:
                line["reading"] = body
    new = {"name": name, "record": full, "reading": reading}
    idx = next((i for i, line in enumerate(lines) if line["name"] == name), None)
    if idx is None:
        lines.append(new)
    else:
        lines[idx] = new
    text = "".join(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n" for line in lines)
    (out / RECORDS).write_text(text, encoding="utf-8")
    latest.write_text(md, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="版ごとのトークン消費と所要時間の記録を書き出す")
    home = Path(os.path.expanduser("~"))
    ap.add_argument("--released", required=True, help="配る版")
    ap.add_argument("--until", help="打ち切りの時刻（ISO 8601・時間帯つき）。既定は実行した時刻（UTC・分で切り捨て）")
    ap.add_argument("--min-version", help="表の最初の行。既定は前の記録の最後の版")
    ap.add_argument("--out", type=Path, default=REPO / "docs/metrics/ndf-token-usage")
    ap.add_argument("--repo", type=Path, default=REPO, help="正式版のタグを読むリポジトリ（既定 %(default)s）")
    ap.add_argument("--claude-root", type=Path, default=home / ".claude/projects")
    ap.add_argument("--codex-root", type=Path, default=home / ".codex/sessions")
    ap.add_argument("--kiro-root", type=Path, default=home / ".kiro/sessions/cli")
    ap.add_argument(
        "--usage-root",
        type=Path,
        default=tu.usage_ledger.ledger_dir(),
        help="計画が起動した claude -p の使用量の帳簿のディレクトリ（token-usage.py と同じ既定）",
    )
    args = ap.parse_args(argv)
    try:
        until_s, until = parse_until(args.until)
    except ValueError as e:
        ap.error(str(e))
    if safe_key(args.released) is None:
        ap.error(f"--released を版として読めない: {args.released}")
    date = datetime.fromtimestamp(until, timezone.utc).strftime("%Y-%m-%d")

    try:
        records = read_records(args.out)
        prev, floor = resolve_floor(records, args.released, until, args.min_version)
        if not floor:
            print("前の記録が無い。--min-version で表の最初の版を渡す", file=sys.stderr)
            return 2
        name = target_name(records, date, args.released)
        built = build(args, floor, prev, until_s, until, date, name)
        if built is None:
            print("\n".join(empty_reasons(args, floor, until)), file=sys.stderr)
            return 3
        full, md, large, reading = built
        write_record(args.out, name, full, md, reading)
    except OSError as e:
        print(f"記録を読めない・書けない: {e.strerror or e}", file=sys.stderr)
        return 1
    print(f"書き出した: {RECORDS} の {name} と {LATEST}（表は {floor} から）")
    print(f"差の大きい版: {', '.join(large) or '無し'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
