"""リモートの push の送り先の URL と取得元の通信を確かめ、リモートの参照とファイルの本文を参照を作らずに取得する（`ndf.adapters.git` の
行数の上限のため分けた）。

push の URL は、ブランチの削除（`release_ports`）と設計文書の反映（`units_sync`）が、同じ確かめを使う。

参照の取得（`fetch_ref`）は `FETCH_HEAD` のファイルを読まない。取得の後に同じリポジトリでほかの取得が `FETCH_HEAD` を書き換えると、
別の取得先のコミットを取り違えるためである（#3317・PR 5319 の r3-5・r4-3）。PR の HEAD の取得（`pull_pins.fetch_pull`）と、
書き足しの後の HEAD の確かめと片付け（`release_local.check_after_guide`・`release_ports._Real.pushed_head`）が、同じ取得を使う。

cross-review が修正担当に README を手順として渡すかを決めるときは（#5233。`reviewed_pr.readme_source_ok`・`fixer._commit_decl`）、
次の 2 つを使う。
- `transport_verified`: 取得元の URL の形（`git_parse.source_of_url`）に加え、Git と SSH の設定で、その取得の相手の検証が有効で、
  HTTPS の転送に従わないかを確かめる。確かめられない設定があれば偽にする。理由の文に URL も設定のキーも入れない
- `ensure_blob`: コミットのツリーの 1 つのファイルの種類と本文の有無を、手元に無いオブジェクトを読まずに確かめ、本文だけが
  手元に無ければその blob だけを取得する。ツリーが欠けていれば取得せずに `treeless` を返す
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from typing import Literal, Optional

from ndf.adapters.git import END_OF_OPTIONS, REGULAR_MODES, Git, GitError, RemoteSource, github_target, mask_urls
from ndf.adapters.git_parse import NO_REDIRECTS, SURROGATE


def push_url(g: Git, repo: str, url: Optional[str] = None) -> tuple[Optional[str], list[str]]:
    """`repo` へ送る URL を確かめる。通れば（URL, []）、違えば（None, 理由）。URL を使う通信はしない。

    `url` を渡せば設定を読み直さず、同じ値を確かめる。
    """
    if url is None:
        urls = g.push_urls(g.remote())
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
    if rewrites_again(g, url):
        detail = "insteadOf・pushInsteadOf の設定か、URL と同じ名前のリモートがある"
        return None, [f"push の URL（{target.repo}）を git がもう一度読み替える（{detail}）"]
    return url, []


# git が URL の先頭を置き換える設定のキー（git はキーのセクション名と変数名を小文字で出す）
_REWRITE_KEYS = r"^url\..*\.(insteadof|pushinsteadof)$"


def rewrites_again(g: Git, url: str) -> bool:
    """`url` を `git fetch`・`git push` の引数に渡すと、git が別の値に読み替えうるか（`push_url` の確かめ。`Git` から移した）。

    `insteadOf`・`pushInsteadOf` の置き換え元が URL の先頭に一致するか、URL と同じ名前のリモートがあれば真。
    """
    args = ("config", "--null", "--get-regexp", _REWRITE_KEYS)
    done = g.attempt(*args)
    if done.returncode not in (0, 1):  # 1 は一致する設定が無い
        raise GitError(mask_urls(f"git {' '.join(args)} が失敗（終了コード {done.returncode}）: {done.stderr.strip()}"))
    for entry in done.stdout.split("\0"):
        _, has_value, prefix = entry.partition("\n")
        if has_value and url.startswith(prefix):
            return True
    return url in g.run("remote").splitlines()


# `git fetch --porcelain` を知らない Git（2.41 未満）が未知のオプションで返す終了コード（parse-options の使い方の誤り）
USAGE_ERROR = 129
# `--porcelain` の取得に必要な Git のバージョン
PORCELAIN_GIT = "2.41"


class FetchUnsupported(GitError):
    """この Git では参照を作らずに取得できない（`fetch --porcelain` が無く、SHA を指定した取得もリモートが受けない）。"""


def fetched_shas(porcelain: str) -> list[str]:
    """`git fetch --porcelain` の出力から、`FETCH_HEAD` の行の SHA を refspec の順に返す（`Git.fetch_reported` の出力）。"""
    return [parts[2] for parts in (line.split(" ") for line in porcelain.splitlines()) if len(parts) == 4 and parts[3] == "FETCH_HEAD"]


def fetch_ref(g: Git, remote: str, ref: str, *, probe: bool = False, reuse: bool = False) -> str:
    """リモート `remote` の参照 `ref`（`refs/...` の完全な名前）を取得し、取得した SHA を返す。

    取得先を持たない refspec を `--porcelain` で 1 回取得し（`Git.fetch_reported`）、出力の `FETCH_HEAD` の行から SHA を読む。
    `--porcelain` を知らない Git（2.41 未満）では、`ls-remote` で `ref` と名前が同じ行の SHA を読み、その SHA を取得する（PR 5177 の r7-2・
    PR 5319 の r4-5）。取得できない・SHA を読めない・`ref` が無ければ `GitError`、代わりの経路の取得をリモートが受けなければ
    Git の要件を書いた `FetchUnsupported`。

    `probe` なら確かめのための取得にする（#5233 の F5）。Git のバージョンによらず `ls-remote` の出力の SHA を、作業場所の参照・`FETCH_HEAD`・
    設定を変えない取得（`Git.fetch_commits` の `probe`）で取得する。`FETCH_HEAD` を書かない取得では `--porcelain` の出力が空に
    なるので使わない。照会・取得のどの失敗も `GitError`（`--porcelain` を前提にした `FetchUnsupported` は送出しない）。

    `reuse` は `probe` と一緒に渡し、照会した SHA のコミットが手元にあれば取得しない。コミットがあるかは `cat-file` 1 回で確かめる。
    手元にあれば、git の起動は照会と確認の 2 回で済む。確かめずにいつも取得する案では、`fetch` が通信しなくても子の `rev-list` を
    起動するので 3 回になる。手元に無ければ、確認の 1 回が増える。そのため、先頭がふつう手元にある呼び手だけが渡す（`brief` は、
    マージ先を取得する `run` と同じ作業場所で実行する。#5304）。"""
    if probe:
        return _fetch_by_sha(g, remote, ref, probe=True, reuse=reuse)
    done = g.fetch_reported(remote, ref)
    if done.returncode == USAGE_ERROR and "porcelain" in done.stderr:
        return _fetch_by_sha(g, remote, ref)
    if done.returncode != 0:
        raise GitError(f"{remote} の {ref} の取得に失敗した: {mask_urls(done.stderr.strip())}")
    fetched = fetched_shas(done.stdout)
    if len(fetched) != 1:
        raise GitError(f"{remote} の {ref} を取得したが、取得した SHA を読めない")
    return fetched[0]


def _fetch_by_sha(g: Git, remote: str, ref: str, probe: bool = False, reuse: bool = False) -> str:
    """`fetch --porcelain` の無い Git と `probe` での `fetch_ref`。`ls-remote` は末尾の一致で当たるので、名前が `ref` と同じ行だけを読む。"""
    listed = g.attempt(*(NO_REDIRECTS if probe else ()), "ls-remote", END_OF_OPTIONS, remote, ref)
    if listed.returncode != 0:
        raise GitError(f"{remote} の {ref} を照会できない: {mask_urls(listed.stderr.strip())}")
    sha = next((s for s, _, name in (line.partition("\t") for line in listed.stdout.splitlines()) if name == ref), None)
    if sha is None:
        raise GitError(f"{remote} に {ref} が無い")
    if reuse and not g.pinned().missing_objects([sha]):
        return sha
    got = g.fetch_commits(remote, [sha], probe=probe)
    if got.returncode != 0 and probe:
        raise GitError(f"{remote} から {ref} の {sha[:12]} の取得に失敗した: {mask_urls(got.stderr.strip())}")
    if got.returncode != 0:
        raise FetchUnsupported(
            f"この Git は fetch --porcelain を持たず（{PORCELAIN_GIT} 未満）、{remote} から {ref} の {sha[:12]} を SHA で取得する"
            f"代わりの経路も失敗した。Git を {PORCELAIN_GIT} 以降へ更新して実行し直す: {mask_urls(got.stderr.strip())}"
        )
    return sha


Blob = Literal["present", "absent", "irregular", "treeless", "missing", "unfetched", "unchecked_source"]
# 本文が手元に無く、取得の前の確かめ（`ensure_blob` の `may_fetch`）が偽だった（取得しない。PR 5622 の r1-2）
UNVERIFIED: Blob = "unchecked_source"
# HTTPS の証明書の検証を切る環境変数
_SSL_OFF = "GIT_SSL_NO_VERIFY"
# git が SSH の起動を差し替える環境変数（あれば何をどの引数で起動するかを確かめられない）
_SSH_OVERRIDES = ("GIT_SSH_COMMAND", "GIT_SSH", "GIT_SSH_VARIANT")
# ユーザー名付きの URL のキーで検証と転送を決める設定（ユーザー情報を除いた URL の照会に当たらない）
_USER_URL_KEYS = r"^http\..*@.*\.(sslverify|followredirects)$"
# git が SSH の起動を差し替える設定
_SSH_KEYS = r"^(core\.sshcommand|ssh\.variant)$"
# GitHub の SSH の接続先（`ssh -G` の hostname と port）
_SSH_CONNECTS = frozenset({("github.com", "22"), ("ssh.github.com", "443")})
# `ssh -G` の時間の上限（秒）。設定を読むだけで接続しない
_SSH_SECONDS = 10


def _ssh_settings(args: list[str]) -> Optional[str]:
    """`ssh -G <args>` の出力（接続はしない）。起動できないか終了コードが 0 でなければ None。テストは差し替える。"""
    try:
        done = subprocess.run(["ssh", "-G", *args], capture_output=True, text=True, timeout=_SSH_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError):  # noqa: NDF401 外部コマンド: ssh を起動できなければ検証を確かめられない
        return None
    return done.stdout if done.returncode == 0 else None


def transport_verified(g: Git, remote: str, source: RemoteSource) -> tuple[bool, str]:
    """リモート `remote` の取得（URL の形は `source`）で、相手の検証が有効で転送に従わないと確かめられたか、と偽の理由。

    リモートヘルパーの設定（`remote.<remote>.vcs`）があれば、取得先を確かめられないので偽。例外は送出しない。"""
    if not source.secure:
        return False, "URL の形が安全でない"
    try:
        helper = g.attempt("config", "--get", f"remote.{remote}.vcs")
        if helper.returncode != 1:
            return False, "リモートヘルパーで取得する設定があるか、設定を読めない"
        return _https_verified(g, source) if source.kind == "https" else _ssh_verified(g, source)
    except GitError:
        return False, "通信の検証を確かめられない（git を起動できない）"


def _unverifiable(detail: str) -> tuple[bool, str]:
    """通信の検証を確かめられないときの偽と理由（`detail` は括弧の中の説明）。"""
    return False, f"通信の検証を確かめられない（{detail}）"


def _https_verified(g: Git, source: RemoteSource) -> tuple[bool, str]:
    """HTTPS の証明書の検証が有効で、転送に従わないか（git config 3 回）。"""
    url = str(source.match_url)
    if _SSL_OFF in os.environ:
        return _unverifiable(f"{_SSL_OFF} がある")
    ssl = g.attempt("config", "--type=bool", "--get-urlmatch", "http.sslVerify", url)
    if ssl.returncode not in (0, 1) or (ssl.returncode == 0 and ssl.stdout.strip() == "false"):
        return _unverifiable("証明書の検証が無効か、設定を読めない")
    follow = g.attempt(*NO_REDIRECTS, "config", "--get-urlmatch", "http.followRedirects", url)
    if follow.returncode != 0 or follow.stdout.strip() != "false":
        return _unverifiable("転送に従う設定がある")
    keyed = g.attempt("config", "--name-only", "--get-regexp", _USER_URL_KEYS)
    if keyed.returncode != 1:
        return _unverifiable("ユーザー名付きの URL の検証か転送の設定がある")
    return True, ""


def _ssh_verified(g: Git, source: RemoteSource) -> tuple[bool, str]:
    """git が取得で起動するのと同じ条件の `ssh -G` で、接続先が GitHub の SSH で、ホストキーを必ず検証するか（git config 1 回と ssh 1 回）。"""
    if any(name in os.environ for name in _SSH_OVERRIDES):
        return False, "通信の検証を確かめられない（SSH の起動を差し替える環境変数がある）"
    custom = g.attempt("config", "--get-regexp", _SSH_KEYS)
    if custom.returncode != 1:
        return False, "通信の検証を確かめられない（SSH の起動を差し替える設定があるか、設定を読めない）"
    port = ["-p", str(source.port)] if source.port is not None else []
    out = _ssh_settings(["-o", "SendEnv=GIT_PROTOCOL", "-l", "git", *port, str(source.host)])
    if out is None:
        return False, "通信の検証を確かめられない（ssh -G が失敗した）"
    conf: dict[str, str] = {}
    for line in out.splitlines():
        key, _, value = line.strip().partition(" ")
        conf.setdefault(key.lower(), value.strip())
    host = conf["hostname"].lower() if "hostname" in conf else None
    if (host, conf.get("port")) not in _SSH_CONNECTS:
        return False, "通信の検証を確かめられない（SSH の接続先が GitHub でない）"
    alias = conf.get("hostkeyalias")
    if alias is not None and alias.lower() != host:
        return False, "通信の検証を確かめられない（ホストキーを別名で照らす設定がある）"
    files = set(conf["userknownhostsfile"].split()) if "userknownhostsfile" in conf else set()
    if conf.get("stricthostkeychecking") != "true" or files <= {"/dev/null"}:
        return False, "通信の検証を確かめられない（ホストキーの検証が無効）"
    # `stricthostkeychecking` は新しく開く接続にだけ効く。ControlPath があると、ホストキーを検証せずに開かれた既存の接続を
    # git の取得が使い回しうるので、検証した証拠にならない（PR 5622 の r1-3）
    if conf.get("controlpath") not in (None, "none"):
        return False, "通信の検証を確かめられない（既存の SSH 接続を使い回す ControlPath の設定がある）"
    return True, ""


def _listed(pinned: Git, commit: str, path: str) -> Optional[tuple[dict[str, str], set[str]]]:
    """パスで絞った `rev-list --objects --missing=print` の（パス → ID・手元に無い ID）。終了コードが 0 でなければ None。"""
    depth = len(path.split("/"))
    args = ("rev-list", "--objects", "--missing=print", f"--filter=tree:{depth}", f"{commit}^{{tree}}", "--", f":(top,literal){path}")
    try:
        raw = pinned.run_bytes(*args).decode("utf-8", SURROGATE)
    except GitError:  # noqa: NDF401 外部コマンド: 根のツリーが手元に無い（bad revision）
        return None
    found: dict[str, str] = {}
    missing: set[str] = set()
    for line in raw.splitlines():
        if line.startswith("?"):
            missing.add(line[1:].strip())
        elif line:
            object_id, _, name = line.partition(" ")
            found[name] = object_id
    return found, missing


def ensure_blob(g: Git, remote: str, commit: str, path: str, *, may_fetch: Optional[Callable[[], bool]] = None) -> Blob:
    """`ensure_blob_id` の、種類と本文の有無だけを返す形。"""
    return ensure_blob_id(g, remote, commit, path, may_fetch=may_fetch)[0]


def ensure_blob_id(
    g: Git, remote: str, commit: str, path: str, *, may_fetch: Optional[Callable[[], bool]] = None
) -> tuple[Blob, Optional[str]]:
    """`commit` のツリーの `path`（リポジトリの根からのパス）の種類と本文の有無を確かめ、本文だけが手元に無ければ `remote` から
    その blob だけを取得する（#5233 の詳細設計の `ensure_blob`）。`present` なら、確かめた blob の ID も返す（ほかは None）。

    確かめは遅延取得も置換参照も使わない `pinned` で打ち、手元に無いオブジェクトを読まない。パスの上のツリーが欠けていれば
    `treeless`（ツリーは取得しない）、パスが無ければ `absent`、通常のファイルでなければ `irregular`、取得のコマンドが失敗すれば
    `unfetched`、取得しても本文が無ければ `missing`。取得は作業場所の参照・`FETCH_HEAD`・設定を変えない（`fetch_commits` の `probe`）。

    `may_fetch` を渡すと、取得が必要だと分かった時点で呼び、偽なら取得せずに `unchecked_source`（`UNVERIFIED`）を返す（取得元を確かめていない
    リモートへ blob の ID を送らない。PR 5622 の r1-2）。git を起動できず取得のコマンドを打てないときも `unfetched`（例外は送出しない）。"""
    pinned = g.pinned()
    listed = _listed(pinned, commit, path)
    if listed is None:
        return "treeless", None
    found, missing = listed
    parts = path.split("/")
    if any("/".join(parts[:n]) not in found for n in range(len(parts))):
        return ("treeless" if missing else "absent"), None
    try:
        entries = pinned.tree_entries(commit, path)
    except GitError:  # 外部コマンド: そろっているはずのツリーを読めなければ本文をそろえられない
        return "missing", None
    if not entries:
        return "absent", None
    mode, kind, blob, _ = entries[0]
    if kind != "blob" or mode not in REGULAR_MODES:
        return "irregular", None
    if found.get(path) == blob:
        return "present", blob
    if blob not in missing:
        return "missing", None
    if may_fetch is not None and not may_fetch():
        return UNVERIFIED, None
    state = _fetch_blob(g, remote, commit, path, blob)
    return state, blob if state == "present" else None


def _fetch_blob(g: Git, remote: str, commit: str, path: str, blob: str) -> Blob:
    """手元に無い本文 `blob` だけを `remote` から取得し、もう一度確かめる（`ensure_blob_id` の後半）。取得のコマンドが失敗するか
    git を起動できなければ `unfetched`、取得しても本文が無ければ `missing`。"""
    try:
        fetched = g.fetch_commits(remote, [blob], probe=True)
    except GitError:  # noqa: NDF401 外部コマンド: 取得を起動できなければ、次のラウンドでやり直す
        return "unfetched"
    if fetched.returncode != 0:
        return "unfetched"
    again = _listed(g.pinned(), commit, path)
    return "present" if again is not None and again[0].get(path) == blob else "missing"
