"""`ndf verify` の確かめを集めて仕分け、環境ごとにまとめ、空いたスロットで流すものを選ぶ（#6386。設計は
docs/ndf/detail/queue-verify.md の「流れ」「仕分け」「上限と待機中の並び」）。

設定を読む `configured` のほかは、計画の値と設定から決まる関数で、Issue・AI・時計に触れない。

- 集める: 条件待ちの Issue（`queue.start_waits` の行）の、チェックの無い `check:` の行。同じ Issue の `after:`・`count:` が揃っていない行は集めない
- 仕分ける: AI が返した仕分けの名前（決まった 6 つ）を、スクリプトが直す。設定に無い環境の「確かめられる」は「手段が足りない」に、
  理由の無い「検証困難」は「確かめられる」に戻す。仕分けは行の文のハッシュ値ごとに使い回し、新しい行と文が変わった行だけを AI に渡す。
  「手段が足りない」の仕分けだけは、その環境の設定の値のハッシュ値を添えて残し、値が変わったら（無かった環境ができたときを含む）仕分け直す（#6619）
- まとめる: 「確かめられる」行を環境ごとに 1 つの確かめの Issue にまとめる
- 起票する: 環境ごとの確かめの Issue（ラベル `ndf: verify`）の本文に、環境の名前と確かめる行（元の Issue の番号と行の文）を書き、`ndf verify` が読む
- 手段を待つ: 環境の設定の `needs_env`（届く手段に要る環境変数の名前）が 1 つでも渡っていない環境の行は、仕分けも起票もせずに待たせ、
  渡った後の周で流す（`missing_env`。値は読まず、名前の有無だけを見る。#6665）
- 選ぶ: 確かめの Issue は待機中のキューに入り、ほかの Issue と同じくキューの順に流れる（別枠と下限は持たない。#6624）。
  違う環境は並列に、同じ環境は `parallel` を超えない数まで流す
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from ndf import identity
from ndf.core import settings
from ndf.domains.run import remeasure
from ndf.domains.run.start_conditions import AFTER, CHECK, COUNT, ENVIRONMENTS_KEY, section_text

# 確かめを流すかの設定（偽なら確かめのサイクルは何もせず、`check:` の行は人の作業待ちに残る。#6624）
ENABLED_KEY = "verify.enabled"
# 仕分けの名前（AI はこの中から選ぶ）
VERIFIABLE, WORK, LACKING, PEOPLE, DUPLICATE, DIFFICULT = "verifiable", "work", "lacking", "people", "duplicated", "difficult"
SORTS = (VERIFIABLE, WORK, LACKING, PEOPLE, DUPLICATE, DIFFICULT)
# 確かめの Issue の目印のラベル（`ndf run` は流さず、`ndf verify` だけが拾う）と、本文の見出し
VERIFY_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: verify"
ENVIRONMENT_HEADING, ROWS_HEADING = "## 環境", "## 確かめる行"
_ROW = re.compile(r"^\s*-\s+#(\d+):\s+(.*\S)\s*$")


def configured(found: settings.Settings) -> tuple[bool, dict[str, Any]]:
    """設定の、確かめを流すかと環境。読めなければ `settings.SettingsError`（既定へ倒さない）。"""
    return bool(found.resolve(ENABLED_KEY).value), dict(found.resolve(ENVIRONMENTS_KEY).value)


def missing_env(environments: Mapping[str, Any], environ: Mapping[str, str]) -> dict[str, list[str]]:
    """環境の名前 → 設定の `needs_env` のうち `environ` に無いか空の環境変数の名前（足りない環境だけ）。値は返さない。"""
    out = {}
    for name, found in environments.items():
        lacking = [v for v in (found["needs_env"] if "needs_env" in found else []) if not environ.get(v)]
        if lacking:
            out[name] = lacking
    return out


def missing_env_reason(names: Sequence[str]) -> str:
    """足りない環境変数 `names` で手段が無いことの理由の文。"""
    return f"手段が無い（足りない環境変数: {', '.join(names)}）"


def line_key(row: Mapping[str, Any]) -> str:
    """行（`issue`・`text`）の仕分けを使い回すキー。行の文が変われば変わる。"""
    return hashlib.sha256(f"{row['issue']}\n{' '.join(str(row['text']).split())}".encode()).hexdigest()[:16]


def checkable_rows(waits: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """条件待ちの行 `waits` から、確かめる `check:` の行（`issue`・`text`・`environment`・`what`）。
    同じ Issue の `after:`・`count:` がまだ揃っていなければ、その Issue の行は集めない。"""
    out = []
    for wait in waits:
        awaiting = wait["awaiting"]
        if any(c["kind"] in (AFTER, COUNT) and not c["met"] for c in awaiting):
            continue
        out += [
            {"issue": wait["issue"], "text": c["text"], "environment": c["environment"], "what": c["what"]}
            for c in awaiting
            if c["kind"] == CHECK and not c["met"]
        ]
    return out


def environment_key(environments: Mapping[str, Any], name: str) -> str:
    """環境 `name` の設定の値のハッシュ値。設定に無い環境も、無いことを表す 1 つの値を持つ。"""
    return hashlib.sha256(json.dumps(environments.get(name), sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def unsorted_rows(
    rows: Sequence[Mapping[str, Any]], sorted_: Mapping[str, Any], environments: Mapping[str, Any]
) -> list[Mapping[str, Any]]:
    """まだ仕分けていない行（新しい行と文が変わった行）と、「手段が足りない」と仕分けた後に環境の設定が変わった行。無ければ AI を呼ばない。"""

    def stale(row: Mapping[str, Any]) -> bool:
        found = sorted_.get(line_key(row))
        if found is None:
            return True
        return found["sort"] == LACKING and found.get("environment_key") != environment_key(environments, row["environment"])

    return [r for r in rows if stale(r)]


def settle_sort(row: Mapping[str, Any], answer: Mapping[str, Any], environments: Mapping[str, Any]) -> dict[str, Any]:
    """AI の仕分け `answer`（`sort`・`reason`・`watch`・`watch_failed`）を、スクリプトの決まりで直した仕分け。検知の行は検証困難だけが持つ。"""
    sort, reason = answer["sort"], str(answer["reason"]).strip()
    if sort not in SORTS:
        sort, reason = PEOPLE, f"知らない仕分け {sort!r} を返したので、人にしかできない行として残す"
    if (sort == DIFFICULT and not reason) or (sort in (DIFFICULT, WORK) and remeasure.is_remeasure(str(row["text"]))):
        sort = VERIFIABLE  # 測り直しは日が来てから渡すので、長く待つ確かめでも作業でもない（#6713）
    if sort == VERIFIABLE and row["environment"] not in environments:
        sort, reason = LACKING, f"環境 {row['environment']} が設定（{ENVIRONMENTS_KEY}）に無い"
    watch = {k: list(answer[k]) if sort == DIFFICULT and k in answer else [] for k in ("watch", "watch_failed")}
    lacking = {"environment_key": environment_key(environments, row["environment"])} if sort == LACKING else {}
    return {"sort": sort, "reason": reason, **watch, **lacking}


def by_environment(rows: Sequence[Mapping[str, Any]], sorted_: Mapping[str, Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """「確かめられる」に仕分けた行を、環境ごとにまとめる（確かめの Issue 1 件ぶんずつ）。環境の並びは行の並びの順。"""
    out: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        found = sorted_.get(line_key(row))
        if found is not None and found["sort"] == VERIFIABLE:
            out.setdefault(row["environment"], []).append(row)
    return out


def fits(item: Mapping[str, Any], running: Sequence[Mapping[str, Any]], environments: Mapping[str, Mapping[str, Any]]) -> bool:
    """確かめの Issue `item`（`environment`）を今流せるか。設定にある環境で、AI のステップを流している同じ環境の確かめ `running` が
    `parallel` より少ないときだけ流せる。"""
    env = item["environment"]
    return env in environments and sum(1 for r in running if r["environment"] == env) < int(environments[env]["parallel"])


def pick_verify_runs(
    pending: Sequence[Mapping[str, Any]],
    running: Sequence[Mapping[str, Any]],
    environments: Mapping[str, Mapping[str, Any]],
    free: int,
) -> list[Mapping[str, Any]]:
    """流せる確かめ `pending`（`issue`・`environment`。並びの順）のうち、空き `free` で今流すもの。

    `running` は AI のステップを流している確かめ（待つステップのものは数えない）。同じ環境は設定の `parallel` を超えない。"""
    out: list[Mapping[str, Any]] = []
    for item in pending:
        if len(out) >= free:
            break
        if fits(item, [*running, *out], environments):
            out.append(item)
    return out


def verify_issue_title(environment: str) -> str:
    """環境 `environment` の確かめの Issue の題。"""
    return f"マージ後の確かめ（環境 {environment}）"


def open_issue(row: Mapping[str, Any]) -> bool:
    """同じ題の確かめの Issue を起票の代わりに使ってよいか（開いているものだけ。#6643）。"""
    return row.get("state") == "open"


def verify_issue_text(environment: str, rows: Sequence[Mapping[str, Any]]) -> str:
    """確かめの Issue の本文: 環境の名前と、確かめる行（元の Issue の番号と行の文）。"""
    lines = "\n".join(f"- #{r['issue']}: {r['text']}" for r in rows)
    return (
        "ndf supervisor が環境ごとにまとめた、マージ後の確かめ（ndf verify が流す）。結果は元の Issue の `## 確かめの結果` に書く。\n\n"
        f"{ENVIRONMENT_HEADING}\n\n{environment}\n\n{ROWS_HEADING}\n\n{lines}\n"
    )


def verify_issue_rows(body: str) -> tuple[str, list[dict[str, Any]]]:
    """確かめの Issue の本文から、環境の名前と確かめる行（`issue`・`text`）。読めなければ環境は空。"""
    environment, listed = section_text(body, ENVIRONMENT_HEADING), section_text(body, ROWS_HEADING)
    lines = [] if listed is None else listed.splitlines()
    rows = [{"issue": int(found[1]), "text": found[2]} for line in lines if (found := _ROW.match(line)) is not None]
    return ("" if environment is None else environment.strip()), rows
