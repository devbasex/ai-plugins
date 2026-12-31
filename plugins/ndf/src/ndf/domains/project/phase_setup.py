"""新しいかほとんど空と判定したリポジトリの既定のブランチへ、段階（`phase`）の `initial` を人に聞かずに書く（#7756。設計は issues/7714/design.md）。

書く値は引数で受けない。リポジトリごとの排他の中で書く直前に見直し、設定のファイルだけを変えたコミットを強制せずに push する。利用者の index と
書きかけは使わず、push していない履歴がある間は書かない。保護で断られたときだけ PR を作る。書けなければ、理由を返して今の扱いのままにする。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.adapters import git_index
from ndf.adapters.git import HEADS, Git, GitError, mask_urls
from ndf.adapters.git_isolated import git_with_env
from ndf.adapters.git_remote import remote_refs, served_default_branch
from ndf.adapters.github import GitHub, client
from ndf.adapters.github_create import ME, create_pull
from ndf.adapters.github_limits import GitHubError
from ndf.core import approval_route, approval_wait, upgrades
from ndf.core import branch_strategy as bs
from ndf.domains.project import phase_facts as pf
from ndf.domains.project import phase_judge as pj
from ndf.domains.project.measure_ci import Gh, GhUnavailable
from ndf.domains.project.phase_facts import Facts, Read
from ndf.domains.relay import signals
from ndf.domains.settings import write

PATH = bs.PROJECT
# 保護で断られたときに PR を作るブランチ
BRANCH = f"{identity.FIXED_WORDS['workflow_namespace']}/phase-setup"
WRITER = "ndf（段階の自動設定）"
TITLE = "段階（phase）を initial（初期開発）にする"
HEAD = "【段階の設定】"
# 先へ進んだブランチへの push と、保護（従来の保護・ruleset）で断られた push の応答
_MOVED = re.compile(r"\[rejected\]|cannot lock ref")
_PROTECTED = re.compile(r"GH006|GH013|protected branch|repository rule", re.IGNORECASE)
# 先に進まれて断られたときのやり直しを含む、push の回数
_PUSHES = 2
_FAILURES = (GitError, GhUnavailable, GitHubError, upgrades.UpgradeError, bs.StrategyError, OSError)

# PR を作り、URL を返す: `<所有者>/<リポジトリ>`・宛て先のブランチ・本文
OpenPull = Callable[[str, str, str], str]


class Hub(NamedTuple):
    """GitHub への口。`read`・`repo` は `phase_facts.collect_facts` と同じで、`open_pull` は PR の作り方。省けば `gh api` と GitHub の API を使う。"""

    read: Optional[Read] = None
    repo: Optional[str] = None
    open_pull: Optional[OpenPull] = None


class Attempt(NamedTuple):
    """自動の書き込みの結果。`written` は書いたコミットの ID か PR の URL、`waiting` は利用者の push を待つ理由、`why` は `new` なのに書かなかった
    理由、`busy` は別の処理が書いている最中か、`pulled` は PR が開いているか。"""

    written: Optional[str] = None
    notice: Optional[str] = None
    waiting: Optional[str] = None
    why: Optional[str] = None
    busy: bool = False
    pulled: bool = False


class Look(NamedTuple):
    """始まりで行った判定と、自動の書き込みの結果。`elsewhere` は、手元に無い段階が既定のブランチにあるか。"""

    judged: pj.Judged
    attempt: Attempt = Attempt()
    elsewhere: bool = False


class _Stopped(Exception):
    """見直して、書かないと決めた。"""

    def __init__(self, attempt: Attempt) -> None:
        super().__init__(attempt.why)
        self.attempt = attempt


def look_and_set_up(main: Path, deadline: float, hub: Hub = Hub()) -> Look:
    """判定して、`new` なら書く。手元と git の事実だけで決まるリポジトリでは、GitHub を読まない。

    設定が壊れていれば例外を上げる。"""
    limit = pf.phase_rules()["almost_empty"][pf.COMMITS]
    git = Git(main, deadline=deadline)
    if git.commit_or_none("HEAD") is not None and int(git.run("rev-list", "--count", f"-n{limit + 1}", "HEAD")) > limit:
        return Look(pj.Judged(pj.EXISTING, f"コミットが {limit} 個を超える", None, ""))
    facts, judged = _judge_here(main, deadline, pf.not_asked, hub.repo)
    if not _known_without_github(facts, judged):
        facts, judged = _judge_here(main, deadline, hub.read, hub.repo)
    attempt = set_up(main, facts, judged, deadline, hub)
    return Look(judged, attempt, facts[pf.PHASE].value is not None and "phase" not in upgrades.folder_repo(main).project())


def set_up(main: Path, facts: Facts, judged: pj.Judged, deadline: float, hub: Hub = Hub()) -> Attempt:
    """判定が `new` のときだけ、既定のブランチへ `initial` を書く。"""
    if judged.verdict != pj.NEW:
        return Attempt()
    lock = setup_lock_path(main)
    lock.parent.mkdir(parents=True, exist_ok=True)
    with signals.held(lock, 0) as got:
        if not got:
            return Attempt(why="別の会話か計画が、同じリポジトリの段階を書いている", busy=True)
        try:
            git = Git(main, env={"LC_ALL": "C"}, deadline=deadline)
            slug = facts[pf.REPOSITORY].value
            writer = _Writer(git, main, judged, slug)
            if slug is None:
                return writer.commit_here()
            read = hub.read if hub.read is not None else Gh(main, "", deadline).get
            return writer.commit_there(read, hub.open_pull if hub.open_pull is not None else _open_phase_pull)
        except _Stopped as exc:
            return exc.attempt
        except _FAILURES as exc:
            return Attempt(why=f"書けなかった: {exc}")


def setup_lock_path(main: Path) -> Path:
    """書き込みの排他のファイル。まだ NDF の設定の無いリポジトリに `.ndf/` を作らないよう、状態の保存先に置く。"""
    name = hashlib.sha256(str(main.resolve()).encode("utf-8")).hexdigest()[:16]
    return identity.load().state_dir / "phase-setup" / f"{name}.lock"


def _judge_here(main: Path, deadline: float, read: Optional[Read], repo: Optional[str]) -> tuple[Facts, pj.Judged]:
    facts = pf.collect_facts(main, deadline, read, repo)
    return facts, pj.judge_phase(facts, pf.phase_rules(), datetime.now(timezone.utc))


def _known_without_github(facts: Facts, judged: pj.Judged) -> bool:
    """GitHub を読まなくても決まる判定か。ファイルの数と設定は、ひな型から来たものを除くと変わりうるので数えない。"""
    commits = facts[pf.COMMITS]
    return judged.verdict == pj.SKIPPED or not commits.read or commits.value > pf.phase_rules()["almost_empty"][pf.COMMITS]


class _Writer:
    """1 つのリポジトリへの書き込み。`slug` は `<所有者>/<リポジトリ>`（リモートが無ければ None）。"""

    def __init__(self, git: Git, main: Path, judged: pj.Judged, slug: Optional[str]) -> None:
        self.git, self.main, self.judged, self.slug = git, main, judged, slug

    def commit_here(self) -> Attempt:
        """リモートの無いリポジトリ: 手元の今のブランチへコミットする。"""
        self._check_again()
        here = self._branch()
        if here is None:
            raise GitError("手元がブランチの上にない")
        commit, project = self._commit(self.git.commit_or_none("HEAD"))
        if (kept := self._catch_up(commit)) is not None:
            raise GitError(kept)
        return self._done(commit, project, f"コミット {commit[:7]} で {PATH} に書いた")

    def commit_there(self, read: Read, open_pull: OpenPull) -> Attempt:
        """既定のブランチへ push する。先に進まれていたら、見直しからもう 1 回だけ行う。"""
        slug = str(self.slug)
        self._refuse_asked(read, slug)
        remote = self.git.remote()
        for _ in range(_PUSHES):
            self._check_again()
            tips = pf.read_tips(self.git)
            name = self._default_name(remote, tips)
            if (waiting := self._waiting(name, tips)) is not None:
                return Attempt(waiting=waiting)
            commit, project = self._commit(tips.default)
            said = self._push(remote, commit, name)
            if said is None:
                return self._pushed(commit, project, name)
            if _PROTECTED.search(said):
                return self._ask_by_pull(remote, slug, commit, project, name, open_pull)
            if not _MOVED.search(said):
                raise GitError(f"push を断られた: {mask_urls(said)}")
        raise GitError("既定のブランチが先に進み続けている")

    def _check_again(self) -> None:
        """書く直前の見直し: 段階・「行わない」の記録・取り消し・コミットの数。"""
        facts, judged = _judge_here(self.main, _deadline(self.git), pf.not_asked, self.slug)
        if _known_without_github(facts, judged):
            raise _Stopped(Attempt(why=judged.reason))

    def _refuse_asked(self, read: Read, slug: str) -> None:
        """前に作った PR があれば書かない。閉じられていれば、人が断ったとみなす。"""
        pulls = read(f"repos/{slug}/pulls?state=all&head={slug.partition('/')[0]}:{BRANCH}")
        if not isinstance(pulls, list):
            raise GhUnavailable("GitHub の応答の形が違う")
        opened = any(row["state"] == "open" for row in pulls)
        if opened:
            raise _Stopped(Attempt(why=f"段階を書く PR が開いている: {pulls[0]['html_url']}", pulled=True))
        if pulls:
            raise _Stopped(Attempt(why=f"段階を書く PR を人が閉じている: {pulls[0]['html_url']}"))

    def _default_name(self, remote: str, tips: pf.Tips) -> str:
        """既定のブランチの名前。リモートが空なら、手元の今のブランチの名前。"""
        if not tips.remote:
            if (here := self._branch()) is not None:
                return here
            raise GitError("手元がブランチの上にない")
        name = served_default_branch(self.git, remote)
        if name is None or tips.default is None:
            raise GitError("リモートの既定のブランチが分からない")
        return name

    def _waiting(self, name: str, tips: pf.Tips) -> Optional[str]:
        """利用者の push を待つ理由。先に push すると利用者の履歴と分かれ、次の push が断られるときだけ。"""
        head = self.git.commit_or_none("HEAD")
        here = ["--branches", *([head] if head is not None else [])]
        if self._count(*here, "--not", *tips.remote):
            return "手元に、まだ push していないコミットがある"
        local = self.git.commit_or_none(f"{HEADS}{name}")
        if local is not None and self._count(local, "--not", *([tips.default] if tips.default is not None else [])):
            return f"手元の {name} に、リモートの {name} に無いコミットがある"
        if not tips.remote and (self.main / PATH).exists():
            return f"リモートが空で、手元に {PATH} がある"
        return None

    def _count(self, *revs: str) -> int:
        return int(self.git.run("rev-list", "--count", *revs))

    def _branch(self) -> Optional[str]:
        """手元の今のブランチの名前（コミットが 0 個でも返す）。ブランチの上になければ None。"""
        done = self.git.attempt("symbolic-ref", "-q", "--short", "HEAD")
        return done.stdout.strip() if done.returncode == 0 else None

    def _commit(self, base: Optional[str]) -> tuple[str, dict[str, Any]]:
        """`base` の上に、設定のファイルの `phase` だけを足したコミットと、書いた設定。一時のインデックスで作る。"""
        raw = self.git.blobs(f"{base}:{PATH}")[0] if base is not None else None
        before = dict(write.NEW_FILE) if raw is None else upgrades.parsed_settings(bs.PROJECT_FILE, raw.decode("utf-8", "replace"))
        if "phase" in before:
            raise _Stopped(Attempt(why=f"phase がもう {before['phase']} に決まっている"))
        project = {**before, "phase": pj.INITIAL}
        named = git_with_env(self.git, self._author())
        return git_index.commit_file(named, base, PATH, write.settings_text(project), f"{TITLE}\n\n{self._story()}"), project

    def _author(self) -> dict[str, str]:
        """git の利用者の名前が決まっていなければ、コミットを作る名前を NDF にする環境変数。"""
        if self.git.attempt("var", "GIT_AUTHOR_IDENT").returncode == 0:
            return {}
        name = identity.FIXED_WORDS["workflow_namespace"]
        return {
            f"GIT_{role}_{part}": value
            for role in ("AUTHOR", "COMMITTER")
            for part, value in (("NAME", name), ("EMAIL", f"{name}@localhost"))
        }

    def _story(self) -> str:
        """コミットと PR の本文。末尾の行で、自動で書いたことが分かる。"""
        return "\n".join(
            [
                "新しいかほとんど空のリポジトリと判定したので、NDF が人に聞かずに書いた。",
                "",
                f"- 書いた値: {PATH} の phase = {pj.INITIAL}（使うのが作る人だけ）",
                f"- 根拠: {self.judged.reason}（判定の表のバージョン {pf.phase_rules()['version']}）",
                "- 変え方: 会話で「段階を変えたい」と頼む（Skill ndf-setup）",
                "- 取り消し方: このコミットを revert する。NDF がもう一度自動で書くことはない",
                "",
                pf.AUTO_TRAILER,
            ]
        )

    def _push(self, remote: str, commit: str, name: str) -> Optional[str]:
        """強制せずに push する。断られたら、その応答。"""
        done = self.git.attempt("push", "--porcelain", "--", remote, f"{commit}:{HEADS}{name}")
        return None if done.returncode == 0 else f"{done.stdout}\n{done.stderr}".strip()

    def _pushed(self, commit: str, project: Mapping[str, Any], name: str) -> Attempt:
        kept = self._catch_up(commit) if self._branch() == name else f"手元は {name} の上にないので、{name} を pull するまで手元には無い"
        said = f"{name} のコミット {commit[:7]} で {PATH} に書いた"
        return self._done(commit, project, said if kept is None else f"{said}。{kept}")

    def _catch_up(self, commit: str) -> Optional[str]:
        """手元の今のブランチを `commit` へ早送りする。書きかけと重なってできなければ、手元を変えずに理由を返す。"""
        done = self.git.merge_ff(commit, "--no-autostash")
        return None if done.returncode == 0 else f"手元の書きかけと重なるので、手元のファイルは変えていない（コミット {commit[:7]}）"

    def _ask_by_pull(self, remote: str, slug: str, commit: str, project: Mapping[str, Any], base: str, open_pull: OpenPull) -> Attempt:
        """保護で断られたとき: 同じ中身を PR にする。前に止まってブランチだけがあれば、そのブランチを使う。"""
        if f"{HEADS}{BRANCH}" not in remote_refs(self.git, remote, f"{HEADS}{BRANCH}"):
            if (said := self._push(remote, commit, BRANCH)) is not None:
                raise GitError(f"PR のブランチの push を断られた: {mask_urls(said)}")
        if time.monotonic() >= _deadline(self.git):
            raise GitError("PR を作る時間が残っていない")
        url = open_pull(slug, base, self._story())
        done = self._done(url, project, f"ブランチの保護で直接は入れられず、PR {url} を作った。マージすると効く")
        return done._replace(pulled=True)

    def _done(self, written: str, project: Mapping[str, Any], how: str) -> Attempt:
        """設定の記録を残し、知らせの文を付けた結果。記録を残せなくても、書いたことは変わらないので知らせに書く。"""
        row = {"action": "set", "scope": "repo", "key": "project.phase", "by": WRITER, "after": pj.INITIAL}
        item = {"kind": "setting-change", "key": "project.phase", "value": pj.INITIAL}
        try:
            write.record_change({**row, "reason": f"{self.judged.reason}（{written}）"}, self.main / PATH, item)
        except write.Unrecorded as exc:
            how = f"{how}。{exc}"
        return Attempt(written=written, notice=_notice_text(self.judged, project, how))


def _deadline(git: Git) -> float:
    if git.deadline is None:
        raise ValueError("締め切りの無い書き込み")
    return git.deadline


def _notice_text(judged: pj.Judged, project: Mapping[str, Any], how: str) -> str:
    waits = approval_wait.wait_of(project)
    effect = "本番へのマージの前に承認を待たなくなる" if waits is None else f"承認の受け方は次のとおり: {approval_route.said_of(project)}"
    return (
        f"{HEAD}このリポジトリの段階を {pj.INITIAL}（初期開発: 使うのが作る人だけ）にした。根拠: {judged.reason}。{how}。{effect}。"
        "変えるときは「段階を変えたい」と頼む（Skill ndf-setup）。"
        "取り消すときはこのコミットを revert するか PR を閉じる（もう一度自動で書くことはない）。利用者へ短く伝える"
    )


def _open_phase_pull(slug: str, base: str, body: str) -> str:
    return str(create_pull(GitHub(slug, client()), BRANCH, base, TITLE, body, lambda: [ME])["html_url"])


# --- 見直しの案内 ---


def written_by_ndf(main: Path, deadline: float) -> Optional[bool]:
    """手元の今の所の `phase` を最後に変えたコミットが、自動で書いたものか。まだコミットしていなければ None。"""
    git = Git(main, deadline=deadline)
    if git.commit_or_none("HEAD") is None:
        return None
    shas = git.run("rev-list", "HEAD", "--", PATH).split()
    values = [_phase_in(raw) for raw in git.blobs(*(f"{sha}:{PATH}" for sha in shas))]
    if not values or values[0] is None:
        return None
    changed = next((i for i, value in enumerate(values[1:]) if value != values[0]), len(values) - 1)
    return bool(git.run("rev-list", "--no-walk", f"--grep=^{pf.AUTO_TRAILER}$", shas[changed]).strip())


def _phase_in(raw: Optional[bytes]) -> Any:
    """コミットの設定の `phase`。ファイルが無いか、読めないか、書いていなければ None。"""
    try:
        data = json.loads(raw) if raw is not None else {}
    except ValueError:  # noqa: NDF401 ファイル: 過去のコミットの壊れた設定は、段階を書いていないものとして扱う
        return None
    return data["phase"] if isinstance(data, dict) and "phase" in data else None


def review_notice(main: Path, deadline: float, hub: Hub = Hub()) -> Optional[str]:
    """自動で書いた `initial` の後に公開の跡が見つかったときの、見直しの案内。見つからなければ None。"""
    facts = pf.published_facts(main, deadline, hub.read, hub.repo)
    found = [f"{pj.fact_phrase(n, facts[n])}{pj.since_text(facts[n])}" for n in pf.TRACES if facts[n].value]
    if not found:
        return None
    return (
        f"{HEAD}このリポジトリの段階は、作り始めのときに自動で {pj.INITIAL} にしたもの。その後、公開の跡が見つかった: {'・'.join(found)}。"
        "作る人のほかに使う人がいるなら、段階の見直しを利用者へ 1 回勧める（Skill ndf-setup）。値は変えていない"
    )
