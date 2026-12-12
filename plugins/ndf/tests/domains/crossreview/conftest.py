"""cross-review のテストに共通する fixture。"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

import pytest

from ndf import contracts
from ndf.domains.records import environments_decide as ed
from ndf.domains.records import mvv

from ._repos import BRANCH, Repos, commit, make_repos, sh


PRINCIPLES = (contracts.contracts_dir() / mvv.PRINCIPLES).read_text(encoding="utf-8")
# 未公開環境の定義の無いプロジェクトで担当へ渡す、C1〜C4 の当たる範囲の文（#5037）
NO_SCOPE = ed.block(PRINCIPLES, ed.definition_of(None))


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repos:
    return make_repos(tmp_path, monkeypatch)


@pytest.fixture
def wt(repos: Repos, tmp_path: Path) -> Path:
    """セクション B を足した PR のブランチの worktree（run と記録のテストが使う）。"""
    commit(repos.other, "doc.md", "# 設計\n\n## セクション A\n\n本文\n\n## セクション B\n\n足した\n", "セクション B")
    sh(repos.other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    sh(repos.main, "fetch", "-q", "origin")
    return repos.add_worktree(tmp_path / "wt")


@pytest.fixture(autouse=True)
def _runtimes_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """担当すべてを起動できる前提にする（学習の設定のその場の確かめ `training.ensure` は HTTP を打つ。#3907）。

    始める前の確かめそのものを見るテストは `training.ensure` を上書きする。
    """
    from ndf.adapters import training

    monkeypatch.setattr(training, "ensure", lambda runtime, env=None, now=None, read=None: None)


def masked(definition=None):
    """定義 `definition`（省けば定義の無いプロジェクト）で伏せる `Masking`。過去の時点の定義は読めない。"""
    from ndf.domains.crossreview import masking

    found = ed.definition_of(None) if definition is None else definition
    return masking.Masking(lambda: found, lambda before, commits, until: (None, {}))


class _Everything(frozenset):
    """どのパスも含む変更ファイルの集まり（差分で絞らない偽物）。"""

    def __contains__(self, item: object) -> bool:
        return True


class FakePort:
    """PR のスレッドの偽物。作った・返信した・resolve したものを残す。`fail` ならレビューとスレッドを作るのを断り、
    `refuse_position` ならレビュー（`batches` に残す）を行の位置で断る。作ったスレッドは PR ごとに持ち、`open_threads` が自分の書いた
    スレッドとして返す（返信と resolve も反映する）。`opened` はレビューと 1 件ずつの作成の両方で作ったスレッドを並べる。
    読む口（#3941）は `existing`（既存のコメント）と `left`（スレッド）を返し、読んだ回数を数える（`reads` は PR コメント、
    `review_reads` は相手役へ渡すだけのレビューコメントとレビュー本文。PR 3944 の r2-10）。"""

    def __init__(self, fail: bool = False, files=None):
        self.opened: list[tuple[str, object, str, str]] = []
        self.batches: list[tuple[str, list]] = []
        self.singles: list[tuple[str, object, str, str]] = []
        self.replies: list[tuple[int, str]] = []
        self.resolved: list[int] = []
        self.fail = fail
        self.refuse_position = False
        self.existing: list = []
        self.left: list = []
        self.files = files
        self.made: dict[int, list] = {}
        self.pr = 0
        self.reads = 0
        self.review_reads = 0
        self.thread_reads = 0
        self.changed_reads = 0
        # PR のマージ先のブランチ（None なら読み取りに失敗する）と、読んだ回数
        self.base_ref: str | None = "main"
        # PR のベースリポジトリ（`--follow-base` の起動は、取得するリモートがこれと一致するかを確かめる。#3702）
        self.repo_name = "octo/repo"
        # 対象を作業場所のリモートから決めたときのその値（None なら取得元を読み直す）
        self.base_reads = 0
        # PR がフォークからのものかと、作者の権限（ラウンドテストを手元で実行してよいか。#4850）
        self.access: tuple[bool, str | None] = (False, "write")

    def at(self, pr: int) -> "FakePort":
        """PR を切り替える（作ったスレッドは PR ごとに読む）。"""
        self.pr = pr
        return self

    def comments(self):
        self.reads += 1
        return [r for r in self.existing if r.kind == "comment"]

    def reviews(self):
        self.review_reads += 1
        return [r for r in self.existing if r.kind != "comment"]

    def changed(self):
        self.changed_reads += 1
        return _Everything() if self.files is None else frozenset(self.files)

    def base(self, window=None):
        self.base_reads += 1
        if self.base_ref is None:
            raise RuntimeError("PR を読めない")
        return self.base_ref

    def current_base(self):
        """修正担当を起動するラウンドごとに読む PR の今のマージ先（#5233）。`base` と同じ値を返す。"""
        if self.base_ref is None:
            raise RuntimeError("PR を読めない")
        return self.base_ref

    def repo(self):
        return self.repo_name

    def read_pr(self):
        return None

    def prefetched(self):
        return False

    def author_access(self):
        """フォークでない PR と、その作者の権限（`access` を差し替えると、ラウンドテストを手元で実行しない PR になる。#4850）。"""
        return self.access

    def open_threads(self, window=None):
        self.thread_reads += 1
        out = []
        for t in [*self.left, *self.made.get(self.pr, [])]:
            replies = tuple(body for cid, body in self.replies if cid == t.comment)
            out.append(t._replace(resolved=t.resolved or t.comment in self.resolved, replies=t.replies + replies))
        return out

    def _make(self, path, line, commit, body) -> int:
        from ndf.domains.crossreview import prior_decide

        self.opened.append((path, line, commit, body))
        cid = 1000 + len(self.opened)
        self.made.setdefault(self.pr, []).append(prior_decide.Thread(cid, body, False, path, line, True))
        return cid

    def open_review(self, commit, comments):
        from ndf.domains.crossreview import threads

        if self.fail:
            raise RuntimeError("書けない")
        if self.refuse_position:
            raise threads.PositionRefused("pull_request_review_thread.line must be part of the diff")
        self.batches.append((commit, list(comments)))
        for c in comments:
            self._make(c.path, c.line, commit, c.body)
        return len(self.batches)

    def open_thread(self, path, line, commit, body):
        if self.fail:
            raise RuntimeError("書けない")
        self.singles.append((path, line, commit, body))
        return self._make(path, line, commit, body)

    def reply(self, comment_id, body):
        self.replies.append((comment_id, body))

    def resolve(self, comment_id):
        self.resolved.append(comment_id)


class FakeHub:
    """PR へ書く口の偽物。記録のコメントとスレッドを残す（#3939）。同じ PR の公開のロックは何もしない（本物のホームの下へ
    ロックのファイルを書かない）。"""

    def __init__(self):
        from ndf.domains.crossreview import cli

        self.comments: list[tuple[str, int, str]] = []
        self.port = FakePort()
        self.slug = ""
        self.made = 0
        # 起票の口を作る関数（None なら起票しない。テストは偽の GitHub の起票の口に差し替える。#3780）
        self.leftovers: Any = None
        self.clean: Any = cli._redacted
        # 口ごとの定義の伏せ方を作る（既定は定義の無いプロジェクト。#5037）
        self.masked: Any = masked

    def make(self, repo_arg, state_repo, cwd):
        from ndf.domains.crossreview import cli

        self.made += 1

        slug = self.slug = repo_arg or state_repo or "o/r"

        def comment(pr, body, previous):
            self.comments.append((slug, pr, body, previous))
            return previous or f"https://github.com/{slug}/pull/{pr}#issuecomment-{len(self.comments)}"

        return cli.Hub(
            comment,
            self.port.at,
            self.port.at,
            self.masked(),
            lambda texts: self.clean(texts),
            lambda pr: contextlib.nullcontext(),
            self.leftovers,
            slug,
        )


@pytest.fixture(autouse=True)
def hub(monkeypatch: pytest.MonkeyPatch) -> FakeHub:
    """PR へ書く口を偽物にする（run の終わりの記録は GitHub へ書く。#3939）。"""
    from ndf.domains.crossreview import cli

    from ndf.domains.crossreview import reviewed_pr

    fake = FakeHub()
    monkeypatch.setattr(cli, "HUB", fake.make)
    # テストのリモートはローカルのパスなので、取得元を PR のベースリポジトリと同じと読ませる（`--follow-base` と `--base` が
    # コミットの起動は、マージ先を取得するリモートを確かめる。#3702・#5108）。違う取得元を見るテストは上書きする
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: fake.port.repo_name)
    _seed_target(monkeypatch, fake)
    return fake


def _seed_target(monkeypatch: pytest.MonkeyPatch, fake: FakeHub) -> None:
    """ラウンドの無い状態に対象のリポジトリを書く（本番では head を確かめて PR を読めた run が書き、対象の無い状態は
    公開も再開もしない。#3780）。`read_pr` を差し替えたテストでは書かず、駆動の判定だけで決める。"""
    from ndf.domains.crossreview import drive, store

    start = drive._start

    def seeded(*args: Any) -> Any:
        run = start(*args)
        if "read_pr" not in vars(fake.port) and not store.repo_of(run.data) and not store.list_of(run.data, store.ROUNDS):
            run.data[store.REPO_KEY] = "o/r"
        return run

    monkeypatch.setattr(drive, "_start", seeded)
