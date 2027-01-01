"""`ndf project check`・`schema` の判定と終了コード（#3569）。"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import git_sandbox
import pytest
from filelock import FileLock
from strategy_fixture import section

from ndf import contracts
from ndf.adapters import git
from ndf.core import places
from ndf.domains.project import analysis_record, check, cli, measure_ci, write
from ndf.domains.project import strategy_write as bw
from ndf.domains.project.items import unknown, value_digest
from ndf.domains.records import files


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    """一時のリポジトリ。git の system と global の設定（利用者の除外の設定を含む）を読ませない。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    (tmp_path / "gitconfig").write_text("", encoding="utf-8")
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "t")
    (path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    (path / "README.md").write_text("x\n", encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-qm", "init")
    return path


def _declare(repo: Path, record: dict | None, doc: dict | None = None) -> dict:
    """設定（既定は解析の書いた値の無い新しい形）と、`record` があれば解析の記録を書く。書いた設定を返す。"""
    data = doc if doc is not None else {"version": 1, "analysis": {"written": {}}}
    (repo / ".ndf").mkdir(exist_ok=True)
    (repo / ".ndf" / "project.json").write_text(json.dumps(data), encoding="utf-8")
    if record is not None:
        _put_record(repo, record)
    return data


def _put_record(repo: Path, record: dict) -> None:
    path = files.path(repo, "project-analysis")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record), encoding="utf-8")


def _record(repo: Path) -> dict:
    return json.loads(files.path(repo, "project-analysis").read_text(encoding="utf-8"))


def _fresh_record(repo: Path, doc: dict | None = None) -> dict:
    g = check.git.Git(repo)
    return {
        "version": analysis_record.RECORD_VERSION,
        "analyzer": check.ANALYZER,
        "inputs": check.inputs(g),
        "branches": check.branch_state(g),
        "written_digest": analysis_record.written_digest(doc if doc is not None else {"analysis": {"written": {}}}),
    }


def test_inputs_pick_the_input_table():
    assert check.is_input("pyproject.toml")
    assert check.is_input("sub/package.json")
    assert check.is_input(".github/workflows/ci.yml")
    assert not check.is_input("a/b/package.json")
    assert not check.is_input("README.md")


def test_missing_fresh_stale_and_force(repo, capsys, last_result):
    assert cli.main(["check", "--root", str(repo)]) == 3
    assert last_result(capsys.readouterr().out)["items"][0]["kind"] == "missing"
    _declare(repo, _fresh_record(repo))
    assert cli.main(["check", "--root", str(repo)]) == 0
    assert last_result(capsys.readouterr().out)["metrics"] == {"inputs": 1}
    assert cli.main(["check", "--force", "--root", str(repo)]) == 3
    (repo / "pyproject.toml").write_text("[project]\nname = 'y'\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "change")
    assert cli.main(["check", "--root", str(repo)]) == 3
    got = last_result(capsys.readouterr().out)
    assert got["cause"]["kind"] == "not_applicable"
    assert [i["kind"] for i in got["items"]] == ["stale"]


def test_old_analyzer_is_stale(repo, capsys, last_result):
    _declare(repo, {**_fresh_record(repo), "analyzer": check.ANALYZER - 1})
    assert cli.main(["check", "--root", str(repo)]) == 3
    assert len(last_result(capsys.readouterr().out)["items"]) == 1


def test_broken_ndf_settings_are_2(repo, capsys, last_result):
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    assert cli.main(["check", "--root", str(repo)]) == 2
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "invalid"
    (repo / ".ndf" / "project.json").write_text(json.dumps({"version": 9}), encoding="utf-8")
    assert cli.main(["check", "--root", str(repo)]) == 2


def test_outside_git_cannot_judge(tmp_path, capsys, last_result):
    assert cli.main(["check", "--root", str(tmp_path)]) == 1
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "unknown"


def test_check_reads_the_main_directory_from_a_linked_worktree(repo, tmp_path):
    _declare(repo, _fresh_record(repo))
    _git(repo, "add", ".ndf/project.json")
    _git(repo, "commit", "-qm", "decl")
    linked = tmp_path / "linked"
    _git(repo, "worktree", "add", "-q", str(linked), "-b", "side")
    dirs = check.repo_dirs(linked)
    assert (dirs.top.cwd, dirs.main, dirs.common) == (linked.resolve(), repo.resolve(), (repo / ".git").resolve())
    assert check.judge(linked, False).kind == check.FRESH
    files.path(repo, "project-analysis").unlink()
    assert check.judge(linked, False).kind == check.UNKNOWN
    (repo / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    assert check.judge(linked, False).kind == check.BROKEN


def test_schema_prints_or_writes(tmp_path, capsys, last_result):
    assert cli.main(["schema"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert json.loads("\n".join(out[:-1]))["$id"] == "ndf-settings/project.schema.json"
    target = tmp_path / "s" / "project.schema.json"
    assert cli.main(["schema", "--out", str(target)]) == 0
    assert json.loads(target.read_text(encoding="utf-8"))["type"] == "object"


def test_unknown_subcommand_is_a_usage_error():
    with pytest.raises(SystemExit) as exc:
        cli.main(["measure-all"])
    assert exc.value.code == 2


def _measure_file(tmp_path: Path, items: dict, repo: Path | None = None) -> Path:
    """測定の結果。`repo` を渡せば、入力のファイルのハッシュをそのリポジトリの今の HEAD から入れる。"""
    inputs = check.inputs(check.git.Git(repo)) if repo is not None else {}
    data = {"analyzer": check.ANALYZER, "items": items, "inputs": inputs, "notes": ["注記"]}
    if repo is not None:
        data["branch_state"] = {"head": None, "present": []}  # 一時のリポジトリにはリモートが無い
    path = tmp_path / "measure.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _answers(tmp_path: Path, answers: dict) -> Path:
    path = tmp_path / "answers.json"
    path.write_text(json.dumps(answers), encoding="utf-8")
    return path


def test_the_measure_deadline_comes_from_the_settings_unless_given(tmp_path, monkeypatch):
    seen: list[float] = []

    def fake(root, budget):
        seen.append(budget)
        raise check.CheckError("測らない")

    monkeypatch.setattr(cli, "measure_project", fake)
    monkeypatch.setattr(cli.limits, "seconds", lambda name: {"project.measure": 7.5}[name])
    args = ["measure", "--root", str(tmp_path / "repo"), "--out", str(tmp_path / "m.json")]
    assert cli.main(args) != 0
    assert cli.main([*args, "--budget", "30"]) != 0
    assert seen == [7.5, 30.0]


def test_measure_writes_outside_the_repo_only(repo, tmp_path, capsys, last_result):
    assert cli.main(["measure", "--root", str(repo), "--out", str(repo / "m.json")]) == 1
    out = tmp_path / "out" / "m.json"
    assert cli.main(["measure", "--root", str(repo), "--out", str(out), "--budget", "30"]) == 0
    got = last_result(capsys.readouterr().out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["items"]["ci"]["status"] == "unknown"  # origin が GitHub でない
    assert list(data["items"]) == ["test", "ci", "materials"]
    assert got["metrics"]["out"] == str(out)


def _measure_cli(repo: Path, out: Path) -> dict:
    """`measure` を打ち、保存した測定の結果を返す。"""
    assert cli.main(["measure", "--root", str(repo), "--out", str(out), "--budget", "30"]) == 0
    return json.loads(out.read_text(encoding="utf-8"))


def _commit_in(repo: Path, folder: str, contents: dict[str, str]) -> None:
    (repo / folder).mkdir(exist_ok=True)
    for name, text in contents.items():
        (repo / folder / name).write_text(text, encoding="utf-8")
    _git(repo, "add", folder)
    _git(repo, "commit", "-qm", folder)


def test_issue_8101_a_change_under_a_japanese_directory_is_stale(repo, tmp_path, capsys, last_result):
    _commit_in(repo, "業務", {"package.json": "{}"})
    out = tmp_path / "m.json"
    blob = _git(repo, "rev-parse", "HEAD:業務/package.json").strip()
    assert _measure_cli(repo, out)["inputs"]["業務/package.json"] == blob
    assert _write_cli(repo, out) == 0
    capsys.readouterr()
    assert cli.main(["check", "--root", str(repo)]) == 0
    capsys.readouterr()
    _commit_in(repo, "業務", {"package.json": '{"name": "x"}'})
    assert _judged(capsys, last_result, repo) == (3, ["変わった入力: 業務/package.json"])


def test_issue_8101_a_japanese_directory_measures_the_same_as_an_ascii_one(repo, tmp_path):
    contents = {
        "package.json": '{"scripts": {"test": "vitest run"}, "dependencies": {"react": "^19"}, "devDependencies": {"vitest": "^3"}}',
        "vitest.config.ts": "export default {}\n",
        "compose.yml": "services:\n  db:\n    image: mysql:8\n",
    }
    measured = []
    for folder in ("app", "業務"):
        _commit_in(repo, folder, contents)
        data = _measure_cli(repo, tmp_path / "m.json")
        del data["elapsed_seconds"]
        measured.append(json.loads(json.dumps(data, ensure_ascii=False).replace(f"{folder}/", "<folder>/")))
        _git(repo, "rm", "-rq", folder)
        _git(repo, "commit", "-qm", "remove")
    assert set(measured[0]["inputs"]) == {"pyproject.toml", *(f"<folder>/{name}" for name in contents)}
    assert measured[1] == measured[0]
    found = data["items"]["test"]["candidates"]
    assert [lib["name"] for lib in data["items"]["materials"]["candidates"]["seeds"]["libraries"]] == ["react", "vitest"]
    assert found["runners"] == [{"runner": "vitest", "config": ["業務/vitest.config.ts"], "dependency": ["vitest"]}]
    assert found["compose_services"] == ["db"]


def test_measure_writes_a_path_that_is_not_utf8(repo, tmp_path):
    blob = _git(repo, "rev-parse", "HEAD:README.md").strip()
    # そのような名前を作れないファイルシステムでも通るよう、索引へ直に置く
    row = b"100644 " + blob.encode("ascii") + b"\t\xff/package.json\0"
    subprocess.run(["git", "-C", str(repo), "update-index", "-z", "--index-info"], input=row, check=True)
    _git(repo, "commit", "-qm", "bytes")
    assert _measure_cli(repo, tmp_path / "m.json")["inputs"]["\\xff/package.json"] == blob


def test_measure_masks_secrets_before_writing(repo, tmp_path, monkeypatch, capsys):
    token = "ghp_" + "A" * 24
    data = {"elapsed_seconds": 0.1, "items": {"materials": {"status": "measured", "value": {"readme": f"key {token}"}}}}
    monkeypatch.setattr(cli, "measure_project", lambda root, budget: data)
    out = tmp_path / "out" / "m.json"
    assert cli.main(["measure", "--root", str(repo), "--out", str(out)]) == 0
    assert token not in out.read_text(encoding="utf-8") and token not in capsys.readouterr().out


def test_write_creates_then_keeps_hand_values(repo, tmp_path, capsys, last_result):
    measured = _measure_file(
        tmp_path,
        {"ci": {"status": "measured", "value": {"required_checks": []}}, "test": {"status": "question", "candidates": {}, "evidence": []}},
        repo,
    )
    answers = _answers(tmp_path, {"test": {"value": {"suites": []}}, "nope": {"value": 1}})
    assert cli.main(["write", "--root", str(repo), "--measure", str(measured), "--answers", str(answers), "--dry-run"]) == 0
    assert not (repo / ".ndf").exists()
    out = capsys.readouterr().out
    assert f"書く（--dry-run）: {files.path(repo, 'project-analysis')}（解析の記録" in out
    assert cli.main(["write", "--root", str(repo), "--measure", str(measured), "--answers", str(answers)]) == 0
    got = last_result(capsys.readouterr().out)
    kinds = {r["key"]: r["kind"] for r in got["items"] if "key" in r}
    assert kinds["ci"] == "written" and kinds["test"] == "written" and kinds["nope"] == "ignored"
    decl = json.loads((repo / ".ndf" / "project.json").read_text(encoding="utf-8"))
    assert decl["ci"] == {"required_checks": []} and set(decl["analysis"]) == {"written"}
    assert _record(repo)["analyzer"] == check.ANALYZER
    decl["ci"] = {"required_checks": ["lint"]}  # 人が書き換えた値
    (repo / ".ndf" / "project.json").write_text(json.dumps(decl), encoding="utf-8")
    assert cli.main(["write", "--root", str(repo), "--measure", str(measured), "--answers", str(answers)]) == 0
    rows = {r["key"]: r for r in last_result(capsys.readouterr().out)["items"] if "key" in r}
    assert rows["ci"]["kind"] == "mismatch"
    assert json.loads((repo / ".ndf" / "project.json").read_text(encoding="utf-8"))["ci"] == decl["ci"]


def test_issue_4580_write_keeps_the_flow(repo, tmp_path, capsys, last_result):
    """受け入れ条件 13・I3: project write は利用者の流れの設定（workflow）を書き換えない。"""
    flow = {"commit_tools": ["gitleaks"], "regenerate": [{"paths": ["uv.lock"], "command": "uv lock"}]}
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "project.json").write_text(json.dumps({"version": 1, "workflow": flow}, ensure_ascii=False), encoding="utf-8")
    measured = _checks_file(tmp_path, repo)
    answers = _answers(tmp_path, {"test": {"value": {"suites": []}}})
    assert cli.main(["write", "--root", str(repo), "--measure", str(measured), "--answers", str(answers)]) == 0
    last_result(capsys.readouterr().out)
    assert json.loads((repo / ".ndf" / "project.json").read_text(encoding="utf-8"))["workflow"] == flow


def test_write_refuses_broken_ndf_settings(repo, tmp_path):
    measured = _measure_file(tmp_path, {})
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    assert cli.main(["write", "--root", str(repo), "--measure", str(measured)]) == 2


SECRET = "ghp_abcdefghijklmnopqrstuvwxyz"


def test_merge_item_branches():
    """現状固定（I-008）: 秘密の形・キーが無い・手の値・食い違い・前の write の値の置き換えの各経路。"""

    old = {"x": 1}
    ours = {"materials": value_digest(old)}
    unknown = {"unknown": "測れない"}
    assert write.merge_item("materials", (True, {"t": SECRET}), {"x": 2}, "測った", ours) == (
        {"unknown": write.SECRET_REASON},
        [{"kind": "secret", "key": "materials"}],
        True,
    )
    assert write.merge_item("materials", (False, None), {"t": SECRET}, "測った", {}) == (
        {"unknown": write.SECRET_REASON},
        [{"kind": "secret", "key": "materials"}, {"kind": "unknown", "key": "materials", "reason": write.SECRET_REASON}],
        True,
    )
    assert write.merge_item("materials", (False, None), {"x": 2}, "測った", {}) == (
        {"x": 2},
        [{"kind": "written", "key": "materials", "origin": "測った"}],
        True,
    )
    assert write.merge_item("materials", (True, old), {"x": 2}, "測った", {}) == (
        old,
        [{"kind": "mismatch", "key": "materials", "declared": old, "analyzed": {"x": 2}}],
        False,
    )
    assert write.merge_item("materials", (True, old), {"x": 1}, "測った", {}) == (old, [{"kind": "kept", "key": "materials"}], False)
    assert write.merge_item("materials", (True, old), unknown, "不明", {}) == (old, [{"kind": "kept", "key": "materials"}], False)
    assert write.merge_item("materials", (True, old), {"t": SECRET}, "測った", {}) == (
        old,
        [{"kind": "secret", "key": "materials"}, {"kind": "kept", "key": "materials"}],
        False,
    )
    assert write.merge_item("materials", (True, old), {"x": 2}, "判断した", ours) == (
        {"x": 2},
        [{"kind": "written", "key": "materials", "origin": "判断した"}],
        True,
    )
    assert write.merge_item("materials", (True, old), unknown, "不明", ours) == (
        old,
        [{"kind": "unknown", "key": "materials", "reason": "測れない", "kept_previous": True}],
        True,
    )


def test_row_line_formats_each_kind():
    """現状固定（I-015）: 出力の行の種類ごとの 1 行と、P 番号の当て方。"""

    lines = [
        write.row_line({"kind": "written", "key": "materials", "origin": "測った"}),
        write.row_line({"kind": "kept", "key": "test"}),
        write.row_line({"kind": "secret", "key": "ci"}),
        write.row_line({"kind": "unknown", "key": "ci", "reason": "時間切れ", "kept_previous": True}),
        write.row_line({"kind": "unknown", "key": "test"}),
        write.row_line({"kind": "mismatch", "key": "ci", "declared": {"a": "値"}, "analyzed": [1]}),
        write.row_line({"kind": "note", "key": "notes"}),
    ]
    assert lines == [
        "   materials: 測った",
        "  P2 test: 手の値を保った",
        "  P4 ci: 秘密の形の値を捨てて不明にした",
        "  P4 ci: 不明（時間切れ）（前の値を残した）",
        "  P2 test: 不明（None）",
        '  P4 ci: 食い違い 設定 {"a": "値"} / 解析 [1]',
        "   notes: note",
    ]


# --- 現状固定: cli._ci_items（I-022。CI の項目の入れ方と注記） ---


def _patch_ci(monkeypatch, ci, calls: list) -> None:
    def fake_ci(tree, gh_repo, head, deadline):
        calls.append(("ci", tree, gh_repo, head))
        if isinstance(ci, Exception):
            raise ci
        return ci

    monkeypatch.setattr(measure_ci, "measure", fake_ci)


def test_ci_items_current_behavior_with_ci_part(monkeypatch):
    calls: list = []
    ci_part = {"ci": {"status": "measured", "value": "c"}, "notes": ["ci の注記"]}
    _patch_ci(monkeypatch, ci_part, calls)
    step = cli._Steps(time.monotonic() + 60)
    tree = object()
    assert cli._ci_items(tree, step, "o/r", "abc") == ["ci の注記"]
    assert calls == [("ci", tree, "o/r", "abc")]
    assert step.items == {"ci": ci_part["ci"]}


def test_ci_items_current_behavior_without_ci_part(monkeypatch):
    _patch_ci(monkeypatch, None, [])
    step = cli._Steps(time.monotonic() + 60)
    assert cli._ci_items(object(), step, "o/r", "abc") == []
    assert step.items == {}


def test_ci_items_current_behavior_past_deadline_marks_unknown(monkeypatch):
    calls: list = []
    _patch_ci(monkeypatch, {"never": True}, calls)
    step = cli._Steps(time.monotonic() - 1)
    assert cli._ci_items(object(), step, "o/r", "abc") == []
    assert calls == []
    assert step.items == {"ci": unknown("時間切れ")}


SUITE_SCHEMA = contracts.schema_path("ndf-settings/project") + "#/$defs/Suite"
BASE_SUITE = {"name": "pytest", "runner": "pytest", "command": "pytest"}


@pytest.mark.parametrize("codes", [["5"], 5, [1.5], [True], []])
def test_collect_exit_codes_must_be_a_list_of_integers(codes):
    # 受け入れ条件 14: 整数の並び以外は設定ファイルのスキーマの検査で落ちる
    assert contracts.schema_errors({**BASE_SUITE, "collect_command": "pytest --collect-only -q", "collect_exit_codes": codes}, SUITE_SCHEMA)


def test_collect_exit_codes_need_a_collect_command():
    assert contracts.schema_errors({**BASE_SUITE, "collect_exit_codes": [0, 5]}, SUITE_SCHEMA)
    assert (
        contracts.schema_errors({**BASE_SUITE, "collect_command": "pytest --collect-only -q", "collect_exit_codes": [0, 5]}, SUITE_SCHEMA)
        == []
    )


# --- 解析の記録（#4516）: 判定は .ndf/analysis/project.json を読み、書き出しは記録を分けて書く ---


def _measured(value) -> dict:
    return {"status": "measured", "value": value}


def _checks_file(tmp_path: Path, repo: Path, checks: list[str] | None = None) -> Path:
    """必須チェックだけを持つ測定の結果。"""
    return _measure_file(tmp_path, {"ci": _measured({"required_checks": checks or []})}, repo)


def _write_cli(repo: Path, measure: Path, answers: Path | None = None) -> int:
    return cli.main(["write", "--root", str(repo), "--measure", str(measure), *(["--answers", str(answers)] if answers else [])])


def _settings(repo: Path) -> dict:
    return json.loads((repo / ".ndf" / "project.json").read_text(encoding="utf-8"))


def _judged(capsys, last_result, repo: Path) -> tuple[int, list[str]]:
    code = cli.main(["check", "--root", str(repo)])
    return code, [i["reason"] for i in last_result(capsys.readouterr().out)["items"]]


@pytest.mark.parametrize(
    "text,head",
    [
        ("{", "解析の記録が読めない: "),
        (b'{"version": "\xff"}', "解析の記録が読めない: UTF-8 として読めない"),
        ("AT", "解析の記録が形に合わない: "),
    ],
)
def test_an_unreadable_record_is_stale(repo, capsys, last_result, text, head):
    _declare(repo, None)
    path = files.path(repo, "project-analysis")
    path.parent.mkdir(parents=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    elif text == "AT":
        path.write_text(json.dumps({**_fresh_record(repo), "at": "2026-11-15T00:00:00+00:00"}), encoding="utf-8")
    else:
        path.write_text(text, encoding="utf-8")
    code, reasons = _judged(capsys, last_result, repo)
    assert code == 3 and len(reasons) == 1 and reasons[0].startswith(head)


def test_a_record_with_the_pending_mark_is_stale(repo, capsys, last_result):
    _declare(repo, {**_fresh_record(repo), "pending": True})
    assert _judged(capsys, last_result, repo) == (3, ["前の書き出しが終わっていない"])


OLD_ANALYSIS = {"analyzer": 3, "at": "2026-11-19T01:44:55+00:00", "inputs": {}, "branches": {"head": None, "present": []}}


@pytest.mark.parametrize(
    "doc",
    [
        {
            "version": 1,
            "languages": [{"name": "python", "frameworks": [], "files": 3}],
            "test_duration": {"measured": [{"seconds": 1.0}]},
            "ci": {"provider": "github-actions", "workflows": [], "required_checks": ["pytest"]},
            "analysis": {**OLD_ANALYSIS, "written": {}},
        },
        {"version": 1, "ci": {"provider": "github-actions", "workflows": []}, "analysis": OLD_ANALYSIS},
    ],
)
def test_an_old_settings_is_stale_not_broken(repo, capsys, last_result, doc):
    _declare(repo, _fresh_record(repo, doc), doc)
    code, reasons = _judged(capsys, last_result, repo)
    assert code == 3 and len(reasons) == 1 and reasons[0].startswith("旧い形の値が設定にある: ")


def test_the_second_write_writes_nothing_even_when_the_inputs_change(repo, tmp_path, capsys, last_result):
    measure = _first_write(repo, tmp_path)
    lines = capsys.readouterr().out.splitlines()
    record, decl = _record(repo), _settings(repo)
    assert f"書いた: {files.path(repo, 'project-analysis')}（解析の記録。入力 1 件）" in lines
    assert not any("pyproject.toml" in line for line in lines[:-1])  # 記録は差分でなく要約で出す
    assert set(record) == {"version", "analyzer", "inputs", "branches", "written_digest"}
    assert record["written_digest"] == analysis_record.written_digest(decl)
    assert set(decl["analysis"]) == {"written"}
    assert _ignore_file(repo).read_text(encoding="utf-8") == places.IGNORE_ALL
    assert _judged(capsys, last_result, repo)[0] == 0
    assert _write_cli(repo, measure) == 0
    assert last_result(capsys.readouterr().out)["metrics"]["written"] == 0
    (repo / "pyproject.toml").write_text("[project]\nname = 'y'\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "change")
    assert _write_cli(repo, _checks_file(tmp_path, repo)) == 0
    written = last_result(capsys.readouterr().out)["metrics"]["files"]
    assert str(repo / ".ndf" / "project.json") not in written and str(files.path(repo, "project-analysis")) in written
    assert _judged(capsys, last_result, repo)[0] == 0


def test_restoring_only_the_settings_is_stale_but_hand_values_are_not(repo, tmp_path, capsys, last_result):
    _first_write(repo, tmp_path)
    first = (repo / ".ndf" / "project.json").read_text(encoding="utf-8")
    assert _write_cli(repo, _checks_file(tmp_path, repo, ["lint"])) == 0
    capsys.readouterr()
    decl = _settings(repo)
    decl["materials"] = {"unknown": "人が直した"}  # analysis.written は変えない
    (repo / ".ndf" / "project.json").write_text(json.dumps(decl), encoding="utf-8")
    assert _judged(capsys, last_result, repo)[0] == 0
    (repo / ".ndf" / "project.json").write_text(first, encoding="utf-8")
    assert _judged(capsys, last_result, repo) == (3, ["設定が解析の記録と対応しない"])


def test_write_moves_an_old_settings_keeping_who_wrote_each_item(repo, tmp_path, capsys, last_result):
    materials = {"deferred_milestones": ["後"]}
    doc = {
        "version": 1,
        "materials": materials,
        "test_duration": {"measured": [{"seconds": 1.0}]},
        "ci": {"provider": "github-actions", "workflows": [{"path": "a.yml", "jobs": 1}], "required_checks": ["pytest"]},
        "analysis": {**OLD_ANALYSIS, "written": {"materials": value_digest(materials)}},
    }
    _declare(repo, None, doc)
    items = {"materials": _measured({"deferred_milestones": ["次"]}), "ci": _measured({"required_checks": ["lint"]})}
    assert _write_cli(repo, _measure_file(tmp_path, items, repo)) == 0
    rows = {r["key"]: r["kind"] for r in last_result(capsys.readouterr().out)["items"] if "key" in r}
    decl = _settings(repo)
    assert decl["materials"] == {"deferred_milestones": ["次"]}  # 解析が書いた値は新しい値へ
    assert decl["ci"] == {"required_checks": ["pytest"]} and rows["ci"] == "mismatch"  # 人の値は旧い形のキーだけを外して残す
    assert "test_duration" not in decl and set(decl["analysis"]) == {"written"} and "ci" not in decl["analysis"]["written"]
    assert _judged(capsys, last_result, repo)[0] == 0


def test_write_moves_an_old_settings_without_written_and_required_checks(repo, tmp_path, capsys, last_result):
    _declare(repo, None, {"version": 1, "ci": {"provider": "github-actions", "workflows": []}, "analysis": OLD_ANALYSIS})
    assert _write_cli(repo, _checks_file(tmp_path, repo, ["lint"])) == 0
    decl = _settings(repo)
    assert decl["ci"] == {} and set(decl["analysis"]) == {"written"}


def test_write_without_a_record_replaces_only_the_values_it_wrote(repo, tmp_path, capsys, last_result):
    ours, hand = {"required_checks": []}, {"unknown": "人が書いた"}
    doc = {"version": 1, "ci": ours, "materials": hand, "analysis": {"written": {"ci": value_digest(ours)}}}
    _declare(repo, None, doc)
    items = {"ci": _measured({"required_checks": ["lint"]}), "materials": _measured({"deferred_milestones": []})}
    assert _write_cli(repo, _measure_file(tmp_path, items, repo)) == 0
    decl = _settings(repo)
    assert decl["ci"] == {"required_checks": ["lint"]} and decl["materials"] == hand


@pytest.mark.parametrize("target", ["project", "record"])
def test_a_write_that_fails_after_the_pending_mark_leaves_it_stale(repo, tmp_path, monkeypatch, capsys, last_result, target):
    _first_write(repo, tmp_path)
    changed = _checks_file(tmp_path, repo, ["lint"])
    real = cli.signals.replace_text

    def failing(path, text):
        final_record = path == files.path(repo, "project-analysis") and '"pending"' not in text
        if (target == "project" and path.name == "project.json" and path.parent.name == ".ndf") or (target == "record" and final_record):
            raise OSError("書けない")
        return real(path, text)

    monkeypatch.setattr(cli.signals, "replace_text", failing)
    assert _write_cli(repo, changed) == 1
    monkeypatch.setattr(cli.signals, "replace_text", real)
    capsys.readouterr()
    assert _judged(capsys, last_result, repo) == (3, ["前の書き出しが終わっていない"])
    assert _write_cli(repo, changed) == 0
    assert "pending" not in _record(repo)
    capsys.readouterr()
    assert _judged(capsys, last_result, repo)[0] == 0


def test_changing_only_the_answers_leaves_no_pending_mark(repo, tmp_path, capsys, last_result):
    measure = _measure_file(tmp_path, {"test": {"status": "question", "candidates": {}, "evidence": []}}, repo)
    assert _write_cli(repo, measure, _answers(tmp_path, {"test": {"value": {"suites": []}}})) == 0
    record = _record(repo)
    suites = {"suites": [{"name": "pytest", "runner": "pytest", "command": "pytest"}]}
    assert _write_cli(repo, measure, _answers(tmp_path, {"test": {"value": suites}})) == 0
    capsys.readouterr()
    assert _settings(repo)["test"] == suites
    assert {k: v for k, v in _record(repo).items() if k != "written_digest"} == {k: v for k, v in record.items() if k != "written_digest"}
    assert "pending" not in _record(repo)
    assert _judged(capsys, last_result, repo)[0] == 0


# --- 書き出しを守る（#4516）: 記録が git に無視されることを git に確かめさせ、設定の書き込みと同じロックで守る ---

GUARDS = ("check-ignore", "ls-files")  # 計画が設定と記録のパスを 1 回で確かめ、`.gitignore` を作るときだけ索引も読む


def _count_guards(monkeypatch, fail: dict[str, git.Completed] | None = None) -> list[str]:
    """`git ls-files`・`git check-ignore` の起動を数える。`fail` に挙げたコマンドは起動せずにその結果を返す
    （`run_bytes` の起動は、終了コードが 0 でも 1 でもなければ `GitError`）。"""
    calls: list[str] = []
    real, real_bytes = git.Git.attempt, git.Git.run_bytes

    def counted(self, *args):
        if args and args[0] in GUARDS:
            calls.append(args[0])
            if fail and args[0] in fail:
                return fail[args[0]]
        return real(self, *args)

    def counted_bytes(self, *args, stdin=None, codes=(0,)):
        if args and args[0] in GUARDS:
            calls.append(args[0])
            if fail and args[0] in fail:
                done = fail[args[0]]
                if done.returncode not in codes:
                    raise git.GitError(f"git {' '.join(args)} が失敗（終了コード {done.returncode}）: {done.stderr.strip()}")
                return done.stdout.encode("utf-8")
        return real_bytes(self, *args, stdin=stdin, codes=codes)

    monkeypatch.setattr(git.Git, "attempt", counted)
    monkeypatch.setattr(git.Git, "run_bytes", counted_bytes)
    return calls


def _stopped(capsys, last_result) -> str:
    got = last_result(capsys.readouterr().out)
    assert got["status"] == "stopped"
    return got["summary"]


def _ignore_file(repo: Path) -> Path:
    """記録のディレクトリを git から外す `.gitignore`。"""
    return files.path(repo, "project-analysis").parent / ".gitignore"


def _first_write(repo: Path, tmp_path: Path) -> Path:
    measure = _checks_file(tmp_path, repo)
    assert _write_cli(repo, measure) == 0
    return measure


def test_an_empty_gitignore_stops_the_write_unless_git_ignores_the_record_elsewhere(repo, tmp_path, capsys, last_result):
    ignore = _ignore_file(repo)
    ignore.parent.mkdir(parents=True)
    ignore.write_text("", encoding="utf-8")
    measure = _checks_file(tmp_path, repo)
    assert _write_cli(repo, measure) == 1
    assert _stopped(capsys, last_result).startswith(".ndf/analysis/project.json が git に無視されない")
    assert not (repo / ".ndf" / "project.json").exists() and not files.path(repo, "project-analysis").exists()
    assert ignore.read_text(encoding="utf-8") == ""
    with (repo / ".git" / "info" / "exclude").open("a", encoding="utf-8") as fh:
        fh.write(".ndf/analysis/project.json\n")  # 無視の出所は問わない
    assert _write_cli(repo, measure) == 0
    assert _record(repo)["analyzer"] == check.ANALYZER and ignore.read_text(encoding="utf-8") == ""


def test_a_negated_root_pattern_does_not_bring_the_record_back(repo, tmp_path):
    (repo / ".gitignore").write_text("!.ndf/analysis/\n!.ndf/analysis/project.json\n", encoding="utf-8")
    _first_write(repo, tmp_path)
    done = subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", files.relpath("project-analysis")], check=False)
    assert done.returncode == 0
    assert ".ndf/analysis" not in _git(repo, "status", "--porcelain", "--untracked-files=all")


def test_a_tracked_record_stops_the_write_before_the_gitignore(repo, tmp_path, monkeypatch, capsys, last_result):
    _put_record(repo, {"tracked": True})
    _git(repo, "add", "-f", files.relpath("project-analysis"))
    calls = _count_guards(monkeypatch)
    assert _write_cli(repo, _checks_file(tmp_path, repo)) == 1
    assert calls == ["check-ignore", "ls-files"]
    assert _stopped(capsys, last_result) == f".ndf/analysis/ の下のファイルが git に追跡されている: {files.relpath('project-analysis')}"
    assert not _ignore_file(repo).exists() and not (repo / ".ndf" / "project.json").exists()
    assert _record(repo) == {"tracked": True}


def test_a_tracked_gitignore_removed_from_the_worktree_is_not_made_again(repo, tmp_path, capsys, last_result):
    measure = _first_write(repo, tmp_path)
    ignore = _ignore_file(repo)
    _git(repo, "add", "-f", str(ignore.relative_to(repo)))
    _git(repo, "commit", "-qm", "track the gitignore")
    ignore.unlink()
    record = _record(repo)
    capsys.readouterr()
    assert _write_cli(repo, measure) == 1
    assert "git に追跡されている" in _stopped(capsys, last_result)
    assert not ignore.exists() and _record(repo) == record


def test_nothing_to_write_stops_on_no_guard_even_with_a_tracked_record(repo, tmp_path, monkeypatch, capsys, last_result):
    measure = _first_write(repo, tmp_path)
    _git(repo, "add", "-f", files.relpath("project-analysis"))
    calls = _count_guards(monkeypatch)
    capsys.readouterr()
    assert _write_cli(repo, measure) == 0
    assert calls == ["check-ignore"] and last_result(capsys.readouterr().out)["metrics"]["written"] == 0


def test_updating_the_record_asks_git_once(repo, tmp_path, monkeypatch, capsys, last_result):
    _first_write(repo, tmp_path)
    calls = _count_guards(monkeypatch)
    capsys.readouterr()
    assert _write_cli(repo, _checks_file(tmp_path, repo, ["lint"])) == 0
    assert calls == ["check-ignore"] and last_result(capsys.readouterr().out)["metrics"]["written"] > 0


def test_making_only_the_gitignore_again_runs_each_guard_once(repo, tmp_path, monkeypatch, capsys, last_result):
    measure = _first_write(repo, tmp_path)
    _ignore_file(repo).unlink()
    calls = _count_guards(monkeypatch)
    capsys.readouterr()
    assert _write_cli(repo, measure) == 0
    assert calls == list(GUARDS)
    assert last_result(capsys.readouterr().out)["metrics"]["files"] == []
    assert _ignore_file(repo).read_text(encoding="utf-8") == places.IGNORE_ALL


def test_check_ignored_reads_sources_with_a_colon_and_skips_negated_rules(monkeypatch, tmp_path):
    """出所のパスにコロンがあっても、NUL 区切りの出力から出所・行・パターン・パスを読む。否定の行に当たったパスは無視されない扱い。"""
    seen = {}
    rows = [
        ("/home/u/a:b/ignore", "3", "!.ndf/analysis/project.json", ".ndf/analysis/project.json"),
        ("/home/u/a:b/ignore", "1", ".ndf/", ".ndf/project.json"),
    ]
    out = "".join(f"{field}\0" for row in rows for field in row)

    def fake(self, *args, stdin=None, codes=(0,)):
        seen.update(args=args, stdin=stdin, codes=tuple(codes))
        return out.encode("utf-8")

    monkeypatch.setattr(git.Git, "run_bytes", fake)
    got = write.check_ignored(tmp_path, [".ndf/project.json", ".ndf/analysis/project.json"])
    assert got == write.Ignored({".ndf/project.json": ("/home/u/a:b/ignore", "1", ".ndf/")}, None)
    assert seen == {
        "args": ("check-ignore", "-v", "-z", "--stdin"),
        "stdin": b".ndf/project.json\0.ndf/analysis/project.json\0",
        "codes": (0, 1),
    }
    assert write.ignored_notes(got, [".ndf/project.json"])[0]["source"] == "/home/u/a:b/ignore:1"


def _tree(repo: Path) -> tuple[bytes | None, dict[str, bytes]]:
    """索引とworktreeの状態（.git/index の中身と、.git の外の各ファイル（無視されたものを含む）のパスと中身）。git は起動しない。
    書き込みの前に取るロックの保存先（`.ndf/var/`。自分で無視させる機械の状態）は数えない。"""
    index = repo / ".git" / "index"
    contents = {
        str(f.relative_to(repo)): f.read_bytes()
        for f in sorted(repo.rglob("*"))
        if f.is_file() and ".git" not in f.relative_to(repo).parts and f.relative_to(repo).parts[:2] != (".ndf", "var")
    }
    return (index.read_bytes() if index.exists() else None), contents


@pytest.mark.parametrize("command, existing_ignore", [("ls-files", None), ("check-ignore", "*\n")])
def test_git_that_cannot_tell_leaves_the_tree_as_it_was(repo, tmp_path, monkeypatch, capsys, last_result, command, existing_ignore):
    """索引を読めないとき・除外を確かめられないとき（`.gitignore` を作る回も含む）に、何も書かずに止まる。"""
    ignore = _ignore_file(repo)
    if existing_ignore is not None:
        ignore.parent.mkdir(parents=True)
        ignore.write_text(existing_ignore, encoding="utf-8")
    before = _tree(repo)
    calls = _count_guards(monkeypatch, {command: git.Completed(128, "", "fatal: index file corrupt\n")})
    assert _write_cli(repo, _checks_file(tmp_path, repo)) == 1
    summary = _stopped(capsys, last_result)
    assert summary.startswith("git が .ndf/analysis/ の追跡と無視を確かめられない: ") and summary.endswith("fatal: index file corrupt")
    assert calls == (list(GUARDS) if command == "ls-files" else ["check-ignore"])
    assert _tree(repo) == before


@pytest.mark.parametrize("creates_ignore", [True, False])
def test_an_unanswered_ignore_check_stops_before_any_write(tmp_path, monkeypatch, creates_ignore):
    """計画の `git check-ignore` が判定できなければ、`.gitignore` を作る回も作らない回も、git を起動せず何も書かずに止まる。"""

    def no_git(self, *args):
        raise AssertionError(f"git を起動した: {args}")

    monkeypatch.setattr(git.Git, "attempt", no_git)
    record = files.path(tmp_path, "project-analysis")
    planned = [write.File(record, files.relpath("project-analysis"), None, "{}\n", "解析の記録")]
    if not creates_ignore:
        record.parent.mkdir(parents=True)
        _ignore_file(tmp_path).write_text("*\n", encoding="utf-8")
    plan = write.Plan(planned, [], write.Ignored({}, "fatal: beyond a symbolic link"))
    with pytest.raises(write.WriteError, match="確かめられない: fatal: beyond a symbolic link"):
        cli._commit(tmp_path, plan)
    assert not record.exists() and _ignore_file(tmp_path).exists() is not creates_ignore


def test_a_held_lock_stops_the_write_without_reading(repo, tmp_path, monkeypatch, capsys, last_result):
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "project.json").write_text("{", encoding="utf-8")  # 読めば終了コード 2 になる設定
    measure = _checks_file(tmp_path, repo)
    real = cli.limits.seconds
    monkeypatch.setattr(cli.limits, "seconds", lambda name: 0 if name == "branch-strategy.write-lock" else real(name))
    with FileLock(str(bw.lock_at(repo))):
        assert _write_cli(repo, measure) == 1
        assert _stopped(capsys, last_result) == "別の実行が設定を書いています。終わってから打ち直してください"
        assert cli.main(["write", "--root", str(repo), "--measure", str(measure), "--dry-run"]) == 2  # --dry-run はロックを取らない
    assert (repo / ".ndf" / "project.json").read_text(encoding="utf-8") == "{"


def test_approval_returns_the_waits_and_what_each_value_changes_without_writing(repo, capsys) -> None:
    """`ndf project approval` は、承認が必要か・受ける所・マージする主体・理由の設定・値ごとの違いを返し、設定を変えない（#7655）。"""
    strategy = {**section("web-trunk"), "deploy_environments": [{"name": "prod", "role": "production", "channel": "production"}]}
    _declare(repo, None, {"version": 1, "phase": "production", "branch_strategy": strategy})
    declared = repo / ".ndf" / "project.json"
    before = declared.read_bytes()
    assert cli.main(["approval", "--root", str(repo)]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    issue = got["items"][0]
    assert (issue["name"], issue["waits_for"], issue["merged_by"], issue["cause"]["key"]) == ("issue_pr", "gate", "ndf", "project.phase")
    changed = {(c["key"].removeprefix("project.branch_strategy."), c["value"]): c["then"] for c in issue["changes"]}
    assert "承認を待たずに NDF がマージする" in changed["project.phase", "initial"]
    review = changed["approval.via", "review"]
    assert "作成者は自分の PR を承認できない" in review and "merge.actor を human" in review
    assert declared.read_bytes() == before and _git(repo, "status", "--short", "--", ".ndf") == "?? .ndf/\n"
    assert [p.name for p in (repo / ".ndf").iterdir()] == ["project.json"]


@pytest.mark.parametrize("body", ["{", '{"version": 1, "branch_strategy": {}}'])
def test_approval_stops_on_broken_settings(repo, capsys, body) -> None:
    _declare(repo, None)
    (repo / ".ndf" / "project.json").write_text(body, encoding="utf-8")
    assert cli.main(["approval", "--root", str(repo)]) == 2
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["cause"]["kind"] == "invalid"
