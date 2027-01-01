"""`ndf verify` の確かめを集めて仕分け、環境ごとにまとめ、空いたスロットで流すものを選ぶ（#6386。設計は
docs/ndf/detail/queue-verify.md の「流れ」「仕分け」「上限と待機中の並び」）。

設定を読む `configured` のほかは、計画の値と設定から決まる関数で、Issue・AI・時計に触れない。

- 集める: 条件待ちの Issue（`queue.start_waits` の行）の、チェックの無い `check:` の行。同じ Issue の `after:`・`count:` が揃っていない行は集めない
- 仕分ける: AI が返した仕分けの名前（決まった 6 つ）を、スクリプトが直す。設定に無い環境の「確かめられる」は「手段が足りない」に、
  理由の無い「検証困難」は「確かめられる」に戻す。仕分けは行の文のハッシュ値ごとに使い回し、新しい行と文が変わった行だけを AI に渡す。
  「手段が足りない」の仕分けだけは、その環境の設定の値のハッシュ値を添えて残し、値が変わったら（無かった環境ができたときを含む）仕分け直す（#6619）
- まとめる: 「確かめられる」行を環境ごとに 1 つの確かめの Issue にまとめる
- 起票する: 環境ごとの確かめの Issue（ラベル `ndf: verify`）の本文に、環境の名前と確かめる行（元の Issue の番号と行の文）を書き、`ndf verify` が読む。
  前の回の AI のステップが時間切れになった行にはマーカー（`MARKS`）を付け、`ndf verify` がほかの行と組ませずに流すか（#7188）、
  場面ごとの AI のステップに分けて流す（#7348）。それでも時間切れになった行は集め直さない（`next_form`）
- 集め直しを待つ: 確かめられなかった・通らなかった行を次に集める時刻（`regather_at`）と、レフェリー・棚卸しの材料にする残りの行を確かめる予定（`check_waits`。#7188）
- 手段を待つ: 環境の設定の `needs_env`（届く手段に要る環境変数の名前）が 1 つでも渡っていない環境の行は、仕分けも起票もせずに待たせ、
  渡った後の周で流す（`missing_env`。値は読まず、名前の有無だけを見る。#6665）
- 届くのを待つ: 変更が確かめる環境に届いていない行（`unarrived`。判定は `arrival`）は、仕分けも起票もせずに待たせる（#7245）
- 選ぶ: 確かめの Issue は待機中のキューに入り、ほかの Issue と同じくキューの順に流れる（別枠と下限は持たない。#6624）。
  違う環境は並列に、同じ環境は `parallel` を超えない数まで流す
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Optional

from ndf.contracts import limits
from ndf.core import issue_body, settings, tracker
from ndf.domains.queue import verify_retry
from ndf.domains.queue.shape import VERIFY, WAITS
from ndf.domains.run import remeasure
from ndf.domains.run.start_conditions import AFTER, CHECK, COUNT, ENVIRONMENTS_KEY, section_text

# 確かめを流すかの設定（偽なら確かめのサイクルは何もせず、`check:` の行は人の作業待ちに残る。#6624）
ENABLED_KEY = "verify.enabled"
# 仕分けの名前（AI はこの中から選ぶ）
VERIFIABLE, WORK, LACKING, PEOPLE, DUPLICATE, DIFFICULT = "verifiable", "work", "lacking", "people", "duplicated", "difficult"
SORTS = (VERIFIABLE, WORK, LACKING, PEOPLE, DUPLICATE, DIFFICULT)
# 確かめの Issue の目印のラベル（`ndf run` は流さず、`ndf verify` だけが拾う）と、本文の見出し
VERIFY_LABEL = issue_body.VERIFY_LABEL
ENVIRONMENT_HEADING, ROWS_HEADING = "## 環境", "## 確かめる行"
# 時間切れになった行を次の回で流す形: ほかの行と組ませない（#7188）・場面ごとの AI のステップに分ける・行の文が変わるまで流さない（#7348）
ALONE, SPLIT, STOPPED = "alone", "split", "stopped"
# 確かめる行の番号の後ろに付けるマーカー（形ごと。形の名前は、その行の項目の名前でもある）
MARKS = {ALONE: "（単独のステップ）", SPLIT: "（場面ごとのステップ）"}
# 番号は `#番号` で書き（Redmine の本文ではチケットへのリンクになる）、Redmine のチケットのほかの書き方も読む（#7153）
_ROW = re.compile(rf"^\s*-\s+(?:{tracker.TICKET_MARK_FORMS}|#)(\d+)({'|'.join(MARKS.values())})?:\s+(.*\S)\s*$")
# 次に流す形（`forms`）を持たない前のバージョンの計画で、単独のステップでも時間切れになったと見る、時間切れの回数
LATE_TWICE = 2
# 確かめられなかった・通らなかった行を集め直すまでの秒の方針
RETRY = "verify.retry"
# 環境の設定の、検証用のリポジトリの一覧の項目（#7429）と、リポジトリの名前の形（スキーマの `repo` と同じ）
WRITABLE_REPOS = "writable_repos"
_REPO_NAME = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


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


def writable_repos(environment: Mapping[str, Any], environ: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """環境の設定 `environment` の `writable_repos` から、検証用のリポジトリの名前と、名前を引けず許しにならなかった環境変数の名前（#7429）。
    手で直した設定は入れ子の中まで検査されないので、値の形をここでも見て、形の違う件は許さない。環境変数の値は返さない。"""
    repos, unusable = [], []
    for one in environment[WRITABLE_REPOS] if WRITABLE_REPOS in environment else []:
        if len(one) != 1:
            continue
        ((kind, written),) = one.items()
        name = environ.get(written) if kind == "env" else written
        if name and _REPO_NAME.fullmatch(name):
            repos.append(name)
        elif kind == "env":
            unusable.append(written)
    return list(dict.fromkeys(repos)), unusable


def line_key(row: Mapping[str, Any]) -> str:
    """行（`issue`・`text`）の仕分けを使い回すキー。行の文が変われば変わる。"""
    return hashlib.sha256(f"{row['issue']}\n{' '.join(str(row['text']).split())}".encode()).hexdigest()[:16]


def checkable_rows(waits: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """条件待ちの行 `waits` から、確かめる `check:` の行（`issue`・`text`・`environment`・`what`）。
    同じ Issue の `after:`・`count:` か設計の承認がまだ揃っていなければ、その Issue の行は集めない（承認の後に行う確かめを、先に行わない。#7400）。"""
    out = []
    for wait in waits:
        awaiting = wait["awaiting"]
        if any((c["kind"] in (AFTER, COUNT) or "design" in c) and not c["met"] for c in awaiting):
            continue
        out += [
            {"issue": wait["issue"], "text": c["text"], "environment": c["environment"], "what": c["what"]}
            for c in awaiting
            if c["kind"] == CHECK and not c["met"]
        ]
    return out


def new_verify() -> dict[str, Any]:
    """計画のリポジトリの `verify` の初めの値。`enabled`・`envs` は設定の値（確かめを流すかと環境）、`runs` は確かめの Issue、`sorts` は行のキー →
    直した仕分け、`tried` は行のキー → 確かめられなかった・通らなかった・流し直しの上限に達した時刻、
    `crashed` は行のキー → 流し直しの上限に達した理由（集め直すと消える。#7550）、`late` は行のキー → AI のステップが時間切れになった回数（#7188）、
    `forms` は行のキー → 時間切れの後に次に流す形（#7348）、`missing_env` は環境の名前 → 足りない環境変数の名前（値は持たない）、`unarrived` は行のキー → 変更が届くのを待つ理由（`arrival.Wait`。#7245）、`watch` は切り出した Issue、`watch_at` は検知を読んだ時刻、
    `effects` はこの周に決まった、Vision への提案の効き目の行（`issue`）と 1 行の知らせ（`effect`。#7962）、
    `usage_at` は利用の記録の保存先 → 読んだ位置（まだ読んでいなければ None。#6675）、
    `ai_failures` は仕分けと突き合わせの AI 呼び出しの続けての失敗（`verify_retry.first_failures`。#7491）。"""
    return {
        "enabled": False,
        "envs": {},
        "missing_env": {},
        "unarrived": {},
        "runs": [],
        "sorts": {},
        "tried": {},
        "crashed": {},
        "late": {},
        "forms": {},
        "watch": [],
        "watch_at": None,
        "usage_at": None,
        "effects": [],
        "ai_failures": verify_retry.first_failures(),
    }


def verify_of(entry: Mapping[str, Any]) -> dict[str, Any]:
    """計画のリポジトリの `verify`。前の形の計画の途中の周と、まだ読んでいないリポジトリには項目が無いので、初めの値を補う。"""
    found = entry.get(VERIFY)
    if found is None:
        return new_verify()
    return {k: v for k, v in {**new_verify(), **found}.items() if k != "slots"}  # 前の形の計画の `slots`（#6624 でやめた）は捨てる


def regather_at(tried_at: str) -> datetime:
    """`tried_at` に確かめられなかった・通らなかった行を、次に集めてよい時刻。"""
    return datetime.fromisoformat(tried_at) + timedelta(seconds=limits.seconds(RETRY))


def next_form(got: Mapping[str, Any], key: str) -> Optional[str]:
    """計画の `verify` の値 `got` から、時間切れになった行 `key` を次に流す形。時間切れになっていなければ None。"""
    if key in got["forms"]:
        return str(got["forms"][key])
    late = got["late"][key] if key in got["late"] else 0
    return SPLIT if late >= LATE_TWICE else ALONE if late else None


def check_waits(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """計画のリポジトリ `entry` の条件待ちに残る `check:` の行のうち、確かめる予定のあるもの（`issue`・`text`）。確かめの Issue に入っている行は
    その番号 `filed_in`、集め直しを待つ行は次に集める時刻 `regather_at` を持つ（当たらない方は None）。`timeouts` は AI のステップが
    時間切れになった回数（#7188）、`stopped` は場面ごとに分けても時間切れになり、行の文が変わるまで集め直さないか（#7348）。変更が届くのを待つ行は、待っているものと説明 `arrival` を持つ（#7245）。
    `ndf verify` の流し直しの上限に達して集め直しを待つ行は、その理由 `crashed` を持つ（#7550）。

    確かめを流さない設定の間・手段が足りない行・手段の環境変数が無い環境の行は集め直されないので、入れない。"""
    got = verify_of(entry)
    if not got["enabled"]:
        return []
    taken = {line_key(r): run["issue"] for run in got["runs"] for r in run["rows"]}
    out = []
    for row in checkable_rows(entry[WAITS]):
        key = line_key(row)
        if key not in taken and not _regathers(got, row, key):
            continue
        stopped = next_form(got, key) == STOPPED
        due = key in got["tried"] and key not in taken and not stopped
        found = {
            "issue": row["issue"],
            "text": row["text"],
            "filed_in": taken.get(key),
            "regather_at": regather_at(got["tried"][key]).isoformat() if due else None,
            "timeouts": got["late"][key] if key in got["late"] else 0,
            "stopped": stopped,
        }
        late = got["unarrived"].get(key)
        if late is not None:
            found["arrival"] = late
        if key in got["crashed"]:
            found["crashed"] = got["crashed"][key]
        out.append(found)
    return out


def _regathers(got: Mapping[str, Any], row: Mapping[str, Any], key: str) -> bool:
    """確かめの Issue に入っていない行 `row`（キー `key`）を、計画の `verify` の値 `got` から見て集め直すか。"""
    if key in got["sorts"] and got["sorts"][key]["sort"] != VERIFIABLE:
        return False
    if row["environment"] in got["missing_env"]:
        return False
    return key in got["tried"] or got["unarrived"].get(key) is not None


def awaiting_checks(entry: Mapping[str, Any]) -> set[int]:
    """残る着手の条件が、確かめる予定のある `check:` の行（`check_waits`）だけの Issue。待てば済むので、調べを頼まない。場面ごとに分けても
    時間切れになった行は、もう集め直さないので含めない（#7348）。"""
    placed = {(r["issue"], r["text"]) for r in check_waits(entry) if not r["stopped"]}
    left = {w["issue"]: [(w["issue"], c["text"]) for c in w["awaiting"] if not c["met"]] for w in entry[WAITS]}
    return {number for number, rows in left.items() if rows and placed.issuperset(rows)}


def regather_text(rows: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """Issue 1 件の `check_waits` の行 `rows` から、集め直しを待つ行の数と、次に集める時刻（早い順）と、流し直しの上限に達した理由の文。待つ行が無ければ None。"""
    times = sorted(r["regather_at"] for r in rows if r["regather_at"] is not None)
    if not times:
        return None
    text = (
        f"確かめられなかった・通らなかった check: の {len(times)} 行は、{'・'.join(dict.fromkeys(times))} から次の確かめの Issue へ集め直す"
    )
    return "。".join([text, *dict.fromkeys(r["crashed"] for r in rows if "crashed" in r)])


def unarrived_rows(rows: Sequence[Mapping[str, Any]], unarrived: Mapping[str, Any]) -> list[dict[str, str]]:
    """行 `rows` のうち変更が届くのを待つものの、文と、待っているものと説明（#7245）。"""
    return [{"text": str(r["text"]), **unarrived[key]} for r in rows if (key := line_key(r)) in unarrived]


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
    """確かめの Issue の本文: 環境の名前と、確かめる行（元の Issue の番号と行の文）。時間切れになった行には、流す形のマーカーを付ける。"""
    lines = "\n".join(f"- #{r['issue']}{''.join(mark for form, mark in MARKS.items() if r.get(form))}: {r['text']}" for r in rows)
    return (
        "ndf supervisor が環境ごとにまとめた、マージ後の確かめ（ndf verify が流す）。結果は元の Issue の `## 確かめの結果` に書く。\n\n"
        f"{ENVIRONMENT_HEADING}\n\n{environment}\n\n{ROWS_HEADING}\n\n{lines}\n"
    )


def verify_issue_rows(body: str) -> tuple[str, list[dict[str, Any]]]:
    """確かめの Issue の本文から、環境の名前と確かめる行（`issue`・`text`。マーカーのある行は、その形 `alone`・`split` も）。読めなければ環境は空。"""
    environment, listed = section_text(body, ENVIRONMENT_HEADING), section_text(body, ROWS_HEADING)
    lines = [] if listed is None else listed.splitlines()
    found_rows = [found for line in lines if (found := _ROW.match(line)) is not None]
    rows = [{"issue": int(f[1]), "text": f[3], **{form: True for form, mark in MARKS.items() if mark == f[2]}} for f in found_rows]
    return ("" if environment is None else environment.strip()), rows
