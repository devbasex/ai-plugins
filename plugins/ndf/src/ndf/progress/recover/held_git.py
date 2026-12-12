"""held_commits の停止で、承認した push 先へだけ照会・取得・push する隔離した git（#4987 の「push 先の固定」）。

通信する git は、利用者の設定を読まない bare リポジトリで、一時的なリモート `ndf-held` に対して打つ。リモートの名前や URL を
利用者のリポジトリの git に渡すと、打つたびに共有の設定（`url.*.pushInsteadOf`・`remote.<名前>.pushurl` など）が効き、確かめた
URL と別の push 先へ送りうるためである。認証と通信の設定は、決めたキーだけを打つたびに環境変数で渡し、設定ファイルへ書かない。
"""

from __future__ import annotations

import functools
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Optional
from urllib.parse import SplitResult, urlsplit

from ndf.adapters import git, git_isolated, run_log
from ndf.core import places

REMOTE = "ndf-held"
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


def _web(parts: SplitResult) -> bool:
    return parts.scheme in ("http", "https")


def _host(parts: SplitResult) -> str:
    return parts.netloc.rpartition("@")[2]


def without_credentials(url: str) -> str:
    """URL から認証情報を除いた形。HTTP(S) は利用者の欄ごと、ほかはパスワードを持つときだけ利用者名を残して除く。"""
    if "://" not in url:
        return url
    parts = urlsplit(url)
    if _web(parts):
        return parts._replace(netloc=_host(parts)).geturl()
    if parts.password is None:
        return url
    return parts._replace(netloc=f"{parts.username}@{_host(parts)}").geturl()


def carries_credential(url: str) -> bool:
    """URL がパスワードかトークンを含むか（通信すると `git-remote-https` の引数や追跡の出力に出る）。"""
    if "://" not in url:
        return False
    parts = urlsplit(url)
    return parts.password is not None or (_web(parts) and parts.username is not None and run_log.redact(parts.username) != parts.username)


def _url_matches(subsection: str, url: str) -> bool:
    """`credential.<URL>.*`・`http.<URL>.*` の URL が push 先に当たるか（スキーム・ホストが同じで、パスが前方一致）。"""
    if "://" not in subsection or "://" not in url:
        return False
    want, got = urlsplit(subsection), urlsplit(url)
    if (want.scheme, _host(want).lower()) != (got.scheme, _host(got).lower()):
        return False
    if want.username is not None and want.username != got.username:
        return False
    prefix = want.path.rstrip("/")
    return got.path == prefix or got.path.startswith(f"{prefix}/")


def passed_config(entries: Sequence[tuple[str, str]], url: str) -> list[tuple[str, str]]:
    """利用者の設定の（キー, 値）のうち、通信する git に渡すもの（定義の順。`credential.helper` の空の値による打ち消しを保つ）。"""
    found = []
    for key, value in entries:
        section, _, rest = key.partition(".")
        subsection, _, name = rest.rpartition(".")
        if not subsection:
            ok = key in _PLAIN_KEYS
        else:
            ok = f"{section}.{name}" in _URL_KEYS and _url_matches(subsection, url)
        if ok:
            found.append((key, value))
    return found


def _runner_git(cwd: Path, env: dict[str, str]) -> git.Git:
    return git.Git(cwd, functools.partial(git.run_git, env=env), env)


def _user_config(user: git.Git) -> list[tuple[str, str]]:
    raw = user.run("config", "--null", "--list")
    return [(key, value) for key, _, value in (entry.partition("\n") for entry in raw.split("\0") if entry)]


def approved_url(user: git.Git, remote: str, expected: str) -> str:
    """利用者のリポジトリでリモートの push の URL を 1 回だけ解く。1 つでなく、停止の push 先と違い、認証情報を含めば断る。"""
    urls = user.push_urls(remote)
    if len(urls) != 1:
        raise HeldGitError(f"リモート {remote} の push の URL が 1 つでない（{len(urls)} 個）", retry=True)
    url = urls[0]
    if carries_credential(url):
        raise HeldGitError(f"リモート {remote} の URL が認証情報を含むので通信しない。認証情報を git の credential helper へ移す")
    if without_credentials(url) != without_credentials(expected):
        raise HeldGitError(f"リモート {remote} の push の URL が、停止の時の push 先と違う", retry=True)
    return url


class Isolated:
    """停止ごとの隔離した bare リポジトリ `folder`。"""

    def __init__(self, folder: Path, url: str, config: Sequence[tuple[str, str]]) -> None:
        self.folder, self.url = folder, url
        self._config = [*config, ("http.followRedirects", "false")]

    @property
    def git(self) -> git.Git:
        """通信しない git（認証の設定を渡さない）。"""
        return _runner_git(self.folder, git_isolated.bare_env(self.folder))

    @property
    def remote(self) -> git.Git:
        """通信する git（認証と通信の設定を、この起動の環境変数だけで渡す）。"""
        return _runner_git(self.folder, git_isolated.bare_env(self.folder, self._config))

    def verify(self) -> None:
        """push 先を確かめ直す: `ndf-held` の URL が、解いた URL のままか。"""
        local = self.git
        if local.fetch_urls().get(REMOTE) != self.url or local.push_urls(REMOTE) != [self.url]:
            raise HeldGitError("隔離したリポジトリの push 先が、承認した push 先と違う", retry=True)

    def heads(self, *refs: str) -> list[Optional[str]]:
        """push 先の git ref の今の先頭（無い git ref は None）。"""
        remote = self.remote
        return [remote.remote_head(REMOTE, ref.removeprefix(git.HEADS)) for ref in refs]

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
        with tempfile.TemporaryDirectory(prefix="ndf-held-", dir=self.folder.parent) as parent:
            tree = Path(parent) / "merge"
            self.git.run("worktree", "add", "-q", "--detach", str(tree), head)
            try:
                work = _runner_git(tree, git_isolated.linked_env(self.folder, tree.name, tree))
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
                self.git.run("worktree", "remove", "--force", str(tree))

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
        work = _runner_git(self.folder, {**git_isolated.bare_env(self.folder), **env})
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


def open_isolated(user_dir: Path, folder: Path, remote: str, expected: str) -> Isolated:
    """push 先を解いて確かめ、隔離した bare リポジトリを開く（無ければ作る）。"""
    user = git.Git(user_dir)
    url = approved_url(user, remote, expected)
    found = Isolated(folder, url, passed_config(_user_config(user), url))
    if not (folder / "config").is_file():
        _create_bare(user, user_dir, found)
    found.verify()
    return found


def _create_bare(user: git.Git, user_dir: Path, iso: Isolated) -> None:
    fmt = user.run("rev-parse", "--show-object-format").strip()
    iso.folder.mkdir(parents=True, exist_ok=True)
    iso.git.run("init", "-q", "--bare", f"--object-format={fmt}")
    alternates = iso.folder / "objects" / "info" / "alternates"
    alternates.parent.mkdir(parents=True, exist_ok=True)
    alternates.write_bytes(os.fsencode(places.common_dir(user_dir) / "objects") + b"\n")
    iso.git.run("config", f"remote.{REMOTE}.url", iso.url)
    for key in ("user.name", "user.email"):
        value = user.attempt("config", "--get", key).stdout.strip()
        if value:
            iso.git.run("config", key, value)


def update_local(iso: Isolated, worktree: Path, branch_ref: str, head: str, merge: str, ref: str) -> None:
    """利用者の作業場所が停止のときと同じブランチ・HEAD で変更が無ければ、`merge` へ fast-forward で進める（ほかは触れない）。

    無視対象のファイルとぶつかれば、上書きせずに断る（`--no-overwrite-ignore`。`git status` は無視対象を列挙しない）。"""
    if not worktree.is_dir():
        return
    work = git.Git(worktree)
    on = work.attempt("symbolic-ref", "-q", "HEAD").stdout.strip()
    if on != branch_ref or work.commit_or_none("HEAD") != head or work.run("status", "--porcelain").strip():
        return
    fetched = work.fetch(str(iso.folder), ref)
    if fetched.returncode != 0:
        raise HeldGitError(f"隔離したリポジトリから {merge} を持ってこられない: {fetched.stderr.strip()}")
    done = work.merge_ff(merge, "--no-overwrite-ignore")
    if done.returncode != 0:
        raise HeldGitError(
            f"作業場所 {worktree} を進めると無視対象のファイルを上書きするので止めた。ファイルを移してから同じ recover を再実行する: "
            f"{done.stderr.strip()}"
        )
