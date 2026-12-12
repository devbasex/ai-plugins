"""リモートの push の送り先の URL を確かめ、リモートの参照を参照を作らずに取得する（`ndf.adapters.git` の行数の上限のため分けた）。

push の URL は、ブランチの削除（`release_ports`）と設計文書の反映（`units_sync`）が、同じ確かめを使う。

参照の取得（`fetch_ref`）は `FETCH_HEAD` のファイルを読まない。取得の後に同じリポジトリでほかの取得が `FETCH_HEAD` を書き換えると、
別の取得先のコミットを取り違えるためである（#3317・PR 5319 の r3-5・r4-3）。PR の HEAD の取得（`pull_pins.fetch_pull`）と、
書き足しの後の HEAD の確かめと片付け（`release_local.check_after_guide`・`release_ports._Real.pushed_head`）が、同じ取得を使う。
"""

from __future__ import annotations

from typing import Optional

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


def _fetch_by_sha(g: Git, remote: str, ref: str) -> str:
    """`fetch --porcelain` の無い Git での `fetch_ref`。`ls-remote` は末尾の一致で当たるので、名前が `ref` と同じ行だけを読む。"""
    listed = g.attempt("ls-remote", END_OF_OPTIONS, remote, ref)
    if listed.returncode != 0:
        raise GitError(f"{remote} の {ref} を照会できない: {mask_urls(listed.stderr.strip())}")
    sha = next((s for s, _, name in (line.partition("\t") for line in listed.stdout.splitlines()) if name == ref), None)
    if sha is None:
        raise GitError(f"{remote} に {ref} が無い")
    got = g.fetch_commits(remote, [sha])
    if got.returncode != 0:
        raise FetchUnsupported(
            f"この Git は fetch --porcelain を持たず（{PORCELAIN_GIT} 未満）、{remote} から {ref} の {sha[:12]} を SHA で取得する"
            f"代わりの経路も失敗した。Git を {PORCELAIN_GIT} 以降へ更新して実行し直す: {mask_urls(got.stderr.strip())}"
        )
    return sha
