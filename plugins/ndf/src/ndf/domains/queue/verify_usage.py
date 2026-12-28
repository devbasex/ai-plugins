"""`ndf verify --usage`: 確かめに行く前に、すでに起きた利用の記録でマージ後の確認の行を拾う（#6675。設計は
docs/ndf/detail/queue-verify.md の「利用の記録で拾う」）。

`ndf supervisor` の確かめのサイクルが周ごとに仕分けの前に呼び（`verify_cycle.observe_usage`）、人や任せた AI は `ndf verify --usage` で 1 回行う。
ここは記録の抜き書き・行の集め方・AI の回答の直し方を持つ。Issue へ書くのは `verify_results.apply_result`（今の `ndf verify` と同じ口）である。

- 集める行: 確認の Issue（`check:` の行を持つか、バージョンごとの確認のまとめ）の、チェックの無い `check:` と `human:` の行。
  `after:`・`count:` の揃っていない Issue の行は集めない。`decide:` の行は AI に渡さない
- 集める記録: 対応表 `KINDS` の種類だけを、決まった項目だけの抜き書き（E 番号）にする。会話の中身・作業ディレクトリ・アカウントの名前・
  環境変数の値は入れない。読んだ位置（保存先ごとのバイトの位置）から後の記録を、古い順に `verify.usage` の件数まで読む
- 突き合わせ: AI は行ごとに、決まった選択肢（満たす・通らなかった・足りない・対象外）と、行の条件を部分に分けて部分ごとに挙げた E 番号を返す。
  部分のどれかに E 番号が無い・抜き書きに無い E 番号を挙げた「満たす」「通らなかった」は、足りないに直す（`settle_match`）
"""

from __future__ import annotations

import platform
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.domains.hooks.tables import json_object
from ndf.domains.queue import history, start_waits, verify_results
from ndf.domains.relay import queue_window, registry
from ndf.domains.run.start_conditions import AFTER, CHECK, COUNT, HUMAN

# 確かめの結果に書く環境の名前
ENVIRONMENT = "利用の記録"
# AI の選択肢: 満たす・通らなかった・足りない・対象外
MET, FAILED, SHORT, OUT = "met", "failed", "short", "out"
# 1 周で抜き書きに入れる記録の件数の上限
LIMIT = "verify.usage"
# チェックを付けてよい行の種類
KINDS_CHECKED = (CHECK, HUMAN)
# 抜き書きの番号と、AI に渡す行の番号
EVIDENCE_ID, ROW_ID = "E{}", "R{}"
# 記録の保存先の頭（読んだ位置のキーは `<頭>:<ファイルの名前>`）
RELAY, HISTORY = "relay", "history"
# 計画の履歴のうち抜き書きに入れない処理（周ごとの判断と、この突き合わせ自身の行は記録が増え続け、AI を毎周呼ぶことになる）
_HISTORY_SKIPPED = history.END_ONLY
# 計画の履歴に書く回答の内訳の語（選択肢 → 語）
_SHOWN = {MET: "満たす", FAILED: "通らなかった", SHORT: "足りない", OUT: "対象外"}

# 記録の種類 → 抜き書きの語と、入れる項目（項目の名前 → 抜き書きの語）。表に無い種類は数えない
KINDS: dict[tuple[str, str], tuple[str, dict[str, str]]] = {
    (RELAY, "section"): ("会話の起動", {"resume": "続きから"}),
    (RELAY, "account_choice"): ("アカウントの選び", {"scene": "場面", "reason": "選んだ理由"}),
    (RELAY, "takeover"): ("別のアカウントへの引継ぎ", {"reason": "引き継いだ理由"}),
    (HISTORY, "launch"): ("計画の起動", {"kind": "処理", "name": "Issue", "ok": "成否"}),
    (HISTORY, "end"): ("計画の終わり", {"kind": "処理", "name": "Issue", "ok": "成否"}),
}


class Record(NamedTuple):
    """抜き書きの 1 件。`key` は保存先、`start` は保存先の中の行の初めのバイトの位置。"""

    at: str
    text: str
    key: str
    start: int


def rows_to_match(waits: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """条件待ちの行 `waits` から、利用の記録で拾う行（`issue`・`text`・`kind`）。確認の Issue（`check:` の行を持つか、バージョンごとの確認のまとめ）
    だけを見る。着手の前の人の作業を待つ Issue の `human:` の行にチェックを付けて、作る前に閉じないためである。"""
    out = []
    for wait in waits:
        unmet = start_waits.unmet_of(wait)
        if not start_waits.verified(wait) or any(c["kind"] in (AFTER, COUNT) for c in unmet):
            continue
        out += [{"issue": wait["issue"], "text": c["text"], "kind": c["kind"]} for c in unmet if c["kind"] in KINDS_CHECKED]
    return out


def excerpt(source: str, row: Mapping[str, Any], version: Optional[str], system: str) -> Optional[str]:
    """記録の 1 行 `row` の抜き書きの文。表 `KINDS` に無い種類と、時刻の無い行は None。"""
    kind = row.get("event" if source == HISTORY else "kind")
    if (source, kind) not in KINDS or not isinstance(row.get("at"), str) or (source == HISTORY and row.get("kind") in _HISTORY_SKIPPED):
        return None
    word, fields = KINDS[(source, str(kind))]
    shown = "、".join(f"{label} {row[name]}" for name, label in fields.items() if row.get(name) is not None)
    said_version = row.get("version") or version
    tail = "・".join(v for v in (said_version and f"NDF {said_version}", system) if v)
    return f"{row['at']} {word}" + (f"（{shown}）" if shown else "") + (f" {tail}" if tail else "")


def _whole_rows(path: Path, offset: int) -> tuple[list[tuple[dict[str, Any], int]], int]:
    """`path` のバイトの位置 `offset` から後の、改行で終わる行（行と行の初めの位置）と、読み終えた位置。無い・読めなければ空。"""
    try:
        with path.open("rb") as f:
            f.seek(offset)
            data = f.read()
    except OSError:  # 消えた・読めない記録は、次の周で読み直す
        return [], offset
    out, at = [], offset
    for line in data[: data.rfind(b"\n") + 1].split(b"\n")[:-1]:
        row = json_object(line.decode("utf-8", errors="replace"))
        if row is not None:
            out.append((row, at))
        at += len(line) + 1
    return out, at


def _usage_files(state_dir: Path) -> list[tuple[str, Path, Optional[str]]]:
    """読む保存先（キー・ファイル・記録にバージョンが無いときのバージョン）。中継のラッパーの記録と、計画の履歴（このリポジトリの行だけを読む）。"""
    out: list[tuple[str, Path, Optional[str]]] = []
    for log in sorted(registry.wrappers_dir(state_dir).glob(f"*/{registry.LOG_FILE}")):
        state = registry.read_state(log.parent) if (log.parent / registry.STATE_FILE).is_file() else None
        out.append((f"{RELAY}:{log.parent.name}", log, None if state is None else state.get("version")))
    folder = queue_window.folder_of(state_dir) / "history"
    out += [(f"{HISTORY}:{path.name}", path, None) for path in sorted(folder.glob("????-??-??.jsonl"))]
    return out


def read_usage_records(
    state_dir: Path, main: str, positions: Optional[Mapping[str, int]], count: int
) -> tuple[list[Record], dict[str, int]]:
    """状態の保存先 `state_dir` の記録のうち、読んだ位置 `positions` から後の抜き書き（古い順に `count` 件まで）と、次の読んだ位置。

    `positions` が None（初めて読む・人が `ndf verify --usage` を打った）なら、新しい順に `count` 件を読み、位置はどの保存先も読み終えた所にする。
    件数で残した記録は、次の周に読む（その保存先の位置は残した最初の記録の位置）。"""
    system = platform.system()
    found: list[Record] = []
    ends: dict[str, int] = {}
    for key, path, version in _usage_files(state_dir):
        source = key.split(":", 1)[0]
        rows, ends[key] = _whole_rows(path, 0 if positions is None or key not in positions else positions[key])
        for row, start in rows:
            if source == HISTORY and row.get("repo") != main:
                continue
            text = excerpt(source, row, version, system)
            if text is not None:
                found.append(Record(str(row["at"]), text, key, start))
    found.sort(key=lambda r: r.at)
    if positions is None:
        return found[-count:] if count else [], ends
    nxt = dict(ends)
    for record in found[count:]:
        nxt[record.key] = min(nxt[record.key], record.start)
    return found[:count], nxt


def count_limit() -> int:
    """1 周で抜き書きに入れる記録の件数の上限。"""
    return int(limits.value(LIMIT, "count"))


def evidence_ids(records: Sequence[Record]) -> dict[str, str]:
    """抜き書きの番号（`E1` から）→ 抜き書きの文。"""
    return {EVIDENCE_ID.format(i): r.text for i, r in enumerate(records, 1)}


def row_ids(rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """行の番号（`R1` から）→ 行。"""
    return {ROW_ID.format(i): r for i, r in enumerate(rows, 1)}


def settle_match(row: Mapping[str, Any], said: Mapping[str, Any], ids: Mapping[str, str]) -> Optional[dict[str, Any]]:
    """AI の 1 行の回答 `said`（`answer`・`parts`・`reason`）を、`verify_results` の回答（通った・通らなかった）にする。書かない回答（足りない・対象外と、
    足りないに直したもの）は None。部分の一覧が空・部分のどれかに E 番号が無い・抜き書き `ids` に無い E 番号を挙げた回答と、
    行の種類が `check:`・`human:` でない行は、足りないに直す。"""
    choice, parts = said["answer"], list(said["parts"])
    if choice not in (MET, FAILED) or row["kind"] not in KINDS_CHECKED or not parts:
        return None
    cited = [str(e) for p in parts for e in p["evidence"]]
    if any(not p["evidence"] for p in parts) or any(e not in ids for e in cited):
        return None
    cited = list(dict.fromkeys(cited))
    result = verify_results.PASSED if choice == MET else verify_results.FAILED
    evidence = "; ".join(f"{e} {ids[e]}" for e in cited)
    return {
        "row": row["text"],
        "result": result,
        "evidence": evidence,
        "shots": [],
        "reason": str(said["reason"]),
        "watch": [],
        "by": " ".join(cited),
    }


def match_counts(rows: int, records: int, answers: Mapping[str, Mapping[str, Any]], written: int) -> str:
    """計画の履歴に書く突き合わせの 1 回の内訳: 渡した行と記録の件数・AI の選択肢ごとの件数・Issue に書いた件数（#6966）。"""
    said = [str(a.get("answer")) for a in answers.values()]
    counts = "・".join(f"{word} {said.count(choice)}" for choice, word in _SHOWN.items())
    return f"行 {rows}・記録 {records}・{counts}・書いた {written}"


def usage_context(base: Mapping[str, Any], by: str) -> dict[str, Any]:
    """`verify_results.apply_result` に渡す文脈。環境は `利用の記録`、確かめの Issue は無く、どの記録で確かめたか（E 番号）を添え、`human:` の行にも
    チェックを付ける。"""
    return {**base, "environment": ENVIRONMENT, "verify_issue": None, "by": by, "kinds": KINDS_CHECKED}
