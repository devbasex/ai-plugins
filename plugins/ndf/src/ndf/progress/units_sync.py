"""送り先を確かめ、承認した文書をスプリントブランチへ反映する（#3702 の決定 1・11。docs/specifications/ndf-review-units-file-and-design-gate.md の「承認した文書の反映」）。

工程のステップ `design-sync`（`ndf progress units sync`）が打つ。push は手元の HEAD までのコミットをすべて公開するので、
承認の記録と合う送り先にだけ、新しく送るコミットを限って送る。取得と push の相手は確かめた URL で、リモート名を渡さない
（リモート名で送ると、確かめた後に設定が指す先へ送る）。URL は認証の値を含み得るので、理由には
`<所有者>/<リポジトリ>` と当たった条件だけを出す。
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import posixpath
import shlex
import stat
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, NamedTuple, Optional, Union

from ndf import contracts
from ndf.adapters import github
from ndf.adapters.git import END_OF_OPTIONS, REGULAR_MODES, SURROGATE, Git, github_target, mask_urls, parse_status_z
from ndf.contracts import result
from ndf.core import branch_strategy, issue_docs
from ndf.core.plan import files as plan_files
from ndf.progress import command, design_record, run_view, settings_roots, store
from ndf.progress.units_invoke import DESIGN_SYNC_FILE, released_branches

# 反映する文書の名前（名前の番号の並びが課題）
_COMMIT_MESSAGE = "Docs: 承認した設計の文書を反映する（{head}）"

# `<所有者>/<リポジトリ>` を受けて、PR を読める hub（`pull(number)`）を返す
Hub = Callable[[str], Any]


class _Stop(Exception):
    """反映を止める。`kind` は停止理由の種類。"""

    def __init__(self, kind: str, detail: str, retry_after: Optional[float] = None) -> None:
        super().__init__(detail)
        self.kind, self.detail, self.retry_after = kind, detail, retry_after


# --- 送り先と送るコミットの確かめ ----------------------------------------------------------------


def push_url(git: Git, repo: str, url: Optional[str] = None) -> tuple[Optional[str], list[str]]:
    """`repo` へ送る URL を確かめる。通れば（URL, []）、違えば（None, 理由）。URL を使う通信はしない。

    `url` を渡せば設定を読み直さず、同じ値を確かめる。
    """
    if url is None:
        urls = git.push_urls(git.remote())
        if len(urls) != 1:
            return None, [f"push の URL が {len(urls)} 件ある（1 件にする）"]
        url = urls[0]
    target = github_target(url)
    if target is None:
        return None, ["push の URL が GitHub の受ける形（https・ssh・scp）でない"]
    if target.secret:
        fix = "認証情報の無い URL を git remote set-url --push で設定し、認証は credential helper に任せる"
        return None, [f"push の URL（{target.repo}）が認証情報を含む。{fix}"]
    if target.repo.casefold() != repo.casefold():
        return None, [f"push の URL のリポジトリが違う（承認 {repo}、今 {target.repo}）"]
    if git.rewrites_again(url):
        detail = "insteadOf・pushInsteadOf の設定か、URL と同じ名前のリモートがある"
        return None, [f"push の URL（{target.repo}）を git がもう一度読み替える（{detail}）"]
    return url, []


def destination_errors(
    git: Git, record: Mapping[str, Any], context: Mapping[str, Any], machine_repo: str, url: Optional[str] = None
) -> tuple[Optional[str], list[str]]:
    """確かめた URL と、送り先のリポジトリとブランチがゲートの記録とスプリントの状態に合わない点。合わない点があれば URL は None。

    `git` はスプリントの作業場所、`machine_repo` はステートマシンの `repo`（作成の時点のリモートの URL）。
    """
    repo = str(record["review"]["repo"])
    checked, errors = push_url(git, repo, url)
    machine = github_target(machine_repo)  # 送らない値なので、認証情報の有無は問わない
    if machine is None or machine.repo.casefold() != repo.casefold():
        now = "解析できない" if machine is None else machine.repo
        errors.append(f"スプリントのリポジトリが違う（承認 {repo}、今 {now}）")
    branch = record["sprint_branch"] if "sprint_branch" in record else None
    if not branch:
        return None, [*errors, "承認の記録に送り先のブランチ（sprint_branch）が無い"]
    registered = context["branch"] if "branch" in context else None
    current = git.run("branch", "--show-current").strip()
    for label, now in (("文脈の branch", registered), ("作業場所の今のブランチ", current)):
        if now != branch:
            errors.append(f"送り先のブランチが違う（承認 {branch}、{label} {now or '無し'}）")
    try:
        released = released_branches(_worktree_strategy(git).section)
    except contracts.ContractError as exc:
        errors.append(f"ブランチ戦略の設定を読めない: {exc}")
    else:
        if branch in released:
            errors.append(f"送り先のブランチ {branch} は {command.PROJECT_FILE} の branch_strategy がリリース先に挙げている")
    return (None if errors else checked), errors


def _worktree_strategy(git: Git) -> branch_strategy.Strategy:
    root = git.toplevel()
    return branch_strategy.of_project(settings_roots.ndf_settings_in(root, command.PROJECT_FILE))


def outgoing_errors(
    git: Git,
    tip: str,
    head: str,
    allowed: Sequence[str],
    migration: Sequence[str] = (),
    removable: Optional[Mapping[str, tuple[str, str]]] = None,
) -> list[str]:
    """送り先の HEAD `tip` に無いコミット（`head` まで）のうち、送ってはいけない点。

    送ってよいのは、作業場所の完了した移行のコミット `migration`（記録の順。確かめ済み）のうち送り先にまだ無い後ろの部分と、
    それに続く 0 件か、`allowed` のファイルを変え、`removable` のファイルは消すだけの、マージでない 1 コミットである。
    `removable` は、同期が三者の比べで確かめた旧い形の文書の移動元 → 消す前の（モード, blob の ID）で、消す前の中身がこの値と
    同じ削除だけを許す（承認していない中身の旧いパスを消すコミットは送らない）。送り先に届いた移行のコミットは
    送り先の HEAD の祖先でなければならない。`tip` は呼び手が読んだ値で、ここでは読み直さない。
    """
    rows = git.run("rev-list", "--reverse", "--parents", f"{tip}..{head}", "--").splitlines()
    shas = [line.split()[0] for line in rows]
    waiting = [c for c in migration if c in shas]
    delivered = [c for c in migration if c not in shas]
    if waiting != list(migration[len(delivered) :]) or shas[: len(waiting)] != waiting:
        return [f"送り先に無いコミット（{', '.join(c[:12] for c in shas)}）が、移行の記録のコミットの後ろの部分から始まっていない"]
    if delivered and git.contained(delivered, tip) != frozenset(delivered):
        return [f"移行のコミット（{', '.join(c[:12] for c in delivered)}）が送り先の HEAD の祖先でない"]
    commits = rows[len(waiting) :]
    if len(commits) > 1:
        shas = ", ".join(line.split()[0][:12] for line in commits)
        return [f"送り先に無いコミットが {len(commits)} 件ある（{shas}）"]
    if not commits:
        return []
    sha, *parents = commits[0].split()
    if len(parents) > 1:
        return [f"送り先に無いコミット {sha[:12]} はマージのコミットである"]
    # `--raw` は消す前のモードと blob の ID も同じ 1 回で出す（`:旧モード 新モード 旧 ID 新 ID 状態`）
    fields = git.run("diff-tree", "-r", "-z", "--root", "--no-commit-id", "--no-renames", "--raw", sha).split("\0")
    changed = {fields[i + 1]: fields[i].lstrip(":").split(" ") for i in range(0, len(fields) - 1, 2) if fields[i]}
    gone = {} if removable is None else removable
    others = sorted(
        p for p, (mode, _, oid, _, state) in changed.items() if p not in allowed and not (state == "D" and gone.get(p) == (mode, oid))
    )
    return [f"送り先に無いコミット {sha[:12]} が対象でないファイルを変える: {', '.join(others)}"] if others else []


# --- 反映 ------------------------------------------------------------------------------------


class _Sync(NamedTuple):
    """1 回の反映で変わらない値。`url` は確かめた送り先、`head` は承認の記録の HEAD。"""

    git: Git
    root: Path
    url: str
    branch: str
    record: Mapping[str, Any]
    saved: Path
    listings: dict[str, dict[str, tuple[str, str, str]]]  # 読んだ `issues/` の一覧。キーは完全な SHA なので、中身は変わらない
    views: dict[str, dict[str, tuple[str, str]]]  # コミット → 新しい配置に写した（モード, blob の ID）（`_layout_view`）
    bodies: dict[str, bytes]  # 写しで変えた本文の blob の ID → 本文（反映のコミットで blob にする）
    pointed: dict[str, set[str]]  # 承認した HEAD の写しで書き換えたリンクの、移動後の指し先（反映先 → 根からのパス）
    verified: dict[str, tuple[str, str]]  # 三者の比べで確かめ、反映のコミットが消す旧いパス → 消す前の（モード, blob の ID）
    outside: set[str]  # 旧い形の文書のリンクが指す `issues/` の外のパス（以後の `_issue_listing` が同じ 1 回で読む）
    asked: dict[str, set[str]]  # コミット → 読んだ `issues/` の外のパス
    found: dict[str, set[str]]  # コミット → `asked` の下にあったファイルのパス
    notes: list[str]  # 結果の warnings に載せる文（書き換えたリンクの先が手元の HEAD に無い）

    @property
    def head(self) -> str:
        return str(self.record["review"]["head"])


def sync_approved(st: store.Store, machine_id: str, cwd: Path, hub: Hub) -> dict[str, Any]:
    """承認した文書をスプリントブランチへ反映して送る。反映は文脈の `worktree` で行う。"""
    notes: list[str] = []
    try:
        done = _import_documents(st, machine_id, cwd, hub, notes)
    except _Stop as exc:
        return result.stopped(command.TOOL, exc.kind, exc.detail, retry_after=exc.retry_after, metrics={"machine_id": machine_id})
    return command.with_warnings(result.result(command.TOOL, result.OK, done, metrics={"machine_id": machine_id}), after=notes)


def _import_documents(st: store.Store, machine_id: str, cwd: Path, hub: Hub, notes: list[str]) -> str:
    view, machine_repo = _read_machine(st, machine_id)
    record = design_record.approved_of(view)
    if record is None:
        raise _Stop("precondition", "設計承認ゲートの承認の記録が無いので、反映しない")
    context = view.context()
    if not context.get("worktree"):
        raise _Stop("precondition", "スプリントの作業場所（文脈の worktree）が無い")
    location = cwd / str(context["worktree"])
    git = Git(location)
    url, errors = destination_errors(git, record, context, machine_repo)
    if url is None:
        raise _Stop("refused", "送り先が承認の記録と違うので、反映しない: " + "; ".join(errors))
    root = git.toplevel()
    saved = run_view.work_root(st.root, machine_id) / DESIGN_SYNC_FILE
    # パスは根からの相対なので、以後の git は根で打つ
    s = _Sync(Git(root), root, url, str(record["sprint_branch"]), record, saved, {}, {}, {}, {}, {}, set(), {}, {}, notes)
    return _sync_documents(s, hub)


def _sync_documents(s: _Sync, hub: Hub) -> str:
    """承認した文書が送り先に届いたかを確かめ、届いていなければ手元へ反映して送る。結果の要約を返す。"""
    tip: Optional[str] = None
    reached = False  # 承認した HEAD が手元と送り先の両方にある（PR を介さずに届いた）
    commit = _recorded_commit(s)
    if commit is not None:
        tip = _tip(s)
        _ensure_head(s)
        # 届いたかは、送り先の HEAD の実際のツリーで新しいパスがすべて承認した HEAD の写しと同じかと、未送信の移行が無いかで決める
        if s.git.is_ancestor(commit, tip) and not _differing(s, tip, _documents(s)) and not _migration_unsent(s, tip):
            return f"承認した文書は {s.branch} に届いている"
        if s.git.is_ancestor(commit, "HEAD"):
            return _push_documents(s, _documents(s), tip)
    if s.git.commit_or_none(s.head) is not None and s.git.is_ancestor(s.head, "HEAD"):
        # 手元は古いことがあるので、届いたかは送り先の HEAD で決める
        tip = tip if tip is not None else _tip(s)
        reached = s.git.is_ancestor(s.head, tip)
        if reached and not _differing(s, tip, _documents(s)) and not _migration_unsent(s, tip):
            return f"{s.branch} は承認した HEAD を含むので、反映するものは無い"
    if not reached:  # 承認した HEAD が送り先に含まれると確かめた経路は、PR の有無とマージを問わずに反映へ進む
        _check_merged(s, hub)
    _ensure_head(s)
    files = _documents(s)
    if not files:
        if tip is not None and _migration_unsent(s, tip):  # 反映する文書が無くても、未送信の移行のコミットは送る
            return _push_documents(s, files, tip)
        return "承認した HEAD に反映する文書が無い"
    tip, local, checked = _tip_after_checks(s, files, tip)
    _commit(s, files, local, checked)
    return _push_documents(s, files, tip)


def _migration_unsent(s: _Sync, tip: str) -> bool:
    """作業場所の完了した移行の記録のコミットのうち、手元の HEAD にあって送り先の HEAD `tip` に無いものがあるか（rebase で作り直された
    移行のコミットは、送る前の確かめと同じ照らし方で見る）。

    移行の記録が無ければ git を起動しない。あれば起動は 3 回（手元にあるかの確かめを 1 回、手元と送り先に含まれるかを 1 回ずつ）。"""
    docs = command.issue_docs
    return docs is not None and docs.unsent_migration(s.git, s.root, tip)


def _read_machine(st: store.Store, machine_id: str) -> tuple[run_view.View, str]:
    with store.transaction(st) as conn:
        current = command.read_current(conn, machine_id)
        meta = store.read_machine(conn, machine_id)
    assert meta is not None  # read_current が無いステートマシンを断る
    return run_view.View(machine_id, current.rev, current.snapshot, current.raw, current.events), str(meta["repo"])


def _recorded_commit(s: _Sync) -> Optional[str]:
    """今の承認の HEAD で作り、手元にある文書のコミット。"""
    held = plan_files.read_json(s.saved)
    if held is None or held.get("record_head") != s.head or "commit" not in held:
        return None
    return s.git.commit_or_none(str(held["commit"]))


def _tip(s: _Sync) -> str:
    """確かめた URL から読んだ、送り先のブランチのHEAD。取得先の URL と remote-tracking ref は使わない。"""
    done = s.git.fetch(s.url, f"refs/heads/{s.branch}")
    if done.returncode != 0:
        raise _Stop("precondition", f"送り先の {s.branch} を読めない: {mask_urls(done.stderr.strip())}")
    return s.git.rev_parse("FETCH_HEAD")


def _ensure_head(s: _Sync) -> None:
    """承認した HEAD のコミットが手元に無ければ、確かめた URL から取得する。"""
    if s.git.commit_or_none(s.head) is not None:
        return
    done = s.git.fetch(s.url, s.head)
    if done.returncode != 0 or s.git.commit_or_none(s.head) is None:
        raise _Stop("precondition", f"承認した HEAD {s.head} が送り先から読めない: {mask_urls(done.stderr.strip())}")


def _check_merged(s: _Sync, hub: Hub) -> None:
    """記録の PR が、承認した HEAD のまま文書のマージ先へマージ済みかを確かめる。"""
    review = s.record["review"]
    number, base = review["pr"], str(review["base"])
    if number is None:
        raise _Stop("precondition", f"承認の記録に PR が無く、承認した HEAD {s.head} が {s.branch} に無い")
    try:
        pull = hub(str(review["repo"])).pull(int(number))
    except github.GitHubError as exc:
        kind = "transient" if exc.passing else "precondition"
        raise _Stop(kind, f"PR #{number} を読めない: {exc}", exc.retry_after) from None
    if not pull.merged:
        raise _Stop("precondition", f"PR #{number} がマージされていない")
    try:
        strategy = _worktree_strategy(s.git)
        # 設計 PR の head がスプリントブランチ自身なら、スプリントの PR と同じマージ先である
        target = strategy.pr_target("sprint") if pull.head_ref == s.branch else strategy.pr_target("doc", s.branch)
    except contracts.ContractError as exc:
        raise _Stop("precondition", f"ブランチ戦略の設定を読めない: {exc}") from None
    now = (("head", s.head, pull.head_sha), ("base", base, pull.base_ref), ("base がマージ先の設定どおり", target, base))
    wrong = [f"{label}（承認 {want}、今 {got}）" for label, want, got in now if want != got]
    if wrong:
        raise _Stop("refused", f"PR #{number} が承認の記録と違う: {' / '.join(wrong)}")


class _Doc(NamedTuple):
    """反映する文書 1 つ。`source` は承認した HEAD にあるパス（旧い形のこともある）、`dest` は手元の作業場所へ書く新しい形のパス。"""

    source: str
    dest: str


def _issue_listing(s: _Sync, commit: str) -> dict[str, tuple[str, str, str]]:
    """コミットの `issues/` の下のすべての項目（(モード, 種類, id)）。`commit` は完全な SHA で、同じ SHA は 1 回だけ読む。

    旧い形の直下の文書と、新しい形の Issue のディレクトリの中の文書を同じ 1 回の `git ls-tree -r` で読む。`issues/` の外は、
    それまでに読んだ旧い形の文書のリンクが指すパス（`s.outside`）だけを同じ 1 回で読み、`s.found` に残す（ツリーの全体は読まない）。
    """
    if commit not in s.listings:
        prefix = f"{issue_docs.folder()}/"
        asked = set(s.outside)
        out = s.git.run_bytes("ls-tree", "-r", "-z", END_OF_OPTIONS, commit, "--", prefix, *_literal_specs(asked))
        records = [record.partition("\t") for record in out.decode("utf-8", "replace").split("\0") if record]
        s.listings[commit] = {path: _ls_tree_fields(meta) for meta, _, path in records if path.startswith(prefix)}
        s.asked[commit], s.found[commit] = asked, {path for _, _, path in records if not path.startswith(prefix)}
    return s.listings[commit]


def _literal_specs(paths: Iterable[str]) -> list[str]:
    """パスを字のまま当てる pathspec（`:(literal)`）にする。"""
    return [f":(literal){p}" for p in sorted(paths)]


def _ls_tree_fields(meta: str) -> tuple[str, str, str]:
    """`git ls-tree` の 1 項目の前半（モード 種類 id）。"""
    mode, kind, oid = meta.split(" ", 2)
    return mode, kind, oid


def _doc_kind(path: str) -> Optional[str]:
    """文書の名前（`KINDS` の名前の 1 つ）か None。`issue-159-telemetry.md` のような補足の資料は文書に数えない。"""
    name = posixpath.basename(path)
    return name if name in issue_docs.KINDS.values() else None


def _documents(s: _Sync) -> list[_Doc]:
    """承認した HEAD にある、記録の Issue のユニットのファイル・実装計画・要求と設計の文書の（読み元, 反映先）。

    新しい形（`issues/<番号の並び>/<名前>`）はそのまま、旧い形（`issues/issue-<番号の並び>-<名前>`）は `migrated_path` で
    新しい形へ対応付けた反映先を持つ。番号と種類ごとに `chosen_path` で 1 つを選ぶので、両方の形があれば新しい形を採る。
    """
    issues = {int(n) for n in s.record["targets"]["issues"]}
    listing = _issue_listing(s, s.head)
    dests: dict[str, None] = {}
    for path in sorted(listing):
        parts = issue_docs.legacy_parts(path)
        dest = issue_docs.migrated_path(path) if parts is not None else path
        numbers = parts[0] if parts is not None else issue_docs.dir_numbers(path)
        if dest is not None and numbers & issues and _doc_kind(dest) is not None and issue_docs.dir_numbers(dest) == numbers:
            dests[dest] = None
    found = []
    for dest in dests:
        legacy = issue_docs.legacy_doc_path(issue_docs.dir_numbers(dest), posixpath.basename(dest))
        source, _ = issue_docs.chosen_path(dest, legacy, listing)
        assert source is not None  # dest は旧い形か新しい形のどちらかから作った
        if listing[source][0] not in REGULAR_MODES:
            raise _Stop("refused", f"承認した HEAD の {source} が通常のファイルでない")
        found.append(_Doc(source, dest))
    return found


def _layout_view(s: _Sync, commit: str, files: Sequence[_Doc]) -> dict[str, tuple[str, str]]:
    """`commit` の同期の対象の文書を、新しい配置に写した 反映先のパス → （モード, blob の ID）。三者の比べと反映する中身に使う。

    新しい形の文書は一覧の値をそのまま使い、本文を読まない。旧い形の文書だけ、`migrate` と同じ変換（`migrated_path` による名前の
    変更と、相対リンクの書き換え）を当てる。変換の組は 1 回の反映で 1 つで、作業場所の完了した移行の記録の組に、承認した HEAD で
    選んだ旧い形の文書自身の組を足したもの。リンク先は `commit` 自身のツリーで解決する。変えた本文の blob の ID はプロセスの中で求める。

    git の起動は、旧い形の文書を持つコミットごとに本文を読む 1 回である。本文を読むのは、承認した本文のリンクを `migrate` と
    同じに直さないと、移した手元のツリーと三者で比べられないためである。`issues/` の外を指すリンクの先は、承認した HEAD の写しを
    先に求めるので、後のコミットでは `_issue_listing` の 1 回に含まれる。増えるのは、`issues/` の外を指すリンクがあるときの承認した
    HEAD の 1 回だけである（文書を選ぶために一覧を先に読むので、本文の前には指し先が分からない）。代案のツリーの全体の読み出しは、
    リンクの有無によらず `issues/` の外のすべての項目を出力に載せる。
    """
    if commit in s.views:
        return s.views[commit]
    listing = _issue_listing(s, commit)
    view: dict[str, tuple[str, str]] = {}
    legacy: dict[str, tuple[str, str, str]] = {}  # 反映先 → （旧いパス, モード, blob の ID）
    for doc in files:
        source = (
            doc.dest if doc.dest in listing else issue_docs.legacy_doc_path(issue_docs.dir_numbers(doc.dest), posixpath.basename(doc.dest))
        )
        if source in listing:
            mode, _, oid = listing[source]
            view[doc.dest] = (mode, oid)
            if source != doc.dest and doc.dest.endswith(".md"):
                legacy[doc.dest] = (source, mode, oid)
    docs = command.issue_docs
    if legacy and docs is not None:
        pairs = (*docs.migration_pairs(s.root), *((d.source, d.dest) for d in files if d.source != d.dest))
        oids = list(dict.fromkeys(oid for _, _, oid in legacy.values()))
        texts = {oid: body.decode("utf-8", SURROGATE) for oid, body in zip(oids, s.git.blobs(*oids)) if body is not None}
        pointed: dict[str, set[str]] = {}
        bodies = {dest: texts[oid] for dest, (_, _, oid) in legacy.items() if oid in texts}
        known = _link_known(s, commit, [(legacy[dest][0], text) for dest, text in bodies.items()])
        changed = docs.relink(bodies, pairs, known, pointed)
        if commit == s.head:
            s.pointed.update(pointed)  # 指し先が手元にあるかは、送る直前の HEAD で確かめる（`_note_missing`）
        for dest, text in changed.items():
            body = text.encode("utf-8", SURROGATE)
            new = _blob_id(body, len(legacy[dest][2]))
            s.bodies[new] = body
            view[dest] = (legacy[dest][1], new)
    s.views[commit] = view
    return view


def _link_known(s: _Sync, commit: str, sources: Sequence[tuple[str, str]]) -> set[str]:
    """`commit` のツリーのうち、旧い形の文書（読み元のパス, 本文）のリンクの指し先の判定に使うパス。

    `issues/` の中は `_issue_listing` の一覧をそのまま使う。`issues/` の外の指し先は、一覧と同じ 1 回で読んでいなければ
    その指し先に絞って読む（ディレクトリを指すリンクは、その下のファイルから分かる）。"""
    known = set(_issue_listing(s, commit))
    docs = command.issue_docs
    prefix = f"{issue_docs.folder()}/"
    targets = {t for src, text in sources for t in docs.link_targets(src, text)} if docs is not None else set()
    # リポジトリのルート（`.`）は読まない。pathspec の `.` はツリーの全体に当たり、`migrate` もルートを指すリンクを書き換えない
    # （既知のパスはファイルと途中のディレクトリだけで、`.` を含まない）ので、読んでも判定は変わらない
    outside = {t for t in targets - known if t != "." and not t.startswith(prefix)}
    s.outside.update(outside)
    return known | _tree_names(s, commit, outside)


def _tree_names(s: _Sync, commit: str, paths: Iterable[str]) -> set[str]:
    """`commit` のツリーの、`paths`（`issues/` の外のファイルかディレクトリ）の下のファイルのパス。一覧と同じ 1 回（`_issue_listing`）で
    読んだパスは読み直さず、残りがあるときだけ、その残りに絞って `git ls-tree` を 1 回打つ。"""
    _issue_listing(s, commit)
    rest = set(paths) - s.asked[commit]
    if rest:
        out = s.git.run("ls-tree", "-r", "-z", "--name-only", END_OF_OPTIONS, commit, "--", *_literal_specs(rest))
        s.asked[commit] |= rest
        s.found[commit] |= {n for n in out.split("\0") if n}
    return set(s.found[commit])


def _note_missing(s: _Sync, files: Sequence[_Doc], head: str) -> None:
    """承認した HEAD の写しで書き換えたリンクの先が、送る直前の手元の HEAD `head` のツリーにも一緒に反映する文書にも無ければ、
    リンク元とリンク先を `s.notes` に足す（本文は書き換えたまま反映する）。

    指し先は、送る直前の確かめ（`_differing`）が読んだ `head` の一覧で確かめる。`issues/` の外の指し先も、承認した HEAD の写しを
    求めた後に読んだ一覧に含まれるので、git を起動しない。書き換えたリンクが無ければ何も読まない。"""
    wanted = {target for targets in s.pointed.values() for target in targets} - {doc.dest for doc in files}
    if not wanted:
        return
    prefix = f"{issue_docs.folder()}/"
    names = set(_issue_listing(s, head)) | _tree_names(s, head, {t for t in wanted if not t.startswith(prefix)})
    present = names | {"/".join(n.split("/")[:i]) for n in names for i in range(1, n.count("/") + 1)}  # ディレクトリも指せる
    for dest in sorted(s.pointed):
        for target in sorted(s.pointed[dest] & wanted - present):
            s.notes.append(
                f"承認した文書 {dest} のリンク先 {target} が {s.branch} の手元の HEAD に無い（リンクは移した後の場所から指すように直した）"
            )


def _real(listing: Mapping[str, tuple[str, str, str]], path: str) -> Optional[tuple[str, str]]:
    return (listing[path][0], listing[path][2]) if path in listing else None


def _differing(s: _Sync, commit: str, files: Sequence[_Doc]) -> list[str]:
    """`commit` の実際のツリーの反映先のパスの中身が、承認した HEAD の写しと違う反映先のパス（写さずに比べる）。"""
    approved = _layout_view(s, s.head, files)  # 先に写す（`issues/` の外のリンク先を、`commit` の一覧と同じ 1 回で読む）
    now = _issue_listing(s, commit)
    return [doc.dest for doc in files if _real(now, doc.dest) != approved.get(doc.dest)]


def _tip_after_checks(s: _Sync, files: Sequence[_Doc], tip: Optional[str]) -> tuple[str, str, dict[str, list[Any]]]:
    """ファイルを書き換える前に作業場所を確かめ、送り先の HEAD と手元の HEAD の SHA と、確かめる前の worktree の中身を返す。

    worktree の中身は `git status` の前に読む。`_commit_moved` が HEAD を進める直前に読み直して同じなら、未コミットの変更が
    無いと確かめた時点から変わっていない（確かめる前から後までの間の編集は、`git status` か読み直しのどちらかに現れる）。
    """
    dests = [doc.dest for doc in files]
    olds = [doc.source for doc in files if doc.source != doc.dest]  # 反映のコミットが消しうる旧いパスも、状態と中身を確かめる
    checked = _worktree_digests(s, [*dests, *olds])
    dirty = parse_status_z(s.git.run("status", "--porcelain", "-z", "--untracked-files=all", "--ignored", "--", *dests, *olds))
    # マージの途中かは、索引と worktree をそろえ直す（`_resume_moved`）前に確かめる（競合の解消を取り消さないため）
    if s.git.commit_or_none("MERGE_HEAD") is not None:
        raise _Stop("precondition", "作業場所がマージの途中である。終えるか中止してから打ち直す")
    local = s.git.rev_parse("HEAD")
    _layout_view(s, s.head, files)  # 承認した写しを先に求め、手元と基点の一覧が `issues/` の外のリンク先も同じ 1 回で読むようにする
    # 旧いパスは、手元の HEAD にあって反映のコミットが消すものか、中断した前の反映が消したものだけを見る（追跡していない旧いパスには触れない）
    mine = _issue_listing(s, local)
    held = _pending_move(s)
    resumed = _removed_map(held) if held is not None and held.get("to") == local else {}
    removing = {p for p in olds if p in mine} | set(resumed)
    dirty = [p for p in dirty if p in dests or p in removing]
    checked = {p: v for p, v in checked.items() if p in dests or p in removing}
    if dirty and not _resume_moved(s, files, local, dirty):
        raise _Stop("precondition", f"対象のファイルに未コミットの変更がある: {', '.join(sorted(dirty))}")
    # 手元に同じ文書の旧いパスと新しいパスが両方あると、どちらを移動元とするかを同期は決められない（三者の比べは新しいパスだけを
    # 見るので、旧いパスを消すと承認していない中身を消しうる）。中身によらず衝突にし、利用者が片方を選ぶ（`_both_forms`）
    both = [doc for doc in files if doc.source != doc.dest and doc.source in mine and doc.dest in mine]
    if both:
        raise _Stop("base_conflict", _both_forms(s, both, local))
    # 三者は新しい配置に写して比べる（旧い形の基点にある文書を移した手元の HEAD と、移行で直した相対リンクを独立した編集に数えない）
    approved, ours = _layout_view(s, s.head, files), _layout_view(s, local, files)
    base = _layout_view(s, s.git.merge_base(local, s.head), files)
    conflicts = [doc.dest for doc in files if ours.get(doc.dest) not in (approved.get(doc.dest), base.get(doc.dest))]
    if conflicts:
        raise _Stop("base_conflict", f"{s.branch} の側も変えていて、承認した中身と違う: {', '.join(conflicts)}")
    # 反映のコミットが消してよい旧いパスは、手元の HEAD で新しいパスが無く、写した中身を今の三者の比べで確かめたものと、
    # 中断した前の反映が同じ確かめの後に消したものだけである。消す前の中身も覚え、送る直前の確かめ（`outgoing_errors`）に渡す
    s.verified.update({doc.source: _real_entry(mine, doc.source) for doc in files if doc.source != doc.dest and doc.source in mine})
    s.verified.update(resumed)
    tip = tip if tip is not None else _tip(s)
    _check_outgoing(s, files, tip, local)
    return tip, local, checked


def _both_forms(s: _Sync, both: Sequence[_Doc], local: str) -> str:
    """手元に同じ文書の旧い形と新しい形のパスが両方あるときの停止理由と、復旧の手順。

    同期が送るのは、移行のコミットと承認した文書の反映のコミットだけである。利用者が選んだ中身で旧いパスを消すコミットは、
    同期では確かめようがないので、利用者が自分で送り先へ push してから同期をもう一度実行する。再実行の三者の比べ
    （`_tip_after_checks`）は、新しい形のパスの中身が承認した写しか共通の祖先の写しと同じときだけ通る。そこで、承認した本文を
    残す手順（両方のパスを共通の祖先の状態へ戻し、反映は同期に任せる）と、別の本文を残す手順（承認を取り直す）を分けて示す。
    コミットは対象のパスに限る（ほかのステージ済みの変更をコミットに含めない）。始める前の保全は `_both_forms_shelter`、
    送る手順は `_both_forms_push` が示す。旧いパスの中身は、そのコミットの親に残るので失われない。
    この関数は止まるときだけ呼ばれ、共通の祖先とその一覧を読む git の起動もそのときだけである。"""
    base = s.git.merge_base(local, s.head)
    there = _issue_listing(s, base)
    pairs = "、".join(f"{doc.source}（旧い形）と {doc.dest}（新しい形）" for doc in both)
    paths = [p for doc in both for p in (doc.source, doc.dest)]
    kept, absent = [p for p in paths if p in there], [p for p in paths if p not in there]
    back = " と ".join(
        f"`{cmd}`"
        for cmd in (
            f"git checkout {base} -- {shlex.join(kept)}" if kept else "",
            f"git rm -q -- {shlex.join(absent)}" if absent else "",
        )
        if cmd
    )
    olds = shlex.join(doc.source for doc in both)
    commit = f"git commit -m '同じ文書の旧い形と新しい形を 1 つにする' -- {shlex.join(paths)}"
    return (
        f"{s.branch} の手元に、同じ文書の旧い形のパスと新しい形のパスが両方ある: {pairs}。同期はどちらの中身を残すかを決められないので止めた。"
        f"同期を続けられるのは、新しい形のパスの中身が、承認した本文（承認した HEAD {s.head}）か、手元の HEAD との共通の祖先 {base} の"
        "本文と同じときだけである。どちらを残すかを人に確かめ、次のどちらかの手順で直す。"
        + _both_forms_shelter(s.branch, shlex.join(paths))
        + f"(1) 承認した本文を残す: {back} で両方のパスを共通の祖先の状態へ戻す。承認した本文は、もう一度実行した同期が新しい形のパスへ反映する。"
        "(2) 別の本文（手元の旧い形の編集など）を残す: 残す中身を新しい形のパスに置き、"
        f"`git rm -q -- {olds}` で旧い形のパスを消す。その本文を設計の PR に入れて設計の承認を取り直す。"
        "承認を取り直さないと、その本文は承認した本文とも共通の祖先の本文とも違うので、もう一度実行しても衝突で止まる。"
        f"どちらの手順でも、コミットは対象のパスだけに限る（`{commit}`。引数の無い `git commit` は、ほかのステージ済みの変更もコミットに含める）。"
        + _both_forms_push(s)
        + "消した旧い形の中身は、`git show <そのコミット>^:<旧い形のパス>` で取り出せる"
    )


def _both_forms_shelter(branch: str, pathspec: str) -> str:
    """`_both_forms` の、始める前に対象のパスの未コミットの変更を保全する手順。

    `git diff HEAD` は worktree と HEAD の差分しか残さず、ステージした内容を失いうるので、インデックスと worktree の内容を別々に
    残す `git stash push` を使わせ、残ったことを `git status` で確かめさせる。その前に、作業場所が同期が確かめたスプリントブランチに
    居ることを確かめさせる（案内の後に切り替えたブランチで手順を進めない）。"""
    stash = f"git stash push -m '同期の復旧の前の保全' -- {pathspec}"
    return (
        f"どちらの手順でも、始める直前に `git symbolic-ref HEAD` を打ち、`refs/heads/{branch}`（同期が確かめたスプリントブランチ）が"
        "出ることを確かめる。違えば、この案内の後に別のブランチへ切り替わっているので、ここで止める。"
        f"次に `git status --porcelain -- {pathspec}` を打つ。何か出たら（この案内の後に保存した編集か"
        f"ステージした内容がある）、`{stash}` でインデックスと worktree の内容を別々に保全する。もう一度 "
        f"`git status --porcelain -- {pathspec}` を打ち、何も出ないことを確かめてから続ける（出たら保全できていないので先へ進まない）。"
        "保全した内容は、`git stash list` で同じ名前の項目を探し、`git stash apply --index <その項目>` で戻せる。"
        "`git diff HEAD` の出力の保存では足りない。worktree と HEAD の差分しか残らず、ステージした内容を失うことがあるからである。"
        "下の `git checkout` と `git rm` は対象のパスの worktree とインデックスを確かめずに上書きし、末尾の `git show` で取り出せるのは"
        "コミットした中身だけである。"
    )


def _both_forms_push(s: _Sync) -> str:
    """`_both_forms` の、作ったコミットを送り先へ送る手順。

    送り先・送信元の SHA とブランチの参照を fetch の直後に 1 回で読ませ、参照がスプリントブランチ（`destination_errors` が作業場所の
    今のブランチと照らした値）のときだけ、その同じ組で確かめ・載せ直し・push をさせる。push はタグもサブモジュールも送らない。"""
    url, ref = shlex.quote(mask_urls(s.url)), shlex.quote(f"refs/heads/{s.branch}")
    return (
        f"送り先は、同期が確かめた {mask_urls(s.url)} の {s.branch} である。送る前に `git fetch {url} {ref}` を打つ。"
        "fetch が失敗したら FETCH_HEAD は前の取得の値なので使わず、理由を解いて fetch からもう一度実行する。成功したら "
        "`git rev-parse FETCH_HEAD HEAD --symbolic-full-name HEAD` を 1 回だけ打ち、1 行目を送り先の SHA、2 行目を送信元の SHA、"
        f"3 行目をブランチの参照として書き留める。3 行目が `refs/heads/{s.branch}`（同期が確かめたスプリントブランチ）でなければ、"
        "別のブランチに切り替わっているので、ここで止める。"
        "以降の確かめ・載せ直し・push には、書き留めたこの組だけを使う。後で HEAD を読み直すと、確かめた後に同じ作業場所で増えたコミットや、"
        "切り替えた先のブランチまで扱ってしまうからである。"
        "`git log --oneline <送り先の SHA>..<送信元の SHA>` を打ち、送り先にまだ無い手元のコミットを列挙する。"
        "次に `git merge-base --is-ancestor <送り先の SHA> <送信元の SHA>` を打つ。"
        "終了コードが 0 なら、push は列挙したコミットをすべて送る。作ったコミットだけが出たときに、タグもサブモジュールも送らない "
        f"`git push --no-follow-tags --recurse-submodules=no {url} <送信元の SHA>:{ref}` で送り、同期をもう一度実行する。"
        "ほかのコミットも出たら、それらも送ってよいかを人に確かめ、承認を得てから送る。" + _both_forms_rebase(s)
    )


def _both_forms_rebase(s: _Sync) -> str:
    """送り先が先に進んでいたとき、手元のコミットを送り先の HEAD の上へ載せ直す手順。履歴の書き換え（共通原則 C4）なので必ず承認を得させ、
    範囲にマージがあれば（載せ直しも range-diff もマージで解いた競合を落とす）人へ戻させる。rebase は送信元の SHA の上で detached HEAD
    にして行い（`--no-update-refs`）、range-diff で差分がすべて同じときだけ、載せ直した先の SHA でブランチを `git update-ref` する。"""
    branch_ref, name = shlex.quote(f"refs/heads/{s.branch}"), shlex.quote(s.branch)
    return (
        "終了コードが 0 でなければ、送り先が先に進んでいる（送り先にだけあるコミットがある）。列挙したコミットを送り先の HEAD の上へ"
        "載せ直す必要がある。載せ直しは、列挙したコミットをすべて作り直して元の履歴から外す、履歴の書き換えである。作ったコミットだけが"
        "出たときも、列挙した一覧を人に示し、書き換えてよいかの承認を得てから進める。承認が得られなければ載せ直さずに止める。"
        "載せ直す前に `git rev-list --merges <送り先の SHA>..<送信元の SHA>` を打つ。何か出たら、載せ直しはマージのコミットを落とし、"
        "マージで解いた競合の変更も失われる（`git range-diff` もマージを比べないので気づけない）。この手順では進めず、出たマージと"
        "`git show --remerge-diff <そのマージ>` の出力を人に示して判断を仰ぐ。何も出なければ、"
        "承認を得たら、まず `git rebase --no-update-refs <送り先の SHA> <送信元の SHA>` を打つ。書き留めた送信元の SHA を detached HEAD で"
        "載せ直すので、ブランチもほかの参照も動かない（マージのコミットは作らない。衝突したら解いて `git rebase --continue` を打つ）。"
        "rebase が終わったら、すぐに `git rev-parse HEAD` を打ち、載せ直した先の SHA として書き留める。"
        "載せ直したコミットは親が変わるので、SHA は承認した一覧と違ってよい。中身が同じかは "
        "`git range-diff <送り先の SHA>..<送信元の SHA> <送り先の SHA>..<載せ直した先の SHA>` で確かめる。"
        "この出力は元のコミットと載せ直したコミットを 1 行ずつ対応づける。すべての行が `=`（差分が同じ）なら進める。"
        "`!`（差分が変わった。衝突を解いた結果など）か、片側にしか無いコミットの行（`<` か `>`）があれば、承認した内容から外れて"
        "いるので、ブランチを更新せずに出力を人に示して判断を仰ぐ。すべて `=` なら "
        f"`git update-ref {branch_ref} <載せ直した先の SHA> <送信元の SHA>` でブランチを進め、`git switch {name}` で戻る。"
        "`git update-ref` は、ブランチが書き留めた送信元の SHA のままのときだけ進める。失敗したら、一覧を確かめた後にブランチが進んで"
        f"いるので、`git switch {name}` で戻り、fetch からもう一度実行する。進めたら fetch からもう一度実行する。"
    )


def _pending_move(s: _Sync) -> Optional[dict[str, Any]]:
    """`_commit_moved` が手元の HEAD を進める前に保存した、今の承認の記録（`pending`）。無ければ None。"""
    held = plan_files.read_json(s.saved)
    if isinstance(held, dict) and held.get("record_head") == s.head and isinstance(held.get("pending"), dict):
        return dict(held["pending"])
    return None


def _removed_map(held: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """記録（`pending` か反映の記録）の、反映のコミットが消した旧いパス → 消す前の（モード, blob の ID）。"""
    got = held.get("removed")
    if not isinstance(got, dict):
        return {}
    return {p: (str(v[0]), str(v[1])) for p, v in got.items() if isinstance(p, str) and isinstance(v, list) and len(v) == 2}


def _removed_sources(pending: Mapping[str, Any]) -> list[str]:
    """`pending` の、反映のコミットが消した旧いパス。"""
    return list(_removed_map(pending))


def _real_entry(listing: Mapping[str, tuple[str, str, str]], path: str) -> tuple[str, str]:
    return listing[path][0], listing[path][2]


def _resume_moved(s: _Sync, files: Sequence[_Doc], local: str, dirty: Sequence[str]) -> bool:
    """`_commit_moved` が手元の HEAD を進めた後、索引と worktree をそろえる前に中断した跡なら、そろえて True を返す。

    跡とみなすのは、`_commit_moved` が HEAD を進める前に保存した記録（`pending`）があり、その進めた先が今の手元の HEAD で、
    手元の HEAD がすべての反映先で承認した中身を持ち、未コミットに見えるパスの索引が進める前のまま（進める前に無ければ
    索引にも無い。未解決の競合のステージも無い）のときだけである。それ以外は False を返す（呼び出し元が止まる）。

    worktree のファイルを上書きするのは、HEAD を進める直前に記録した worktree の中身（`pending` の `worktree`）と、
    すべてのバイトと実行ビットが一致するときだけである（`_sorted_paths`）。一致すれば中断の後に誰も変えていないので、
    中断しなかった同期が上書きしたのと同じになり、利用者が中断の後に加えた変更を失わない。今の `.gitattributes` で
    変換した中身との一致は、属性が中断の後に変わり得るので、上書きしてよい根拠にしない。承認した中身を既に持つファイルは
    書き直さず索引だけを合わせる。どれにも当たらないファイルは上書きせずに残し、パスと手順を示して止まる。

    git の起動は、中断の跡があるときだけ、進める前のツリーの一覧・索引の読み出しの 2 回と、次の 3 つである。どれも
    文書の数によらない。
    - 承認した中身を取り出したものとの比較（`_sort_converted`）: 承認した blob とも記録した中身とも生のバイト列で一致しない
      文書があるときだけ、一時の索引を作る 1 回と書き出す 1 回
    - 索引だけを合わせる `reset`: 承認した中身を既に持つファイルがあるときだけ 1 回
    - 取り出す `read-tree -m -u`（`_checkout_changed_paths`）: 無いファイルか、同期の直前のまま残ったファイルがあるときだけ 1 回
    `reset` と取り出しが両方あるとき（一部の文書だけを取り出した所で中断したとき）は、取り出しの 1 回で済んだ以前より
    1 回多い。承認した中身を既に持つファイルを取り出し直すと、利用者が変えた改行などを消し得るため、そのファイル
    は索引だけを合わせる。
    """
    pending = _pending_move(s)
    if pending is None or pending.get("to") != local or not isinstance(pending.get("from"), str):
        return False
    approved = {dest: (mode, "blob", oid) for dest, (mode, oid) in _layout_view(s, s.head, files).items()}
    removed = _removed_sources(pending)  # 同期の直前に照らし、反映のコミットが消した旧いパス
    if any(path not in approved and path not in removed for path in dirty) or _differing(s, local, files):
        return False
    if any(path in _issue_listing(s, local) for path in removed):  # 進めた先は旧いパスを消してある
        return False
    before = _issue_listing(s, pending["from"])
    if not _index_before_move(s, dirty, before):
        return False
    recorded = pending.get("worktree")
    sorted_paths = _sorted_paths(s, dirty, approved, before, recorded if isinstance(recorded, dict) else {}, removed)
    _stop_on_kept(sorted_paths.kept, removed, s.saved.parent / f"kept-{local[:12]}", s.root)
    if sorted_paths.same:
        s.git.run("reset", "-q", local, "--", *sorted_paths.same)
    if sorted_paths.checkout:
        _checkout_changed_paths(s, str(pending["from"]), local)
    return True


def _index_before_move(s: _Sync, dirty: Sequence[str], before: Mapping[str, tuple[str, str, str]]) -> bool:
    """`dirty` の索引が進める前のまま（進める前に無ければ索引にも無い。未解決の競合のステージも無い）か。git の起動は 1 回。"""
    staged: dict[str, tuple[str, str]] = {}
    for record in s.git.run_bytes("ls-files", "-s", "-z", "--", *dirty).decode("utf-8", "replace").split("\0"):
        if not record:
            continue
        meta, _, path = record.partition("\t")
        mode, oid, stage = meta.split(" ", 2)
        if stage != "0":
            return False
        staged[path] = (mode, oid)
    return all(staged.get(path) == ((before[path][0], before[path][2]) if path in before else None) for path in dirty)


def _stop_on_kept(kept: Sequence[str], removed: Sequence[str], shelter: Path, root: Path) -> None:
    """中断の跡のうち上書きも削除もせずに残したパスがあれば、パスと手順を示して止まる。消した旧いパスと反映先で手順が違う。

    消した旧いパスが通常のファイルなら、worktree の外の `shelter`（同期の記録と同じステートマシンごとの保存先）へ移す手順を示す。
    移せば編集は失われず、次の同期が索引から旧いパスを外す。強制の削除（`git rm -f`）は編集を戻せない形で消すので案内しない。
    ディレクトリやシンボリックリンクに置き換わっていれば、下に利用者のファイルがあり得るので移すコマンドを示さず、中身を確かめてもらう。"""
    kept_old = [path for path in kept if path in removed]
    files = [path for path in kept_old if _on_disk(root, path)]
    others = [path for path in kept_old if path not in files]
    if others:
        raise _Stop(
            "precondition",
            f"同期が中断した後の旧いパス {', '.join(others)} が、通常のファイルでないもの（ディレクトリかシンボリックリンク）に"
            "置き換わっているので、消さずに残した。下にあるファイルを確かめ、残すものを別の場所へ移すかを人に確かめてから、"
            "そのパスを空けて同期をもう一度実行する",
        )
    if files:
        move = f"mkdir -p -- {shlex.quote(str(shelter))} && cd -- {shlex.quote(str(root))} && mv -n -- {shlex.join(files)} {shlex.quote(str(shelter))}/"
        raise _Stop(
            "precondition",
            f"同期が中断した後の旧いパス {', '.join(files)} は、同期の直前の中身と違う（中断の後に編集された）ので、消さずに残した。"
            f"編集を残したまま続けるには、次のコマンドで worktree の外の {shelter} へ移してから、同期をもう一度実行する: `{move}`。"
            "移した文書が不要かどうかは人に確かめてから消す",
        )
    if kept:
        raise _Stop(
            "precondition",
            f"同期が中断した後の {', '.join(kept)} は、同期の直前の中身とも承認した中身とも違うので、上書きせずに残した。"
            f"手元の内容を残すなら、先に別の場所へコピーする（次のコマンドは手元の内容を上書きし、その編集は Git から取り戻せない）。"
            f"そのうえで `git checkout HEAD -- {' '.join(kept)}` で承認した中身を取り出し、同期をもう一度実行する",
        )


class _Sorted(NamedTuple):
    """中断の跡のパスの扱い。`checkout` は取り出す、`same` は索引だけを合わせる、`kept` は残して止まるパス。"""

    checkout: list[str]
    same: list[str]
    kept: list[str]


def _sorted_paths(
    s: _Sync,
    dirty: Sequence[str],
    approved: Mapping[str, tuple[str, str, str]],
    before: Mapping[str, tuple[str, str, str]],
    recorded: Mapping[str, Any],
    removed: Sequence[str] = (),
) -> _Sorted:
    """`dirty` を、worktree の状態から 3 つに分ける。`approved` は進めた後、`before` は進める前の一覧の項目、
    `recorded` は HEAD を進める直前の worktree の中身（`_worktree_digests`）、`removed` は反映のコミットが消した旧いパス。

    - ファイルが無く、進める前にも無かった: 取り出す
    - 承認した blob と生のバイト列と実行ビットが同じか、Git が承認した中身を取り出したものと同じ: 索引だけを合わせる
    - HEAD を進める直前に記録した中身と同じ（中断の後に変わっていない）: 取り出す
    - それ以外（ファイルが無いが進める前にはあった・通常ファイルでない・どれとも違う）: 残して止まる

    消した旧いパスは、ファイルが無いか、HEAD を進める直前に記録した中身と同じなら取り出し（索引と worktree から消す）、
    ほかは残して止まる。
    """
    out = _Sorted([], [], [])
    found: dict[str, tuple[bytes, bool]] = {}
    for path in dirty:
        held = _on_disk(s, path)
        if path in removed:
            fine = held is None or (held is not False and recorded.get(path) == _digest(held))
            (out.checkout if fine else out.kept).append(path)
            continue
        if held is None:
            (out.checkout if path not in before else out.kept).append(path)
            continue
        mode, _, oid = approved[path]
        if held is False:
            out.kept.append(path)
        elif held[1] == (mode == "100755") and _blob_id(held[0], len(oid)) == oid:
            out.same.append(path)
        elif recorded.get(path) == _digest(held):
            out.checkout.append(path)
        else:
            found[path] = held
    if found:
        _sort_converted(s, out, found, approved)
    return out


def _sort_converted(s: _Sync, out: _Sorted, found: Mapping[str, tuple[bytes, bool]], approved: Mapping[str, tuple[str, str, str]]) -> None:
    """承認した blob とも記録した中身とも一致しなかったファイルを、Git が承認した中身を取り出したものと比べて `out` へ分ける。

    一致すれば索引だけを合わせ、一致しなければ残して止まる。どちらもファイルを書き直さないので、比べる変換が実際の
    `checkout` と違っても（属性が中断の後に変わったときなど）、利用者の変更は失われない。比べる中身は、承認した blob だけを
    置いた一時の索引から `checkout-index` で一時のディレクトリへ書き出す（`git archive` は `export-ignore` の付いた文書を
    出力しない）。一時の索引には `found` のパスしか無いので、書き出すのも比べるファイルだけである。
    """
    entries = "".join(f"{approved[path][0]} {approved[path][2]}\t{path}\n" for path in found)
    with tempfile.TemporaryDirectory() as tmp:
        scratch = _scratch_index(s, Path(tmp) / "index")
        scratch.run_bytes("update-index", "--add", "--index-info", stdin=entries.encode("utf-8"))
        dest = Path(tmp) / "out"
        scratch.run_bytes("checkout-index", "-a", f"--prefix={dest}{os.sep}")
        for path, held in found.items():
            (out.same if _on_disk_at(dest / path) == held else out.kept).append(path)


def _worktree_digests(s: _Sync, paths: Sequence[str]) -> dict[str, list[Any]]:
    """worktree の `paths` のうち通常ファイルの（中身の SHA-256, 実行ビット）。`_sorted_paths` が中断の後に変わっていないかを照らす。"""
    digests = {}
    for path in paths:
        held = _on_disk(s, path)
        if held:
            digests[path] = _digest(held)
    return digests


def _unchanged_since_check(s: _Sync, paths: Sequence[str], checked: Mapping[str, Any]) -> dict[str, list[Any]]:
    """worktree の `paths` を読み直し、未コミットの変更が無いと確かめる前に読んだ中身（`checked`）と同じならその中身を返す。

    違えば、確かめた後に利用者が保存した編集なので、HEAD を進めずに止まる（上書きの根拠に記録しない）。
    """
    now = _worktree_digests(s, paths)
    changed = sorted(path for path in set(now) | set(checked) if now.get(path) != checked.get(path))
    if changed:
        raise _Stop(
            "precondition", f"同期を始めた後に {', '.join(changed)} が変わったので、反映しなかった。編集を終えてから同期をもう一度実行する"
        )
    return now


def _digest(held: tuple[bytes, bool]) -> list[Any]:
    """ファイルの（中身, 実行ビット）を、記録に書ける形（JSON の配列）にする。"""
    return [hashlib.sha256(held[0]).hexdigest(), held[1]]


def _scratch_index(s: _Sync, index: Path) -> Git:
    """利用者の索引の代わりに `index` を読み書きする `Git`（環境変数を渡せるのは `run_bytes` の起動だけ）。"""
    base_env = {} if s.git.env is None else s.git.env
    return dataclasses.replace(s.git, env={**base_env, "GIT_INDEX_FILE": str(index)})


def _on_disk(s: Union[_Sync, Path], path: str) -> Union[None, Literal[False], tuple[bytes, bool]]:
    """worktree（`_Sync` かその根）の `path` の（中身, 実行ビット）。無ければ None、通常ファイルでなければ False（リンクはたどらない）。"""
    return _on_disk_at((s if isinstance(s, Path) else s.root) / path)


def _on_disk_at(file: Path) -> Union[None, Literal[False], tuple[bytes, bool]]:
    """`file` の（中身, 実行ビット）。無ければ None、通常ファイルでなければ False（リンクはたどらない）。"""
    try:
        st = os.lstat(file)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いことは「無い」として呼び出し元が扱い方を決める（取り出すか、残して止まる）
        return None
    if not stat.S_ISREG(st.st_mode):
        return False
    return file.read_bytes(), bool(st.st_mode & 0o111)


def _blob_id(data: bytes, length: int) -> str:
    """`data` をそのまま blob にしたときの id（SHA-1 か SHA-256。`length` は比べる id の長さ）。Git を起動せずに求める。"""
    digest = hashlib.sha1 if length == 40 else hashlib.sha256
    return digest(b"blob %d\0" % len(data) + data).hexdigest()


def _check_outgoing(s: _Sync, files: Sequence[_Doc], tip: str, head: str) -> None:
    docs = command.issue_docs
    migration, faults = ([], []) if docs is None else docs.migration_commits(s.git, s.root, tip, head)
    if faults:
        raise _Stop("precondition", "作業場所の Issue の文書の移行のコミットを送れない: " + "; ".join(faults))
    # 旧いパスに許すのは、同期が三者の比べで確かめた中身のまま消すことだけである（今の実行で確かめたものと、反映の記録に残したもの）
    held = plan_files.read_json(s.saved)
    recorded = _removed_map(held) if isinstance(held, dict) and held.get("record_head") == s.head else {}
    found = outgoing_errors(s.git, tip, head, [doc.dest for doc in files], migration, {**recorded, **s.verified})
    if found:
        raise _Stop("refused", "手元のコミットを公開できないので送らない: " + "; ".join(found))


def _commit(s: _Sync, files: Sequence[_Doc], local: str, checked: Mapping[str, Any]) -> None:
    """承認した HEAD の中身を、対象のファイルだけのコミットにする。コミットの直後に中断した再実行は、コミットしない。

    読み元と反映先が同じパスなら、これまでと同じく `checkout` と `commit` の 2 回で反映する。旧い形で承認した文書
    （読み元と反映先が違う）が 1 つでもあれば、読み元の blob とモードをそのまま反映先のパスへ置いたコミットを、一時の索引で作る
    （worktreeへ書いて `git add` すると、パスごとの clean フィルターで本文が変わり、承認したモードも入らないため）。
    """
    made: Optional[str] = None
    if _differing(s, local, files):
        approved = _issue_listing(s, s.head)
        if any(doc.source != doc.dest or _real(approved, doc.source) != _layout_view(s, s.head, files)[doc.dest] for doc in files):
            made = _commit_moved(s, files, local, checked)
        else:
            dests = [doc.dest for doc in files]
            s.git.checkout_paths(s.head, dests)
            s.git.run("commit", "-q", "-m", _COMMIT_MESSAGE.format(head=s.head), "--", *dests)
    saved: dict[str, Any] = {"record_head": s.head, "commit": made or s.git.rev_parse("HEAD")}
    if s.verified:  # 消した旧いパスがあるときだけ残す。記録したコミットから同期をもう一度実行したときも、送る直前の確かめに使う
        saved["removed"] = {p: list(v) for p, v in s.verified.items()}
    plan_files.write_json(s.saved, saved)


def _commit_moved(s: _Sync, files: Sequence[_Doc], local: str, checked: Mapping[str, Any]) -> str:
    """読み元の blob とモードを反映先のパスへ置いたコミットを、一時の索引で作り、手元のブランチ（`local` から）を進めて、その SHA を返す。

    違う文書だけを置き、利用者の索引とworktreeは対象のパス以外へ触れない。旧いパスが手元にあれば同じコミットで消す。
    Git の起動は文書の数によらず 6 回（新しい形のままの反映は `checkout` と `commit` の 2 回）。増える 4 回は、利用者の索引に
    触れずに名前を変えたコミットを作るため（`read-tree`・`update-index`・`write-tree`・`commit-tree`）と、手元の HEAD と同じとき
    だけブランチを進めるため（`update-ref`）である。代案の `git commit` に一時の索引を渡す形は 3 回を 1 回にできるが、フックが
    一時の索引を利用者の索引として扱い、worktree の全体を差分に数える。`git add` の形はパスごとの clean フィルターで本文を変え、
    承認したモードも入らない。HEAD は呼び出し元が解決した `local` を使い、索引と worktree は `_checkout_changed_paths` の 1 回でそろえる。
    """
    approved = _layout_view(s, s.head, files)
    entries = []
    removed = []
    for doc in files:
        mode, oid = approved[doc.dest]
        if mode not in REGULAR_MODES:
            raise _Stop("refused", f"承認した HEAD の {doc.source} が通常のファイルでない")
        entries.append(f"{mode} {oid}\t{doc.dest}\n")
        if doc.source != doc.dest and doc.source in s.verified:  # 手元に残る旧いパスは同じコミットで消す（`_tip_after_checks` が照らした）
            entries.append(f"0 {'0' * len(oid)}\t{doc.source}\n")
            removed.append(doc.source)
    head = local
    with tempfile.TemporaryDirectory() as tmp:
        _write_bodies(s, [oid for oid in s.bodies if oid in {o for _, o in approved.values()}])
        scratch = _scratch_index(s, Path(tmp) / "index")
        # 環境変数を渡せるのは `run_bytes` の起動だけ（`run` は渡さず、利用者の索引を読み書きしてしまう）
        scratch.run_bytes("read-tree", head)
        scratch.run_bytes("update-index", "--add", "--index-info", stdin="".join(entries).encode("utf-8"))
        tree = scratch.run_bytes("write-tree").decode().strip()
    new = s.git.run("commit-tree", tree, "-p", head, "-m", _COMMIT_MESSAGE.format(head=s.head)).strip()
    # HEAD を進める前に記録する。中断した次の実行は、この記録があるときだけ索引と worktree をそろえ直す（`_resume_moved`）
    # worktree の中身も記録し、中断の後に変わっていないファイルだけを上書きする根拠にする
    # 消す旧いパスも記録し、中断の後の続き（`_resume_moved`）が、消した旧いパスの索引と worktree を照らしてそろえられるようにする
    worktree = _unchanged_since_check(s, [*(doc.dest for doc in files), *removed], checked)
    pending = {"from": head, "to": new, "worktree": worktree, "removed": {p: list(s.verified[p]) for p in removed}}
    plan_files.write_json(s.saved, {"record_head": s.head, "pending": pending})
    s.git.run("update-ref", "-m", "承認した文書を反映する", "HEAD", new, head)
    # 利用者の索引とworktreeは、対象のパスだけを新しいコミットの中身にそろえる。ここで中断しても、次の実行の
    # `_resume_moved` が跡を見分けてそろえ直す
    _checkout_changed_paths(s, head, new)
    return new


def _write_bodies(s: _Sync, oids: Sequence[str]) -> None:
    """写しで変えた本文を、パスごとのフィルターを当てずに blob にする（移行と同じ部品。git の起動は 1 回）。"""
    docs = command.issue_docs
    if not oids or docs is None:
        return
    if docs.raw_blobs(s.git, [s.bodies[oid] for oid in oids]) != list(oids):
        raise _Stop("precondition", "変えた本文の blob の ID がプロセスの中で求めた値と違う")


def _checkout_changed_paths(s: _Sync, old: str, new: str) -> None:
    """HEAD を `old` から `new` へ進めた後に、変わったパスの索引と worktree を `new` の中身にそろえる。

    旧い形で承認した文書を変換して反映するときも、`update-index` と `checkout-index -f` ではなくこの 1 回でそろえる（#5300）。
    利用者のほかのステージを保ち、中断の跡の続き（`_resume_moved`）がこの形を前提にしているためである。

    `git checkout <commit> -- <paths>` は worktree と索引を確かめずに上書きするので使わない。2 つのツリーのマージ
    （`read-tree -m -u`）は、そろえるパスの索引が `old` とも `new` とも違うとき（ステージした変更）と、worktree が索引と
    違うとき（保存した編集・追跡していないファイル）に、どのファイルも書き換えずに失敗する。最後の確かめ
    （`_unchanged_since_check`）の後に保存・ステージした変更も、こうして残る。`old` と `new` で同じパスには触れない。
    """
    done = s.git.attempt("read-tree", "-m", "-u", old, new)
    if done.returncode != 0:
        raise _Stop(
            "precondition",
            "反映する文書に同期を始めた後の変更（保存した編集かステージした内容）があるので、上書きせずに残した。"
            "手元のブランチは承認した文書のコミットへ進めてある。手元の内容を残すなら先に別の場所へコピーし、"
            "その文書を `git checkout HEAD -- <パス>` で取り出してから、同期をもう一度実行する: " + mask_urls(done.stderr.strip()),
        )


def _push_documents(s: _Sync, files: Sequence[_Doc], tip: str) -> str:
    """HEAD の中身と送るコミットを照らし、照らした SHA を送って、届いたことを確かめる。"""
    sha = s.git.rev_parse("HEAD")
    wrong = _differing(s, sha, files)
    if wrong:
        raise _Stop("refused", f"コミットの中身が承認した HEAD と違うので送らない: {', '.join(wrong)}")
    _check_outgoing(s, files, tip, sha)
    _note_missing(s, files, sha)
    refspec = f"{sha}:refs/heads/{s.branch}"
    done = s.git.attempt("push", "--no-follow-tags", "--recurse-submodules=no", "--", s.url, refspec)
    if done.returncode != 0:
        hint = f"文書のコミットを送り先の {s.branch} のHEADの上へ載せ直して（git rebase。マージのコミットは作らない）打ち直す"
        raise _Stop("precondition", f"{s.branch} への push が拒否された。{hint}: {mask_urls(done.stderr.strip())}")
    if not s.git.is_ancestor(sha, _tip(s)):
        raise _Stop("precondition", f"push の後の {s.branch} に文書のコミット {sha} が無い")
    return f"承認した文書を {s.branch} へ反映した（{sha}）"
