"""stable と dev の 2 つのリリースチャンネルを持つリポジトリの、stable の番号・候補の選び方・急ぎの直しのブランチ（#7451）。

設定 `release.version_form: channels` のリポジトリだけが使う（流れの全体は `release._release_stable`）。

- **番号**: stable は `X.Y.Z`、dev は `X.Y.Z-dev.N`。前の stable はタグから読み、dev の番号も日付と時刻の番号も stable と数えない
- **候補**: 本番ブランチに入った変更は、そのまま dev に反映される。前の stable より新しいコミットのうち、含む変更がどれも本番ブランチに入ってから
  決めた日数（既定は 7 日）たち、直していない重い不具合が無いもの。重い不具合は、設定 `release.stable.severe_label` のラベルの Issue で数える
- **急ぎの直し**: stable のタグから短いブランチを作り、本番ブランチに入った Pull Request の変更（cherry-pick と同じ中身）だけを写す。
  写し直した中身と照らし（`verify_branch`）、ほかのコミットがあれば止まる。作業場所は使わない
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from itertools import zip_longest
from typing import Any, NamedTuple, Optional

from ndf.adapters import git, github
from ndf.domains.backlog import issues_gh
from ndf.domains.release import gather, included_decide, names_decide, version_decide
from ndf.domains.run.release_base import ReleaseError

# 候補になるまでの日数の既定（設定 `release.stable.days`）
DAYS = 7
# 写したコミットのメッセージに足す行（`git cherry-pick -x` と同じ形）
PICKED = "(cherry picked from commit {sha})"
_PICKED = re.compile(r"\(cherry picked from commit (?P<sha>[0-9a-f]{40})\)\s*\Z")
# `git merge-tree` が、変更のぶつかりを知らせる終了コード
_CONFLICTED = 1


class Entered(NamedTuple):
    """本番ブランチの 1 つのコミット。`at` は、含む変更のうち最も新しいものが入った時刻、`until` は次のコミットが入った時刻（先頭なら None）。"""

    sha: str
    at: datetime
    until: Optional[datetime]


class Severe(NamedTuple):
    """重い不具合の Issue。`fixed` は、直して閉じた時刻（開いているか、直さずに閉じたなら None）。"""

    number: int
    title: str
    open: bool
    closed: Optional[datetime]
    fixed: Optional[datetime]


class Pick(NamedTuple):
    """急ぎの直しに写す Pull Request と、それが本番ブランチに入ったコミット。"""

    pull: int
    sha: str


# --- 番号 ---


def last_stable(formats: names_decide.NameFormats, unit: str, tags: Iterable[str]) -> Optional[tuple[str, str]]:
    """最も大きい stable の (タグ, バージョン)。無ければ None。"""
    found = ((name, formats.version_of_tag(unit, name)) for name in tags)
    stable = [(version_decide.parse(v), name, v) for name, v in found if v is not None and version_decide.is_stable(v)]
    return max(stable)[1:] if stable else None


def next_stable(last: Optional[str], level: str, settings: Mapping[str, Any]) -> str:
    """`last` の次の stable のバージョン。stable がまだ無ければ、設定の初めのバージョン。"""
    if last is not None:
        return version_decide.production_next(last, level)
    if "first_version" not in settings:
        raise ReleaseError("stable のタグがまだ無い。初めに出すバージョンを設定 release.stable.first_version に書く")
    return str(settings["first_version"])


def bump_note(last: Optional[str], version: str, level: str) -> str:
    """承認の材料に載せる、上げる幅の案の 1 行。"""
    if last is None:
        return f"初めの stable の {version}（設定 release.stable.first_version）"
    others = "・".join(f"{name} なら {version_decide.production_next(last, name)}" for name in version_decide.LEVELS if name != level)
    return (
        f"{last} → {version}（{level}）。既定は patch で、利用者の使い方が変わる節目は minor、利用者が手で移行しないと動かなくなるときは major にする"
        f"（{others}。変えるなら ndf run --release <幅> を実行し直す）"
    )


# --- 候補 ---


def entered(repo: git.Git, since: Optional[str], tip: str) -> list[Entered]:
    """本番ブランチの先頭 `tip` までの first-parent のコミットのうち、`since` に含まれないもの（新しい順）。"""
    text = repo.log_of(tip if since is None else f"{since}..{tip}", "--first-parent", "--format=%H %cI")
    rows = [(sha, datetime.fromisoformat(at)) for sha, at in (line.split() for line in text.splitlines())]
    out: list[Entered] = []
    latest: Optional[datetime] = None
    for i, (sha, at) in reversed(list(enumerate(rows))):
        latest = at if latest is None else max(latest, at)  # 時刻の前後したコミットでも、含む変更の最も新しい時刻で数える
        out.append(Entered(sha, latest, rows[i - 1][1] if i else None))
    return out[::-1]


def severe_of(rows: Iterable[Mapping[str, Any]]) -> list[Severe]:
    """ラベルの付いた Issue の行（REST の形）から、重い不具合の一覧（番号の順）。"""
    out = []
    for row in rows:
        shut = issues_gh.closed_state(row)
        closed = None if shut == issues_gh.OPEN else datetime.fromisoformat(row[issues_gh.CLOSED_AT])
        fixed = closed if shut == issues_gh.COMPLETED else None
        out.append(Severe(int(row["number"]), str(row["title"]), shut == issues_gh.OPEN, closed, fixed))
    return sorted(out)


def candidate_refusal(commit: Entered, now: datetime, days: int, severe: Sequence[Severe]) -> Optional[str]:
    """`commit` が stable の候補にならない理由。候補になるなら None。

    直して閉じた重い不具合は、閉じるより前に次のコミットが入っていれば、その直しを含まないと読む。閉じた時刻は直しが入った時刻より前に
    ならないので、直しを含まないコミットを候補にすることは無い。"""
    opened = [s for s in severe if s.open]
    if opened:
        return f"直していない重い不具合がある: {_severe_list(opened)}"
    if commit.at > now - timedelta(days=days):
        return f"入ってから {days} 日たっていない変更を含む（最も新しい変更は {commit.at.isoformat()}）"
    left = [s for s in severe if s.fixed is not None and commit.until is not None and commit.until <= s.fixed]
    if left:
        return f"後で直した重い不具合の、直しを含まない: {_severe_list(left)}"
    return None


def _severe_list(severe: Iterable[Severe]) -> str:
    return "・".join(f"#{s.number} {s.title}" for s in severe)


def severe_notes(severe: Sequence[Severe], since: Optional[datetime], label: str) -> list[str]:
    """承認の材料に載せる、前の stable を出した時刻 `since` の後に開いていた重い不具合の一覧。"""
    found = [s for s in severe if s.open or since is None or s.closed is None or s.closed > since]
    return [f"#{s.number} {s.title}（{_severe_state(s)}）" for s in found] or [f"重い不具合（ラベル {label}）は見つかっていない"]


def _severe_state(s: Severe) -> str:
    if s.open:
        return "まだ直していない"
    return "直さずに閉じた" if s.fixed is None else f"{s.fixed.isoformat()} に直して閉じた"


# --- 急ぎの直し ---


def picks_of(
    repo: git.Git,
    pulls: Mapping[int, github.Pull],
    production: str,
    tip: str,
    stable: str,
    formats: names_decide.NameFormats,
) -> list[Pick]:
    """急ぎの直しに写す Pull Request `pulls` を、本番ブランチ（先頭 `tip`）に入った順に並べる。

    本番ブランチに入っていない・stable のタグのコミット `stable` に既に入っている・1 つのコミットで入っていない（rebase でマージした）ものがあれば止まる。"""
    order = {sha: i for i, sha in enumerate(repo.run("rev-list", "--first-parent", "--reverse", git.END_OF_OPTIONS, tip).split())}
    out = []
    for number, pull in pulls.items():
        if not pull.merged or pull.base_ref != production or pull.merge_sha not in order:
            raise ReleaseError(f"#{number} は {production} に入っていない。直しを先に {production} へマージする")
        if repo.is_ancestor(pull.merge_sha, stable):
            raise ReleaseError(f"#{number} は前の stable に既に入っている")
        subject = gather.subjects(repo, pull.merge_sha, "-1")[0]
        if included_decide.number_of(subject, (production,), formats.is_assembled_branch) != number:
            raise ReleaseError(f"#{number} が 1 つのコミットで {production} に入っていない（件名: {subject}）ので、直しだけを写せない")
        out.append(Pick(number, pull.merge_sha))
    return sorted(out, key=lambda p: order[p.sha])


def _picked_tree(repo: git.Git, parent: str, pick: Pick) -> str:
    """`parent` に `pick` の変更を重ねたツリー。ぶつかるか、重ねても変わらなければ止まる。

    `parent` のツリーを、`pick` の第 1 親の上のコミットに見立ててマージする。共通の祖先が第 1 親になるので、cherry-pick と同じ中身になる。"""
    before = repo.rev_parse(f"{pick.sha}^1")
    tree = repo.run("rev-parse", f"{parent}^{{tree}}").strip()
    ours = repo.run("commit-tree", tree, "-p", before, "-m", "pick").strip()
    done = repo.attempt("merge-tree", "--write-tree", "--name-only", "--no-messages", ours, pick.sha)
    if done.returncode == _CONFLICTED:
        files = "・".join(done.stdout.split("\n")[1:]).strip("・")
        raise ReleaseError(
            f"#{pick.pull} の変更が stable とぶつかって写せない（{files}）。要る変更も --hotfix に挙げるか、次の stable を待つ"
        )
    if done.returncode != 0:
        raise git.GitError(f"#{pick.pull} の変更を写せない: {done.stderr.strip()}")
    made = done.stdout.split()[0]
    if made == tree:
        raise ReleaseError(f"#{pick.pull} の変更は stable に既に入っている")
    return made


def build_branch(repo: git.Git, stable: str, picks: Sequence[Pick]) -> str:
    """stable のタグのコミット `stable` に `picks` を 1 つずつ重ねた先頭のコミット。どのブランチにも置かない。"""
    head = stable
    for pick in picks:
        tree = _picked_tree(repo, head, pick)
        message = repo.run("show", "-s", "--format=%B", pick.sha).strip()
        head = repo.run("commit-tree", tree, "-p", head, "-m", f"{message}\n\n{PICKED.format(sha=pick.sha)}").strip()
    return head


def verify_branch(repo: git.Git, stable: str, head: str, picks: Sequence[Pick]) -> None:
    """`head` が stable のタグのコミット `stable` から始まり、`picks` の写しだけを足したものでなければ止まる（メッセージでなく中身で照らす）。"""
    rows = [line.split() for line in repo.run("rev-list", "--reverse", "--topo-order", "--parents", f"{stable}..{head}").splitlines()]
    parent = stable
    for row, pick in zip_longest(rows, picks):
        if row is None:
            raise ReleaseError(f"急ぎの直しのブランチに #{pick.pull} の写しが無い")
        sha, *parents = row
        if pick is None or parents != [parent] or repo.run("rev-parse", f"{sha}^{{tree}}").strip() != _picked_tree(repo, parent, pick):
            raise ReleaseError(f"急ぎの直しのブランチに、挙げた Pull Request の写しでないコミット {sha[:12]} がある")
        parent = sha


def push_branch(repo: git.Git, remote: str, branch: str, head: str, before: Optional[str]) -> None:
    """`head` を、先頭が `before`（無ければ None）のままのときだけリモートのブランチ `branch` へ送る。"""
    lease = f"--force-with-lease={git.HEADS}{branch}:{before if before is not None else ''}"
    repo.run("push", "--quiet", lease, remote, f"{head}:{git.HEADS}{branch}")


def delete_branch(repo: git.Git, remote: str, branch: str, head: str) -> None:
    """NDF が作った急ぎの直しのブランチを、先頭が `head` のままなら消す。人が足したコミットのあるブランチと、もう無いブランチは触らない。"""
    if repo.remote_head(remote, branch) == head:
        repo.run("push", "--quiet", f"--force-with-lease={git.HEADS}{branch}:{head}", remote, f":{git.HEADS}{branch}")


def shipped_fixes(repo: git.Git, stable: str, tip: str, production: str, formats: names_decide.NameFormats) -> list[Pick]:
    """stable のタグ `stable` に入れた急ぎの直し（本番ブランチの先頭 `tip` の履歴の外にある写し）と、その元のコミット。"""
    out = []
    for text in repo.log_of(f"{tip}..{stable}", "--format=%B%x00").split("\0"):
        source = _PICKED.search(text)
        number = included_decide.number_of(text.strip().split("\n")[0], (production,), formats.is_assembled_branch)
        if source is not None and number is not None:
            out.append(Pick(number, source["sha"]))
    return out


def missing_fixes(repo: git.Git, commit: str, fixes: Iterable[Pick]) -> Optional[str]:
    """`commit` が急ぎの直し `fixes` のどれかを含まず、出すと stable から直しが消える理由。すべて含めば None。"""
    left = [f"#{p.pull}" for p in fixes if not repo.is_ancestor(p.sha, commit)]
    return f"前の stable に入れた急ぎの直しを含まない: {'・'.join(left)}" if left else None
