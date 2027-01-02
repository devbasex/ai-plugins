"""本番へ入れる前の承認の材料に載せる、設計書の変わった章と画面モックの行（#7279）。Issue の PR ごとに 1 件で、記録（`design_docs`）から組む。

設計の承認を取っていない Issue は直した章と画面モック、取った Issue は承認した設計から変わった所だけを載せる。リリースに含む PR のうち、設計だけが入るもの（`design_pulls`）もここで見分ける。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from itertools import chain
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from ndf.adapters.github_pulls import GITHUB_URL
from ndf.core import places
from ndf.domains.release import materials_decide
from ndf.domains.run import design_ahead, design_docs, design_judge, flow, record
from ndf.domains.run.material import NOT_TOLD, Item, known_item, none_item, unavailable_item

# 承認の材料の項目
DESIGNS = "designs"


def merge_rows(job: flow.Job, head: str) -> dict[str, list[Item]]:
    """マージの承認の材料に足す、この Issue の設計書の章と画面モック。トグルが Off なら何も足さない。"""
    if not job.feature(design_judge.FEATURE):
        return {}
    return {DESIGNS: [_design_row(job.data, job.outside.repo, job.data["pr"], head)]}


def release_rows(repo: str, head: str, numbers: Sequence[int], records: Sequence[Mapping[str, Any]]) -> dict[str, list[Item]]:
    """リリースの承認の材料に足す、含む PR `numbers` ごとの設計書の章と画面モック。`records` は `ndf run` の記録、`head` は承認する先頭。"""
    by_pr = {r["pr"]: r for r in records if r.get("pr") is not None}
    return {DESIGNS: [_design_row(by_pr.get(n), repo, n, head) for n in numbers]}


def _design_row(data: Optional[Mapping[str, Any]], repo: str, pr: int, head: str) -> Item:
    """PR `pr` の 1 件。`data` はその Issue の記録（無ければ None）で、リンクは承認する先頭 `head` のファイルを指す。"""
    if data is None:
        return {"issue": None, "pr": pr, "title": None, **unavailable_item("ndf run の記録が無い")}
    note = data.get(design_docs.KEY)
    about = {"issue": data["issue"], "pr": pr, "title": None if note is None else note["title"]}
    if data.get(design_ahead.DRAWING):
        return {**about, **none_item("設計書か画面モックだけを作った PR で、設計の承認で確かめる")}
    if note is None:
        return {**about, **_unnoted(data.get("mode"))}

    def link(path: str, commit: str = head) -> str:
        return f"{GITHUB_URL}{repo}/blob/{commit}/{quote(path)}"

    if "approved" in note:
        return {**about, "approved": note["approved"], **_since_approval(note, link)}
    return {**about, **_tidied(note["told"], link)}


def _since_approval(note: Mapping[str, Any], link: Callable[..., str]) -> Item:
    """設計の承認を取った Issue の、承認した設計から変わった所。消えたファイルのリンクは承認したコミットを指す。"""
    if "failed" in note:
        return unavailable_item(note["failed"])
    if not note["changes"]:
        return none_item("承認した設計から変わった所は無い")
    before = note["approved"]["commit"]
    return known_item(changes=[{**c, "url": link(c["path"], before) if c["removed"] else link(c["path"])} for c in note["changes"]])


def _tidied(told: Optional[Mapping[str, Any]], link: Callable[..., str]) -> Item:
    """設計の承認を取っていない Issue の、AI が整えた章と画面モック（`told`。回答に無ければ None）。"""
    if told is None:
        return unavailable_item(NOT_TOLD)
    if not (told["chapters"] or told["mocks"]):
        return none_item(told["no_chapters"])
    why = {"detail": told["no_chapters"]} if told["no_chapters"] else {}
    listed = {name: [{**row, "url": link(row["path"])} for row in told[name]] for name in ("chapters", "mocks")}
    return known_item(**listed, **why)


def _unnoted(mode: Optional[str]) -> Item:
    """記録に結果が無い Issue の状態。整える工程を持たないモードなら無いと確かめたもの、持つモードなら取れなかったものとする。"""
    if mode is not None and not any(design_docs.STEP in s for s in flow.load(mode)["steps"]):
        return none_item(f"モード {mode} は設計書と画面モックを整える工程を持たない")
    return unavailable_item("設計書と画面モックを整えた記録が無い（トグルが Off の間に作った）")


def design_pulls(repo: Path, facts: Sequence[materials_decide.PullFact]) -> set[int]:
    """含む PR `facts` のうち、設計だけが入る PR の番号。

    変えたファイルの場所で決まらない PR は、設計だけの回の記録で見分ける（#7867）。後の実装の回が Issue の最後の記録を置き換えるので、
    回ごとの記録を読む。全部の回を読むので、場所で決まらない文書だけの PR があるときだけ読む。"""
    found = {f.number for f in facts if design_ahead.only_design(f.files)}
    unsure = {f.number for f in facts if design_ahead.only_design(f.files, drawn=True)} - found
    if not unsure:
        return found
    turns = record.issue_turns(places.resolve("ndf-run", repo))
    return found | unsure & design_ahead.drawn_pulls(chain.from_iterable(turns.values()))
