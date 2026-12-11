"""`ndf loop acceptance show --release`: 本番へ入れた要求仕様書と、対応の記録のコピーの確認の区分を返す（#4735 の決定 2・決定 4）。

リリース後テストは、リリース 1 件につきこのコマンドを 1 回だけ打つ（設計（分割）の「リリース後テストでの読み出し」）。

- 対応の記録は記録の PR（`--release`）のコメントから 1 回だけ読む（`acceptance_record.read_map`）。PR の本文と Issue の確認の表は読み直さない
- `--records`（`release-steps records` の出力）の `acceptance_targets` と、今読んだ記録の Issue と確認対象のハッシュ値が 1 つでも
  違えば、何も返さずに `precondition`（`records` の後に訂正された）。担当は `records` から打ち直す
- 要求仕様書は本番へ入れたコミットと PR の head から読む（`acceptance_record.released_docs`）。すべての実行が要求仕様書を求めない
  モードの Issue は読まず、`要求仕様書なし` の項目で返す
- 区分は Issue ごとに、その Issue を含みマージが最も新しい実行（`chosen_run`）の、その要求仕様書の表のコピーから返す。実行が無いか
  実行を指す値が空の Issue は区分を返さない（担当はすべての条件を確かめる）

`ndf loop acceptance prune`: 閉じた Issue の本文から確認の表を消す（設計（分割）の「閉じるときの表の整理」）。

- `--release` は対応の記録のコピーと行データ（条件のハッシュ値・区分・手段の集合）が同じ表を消す。コピーが無いか違う表と、
  `--no-release`（デプロイを飛ばした実行）の表は、識別子 `<!-- ndf:acceptance-table <値> -->` を付けて Issue のコメントに残してから消す
- 残す表があるときは、投稿の後に本文を読み直し、コピーと同じ表と残した表と文が同じ表を 1 回の更新で消す。その間に変わった表は残して
  報告する。信用する書き手のコメントに同じ識別子と同じ表があれば投稿を省く（打ち直しで重ねない）
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from filelock import Timeout

from ndf import cli
from ndf.adapters import git
from ndf.adapters.github import GitHubError
from ndf.contracts import result, worker_paths
from ndf.core import issue_body
from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import Doc, RequirementsError, missing_gaps
from ndf.domains import tickets
from ndf.domains.loop import acceptance_decide as acc
from ndf.domains.records import requirements_cmd
from ndf.domains.release import acceptance_ensure, acceptance_prune, acceptance_record
from ndf.domains.release.acceptance_record_decide import AcceptanceError, AcceptanceMap, chosen_run, copy_rows

# 結果の tool は親のサブコマンド `ndf loop` の名前
TOOL = cli.tool_of(f"{__package__}.cli")
# 要求仕様書を求めないモードだけの Issue の項目の理由
NO_REQUIREMENTS = "要求仕様書なし（その Issue を含むすべての実行が要求仕様書を求めないモード）"


def _copy_table(m: AcceptanceMap, issue: int, path: str) -> tuple[Optional[int], str, Optional[inputs.RunTable]]:
    """Issue の選ぶ実行の（PR・実行を指す値・その要求仕様書の表のコピー）。実行が無いか値が空なら表は None。"""
    run = chosen_run(m, issue)
    if run is None or not run.run:
        return (run.pr if run is not None else None), "", None
    copy = copy_rows(run, path)
    rows = tuple(inputs.TableRow(r.kind, r.means, r.criterion, 0) for r in copy)
    return run.pr, run.run, inputs.RunTable(run.run, path, rows)


def _release_item(doc: Doc, m: AcceptanceMap, body_path: Optional[str]) -> dict[str, Any]:
    pr, run, table = _copy_table(m, doc.issue, doc.path)
    item = acc.doc_item(doc, table, run)
    # コピーの行は表示用の番号を持たない
    item["skipped"] = [{k: v for k, v in s.items() if k != "number"} for s in item["skipped"]]
    item["pr"] = pr
    item.update({"body_path": body_path} if body_path is not None else {"body": doc.body})
    return item


def _same_targets(saved: Optional[Mapping[int, str]], m: AcceptanceMap) -> Optional[str]:
    """保存した `records` の出力と今読んだ記録が違えば理由。"""
    if saved is None:
        return "--records の出力に acceptance_targets が無い（対応の記録が無い値か、古い records の出力）"
    if dict(saved) != m.targets:
        return "--records の出力の Issue か確認対象のハッシュ値が、今の対応の記録と違う（records の後に訂正された）"
    return None


def _read_release(a: argparse.Namespace, root: Path, repo: str) -> AcceptanceMap:
    """対応の記録を読み、`--records` の確認対象のハッシュ値と照らす。読めないか違えば `Stop`。"""
    again = "release-steps records からもう一度実行する"
    try:
        saved = acceptance_record.saved_targets(a.records)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise requirements_cmd.Stop("precondition", f"--records の {a.records} を読めない: {exc}。{again}") from None
    try:
        hub = requirements_cmd.hub_of(repo)
        ensure = acceptance_ensure.ensure_of(root, hub)
        m = acceptance_record.read_map(hub, a.release, a.version, a.unit, ensure)
    except AcceptanceError as exc:
        raise requirements_cmd.Stop("precondition", str(exc), exc.command) from None
    except GitHubError as exc:
        raise requirements_cmd.Stop("precondition", str(exc)) from None
    differ = _same_targets(saved, m)
    if differ is not None:
        raise requirements_cmd.Stop("precondition", f"{differ}。{again}")
    return m


def show_release(a: argparse.Namespace) -> dict[str, Any]:
    """対応の記録と `--records` の確認対象のハッシュ値を照らし、本番へ入れた要求仕様書と Issue・実行ごとの区分を返す。"""
    if a.version is None or a.records is None:
        return result.stopped(TOOL, "invalid", "--release には --version と --records が要る")
    root = git.Git(a.cwd).toplevel()
    g = git.Git(root)
    remote = g.remote()
    repo = g.remote_repo(remote)
    try:
        m = _read_release(a, root, repo)
    except requirements_cmd.Stop as exc:
        return result.stopped(TOOL, exc.kind, exc.detail, next=exc.command)
    issues = list(dict.fromkeys(a.issue))
    unknown = [n for n in issues if n not in m.targets]
    if unknown:
        return result.stopped(TOOL, "invalid", f"--issue の {'・'.join(f'#{n}' for n in unknown)} は #{a.release} の対応の記録に無い")
    held = acceptance_record.with_requirements(m)
    try:
        docs = acceptance_record.released_docs(g, remote, m, [n for n in issues if n in held], repo)
        written: dict[str, str] = {}
        if a.out is not None and docs:
            written = requirements_cmd.write_out(
                a.out, docs, requirements_cmd.requirement_folders(root, g.main_and_remote()[0], [d.issue for d in docs])
            )
    except RequirementsError as exc:
        # 結果のコントラクトは、gaps を incomplete の停止にだけ許す
        return result.stopped(TOOL, exc.cause, exc.detail, **({"gaps": exc.gaps} if exc.cause == "incomplete" else {}))
    except requirements_cmd.Stop as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except (worker_paths.EntryError, OSError) as exc:
        return result.stopped(TOOL, "precondition", f"--out へ書けない: {exc}。権限を直して打ち直す")
    items = [_release_item(doc, m, written.get(doc.path)) for doc in docs]
    items += [{**missing_gaps([n], NO_REQUIREMENTS)[0], "issue": n} for n in issues if n not in held]
    counted = sum(len(i["checks"]) for i in items if "checks" in i)
    summary = f"#{a.release} の値 {a.version} で本番へ入れた要求仕様書 {len(docs)} 本・対応の記録の区分 {counted} 件"
    return result.result(TOOL, result.OK, summary, items)


def prune(a: argparse.Namespace) -> dict[str, Any]:
    """閉じた Issue の本文から確認の表を消し、対応の記録にコピーの無い表はコメントへ退避する（`--release` か `--no-release`）。"""
    if a.release is not None and a.version is None:
        return result.stopped(TOOL, "invalid", "--release には --version が要る")
    root = git.Git(a.cwd).toplevel()
    g = git.Git(root)
    hub = requirements_cmd.hub_of(g.remote_repo(g.remote()))
    copies: dict[int, dict[acceptance_prune.Key, tuple[acceptance_prune.CopyRow, ...]]] = {}
    if a.release is not None:
        try:
            copies = acceptance_prune.map_copies(
                acceptance_record.read_map(hub, a.release, a.version, a.unit, acceptance_ensure.ensure_of(root, hub))
            )
        except AcceptanceError as exc:
            return result.stopped(TOOL, "precondition", f"{exc}。本文は変えていない", next=exc.command)
        except GitHubError as exc:
            return result.stopped(TOOL, "precondition", f"{exc}。本文は変えていない")
    place, locks = acceptance_prune.table_place(root, hub), issue_body.BodyLocks(root)
    items: list[dict[str, Any]] = []
    overwritten: list[tuple[int, Any]] = []
    for n in dict.fromkeys(a.issue):
        try:
            got = acceptance_prune.prune_one(place, locks, n, copies[n] if n in copies else {})
            items.append(got.item)
            overwritten.append((n, got.overwritten))
        except (GitHubError, *tickets.FAILURES, issue_body.LockError, Timeout) as exc:
            items.append({"issue": n, "result": acceptance_prune.FAILED, "reason": str(exc)})
    failed = [i for i in items if i["result"] == acceptance_prune.FAILED]
    removed = sum(len(i["removed"]) for i in items if i["result"] == acceptance_prune.PRUNED)
    extra = issue_body.overwrite_extra(overwritten)
    summary = f"Issue {len(items)} 件から確認の表を {removed} 個消した"
    if failed:
        gaps = [{"kind": "issue", "name": f"#{i['issue']}", "reason": i["reason"]} for i in failed]
        return result.stopped(
            TOOL,
            "incomplete",
            f"{summary}。{len(failed)} 件は整理できなかった（もう一度実行すると続きから進む）",
            items=items,
            gaps=gaps,
            **extra,
        )
    return result.result(TOOL, result.OK, summary, items, **extra)
