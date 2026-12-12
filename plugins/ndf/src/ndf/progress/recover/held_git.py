"""held_commits の停止で、承認した push 先へだけ照会・取得・push する隔離した git（#4987 の「push 先の固定」）。

通信する git は、利用者の設定を読まない bare リポジトリで、一時的なリモート `ndf-held` に対して打つ。リモートの名前や URL を
利用者のリポジトリの git に渡すと、打つたびに共有の設定（`url.*.pushInsteadOf`・`remote.<名前>.pushurl` など）が効き、確かめた
URL と別の push 先へ送りうるためである。認証と通信の設定は、決めたキーだけを打つたびに環境変数で渡し、設定ファイルへ書かない。
"""

from __future__ import annotations

import functools
import os
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Optional

from ndf.adapters import git, git_isolated, git_remote, run_log
from ndf.core import places

REMOTE = "ndf-held"
# 隔離したリポジトリの中の、マージに使う一時的な作業場所の名前（中断で残っても、次のマージか停止の片付けが消す）
_MERGE_TREE = "merge-work"
# 利用者の実効の設定から渡すキー（git はセクション名と変数名を小文字で出す）。URL の付くキーは push 先に当たるものだけ
_PLAIN_KEYS = frozenset(
    (
        "credential.helper",
        "credential.username",
        "credential.usehttppath",
        "core.sshcommand",
        "http.extraheader",
        "http.proxy",
        "http.sslcainfo",
        "http.sslcapath",
    )
)
_URL_KEYS = frozenset(("credential.helper", "credential.username", "http.extraheader", "http.proxy"))


class HeldGitError(Exception):
    """隔離した git の操作を断る理由の文。`retry` が真なら、工程を再実行して改めて質問する。"""

    def __init__(self, detail: str, *, retry: bool = False) -> None:
        super().__init__(detail)
        self.detail, self.retry = detail, retry


def passed_config(entries: Sequence[tuple[str, str]], url: str) -> list[tuple[str, str]]:
    """利用者の設定の（キー, 値）のうち、通信する git に渡すもの（定義の順。`credential.helper` の空の値による打ち消しを保つ）。"""
    found = []
    for key, value in entries:
        section, _, rest = key.partition(".")
        subsection, _, name = rest.rpartition(".")
        if not subsection:
            if key in _PLAIN_KEYS:
                found.append((key, value))
        elif f"{section}.{name}" in _URL_KEYS:
            matched = git_remote.config_subsection(subsection, url)
            if matched is not None:
                found.append((f"{section}.{matched}.{name}", value))
    # URL の利用者名は、通信する URL から除いて環境変数で渡す（トークンのことがあり、引数と設定ファイルに残さない）
    user = git_remote.web_username(url)
    return found if user is None else [*found, ("credential.username", user)]


def _runner_git(cwd: Path, env: dict[str, str], deadline: Optional[float]) -> git.Git:
    return git.Git(cwd, functools.partial(git.run_git, env=env), env, deadline)


def _user_config(user: git.Git) -> list[tuple[str, str]]:
    raw = user.run("config", "--null", "--list")
    return [(key, value) for key, _, value in (entry.partition("\n") for entry in raw.split("\0") if entry)]


def approved_url(user: git.Git, remote: str, expected: str) -> str:
    """利用者のリポジトリでリモートの push の URL を 1 回だけ解く。1 つでない・停止の push 先と違う・認証情報を含む・相対パスのどれかなら断る。"""
    urls = user.push_urls(remote)
    if len(urls) != 1:
        raise HeldGitError(f"リモート {remote} の push の URL が 1 つでない（{len(urls)} 個）", retry=True)
    url = urls[0]
    if git_remote.carries_credential(url):
        raise HeldGitError(
            f"リモート {remote} の URL が認証情報（パスワード・トークン・クエリ）を含むので通信しない。認証情報を git の credential helper へ移す"
        )
    if git_remote.is_relative_path(url):
        raise HeldGitError(f"リモート {remote} の push の URL が相対パスなので通信しない。絶対パスに直す", retry=True)
    if git_remote.without_credentials(url) != git_remote.without_credentials(expected):
        raise HeldGitError(f"リモート {remote} の push の URL が、停止の時の push 先と違う", retry=True)
    return url


class Isolated:
    """停止ごとの隔離した bare リポジトリ `folder`。`url` は認証情報の無い push 先、`deadline` は git の起動の締め切り。"""

    def __init__(self, folder: Path, url: str, config: Sequence[tuple[str, str]], deadline: Optional[float] = None) -> None:
        self.folder, self.url, self.deadline = folder, url, deadline
        self._config = [*config, ("http.followRedirects", "false")]

    @property
    def git(self) -> git.Git:
        """通信しない git（認証の設定を渡さない）。"""
        return _runner_git(self.folder, git_isolated.bare_env(self.folder), self.deadline)

    @property
    def remote(self) -> git.Git:
        """通信する git（認証と通信の設定を、この起動の環境変数だけで渡す）。"""
        return _runner_git(self.folder, git_isolated.bare_env(self.folder, self._config), self.deadline)

    def verify(self) -> None:
        """push 先を確かめ直す: `ndf-held` の URL が、解いた URL のままか。"""
        local = self.git
        if local.fetch_urls().get(REMOTE) != self.url or local.push_urls(REMOTE) != [self.url]:
            raise HeldGitError("隔離したリポジトリの push 先が、承認した push 先と違う", retry=True)

    def heads(self, *refs: str) -> list[Optional[str]]:
        """push 先の git ref（完全な名前）の今の先頭（無い git ref は None）。何件でも 1 回の照会で読む。"""
        return git_remote.remote_tips(self.remote, REMOTE, *refs)

    def fetch(self, *refs: str) -> None:
        done = self.remote.fetch(REMOTE, *refs)
        if done.returncode != 0:
            raise HeldGitError(f"push 先から取得できない: {run_log.redact(git.mask_urls(done.stderr.strip()))}")

    def has(self, sha: str) -> bool:
        return self.git.commit_or_none(sha) is not None

    def contains(self, head: str, commit: str, ref: str) -> bool:
        """push 先の `ref` の先頭 `head` が `commit` を含むか（同じでなければ取得して祖先かを調べる）。"""
        if head == commit:
            return True
        self.fetch(ref)
        return self.git.is_ancestor(commit, head)

    def merge(self, head: str, others: Sequence[str]) -> str:
        """一時的な作業場所で `head` に `others` を 1 回のマージでまとめ、できたコミットを返す。衝突すれば作業場所を消して断る。"""
        tree = self.folder / _MERGE_TREE
        self._drop_merge_tree()  # 前のマージが中断して残した作業場所
        try:
            self.git.run("worktree", "add", "-q", "--detach", str(tree), head)
            # 管理のディレクトリの名前は git が決めるので、作業場所の `.git` から読む
            admin = Path((tree / ".git").read_text(encoding="utf-8").removeprefix("gitdir:").strip())
            work = _runner_git(tree, git_isolated.linked_env(self.folder, admin.name, tree), self.deadline)
            done = work.attempt("merge", "-m", "Merge: 利用者が公開を承認したコミットをマージする", *others)
            if done.returncode != 0:
                files = sorted({path for path, _ in work.unmerged_entries()})
                shown = "、".join(files) if files else done.stdout.strip() or done.stderr.strip()
                raise HeldGitError(
                    f"マージが衝突したので何も送らない（衝突したファイル: {shown}）。手元で更新前の SHA をマージして衝突を解き、"
                    "コミットした後に ndf progress retry で工程を再実行する"
                )
            return work.run("rev-parse", "HEAD").strip()
        finally:
            self._drop_merge_tree()

    def _drop_merge_tree(self) -> None:
        """マージ用の作業場所と、その管理のディレクトリを消す（git を起動しないので、締め切りの後でも消せる）。"""
        for left in (self.folder / _MERGE_TREE, self.folder / "worktrees"):
            if left.exists():
                shutil.rmtree(left)

    def added(self, commit: str, base: str) -> set[str]:
        """`base` から届かず `commit` から届くコミット。"""
        return set(self.git.run("rev-list", commit, f"^{base}").split())

    def keep(self, commit: str, ref: str) -> None:
        """隔離したリポジトリの git ref `ref` に `commit` を置く（中断の後の再開が同じコミットを送る）。"""
        self.git.run("push", "-q", ".", f"{commit}:{ref}")

    def backup_commit(self, before: str, message: str, at: str) -> str:
        """木が `before` と同じで親が `before` の退避用のコミット。停止の値だけで決まるので、再実行しても同じ SHA になる。"""
        who = {"NAME": "NDF", "EMAIL": "noreply@localhost", "DATE": at}
        env = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER") for key, value in who.items()}
        work = _runner_git(self.folder, {**git_isolated.bare_env(self.folder), **env}, self.deadline)
        return work.run("commit-tree", f"{before}^{{tree}}", "-p", before, "-m", message).strip()

    def push(self, leases: Sequence[tuple[str, str]], refspecs: Sequence[str]) -> Optional[str]:
        """期待値（git ref, SHA。空は「無い」）を条件にした 1 回の atomic push。拒まれれば伏せた標準エラー、通れば None。"""
        expected = [f"--force-with-lease={ref}:{sha}" for ref, sha in leases]
        done = self.remote.attempt("push", "--atomic", *expected, "--", REMOTE, *refspecs)
        if done.returncode == 0:
            return None
        said = run_log.redact(git.mask_urls(done.stderr.strip()))
        if "redirect" in said.lower():
            said += "（リダイレクトは追わない。リモートの URL を転送先へ直してから ndf progress retry で再実行する）"
        return said


def open_isolated(user_dir: Path, folder: Path, remote: str, expected: str, deadline: Optional[float] = None) -> Isolated:
    """push 先を解いて確かめ、隔離した bare リポジトリを開く（無ければ作る）。"""
    user = git.Git(user_dir, deadline=deadline)
    url = approved_url(user, remote, expected)
    config = passed_config(_user_config(user), url)
    found = Isolated(folder, git_remote.without_credentials(url), config, deadline)
    if not folder.is_dir():
        _create_bare(user, user_dir, found)
    found.verify()
    return found


def _create_bare(user: git.Git, user_dir: Path, iso: Isolated) -> None:
    """隣のディレクトリで作り終えてから名前を変えて置く。途中で中断しても、`iso.folder` に作りかけのリポジトリは現れない。"""
    made = Isolated(iso.folder.with_name(f"{iso.folder.name}.new"), iso.url, (), iso.deadline)
    if made.folder.exists():  # 前の作成が中断して残したもの
        shutil.rmtree(made.folder)
    made.folder.mkdir(parents=True)
    fmt = user.run("rev-parse", "--show-object-format").strip()
    made.git.run("init", "-q", "--bare", f"--object-format={fmt}")
    alternates = made.folder / "objects" / "info" / "alternates"
    alternates.parent.mkdir(parents=True, exist_ok=True)
    alternates.write_bytes(os.fsencode(places.common_dir(user_dir) / "objects") + b"\n")
    made.git.run("config", f"remote.{REMOTE}.url", iso.url)
    for key in ("user.name", "user.email"):
        value = user.attempt("config", "--get", key).stdout.strip()
        if value:
            made.git.run("config", key, value)
    made.folder.rename(iso.folder)


def _as_stopped(work: git.Git, branch_ref: str, head: str) -> bool:
    """作業場所が停止のときと同じブランチ・HEAD で、変更が無いか。"""
    on = work.attempt("symbolic-ref", "-q", "HEAD").stdout.strip()
    return on == branch_ref and work.commit_or_none("HEAD") == head and not work.run("status", "--porcelain").strip()


def update_local(iso: Isolated, worktree: Path, branch_ref: str, head: str, merge: str, ref: str) -> None:
    """利用者の作業場所が停止のときと同じブランチ・HEAD で変更が無ければ、`merge` へ fast-forward で進める（ほかは触れない）。

    取得の間に利用者がブランチを切り替えうるので、取得の後、進める直前に同じ確かめをやり直す。締め切りは掛けない（作業場所を
    進めている途中の git を打ち切らない）。無視対象のファイルとぶつかれば、上書きせずに断る（`--no-overwrite-ignore`。
    `git status` は無視対象を列挙しない）。"""
    if not worktree.is_dir():
        return
    work = git.Git(worktree)
    if not _as_stopped(work, branch_ref, head):
        return
    fetched = work.fetch(str(iso.folder), ref)
    if fetched.returncode != 0:
        raise HeldGitError(f"隔離したリポジトリから {merge} を持ってこられない: {fetched.stderr.strip()}")
    if not _as_stopped(work, branch_ref, head):
        return
    done = work.merge_ff(merge, "--no-overwrite-ignore")
    if done.returncode != 0:
        raise HeldGitError(
            f"作業場所 {worktree} を進めると無視対象のファイルを上書きするので止めた。ファイルを移してから同じ recover を再実行する: "
            f"{done.stderr.strip()}"
        )
