"""サブコマンド `ndf release-steps` のエントリポイント。引数と結果 JSON だけを持ち、処理は段階ごとのモジュールが持つ。

| サブコマンド | 打つもの | 段階のモジュール |
| --- | --- | --- |
| `assemble` | workflow | `assemble`（ブランチの組み立てと PR） |
| `materials` | 会話のセッション・workflow | `assemble.collect`（ブランチを作らずに版上げの PR の本文を組む） |
| `notes` | 会話のセッション | `notes.rebuild`（版上げの PR を閉じずに、本文の変更点を含む PR の本文から組み直す。#4882） |
| `pull-checks` | 会話のセッション | `record.pinned_included` と `gather.pull_facts`（版上げの PR に含まれる各 PR の最新の CI の結果を取得し、対象の PR と検査の結果を PR の本文に貼れる形で出力する） |
| `record` | 会話のセッション | `record.write`（含めた PR の各々へリリース記録を書く。本番ブランチへのマージの後）。`--version` は `record_unversioned.write_unversioned`（バージョンの無いリリース記録を届け先ごとに確かめて書く）、`--correct-targets` は `record_unversioned.correct_targets` |
| `record-acceptance` | 会話のセッション | `acceptance_record.record_acceptance`（手で置いたリリース記録に、リリースの対応の記録を記録の PR へ 1 回足す。#4735） |
| `verification-record` | 会話のセッション | `record.write_verification`（リリース後テストの記録を、リリース記録と同じ PR へ書く。リリースの PR なら記録を持つ PR を示して止まる） |
| `records` | 会話のセッション | `record.read`（PR のリリース記録とリリース後テストの記録を読む）。`--version` などを渡すと `record_read.read_release`（閉じる手順の読み取り）、`--pr-body-only` は `record_read.pr_body_only`、`--landed` は `record.release_holders` |
| `publish` | workflow | `tagging`（タグと GitHub Release。本文は版上げの PR の変更点） |
| `notes-check` | 会話のセッション | `Publisher.locate`（Release の本文へ入れる文を、公開と同じ伏せ字の規則で確かめる。何も書かない。#4882） |

`assemble`・`materials`・`publish` は、メインディレクトリのブランチ戦略の設定（リリースの形・バージョンの保存先・名前の書式・
リリース方式）と、メインディレクトリの `.ndf/worktree.json` の `remote`（リモート名。1 回の実行で 1 度だけ求める）で動く。
`assemble`・`materials` はどちらもメインディレクトリの HEAD のコミットに記録されたものを読む（作業中の変更を使わない）。
| `sync-base` | 会話のセッション | `verify.sync_base`（メインディレクトリのベースブランチをそろえる） |
| `config-snapshot`・`config-check` | 会話のセッション | `verify.snapshot`（利用者の設定のスナップショットと比べ） |
| `cleanup` | 会話のセッション | `cleanup.sweep`（マージしたブランチの worktree を外す） |
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

from ndf import cli
from ndf.adapters import git as git_mod
from ndf.adapters import github as github_mod
from ndf.adapters import publish as publish_mod
from ndf.adapters.github import GitHub
from ndf.contracts import result, worker_kinds
from ndf.core import branch_strategy, places, release_config, requirements_history
from ndf.core.requirements_decide import RequirementsError
from ndf.domains.release import (
    acceptance_ensure,
    acceptance_record,
    acceptance_record_decide,
    assemble,
    assemble_notice,
    bundle_landed,
    cleanup,
    cli_args,
    forms_decide,
    gather,
    materials_decide,
    names_decide,
    notes,
    notes_decide,
    notes_report,
    pull_pins,
    record,
    record_decide,
    record_read,
    record_unversioned,
    sync_decide,
    tagging,
    units,
    user_config_decide,
    verify,
    version_decide,
)
from ndf.domains.release import ndf_settings as decl_mod
from ndf.domains.release import plugins as plugins_mod, version_store as store_mod

# 結果 JSON の tool の名前はサブコマンドの名前（SSOT は `cli.COMMANDS`）
TOOL = cli.tool_of(__name__)


def _inside_git(args: argparse.Namespace) -> bool:
    """`--root` が git の中か。"""
    try:
        places.common_dir(Path(args.root))
    except places.PlaceError:  # noqa: NDF401 外部コマンド: git の外はメインディレクトリが無いので False
        return False
    return True


def _main_dir(args: argparse.Namespace) -> Path:
    """メインディレクトリ（作業場所の設定は PR の変更でマージの主体・方式を差し替えられるため読まない）。
    git の外ならメインディレクトリを持たないので `--root`。git の中で求められなければ `PlaceError`。"""
    root = Path(args.root)
    return places.main_dir(root) if _inside_git(args) else root


def _strategy(args: argparse.Namespace) -> branch_strategy.Strategy:
    """メインディレクトリのブランチ戦略の設定。"""
    return branch_strategy.load(_main_dir(args))


def _committed_strategy(args: argparse.Namespace) -> branch_strategy.Strategy:
    """メインディレクトリの HEAD のコミットのブランチ戦略の設定（`assemble`・`materials` が使う）。

    リリース方式・ブランチとタグの命名・バージョンの保存先は、作られる版上げの PR と承認資料を決めるので、利用者が編集中の未コミットの
    設定を読まない。同じコミットから打てば、同じ PR と資料になる（PR 4854 の r5-5）。git の外では `--root` のファイルを読む。"""
    if not _inside_git(args):
        return branch_strategy.load(Path(args.root))
    return branch_strategy.load_at_commit(git_mod.Git(_main_dir(args)), "HEAD")


def _remote_name(args: argparse.Namespace) -> str:
    """メインディレクトリの設定のリモート名（#3615 の決定 9）。"""
    return git_mod.remote_of(_main_dir(args))


def _committed_remote(args: argparse.Namespace) -> str:
    """メインディレクトリの HEAD のコミットの `.ndf/worktree.json` のリモート名（`assemble`・`materials` が使う）。

    送り先は作業中の設定でなく、同じコミットに記録した設定から決める（PR 4854 の t4731591604）。git の外では `--root` の
    ファイルを読む。"""
    if not _inside_git(args):
        return git_mod.remote_of(Path(args.root))
    return git_mod.remote_at_commit(git_mod.Git(_main_dir(args)), "HEAD")


def _hub(args: argparse.Namespace, remote: str | None = None) -> GitHub:
    """GitHub のリポジトリ（`--repo` が無ければリモートの URL から。`remote` を渡せば設定を読み直さずにその名前を使う）。"""
    repo = args.repo if args.repo else git_mod.Git(Path(args.root)).remote_repo(remote)
    return GitHub(repo, github_mod.client())


def _target(args: argparse.Namespace, remote: str) -> assemble.Target:
    return assemble.Target(args.channel, args.level, args.base, args.production, remote, args.plugin, tuple(args.units), args.target_pr)


def cmd_assemble(args: argparse.Namespace) -> dict:
    # 設定の誤りは、GitHub の認証より先に返す
    strategy = _committed_strategy(args)
    remote = _committed_remote(args)
    hub = _hub(args, remote)
    # 送る前に push の送り先が PR を作るリポジトリかを確かめる（PR 4854 の t4731591604）
    target = dataclasses.replace(_target(args, remote), push_repo=hub.repo, prs=tuple(args.prs))
    try:
        built = assemble.assemble(Path(args.root), hub, target, strategy)
    except (
        pull_pins.HeadsMoved
    ) as exc:  # スプリントの PR の HEAD が動いた。PR は作っていない。耐久ワークフローが `returned` を書く（#5119 の I2）
        return result.stopped(TOOL, "precondition", str(exc), outputs={"moved": exc.moved})
    except assemble.BodyUnwritten as exc:  # PR は作った。番号を返し、materials --pr で資料を作り直す（#4795）
        return result.stopped(TOOL, "refused" if exc.refused else "unknown", str(exc), outputs={"pr": exc.pr})
    assemble_notice.notice_made(built)
    return assembled(built)


def assembled(built: assemble.Built) -> dict:
    """組み立ての結果。URL は要約に載せる（`outputs` はコントラクトの閉じた語彙で、`url` を持たない）。"""
    outputs: dict[str, Any] = {"pr": built.pr, "branch": built.branch, "bumped": built.bumped, "bundled": list(built.bundled)}
    if built.version is not None:  # バージョンを上げないまとめの PR（上げるユニットが無い）は載せない
        outputs["product_version"] = built.version
    return result.result(
        TOOL, result.OK, f"{built.branch} の PR #{built.pr} を作った: {built.url}", materials_decide.items(built.facts), outputs=outputs
    )


def cmd_materials(args: argparse.Namespace) -> dict:
    remote = _committed_remote(args)
    facts = assemble.collect(Path(args.root), _hub(args, remote), _target(args, remote), _committed_strategy(args))
    text = materials_decide.render(facts)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return result.result(TOOL, result.OK, "版上げの PR の本文を組んだ", materials_decide.items(facts), presentation_path=args.out)


def cmd_notes(args: argparse.Namespace) -> dict:
    """変更点を組み直す。コミットを足した後に本文を書けなければ `github` で止まり、`outputs` は成功したときと同じ値を持つ。"""
    hub = _hub(args)
    try:
        got = notes.rebuild(hub, _strategy(args), args.pr, publish_mod.Publisher(hub))
    except notes.BodyUnwritten as exc:
        return notes_report.body_unwritten(TOOL, exc)
    return notes_report.rebuilt(TOOL, args.pr, got)


def cmd_pull_checks(args: argparse.Namespace) -> dict:
    hub, strategy = _hub(args), _strategy(args)
    formats = names_decide.formats_of(strategy.section["release"])
    numbers = record.pinned_included(hub, args.pr, strategy.production, formats)
    pulls = tuple(gather.pull_facts(hub, numbers))
    missing = sorted(set(numbers) - {p.number for p in pulls})
    if missing:
        return result.stopped(TOOL, "precondition", f"CI の結果を読めない PR がある: {', '.join(f'#{n}' for n in missing)}")
    print("\n".join(materials_decide.pull_sections(pulls)))
    return result.result(TOOL, result.OK, f"#{args.pr} の含む PR {len(pulls)} 件の CI の結果を読んだ", materials_decide.pull_items(pulls))


def _check_correction(args: argparse.Namespace, none_store: bool) -> None:
    """`--correct-targets` の引数の規則を確かめる。誤りは `RecordError`。"""
    if not none_store:
        raise record.RecordError("--correct-targets はバージョンの保存先が none のリポジトリでだけ受ける")
    if args.version is None or not args.target or not args.reason:
        raise record.RecordError("--correct-targets には --version・--target（1 つ以上）・--reason が要る")
    if args.environment or args.observed:
        raise record.RecordError("--correct-targets は --environment と --observed を受けない")


def _record_args(args: argparse.Namespace, strategy: branch_strategy.Strategy) -> record_unversioned.Unversioned | None:
    """確かめ 0。`record` の引数の組。バージョンの無いリリース記録の引数なら `Unversioned`（`tip` は呼び手が埋める）、
    今の記録（バージョン番号を持つリポジトリ）なら None。`--correct-targets` は訂正の引数の規則で確かめて None。誤りは `RecordError`。"""
    none_store = not strategy.has_version_number
    if args.correct_targets:
        _check_correction(args, none_store)
        return None
    if args.reason is not None:
        raise record.RecordError("--reason は --correct-targets と一緒にだけ渡す")
    if args.version is None and not args.environment and not args.target and not args.observed:
        return None
    if not none_store:
        raise record.RecordError("バージョンの保存先が none でないリポジトリでは --version・--environment・--target・--observed を渡さない")
    if args.version is None or not args.environment:
        raise record.RecordError("--version と --environment（1 つ以上）はそろえて渡す")
    # `--target` の要否は、同じ値の記録の push の時点の設定でも決まる（設定を外した後の打ち直し）ので確かめ 3 で確かめる
    environments = tuple(dict.fromkeys(args.environment))
    return record_unversioned.Unversioned(args.version, environments, tuple(args.target), frozenset(args.observed), args.production_sha, "")


def _hands(args: argparse.Namespace, hub: GitHub) -> record_unversioned.Hands:
    return record_unversioned.Hands(git_mod.Git(Path(args.root)), acceptance_ensure.issue_source_of(_main_dir(args), hub))


def _unversioned_result(args: argparse.Namespace, strategy: branch_strategy.Strategy, given: record_unversioned.Unversioned) -> dict:
    """`record --version` の結果（設計書の「`record` の終わり方」の表）。"""
    remote = _remote_name(args)
    given = given._replace(tip=f"refs/remotes/{remote}/{args.production}")
    try:
        got = record_unversioned.write_unversioned(
            hub := _hub(args, remote), _hands(args, hub), args.pr, args.production, strategy.section["release"], given
        )
    except record_unversioned.CommentLeft as exc:
        kind = "infra_wait" if exc.retry_after is not None else "unknown"
        return result.stopped(TOOL, kind, str(exc), retry_after=exc.retry_after, items=[{"kind": "comment", "url": u} for u in exc.urls])
    outputs = {
        "product_version": got.record.version,
        "included": list(got.record.included),
        "targets": list(got.record.targets if got.record.targets is not None else ()),
        "recorded": list(got.recorded),
        "kept": list(got.kept),
        "failed": got.failed,
        "pending": got.pending,
        "complete": got.complete,
        "missing": list(got.missing),
    }
    items = sorted({(w.number, w.result) for w in got.written})
    rows = [{"kind": "pull", "number": n, "result": r} for n, r in items]
    rows += [
        {"kind": worker_kinds.DELIVERY, "name": e, "result": state, "reason": why}
        for state, by in (("failed", got.failed), ("pending", got.pending))
        for e, why in by.items()
    ]
    put_off = [got.deferred] if got.deferred is not None else []
    rows = acceptance_ensure.with_deferred(rows, put_off)
    if got.recorded or got.kept:
        detail = f"値 {given.version} のリリース記録を書いた（書いた届け先 {record_decide.listed_names(got.recorded)}・既にあった届け先 {record_decide.listed_names(got.kept)}）{acceptance_ensure.deferred_note(put_off)}"
        return result.result(TOOL, result.OK, detail, rows, outputs=outputs)
    if got.failed:
        return result.stopped(
            TOOL,
            "refused",
            f"CD の結果が失敗した届け先がある（{record_decide.listed_names(tuple(got.failed))}）。何も書いていない",
            items=rows,
            outputs=outputs,
        )
    detail = f"どの届け先も反映を確かめられなかった（{record_decide.listed_names(tuple(got.pending))}）。結果が確定してから打ち直す"
    return result.stopped(TOOL, "precondition", detail, items=rows, outputs=outputs)


def cmd_record(args: argparse.Namespace) -> dict:
    strategy = _strategy(args)
    given = _record_args(args, strategy)
    if args.correct_targets:
        hub = _hub(args)
        fix = (args.version, tuple(args.target), args.reason, args.production_sha)
        url = record_unversioned.correct_targets(hub, _hands(args, hub), args.pr, args.production, strategy.section["release"], fix)
        return result.result(TOOL, result.OK, f"値 {args.version} の対象の一覧を {', '.join(sorted(set(args.target)))} へ訂正した: {url}")
    if given is not None:
        return _unversioned_result(args, strategy, given)
    formats = names_decide.formats_of(strategy.section["release"])
    source = acceptance_ensure.issue_source_of(_main_dir(args), hub := _hub(args))
    made, written, put_off = record.write(hub, args.pr, args.production, source, formats, args.production_sha)
    count = sum(1 for w in written if w.result == record.WRITTEN)
    outputs = {"product_version": made.version, "included": list(made.included)}
    detail = f"v{made.version} のリリース記録を {count} 件書いた（含めた PR {len(written)} 本。既にあった {len(written) - count} 本）"
    items = acceptance_ensure.with_deferred([w.item() for w in written], put_off)
    return result.result(TOOL, result.OK, detail + acceptance_ensure.deferred_note(put_off), items, outputs=outputs)


def _release_reader(args: argparse.Namespace, repo: str) -> acceptance_record.ReadDocs:
    """本番へ入れた要求仕様書を `--root` の作業場所の git で読む関数（訂正の読み比べに使う。要求仕様書の失敗は `precondition`）。"""

    def read(m: acceptance_record_decide.AcceptanceMap, numbers: frozenset[int]) -> list[Any]:
        git = git_mod.Git(Path(args.root))
        try:
            return requirements_history.release_docs(
                git, _remote_name(args), m.as_json(), numbers, repo, acceptance_record_decide.oldest_base(m)
            )
        except RequirementsError as exc:
            raise acceptance_record_decide.AcceptanceError(f"本番へ入れた要求仕様書を読めない: {exc.detail}") from None

    return read


def cmd_record_acceptance(args: argparse.Namespace) -> dict:
    given = acceptance_record.given_of(args)
    hub = _hub(args)
    source = acceptance_ensure.issue_source_of(_main_dir(args), hub)
    reader = _release_reader(args, hub.repo)
    state, made, url = acceptance_record.record_acceptance(hub, given, record.require_trusted_writer, source, reader)
    issues = acceptance_record_decide.map_issues(made)
    items: list[dict[str, Any]] = [{"kind": "pull", "number": given.pr, "result": state}]
    if url:
        items.append({"kind": "comment", "url": url})
        what = "対応の記録の訂正" if given.reason is not None else "対応の記録"
        detail = f"#{given.pr} へ値 {given.version} の{what}を書いた（Issue {len(issues)} 件・含めた PR {len(made.runs)} 本）"
    else:
        detail = f"#{given.pr} に値 {given.version} の有効な対応の記録が既にあり、書かなかった"
    return result.result(TOOL, result.OK, detail, items)


def cmd_verification_record(args: argparse.Namespace) -> dict:
    payload = json.loads(Path(args.record).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise record.RecordError(f"{args.record} はオブジェクトの JSON でない")
    targets = None
    if args.records is not None:
        try:
            targets = acceptance_record.saved_targets(args.records)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return result.stopped(
                TOOL, "precondition", f"--records の {args.records} を読めない: {exc}。release-steps records から打ち直す"
            )
        if targets is None:
            return result.stopped(
                TOOL, "precondition", f"--records の {args.records} に acceptance_targets が無い（対応の記録が無い値は渡さない）"
            )
    try:
        url = record.write_verification(_hub(args), args.pr, payload, lambda: _release_names(args), _unversioned_store(args), targets)
    except (record.RecordElsewhere, record.RetestWithoutReason, record.RecordsRequired) as exc:
        return result.stopped(TOOL, "precondition", str(exc), items=exc.items)
    return result.result(TOOL, result.OK, f"#{args.pr} へリリース後テストの記録を書いた: {url}")


def _unversioned_store(args: argparse.Namespace) -> bool:
    """バージョン番号を持たないリポジトリ（`version_store.kind` が none）か。設定が読めなければ偽（今の確かめで書く）。"""
    return branch_strategy.without_version_number(lambda: _strategy(args))


def _release_names(args: argparse.Namespace) -> tuple[str | None, names_decide.NameFormats]:
    """ブランチ戦略の設定の本番ブランチと名前の書式（`cmd_record` と同じ読み方）。設定が読めなければ `(None, 既定の書式)`
    （記録を持つ PR を探さずに止まる。#3852）。"""
    try:
        strategy = _strategy(args)
    except branch_strategy.StrategyError:  # 設定が無い・壊れているリポジトリでも、止まる文に理由を載せて返す
        return record._no_names()
    return strategy.production, names_decide.formats_of(strategy.section["release"])


def _records_landed(args: argparse.Namespace) -> dict:
    """本番へマージした版上げの PR の、バージョン・含めた PR・記録を持つ PR（#4304）。まとめの PR（#5119）はバージョンだけ（`bundle`）。"""
    strategy = _strategy(args)
    pull = (hub := _hub(args)).pull(args.pr)
    if branch_strategy.is_bundle_branch(pull.head_ref):
        return bundle_landed.result_of(TOOL, Path(args.root), strategy, hub, pull)
    formats = names_decide.formats_of(strategy.section["release"])
    # 種別の判定で読んだ PR を渡し、同じ PR を読み直さない
    version, included, holders = record.release_holders(hub, args.pr, strategy.production, formats, pull)
    detail = f"#{args.pr} の含めた PR {len(included)} 本のうち {len(holders)} 本が v{version} のリリース記録を持つ"
    return result.result(TOOL, result.OK, detail, outputs={"version": version, "included": list(included), "holders": list(holders)})


def cmd_records(args: argparse.Namespace) -> dict:
    select = record_read.Selection(args.version, args.release, args.unit)
    reads_release = select != record_read.Selection(None, None, None) or args.bodies or args.issues is not None
    if args.landed:
        if reads_release or args.pr_body_only or args.merged_commit:
            raise record.RecordError("--landed はほかの読み取りのオプション（--version・--bodies・--pr-body-only など）と一緒に渡さない")
        return _records_landed(args)
    if args.pr_body_only:
        if reads_release:
            raise record.RecordError("--pr-body-only は --version・--release・--unit・--bodies・--issues と一緒に渡さない")
        outputs = record_read.pr_body_only(_hub(args), args.pr, args.merged_commit)
        return result.result(TOOL, result.OK, f"#{args.pr} の本文を読んだ（リリース記録は選ばない）", outputs=outputs)
    if args.merged_commit:
        raise record.RecordError("--merged-commit は --pr-body-only と一緒に渡す")
    if reads_release:
        ensure = acceptance_ensure.ensure_of(_main_dir(args), hub := _hub(args))
        outputs = record_read.read_release(hub, args.pr, select, args.bodies, args.issues, ensure)
        version = outputs["release"]["version"] if outputs["release"] else "無し"
        checks = len(outputs["verifications"])
        detail = f"#{args.pr} の今回のリリースのリリース記録（値 {version}）とリリース後テストの記録 {checks} 件を読んだ"
        return result.result(TOOL, result.OK, detail, outputs=outputs)
    got = record.read(_hub(args), args.pr)
    outputs = {"release": got.release.as_json() if got.release else None, "verifications": list(got.verifications)}
    version = got.release.version if got.release else "無し"
    detail = f"#{args.pr} のリリース記録（バージョン {version}）とリリース後テストの記録 {len(got.verifications)} 件を読んだ"
    return result.result(TOOL, result.OK, detail, outputs=outputs)


def cmd_publish(args: argparse.Namespace) -> dict:
    strategy = _strategy(args)
    if not tagging.makes_tags(strategy) and not args.since:  # 前のコミットはそのコミットの設定で決める（PR 5197 の r2-6）
        return result.stopped(TOOL, "not_applicable", "設定の release.tag が null で、タグと GitHub Release を作らない")
    try:
        made = tagging.publish(Path(args.root), _hub(args), args.revision, strategy, args.since)
    except tagging.PublishStopped as exc:
        return notes_report.publish_stopped(TOOL, exc)
    return result.result(TOOL, result.OK, f"タグと GitHub Release を {notes_report.created_count(made)} 件作った", [m.item() for m in made])


def cmd_notes_check(args: argparse.Namespace) -> dict:
    return notes_report.redaction_checked(TOOL, publish_mod.Publisher(_hub(args)).locate(Path(args.file).read_text(encoding="utf-8")))


def cmd_sync_base(args: argparse.Namespace) -> dict:
    plan = verify.sync_base(Path(args.main_dir), args.base)
    if plan.action == sync_decide.STOP:
        detail = f"メインディレクトリの変更がマージする差分と重なり、origin と中身が違う: {', '.join(plan.paths)}"
        return result.stopped(TOOL, "precondition", detail, items=[{"kind": "path", "path": p} for p in plan.paths])
    return result.result(TOOL, result.OK, f"{args.base} を origin へそろえた（{plan.action}）", outputs={"action": plan.action})


def cmd_config_snapshot(args: argparse.Namespace) -> dict:
    snap = verify.snapshot()
    Path(args.out).write_text(
        json.dumps({"items": snap.items, "unreadable": list(snap.unreadable)}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result.result(TOOL, result.OK, f"利用者の設定のスナップショットを取った（{len(snap.items)} 件）", warnings=list(snap.unreadable))


def cmd_config_check(args: argparse.Namespace) -> dict:
    before = json.loads(Path(args.before).read_text(encoding="utf-8"))["items"]
    lines = user_config_decide.diff(before, verify.snapshot().items)
    if lines:
        return result.stopped(
            TOOL,
            "check_failed",
            f"利用者の設定ディレクトリが変わった（{len(lines)} 件）",
            items=[{"kind": "config", "change": x} for x in lines],
        )
    return result.result(TOOL, result.OK, "利用者の設定ディレクトリは変わっていない")


def cmd_cleanup(args: argparse.Namespace) -> dict:
    repo_git = git_mod.Git(Path(args.root))
    swept = cleanup.sweep(repo_git.worktrees(), args.branch, cleanup.git_remover(repo_git))
    items = [{"kind": "worktree", "path": str(p), "result": "removed"} for p in swept.removed]
    items += [{"kind": "worktree", "path": str(p), "result": "kept", "reason": why} for p, why in swept.kept]
    return result.result(
        TOOL,
        result.OK,
        f"worktree を {len(swept.removed)} 件外した（残した {len(swept.kept)} 件）",
        items,
        warnings=[f"{p}: {w}" for p, w in swept.kept],
    )


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--root", default=".", help="リポジトリの根")
    p.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば origin")


def _pr(p: argparse.ArgumentParser) -> None:
    p.add_argument("--pr", type=int, required=True)


def _materials_out(p: argparse.ArgumentParser) -> None:
    p.add_argument("--out", help="本文を書くファイル（省けば標準出力）")


def _production(p: argparse.ArgumentParser) -> None:
    p.add_argument("--production", required=True)


def _production_sha(p: argparse.ArgumentParser) -> None:
    p.add_argument("--production-sha", help="本番へ入れたコミット（strict の squash で閉じた PR の記録に要る）")


def _revision(p: argparse.ArgumentParser) -> None:
    p.add_argument("--revision", required=True)
    p.add_argument("--since", help="前の push の先頭。祖先なら --revision までの first-parent のコミットを古い順にすべて公開する")


def _unversioned(p: argparse.ArgumentParser) -> None:
    p.add_argument("--version", help="出したものを指す値（例 'main abc1234'。バージョンの保存先が none のリポジトリだけ）")
    p.add_argument("--environment", action="append", default=[], help="反映を確かめた届け先（繰り返せる。--version と一緒に）")
    p.add_argument(
        "--target", action="append", default=[], help="今回の対象の届け先（push の時点に届け先の設定が無いときだけ。繰り返せる）"
    )
    p.add_argument(
        "--observed", action="append", default=[], help="CD が未完了なら実環境の確認（設定の observe）で確かめる届け先（繰り返せる）"
    )
    p.add_argument("--correct-targets", action="store_true", help="値の対象の一覧を --target の集合へ訂正する（--reason が要る）")
    p.add_argument("--reason", help="対象の一覧を訂正する理由（--correct-targets と一緒に）")


def _verification(p: argparse.ArgumentParser) -> None:
    p.add_argument("--record", required=True, help="リリース後テストの記録の JSON（スキーマ release-verification）")
    p.add_argument(
        "--records",
        help="直前に保存した release-steps records の出力のファイル。行の target に確認対象のハッシュ値を書く（対応の記録がある値で必須）",
    )


def _records_selection(p: argparse.ArgumentParser) -> None:
    record_read.add_selection(p)
    p.add_argument("--bodies", action="store_true", help="代表のリリース記録の含めた PR の本文と、書き手を信用するかも返す")
    p.add_argument("--issues", type=int, nargs="+", help="テストする組（to_test）を作る課題の番号。渡すと含めた PR の本文を読まない")
    p.add_argument(
        "--pr-body-only", action="store_true", help="リリース記録を選ばず、--pr の PR の本文だけを返す（デプロイを飛ばした経路）"
    )
    p.add_argument("--merged-commit", action="store_true", help="--pr-body-only で本文を PR として読み、マージのコミットも返す")
    p.add_argument(
        "--landed",
        action="store_true",
        help="--pr を本番へマージした版上げの PR として読み、バージョン・含めた PR・そのバージョンのリリース記録を持つ PR を返す",
    )


# サブコマンドのハンドラー → 引数を足す関数（並びは足す順。どのサブコマンドにも先に `_common` を足す）
ARGS: dict[Callable[[argparse.Namespace], dict], tuple[Callable[[argparse.ArgumentParser], None], ...]] = {
    cmd_assemble: (cli_args.target_args, cli_args.prs_arg),
    cmd_materials: (cli_args.target_args, _materials_out),
    cmd_notes: (_pr,),
    cmd_pull_checks: (_pr,),
    cmd_record: (_pr, _production, _production_sha, _unversioned),
    cmd_record_acceptance: (_pr, acceptance_record.add_record_acceptance),
    cmd_verification_record: (_pr, _verification),
    cmd_records: (_pr, _records_selection),
    cmd_publish: (_revision,),
    cmd_notes_check: (cli_args.notes_file,),
    cmd_sync_base: (cli_args.main_dir_arg, cli_args.base_arg),
    cmd_config_snapshot: (cli_args.snapshot_out,),
    cmd_config_check: (cli_args.before,),
    cmd_cleanup: (cli_args.branch_arg,),
}

# サブコマンドの名前 → ハンドラー。名前はハンドラーの名前（`cmd_<名前>` の `_` を `-` にしたもの）から作り、写さない
HANDLERS = {f.__name__.removeprefix("cmd_").replace("_", "-"): f for f in ARGS}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ndf release-steps", description="リリース（段階ごとのモジュール）")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, handler in HANDLERS.items():
        p = sub.add_parser(name)
        _common(p)
        for add in ARGS[handler]:
            add(p)
    return parser


# 停止理由の種類（例外 → 種類）
_ERRORS: tuple[tuple[type[Exception], str], ...] = (
    (assemble.NothingToRelease, "not_applicable"),
    (assemble.NoReleasePr, "not_applicable"),
    (forms_decide.FormUnsupported, "precondition"),
    (store_mod.StoreError, "precondition"),
    (units.UnitsError, "precondition"),
    (tagging.TagMoved, "refused"),
    (assemble.TooLong, "limit"),
    (notes_decide.NotesError, "precondition"),
    (publish_mod.SteadySecret, "precondition"),
    (assemble.AssembleError, "precondition"),
    (assemble.ReleaseOpen, "refused"),
    (assemble.PullUnsettled, "refused"),
    (branch_strategy.StrategyError, "precondition"),
    (record.NotReleased, "not_applicable"),
    (record.RecordError, "precondition"),
    (acceptance_record_decide.AcceptanceError, "precondition"),
    (record_decide.UnreadableRecord, "invalid"),
    (decl_mod.NdfSettingsError, "precondition"),
    (decl_mod.StepFailed, "check_failed"),
    (plugins_mod.PluginsError, "precondition"),
    (version_decide.VersionError, "precondition"),
    (git_mod.GitError, "precondition"),
    (places.PlaceError, "precondition"),
)


def _stopped_of(exc: Exception, command: Optional[str] = None) -> dict:
    """例外を停止の結果にする。`command` はサブコマンドの名前（GitHub の誤りの種類を決める）。"""
    if isinstance(exc, release_config.PairMoved):  # 照会の間に PR が更新された。打ち直すと新しい ref と SHA で読む（#4795）
        return result.stopped(TOOL, "refused", str(exc))
    if isinstance(exc, github_mod.GitHubError):
        # GitHub の誤りを停止の種類 `github` で返すサブコマンド（何も書かずに止まり、打ち直せる。#4882）
        if command in ("assemble", "notes"):
            return result.stopped(TOOL, "github", str(exc), retry_after=exc.retry_after)
        kind = "infra_wait" if exc.retry_after is not None else "unknown"
        return result.stopped(TOOL, kind, str(exc), retry_after=exc.retry_after)
    if isinstance(exc, assemble.TooLong):
        return result.stopped(TOOL, "limit", str(exc), items=exc.items, outputs={"excess": exc.excess})
    if isinstance(exc, acceptance_record_decide.AcceptanceError):
        return result.stopped(TOOL, "precondition", str(exc), next=exc.command)
    kind = next(k for t, k in _ERRORS if isinstance(exc, t))
    return result.stopped(TOOL, kind, str(exc))


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        out = HANDLERS[args.command](args)
    except (github_mod.GitHubError, *(t for t, _k in _ERRORS)) as exc:
        out = _stopped_of(exc, args.command)
    return result.emit(out)
