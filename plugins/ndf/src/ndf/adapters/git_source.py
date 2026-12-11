"""取得元の通信の確かめと、コミットの 1 つのファイルの本文をそろえる取得（#5233。`ndf.adapters.git` の行数の上限のため分けた）。

cross-review が修正担当に README を手順として渡すかを決めるときに使う（`reviewed_pr.readme_source_ok`・`fixer._commit_decl`）。

- `transport_verified`: 取得元の URL の形（`git_parse.source_of_url`）に加え、Git と SSH の設定で、その取得の相手の検証が有効で、
  HTTPS の転送に従わないかを確かめる。確かめられない設定があれば偽にする。理由の文に URL も設定のキーも入れない
- `ensure_blob`: コミットのツリーの 1 つのファイルの種類と本文の有無を、手元に無いオブジェクトを読まずに確かめ、本文だけが
  手元に無ければその blob だけを取得する。ツリーが欠けていれば取得せずに `treeless` を返す
"""

from __future__ import annotations

import os
import subprocess
from typing import Literal, Optional

from ndf.adapters.git import REGULAR_MODES, Git, GitError, RemoteSource
from ndf.adapters.git_parse import NO_REDIRECTS, SURROGATE

Blob = Literal["present", "absent", "irregular", "treeless", "missing", "unfetched"]
# HTTPS の証明書の検証を切る環境変数
_SSL_OFF = "GIT_SSL_NO_VERIFY"
# git が SSH の起動を差し替える環境変数（あれば何をどの引数で起動するかを確かめられない）
_SSH_OVERRIDES = ("GIT_SSH_COMMAND", "GIT_SSH", "GIT_SSH_VARIANT")
# ユーザー名付きの URL のキーで検証と転送を決める設定（ユーザー情報を除いた URL の照会に当たらない）
_USER_URL_KEYS = r"^http\..*@.*\.(sslverify|followredirects)$"
# git が SSH の起動を差し替える設定
_SSH_KEYS = r"^(core\.sshcommand|ssh\.variant)$"
# GitHub の SSH の接続先（`ssh -G` の hostname と port）
_SSH_ENDPOINTS = frozenset({("github.com", "22"), ("ssh.github.com", "443")})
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
    except GitError:  # noqa: NDF401 外部コマンド: git を起動できなければ検証を確かめられない
        return False, "通信の検証を確かめられない（git を起動できない）"


def _https_verified(g: Git, source: RemoteSource) -> tuple[bool, str]:
    """HTTPS の証明書の検証が有効で、転送に従わないか（git config 3 回）。"""
    url = str(source.match_url)
    if _SSL_OFF in os.environ:
        return False, f"通信の検証を確かめられない（{_SSL_OFF} がある）"
    ssl = g.attempt("config", "--type=bool", "--get-urlmatch", "http.sslVerify", url)
    if ssl.returncode not in (0, 1) or (ssl.returncode == 0 and ssl.stdout.strip() == "false"):
        return False, "通信の検証を確かめられない（証明書の検証が無効か、設定を読めない）"
    follow = g.attempt(*NO_REDIRECTS, "config", "--get-urlmatch", "http.followRedirects", url)
    if follow.returncode != 0 or follow.stdout.strip() != "false":
        return False, "通信の検証を確かめられない（転送に従う設定がある）"
    keyed = g.attempt("config", "--name-only", "--get-regexp", _USER_URL_KEYS)
    if keyed.returncode != 1:
        return False, "通信の検証を確かめられない（ユーザー名付きの URL の検証か転送の設定がある）"
    return True, ""


def _ssh_verified(g: Git, source: RemoteSource) -> tuple[bool, str]:
    """git が取得で起動するのと同じ条件の `ssh -G` で、接続先が GitHub の SSH で、ホスト鍵を必ず検証するか（git config 1 回と ssh 1 回）。"""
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
    host = conf.get("hostname", "").lower()
    if (host, conf.get("port")) not in _SSH_ENDPOINTS:
        return False, "通信の検証を確かめられない（SSH の接続先が GitHub でない）"
    if conf.get("hostkeyalias", host).lower() != host:
        return False, "通信の検証を確かめられない（ホスト鍵を別名で照らす設定がある）"
    if conf.get("stricthostkeychecking") != "true" or set(conf.get("userknownhostsfile", "").split()) <= {"/dev/null"}:
        return False, "通信の検証を確かめられない（ホスト鍵の検証が無効）"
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


def ensure_blob(g: Git, remote: str, commit: str, path: str) -> Blob:
    """`commit` のツリーの `path`（リポジトリの根からのパス）の種類と本文の有無を確かめ、本文だけが手元に無ければ `remote` から
    その blob だけを取得する（#5233 の詳細設計の `ensure_blob`）。

    確かめは遅延取得も置換参照も使わない `pinned` で打ち、手元に無いオブジェクトを読まない。パスの上のツリーが欠けていれば
    `treeless`（ツリーは取得しない）、パスが無ければ `absent`、通常のファイルでなければ `irregular`、取得のコマンドが失敗すれば
    `unfetched`、取得しても本文が無ければ `missing`。取得は作業場所の参照・`FETCH_HEAD`・設定を変えない（`fetch_commits` の `probe`）。"""
    pinned = g.pinned()
    listed = _listed(pinned, commit, path)
    if listed is None:
        return "treeless"
    found, missing = listed
    parts = path.split("/")
    if any("/".join(parts[:n]) not in found for n in range(len(parts))):
        return "treeless" if missing else "absent"
    try:
        entries = pinned.tree_entries(commit, path)
    except GitError:  # noqa: NDF401 外部コマンド: そろっているはずのツリーを読めなければ本文をそろえられない
        return "missing"
    if not entries:
        return "absent"
    mode, kind, blob, _ = entries[0]
    if kind != "blob" or mode not in REGULAR_MODES:
        return "irregular"
    if found.get(path) == blob:
        return "present"
    if blob not in missing:
        return "missing"
    if g.fetch_commits(remote, [blob], probe=True).returncode != 0:
        return "unfetched"
    again = _listed(pinned, commit, path)
    return "present" if again is not None and again[0].get(path) == blob else "missing"
