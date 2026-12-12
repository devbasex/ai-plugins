"""drive のテストの補助: origin（bare）と主の clone、担当の代わり（`FakeAgents`）、GitHub と CI の代わり。"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest

from ndf.adapters import agents, ci, github
from ndf.domains.crossrefactor import drive, final_gate, launch_decide

BRANCH = "feat/x"
PR = 7
SOURCE = "def area(w, h):\n    return w * h\n\n\ndef untouched():\n    return 0\n"


def sh(cwd: Path, *args: str) -> str:
    return git_sandbox.sh(cwd, *args, strip=True)


def commit_in(cwd: Path, files: dict[str, str], message: str) -> str:
    for rel, text in files.items():
        (cwd / rel).parent.mkdir(parents=True, exist_ok=True)
        (cwd / rel).write_text(text, encoding="utf-8")
    sh(cwd, "add", "-A")
    sh(cwd, "commit", "-q", "-m", message)
    return sh(cwd, "rev-parse", "HEAD")


@dataclass
class World:
    origin: Path
    main: Path
    base: str

    def config(self, base: str = "origin/main", **over: Any) -> drive.RunConfig:
        kw: dict[str, Any] = {"scope": ("src",), "required": ("pytest",), "tests": ("pytest",)}
        kw.update(over)
        return drive.RunConfig(self.main, PR, BRANCH, base, **kw)

    def root(self) -> Path:
        return self.main.resolve() / ".ndf" / "var" / "work" / f"rf{PR}"


def make_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    monkeypatch.delenv("NDF_WORKTREE_BASE", raising=False)
    origin = tmp_path / "origin.git"
    sh(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(origin))
    main = tmp_path / "main"
    sh(tmp_path, "clone", "-q", str(origin), str(main))
    commit_in(main, {"src/geo.py": "def area(w, h):\n    return w*h\n\n\ndef untouched():\n    return 0\n", "docs/a.md": "# a\n"}, "初め")
    base = sh(main, "rev-parse", "HEAD")
    sh(main, "push", "-q", "origin", "HEAD:refs/heads/main")
    commit_in(main, {"src/geo.py": SOURCE}, "PR の変更")
    sh(main, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    sh(main, "fetch", "-q", "origin")
    return World(origin, main, base)


Act = Callable[[agents.Launch, Path], Optional[dict[str, Any]]]


def _done(spec: agents.Launch) -> agents.AgentStatus:
    return agents.AgentStatus(spec.agent, agents.AgentState.DONE, 0, "", ())


@dataclass
class FakeAgents:
    """担当の代わり。工程ごとの振る舞い（`acts`）を呼び、読み取りの工程は標準出力へ、コードを書く工程は結果ファイルへ書く。"""

    acts: dict[str, Act]
    seen: list[tuple[str, str, Path, Path]] = field(default_factory=list)
    prompts: list[tuple[str, str]] = field(default_factory=list)

    def __call__(self, spec: agents.Launch) -> agents.AgentStatus:
        stem = spec.paths.out.name.removesuffix(".out")
        phase = next(p for p in sorted(self.acts, key=len, reverse=True) if stem.startswith(f"{spec.agent}-{p}-"))
        submit = spec.cwd / launch_decide.RESULT_DIR / f"{stem}-result.json"
        self.seen.append((spec.agent, phase, spec.cwd, submit))
        # 指示文は起動の並びの最後に置かれる（`launch`）
        self.prompts.append((phase, spec.argv[-1]))
        got = self.acts[phase](spec, submit)
        spec.paths.out.parent.mkdir(parents=True, exist_ok=True)
        if phase in launch_decide.read_only_phases():
            spec.paths.out.write_text("ログ\n" + (json.dumps(got, ensure_ascii=False) if got is not None else "") + "\n", encoding="utf-8")
        else:
            spec.paths.out.write_text("ok\n", encoding="utf-8")
            if got is not None:
                submit.parent.mkdir(parents=True, exist_ok=True)
                submit.write_text(json.dumps(got), encoding="utf-8")
        return _done(spec)


def propose_area(spec: agents.Launch, submit: Path) -> dict[str, Any]:
    return {"proposals": [
        {"path": "src/geo.py", "symbol": "area", "title": "式に名前を付ける", "reason": "読みやすさ"},
        {"path": "src/geo.py", "symbol": "untouched", "title": "課題が触らない関数", "reason": "範囲外"},
    ]}  # fmt: skip


def no_plan(spec: agents.Launch, submit: Path) -> None:
    return None


def commit_at(files: dict[str, str], message: str, out: Optional[dict[str, Any]] = None) -> Act:
    def act(spec: agents.Launch, submit: Path) -> Optional[dict[str, Any]]:
        commit_in(spec.cwd, files, message)
        return out if out is not None else {"commit": sh(spec.cwd, "rev-parse", "HEAD")}

    return act


# 同じ area の提案を採るシナリオの、足すテストと直した後のソース
TESTS = {"tests/test_geo.py": "from src.geo import area\n\n\ndef test_area():\n    assert area(2, 3) == 6\n"}
NEW = {"src/geo.py": "def area(w, h):\n    product = w * h\n    return product\n\n\ndef untouched():\n    return 0\n"}


def base_acts() -> dict[str, Optional[Act]]:
    """提案から final-fix までの基本の工程（毎回新しく作る）。"""
    return {
        "propose": propose_area,
        "plan": no_plan,
        "add-tests": commit_at(TESTS, "テストを足す", {"tests": ["tests/test_geo.py"]}),
        "implement": commit_at(NEW, "式に名前を付ける"),
        "fix": no_plan,
        "final-fix": no_plan,
    }


@dataclass
class Definitions:
    """起点の定義の代わり（`GitHub.aliased` の応答）。`texts` はコミット → 定義の本文（None は定義が無い）、`tip` は今の先頭。

    `script` に関数を積むと、照会のたびに先頭から 1 つ呼ぶ（照会の間に定義を変える・照会を失敗させる）。"""

    texts: dict[str, Optional[str]] = field(default_factory=lambda: {"d" * 40: None})
    tip: str = "d" * 40
    script: list[Callable[[], None]] = field(default_factory=list)
    queries: int = 0

    def commit(self, sha: str) -> Optional[dict[str, Any]]:
        if sha not in self.texts:
            return None
        text = self.texts[sha]
        return {"oid": sha, "file": None if text is None else {"oid": "e" * 40, "object": {"text": text}}}

    def aliased(self, selections: dict[str, str]) -> dict[str, Any]:
        self.queries += 1
        if self.script:
            self.script.pop(0)()
        start = {"name": "main", "target": self.commit(self.tip)}
        out: dict[str, Any] = {"start": start, "base": start}
        for name, selection in selections.items():
            if name not in out:
                out[name] = self.commit(json.loads(selection[selection.index("expression: ") + 12 : selection.index(")")]))
        return out


class FakeHub:
    """`pull` と定義の照会だけを持つ GitHub の代わり。`states` を順に返す（尽きたら最後のもの）。"""

    def __init__(self, *states: str, definitions: Optional[Definitions] = None) -> None:
        self.states = list(states)
        self.reads = 0
        self.definitions = definitions if definitions is not None else Definitions()

    def aliased(self, selections: dict[str, str], *_: Any) -> dict[str, Any]:
        return self.definitions.aliased(selections)

    def pull(self, number: int) -> github.Pull:
        state = self.states[min(self.reads, len(self.states) - 1)]
        self.reads += 1
        return github.Pull(number, "open", False, "", BRANCH, "main", "", state, "a", "MEMBER")


class Watched:
    """`ci.WatchResult` の代わり（`cause` と `reading` だけ）。"""

    def __init__(self, kind: Optional[str], failed: tuple[str, ...] = ()) -> None:
        self.kind = kind
        self.reading = ci.Reading([ci.Check(n, ci.State.DONE, "failure", 1) for n in failed], [], [], [], [], [], True)

    def cause(self, tests: Any) -> Optional[str]:
        return self.kind


@dataclass
class FakeCi:
    """最終ゲートの CI の代わり。待った head を `waited` に並べ、渡した結果を順に返す（最後の結果は繰り返す）。"""

    results: list[Watched]
    waited: list[str] = field(default_factory=list)

    def wait(self, hub: Any, sha: str, cfg: final_gate.GateConfig) -> Watched:
        self.waited.append(sha)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]

    def failed_tests(self, hub: Any, watched: Watched, source: Any) -> list[str]:
        return ["tests/test_geo.py::test_area"]

    def port(self) -> final_gate.CiPort:
        return final_gate.CiPort(self.wait, self.failed_tests)  # type: ignore[arg-type]


def fake_ci(*results: Watched) -> FakeCi:
    """最終ゲートの CI の待ちを差し替え、待った head を返す並びを渡す。"""
    return FakeCi(list(results))


@dataclass
class Comments:
    """PR へ書くコメントの代わり。書いた本文を並べる。"""

    bodies: list[str] = field(default_factory=list)

    def __call__(self, work: Any, pr: int, body: str) -> str:
        self.bodies.append(body)
        return f"https://example.com/pull/{pr}#c{len(self.bodies)}"


def ports(fake: FakeAgents, hub: FakeHub, comments: Optional[Comments] = None, ci: Optional[FakeCi] = None) -> drive.Ports:
    post = comments if comments is not None else Comments()
    port = ci.port() if ci is not None else final_gate.CiPort()
    return drive.Ports(launcher=fake, hub=lambda work: hub, sleep=lambda s: None, comment=post, ci=port)  # type: ignore[arg-type,return-value]
