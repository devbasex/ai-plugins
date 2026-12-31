"""リモートの参照を、参照を作らずに取得する（`ndf.adapters.git` の行数の上限のため分けた）。

push の URL は、ブランチの削除（`release_ports`）と設計文書の反映（`units_sync`）が、同じ確かめを使う。

参照の取得（`fetch_ref`）は `FETCH_HEAD` のファイルを読まない。取得の後に同じリポジトリでほかの取得が `FETCH_HEAD` を書き換えると、
別の取得先のコミットを取り違えるためである（#3317・PR 5319 の r3-5・r4-3）。PR の HEAD の取得（`pull_pins.fetch_pull`）と、
書き足しの後の HEAD の確かめと片付け（`release_local.check_after_guide`・`release_ports._Real.pushed_head`）が、同じ取得を使う。
"""

from __future__ import annotations

from typing import Optional

from ndf.adapters.git import END_OF_OPTIONS, HEADS, Git, GitError, mask_urls
from ndf.adapters.git_parse import NO_REDIRECTS


# `git fetch --porcelain` を知らない Git（2.41 未満）が未知のオプションで返す終了コード（parse-options の使い方の誤り）
USAGE_ERROR = 129
# `--porcelain` の取得に必要な Git のバージョン
PORCELAIN_GIT = "2.41"


class FetchUnsupported(GitError):
    """この Git では参照を作らずに取得できない（`fetch --porcelain` が無く、SHA を指定した取得もリモートが受けない）。"""


def fetched_shas(porcelain: str) -> list[str]:
    """`git fetch --porcelain` の出力から、`FETCH_HEAD` の行の SHA を refspec の順に返す（`Git.fetch_reported` の出力）。"""
    return [parts[2] for parts in (line.split(" ") for line in porcelain.splitlines()) if len(parts) == 4 and parts[3] == "FETCH_HEAD"]


def fetch_ref(g: Git, remote: str, ref: str, *, probe: bool = False) -> str:
    """リモート `remote` の参照 `ref`（`refs/...` の完全な名前）を取得し、取得した SHA を返す。

    取得先を持たない refspec を `--porcelain` で 1 回取得し（`Git.fetch_reported`）、出力の `FETCH_HEAD` の行から SHA を読む。
    `--porcelain` を知らない Git（2.41 未満）では、`ls-remote` で `ref` と名前が同じ行の SHA を読み、その SHA を取得する（PR 5177 の r7-2・
    PR 5319 の r4-5）。取得できない・SHA を読めない・`ref` が無ければ `GitError`、代わりの経路の取得をリモートが受けなければ
    Git の要件を書いた `FetchUnsupported`。

    `probe` なら確かめのための取得にする（#5233 の F5）。Git のバージョンによらず `ls-remote` の出力の SHA を、作業場所の参照・`FETCH_HEAD`・
    設定を変えない取得（`Git.fetch_commits` の `probe`）で取得する。`FETCH_HEAD` を書かない取得では `--porcelain` の出力が空に
    なるので使わない。照会・取得のどの失敗も `GitError`（`--porcelain` を前提にした `FetchUnsupported` は送出しない）。"""
    if probe:
        return _fetch_by_sha(g, remote, ref, probe=True)
    done = g.fetch_reported(remote, ref)
    if done.returncode == USAGE_ERROR and "porcelain" in done.stderr:
        return _fetch_by_sha(g, remote, ref)
    if done.returncode != 0:
        raise GitError(f"{remote} の {ref} の取得に失敗した: {mask_urls(done.stderr.strip())}")
    fetched = fetched_shas(done.stdout)
    if len(fetched) != 1:
        raise GitError(f"{remote} の {ref} を取得したが、取得した SHA を読めない")
    return fetched[0]


def remote_refs(g: Git, url: str, *names: str, tags_only: bool = False) -> dict[str, str]:
    """URL `url` のリモートの参照の名前 → SHA。`names` があれば、末尾がそのどれかに一致する参照だけを読む。照会できなければ `GitError`。"""
    listed = g.run("ls-remote", *(("--tags", "--refs") if tags_only else ()), END_OF_OPTIONS, url, *names)
    return {name: sha for sha, _, name in (line.partition("\t") for line in listed.splitlines())}


def served_default_branch(g: Git, url: str) -> Optional[str]:
    """リモート `url` の既定のブランチの名前。リモートが示さなければ None。照会できなければ `GitError`。"""
    rows = g.run("ls-remote", "--symref", END_OF_OPTIONS, url, "HEAD").splitlines()
    return next((row.split()[1].removeprefix(HEADS) for row in rows if row.startswith(f"ref: {HEADS}")), None)


def _fetch_by_sha(g: Git, remote: str, ref: str, probe: bool = False) -> str:
    """`fetch --porcelain` の無い Git と `probe` での `fetch_ref`。`ls-remote` は末尾の一致で当たるので、名前が `ref` と同じ行だけを読む。"""
    listed = g.attempt(*(NO_REDIRECTS if probe else ()), "ls-remote", END_OF_OPTIONS, remote, ref)
    if listed.returncode != 0:
        raise GitError(f"{remote} の {ref} を照会できない: {mask_urls(listed.stderr.strip())}")
    sha = next((s for s, _, name in (line.partition("\t") for line in listed.stdout.splitlines()) if name == ref), None)
    if sha is None:
        raise GitError(f"{remote} に {ref} が無い")
    got = g.fetch_commits(remote, [sha], probe=probe)
    if got.returncode != 0 and probe:
        raise GitError(f"{remote} から {ref} の {sha[:12]} の取得に失敗した: {mask_urls(got.stderr.strip())}")
    if got.returncode != 0:
        raise FetchUnsupported(
            f"この Git は fetch --porcelain を持たず（{PORCELAIN_GIT} 未満）、{remote} から {ref} の {sha[:12]} を SHA で取得する"
            f"代わりの経路も失敗した。Git を {PORCELAIN_GIT} 以降へ更新して実行し直す: {mask_urls(got.stderr.strip())}"
        )
    return sha
