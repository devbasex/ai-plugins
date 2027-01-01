"""`ndf run` が作った開いている PR の上限（#6979）: 上限に達したリポジトリでは、キューから新しい Issue を始めない。

マージの工程で CI とマージを待つ `ndf run` はスロットを返すので（#6641）、スロットの数だけではマージが詰まっても新しい実装が始まり、
開いている PR が増えて互いに衝突する。そこで GitHub の開いている PR を数え、リポジトリの設定の `queue.open_pulls`（既定 6）に達したら、
キューから新しい Issue を始めない。このマシンで流していてまだ PR を出していない `ndf run` も上限に数える。GitHub から数えるのは:

- head が `ndf run` の作業ブランチの、このリポジトリの開いている PR。Redmine の `<branch_prefix><番号>-` の名前は人も使うので、
  本文が `ndf run` の書く `Issue: ` の行で始まるものだけを数え、検証ブランチへの短命ブランチの PR は数えない（#7045）。どのマシンの `ndf run` が作ったものも GitHub から読むので数える
- CI・マージ・衝突の解消を待つものを含む
- 人の承認だけを待つ PR（`ndf run` が下書きにしたマーカーのラベル `ndf: drafted` のある下書き。#6300・#6361）は数えない。
  数えると、承認が遅れたときに開発全体が止まる
- 自分からはマージへ進まない PR も数えない（#6999）: Issue が閉じている PR・人が `ndf run --stop` で止めた実行の PR・
  着手の条件を待つ Issue の PR。数えなかった PR は理由と一緒に `skipped` に残し、`ndf supervisor --status` に出す。
  流し直して動き出した実行（`running`）の PR は、また数える

上限の間も、空いたスロットは衝突の解消と CI の失敗の直しに先に渡し（`starts.GIVE_SLOT`）、デフォルトブランチを直す Issue と
人が急ぎと指定した Issue（`merge-first`）は始める（`starts.plan_starts`）。確かめの Issue（`ndf verify`）は PR を作らないので、
上限で待たせず、残りの件数にも数えない（#8030）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.github_pulls import text_of
from ndf.core import tracker
from ndf.domains.run import quickfix
from ndf.domains.run.issues import DRAFTED_LABEL
from ndf.domains.run.pr_text import ISSUE_LINE

# リポジトリの設定（`queue`）のキーと、計画のリポジトリの項目
# （`{"limit": 上限, "pulls": [{"pr", "issue"}], "skipped": [{"pr", "issue", "why"}]}`。まだ読めていなければ None）
KEY = "open_pulls"
# 計画のリポジトリの、流すと決めた、人か bot が出した開いている PR の項目（`{"pr": 番号, "why": 理由}` の行。`planned_pulls`。#7119）
PLANNED = "planned_pulls"
# 判断の材料に PR と一緒に載せる、PR の扱いの決まり（PR が無い計画の判断の指示を変えないよう、指示の文書には書かない）
PLANNED_RULE = "流すと決めた開いている PR（issues には無い）。優先順位を見て queue に Issue と並べ、close・merge・drop・append に入れない"
# 数えなかった理由（#6999）: Issue が閉じている・人が `ndf run --stop` で止めた・着手の条件を待つ
CLOSED, STOPPED, WAITING = "closed", "stopped", "waiting"
WHYS = {CLOSED: "Issue が閉じている", STOPPED: "人が ndf run --stop で止めた", WAITING: "着手の条件を待つ"}


def planned(entry: Mapping[str, Any]) -> dict[int, str]:
    """計画で流すと決めた PR → 理由（#7119）。"""
    return {row["pr"]: row["why"] for row in entry[PLANNED]} if PLANNED in entry else {}  # 前の形の計画の途中の周には項目が無い


def planned_material(entry: Mapping[str, Any]) -> dict[str, Any]:
    """判断の材料に足す、計画で流すと決めた PR。無ければ項目ごと足さない。"""
    return {PLANNED: {"rule": PLANNED_RULE, "pulls": entry[PLANNED]}} if planned(entry) else {}


def run_pulls(rows: Iterable[Mapping[str, Any]], repo: str, main: Path, drafted: bool = False) -> list[dict[str, int]]:
    """GitHub の REST の開いている PR の行 `rows` のうち、上限に数えるもの（PR と Issue の番号。PR の番号の順）。`repo` は `owner/name`、
    `main` は設定を読むメインディレクトリ。`drafted` なら、上限に数えない、人の承認だけを待つ PR も入れる（作り直した計画が続きを探す。#8065）。"""
    rows, out = list(rows), []
    refs = {str(row["head"]["ref"]) for row in rows}
    for row in rows:
        head = row["head"]
        ref = str(head["ref"])
        number = tracker.run_issue(ref, main)
        # 版上げ・人のブランチ・消えたフォーク・フォークは数えない
        if number is None or head["repo"] is None or head["repo"]["full_name"] != repo:
            continue
        if not drafted and row["draft"] and DRAFTED_LABEL in {label["name"] for label in row["labels"]}:  # 人の承認だけを待つ
            continue
        if not ref.startswith("run/") and (
            not text_of(row["body"]).startswith(ISSUE_LINE) or any(ref.startswith(f"{other}-for-") for other in refs)
        ):
            continue
        out.append({"pr": int(row["number"]), "issue": number})
    return sorted(out, key=lambda p: p["pr"])


class OpenPullsOps:
    """開いている PR の上限の外の口（`world.World` が持つ）。"""

    def open_pulls(self: Any, main: str) -> dict[str, Any]:
        """`ndf run` が作った開いている PR（ほかのマシンのものを含む）と、リポジトリの設定の上限（計画の項目 `KEY` の形）。"""
        hub = self._hub(main)
        pulls = run_pulls(hub.pages(f"/repos/{hub.repo}/pulls", {"state": "open"}), hub.repo, Path(main))
        facts = self.issue_facts(main, sorted({p["issue"] for p in pulls})) if pulls else []
        closed = {f["issue"] for f in facts if f.get("closed")}
        return {
            "limit": int(self.limits(main)[KEY]),
            "pulls": [p for p in pulls if p["issue"] not in closed],
            "skipped": [{**p, "why": CLOSED} for p in pulls if p["issue"] in closed],
        }

    def pull_open(self: Any, main: str, number: int) -> bool:
        """PR が開いているか（計画で流す PR。#7119）。"""
        return bool(self._hub(main).pull(number).state == "open")

    def launch_pull(self: Any, main: str, number: int) -> None:
        """計画で流す PR の `ndf run <番号> --pull` を起動する（続きも同じコマンド）。流せない PR なら、理由を持って `quickfix.Refused`。
        マージの後に落ちた続きは片付けが残るので、開いていない PR でも起動する。"""
        pull = self._hub(main).pull(number)
        refused = quickfix.pull_refusal(pull) if pull.state == "open" else None
        if refused is not None:
            raise quickfix.Refused(refused)
        self._start_issue(main, number, "--pull")


def sort_out(found: Mapping[str, Any], running: Iterable[int], stopped: Iterable[int], waiting: Iterable[int]) -> dict[str, Any]:
    """読んだ開いている PR `found` を、上限に数えるものと数えないもの（`skipped`）へ分ける（#6999）。人が止めた Issue `stopped` と
    着手の条件を待つ Issue `waiting` の PR は数えない。流している `running` の PR は数える。閉じた Issue の PR は読んだときに `skipped` へ入っている。
    毎周、読み直した PR を計画の今の状態で分けるので、止まりから流し直した実行の PR はまた数える。"""
    moving, whys = set(running), {**{n: WAITING for n in waiting}, **{n: STOPPED for n in stopped}}
    skipped = list(found["skipped"])
    pulls = []
    for pull in found["pulls"]:
        why = None if pull["issue"] in moving else whys.get(pull["issue"])
        if why is None:
            pulls.append(pull)
        else:
            skipped.append({**pull, "why": why})
    return {**found, "pulls": sorted(pulls, key=lambda p: p["pr"]), "skipped": sorted(skipped, key=lambda p: p["pr"])}


def room(entry: Mapping[str, Any]) -> Optional[int]:
    """リポジトリのキューから、あと何件の新しい Issue を始めてよいか。上限から開いている PR と、このマシンで流していてまだ PR の無い
    `ndf run` を引く（始めたばかりの実行の PR を数え漏らして上限を超えない）。まだ読めていなければ None（止めない）。"""
    found = entry.get(KEY)
    if found is None:
        return None
    with_pull = {*(p["issue"] for p in found["pulls"]), *planned(entry)}  # 計画で流す PR は、もう開いているので増えない（#7119）
    return int(found["limit"]) - len(found["pulls"]) - len([n for n in entry["running"] if n not in with_pull])


def full(entry: Mapping[str, Any]) -> bool:
    """リポジトリの開いている PR が上限に達し、キューから新しい Issue を始めないか（`room` が 0 以下）。"""
    left = room(entry)
    return left is not None and left <= 0
