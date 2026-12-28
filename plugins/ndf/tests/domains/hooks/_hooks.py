"""hook のテストの共通の部品。見本の入力・エントリポイントの呼び出し・マージ先のリポジトリの作り方。"""

from __future__ import annotations

import io
import json
import signal
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ndf import identity
from ndf.domains.hooks import context, dispatch, main, tables
from ndf.domains.relay import signals

SAMPLES = Path(__file__).resolve().parent / "samples"
SRC = tables.PLUGIN_ROOT / "src"
# 中継・通知・止め方・文脈の運用上限の変数と、Claude Code の起動の変数（テストを流す人の値を読まない）
ENV_NAMES = (
    "NDF_RELAY_DIR",
    "NDF_RELAY_LAUNCH",
    "NDF_RELAY_SESSION",
    "NDF_FACTORY_RUN",
    "NDF_AI_CHILD",
    "NDF_ASK_SCREEN",
    "NDF_HOOK_OFF",
    "NDF_MISSION_SESSION",
    "NDF_BEGINNER_STAGE",
    "NDF_KIDS_STAGE",
    "NDF_KIDS_KANJI",
    "NDF_FEATURE_BEGINNER_MODE",
    "NDF_CONTEXT_LIMIT",
    "NDF_WORKER_KIND",
    "SLACK_BOT_TOKEN",
    "SLACK_CHANNEL_ID",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_PROJECT_DIR",
    "CLAUDE_CONFIG_DIR",
)


@pytest.fixture(autouse=True)
def still_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """エントリポイントと guard の表の時計を止め、締め切りの割り込みを張らない。負荷の高いマシンで締め切り（PreToolUse は 1 秒）を
    過ぎると guard の判定が出力なしに変わるため、判定のテストの結果を実時間で変えない。締め切りの振る舞いを見るテストは、
    予算（`budget.budget_for`）か `clock` を差し替えるか、`main._Deadline` を投げる。"""
    now = time.monotonic()
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(dispatch.run, "__defaults__", (lambda: now,))
    still = SimpleNamespace(
        SIGALRM=signal.SIGALRM, ITIMER_REAL=signal.ITIMER_REAL, signal=lambda signum, handler: None, setitimer=lambda which, seconds: None
    )
    monkeypatch.setattr(main, "signal", still)


def sample_paths() -> list[Path]:
    return sorted(SAMPLES.glob("*/*/*.json"))


def _fill(value: Any, locations: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {k: _fill(v, locations) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, locations) for v in value]
    return locations.get(value, value) if isinstance(value, str) else value


def read_sample(path: Path, cwd: Path, **override: Any) -> dict[str, Any]:
    """見本の入力。作業ディレクトリと会話の記録のパスを置き換え、`override` のキーを上書きする。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    data = _fill(data, {"<cwd>": str(cwd), "<transcript>": str(cwd / "transcript.jsonl")})
    data.update(override)
    return data


def sample(runtime: str, event: str, cwd: Path, **override: Any) -> dict[str, Any]:
    """表の最初の本体のバージョンの見本（事象のすべてを持つ）。"""
    version = tables.runtimes()[runtime]["samples"][0]
    return read_sample(SAMPLES / runtime / version / f"{event}.json", cwd, **override)


def bash(cwd: Path, command: str, runtime: str = "claude", **tool_input: Any) -> dict[str, Any]:
    return sample(runtime, "PreToolUse", cwd, tool_name="Bash", tool_input={"command": command, **tool_input})


def stop(cwd: Path, reply: str, runtime: str = "claude", **override: Any) -> dict[str, Any]:
    return sample(runtime, "Stop", cwd, last_assistant_message=reply, **override)


def call_entry(runtime: str, event: str, payload: Any) -> Any:
    """エントリポイントを同じプロセスで呼び、出力の JSON（無ければ None）を返す。終了コードはいつも 0。"""
    out = io.StringIO()
    text = payload if isinstance(payload, str) else json.dumps(payload)
    assert main.run_entry(["entry.py", runtime, event], io.StringIO(text), out) == 0
    got = out.getvalue()
    return json.loads(got) if got.strip() else None


@pytest.fixture
def relay(tmp_path, monkeypatch):
    """中継の作業ディレクトリ。今の起動は L1 で、hook の環境も L1。"""
    directory = tmp_path / "relay"
    directory.mkdir()
    monkeypatch.setenv("NDF_RELAY_DIR", str(directory))
    monkeypatch.setenv("NDF_RELAY_LAUNCH", "L1")
    signals.set_launch(directory, "L1")
    return directory


LAUNCH = "a" * 32
"""`relay_child` の起動の ID（ラッパーが作る形）。"""


@pytest.fixture
def relay_child(relay, monkeypatch):
    """中継のラッパーが起動した子の会話 `s1` の環境（起動は `LAUNCH`）。返すのは中継の作業ディレクトリ。"""
    signals.set_launch(relay, LAUNCH)
    monkeypatch.setenv("NDF_RELAY_LAUNCH", LAUNCH)
    monkeypatch.setenv("NDF_RELAY_SESSION", "s1")
    return relay


def busy(directory: Path) -> tuple[int, int, str] | None:
    """子の会話の起動の記録の（作業の件数, 監視の件数, 書いた事象）。無ければ None。"""
    got = signals.read_busy(directory, LAUNCH, "s1")
    return (got[0], got[3], got[1]) if got is not None else None


def boom(*_args: Any, **_kwargs: Any) -> Any:
    """呼ばれないことを確かめる差し替え・失敗させる差し替え。"""
    raise RuntimeError("呼ばれた")


@pytest.fixture
def counted_tail(monkeypatch):
    """会話の記録の末尾を読んだ回数。"""
    got = {"n": 0}
    real = context.read_tail

    def wrapped(*args, **kw):
        got["n"] += 1
        return real(*args, **kw)

    monkeypatch.setattr(context, "read_tail", wrapped)
    return got


def ndf_repo(root: Path) -> None:
    """`root` を NDF の引継ぎの規約を使うリポジトリ（メインディレクトリに .ndf）にする。"""
    (root / ".git").mkdir(parents=True, exist_ok=True)
    (root / ".ndf").mkdir(exist_ok=True)


def usage_transcript(root: Path, tokens: int) -> None:
    """`root` を NDF のリポジトリにし、最後の応答の文脈の量が `tokens` の会話の記録を置く（#3995 の 3995:15）。"""
    ndf_repo(root)
    line = {"type": "assistant", "message": {"usage": {"input_tokens": tokens}}}
    (root / "transcript.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")


def _record(kind: str, content: Any) -> dict[str, Any]:
    return {"type": kind, "message": {"content": content}}


def _tool(key: str, out: str) -> list[dict[str, Any]]:
    """Bash の呼び出しとその結果の 2 レコード。`out` は結果の本文。"""
    return [
        _record("assistant", [{"type": "tool_use", "id": key, "name": "Bash", "input": {"command": "ndf progress next x"}}]),
        _record("user", [{"type": "tool_result", "tool_use_id": key, "content": out}]),
    ]


def tool_transcript(path: Path, *tools: tuple[str, str], asked: bool = False) -> str:
    """利用者の入力の後に、`tools`（キーと結果の本文の組）の順に Tool を打った会話の記録。`asked` なら先に AskUserQuestion を使う。"""
    recs = [_record("user", "進めて")]
    if asked:
        recs += [
            _record("assistant", [{"type": "tool_use", "id": "toolu_ask", "name": "AskUserQuestion", "input": {}}]),
            _record("user", [{"type": "tool_result", "tool_use_id": "toolu_ask", "content": "x"}]),
        ]
    for key, out in tools:
        recs += _tool(key, out)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
    return str(path)


def state_dir() -> Path:
    return identity.load().state_dir


def records() -> list[dict[str, Any]]:
    """計測の記録のすべての行。"""
    lines = []
    for path in sorted((state_dir() / "hooks").glob("*.jsonl")):
        lines += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return lines


# ブランチ戦略の設定のテンプレート（代表の 5 種の fixture の web-develop。届け先の行だけを差し替える）
_STRATEGY = Path(__file__).resolve().parents[2] / "fixtures" / "branch_strategy" / "web-develop.json"


def make_repo(root: Path, slug: str = "owner/repo", deliveries: Any = None, worktree: bool = False) -> Path:
    """マージ先のリポジトリ（.git の設定に origin と、.ndf/project.json の `branch_strategy.release.deliveries`）を作る。
    `deliveries` が None なら設定を置かない。"""
    root.mkdir(parents=True, exist_ok=True)
    config = f'[core]\n\tbare = false\n[remote "origin"]\n\turl = git@github.com:{slug}.git\n'
    if worktree:
        common = root.parent / f"{root.name}-main" / ".git"
        gitdir = common / "worktrees" / root.name
        gitdir.mkdir(parents=True, exist_ok=True)
        (common / "config").write_text(config, encoding="utf-8")
        (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
        (root / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    else:
        (root / ".git").mkdir(exist_ok=True)
        (root / ".git" / "config").write_text(config, encoding="utf-8")
    if deliveries is not None:
        section = json.loads(_STRATEGY.read_text(encoding="utf-8"))
        section["release"]["deliveries"] = deliveries
        (root / ".ndf").mkdir(exist_ok=True)
        (root / ".ndf" / "project.json").write_text(json.dumps({"version": 1, "branch_strategy": section}), encoding="utf-8")
    return root


AUTO = [{"target": "リリース対象", "kind": "auto", "channel": "production"}]
MANUAL = [{"target": "リリース対象", "kind": "manual", "channel": "production"}]


def deny_reason(out: Any) -> str | None:
    """PreToolUse の拒否の理由（拒否でなければ None）。"""
    spec = (out or {}).get("hookSpecificOutput") or {}
    return spec.get("permissionDecisionReason") if spec.get("permissionDecision") == "deny" else None


def advise_text(out: Any) -> str | None:
    spec = (out or {}).get("hookSpecificOutput") or {}
    return spec.get("additionalContext")
