"""サブコマンド `ndf release-steps` のエントリポイント。引数と結果 JSON だけを持ち、処理は段階ごとのモジュールが持つ。

| サブコマンド | 打つもの | 段階のモジュール |
| --- | --- | --- |
| `assemble` | workflow | `assemble`（ブランチの組み立てと PR） |
| `materials` | 会話のセッション・workflow | `assemble.collect`（ブランチを作らずに承認資料を組む） |
| `present` | 会話のセッション | `trail.present`（承認資料の提示。承認ゲート） |
| `answer` | 会話のセッション | `trail.answer`（回答を証跡に書き、届いたかを確かめる） |
| `approval-check` | workflow | `trail.check`（証跡の判定を commit status へ） |
| `approval-state` | 会話のセッション | `land.approval_state`（`merge` と同じ承認の条件の判定を読むだけ） |
| `notes` | 会話のセッション | `notes.rebuild`（版上げの PR を閉じずに、本文の変更点を含む PR の本文から組み直す。#4882） |
| `pull-checks` | 会話のセッション | `record.pinned_included` と `gather.pull_facts`（版上げの PR に含まれる各 PR の最新の CI の結果を取得し、対象の PR と検査の結果を承認資料に貼れる形で出力する） |
| `merge` | workflow | `land`（証跡の後に、ブランチ戦略の設定の主体と方式で入れ、要ればベースブランチへ戻す PR） |
| `record` | workflow | `record.write`（含めた PR の各々へリリース記録を書く。本番ブランチへのマージの後）。`--version` は `record_unversioned.write_unversioned`（バージョンの無いリリース記録を届け先ごとに確かめて書く）、`--correct-targets` は `record_unversioned.correct_targets` |
| `verification-record` | 会話のセッション | `record.write_verification`（リリース後テストの記録を、リリース記録と同じ PR へ書く。リリースの PR なら記録を持つ PR を示して止まる） |
| `records` | 会話のセッション | `record.read`（PR のリリース記録とリリース後テストの記録を読む）。`--version` などを渡すと `record_read.read_release`（閉じる手順の読み取り）、`--pr-body-only` は `record_read.pr_body_only` |
| `publish` | workflow | `tagging`（タグと GitHub Release。本文は版上げの PR の変更点） |
| `notes-check` | 会話のセッション | `Publisher.locate`（Release の本文へ入れる文を、公開と同じ伏せ字の規則で確かめる。何も書かない。#4882） |

`assemble`・`materials`・`publish` は、メインディレクトリのブランチ戦略の設定（リリースの形・バージョンの保存先・名前の書式・
リリース方式）と、メインディレクトリの `.ndf/worktree.json` の `remote`（リモート名。1 回の実行で 1 度だけ求める）で動く。
| `sync-base` | 会話のセッション | `verify.sync_base`（メインディレクトリのベースブランチをそろえる） |
| `config-snapshot`・`config-check` | 会話のセッション | `verify.snapshot`（利用者の設定のスナップショットと比べ） |
| `cleanup` | 会話のセッション | `cleanup.sweep`（マージしたブランチの worktree を外す） |
"""

from __future__ import annotations

import argparse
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
from ndf.core import branch_strategy, merge_approval
from ndf.domains.release import (
    approval_decide,
    assemble,
    cleanup,
    forms_decide,
    gather,
    land,
    materials_decide,
    names_decide,
    notes,
    notes_decide,
    record,
    record_decide,
    record_read,
    record_unversioned,
    route_decide,
    sync_decide,
    tagging,
    trail,
    units,
    user_config_decide,
    verify,
    version_decide,
)
from ndf.domains.release import ndf_settings as decl_mod
from ndf.domains.release import plugins as plugins_mod
from ndf.domains.release import version_store as store_mod

# 結果 JSON の tool の名前はサブコマンドの名前（SSOT は `cli.COMMANDS`）
TOOL = cli.tool_of(__name__)


def _cached_common_dir(args: argparse.Namespace) -> Optional[Path]:
    """`args` に置いた共通の git ディレクトリのうち、今の `--root` で解決した値（無ければ None）。"""
    cached = getattr(args, "_common_dir", None)
    return cached[1] if cached is not None and cached[0] == Path(args.root) else None


def _root_common_dir(args: argparse.Namespace) -> Optional[Path]:
    """`--root` の共通の git ディレクトリ（git の外なら None）。解決できた値は `--root` ごとに `args` に置いて使い回し、
    1 回の実行で設定・リモート名・リリース記録の共有の保存先を読むたびに git を起動し直さない。"""
    cached = _cached_common_dir(args)
    if cached is not None:
        return cached
    root = Path(args.root)
    try:
        common = git_mod.Git(root).common_dir()
    except git_mod.GitError:  # noqa: NDF401 外部コマンド: git の外はメインディレクトリが無いので None
        return None
    args._common_dir = (root, common)
    return common


def _main_dir(args: argparse.Namespace) -> Path:
    """メインディレクトリ（作業場所の設定は PR の変更でマージの主体・方式を差し替えられるため読まない）。
    git の外ならメインディレクトリを持たないので `--root`。"""
    common = _root_common_dir(args)
    return common.parent if common is not None else Path(args.root)


def _strategy(args: argparse.Namespace) -> branch_strategy.Strategy:
    """メインディレクトリのブランチ戦略の設定。"""
    return branch_strategy.load(_main_dir(args))


def _remote_name(args: argparse.Namespace) -> str:
    """メインディレクトリの設定のリモート名（#3615 の決定 9）。"""
    return git_mod.remote_of(_main_dir(args))


def _hub(args: argparse.Namespace, remote: str | None = None) -> GitHub:
    """GitHub のリポジトリ（`--repo` が無ければリモートの URL から。`remote` を渡せば設定を読み直さずにその名前を使う）。"""
    repo = args.repo if args.repo else git_mod.Git(Path(args.root)).remote_repo(remote)
    return GitHub(repo, github_mod.client())


def _target(args: argparse.Namespace, remote: str) -> assemble.Target:
    return assemble.Target(args.channel, args.level, args.base, args.production, remote, args.plugin, tuple(args.units), args.target_pr)


def cmd_assemble(args: argparse.Namespace) -> dict:
    # 設定の誤りは、GitHub の認証より先に返す
    strategy = _strategy(args)
    remote = _remote_name(args)
    return assembled(assemble.assemble(Path(args.root), _hub(args, remote), _target(args, remote), strategy))


def assembled(built: assemble.Built) -> dict:
    """組み立ての結果。URL は要約に載せる（`outputs` はコントラクトの閉じた語彙で、`url` を持たない）。"""
    outputs = {"pr": built.pr, "branch": built.branch, "product_version": built.version}
    return result.result(
        TOOL, result.OK, f"{built.branch} の PR #{built.pr} を作った: {built.url}", materials_decide.items(built.facts), outputs=outputs
    )


def cmd_materials(args: argparse.Namespace) -> dict:
    remote = _remote_name(args)
    facts = assemble.collect(Path(args.root), _hub(args, remote), _target(args, remote), _strategy(args))
    text = materials_decide.render(facts)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return result.result(TOOL, result.OK, "承認資料を組んだ", materials_decide.items(facts), presentation_path=args.out)


def cmd_present(args: argparse.Namespace) -> dict:
    writer = trail.trail_writer(_strategy(args), merged_by_human=False)
    if writer != trail.WRITER_ANSWER:
        # 証跡の書き手が回答の手順でなければ問わない（GitHub のレビューか人のマージが承認を持つ。#3671）
        return result.result(
            TOOL, result.OK, f"#{args.pr} の承認の証跡の書き手は {writer} で、承認ゲートで問わない", outputs={"writer": writer}
        )
    hub = _hub(args)
    material = Path(args.material).read_text(encoding="utf-8") if args.material else hub.pull(args.pr).body
    shown = trail.present(hub, args.pr, material)
    head, sha = shown.head, trail.material_digest(material)
    if not shown.asked:
        detail = f"#{args.pr}（{head[:12]}）には今の HEAD への回答が既にあり、質問を送らない: {shown.judgment.detail}"
        return result.result(TOOL, result.OK, detail, outputs={"head": head, "state": shown.judgment.state, "writer": writer})
    return result.result(
        TOOL,
        result.GATE,
        f"#{args.pr}（{head[:12]}）の承認資料を提示した。回答を待つ",
        routes=present_routes(args.pr, head, sha),
        outputs={"head": head},
    )


def present_routes(pr: int, head: str, material_sha256: str) -> dict:
    """回答ごとに打つ `answer`。担い手（`by`）は打つ側が埋める（`ask` はキーの名前で、打つ側が `--by <値>` を足す）。
    提示した資料の SHA-256 を固定する（利用者の回答は最新の提示の資料と照らす。#4446）。"""
    fixed = ("--presented", head, "--material-sha256", material_sha256)
    return {
        answer: result.command(TOOL, "answer", "--pr", str(pr), "--answer", answer, *fixed, ask=("by",))
        for answer in approval_decide.ANSWERS
    }


def cmd_answer(args: argparse.Namespace) -> dict:
    writer = trail.trail_writer(_strategy(args), merged_by_human=False)
    judgment = trail.answer(_hub(args), args.pr, args.answer, args.by, trail.Shown(args.presented, args.material_sha256), writer)
    return result.result(TOOL, result.OK, f"#{args.pr} の回答が証跡に届いた: {judgment.detail}", outputs={"state": judgment.state})


def cmd_approval_check(args: argparse.Namespace) -> dict:
    hub = _hub(args)
    pull = hub.pull(args.pr)
    if pull.base_ref != args.production:
        return result.stopped(TOOL, "not_applicable", f"#{args.pr} は本番ブランチ {args.production} 宛てでない（{pull.base_ref}）")
    strategy = _strategy(args)
    formats = names_decide.formats_of(strategy.section["release"])
    if strategy.release_strategy == "trunk" and not formats.is_release_branch(pull.head_ref):
        # trunk ではスプリントの PR も本番宛てになる。承認を取るのは版上げの PR（head がリリースブランチの書式）だけで、
        # ほかは証跡を読まず commit status も付けない（10 系の approval-check と同じ。#3672）
        detail = f"#{args.pr} は版上げの PR でない（head {pull.head_ref}。リリースブランチの書式 {formats.branch} に合わない）"
        return result.stopped(TOOL, "not_applicable", detail)
    got = trail.check(hub, args.pr)
    return result.result(
        TOOL, result.OK, f"#{args.pr} の承認の判定: {got.judgment.detail}", outputs={"state": got.judgment.state, "head": got.pull.head_sha}
    )


def cmd_approval_state(args: argparse.Namespace) -> dict:
    got = land.approval_state(_hub(args), _strategy(args), args.pr)
    outputs = {"state": got.judgment.state, "head": got.pull.head_sha}
    return result.result(TOOL, result.OK, f"#{args.pr} の承認の判定: {got.judgment.detail}", outputs=outputs)


def cmd_notes(args: argparse.Namespace) -> dict:
    """変更点を組み直す。コミットを足した後に本文を書けなければ `github` で止まり、`outputs` は成功したときと同じ値を持つ。"""
    hub = _hub(args)
    try:
        got = notes.rebuild(hub, _strategy(args), args.pr, publish_mod.Publisher(hub))
    except notes.BodyUnwritten as exc:
        detail = f"{exc}。{notes_decide.reset_notice(exc.approved)}" if exc.approved else str(exc)
        return result.stopped(TOOL, "github", detail, outputs={"changed": True, "head": exc.head, "approval_reset": exc.approval_reset})
    items = [{"kind": "unit", "name": n.unit, "version": n.version, "pulls": list(n.pulls), "notes_sha256": n.sha256} for n in got.notes]
    outputs = {"changed": got.changed, "head": got.head, "approval_reset": got.approval_reset}
    detail = (
        f"#{args.pr} の変更点を組み直した（{got.head[:12]}）"
        if got.changed
        else f"#{args.pr} の変更点は含む PR の本文と同じで、何も変えない"
    )
    if got.approved:
        detail = f"{detail}。{notes_decide.reset_notice(got.approved)}"
    return result.result(TOOL, result.OK, detail, items, outputs=outputs)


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


def cmd_merge(args: argparse.Namespace) -> dict:
    strategy = _strategy(args)
    done = land.Lander(_hub(args), strategy, args.budget).land(args.pr)
    route = route_decide.route_of(strategy)
    # 版上げの PR を作る設定だけが、本番へ入った後にリリース記録（record）を書く。workflow は `production_sha` があり
    # `records` が真のときだけ record を打つ（戻す PR で止まっても、本番へ入っていれば記録を書く）
    outputs: dict[str, Any] = {"records": route.release_pr and route.bump}
    if done.sync_pr is not None:
        outputs["sync_pr"] = done.sync_pr
    if done.production_sha is not None:
        outputs["production_sha"] = done.production_sha
    outputs["admin"] = done.admin
    if done.admin_record is not None:
        outputs["admin_record"] = done.admin_record
    detail = done.detail
    if done.record_error is not None:  # 本番は出ている。記録だけを打ち直しで書く（#3506 の決定 7）
        detail = f"{detail}。迂回の記録を書けなかった（本番は出ている）: {done.record_error}"
    if done.merged and done.kind is None and done.record_error is None:
        return result.result(TOOL, result.OK, detail, outputs=outputs)
    return result.stopped(TOOL, done.kind if done.kind else "unknown", detail, outputs=outputs)


def _record_args(args: argparse.Namespace, strategy: branch_strategy.Strategy) -> record_unversioned.Unversioned | None:
    """確かめ 0。`record` の引数の組。バージョンの無いリリース記録の引数なら `Unversioned`（`tip` は呼び手が埋める）、
    今の記録（バージョン番号を持つリポジトリ）なら None。`--correct-targets` は訂正の引数の規則で確かめて None。誤りは `RecordError`。"""
    none_store = not strategy.has_version_number
    if args.correct_targets:
        if not none_store:
            raise record.RecordError("--correct-targets はバージョンの保存先が none のリポジトリでだけ受ける")
        if args.version is None or not args.target or not args.reason:
            raise record.RecordError("--correct-targets には --version・--target（1 つ以上）・--reason が要る")
        if args.environment or args.observed:
            raise record.RecordError("--correct-targets は --environment と --observed を受けない")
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


def _hands(args: argparse.Namespace) -> record_unversioned.Hands:
    # 共通の git ディレクトリは、先に設定を読んだとき（`_strategy`）に解決した値を使い、git を起動し直さない
    return record_unversioned.Hands(git_mod.Git(Path(args.root)), common=_cached_common_dir(args))


def _unversioned_result(args: argparse.Namespace, strategy: branch_strategy.Strategy, given: record_unversioned.Unversioned) -> dict:
    """`record --version` の結果（設計書の「`record` の終わり方」の表）。"""
    remote = _remote_name(args)
    given = given._replace(tip=f"refs/remotes/{remote}/{args.production}")
    try:
        got = record_unversioned.write_unversioned(
            _hub(args, remote), _hands(args), args.pr, args.production, strategy.section["release"], given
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
    if got.recorded or got.kept:
        detail = f"値 {given.version} のリリース記録を書いた（書いた届け先 {record_decide.listed_names(got.recorded)}・既にあった届け先 {record_decide.listed_names(got.kept)}）"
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
        fix = (args.version, tuple(args.target), args.reason, args.production_sha)
        url = record_unversioned.correct_targets(_hub(args), _hands(args), args.pr, args.production, strategy.section["release"], fix)
        return result.result(TOOL, result.OK, f"値 {args.version} の対象の一覧を {', '.join(sorted(set(args.target)))} へ訂正した: {url}")
    if given is not None:
        return _unversioned_result(args, strategy, given)
    formats = names_decide.formats_of(strategy.section["release"])
    made, written = record.write(_hub(args), args.pr, args.production, formats, args.production_sha)
    count = sum(1 for w in written if w.result == record.WRITTEN)
    outputs = {"product_version": made.version, "included": list(made.included)}
    detail = f"v{made.version} のリリース記録を {count} 件書いた（含めた PR {len(written)} 本。既にあった {len(written) - count} 本）"
    return result.result(TOOL, result.OK, detail, [w.item() for w in written], outputs=outputs)


def cmd_verification_record(args: argparse.Namespace) -> dict:
    payload = json.loads(Path(args.record).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise record.RecordError(f"{args.record} はオブジェクトの JSON でない")
    try:
        url = record.write_verification(_hub(args), args.pr, payload, lambda: _release_names(args), _unversioned_store(args))
    except (record.RecordElsewhere, record.RetestWithoutReason) as exc:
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


def cmd_records(args: argparse.Namespace) -> dict:
    select = record_read.Selection(args.version, args.release, args.unit)
    reads_release = select != record_read.Selection(None, None, None) or args.bodies or args.issues is not None
    if args.pr_body_only:
        if reads_release:
            raise record.RecordError("--pr-body-only は --version・--release・--unit・--bodies・--issues と一緒に渡さない")
        outputs = record_read.pr_body_only(_hub(args), args.pr)
        return result.result(TOOL, result.OK, f"#{args.pr} の本文を読んだ（リリース記録は選ばない）", outputs=outputs)
    if reads_release:
        outputs = record_read.read_release(_hub(args), args.pr, select, args.bodies, args.issues)
        version = outputs["release"]["version"] if outputs["release"] else "無し"
        detail = (
            f"#{args.pr} の今回のリリースのリリース記録（値 {version}）とリリース後テストの記録 {len(outputs['verifications'])} 件を読んだ"
        )
        return result.result(TOOL, result.OK, detail, outputs=outputs)
    got = record.read(_hub(args), args.pr)
    outputs = {"release": got.release.as_json() if got.release else None, "verifications": list(got.verifications)}
    version = got.release.version if got.release else "無し"
    detail = f"#{args.pr} のリリース記録（バージョン {version}）とリリース後テストの記録 {len(got.verifications)} 件を読んだ"
    return result.result(TOOL, result.OK, detail, outputs=outputs)


def cmd_publish(args: argparse.Namespace) -> dict:
    strategy = _strategy(args)
    if not tagging.makes_tags(strategy):
        return result.stopped(TOOL, "not_applicable", "設定の release.tag が null で、タグと GitHub Release を作らない")
    try:
        made = tagging.publish(Path(args.root), _hub(args), args.revision, strategy, args.since)
    except tagging.PublishStopped as exc:
        return _publish_stopped(exc)
    return result.result(TOOL, result.OK, f"タグと GitHub Release を {_created_count(made)} 件作った", [m.item() for m in made])


def _created_count(made: list[tagging.Made]) -> int:
    return sum(1 for m in made if m.result == tagging.CREATED)


def _publish_stopped(exc: tagging.PublishStopped) -> dict:
    """公開の停止の結果（止まったコミット・作った件数・再実行の打ち方。伏せ字の当たりは値を出さない）。"""
    detail = (
        f"コミット {exc.revision} で公開を止めた（このコミットのタグと GitHub Release は作っていない。前のコミットで {_created_count(exc.made)} 件作った）: "
        f"{exc}。原因を直し、この公開を起動した workflow の実行を再実行する（`gh run rerun <実行の番号> --failed`。"
        "workflow_dispatch の step=publish は使わない）"
    )
    if exc.hits:
        detail += (
            "。当たった値が版上げの PR の本文にあるなら本文を直さず（コミットの値と合わなくなる）、release の手順の"
            "「止まったバージョンの変更点の届け方」に従う（書き写す文は `ndf release-steps notes-check` で確かめる）"
        )
    items = [m.item() for m in exc.made]
    items += [{"kind": "redacted", "unit": unit, "line": line, "rule": rule} for unit, line, rule in exc.hits]
    return result.stopped(TOOL, exc.kind, detail, items=items)


def cmd_notes_check(args: argparse.Namespace) -> dict:
    hits = publish_mod.Publisher(_hub(args)).locate(Path(args.file).read_text(encoding="utf-8"))
    if not hits:
        return result.result(TOOL, result.OK, "伏せ字の規則に当たる所は無い（秘密の環境変数の値は、打つ環境にあるものだけを調べた）")
    items = [{"kind": "redacted", "line": line, "rule": rule} for line, rule in hits]
    return result.stopped(TOOL, "precondition", f"伏せ字の規則に当たる所が {len(items)} 件ある。値を除いて打ち直す", items=items)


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


def _branches(p: argparse.ArgumentParser) -> None:
    p.add_argument("--base", required=True, help="ベースブランチ（設定 project.json の branch_strategy.branches.base）")
    p.add_argument("--production", required=True, help="本番ブランチ（設定 project.json の branch_strategy.branches.production）")


def _target_args(p: argparse.ArgumentParser) -> None:
    _branches(p)
    p.add_argument("--channel", choices=version_decide.CHANNELS, required=True)
    p.add_argument("--level", choices=version_decide.LEVELS, default="patch")
    p.add_argument("--plugin", help="ブランチの名前にバージョンを使う単位（省けば単位の順の先頭）")
    p.add_argument("--units", nargs="+", default=(), help="集めるスプリントブランチ（release_branch の設定で必須）")
    p.add_argument("--pr", dest="target_pr", type=int, help="本番の PR の番号（承認の対象が production_pr の設定で必須）")


def _pr(p: argparse.ArgumentParser) -> None:
    p.add_argument("--pr", type=int, required=True)


def _material(p: argparse.ArgumentParser) -> None:
    p.add_argument("--material", help="承認資料のファイル（省けば PR の本文）")


def _answer_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--answer", choices=approval_decide.ANSWERS, required=True)
    p.add_argument("--presented", required=True, help="提示した HEAD の SHA（present の outputs.head）")
    p.add_argument(
        "--material-sha256", help="回答した承認資料のファイル全体の SHA-256（--by user で必須。present の routes が固定する。#4446）"
    )
    p.add_argument(
        "--by",
        required=True,
        choices=merge_approval.BY_CHOICES,
        help="回答した担い手（利用者 user / MVV 判定 mvv。迂回は user だけを数える）",
    )


def _materials_out(p: argparse.ArgumentParser) -> None:
    p.add_argument("--out", help="承認資料を書くファイル（省けば標準出力）")


def _production(p: argparse.ArgumentParser) -> None:
    p.add_argument("--production", required=True)


def _production_sha(p: argparse.ArgumentParser) -> None:
    p.add_argument("--production-sha", help="本番へ入れたコミット（strict の squash で閉じた PR の記録に要る）")


def _budget(p: argparse.ArgumentParser) -> None:
    p.add_argument("--budget", type=float, required=True, help="必須のチェックを待つ秒")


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


def _records_selection(p: argparse.ArgumentParser) -> None:
    p.add_argument("--version", help="閉じるリリースの値（リリース記録の version）。渡した値の記録だけから代表とテストの記録を選ぶ")
    p.add_argument("--release", type=int, help="本番の PR の番号。渡すとその本番の PR の記録だけから選ぶ")
    p.add_argument("--unit", help="リリースの単位の名前（単位が 2 つ以上のリリース）。渡すとその単位の記録だけから選ぶ")
    p.add_argument("--bodies", action="store_true", help="代表のリリース記録の含めた PR の本文と、書き手を信用するかも返す")
    p.add_argument("--issues", type=int, nargs="+", help="テストする組（to_test）を作る課題の番号。渡すと含めた PR の本文を読まない")
    p.add_argument(
        "--pr-body-only", action="store_true", help="リリース記録を選ばず、--pr の PR の本文だけを返す（デプロイを飛ばした経路）"
    )


def _main_dir_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--main-dir", required=True)


def _base_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--base", required=True)


def _notes_file(p: argparse.ArgumentParser) -> None:
    p.add_argument("--file", required=True, help="調べる文のファイル")


def _snapshot_out(p: argparse.ArgumentParser) -> None:
    p.add_argument("--out", required=True)


def _before(p: argparse.ArgumentParser) -> None:
    p.add_argument("--before", required=True)


def _branch_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--branch", action="append", required=True)


# サブコマンドのハンドラー → 引数を足す関数（並びは足す順。どのサブコマンドにも先に `_common` を足す）
ARGS: dict[Callable[[argparse.Namespace], dict], tuple[Callable[[argparse.ArgumentParser], None], ...]] = {
    cmd_assemble: (_target_args,),
    cmd_materials: (_target_args, _materials_out),
    cmd_present: (_pr, _material),
    cmd_answer: (_pr, _answer_args),
    cmd_approval_check: (_pr, _production),
    cmd_approval_state: (_pr,),
    cmd_notes: (_pr,),
    cmd_pull_checks: (_pr,),
    cmd_merge: (_pr, _budget),
    cmd_record: (_pr, _production, _production_sha, _unversioned),
    cmd_verification_record: (_pr, _verification),
    cmd_records: (_pr, _records_selection),
    cmd_publish: (_revision,),
    cmd_notes_check: (_notes_file,),
    cmd_sync_base: (_main_dir_arg, _base_arg),
    cmd_config_snapshot: (_snapshot_out,),
    cmd_config_check: (_before,),
    cmd_cleanup: (_branch_arg,),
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
    (trail.TrailError, "refused"),
    (branch_strategy.StrategyError, "precondition"),
    (record.NotReleased, "not_applicable"),
    (record.RecordError, "precondition"),
    (record_decide.UnreadableRecord, "invalid"),
    (decl_mod.NdfSettingsError, "precondition"),
    (decl_mod.StepFailed, "check_failed"),
    (plugins_mod.PluginsError, "precondition"),
    (version_decide.VersionError, "precondition"),
    (git_mod.GitError, "precondition"),
)


# GitHub の誤りを停止の種類 `github` で返すサブコマンド（何も書かずに止まり、打ち直せる。#4882）
_GITHUB_STOPS = frozenset({"assemble", "notes"})


def _stopped_of(exc: Exception, command: Optional[str] = None) -> dict:
    """例外を停止の結果にする。`command` はサブコマンドの名前（GitHub の誤りの種類を決める）。"""
    if isinstance(exc, github_mod.GitHubError):
        if command in _GITHUB_STOPS:
            return result.stopped(TOOL, "github", str(exc), retry_after=exc.retry_after)
        kind = "infra_wait" if exc.retry_after is not None else "unknown"
        return result.stopped(TOOL, kind, str(exc), retry_after=exc.retry_after)
    if isinstance(exc, assemble.TooLong):
        return result.stopped(TOOL, "limit", str(exc), items=exc.items, outputs={"excess": exc.excess})
    kind = next(k for t, k in _ERRORS if isinstance(exc, t))
    return result.stopped(TOOL, kind, str(exc))


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        out = HANDLERS[args.command](args)
    except (github_mod.GitHubError, *(t for t, _k in _ERRORS)) as exc:
        out = _stopped_of(exc, args.command)
    return result.emit(out)
