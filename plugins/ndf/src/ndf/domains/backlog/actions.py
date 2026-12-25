"""判定の反映（plan の `actions`）・起票（plan の `create`）・マイルストーンの移動（plan の `reschedule`）。決まりは `actions_decide` が持つ。

済んだ反映と起票は記録（journal.json）へ 1 件ずつ書き、打ち直しで 2 度書かない。1 件の失敗で残りを止めない。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple, Optional

from filelock import Timeout

from ndf.adapters.github import GitHubError
from ndf.adapters.redmine import RedmineError
from ndf.core.issue_body import VERIFY_LABEL, LockError
from ndf.core.tracker import WriteError
from ndf.domains.backlog import issues_gh, issues_redmine, model, state
from ndf.domains.backlog import actions_decide as ad
from ndf.domains.tickets import read

# 書き込み先（GitHub か Redmine）の失敗。1 件の失敗で残りを止めない
ERRORS = (GitHubError, RedmineError, WriteError, LockError, Timeout)
# 行わなかった操作 1 件（`issues_redmine.not_done`）。結果の `not_done` の要素になる
Unsupported = dict[str, Any]


class Journal:
    """記録（キー → 済んだ結果）。書くたびにファイルへ置き換えて残す。"""

    def __init__(self, sd: Path) -> None:
        self.sd = sd
        got = state.read(sd, "backlog-journal", {})
        if not isinstance(got, dict):
            raise state.StateError(f"記録の形が違う（オブジェクトでない）: {sd}/journal", "invalid")
        self.rows: dict[str, Any] = got

    def get(self, key: str) -> Optional[dict[str, Any]]:
        row = self.rows[key] if key in self.rows else None
        return row if isinstance(row, dict) else None

    def put(self, key: str, row: dict[str, Any]) -> None:
        self.rows[key] = row
        state.write(self.sd, "backlog-journal", self.rows)


def each_number(
    items: Iterable[dict[str, Any]], write: Callable[[dict[str, Any]], Optional[str]]
) -> tuple[list[int], list[dict[str, Any]]]:
    """1 件ずつ書き、(書けた番号, 失敗の {number, error}) を返す。`write` は書けない理由か None を返す。1 件の失敗で残りを止めない。"""
    done: list[int] = []
    failed: list[dict[str, Any]] = []
    for e in items:
        try:
            why = write(e)
        except ERRORS as exc:
            why = str(exc)
        if why is not None:
            failed.append({"number": e["number"], "error": why})
            continue
        done.append(e["number"])
    return done, failed


class Rescheduled(NamedTuple):
    """移動の結果。`placed` は課題ごとの今の所属（移した課題は移す先、rank の後に人が移した課題はその所属）。"""

    moved: list[int]
    failed: list[dict[str, Any]]
    placed: dict[int, Optional[str]]
    # 名前から 1 つのバージョンに決められず、変えなかった移動（Redmine だけ。失敗に数えない）
    unmoved: tuple[dict[str, Any], ...] = ()


Lookup = Callable[[str], tuple[Optional[int], Optional[str]]]


def _target_finder(issues: ModuleType, gh: Any) -> Lookup:
    """マイルストーンの題（Redmine は対象バージョンの名前）から (番号か ID, 決められない理由) を返す関数。

    Redmine は名前でなく ID と所有するプロジェクトで決め、1 つに決められなければ変えない（`AmbiguousVersion` の理由を返す）。
    """
    if issues is issues_redmine:
        found, project = issues.versions(gh), read.project_id(gh)

        def by_version(name: str) -> tuple[Optional[int], Optional[str]]:
            try:
                return issues.resolve_version(found, name, project).id, None
            except issues.AmbiguousVersion as exc:
                return None, str(exc)

        return by_version
    titles = issues.milestones(gh)
    return lambda name: (titles[name], None) if name in titles else (None, f"マイルストーン {name!r} が無い")


def reschedule(
    gh: Any, plan: dict[str, Any], holds: set[int], origin: dict[int, Optional[str]], issues: ModuleType = issues_gh
) -> Rescheduled:
    """plan の `reschedule` のうち保留でない Issue のマイルストーンを移す（Redmine は対象バージョンの割り当て）。

    書く前に今の所属を rank の時点の所属（`origin`）と照らし、rank の後に人が移した課題は上書きせず失敗として返す。
    """
    moves = [e for e in plan["reschedule"] if e["number"] not in holds] if "reschedule" in plan else []
    if not moves:
        return Rescheduled([], [], {})
    find = _target_finder(issues, gh)
    placed: dict[int, Optional[str]] = {}
    unmoved: list[dict[str, Any]] = []
    assign = issues.set_version if issues is issues_redmine else issues.set_milestone

    def write(e: dict[str, Any]) -> Optional[str]:
        n = e["number"]
        target, why = find(e["milestone"])
        if target is None:
            if issues is issues_redmine:
                unmoved.append(issues_redmine.not_done("version", why, number=n, milestone=e["milestone"]))
                return None
            return why
        now = issues.issue(gh, n)["milestone"]
        if n in origin and now != origin[n] and now != e["milestone"]:
            placed[n] = now
            return f"rank の後に所属が変わった（{origin[n]!r} → {now!r}）ため移さなかった（rank を打ち直す）"
        assign(gh, n, target)
        placed[n] = e["milestone"]
        return None

    moved, failed = each_number(moves, write)
    skipped = {u["number"] for u in unmoved}
    return Rescheduled([n for n in moved if n not in skipped], failed, placed, tuple(unmoved))


def _write(gh: Any, n: int, d: ad.Diff, done: ad.Diff) -> None:
    """GitHub へ書き込む。書けた分を `done` に足していき、途中で失敗したら書けた分までを残して失敗を投げる。
    ラベルを先に足す。条件を足した本文だけが残り、条件待ちのラベルの無い Issue にしないためである（#7093）。"""
    if d.add:
        issues_gh.add_labels(gh, n, d.add)
        done.add = d.add
    if d.patch:
        issues_gh.patch_issue(gh, n, d.patch)
        done.patch = d.patch
    for lb in d.remove:
        issues_gh.remove_label(gh, n, lb)
        done.remove.append(lb)


def redmine_diff(d: ad.Diff) -> tuple[ad.Diff, list[Unsupported]]:
    """Redmine へ書ける差分（本文と、閉じる状態）と、行わない操作（題・ラベルの付け替え・開き直し）の理由。"""
    doable = {k: v for k, v in d.patch.items() if k in ("body", "state", "state_reason")}
    if doable.get("state") != "closed":
        doable.pop("state", None)
        doable.pop("state_reason", None)
    skipped = []
    if "title" in d.patch:
        skipped.append(issues_redmine.not_done("title"))
    if d.add or d.remove:
        skipped.append(issues_redmine.not_done("labels"))
    if d.patch.get("state") == "open":
        skipped.append(issues_redmine.not_done("state", "開き直しは棚卸しでは行わない（開いたチケットだけを読む）"))
    return ad.Diff(doable), skipped


def _overwrites(n: int, written: Any) -> list[dict[str, Any]]:
    """本文の訂正が、読んだ後に人が書いた本文を上書きした履歴（確かめられなければその旨の 1 行）。"""
    if written.overwritten is None:
        return [{"number": n, "journal_id": None, "reason": "読んだ後の本文の変更の有無を確かめられなかった"}]
    return [{"number": n, **o._asdict()} for o in written.overwritten]


def _write_redmine(ctx: Any, n: int, d: ad.Diff, done: ad.Diff, why: str, overwritten: list[dict[str, Any]]) -> None:
    """Redmine へ書き込む。本文は訂正（`edit_body`）、閉じる状態は理由の注記つき（`close_with_comment`）。上書きは `overwritten` に足す。"""
    if "body" in d.patch:
        overwritten.extend(_overwrites(n, issues_redmine.edit_body(ctx, n, d.patch["body"])))
        done.patch["body"] = d.patch["body"]
    if "state" in d.patch:
        which = issues_redmine.REJECTED if d.patch.get("state_reason") == "not_planned" else issues_redmine.DONE
        issues_redmine.close_with_comment(ctx, n, why, which)
        done.patch["state"] = "closed"


class Notes(NamedTuple):
    """反映の途中で貯める報告。`skipped` は行わなかった操作、`overwritten` は訂正が上書きした本文の履歴。"""

    skipped: list[Unsupported]
    overwritten: list[dict[str, Any]]


def _one(gh: Any, act: dict[str, Any], key: str, journal: Journal, issues: ModuleType, notes: Notes) -> tuple[str, str]:
    """1 件を反映し (区分, 理由) を返す。`notes` に行わなかった操作と上書きを足す。"""
    n = act["number"]
    rec = journal.get(key)
    early = ad.gate(act, rec)
    if early is not None:
        return early
    cur = issues.issue(gh, n)
    if ad.changed_since_plan(act, cur, rec):
        return ad.SKIPPED, f"plan の後に書き換わった（updated_at {act['updated_at']} → {cur['updated_at']}）"
    d = ad.diff(cur, ad.changes_of(act))
    if "body" in d.patch and VERIFY_LABEL in cur["labels"]:
        return (
            ad.RETURNED_BUCKET,
            "確かめの Issue の本文は ndf supervisor が書くので、書き換えない（元の Issue に残る check: の行は集め直される）",
        )
    redmine = issues is issues_redmine
    not_done: list[Unsupported] = []
    if redmine:
        d, not_done = redmine_diff(d)
        notes.skipped.extend({"number": n, **x} for x in not_done)
    if d.empty():
        journal.put(key, {"result": ad.UNCHANGED})
        return ad.UNCHANGED, ("行わない操作だけだった: " + "・".join(x["operation"] for x in not_done)) if not_done else "変える内容が無い"
    done = ad.Diff()
    try:
        if redmine:
            _write_redmine(gh, n, d, done, f"棚卸しで閉じた（判定: {act['verdict']}）", notes.overwritten)
        else:
            _write(gh, n, d, done)
    except ERRORS:
        if not done.empty():
            # 書けた分までの要約値を残し、打ち直しで自分の書き込みを並行の更新と取り違えない
            journal.put(key, {"result": ad.PARTIAL, "digest": model.snapshot_digest(ad.after_write(cur, done))})
        raise
    journal.put(key, {"result": ad.APPLIED, "fields": sorted(d.patch), "add_labels": d.add, "remove_labels": d.remove,
                     "digest": model.snapshot_digest(ad.after_write(cur, d))})  # fmt: skip
    return ad.APPLIED, ", ".join([*sorted(d.patch), *(f"+{x}" for x in d.add), *(f"-{x}" for x in d.remove)])


def apply_actions(
    gh: Any, journal: Journal, plan: dict[str, Any], issues: ModuleType = issues_gh, repo: Optional[str] = None
) -> dict[str, Any]:
    """plan の `actions` を反映する。区分ごとの番号と、課題ごとの行を返す。

    `gone` は plan が閉じる課題のうち閉じた状態にあるもの（この回に閉じた・前の打ち直しで閉じた・もう閉じていた）。
    順位の表はこれを除いて組み直す。`not_done` は行わなかった操作（Redmine に対応先の無い題・ラベルの付け替え）と理由、
    `overwritten` は本文の訂正が上書きした人の本文の履歴。
    `repo` は記録のキーの名前空間（省けば GitHub のリポジトリ）。
    """
    buckets: dict[str, list[int]] = {b: [] for b in ad.BUCKETS}
    items = []
    closed: list[int] = []
    gone: list[int] = []
    failed: list[dict[str, Any]] = []
    notes = Notes([], [])
    space = gh.repo if repo is None else repo
    for act in plan["actions"] if "actions" in plan else []:
        try:
            bucket, reason = _one(gh, act, ad.journal_key(space, act), journal, issues, notes)
        except ERRORS as exc:
            bucket, reason = ad.FAILED, str(exc)
        buckets[bucket].append(act["number"])
        items.append({"kind": "issue", "name": f"#{act['number']}", "result": bucket, "verdict": act["verdict"], "reason": reason})
        if bucket == ad.FAILED:
            failed.append({"number": act["number"], "error": reason})
        elif ad.changes_of(act).get("state") == "closed" and bucket in (ad.APPLIED, ad.ALREADY, ad.UNCHANGED):
            gone.append(act["number"])
            if bucket == ad.APPLIED:
                closed.append(act["number"])
    return {"buckets": buckets, "items": items, "closed": closed, "gone": gone, "failed": failed, issues_redmine.NOT_DONE: notes.skipped,
            "overwritten": notes.overwritten}  # fmt: skip


def create(gh: Any, journal: Journal, plan: dict[str, Any], issues: ModuleType = issues_gh) -> dict[str, Any]:
    """plan の `create` を起票する。{created, rejected, failed, not_done}。

    Redmine にはラベルが無いので、種類と要判断のラベルは付けず、行わなかった操作として報告に出す。
    """
    out: dict[str, list[dict[str, Any]]] = {"created": [], "rejected": [], "failed": [], issues_redmine.NOT_DONE: []}
    for c in plan["create"] if "create" in plan else []:
        why = ad.create_reason(c)
        if why is not None:
            out["rejected"].append({"title": c.get("title"), "reason": why})
            continue
        key = ad.create_key(c)
        done = journal.get(key)
        if done is not None:
            out["created"].append({**done, "already": True})
            continue
        labels = ad.create_labels(c)
        try:
            if issues is issues_redmine:
                n = issues.create_issue(gh, c["title"], ad.compose_body(c), f"backlog:{key}").number
                out[issues_redmine.NOT_DONE].append(issues_redmine.not_done("labels", title=c["title"]))
            else:
                n = issues.create_issue(gh, c["title"], ad.compose_body(c), labels)
        except ERRORS as exc:
            out["failed"].append({"title": c["title"], "reason": str(exc)})
            continue
        row = {"number": n, "title": c["title"], "kind": c["kind"], "labels": labels}
        journal.put(key, row)
        out["created"].append(row)
    return out
