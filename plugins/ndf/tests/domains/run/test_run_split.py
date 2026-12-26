"""大きい PR になる見込みの Issue を、単独でマージできる Issue へ分ける（#6981）: 着手の前の見積もり・数えないファイル・分けない理由・
実装の後の見直し・設定の目安。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional, Sequence

import pytest

from ndf.adapters.github_limits import GitHubError
from ndf.domains.run import flow, issues, operation, record, split, start_conditions, steps
from ndf.domains.run.outside import Answer

from .conftest import git
from .test_run import Fake, drive


class Tracker:
    """起票の差し替え。作った Issue の題と本文、付けた着手の条件を残す。ほかは元の口 `real` へ渡す。"""

    def __init__(self, real: Any) -> None:
        self.real = real
        self.filed: list[tuple[str, str]] = []
        self.waits: dict[int, list[str]] = {}
        self.falls: list[BaseException | None] = []  # `file` を呼ぶたびに先頭から取り、例外ならその回を失敗させる

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    def ref(self, number: int) -> str:
        return f"#{number}"

    def body(self, number: int) -> str:
        return ""  # 元の Issue の必要な理由の写しは test_run_split_scope で確かめる

    def file(self, title: str, text: str, after: str, reusable: Any = None, labels: Sequence[str] = ()) -> str:
        fall = self.falls.pop(0) if self.falls else None
        if fall is not None:
            raise fall
        found = next((i for i, (t, _) in enumerate(self.filed) if t == title), None)
        if found is None:
            self.filed.append((title, text))
            found = len(self.filed) - 1
        return f"https://github.com/o/r/issues/{100 + found}"

    def wait_on(self, number: int, unmet: Sequence[str]) -> None:
        self.waits[number] = list(unmet)

    def waiters(self, number: int) -> list[issues.Waiter]:
        return []  # 元の Issue を待つ Issue は test_run_split_waiters で確かめる

    def share_parent(self, number: int, others: Sequence[int]) -> None:
        pass


class Splits(Fake):
    """分ける工程の回答を `split_answer` で返し、起票を `Tracker` へ渡す。実装の 1 回目で `files` を書く。"""

    def __init__(self, main: Path, *files: str):
        super().__init__(main)
        self.files = files
        self.filed = Tracker(super().tracker())

    def tracker(self) -> Any:
        return self.filed

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        if len(self.prompts) == 1:
            for name in self.files:
                (worktree / name).parent.mkdir(parents=True, exist_ok=True)
                (worktree / name).write_text("中身\n")
        return answer


def _limit(repo: Path, files: int) -> None:
    (repo / ".ndf/settings.json").write_text(json.dumps({"version": 1, "run": {"split_files": files}}), encoding="utf-8")


def _answer(
    files: list[str], rest: int = 0, keep: Optional[str] = None, why: Optional[str] = "レビューの負担が減る", mechanical: bool = False
) -> dict[str, Any]:
    """分ける工程の回答。`rest` 件の残りは、どれもすぐ前の範囲に依存する（1 列にしか流せない）。"""
    parts = [
        {"title": f"残り {n}", "body": f"## 期待する結果\n\n- [ ] 残り {n}", "files": [f"src/part{n}.py"], "needs": [n]}
        for n in range(1, rest + 1)
    ]
    scope = "最初の範囲" if rest else None
    return {
        "files": files, "mechanical": mechanical, "scope": scope, "scope_files": ["src/first.py"], "rest": parts, "why": why, "keep": keep,
    }  # fmt: skip


def _code(count: int) -> list[str]:
    return [f"src/m{n}.py" for n in range(count)]


def test_見積もりが目安を超えれば_残りを順に起票して_after_で繋ぎ_この_Issue_は最初の範囲だけを作る(repo: Path) -> None:
    outside = Splits(repo)
    outside.split_answer = _answer(_code(26), rest=2)
    data = drive(repo, outside)
    assert data["status"] == "done"
    assert [title for title, _ in outside.filed.filed] == ["残り 1", "残り 2"]
    assert outside.filed.waits == {100: ["after: #7"], 101: ["after: #100"]}  # 前の Issue がマージされた後に着手する
    assert all("フィーチャートグルで隠す" in text and "#7 から分けた" in text for _, text in outside.filed.filed)
    assert data["split"]["parts"] == ["https://github.com/o/r/issues/100", "https://github.com/o/r/issues/101"]
    assert "目安は 25 件" in outside.sized[0]  # 既定の目安を AI に伝える
    build = outside.prompts[0]
    assert "最初の範囲" in build and "unmet に書かない" in build and "フィーチャートグル" in build


def test_分割が着手の条件を足す_Issue_には_キューにあっても始まらないよう_本文より先に条件待ちのラベルを付ける() -> None:
    """分割は `wait_on` だけで条件を足す（上のテスト）。その `wait_on` が、本文だけの書かれた間を作らない（#7093）。"""
    writes: list[tuple[str, str, Any]] = []
    hub = SimpleNamespace(
        repo="o/r",
        issue_body=lambda _number: SimpleNamespace(body="残り"),
        rest=lambda method, path, payload: writes.append((method, path, payload)),
    )
    issues.GitHubIssues.of(hub).wait_on(100, ["after: #7"])  # type: ignore[arg-type]
    assert writes == [
        ("POST", "/repos/o/r/issues/100/labels", {"labels": [start_conditions.LABEL]}),
        ("PATCH", "/repos/o/r/issues/100", {"body": "残り\n\n## 着手の条件\n\n- after: #7\n"}),
    ]


def test_振る舞いを変えない機械的な変更は_AI_が分け方を返しても_目安を超えたまま分けない(repo: Path) -> None:
    outside = Splits(repo)
    outside.split_answer = _answer(_code(340), rest=17, mechanical=True)
    data = drive(repo, outside)
    assert (data["status"], outside.filed.filed, outside.notes) == ("done", [], [])
    assert data["split"]["files"] == 340 and "機械的な変更" in data["split"]["reason"]


@pytest.mark.parametrize("shared", [False, True], ids=["順に依存する", "どれも同じファイルを変える"])
def test_1_列にしか流せない分け方は_分ける理由が無ければ_1_つの_PR_にする(repo: Path, shared: bool) -> None:
    outside = Splits(repo)
    outside.split_answer = _answer(_code(26), rest=2, why=None)
    if shared:
        outside.split_answer["scope_files"] = ["words.json"]
        for part in outside.split_answer["rest"]:
            part.update(files=["words.json"], needs=[])
    data = drive(repo, outside)
    assert (data["status"], outside.filed.filed) == ("done", [])
    assert "1 列にしか流せず" in data["split"]["reason"]


def test_並べて流せる_Issue_は_先の_Issue_を待たせずに分ける(repo: Path) -> None:
    outside = Splits(repo)
    outside.split_answer = _answer(_code(26), rest=3, why=None)
    first, second, third = outside.split_answer["rest"]
    first["needs"] = []
    second.update(needs=[], files=["src/first.py", "docs/a.md"])  # この Issue と同じファイルを変える
    third.update(needs=[2], files=["docs/a.md"])  # 文書の重なりでは待たない
    data = drive(repo, outside)
    assert len(data["split"]["parts"]) == 3
    assert outside.filed.waits == {101: ["after: #7"], 102: ["after: #100"]}


def test_待ちの見込みを_AI_に渡し_分けた理由を_Issue_に書く(repo: Path) -> None:
    (repo / ".ndf/run").mkdir()
    for number, minutes in ((3, 8), (4, 10), (5, 30)):
        merged = {"step": "merge", "start": "2026-12-14T00:00:00+00:00", "end": f"2026-12-14T00:{minutes:02}:00+00:00", "ok": True}
        (repo / f".ndf/run/{number}.json").write_text(json.dumps({"issue": number, "status": "done", "times": [merged]}))
    outside = Splits(repo)
    outside.split_answer = _answer(_code(26), rest=2)
    data = drive(repo, outside)
    assert "1 件あたり 10.0 分" in outside.sized[0]  # 過去の Issue の中央値
    assert outside.notes == [(7, split.REASON_HEADING, data["split"]["reason"])]
    assert "レビューの負担が減る" in data["split"]["reason"] and "10.0 分 × 3 件 = 30.0 分" in data["split"]["reason"]


def test_目安に収まる見積もりは分けない(repo: Path) -> None:
    outside = Splits(repo)
    outside.split_answer = _answer(_code(25), rest=2)
    data = drive(repo, outside)
    assert (data["status"], outside.filed.filed) == ("done", [])
    assert data["split"]["files"] == 25 and "最初の範囲" not in outside.prompts[0]


def test_生成物と文書は数えない(repo: Path) -> None:
    (repo / ".ndf/project.json").write_text(
        json.dumps(
            {**json.loads((repo / ".ndf/project.json").read_text()), "workflow": {"regenerate": [{"paths": ["gen/**"], "command": "x"}]}}
        )
    )
    git(repo, "commit", "-am", "生成物")
    git(repo, "push")
    outside = Splits(repo)
    outside.split_answer = _answer([*_code(25), *(f"docs/d{n}.md" for n in range(30)), *(f"gen/g{n}.json" for n in range(30))], rest=1)
    data = drive(repo, outside)
    assert (data["split"]["files"], outside.filed.filed) == (25, [])


def test_分けると意味を失う変更は_理由を記録して分けない(repo: Path) -> None:
    outside = Splits(repo)
    outside.split_answer = _answer(_code(80), keep="呼び出しの約束を一度に変えるので、分けると途中のバージョンが通らない")
    data = drive(repo, outside)
    assert (data["status"], outside.filed.filed) == ("done", [])
    assert data["split"]["reason"] == "分けない: 呼び出しの約束を一度に変えるので、分けると途中のバージョンが通らない"


def test_実装の後に目安を大きく超えたら_検査の前に見直し_分けたら範囲を絞りに実装へ戻る(repo: Path) -> None:
    _limit(repo, 1)
    outside = Splits(repo, "src/a.py", "src/b.py", "README.md")
    outside.split_answer = _answer(["src/a.py"])  # 着手の前は目安に収まる見積もり
    calls = []

    def decide(prompt: str, cwd: Path, step: object, schema: str) -> tuple[dict, Any, Optional[str]]:
        calls.append(prompt)
        if len(calls) == 2:  # 実装の後の見直し: 文書を除いて 4 件 > 目安 1 件の 2 倍
            outside.split_answer = _answer(["src/a.py", "src/b.py"], rest=1)
        return Fake.decide(outside, prompt, cwd, step, schema)

    outside.decide = decide  # type: ignore[method-assign]
    outside.files = (*outside.files, "src/c.py")
    data = drive(repo, outside)
    assert data["status"] == "done"
    assert "差分が目安を大きく超えた（4 件）" in outside.sized[1] and "src/c.py" in outside.sized[1]
    assert outside.filed.waits == {100: ["after: #7"]}
    stepped = [t["step"] for t in data["times"]]
    assert stepped.count("build") == 2 and stepped.count("split_built") == 2  # 2 回目は見直さない
    # 検査の前に見直し、検査・レビュー・文書は分けた後にだけ行う（#7032）
    assert stepped[3:8] == ["build", "split_built", "build", "split_built", "check"]
    assert all(stepped.count(s) == 1 for s in ("check", "need_review", "review", "docs", "check_docs", "review_docs"))
    assert "範囲を絞る" in outside.prompts[-1] and "最初の範囲" in outside.prompts[-1]
    assert len(outside.sized) == 2 and outside.calls.index("pr") > 2


@pytest.mark.parametrize(
    ("estimated", "changed", "reviews"),
    [(2, 4, True), (2, 3, False), (3, 4, False)],
    ids=["収まる見積もりから1.5倍を超えた", "1.5倍まで", "超える見積もりから2倍まで"],
)
def test_実装の後に見直すのは_目安の_2_倍_見積もりが目安に収まっていれば_1_5_倍を超えたときだけ(
    repo: Path, estimated: int, changed: int, reviews: bool
) -> None:
    _limit(repo, 2)
    outside = Splits(repo, *_code(changed - 1))  # ほかに、偽の AI が 1 件を書く
    outside.split_answer = _answer(_code(estimated), keep="分けると途中のバージョンが通らない")
    assert drive(repo, outside)["status"] == "done"
    assert len(outside.sized) == 1 + reviews  # 着手の前の見積もりと、実装の後の見直し


class BuiltSplits(Splits):
    """着手の前は目安（1 件）に収まり、実装の後の見直しで残り 2 件に分ける。見直すたびに AI が違う題を返す。"""

    def __init__(self, main: Path):
        super().__init__(main, "src/a.py", "src/b.py", "src/c.py")
        self.split_answer = _answer(["src/a.py"])

    def decide(self, prompt: str, cwd: Path, step: Any, schema: str) -> tuple[dict, Any, Optional[str]]:
        answer = super().decide(prompt, cwd, step, schema)
        self.split_answer = _answer(["src/a.py"], rest=2)
        for part in self.split_answer["rest"]:
            part["title"] += f"（{len(self.sized)} 回目の題）"
        return answer


def _assert_split_once(outside: BuiltSplits, data: dict[str, Any]) -> None:
    """残りの Issue が 1 件ずつあり、範囲を絞るために build へ戻ってから最後まで進んだ。"""
    assert data["status"] == "done", data["reason"]
    assert [title for title, _ in outside.filed.filed] == ["残り 1（1 回目の題）", "残り 2（1 回目の題）"]
    assert outside.filed.waits == {100: ["after: #7"], 101: ["after: #100"]}
    assert data["split"]["built"] and len(data["split"]["parts"]) == 2 and split.PLAN not in data["split"]
    stepped = [t["step"] for t in data["times"]]
    assert stepped.count("build") == 2 and stepped.index("check") > len(stepped) - 1 - stepped[::-1].index("build")
    assert "範囲を絞る" in outside.prompts[-1] and "最初の範囲" in outside.prompts[-1]


def _limits_without_wait(monkeypatch: pytest.MonkeyPatch, attempts: int) -> None:
    real = flow.limits.value
    fixed = {"attempts": attempts, "interval": 0}
    monkeypatch.setattr(flow.limits, "value", lambda name, key, *a: fixed[key] if name == flow.TRANSIENT else real(name, key, *a))


@pytest.mark.parametrize("fallen", ["起票", "after の付与", "理由の書き込み"])
def test_実装の後の分割が一時的な失敗で落ちても_リトライで続きから分けて_build_へ戻る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, fallen: str
) -> None:
    _limit(repo, 1)
    _limits_without_wait(monkeypatch, 4)
    outside = BuiltSplits(repo)
    if fallen == "起票":
        outside.filed.falls = [None, GitHubError("Bad Gateway", 502)]
    else:
        owner, name = (outside.filed, "wait_on") if fallen == "after の付与" else (outside, "note_in_issue")
        real = getattr(owner, name)

        def fall_once(*args: Any) -> None:
            monkeypatch.setattr(owner, name, real)
            raise GitHubError("Bad Gateway", 502)

        monkeypatch.setattr(owner, name, fall_once)
    data = drive(repo, outside)
    _assert_split_once(outside, data)
    assert len(outside.sized) == 2  # 着手の前と実装の後の 1 回ずつ。リトライでは分け方を聞き直さない
    assert [t["step"] for t in data["times"]].count("split_built") == 3  # 失敗・続き・分けた後の見直さない 1 回


def test_実装の後の分割の途中で止まっても_再実行で続きから分ける(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(repo, 1)
    _limits_without_wait(monkeypatch, 1)
    outside = BuiltSplits(repo)
    outside.filed.falls = [None, GitHubError("Bad Gateway", 502)]
    stopped = drive(repo, outside)
    assert (stopped["status"], stopped["step"], len(outside.filed.filed)) == ("stopped", "split_built", 1)
    _assert_split_once(outside, drive(repo, outside))
    assert len(outside.sized) == 2


def test_落ちた実行の流し直しでは_途中の記録に残した分け方で続きから分ける(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """プロセスが落ちると、工程は前の工程の出力から始まり、分け方は途中の記録（`record.interrupted`）にだけ残る。"""
    outside = BuiltSplits(repo)
    outside.filed.falls = [None, GitHubError("Bad Gateway", 502)]
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    before = dict(job.data[split.KEY])
    rest = _answer([], rest=2)
    with pytest.raises(GitHubError):
        split._decide_split(job, {**rest, "files": _code(3)}, 1, built=True)
    left = {**job.data}
    job.data = {**job.data, split.KEY: before}
    monkeypatch.setattr(record, "interrupted", lambda: left)
    with pytest.raises(split.Narrowed):
        split.review_size(job, {}, None)
    assert ([title for title, _ in outside.filed.filed], outside.sized) == (["残り 1", "残り 2"], [])
    assert job.data[split.KEY]["built"]


def test_着手の前の分割が一時的な失敗で落ちても_聞き直さずに続きから分ける(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _limits_without_wait(monkeypatch, 4)
    outside = Splits(repo)
    outside.split_answer = _answer(_code(26), rest=2)
    outside.filed.falls = [None, GitHubError("Bad Gateway", 502)]
    data = drive(repo, outside)
    assert (data["status"], len(outside.sized)) == ("done", 1)
    assert [title for title, _ in outside.filed.filed] == ["残り 1", "残り 2"]


def test_目安を_0_にすると分けず_AI_も呼ばない(repo: Path) -> None:
    _limit(repo, 0)
    outside = Splits(repo, *_code(10))
    data = drive(repo, outside)
    assert (data["status"], outside.sized, data["split"]) == ("done", [], {})


def test_モードを選ぶ_AI_が挙げたファイルが目安に収まれば_見積もりの_AI_を呼ばない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operation, "HANDS_OVER", False)  # オンなら操作が混ざるかを AI に見させる（`test_run_split_operation`）
    outside = Splits(repo)
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    job.data.update(mode_files=["a.txt", "README.md"])
    flow.drive(job, flow.load("standard"), steps.ACTIONS)
    assert job.data["status"] == "waiting" and outside.sized == []  # standard は本番へのマージの承認で止まる
    assert job.data[split.KEY]["files"] == 1
