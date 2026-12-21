"""`ndf discover`: 開発中のシステムを MVV に照らして 4 つの観点（設計・不具合・非機能・開発）で調べ、根拠のそろった問題だけを起票する
（課題発見。#6576。設計は docs/ndf/detail/queue-discover.md）。

人は Skill `issue-discovery` から打ち、4 つの観点を全部調べる。`ndf supervisor` は子プロセスで `--plan` を付けて打ち、順に回す観点を 1 つだけ調べる。
工程はここが進め、AI を呼ぶのは次の 2 か所だけにする。AI は Issue を書かず、起票・ラベル・本文はここが書く。

| # | すること | 担う所 |
| --- | --- | --- |
| 1 | 観点ごとに、前回からの差分の最も大きい場所（詳細設計書の `covers:` による機能のユニット。どこにも受け持たれないファイルは根の直下のディレクトリ）を選ぶ。「設計」のほかは文書でないファイルの差分で比べる | スクリプト |
| 2 | 観点ごとに、Skill の基準で問題を調べさせ、候補を決まった形で返させる | AI（観点ごとに 1 回。Tool は `Read,Grep,Glob`） |
| 3 | 根拠・MVV の項目・見込みのそろわない候補と、開いた Issue とキーが同じ候補を落とす | スクリプト |
| 4 | 残った候補の根拠を、調べた会話と別の会話で確かめさせる（言い換えの重複・「やらない」の再検討条件・セキュリティの弱点） | AI（1 回） |
| 5 | 上限まで起票する。初期開発でないフェーズでは本文に `## 着手の条件` を付ける。公開リポジトリのセキュリティの弱点は Issue にせず、GitHub のセキュリティアドバイザリーの下書きにする（作れなければ状態の保存先に残す） | スクリプト |

落とした候補は題と理由（`REASONS` の決まった語）を結果の `dropped` に残す。起票の数・秒・費用の上限（`queue.discover`）に当たったら、
その先の候補を「上限を超えた」で落として終える。「開発」の観点には CI の時間と失敗・`ndf run` の止まりの記録・前の週より悪くなった
MVV の数値（改善の候補を掘る材料。#6304 をまとめた）を、「非機能」の観点には設定の計測のコマンド（`materials.code_measures`）の出力を、
スクリプトが集めて材料として渡す（#6602）。回の記録（前回の時刻・起票の無かった回の続いた数・観点と場所ごとに調べたコミット・悪くなった数値を
渡した週）は `ndf run` の記録の保存先の `RECORD` に残し、`ndf supervisor` が次に呼ぶ時期を決めるのに読む。
起票した改善の Issue には、リリースから決まった日数の後に同じ数値で測り直す `check:` の行（`run.remeasure`）を受け入れ条件に付ける。不具合の直しには
付けず、測り直す数値の無い改善は起票しない（#6713）。測り直しの環境は設定（`verify.environments`）にある名前だけを使い、AI が設定に無い名前を
返した改善には、`check:` の行の代わりにマージの前に作業場所で前後を測る条件を付ける（#6800）。
回の結果には、ラベル `ndf: discovered` の Issue の観点ごとの数と割合（`COUNTS`）を添え、`ndf supervisor` が人への知らせに 1 行で出す。
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from collections import Counter
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf import cli, contracts
from ndf.adapters import github, github_actions, run_log
from ndf.adapters.git import Git, GitError
from ndf.adapters.git_untracked import indexed_files, tracked_files
from ndf.contracts import limits, result
from ndf.core import issue_sections, places, settings
from ndf.core.converge.participants import READ_TOOLS
from ndf.domains.backlog import issues_gh
from ndf.domains.queue import ci_jobs, judge_materials, release_run
from ndf.domains.records import doc_parts
from ndf.domains.run import (
    destination, discovered, docs, flow, outcome, remeasure, report, reverts, skill_files, start_conditions as conditions_of, step_settings, trackers,
)  # fmt: skip
from ndf.domains.run.ai import Failed, Launch, call_ai
from ndf.domains.run.spend import Spend

TOOL = cli.tool_of(__name__)
# 計画が子プロセスで起動するときの引数（順に回す観点を 1 つだけ調べる）
PLAN = "--plan"
# 観点 → 名前（Skill の `references/<観点>.md` が観点ごとの基準を持つ。`ndf run --report` と同じ表）
ASPECTS = discovered.ASPECTS
# 文書でないファイル（コード・設定）の差分だけで場所を比べる観点（文書を調べる「設計」のほか）と、文書と数えるファイルの拡張子。
# 初回は場所の全部が差分になり、文書の多い場所へ偏るため（#6602）。文書の一式の保存先（`docs/`）の中も文書と数える
CODE_ASPECTS = frozenset(ASPECTS) - {"design"}
DOC_SUFFIXES = (".md", ".markdown", ".rst", ".adoc", ".txt", ".csv", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".mmd")
# 材料を渡す観点（「開発」に CI の時間と失敗・`ndf run` の止まりの記録、「非機能」に設定の計測のコマンドの出力。#6602）と、
# 計測のコマンドの出力を渡す末尾の文字数・材料に並べる止まった Issue の数
MATERIAL_ASPECTS = CODE_ASPECTS - {"bug"}
MEASURE_CHARS, STOPPED_SHOWN = 4000, 20
# 「開発」の材料の、CI のジョブ 1 つの行（`ci_jobs.slow_jobs` の行で埋める）
CI_LINE = (
    "- CI {workflow} / {job}: 直近 {runs} 回の所要の中央値 {median:g} 秒（上限 {limit} 分）・失敗 {failures} 回・時間切れ {timeouts} 回"
)
# 「開発」の材料の、前の週より悪くなった MVV の数値の行と、悪くなった数値を渡した週の回の記録の項目（同じ週を 2 度渡さない。#6304 をまとめた）
DRIFT_LINE = "- 前の週より悪くなった MVV の数値（{week}。前の週 {compared_with} と比べて）: {shown}"
DUG = "dug_week"
# 結果の、起票した Issue の観点ごとの数と割合の項目
COUNTS = "discovered_counts"
# 根の直下のファイルの場所
ROOT_PLACE = "."
SKILL = "issue-discovery"
LOOK_PROMPT, LOOK_SCHEMA = "workflow/discover/look.md", "workflow/discover/look.schema.json"
CHECK_PROMPT, CHECK_SCHEMA = "workflow/discover/check.md", "workflow/discover/check.schema.json"
# 1 回の起票の数・秒・費用の上限
LIMIT = "queue.discover"
# 改善の Issue の数値を測り直す、リリースからの日数（#6713）
REMEASURE = "queue.discover-remeasure"
# 調べる AI と確かめる AI に許す Tool（コマンドを打たせず、本番や外へ繋ぐ経路を作らない）
TOOLS = READ_TOOLS
# 回の記録・起動したプロセスの記録・標準出力・標準エラー・非公開で残したセキュリティの弱点（`ndf run` の記録の保存先の中）
RECORD, STARTED, OUT, ERR, PRIVATE = "discover.json", "discover-run.json", "discover-run.out", "discover-run.err", "discover-private.json"
# 起票した Issue のラベルと、本文の末尾に残すキーの目印
LABEL = discovered.LABEL
MARK = "<!-- ndf-discover key={key} -->"
_MARK = re.compile(r"<!-- ndf-discover key=(\S+) -->")
# 起票する Issue の題の頭
TITLE = "課題発見: "
# 落とす理由の決まった語（`--status` の内訳はこの語で数える）
NO_EVIDENCE, NO_MVV, NO_OUTLOOK, NO_METRIC = "根拠が無い", "MVV の項目が無い", "見込みが無い", "測り直す数値が無い"
REFUTED, DUPLICATE, OVER_LIMIT, NOT_FILED = "確かめで成り立たない", "重複", "上限を超えた", "起票できない"
REASONS = (NO_EVIDENCE, NO_MVV, NO_OUTLOOK, NO_METRIC, REFUTED, DUPLICATE, OVER_LIMIT, NOT_FILED)
# 確かめる AI の判定
HOLDS, REFUTES, SAME, RECONSIDER = "holds", "refuted", "same", "reconsider"
# 「やらない」で閉じた Issue と、開いた Issue（キーを照らす相手の状態）
OPEN, NOT_PLANNED = "open", "not_planned"
# 開発方法論の軸（U 利用者・I 影響・A 説明責任・S 仕様の変化。#6304 と同じ）
AXES = ("U", "I", "A", "S")
# 結果の metrics のキー（サブコマンドの名前と同じ）
KEY = TOOL
# `ndf supervisor` が課題発見を呼ぶかのフィーチャートグルの名前と、そこへ移す前のキー（`queue` の中の名前。#6712）
FEATURE, MOVED = "issue_discovery", "discover_enabled"
# `ndf supervisor` が呼ぶ時期の設定のキー（`discover`）と、書いていないときの値を持つ上限の設定
BELOW, INTERVAL, MIN_SECONDS = "queue.discover_below", "queue.discover_interval_seconds", "queue.discover_min_seconds"
TIMING = "queue.discover-interval"
_VALUE = re.compile(r"^\s*(\d+)\.\s+\*\*", re.MULTILINE)
_FILE_LINE = re.compile(r"^(?P<path>[^:\s]+):(?P<line>\d+)")


class Outside(Protocol):
    """`ndf discover` の外の口。テストは差し替える。"""

    def places(self) -> list[str]: ...

    def head(self) -> str: ...

    def changed(self, place: str, since: Optional[str]) -> list[str]: ...

    def has_line(self, path: str, line: int) -> bool: ...

    def mvv_items(self) -> Optional[set[str]]: ...

    def environments(self) -> list[str]: ...

    def materials(self, aspect: str, seconds: float) -> str: ...

    def weeks(self) -> list[dict[str, Any]]: ...

    def counts(self) -> list[dict[str, Any]]: ...

    def look(
        self, aspect: str, place: str, changed: Sequence[str], materials: str, seconds: float
    ) -> tuple[list[dict[str, Any]], Spend]: ...

    def check(
        self, candidates: Sequence[Mapping[str, Any]], known: Sequence[Mapping[str, Any]], seconds: float
    ) -> tuple[list[dict[str, Any]], Spend]: ...

    def marked(self) -> list[dict[str, Any]]: ...

    def public(self) -> bool: ...

    def rules(self) -> tuple[Optional[str], list[dict[str, Any]]]: ...

    def file(self, title: str, body: str, conditions: Sequence[str]) -> int: ...

    def keep_private(self, candidate: Mapping[str, Any]) -> None: ...


@dataclass
class Budget:
    """1 回の上限（起票の数・秒・費用）と、使った量。`clock` は秒を測る口。"""

    count: int
    seconds: float
    usd: float
    clock: Callable[[], float] = time.monotonic
    spent: Spend = field(default_factory=Spend)
    began: float = 0.0

    def __post_init__(self) -> None:
        self.began = self.clock()

    def left(self) -> float:
        """残りの秒。"""
        return self.seconds - (self.clock() - self.began)

    def over(self) -> Optional[str]:
        """秒か費用の上限に当たっていれば、その理由（観点を打ち切るかの判定）。"""
        if self.left() <= 0:
            return f"秒の上限 {self.seconds:g} 秒"
        return self.over_usd()

    def over_usd(self) -> Optional[str]:
        """費用の上限に当たっていれば、その理由（集めた候補を確かめるかの判定。秒の上限は観点の打ち切りだけに使う）。"""
        if self.spent.fields()["usd"] >= self.usd:
            return f"費用の上限 {self.usd:g} USD"
        return None

    def check_seconds(self) -> float:
        """確かめる AI に渡す秒。秒の上限を越えていても、観点 1 つ分（上限の秒 ÷ 観点の数）は残す。"""
        return max(self.left(), self.seconds / len(ASPECTS))


@dataclass(frozen=True)
class Timing:
    """`ndf supervisor` が課題発見を呼ぶ時期の設定。"""

    enabled: bool
    below: int
    interval: float
    min_seconds: float


def _refuse_moved_key(got: settings.Settings) -> None:
    """フィーチャートグルへ移す前のキーが残っていれば `SettingsError`。黙って無視すると、止めたはずの課題発見が動いて費用が掛かる。"""
    old = replace(settings.definition(BELOW), key=f"queue.{MOVED}", pointer=("queue", MOVED))
    left = got.written(old)
    if left:
        new = f"{settings.FEATURES}.{FEATURE}"
        raise settings.SettingsError(
            f"{'・'.join(str(w.path) for w in left)} に、{new} へ移した {old.key} が残る。その行を消し、止めるなら {new} に false を書く"
        )


def timing_of(main: str, environ: Mapping[str, str]) -> Timing:
    """リポジトリ `main` から見た呼ぶ時期の設定（書いていなければ上限の設定 `queue.discover-interval` の値）。
    移す前のキーが残っていれば `SettingsError`。"""
    got = settings.Settings(Path(main), Path(main), environ)
    _refuse_moved_key(got)

    def read(key: str, field: str) -> float:
        found = got.resolve(key)
        return limits.value(TIMING, field) if found.scope == settings.DEFAULT else float(found.value)

    return Timing(got.feature(FEATURE), int(read(BELOW, "count")), read(INTERVAL, "interval"), read(MIN_SECONDS, "seconds"))


def discover_budget(clock: Callable[[], float] = time.monotonic) -> Budget:
    """上限の設定（`queue.discover`）の 1 回の上限。"""
    return Budget(int(limits.value(LIMIT, "count")), limits.seconds(LIMIT), limits.value(LIMIT, "usd"), clock)


# --- 回の記録 ---


def read_discover_record(folder: Path) -> dict[str, Any]:
    """回の記録。前回の時刻 `at`（無ければ None）・起票の無かった回の続いた数 `empty`・次に回す観点の番号 `turn`・観点と場所ごとに調べたコミット `places`・
    悪くなった数値を「開発」の材料に渡した週 `DUG`（無ければ None）。"""
    path = folder / RECORD
    got = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {"at": None, "empty": 0, "turn": 0, "places": {}, DUG: None, **got}


def _save_discover_record(folder: Path, record: Mapping[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / RECORD).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")


def plan_aspect(record: Mapping[str, Any]) -> str:
    """計画から呼ばれたときに調べる観点（順に回す）。"""
    names = list(ASPECTS)
    return names[int(record["turn"]) % len(names)]


def feature_places(tracked: Sequence[str], units: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    """場所 → git が持つファイル。`units` は詳細設計書の名前 → `covers:` が受け持つファイル（機能のユニット）。どのユニットにも入らないファイルは
    根の直下のディレクトリを場所にし、根のファイルは根 `.` にする（`covers:` の無いリポジトリでは根の直下のディレクトリだけになる）。"""
    out = {name: sorted(files) for name, files in units.items() if files}
    owned = {p for files in units.values() for p in files}
    for path in tracked:
        if path not in owned:
            out.setdefault(path.split("/", 1)[0] if "/" in path else ROOT_PLACE, []).append(path)
    return out


def compared_files(aspect: str, paths: Sequence[str]) -> list[str]:
    """観点 `aspect` で場所を比べるのに数えるファイル。「設計」のほかは文書（`DOC_SUFFIXES` と `docs/` の中）を数えない。"""
    if aspect not in CODE_ASPECTS:
        return list(paths)
    return [p for p in paths if not p.lower().endswith(DOC_SUFFIXES) and not p.startswith(f"{doc_parts.ROOT}/")]


def choose_place(outside: Outside, record: Mapping[str, Any], aspect: str) -> Optional[tuple[str, list[str]]]:
    """観点 `aspect` で、前回に調べたコミットからの差分の最も大きい場所と、差分が触れたファイル（観点で数えるもの）。
    差分の無い場所は飛ばし、どこにも無ければ None。"""
    best: Optional[tuple[str, list[str]]] = None
    for place in outside.places():
        seen = record["places"].get(f"{aspect}:{place}")
        changed = compared_files(aspect, outside.changed(place, None if seen is None else seen["commit"]))
        if changed and (best is None or len(changed) > len(best[1])):
            best = (place, changed)
    return best


# --- 候補を落とす ---


def key_of(candidate: Mapping[str, Any]) -> str:
    """重複を見分けるキー: 観点・変える見込みの所・AI が返したキーを正規化して作り直す。"""
    paths = ",".join(sorted({p.strip().strip("/") for p in candidate["paths"] if p.strip()}))
    name = re.sub(r"[^0-9a-z_.\-/]+", "-", str(candidate["key"]).strip().lower()).strip("-")
    return f"{candidate['aspect']}|{paths}|{name}".replace(" ", "")


def lacking_reason(candidate: Mapping[str, Any], outside: Outside, mvv: Optional[set[str]]) -> Optional[str]:
    """候補に足りないものの、決まった語の理由（とその中身）。そろっていれば None。"""
    reason = _evidence_lack(candidate["grounds"], outside)
    if reason is not None:
        return reason
    if _mvv_lacks(candidate["mvv"], mvv):
        return NO_MVV
    if _outlook_blank(candidate):
        return NO_OUTLOOK
    return NO_METRIC if _improves(candidate) and _remeasure_row(candidate) is None else None


def _improves(candidate: Mapping[str, Any]) -> bool:
    """改善の候補か（不具合の直しでないか）。「不具合」の観点の候補は、AI の回答によらず不具合の直しとする。"""
    return bool(candidate["improvement"]) and candidate["aspect"] != "bug"


def _remeasure_row(candidate: Mapping[str, Any]) -> Optional[str]:
    """改善の候補の、リリースの後に同じ数値で測り直す `check:` の行。環境が空なら、マージの前に前後を測る条件。数値か値が無ければ None。"""
    asked = candidate["remeasure"]
    if asked is not None and not str(asked["environment"]).strip():
        return remeasure.before_merge_text(asked)
    return remeasure.row_text(asked, int(limits.value(REMEASURE, "count")))


def known_environment(candidate: dict[str, Any], names: Sequence[str]) -> dict[str, Any]:
    """候補の測り直しの環境が設定 `names` に無ければ、空にしたもの（AI が作った名前を `check:` の行に書かない。#6800）。"""
    asked = candidate["remeasure"]
    if asked is None or str(asked["environment"]).strip() in names:
        return candidate
    return {**candidate, "remeasure": {**asked, "environment": ""}}


def _evidence_lack(grounds: Sequence[Mapping[str, Any]], outside: Outside) -> Optional[str]:
    """根拠が空か、`file_line` の根拠の行が無いときの理由。そろっていれば None。"""
    evidence = [e for e in grounds if e["text"].strip()]
    if not evidence:
        return NO_EVIDENCE
    lines = (e["text"].strip() for e in evidence if e["kind"] == "file_line")
    missing = next((text for text in lines if not _line_exists(text, outside)), None)
    return None if missing is None else f"{NO_EVIDENCE}（{missing} が無い）"


def _mvv_lacks(rows: Sequence[Mapping[str, Any]], mvv: Optional[set[str]]) -> bool:
    """MVV の項目が無いか、MVV の本文に無い項目を挙げたか（`mvv` が None なら本文と照らさない）。"""
    items = [m["item"].strip() for m in rows if m["item"].strip() and m["how"].strip()]
    return not items or (mvv is not None and not set(items) <= mvv)


def _line_exists(text: str, outside: Outside) -> bool:
    """根拠の `パス:行` の行が、外のファイルにあるか。形が合わなければ偽。"""
    found = _FILE_LINE.match(text)
    return found is not None and outside.has_line(found["path"], int(found["line"]))


def _outlook_blank(candidate: Mapping[str, Any]) -> bool:
    """題・本文・見込み・軸のどれかか、変える見込みの所が空か。"""
    fields = [candidate[k] for k in ("title", "body", "outlook")] + [candidate["axes"][a] for a in AXES]
    return any(not str(v).strip() for v in fields) or not any(p.strip() for p in candidate["paths"])


def mvv_items(text: str) -> set[str]:
    """MVV の本文から、候補が挙げてよい項目（`Mission`・`Vision`・`Value <番号>`）。"""
    return {"Mission", "Vision", *(f"Value {n}" for n in _VALUE.findall(text))}


def marked_rows(rows: Sequence[Mapping[str, Any]], state: str) -> list[dict[str, Any]]:
    """状態 `state`（開いた Issue か「やらない」で閉じた Issue）の Issue の行（REST の形）のうち、課題発見のキーの目印を持つもの。
    完了で閉じた Issue は再発を起票するので照らさない（呼び手が渡さない）。"""
    out = []
    for row in rows:
        found = _MARK.search(row["body"]) if row["body"] else None
        if found is not None:
            out.append({"number": int(row["number"]), "title": row["title"], "key": found[1], "state": state})
    return out


# --- 材料（#6602） ---


def ci_text(rows: Sequence[Mapping[str, Any]]) -> str:
    """CI のジョブの行（`ci_jobs.job_rows`）を、ジョブごとの直近の所要の中央値・上限・失敗と時間切れの回数の行にする（「開発」の材料）。
    `ci_jobs.slow_jobs` の割合を 0 にして、上限に近いかによらず全部のジョブを数える。"""
    jobs = ci_jobs.slow_jobs(rows, 0.0)
    if not jobs:
        return "- CI の実行の記録が無い"
    return "\n".join(CI_LINE.format(**j) for j in jobs)


def stops_text(items: Sequence[Mapping[str, Any]]) -> str:
    """`ndf run` の記録の集計の行（`report.rows`）から、止まった Issue の数・費用・止まりの時間の合計と、新しい番号の止まった Issue（「開発」の材料）。"""
    sums = report.time_and_stop_sums(items)
    stopped = [i for i in items if i["result"] in (flow.STOPPED, flow.USER_STOP)]
    names = "・".join(f"{i['name']}（{i['result']}）" for i in stopped[-STOPPED_SHOWN:]) or "無い"
    return (
        f"- ndf run の記録 {len(items)} 件のうち止まった実行 {sums['stopped']} 件（費用 {sums['stopped_usd']:g} USD）・"
        f"止まりの時間の合計 {sums['breakdown_seconds'][report.STOP]} 秒\n- 止まった Issue（新しい {STOPPED_SHOWN} 件まで）: {names}"
    )


def worse_week(weeks: Sequence[Mapping[str, Any]], current: str) -> Optional[dict[str, Any]]:
    """週ごとの比べ（`report.per_week`）のうち、終わった最後の週（`current` の週より前）で前の週より悪くなった数値（着手からマージまでの中央値・
    PR を出してからマージまでの中央値・費用の中央値・手戻り率・取り消した PR の割合。どれも大きいほど悪い）。比べる週が無いか、悪くなった数値が無ければ None。"""
    done = [w for w in weeks if w["week"] < current]
    if not done or "change" not in done[-1]:
        return None
    last = done[-1]
    worse = [{"metric": k, "value": last[k], "change": change} for k, change in last["change"].items() if change is not None and change > 0]
    if not worse:
        return None
    return {"week": last["week"], "compared_with": last["compared_with"], "drifted": worse}


def drift_of(weeks: Sequence[Mapping[str, Any]], current: str, record: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """「開発」の材料に渡す、まだ渡していない週の悪くなった数値。渡した週（回の記録の `DUG`）なら None。"""
    found = worse_week(weeks, current)
    return None if found is None or record[DUG] == found["week"] else found


def worse_text(found: Optional[Mapping[str, Any]]) -> str:
    """悪くなった数値（`drift_of`）の材料の行。無ければそう書く。"""
    if found is None:
        return "- 前の週より悪くなった MVV の数値は無い（前に渡した週は渡さない）"
    shown = "・".join(f"{report.WEEKLY_NAMES[d['metric']]} = {d['value']:g}（{d['change']:+g}）" for d in found["drifted"])
    return DRIFT_LINE.format(week=found["week"], compared_with=found["compared_with"], shown=shown)


def code_measures(project: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`.ndf/project.json` の中身の、設定の計測のコマンド（`materials.code_measures`）。書いていない（`unknown` を含む）なら空。"""
    got = project.get("materials")
    return list(got["code_measures"]) if isinstance(got, dict) and "code_measures" in got else []


def measures_text(results: Sequence[Mapping[str, Any]]) -> str:
    """計測のコマンドの結果（`name`・`code`・`output`）を、秘密を伏せて末尾 `MEASURE_CHARS` 文字に詰めた材料の文にする（「非機能」の材料）。"""
    if not results:
        return "- 設定の計測のコマンド（materials.code_measures）が無い"
    parts = []
    for got in results:
        output = run_log.redact_output(str(got["output"]))[-MEASURE_CHARS:]
        parts.append(f"- 計測 {got['name']}（終了コード {got['code']}）:\n```\n{output}\n```")
    return "\n".join(parts)


# --- 着手の条件（#6602） ---


def owners(paths: Sequence[str], accountability: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """変える見込みの所 `paths` が当たる、設定の説明責任のある所（オーナーの部門・統制の名前・当たったパス）。"""
    hits = []
    for item in accountability:
        touched = sorted({p for p in paths for pattern in item["paths"] if fnmatch.fnmatch(p, pattern)})
        if touched:
            hits.append({"owner": item["owner"], "control": item["control"], "paths": touched})
    return hits


def accountability_of(rules: Mapping[str, Any]) -> list[dict[str, Any]]:
    """判断の材料の決まり（`judge_materials.repo_rules`）の説明責任のある所。前のバージョンの決まりには無い。"""
    return list(rules["accountability"]) if "accountability" in rules else []


def start_conditions(phase: Optional[str], hits: Sequence[Mapping[str, Any]]) -> list[str]:
    """起票に付ける `## 着手の条件`。初期開発では付けない（空）。ほかのフェーズでは開発者が選ぶ条件を付け、説明責任のある所 `hits` に
    触れる候補には、そのオーナーの部門が決めたことの条件も足す（フェーズが無い・読めないリポジトリは運用中と同じに扱う）。"""
    if not destination.guarded(phase):
        return []
    return [
        "human: 作るなら開発者が選ぶ（選ぶなら行頭にチェックを付ける）",
        *(f"human: {h['owner']} がこの本文の材料を読み、作ると決めた（統制: {h['control']}。決めた人がチェックを付ける）" for h in hits),
    ]


# --- 公開リポジトリの弱点（#6602） ---


def advisory_payload(candidate: Mapping[str, Any]) -> dict[str, Any]:
    """GitHub のセキュリティアドバイザリーの下書きを作る要求の本文（管理者と協力者だけが読める）。本文は起票と同じ形にする。"""
    return {"summary": f"{TITLE}{candidate['title'].strip()}"[:1024], "description": candidate["text"], "vulnerabilities": None}


# --- 起票の本文 ---


def _with_remeasure(candidate: Mapping[str, Any]) -> str:
    """AI の本文に、改善の候補なら測り直しの行を受け入れ条件として足したもの。受け入れ条件の無い本文には、直ることの条件も足す
    （測り直しだけでは、何も直さずに確かめ待ちへ進めてしまう）。不具合の直しでは AI の本文のまま。"""
    body = str(candidate["body"]).strip()
    row = _remeasure_row(candidate) if _improves(candidate) else None
    if row is None:
        return body
    kept = conditions_of.section_text(body, issue_sections.HEADING) or f"- [ ] 直っている: {candidate['title'].strip()}"
    return conditions_of.put_section(
        body,
        f"{issue_sections.HEADING}\n\n{kept}\n- [ ] {row}\n",
        issue_sections.HEADING,
    ).strip()


def discovered_text(candidate: Mapping[str, Any], verdict: Mapping[str, Any]) -> str:
    """起票する Issue の本文: AI の本文（改善には測り直しの行を足す）・根拠・MVV・見込み・軸・変える見込みの所と、キーの目印。"""
    evidence = "\n".join(f"  - {e['kind']}: {e['text'].strip()}" for e in candidate["grounds"] if e["text"].strip())
    mvv = "\n".join(f"  - {m['item'].strip()}: {m['how'].strip()}" for m in candidate["mvv"] if m["item"].strip())
    axes = candidate["axes"]
    again = (
        f"- 「やらない」で閉じた #{verdict['issue']} の再検討条件に当たるとして起票し直した: {verdict['reason'].strip()}\n"
        if verdict["verdict"] == RECONSIDER
        else ""
    )
    return (
        f"{_with_remeasure(candidate)}\n\n"
        f"{discovered.HEADING.format(name=ASPECTS[candidate['aspect']])}\n\n"
        f"- 根拠:\n{evidence}\n"
        f"- 効く MVV の項目:\n{mvv}\n"
        f"- 見込み: {candidate['outlook'].strip()}\n"
        f"- 開発方法論の軸: U {axes['U']} / I {axes['I']} / A {axes['A']} / S {axes['S']}\n"
        f"- 変える見込みの所: {', '.join(p.strip() for p in candidate['paths'] if p.strip())}\n"
        f"- 確かめ: {verdict['reason'].strip()}\n"
        f"{again}\n"
        f"{MARK.format(key=candidate['key'])}\n"
    )


# --- 1 回 ---


@dataclass
class Turn:
    """1 回の途中の値。"""

    budget: Budget
    dropped: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    looked: list[dict[str, Any]] = field(default_factory=list)
    checked: int = 0  # 確かめる AI が判定した候補の数
    held: int = 0  # そのうち成り立った（落とさなかった）数
    filed: list[int] = field(default_factory=list)  # 起票した番号
    private: int = 0  # 非公開で残した数
    dug: Optional[str] = None  # 悪くなった数値を「開発」の材料に渡した週
    counts: Optional[list[dict[str, Any]]] = None  # 起票した Issue の観点ごとの数と割合（読めなければ None）

    def drop(self, candidate: Mapping[str, Any], reason: str) -> None:
        self.dropped.append({"aspect": candidate["aspect"], "title": candidate["title"], "reason": reason})


def discover(folder: Path, outside: Outside, aspects: Sequence[str], place: Optional[str], by: str, budget: Budget) -> dict[str, Any]:
    """`aspects` の観点で 1 回調べて起票し、結果 JSON を返す。`place` は人が絞った場所（無ければ観点ごとに差分の最も大きい場所）、
    `by` は呼び手（`human` か `plan`）。回の記録を更新する（人の呼び出しでも前回の時刻は進む）。
    GitHub の目印は調べる AI を呼ぶ前に読み、読めなければ AI を呼ばずに、起票の無かった回として記録を進める（観点の順は進めない）。"""
    record = read_discover_record(folder)
    turn = Turn(budget)
    unread = _unread_marks(outside)
    if unread is not None:
        turn.errors.append(unread)
        return _end_turn(folder, record, turn, by, advance=False)
    candidates = _look_all(outside, record, aspects, place, turn)
    kept = _screen(outside, candidates, turn)
    passed = _verify_candidates(outside, kept, turn)
    turn.filed, turn.private = _file(outside, passed, turn)
    turn.counts = _read_discovered(outside, turn)
    return _end_turn(folder, record, turn, by, advance=by == "plan")


def _unread_marks(outside: Outside) -> Optional[str]:
    """開いた Issue と「やらない」で閉じた Issue の目印を読む（費用が掛からないので AI より先に）。読めなければその理由。"""
    try:
        outside.marked()
    except (github.GitHubError, GitError, OSError) as exc:  # 外部コマンド: 読めない回は AI を呼ばずに errors へ残して終える
        return f"GitHub の Issue を読めないので調べない（{type(exc).__name__}: {exc}）"
    return None


def _read_discovered(outside: Outside, turn: Turn) -> Optional[list[dict[str, Any]]]:
    """ラベル `ndf: discovered` の Issue の観点ごとの数と割合（`discovered.discovered_counts`）。読めなければ理由を `errors` に残して None。"""
    try:
        return outside.counts()
    except (github.GitHubError, GitError, OSError) as exc:  # 外部コマンド: 数を読めなくても、起票した回の結果は出す
        turn.errors.append(f"起票した Issue の観点ごとの数を読めない（{type(exc).__name__}: {exc}）")
        return None


def _end_turn(folder: Path, record: dict[str, Any], turn: Turn, by: str, *, advance: bool) -> dict[str, Any]:
    """回の記録を更新して保存し、結果 JSON を返す。`advance` なら計画の観点の順を進める。"""
    budget, filed, private = turn.budget, turn.filed, turn.private
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    record.update(at=now, by=by, empty=0 if filed or private else int(record["empty"]) + 1)
    if advance:
        record["turn"] = int(record["turn"]) + 1
    if turn.dug is not None:
        record[DUG] = turn.dug
    for row in turn.looked:
        record["places"][f"{row['aspect']}:{row['place']}"] = {"commit": row["commit"], "at": now}
    _save_discover_record(folder, record)
    metrics = {
        KEY: {
            "by": by,
            "looked": [{k: r[k] for k in ("aspect", "place")} for r in turn.looked],
            "filed": filed,
            "dropped": turn.dropped,
            "private": private,
            "checked": turn.checked,
            "held": turn.held,
            "errors": turn.errors,
            "empty": record["empty"],
            "seconds": round(budget.clock() - budget.began, 1),
            **budget.spent.fields(),
            COUNTS: turn.counts,
        }
    }
    return result.result(TOOL, result.OK, summary_text(metrics[KEY]), metrics=metrics)


def summary_text(got: Mapping[str, Any]) -> str:
    """回の 1 行: 調べた観点と場所・起票した番号・落とした数と理由ごとの内訳・非公開で残した数・確かめで成り立った割合・秒・費用。"""
    looked = "・".join(f"{ASPECTS[r['aspect']]} × {r['place']}" for r in got["looked"]) or "調べる所が無い"
    words = [next((w for w in REASONS if row["reason"].startswith(w)), row["reason"]) for row in got["dropped"]]
    shown = "・".join(f"{w} {n}" for w, n in Counter(words).items())
    filed = "・".join(f"#{n}" for n in got["filed"]) or "なし"
    said = f"課題発見: {looked} を調べ、起票 {len(got['filed'])}（{filed}）・落とした {len(got['dropped'])}" + (
        f"（{shown}）" if shown else ""
    )
    if got["private"]:
        said += f"・非公開で残した {got['private']}"
    if got["checked"]:
        said += f"・確かめで成り立った {got['held']}/{got['checked']}（{got['held'] / got['checked']:.0%}）"
    said += f"・{got['seconds']:g} 秒・{got['usd']:.2f} USD"
    return said + (f"。止まった所: {' / '.join(got['errors'])}" if got["errors"] else "")


def _look_all(
    outside: Outside, record: Mapping[str, Any], aspects: Sequence[str], place: Optional[str], turn: Turn
) -> list[dict[str, Any]]:
    """観点ごとに場所を選び、調べる AI を呼んで候補を集める。上限に当たったら、その先の観点は調べない。"""
    head = outside.head()
    out: list[dict[str, Any]] = []
    for aspect in aspects:
        chosen = choose_place(outside, record, aspect) if place is None else (place, outside.changed(place, None))
        if chosen is None:
            continue
        over = turn.budget.over()
        if over is not None:
            turn.errors.append(f"{ASPECTS[aspect]} を調べない（{OVER_LIMIT}: {over}）")
            continue
        materials = outside.materials(aspect, turn.budget.seconds / len(ASPECTS)) if aspect in MATERIAL_ASPECTS else ""
        drift = (
            drift_of(outside.weeks(), report.week_of(datetime.now(timezone.utc).isoformat()), record) if aspect == "development" else None
        )
        if aspect == "development":
            materials = f"{materials}\n{worse_text(drift)}"
        try:
            got, spent = outside.look(aspect, chosen[0], chosen[1], materials, turn.budget.left())
        except Failed as exc:
            turn.budget.spent += exc.spent
            turn.errors.append(f"{ASPECTS[aspect]} × {chosen[0]} を調べられない: {exc.reason}")
            continue
        turn.budget.spent += spent
        turn.looked.append({"aspect": aspect, "place": chosen[0], "commit": head})
        if drift is not None:
            turn.dug = drift["week"]
        out += [{**c, "aspect": aspect} for c in got]
    return out


def _screen(outside: Outside, candidates: Sequence[dict[str, Any]], turn: Turn) -> list[dict[str, Any]]:
    """根拠・MVV・見込みのそろわない候補と、開いた Issue とキーが同じ候補を落とす。「やらない」で閉じた Issue とキーが同じ候補は、
    確かめる AI が再検討条件に当たると判定したときだけ起票するので、その番号を添えて残す。"""
    mvv = outside.mvv_items()
    marked = outside.marked()
    names = outside.environments()
    kept = []
    for found in candidates:
        candidate = known_environment(found, names)
        reason = lacking_reason(candidate, outside, mvv)
        if reason is not None:
            turn.drop(candidate, reason)
            continue
        key = key_of(candidate)
        same = [m for m in marked if m["key"] == key]
        opened = [m for m in same if m["state"] == OPEN]
        if opened:
            turn.drop(candidate, f"{DUPLICATE}（#{opened[0]['number']}）")
            continue
        kept.append({**candidate, "key": key, "closed_same": same[0]["number"] if same else None})
    return kept


def _verify_candidates(outside: Outside, kept: Sequence[dict[str, Any]], turn: Turn) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """残った候補を確かめる AI に渡し、成り立つもの（候補と判定）だけを返す。"""
    if not kept:
        return []
    over = turn.budget.over_usd()
    if over is not None:
        for candidate in kept:
            turn.drop(candidate, f"{OVER_LIMIT}（{over}。確かめていない）")
        return []
    known = [{k: m[k] for k in ("number", "title", "state")} for m in outside.marked()]
    shown = [
        {"index": i, **{k: c[k] for k in ("aspect", "title", "body", "grounds", "mvv", "paths", "closed_same")}} for i, c in enumerate(kept)
    ]
    try:
        verdicts, spent = outside.check(shown, known, turn.budget.check_seconds())
    except Failed as exc:
        turn.budget.spent += exc.spent
        turn.errors.append(f"候補を確かめられない: {exc.reason}")
        for candidate in kept:
            turn.drop(candidate, f"{REFUTED}（確かめられなかった）")
        return []
    turn.budget.spent += spent
    by_index = {int(v["index"]): v for v in verdicts}
    passed = []
    for i, candidate in enumerate(kept):
        verdict = by_index[i] if i in by_index else {"verdict": REFUTES, "issue": None, "reason": "判定が無い", "security": False}
        reason = _verdict_drop(candidate, verdict)
        if reason is not None:
            turn.drop(candidate, reason)
            continue
        passed.append((candidate, verdict))
    turn.checked, turn.held = len(kept), len(passed)
    return passed


def _verdict_drop(candidate: Mapping[str, Any], verdict: Mapping[str, Any]) -> Optional[str]:
    """確かめの判定で落とす理由。起票するなら None。「やらない」で閉じた Issue とキーが同じ候補は、その番号への理由つきの再検討の判定だけを通す。"""
    choice, closed = verdict["verdict"], candidate["closed_same"]
    if choice == SAME:
        return f"{DUPLICATE}（#{verdict['issue']}）" if verdict["issue"] else DUPLICATE
    if choice == RECONSIDER and (not verdict["issue"] or not str(verdict["reason"]).strip()):
        return f"{DUPLICATE}（再検討の理由が無い）"
    if closed is not None and not (choice == RECONSIDER and verdict["issue"] == closed):
        return f"{DUPLICATE}（#{closed}）"
    return None if choice in (HOLDS, RECONSIDER) else REFUTED


def _file(outside: Outside, passed: Sequence[tuple[dict[str, Any], dict[str, Any]]], turn: Turn) -> tuple[list[int], int]:
    """成り立つ候補を上限まで起票し、番号と非公開で残した数を返す。公開リポジトリ（公開か読めない）では、調べる AI か確かめる AI の
    どちらかがセキュリティの弱点とした候補を Issue にせず、非公開で残す（`keep_private`）。起票には、フェーズと説明責任のある所で決まる
    `## 着手の条件` を付ける（`start_conditions`）。"""
    filed: list[int] = []
    private = 0
    public: Optional[bool] = None
    rules: Optional[tuple[Optional[str], list[dict[str, Any]]]] = None
    for candidate, verdict in passed:
        if candidate["security"] or verdict["security"]:
            public = _is_public(outside) if public is None else public
            if public:
                outside.keep_private({**candidate, "check": verdict["reason"], "text": discovered_text(candidate, verdict)})
                private += 1
                continue
        if len(filed) >= turn.budget.count:
            turn.drop(candidate, f"{OVER_LIMIT}（起票の数 {turn.budget.count} 件）")
            continue
        rules = outside.rules() if rules is None else rules
        conditions = start_conditions(rules[0], owners(candidate["paths"], rules[1]))
        try:
            filed.append(outside.file(f"{TITLE}{candidate['title'].strip()}", discovered_text(candidate, verdict), conditions))
        except (github.GitHubError, OSError) as exc:
            turn.drop(candidate, f"{NOT_FILED}（{type(exc).__name__}: {exc}）")
    return filed, private


def _is_public(outside: Outside) -> bool:
    """公開リポジトリか。読めなければ公開として扱う（見落として公開するほうが取り返しがつかない）。"""
    try:
        return outside.public()
    except (github.GitHubError, GitError, OSError):  # noqa: NDF401 外部コマンド: 読めない公開範囲は、公開として倒す
        return True


# --- 本物の外の口 ---


def discover_folder(main: Path) -> Path:
    """回の記録と入出力を置く、`ndf run` の記録の保存先。"""
    return places.resolve("ndf-run", main)


class RealOutside:
    """`ndf discover` の本物の外の口。"""

    def __init__(self, main: Path) -> None:
        self.main = main
        self.git = Git(main)
        self._hub: Optional[github.GitHub] = None
        self._marked: Optional[list[dict[str, Any]]] = None
        self._files: Optional[list[str]] = None
        self._places: Optional[dict[str, list[str]]] = None

    def hub(self) -> github.GitHub:
        if self._hub is None:
            self._hub = github.GitHub(self.git.remote_repo(), github.client())
        return self._hub

    def _tracked(self) -> list[str]:
        if self._files is None:
            self._files = tracked_files(self.git, "HEAD")
        return self._files

    def _place_files(self) -> dict[str, list[str]]:
        if self._places is None:
            self._places = feature_places(self._tracked(), self._units())
        return self._places

    def _units(self) -> dict[str, list[str]]:
        """詳細設計書の名前 → `covers:` に合う git が持つファイルと、設計書自身の文書（機能のユニット）。"""
        tracked = set(self._tracked())
        out = {}
        for chapter in docs.chapters(self.main):
            globs = docs.covers_of(chapter)
            if not globs:
                continue
            own = chapter.relative_to(self.main).as_posix()
            listed = indexed_files(self.git, *(f":(glob){g}" for g in globs), own)
            out[docs.chapter_name(self.main, chapter)] = [p for p in listed if p in tracked]
        return out

    def places(self) -> list[str]:
        """機能のユニットと、どこにも受け持たれないファイルの根の直下のディレクトリ（`feature_places`）。"""
        return sorted(self._place_files())

    def head(self) -> str:
        return self.git.rev_parse("HEAD")

    def changed(self, place: str, since: Optional[str]) -> list[str]:
        files = self._place_files().get(place)
        if files is None:  # 人が `--place` で絞ったディレクトリ
            files = [p for p in self._tracked() if place == ROOT_PLACE or p.startswith(f"{place.rstrip('/')}/")]
        if since is None:
            return files
        try:
            diff = set(self.git.changed_files(since, "HEAD"))
        except GitError:  # 前に調べたコミットが無くなっていれば、場所の全部を差分にする
            return files
        return [p for p in files if p in diff]

    def has_line(self, path: str, line: int) -> bool:
        target = (self.main / path).resolve()
        if not target.is_relative_to(self.main.resolve()) or not target.is_file():
            return False
        return 1 <= line <= len(target.read_text(encoding="utf-8", errors="replace").splitlines())

    def mvv_items(self) -> Optional[set[str]]:
        path = self.main / skill_files.mvv_file()
        return mvv_items(path.read_text(encoding="utf-8")) if path.is_file() else None

    def _project(self) -> Optional[dict[str, Any]]:
        """HEAD の `.ndf/project.json` の中身。読めなければ None。"""
        try:
            return destination.project_at(self.main, "HEAD")
        except destination.Failed as exc:  # ファイル: 読めない設定は、フェーズが無い（運用中と同じ）・計測が無いとして扱う
            print(f"課題発見: 設定を読めない: {exc}", file=sys.stderr, flush=True)
            return None

    def rules(self) -> tuple[Optional[str], list[dict[str, Any]]]:
        """フェーズと説明責任のある所。設定を読めなければフェーズは None（運用中と同じに扱う）。"""
        rules = judge_materials.repo_rules(self._project() or {}, "HEAD")  # noqa: NDF501 ファイル: 読めない設定は、無い設定と同じ決まりにする
        return rules["phase"], accountability_of(rules)

    def materials(self, aspect: str, seconds: float) -> str:
        """「開発」は CI の時間と失敗・`ndf run` の止まりの記録、「非機能」は設定の計測のコマンドの出力。"""
        if aspect == "development":
            items = outcome.recorded_rows(discover_folder(self.main))
            return f"{self._ci()}\n{stops_text(items)}"
        project = self._project()
        return measures_text(self._measured(code_measures(project) if project is not None else [], seconds))

    def weeks(self) -> list[dict[str, Any]]:
        """`ndf run --report` と同じ、週ごとの MVV の数値と前の週との差（`report.per_week`）。"""
        # 読めない履歴は取り消しを分からないまま比べる
        items, _ = reverts.marked(outcome.recorded_rows(discover_folder(self.main)), self.main)
        return report.per_week(items)

    def counts(self) -> list[dict[str, Any]]:
        """ラベル `ndf: discovered` の Issue（開いた・閉じたの全部）の観点ごとの数と割合。"""
        return discovered.read_counts(self.hub())

    def _ci(self) -> str:
        try:
            branch = self.git.remote_default_branch(self.git.remote())
            runs = github_actions.branch_runs(self.hub(), branch) if branch is not None else []
            return ci_text(ci_jobs.read_job_rows(self.hub(), runs) if runs else [])
        except (github.GitHubError, GitError, OSError) as exc:  # 外部コマンド: 読めない CI は、その理由を材料に書いて調べ続ける
            return f"- CI の実行を読めない（{type(exc).__name__}: {exc}）"

    def _measured(self, measures: Sequence[Mapping[str, Any]], seconds: float) -> list[dict[str, Any]]:
        """設定にある計測のコマンドだけを作業場所で打った結果。全部で `seconds` 秒までにし、残りが無ければ打たない。"""
        out: list[dict[str, Any]] = []
        end = time.monotonic() + seconds
        for measure in measures:  # noqa: NDF201 上限: 設定にある計測のコマンドの数まで、全部で観点 1 つ分の秒まで
            left = end - time.monotonic()
            if left <= 0:
                out.append({"name": measure["name"], "code": None, "output": "秒の上限に当たったので打っていない"})
                continue
            try:
                done = subprocess.run(
                    str(measure["command"]),
                    shell=True,  # 外部コマンド: `.ndf/project.json` の `materials.code_measures` に人が書いた計測のコマンドだけを打つ（実行の境界）
                    cwd=self.main, capture_output=True, text=True, errors="replace", timeout=left, check=False,
                )  # fmt: skip
                out.append({"name": measure["name"], "code": done.returncode, "output": f"{done.stdout}{done.stderr}"})
            except (subprocess.TimeoutExpired, OSError) as exc:  # 外部コマンド: 打てない計測は、その理由を材料に書く
                out.append({"name": measure["name"], "code": None, "output": f"{type(exc).__name__}: {exc}"})
        return out

    def environments(self) -> list[str]:
        return step_settings.environment_names(step_settings.opened(self.main))

    def look(self, aspect: str, place: str, changed: Sequence[str], materials: str, seconds: float) -> tuple[list[dict[str, Any]], Spend]:
        skill = skill_files.root() / SKILL
        shown = "\n".join(f"- {p}" for p in changed[:200]) or "- （無い）"
        prompt = contracts.load_text(LOOK_PROMPT).format(
            aspect=ASPECTS[aspect], reference=skill / "references" / f"{aspect}.md", skill=skill / "SKILL.md",
            place=place, changed=shown, mvv=skill_files.mvv_file(), materials=materials or "- （無い）",
            environments=", ".join(self.environments()) or "設定に無い（verify.environments）",
        )  # fmt: skip
        answer, spent, _account = call_ai(prompt, self.main, seconds, LOOK_SCHEMA, Launch(None, TOOLS, (self.main, skill.parent)))
        return list(answer["found"]), spent

    def check(
        self, candidates: Sequence[Mapping[str, Any]], known: Sequence[Mapping[str, Any]], seconds: float
    ) -> tuple[list[dict[str, Any]], Spend]:
        prompt = contracts.load_text(CHECK_PROMPT).format(
            candidates=json.dumps(list(candidates), ensure_ascii=False, indent=1), known=json.dumps(list(known), ensure_ascii=False)
        )
        answer, spent, _account = call_ai(prompt, self.main, seconds, CHECK_SCHEMA, Launch(None, TOOLS, (self.main,)))
        return list(answer["verdicts"]), spent

    def marked(self) -> list[dict[str, Any]]:
        if self._marked is None:
            hub = self.hub()
            opened = hub.pages(f"/repos/{hub.repo}/issues", {"state": "open", "labels": LABEL})
            query = f'repo:{hub.repo} is:issue is:closed reason:"not planned" label:"{LABEL}"'
            closed = hub.rest("GET", "/search/issues", params={"q": query, "per_page": 100})["items"]
            self._marked = [*marked_rows(opened, OPEN), *marked_rows(closed, NOT_PLANNED)]
        return self._marked

    def public(self) -> bool:
        hub = self.hub()
        return hub.visibilities([hub.repo]).get(hub.repo) != "PRIVATE"

    def file(self, title: str, body: str, conditions: Sequence[str]) -> int:
        tracker = trackers.open_tracker(self.main, self.hub)
        number = int(tracker.file(title, body, datetime.now(timezone.utc).isoformat(timespec="seconds")).rsplit("/", 1)[1])
        issues_gh.add_labels(self.hub(), number, [LABEL])
        if conditions:
            tracker.wait_on(number, conditions)
        return number

    def keep_private(self, candidate: Mapping[str, Any]) -> None:
        """GitHub のセキュリティアドバイザリーの下書きにする。作れなければ（権限が無いなど）状態の保存先に残す。"""
        hub = self.hub()
        try:
            hub.rest("POST", f"/repos/{hub.repo}/security-advisories", advisory_payload(candidate))
            return
        except github.GitHubError as exc:  # 外部コマンド: 下書きを作れない弱点は、公開せずに状態の保存先へ残す
            print(f"課題発見: セキュリティアドバイザリーの下書きを作れないので状態の保存先に残す: {exc}", file=sys.stderr, flush=True)
        path = discover_folder(self.main) / PRIVATE
        kept = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([*kept, dict(candidate)], ensure_ascii=False), encoding="utf-8")


def discover_ended(folder: Path) -> dict[str, Any]:
    """`ndf supervisor` が読む、終わった回の結果（metrics の `discover`）。止まっていれば `error` に理由。"""
    try:
        got = json.loads(release_run.written_last(folder / OUT))
        body = dict(got["metrics"][KEY])
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた回は結果 JSON を出さない
        reason = f"課題発見が結果を出さずに終わった: {release_run.written_last(folder / ERR) or '標準エラーも空'}"
        return {"filed": [], "dropped": [], "private": 0, "error": reason}
    return {**body, "summary": got["summary"], "error": None if got["status"] == result.OK else got["summary"]}


def _arguments() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"ndf {TOOL}", description="開発中のシステムを MVV に照らして 4 つの観点で調べ、根拠のそろった問題だけを起票する"
    )
    p.add_argument("--aspect", choices=list(ASPECTS), help="調べる観点を 1 つに絞る（既定は 4 つ全部）")
    p.add_argument("--place", help="調べる場所（詳細設計書の名前かディレクトリ）を絞る（既定は観点ごとに前回からの差分の最も大きい場所）")
    p.add_argument(PLAN, action="store_true", help="ndf supervisor が呼ぶ（順に回す観点を 1 つだけ調べる）")
    return p


def main(argv: list[str]) -> int:
    args = _arguments().parse_args(argv)
    main_dir = places.main_dir(Path.cwd())
    folder = discover_folder(main_dir)
    if args.plan:
        aspects = [plan_aspect(read_discover_record(folder))]
    else:
        aspects = [args.aspect] if args.aspect else list(ASPECTS)
    return result.emit(discover(folder, RealOutside(main_dir), aspects, args.place, "plan" if args.plan else "human", discover_budget()))
