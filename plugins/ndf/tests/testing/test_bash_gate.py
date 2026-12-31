"""`ndf run` の AI の Bash の前の hook（#6374）: テストを `ndf test-slot run` に包み、同じスロットで待たせる。"""

from __future__ import annotations

import io
import json
import os
import shlex
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from ndf.contracts import causes
from ndf.testing import bash_gate, command, slots
from ndf.testing import limits as limits_mod
from ndf.testing.limits import Limits

SRC = Path(bash_gate.__file__).resolve().parents[2]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """runner が `fakerun`（呼ばれたらマーカーのファイルを書く）のプロジェクト。スロットは 1 本で、保存先は一時ディレクトリ。"""
    root = tmp_path / "project"
    (root / ".ndf").mkdir(parents=True)
    suites = [{"name": "fake", "runner": "fakerun", "command": "fakerun ."}]
    (root / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites}}))
    _resources(root, {"max_runs": 1, "memory_floor_mib": 1})
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "fakerun"
    fake.write_text('#!/bin/sh\necho ran >> "$FAKERUN_OUT"\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKERUN_OUT", str(tmp_path / "ran.txt"))
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(tmp_path / "slots"))
    for name in (slots.HELD_ENV, slots.CI_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(root)
    return root


def _resources(root: Path, section: dict) -> None:
    (root / ".ndf" / "resources.json").write_text(json.dumps({"test_slots": section}))


@pytest.fixture
def ndf_bin(tmp_path: Path) -> Path:
    """`ndf` の代わり（実行できるファイル。hook は存在と実行の可否だけを見る）。"""
    path = tmp_path / "ndf"
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def _payload(project: Path, text: str, **extra: object) -> dict:
    return {"tool_name": "Bash", "tool_input": {"command": text, **extra}, "cwd": str(project)}


def _wrapped_words(decided: dict | None) -> list[str]:
    assert decided is not None
    out = decided["hookSpecificOutput"]
    assert out["permissionDecision"] == "allow"
    return shlex.split(out["updatedInput"]["command"])


def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """スロットを待たずに 1 度だけ取りに行く上限（本物の時間を待たない）。"""
    monkeypatch.setattr(limits_mod, "load_limits", lambda cwd, **_: Limits(1, 1, 0))


def _whole_test_held(project: Path, environ: dict | None = None):
    """別の `ndf run` の AI のテストが持つスロット（全体テスト 1 本）。"""
    return slots.gate("fakerun .", project, options=slots.GateOptions(environ={**os.environ, **(environ or {})}))


def test_ai_test_is_wrapped_and_the_second_waits_for_the_first(project, ndf_bin, monkeypatch, capsys, tmp_path):
    # max_runs 1: 1 本目（別の AI のテスト）がスロットを持つ間、2 本目の AI のテストは流れずに待つ。1 本目が終われば流れる
    words = _wrapped_words(bash_gate.decide(_payload(project, "fakerun ."), str(ndf_bin), environ={}))
    assert words == [str(ndf_bin), "test-slot", "run", "--", "fakerun ."]
    _no_wait(monkeypatch)

    with _whole_test_held(project):
        assert command.main(words[2:]) == causes.exit_code("wait_timeout")
        assert not (tmp_path / "ran.txt").exists()
    capsys.readouterr()
    assert command.main(words[2:]) == 0
    assert (tmp_path / "ran.txt").read_text() == "ran\n"


def test_test_inside_docker_compose_is_wrapped(project, ndf_bin):
    text = "docker compose run --rm backend fakerun -q -n 4 backend/tests"
    decided = bash_gate.decide(_payload(project, text, timeout=1000, description="テスト"), str(ndf_bin), environ={})

    words = _wrapped_words(decided)
    assert words[1:4] == ["test-slot", "run", "--"] and words[4] == text
    updated = decided["hookSpecificOutput"]["updatedInput"]
    assert updated["description"] == "テスト" and updated["timeout"] == bash_gate.BASH_TIMEOUT_MS


def test_composer_script_that_runs_the_test_is_wrapped_and_takes_the_slot(project, ndf_bin, monkeypatch, capsys):
    (project / "composer.json").write_text(json.dumps({"scripts": {"test": "@php vendor/bin/fakerun"}}))
    assert bash_gate.decide(_payload(project, "composer install"), str(ndf_bin), environ={}) is None

    words = _wrapped_words(bash_gate.decide(_payload(project, "composer test"), str(ndf_bin), environ={}))
    _no_wait(monkeypatch)
    with _whole_test_held(project):
        assert command.main(words[2:]) == causes.exit_code("wait_timeout")


@pytest.mark.parametrize("text", ["kill 12; composer -d sub test", "kill 12; cd sub && composer test"])
def test_command_before_a_heavy_composer_script_is_sent_back(project, ndf_bin, text):
    # scripts は移動先の composer.json で見分ける。見落とすと kill ごと包まれてスロットを待つ（#7737）
    (project / "sub").mkdir()
    (project / "sub" / "composer.json").write_text(json.dumps({"scripts": {"test": "@php vendor/bin/fakerun"}}))

    out = bash_gate.decide(_payload(project, text), str(ndf_bin), environ={})["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny" and "kill 12" in out["permissionDecisionReason"]


def test_composer_script_that_runs_the_lint_is_wrapped_when_lint_waits(project, ndf_bin):
    suites = [{"name": "stan", "runner": "phpstan", "kind": "lint", "command": "vendor/bin/phpstan analyse"}]
    (project / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites}}))
    (project / ".ndf" / "resources.json").write_text(json.dumps({"lint_slots": {"max_runs": 1}}))
    (project / "composer.json").write_text(json.dumps({"scripts": {"stan": "phpstan analyse"}}))

    assert _wrapped_words(bash_gate.decide(_payload(project, "composer stan"), str(ndf_bin), environ={}))


def test_scoped_test_is_wrapped_only_when_the_setting_asks(project, ndf_bin, tmp_path, monkeypatch, capsys):
    text = "fakerun tests/test_a.py"
    assert bash_gate.decide(_payload(project, text), str(ndf_bin), environ={}) is None

    _resources(project, {"max_runs": 1, "memory_floor_mib": 1, "scoped": True})
    words = _wrapped_words(bash_gate.decide(_payload(project, text), str(ndf_bin), environ={}))
    # 包んだ範囲のテストも、test-slot run の側でスロットを取る（ほかのテストが持てば流れない）
    _no_wait(monkeypatch)
    with _whole_test_held(project):
        assert command.main(words[2:]) == causes.exit_code("wait_timeout")
    assert not (tmp_path / "ran.txt").exists()


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize(
    ("text", "always"),
    [("vitest run --shard=1/3", True), ("vitest run", True), ("vitest run a.test.ts", False)],
)
def test_vitest_without_target_files_is_always_wrapped(project, ndf_bin, text, always, scoped):
    suites = [{"name": "unit", "runner": "vitest", "command": "npm test"}]
    (project / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites}}))
    _resources(project, {"max_runs": 1, "memory_floor_mib": 1, "scoped": scoped})

    decided = bash_gate.decide(_payload(project, text), str(ndf_bin), environ={})

    if always or scoped:
        assert _wrapped_words(decided) == [str(ndf_bin), "test-slot", "run", "--", text]
    else:
        assert decided is None


def test_folder_test_waits_even_when_tests_run_on_ci_only(project, ndf_bin, monkeypatch):
    # 全体テストは断るが、フォルダーを挙げたテストは断らずに順番を待たせる（#7784）
    suites = [{"name": "fake", "runner": "fakerun", "command": "fakerun ."}]
    (project / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites, "ci": {"only": True}}}))
    (project / "tests").mkdir()

    words = _wrapped_words(bash_gate.decide(_payload(project, "fakerun tests"), str(ndf_bin), environ={}))
    _no_wait(monkeypatch)
    with _whole_test_held(project):
        assert command.main(words[2:]) == causes.exit_code("wait_timeout")


def test_queued_and_light_tests_can_be_counted_afterwards(project, ndf_bin, tmp_path, capsys):
    for text in ("fakerun tests/test_a.py", "ls tests"):  # 軽いテストは記録に残し、テストでないコマンドは残さない
        assert bash_gate.decide(_payload(project, text), str(ndf_bin), environ={}) is None
    assert command.main(["run", "--", "fakerun tests/test_a.py"]) == 0
    assert command.main(["run", "--", "fakerun tests/unit"]) == 0
    capsys.readouterr()

    assert command.main(["report"]) == 0
    metrics = json.loads(capsys.readouterr().out)["metrics"]
    assert (metrics["runs"], metrics["waited_runs"], metrics["light_runs"]) == (1, 0, 2)


def test_whole_test_is_refused_with_a_reason_when_tests_run_on_ci_only(project, ndf_bin):
    suites = [{"name": "fake", "runner": "fakerun", "command": "fakerun ."}]
    (project / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites, "ci": {"only": True}}}))

    whole = bash_gate.decide(_payload(project, "fakerun"), str(ndf_bin), environ={})
    assert whole is not None
    out = whole["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny" and "test.ci.only" in out["permissionDecisionReason"]
    assert "updatedInput" not in out
    # 範囲を絞ったテストは断らずに包む
    assert _wrapped_words(bash_gate.decide(_payload(project, "fakerun -n 4 tests/test_a.py"), str(ndf_bin), environ={}))


@pytest.mark.parametrize(
    "text",
    [
        "kill 12; sleep 1; fakerun tests -n 2",
        "git status && fakerun .",
        "cd sub\npkill -f fakerun\nfakerun .",
        "kill 12 | cat; fakerun .",
        "python3 - <<'E'\nprint(1)\nE\nfakerun .",
    ],
)
def test_a_command_before_the_heavy_test_is_not_made_to_wait_for_the_slot(project, ndf_bin, text):
    # 前の kill までスロットを待つと、止めたいテストが終わるまで動かない（#7737）。理由を返して断り、分けて打たせる
    decided = bash_gate.decide(_payload(project, text), str(ndf_bin), environ={})

    assert decided is not None
    out = decided["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny" and "分けて" in out["permissionDecisionReason"]
    assert "updatedInput" not in out


@pytest.mark.parametrize(
    "text",
    [
        "cd sub && export A=1; B=2; set -o pipefail; fakerun -n 2 tests | tail -5",  # シェルの状態を変えるだけのコマンド
        "ls tests/*.py | xargs fakerun -n 2",  # 重いテストへ渡すパイプ
        "fakerun . ; kill 12",  # 後ろのコマンド
        "cat <<'EOF' > memo.txt\nfakerun .\nEOF",  # ヒアドキュメントの中身は、コマンドとして読まない
    ],
)
def test_commands_that_cannot_or_need_not_be_split_are_wrapped_together(project, ndf_bin, text):
    assert _wrapped_words(bash_gate.decide(_payload(project, text), str(ndf_bin), environ={}))[4] == text


def test_a_declared_suite_command_is_wrapped_as_it_is(project, ndf_bin):
    text = "./prepare && fakerun ."
    suites = [{"name": "fake", "runner": "fakerun", "command": text}]
    (project / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites}}))

    assert _wrapped_words(bash_gate.decide(_payload(project, text), str(ndf_bin), environ={}))[4] == text


@pytest.mark.parametrize(
    "broken",
    [
        lambda project, ndf_bin: (project / ".ndf" / "resources.json").write_text("{"),
        lambda project, ndf_bin: _resources(project, {"scoped": "yes"}),
        lambda project, ndf_bin: ndf_bin.unlink(),
    ],
    ids=["読めない設定", "誤った scoped", "ndf が無い"],
)
def test_broken_slot_mechanism_lets_the_test_run_as_it_is(project, ndf_bin, broken):
    broken(project, ndf_bin)

    assert bash_gate.decide(_payload(project, "fakerun ."), str(ndf_bin), environ={}) is None


def test_hook_failure_never_stops_bash(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("JSON でない"))

    assert bash_gate.main("/nowhere/ndf") == 0
    assert capsys.readouterr().out == ""


def test_light_nested_and_already_wrapped_commands_pass(project, ndf_bin):
    assert bash_gate.decide(_payload(project, "git status"), str(ndf_bin), environ={}) is None
    assert bash_gate.decide(_payload(project, "fakerun ."), str(ndf_bin), environ={slots.HELD_ENV: "x"}) is None
    wrapped = f"{ndf_bin} test-slot run -- 'fakerun .'"
    assert bash_gate.decide(_payload(project, wrapped), str(ndf_bin), environ={}) is None
    assert bash_gate.decide({"tool_name": "Read", "tool_input": {"file_path": "a"}}, str(ndf_bin), environ={}) is None


def test_settings_run_the_hook_that_wraps_the_test(project, ndf_bin):
    # `ndf run` が --settings で渡す hook のコマンドを、Claude Code と同じく payload を標準入力に渡して打つ
    hook = bash_gate.settings(ndf_bin)["hooks"]["PreToolUse"][0]
    assert hook["matcher"] == "Bash"
    done = subprocess.run(
        hook["hooks"][0]["command"],
        shell=True,
        input=json.dumps(_payload(project, "fakerun .")),
        capture_output=True,
        text=True,
        check=True,
    )
    assert _wrapped_words(json.loads(done.stdout))[1:3] == ["test-slot", "run"]


def test_slot_is_given_back_when_the_wrapper_process_is_killed(project, tmp_path, monkeypatch):
    # テストの途中で `ndf run`（とその AI）が落ちても、スロットは残らない（オーナーのロックはカーネルが解く）
    started = tmp_path / "started"
    script = f"echo $$ > {shlex.quote(str(started))}; echo up; exec sleep 600"
    fake = tmp_path / "bin" / "fakerun"
    fake.write_text(f"#!/bin/sh\n{script}\n")
    code = (
        f"import sys; sys.path.insert(0, {str(SRC)!r}); from ndf.testing import command; sys.exit(command.main(['run', '--', 'fakerun .']))"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=project, stdout=subprocess.PIPE, text=True, start_new_session=True)
    try:
        assert proc.stdout is not None and proc.stdout.readline() == "up\n"  # テストがスロットの下で動いている
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait()
    finally:
        if started.exists():
            os.killpg(os.getpgid(int(started.read_text())), signal.SIGKILL)  # スロットの外に残ったテストの組を片付ける
        proc.stdout.close()
    _no_wait(monkeypatch)

    with _whole_test_held(project) as held:
        assert held.index is not None


@pytest.mark.parametrize(
    "changed",
    [{"tool_name": "Read"}, {"tool_input": None}, {"tool_input": "fakerun ."}, {"tool_input": {}}, {"tool_input": {"command": 1}}],
)
def test_a_payload_without_a_bash_command_passes(project, ndf_bin, changed):
    # 現状固定（#7811）
    assert bash_gate.decide({**_payload(project, "fakerun ."), **changed}, str(ndf_bin), environ={}) is None


@pytest.mark.parametrize(
    ("given", "want"),
    [({}, bash_gate.BASH_TIMEOUT_MS), ({"timeout": "長く"}, bash_gate.BASH_TIMEOUT_MS), ({"timeout": 700000}, 700000)],
)
def test_the_wrapped_command_keeps_only_a_longer_timeout(project, ndf_bin, given, want):
    # 現状固定（#7811）
    decided = bash_gate.decide(_payload(project, "fakerun .", **given), str(ndf_bin), environ={})
    assert decided is not None and decided["hookSpecificOutput"]["updatedInput"]["timeout"] == want


def test_the_whole_test_on_ci_only_is_refused_before_being_split(project, ndf_bin):
    # 現状固定（#7811）: 分けて打っても流せないので、CI だけで流すことを先に伝える
    suites = [{"name": "fake", "runner": "fakerun", "command": "fakerun ."}]
    (project / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites, "ci": {"only": True}}}))
    decided = bash_gate.decide(_payload(project, "git status && fakerun"), str(ndf_bin), environ={})
    assert decided is not None and decided["hookSpecificOutput"]["permissionDecisionReason"] == bash_gate.CI_ONLY_REASON
