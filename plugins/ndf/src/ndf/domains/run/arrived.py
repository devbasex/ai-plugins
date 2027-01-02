"""変更が、環境で動いているコミットに入っているかの読み取り（設定 `verify.arrival` の `commit_header`。#7245・#8110）。

確かめを始めるのを待つ側（`domains.queue.arrival_world`）と、リリースの承認の資料（`gate.release_material`）が同じ読み方をする。
届いたことは、変更が環境で動いていることだけを表し、受け入れ条件を確かめたことではない。
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence
from enum import Enum
from functools import cache
from typing import Any, NamedTuple, Optional

from jsonschema import Draft202012Validator
from ndf.adapters import git, http
from ndf.contracts import limits
from ndf.core import settings as core_settings
from ndf.domains.run import deploy_paths

# 調べ方の設定のキー。空なら、リポジトリの設定から決まる既定の調べ方にする
ARRIVAL_KEY = "verify.arrival"
COMMIT_HEADER = "commit_header"
# GitHub から読み直す間隔と、応答のヘッダーを待つ上限の秒
LIMIT = "verify.arrival-read"
# ヘッダーの値の中のコミットの番号（前後にバージョンや `g` が付いてもよい）
_COMMIT = re.compile(r"(?<![0-9a-f])[0-9a-f]{7,40}(?![0-9a-f])")


class State(Enum):
    """変更の届き方。"""

    NO_DEPLOY = "環境への反映は不要"
    ARRIVED = "届いた"
    LATE = "まだ届いていない"
    UNREAD = "届いたかを読めなかった"


# 届くのを待たなくてよい届き方
NOTHING_TO_WAIT = frozenset({State.NO_DEPLOY, State.ARRIVED})


class Reach(NamedTuple):
    """変更 1 件の届き方と、その根拠（読めなかったときは理由）。"""

    state: State
    note: str = ""


def arrival_setting(found: core_settings.Settings) -> Mapping[str, Any]:
    """設定 `verify.arrival`。形が違えば `SettingsError`（URL を直に書いたかもしれないので、書いてある値は理由に出さない）。"""
    got = found.resolve(ARRIVAL_KEY)
    if not Draft202012Validator(got.definition.schema).is_valid(got.value):
        raise core_settings.SettingsError(
            f"{got.path} の {ARRIVAL_KEY} は形が違う。by は session_ndf（ほかの項目は書かない）か commit_header で、"
            "commit_header には url_env（URL を渡す環境変数の名前。URL は書けない）と header を書き、deploy_paths（反映が必要なパスの glob の並び。1 つ以上）を足せる"
        )
    return dict(got.value)


def local_commit(repo_git: git.Git, commit: str) -> Optional[str]:
    """コミット `commit` の完全な SHA。手元に無ければリモートのブランチを取得してから読み、それでも無ければ None。"""
    found = repo_git.commit_or_none(commit)
    if found is None:
        repo_git.fetch(repo_git.remote())
        found = repo_git.commit_or_none(commit)
    return found


def commit_in(value: str) -> Optional[str]:
    """ヘッダーの値 `value` の中のコミットの番号（最も長いもの）。無ければ None。"""
    return max(_COMMIT.findall(value.lower()), key=len, default=None)


def running_commit(repo_git: git.Git, setting: Mapping[str, Any]) -> tuple[str, Optional[str]]:
    """応答のヘッダーにあるコミットの、（読めない理由, 完全な SHA）。読めれば理由は空、読めなければ SHA が None。"""
    name = str(setting["url_env"])
    url = os.environ.get(name)
    if not url:
        return f"環境変数 {name} が無い", None
    try:
        value = http.read_header(url, str(setting["header"]), limits.seconds(LIMIT))
    except http.FetchError as exc:
        return str(exc), None
    shown = commit_in(value)
    running = None if shown is None else local_commit(repo_git, shown)
    return ("" if running is not None else f"ヘッダー {setting['header']} の値に、このリポジトリのコミットが無い"), running


def merged_files(repo_git: git.Git, commit: str) -> Optional[list[str]]:
    """マージのコミット `commit` で変えたファイル（1 つ目の親との差。名前を変えたファイルは元のパスも数える）。読めなければ None。"""
    found = local_commit(repo_git, commit)
    if found is None:
        return None
    done = repo_git.attempt("diff-tree", "-r", "--name-only", "-z", f"{found}^", found)
    return git.nul_paths(done.stdout) if done.returncode == 0 else None


def needs_no_deploy(repo_git: git.Git, globs: Sequence[str], commits: Sequence[str]) -> bool:
    """マージのコミット `commits` で変えたファイルが、反映が必要なパス `globs` に 1 つも当たらないか。読めないコミットがあれば偽。"""
    files = [merged_files(repo_git, c) for c in commits]
    return not any(f is None or deploy_paths.any_deployed(f, globs) for f in files)


def header_reader(repo_git: git.Git, setting: Mapping[str, Any]) -> Callable[[Sequence[str]], Reach]:
    """変更のマージのコミットの並びから届き方を読む関数。URL の応答のヘッダーは 1 度だけ読み、そこにあるコミットが変更のコミットを
    どれも含めば届いたとする。URL は根拠に出さない。反映が不要な変更では、ヘッダーを読まない。"""
    read_running = cache(lambda: running_commit(repo_git, setting))

    def read(commits: Sequence[str]) -> Reach:
        if "deploy_paths" in setting and needs_no_deploy(repo_git, setting["deploy_paths"], commits):
            return Reach(State.NO_DEPLOY)
        unread, running = read_running()
        if running is None:
            return Reach(State.UNREAD, f"環境で動いているコミットを読めない: {unread}")
        found = [local_commit(repo_git, c) for c in commits]
        if all(c is not None and repo_git.is_ancestor(c, running) for c in found):
            return Reach(State.ARRIVED, f"環境で動いているコミット {running[:10]} に入っている")
        return Reach(State.LATE, f"環境で動いているコミット {running[:10]} は、変更のマージのコミットを含まない")

    return read


def pull_reaches(repo_git: git.Git, found: core_settings.Settings, merges: Mapping[int, str]) -> Optional[dict[int, Reach]]:
    """PR の番号 → マージのコミット `merges`（読めなければ空）から読む、PR ごとの届き方。調べ方が `commit_header` でなければ None。

    設定か git を読めないときも止めず、どの PR も理由を添えて読めなかったとする。承認の資料を、環境の都合で出せなくしないためである。"""
    try:
        setting = arrival_setting(found)
        if not setting or setting["by"] != COMMIT_HEADER:
            return None
        read = header_reader(repo_git, setting)
        return {n: read([c]) if c else Reach(State.UNREAD, "マージのコミットを読めない") for n, c in merges.items()}
    except (core_settings.SettingsError, git.GitError) as exc:
        return dict.fromkeys(merges, Reach(State.UNREAD, str(exc)))
