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
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from filelock import Timeout

from ndf import cli, identity
from ndf.adapters import git
from ndf.adapters.github import GitHub, GitHubError
from ndf.adapters.publish import Publisher
from ndf.contracts import result, worker_paths
from ndf.core import issue_body
from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import Doc, RequirementsError, missing_gaps
from ndf.domains.loop import acceptance_decide as acc
from ndf.domains.records import requirements_cmd
from ndf.domains.release import acceptance_record
from ndf.domains.release.acceptance_record_decide import AcceptanceError, AcceptanceMap, TableCopy, chosen_run, copy_rows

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


def show_release(a: argparse.Namespace) -> dict[str, Any]:
    """対応の記録と `--records` の確認対象のハッシュ値を照らし、本番へ入れた要求仕様書と Issue・実行ごとの区分を返す。"""
    if a.version is None or a.records is None:
        return result.stopped(TOOL, "invalid", "--release には --version と --records が要る")
    try:
        saved = acceptance_record.saved_targets(a.records)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return result.stopped(TOOL, "precondition", f"--records の {a.records} を読めない: {exc}。release-steps records から打ち直す")
    root = git.Git(a.cwd).toplevel()
    g = git.Git(root)
    remote = g.remote()
    repo = g.remote_repo(remote)
    try:
        m = acceptance_record.read_map(requirements_cmd.hub_of(repo), a.release, a.version, a.unit)
    except (AcceptanceError, GitHubError) as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    differ = _same_targets(saved, m)
    if differ is not None:
        return result.stopped(TOOL, "precondition", f"{differ}。release-steps records から打ち直す")
    issues = list(dict.fromkeys(a.issue))
    unknown = [n for n in issues if n not in m.targets]
    if unknown:
        return result.stopped(TOOL, "invalid", f"--issue の {'・'.join(f'#{n}' for n in unknown)} は #{a.release} の対応の記録に無い")
    held = acceptance_record.with_requirements(m)
    try:
        docs = acceptance_record.released_docs(g, remote, m, [n for n in issues if n in held], repo)
        written: dict[str, str] = {}
        if a.out is not None and docs:
            written = requirements_cmd.write_out(a.out, docs, requirements_cmd.requirement_folders(root, g.main_and_remote()[0]))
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


# 退避した表のコメントの識別子（値は表の文の `acc.table_digest`）
TABLE_MARK = "<!-- " + identity.FIXED_WORDS["workflow_namespace"] + ":acceptance-table {} -->"
# 1 件の整理の結果（`items` の `result`）
PRUNED, FAILED = "pruned", "failed"

Key = tuple[str, str]


def map_copies(m: AcceptanceMap) -> dict[int, dict[Key, tuple[acc.CopyRow, ...]]]:
    """対応の記録の、Issue ごとの {(実行を指す値, 要求仕様書のパス): コピーの行}。実行を指す値が空の実行は持たない。"""
    out: dict[int, dict[Key, tuple[acc.CopyRow, ...]]] = {}
    for run in m.runs:
        if not run.run:
            continue
        for path in (TableCopy(**t).requirements for t in run.tables):
            rows = tuple(acc.CopyRow(r.criterion, r.kind, r.means) for r in copy_rows(run, path))
            for n in run.issues:
                out.setdefault(n, {})[(run.run, path)] = rows
    return out


def _saved_comment(text: str) -> str:
    return f"{TABLE_MARK.format(acc.table_digest(text))}\n\n{text}\n"


def _posted(hub: GitHub, issue: int, saved: Mapping[Key, str]) -> dict[Key, str]:
    """残す表ごとに、信用する書き手の同じ識別子と同じ表のコメントの URL を探し、無ければ投稿する。{組: コメントの URL}。"""
    comments = hub.comments(issue)
    urls: dict[Key, str] = {}
    for key, text in saved.items():
        mark = TABLE_MARK.format(acc.table_digest(text))
        found = next((c for c in comments if mark in c.body and text in c.body and hub.trusts(c)), None)
        urls[key] = found.url if found is not None else Publisher(hub).comment(issue, _saved_comment(text)).url
    return urls


def _prune_one(
    hub: GitHub, bodies: issue_body.BodyStore, locks: issue_body.BodyLocks, issue: int, copies: Mapping[Key, Sequence[acc.CopyRow]]
) -> dict[str, Any]:
    """Issue 1 件の表の退避と削除。`copies` はその Issue の対応の記録のコピー（`map_copies`）。GitHub の失敗はそのまま返す。"""
    saved: dict[Key, str] = {}
    found: list[Key] = []

    def first(body: str) -> str:
        tables, sources = inputs.read_tables(body), acc.table_sources(body)
        found[:] = list(tables)
        saved.clear()
        saved.update({k: sources[k] for k, t in tables.items() if k not in copies or not acc.same_rows(t, copies[k])})
        return body if saved else acc.without_tables(body, copies, {})[0]

    issue_body.rewrite(bodies, locks, issue, first)
    urls = _posted(hub, issue, saved) if saved else {}
    left: list[Key] = []
    if saved:

        def second(body: str) -> str:
            new, kept = acc.without_tables(body, copies, saved)
            left[:] = kept
            return new

        issue_body.rewrite(bodies, locks, issue, second)
    removed = [k for k in found if k not in left]
    return {
        "issue": issue,
        "result": PRUNED,
        "removed": [{"run": r, "path": p} for r, p in removed],
        "saved": [{"run": r, "path": p, "url": u} for (r, p), u in urls.items()],
        "left": [{"run": r, "path": p} for r, p in left],
    }


def prune(a: argparse.Namespace) -> dict[str, Any]:
    """閉じた Issue の本文から確認の表を消し、対応の記録にコピーの無い表はコメントへ退避する（`--release` か `--no-release`）。"""
    if a.release is not None and a.version is None:
        return result.stopped(TOOL, "invalid", "--release には --version が要る")
    root = git.Git(a.cwd).toplevel()
    g = git.Git(root)
    hub = requirements_cmd.hub_of(g.remote_repo(g.remote()))
    copies: dict[int, dict[Key, tuple[acc.CopyRow, ...]]] = {}
    if a.release is not None:
        try:
            copies = map_copies(acceptance_record.read_map(hub, a.release, a.version, a.unit))
        except (AcceptanceError, GitHubError) as exc:
            return result.stopped(TOOL, "precondition", f"{exc}。本文は変えていない")
    bodies, locks = issue_body.GitHubBodies(hub), issue_body.BodyLocks(root)
    items: list[dict[str, Any]] = []
    for n in dict.fromkeys(a.issue):
        try:
            items.append(_prune_one(hub, bodies, locks, n, copies[n] if n in copies else {}))
        except (GitHubError, issue_body.LockError, Timeout) as exc:
            items.append({"issue": n, "result": FAILED, "reason": str(exc)})
    failed = [i for i in items if i["result"] == FAILED]
    removed = sum(len(i["removed"]) for i in items if i["result"] == PRUNED)
    summary = f"Issue {len(items)} 件から確認の表を {removed} 個消した"
    if failed:
        gaps = [{"kind": "issue", "name": f"#{i['issue']}", "reason": i["reason"]} for i in failed]
        return result.stopped(
            TOOL, "incomplete", f"{summary}。{len(failed)} 件は整理できなかった（打ち直すと続きから進む）", items=items, gaps=gaps
        )
    return result.result(TOOL, result.OK, summary, items)
