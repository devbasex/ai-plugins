"""リモートの push の送り先の URL を確かめ、リモートの参照を参照を作らずに取得する（`ndf.adapters.git` の行数の上限のため分けた）。

push の URL は、ブランチの削除（`release_ports`）と設計文書の反映（`units_sync`）が、同じ確かめを使う。

参照の取得（`fetch_ref`）は `FETCH_HEAD` のファイルを読まない。取得の後に同じリポジトリでほかの取得が `FETCH_HEAD` を書き換えると、
別の取得先のコミットを取り違えるためである（#3317・PR 5319 の r3-5・r4-3）。PR の HEAD の取得（`pull_pins.fetch_pull`）と、
書き足しの後の HEAD の確かめと片付け（`release_local.check_after_guide`・`release_ports._Real.pushed_head`）が、同じ取得を使う。

URL の読み取り（`without_credentials` から後ろ。#4987）は git を起動しない。残る認証情報の見分けと除き方、git へ渡す設定の URL が
push 先に当たるかの判定（git の `urlmatch.c` と同じ突き合わせ）を持つ。
"""

from __future__ import annotations

from typing import NamedTuple, Optional
from urllib.parse import SplitResult, unquote, urlsplit

from ndf.adapters import run_log
from ndf.adapters.git import END_OF_OPTIONS, Git, GitError, github_target, mask_urls

# 利用者の `push.followTags`・`push.recurseSubmodules` が、ほかの参照や別のリポジトリへの送信を足さないようにする `git push` の指定
ONLY_THE_REF = ("--no-follow-tags", "--recurse-submodules=no")


def push_url(g: Git, repo: str, url: Optional[str] = None, *, remote: Optional[str] = None) -> tuple[Optional[str], list[str]]:
    """`repo` へ送る URL を確かめる。通れば（URL, []）、違えば（None, 理由）。URL を使う通信はしない。

    `url` を渡せば設定を読み直さず、同じ値を確かめる。`remote` を省けばこの作業場所のリモート名。
    """
    if url is None:
        urls = g.push_urls(remote if remote is not None else g.remote())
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
    if g.rewrites_again(url):
        detail = "insteadOf・pushInsteadOf の設定か、URL と同じ名前のリモートがある"
        return None, [f"push の URL（{target.repo}）を git がもう一度読み替える（{detail}）"]
    return url, []


# `git fetch --porcelain` を知らない Git（2.41 未満）が未知のオプションで返す終了コード（parse-options の使い方の誤り）
USAGE_ERROR = 129
# `--porcelain` の取得に必要な Git のバージョン
PORCELAIN_GIT = "2.41"
# `Git.lacks` に置く、そのオプションの名前
PORCELAIN = "fetch --porcelain"


class FetchUnsupported(GitError):
    """この Git では参照を作らずに取得できない（`fetch --porcelain` が無く、SHA を指定した取得もリモートが受けない）。"""


def fetched_shas(porcelain: str) -> list[str]:
    """`git fetch --porcelain` の出力から、`FETCH_HEAD` の行の SHA を refspec の順に返す（`Git.fetch_reported` の出力）。"""
    return [parts[2] for parts in (line.split(" ") for line in porcelain.splitlines()) if len(parts) == 4 and parts[3] == "FETCH_HEAD"]


def fetch_porcelain(g: Git, remote: str, ref: str) -> Optional[str]:
    """`ref`（`refs/...` の完全な名前）を `--porcelain` で 1 回取得し（`Git.fetch_reported`）、出力の `FETCH_HEAD` の行の SHA を返す。

    `--porcelain` を知らない Git（2.41 未満）なら、通信をせずに None（代わりの経路は呼び手が決める）。一度分かれば、同じ `g` では
    起動し直さない。取得できないか SHA を読めなければ `GitError`。"""
    if PORCELAIN in g.lacks:
        return None
    done = g.fetch_reported(remote, ref)
    if done.returncode == USAGE_ERROR and "porcelain" in done.stderr:
        g.lacks.add(PORCELAIN)
        return None
    if done.returncode != 0:
        raise GitError(f"{mask_urls(remote)} の {ref} の取得に失敗した: {mask_urls(done.stderr.strip())}")
    fetched = fetched_shas(done.stdout)
    if len(fetched) != 1:
        raise GitError(f"{mask_urls(remote)} の {ref} を取得したが、取得した SHA を読めない")
    return fetched[0]


def fetch_ref(g: Git, remote: str, ref: str) -> str:
    """リモート `remote` の参照 `ref`（`refs/...` の完全な名前）を取得し、取得した SHA を返す。

    取得は `fetch_porcelain` の 1 回で済む。`--porcelain` を知らない Git（2.41 未満）では、`ls-remote` で `ref` と名前が同じ
    行の SHA を読み、その SHA を取得する（PR 5177 の r7-2・PR 5319 の r4-5）。取得できない・SHA を読めない・`ref` が無ければ
    `GitError`、代わりの経路の取得をリモートが受けなければ Git の要件を書いた `FetchUnsupported`。"""
    fetched = fetch_porcelain(g, remote, ref)
    return fetched if fetched is not None else _fetch_by_sha(g, remote, ref)


def remote_tips(g: Git, remote: str, *refs: str) -> list[Optional[str]]:
    """リモートの参照 `refs`（`refs/...` の完全な名前）の先頭の SHA を、1 回の照会で順に返す（無い参照は None）。照会できなければ `GitError`。

    `ls-remote` は末尾の一致で当たるので、名前が同じ行だけを読む。"""
    listed = g.attempt("ls-remote", END_OF_OPTIONS, remote, *refs)
    if listed.returncode != 0:
        raise GitError(f"{remote} の {' '.join(refs)} を照会できない: {mask_urls(listed.stderr.strip())}")
    found = {name: sha for sha, _, name in (line.partition("\t") for line in listed.stdout.splitlines())}
    return [found.get(ref) for ref in refs]


def _fetch_by_sha(g: Git, remote: str, ref: str) -> str:
    """`fetch --porcelain` の無い Git での `fetch_ref`。"""
    (sha,) = remote_tips(g, remote, ref)
    if sha is None:
        raise GitError(f"{remote} に {ref} が無い")
    got = g.fetch_commits(remote, [sha])
    if got.returncode != 0:
        raise FetchUnsupported(
            f"この Git は fetch --porcelain を持たず（{PORCELAIN_GIT} 未満）、{remote} から {ref} の {sha[:12]} を SHA で取得する"
            f"代わりの経路も失敗した。Git を {PORCELAIN_GIT} 以降へ更新して実行し直す: {mask_urls(got.stderr.strip())}"
        )
    return sha


_DEFAULT_PORTS = {"http": 80, "https": 443, "ssh": 22, "ftp": 21, "ftps": 990}


class _UrlParts(NamedTuple):
    """URL を分けた値。`port` は、書いてあればその番号、省けば既定の番号（知らないスキームは None）。"""

    split: SplitResult
    host: str
    port: Optional[int]


def _url_parts(url: str) -> Optional[_UrlParts]:
    """スキームを持つ URL を分けた値。スキームが無いか、形が壊れていれば None。"""
    if "://" not in url:
        return None
    try:
        found = urlsplit(url)
        port = found.port
    except ValueError:  # noqa: NDF401 利用者の入力: 形の壊れた URL は呼び手が使わない側へ倒す
        return None
    host = found.hostname if found.hostname is not None else ""
    return _UrlParts(found, host, port if port is not None else _DEFAULT_PORTS.get(found.scheme))


def _web(found: _UrlParts) -> bool:
    return found.split.scheme in ("http", "https")


def _bare(found: _UrlParts) -> str:
    """利用者の欄を除いた `<ホスト>[:<ポート>]`（元の書き方のまま）。"""
    return found.split.netloc.rpartition("@")[2]


def without_credentials(url: str) -> str:
    """URL から認証情報を除いた形。HTTP(S) は利用者の欄・クエリ・フラグメントごと、ほかはパスワードがあるときだけ利用者名を残して除く。"""
    found = _url_parts(url)
    if found is None:
        return url
    if _web(found):
        return found.split._replace(netloc=_bare(found), query="", fragment="").geturl()
    if found.split.password is None:
        return url
    return found.split._replace(netloc=f"{found.split.username}@{_bare(found)}").geturl()


def carries_credential(url: str) -> bool:
    """URL がパスワードかトークンを含みうるか（通信すると `git-remote-https` の引数や追跡の出力に出る）。

    HTTP(S) のクエリとフラグメントは、名前から中身を見分けられないので、あれば含むとみなす。形の壊れた URL も同じ。"""
    if "://" not in url:
        return False
    found = _url_parts(url)
    if found is None:
        return True
    parts = found.split
    if parts.password is not None:
        return True
    if not _web(found):
        return False
    return bool(parts.query or parts.fragment) or (parts.username is not None and run_log.redact(parts.username) != parts.username)


def web_username(url: str) -> Optional[str]:
    """HTTP(S) の URL の利用者名（無ければ None）。トークンのこともあるので、引数や設定ファイルへ書かない。"""
    found = _url_parts(url)
    return unquote(found.split.username) if found is not None and _web(found) and found.split.username else None


def is_relative_path(url: str) -> bool:
    """ローカルの相対パスか（git は打った場所の worktree を基準に解くので、別の場所で打つと別のリポジトリを指しうる）。"""
    if "://" in url or url.startswith("/"):
        return False
    return ":" not in url.partition("/")[0]


def _host_matches(want: str, got: str) -> bool:
    """`*` は、ドットで区切った 1 つの部分に当たる。"""
    pairs = list(zip(want.split("."), got.split(".")))
    return want.count(".") == got.count(".") and all(w in ("*", g) for w, g in pairs)


def config_subsection(subsection: str, url: str) -> Optional[str]:
    """`credential.<URL>.*`・`http.<URL>.*` の URL が push 先 `url` に当たれば、利用者名を除いたその URL。当たらなければ None。

    利用者名を除くのは、通信には利用者名の無い URL を使い、利用者名をここで突き合わせるためである。"""
    want, got = _url_parts(subsection), _url_parts(url)
    if want is None or got is None:
        return None
    if (want.split.scheme, want.port) != (got.split.scheme, got.port) or not _host_matches(want.host, got.host):
        return None
    if want.split.username is not None and want.split.username != got.split.username:
        return None
    prefix, path = unquote(want.split.path).rstrip("/"), unquote(got.split.path)
    if path != prefix and not path.startswith(f"{prefix}/"):
        return None
    return want.split._replace(netloc=_bare(want)).geturl()
