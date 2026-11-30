"""外のオーガナイザーとのファイルのやり取り（file-organizer）と、計画の記録の保存先（parallel）（#3097・#2439）。"""

from __future__ import annotations

import json

import git_sandbox
import pytest

from ndf.contracts import facts
from ndf.progress.plan import external, run

FIELDS = {
    "id": "loop-l20261102-r000000000042",
    "lane": "loop-l20261102",
    "prs": [2440],
    "issues": [2439],
    "sprint_state": "/work/repo/.ndf/tmp/s1/8-release-request-state",
    "at": "2026-11-02T13:00:00Z",
}


@pytest.mark.parametrize("case", facts.rows("entrypoint-cases", entrypoint="file-organizer"), ids=lambda r: r["id"])
def test_exchange_file_follows_the_entrypoint_cases(case):
    assert (external.exchange_file(case["call"]) is not None) is case["valid"]


def test_organizer_dir_is_given_by_the_environment():
    assert external.organizer_dir({}) is None
    assert str(external.organizer_dir({"NDF_ORGANIZER_DIR": "/o"})) == "/o"


def test_a_request_is_written_whole_under_requests_and_read_back(tmp_path):
    body = external.request_body(FIELDS, "11.0.0")
    path, created = external.write_request(tmp_path, body)
    assert created and path.relative_to(tmp_path).as_posix() == "requests/loop-l20261102-r000000000042.json"
    assert external.exchange_file(path.relative_to(tmp_path).as_posix()) == "organizer-request"
    assert json.loads(path.read_text(encoding="utf-8")) == {**FIELDS, "kind": "request", "ndf_version": "11.0.0"}
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_a_request_with_the_same_id_is_not_overwritten(tmp_path):
    """同じ ID のリクエストは上書きしない。中身が同じなら何もせず既存を返し、違えば断って前の中身を残す（#3118）。"""
    body = external.request_body(FIELDS, "11.0.0")
    path, _ = external.write_request(tmp_path, body)
    assert external.write_request(tmp_path, body) == (path, False)
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    other = external.request_body({**FIELDS, "prs": [2441]}, "11.0.0")
    with pytest.raises(external.ExchangeError, match="上書きしない"):
        external.write_request(tmp_path, other)
    assert json.loads(path.read_text(encoding="utf-8")) == body
    assert [p.name for p in path.parent.iterdir()] == [path.name]


@pytest.mark.parametrize(
    "fields",
    [
        {k: v for k, v in FIELDS.items() if k != "lane"},
        {**FIELDS, "extra": 1},
    ],
)
def test_a_request_with_other_fields_is_refused(fields):
    with pytest.raises(external.ExchangeError):
        external.request_body(fields, "11.0.0")


def test_a_request_without_a_version_is_refused():
    with pytest.raises(external.ExchangeError):
        external.request_body(FIELDS, "")


@pytest.mark.parametrize("ident", ["../x", "a/b", ""])
def test_an_id_that_is_not_a_file_name_is_refused(tmp_path, ident):
    with pytest.raises(external.ExchangeError):
        external.write_request(tmp_path, {**FIELDS, "id": ident})


def test_an_answer_is_none_until_written_and_must_name_its_result(tmp_path):
    ident = FIELDS["id"]
    assert external.read_answer(tmp_path, ident) is None
    (tmp_path / "answers").mkdir()
    (tmp_path / "answers" / f"{ident}.json").write_text(json.dumps({"result": "released", "version": "10.28.0"}), encoding="utf-8")
    assert external.read_answer(tmp_path, ident)["version"] == "10.28.0"
    (tmp_path / "answers" / f"{ident}.json").write_text(json.dumps({"result": "failed"}), encoding="utf-8")
    with pytest.raises(external.ExchangeError):
        external.read_answer(tmp_path, ident)
    (tmp_path / "answers" / f"{ident}.json").write_text("{", encoding="utf-8")
    with pytest.raises(external.ExchangeError):
        external.read_answer(tmp_path, ident)


@pytest.mark.parametrize("version", ["main\nabc1234", " ", None])
def test_a_released_answer_with_a_version_that_is_not_one_line_is_refused_with_the_file_name(tmp_path, version):
    # ndf lanes release と同じ規則で断り、どのファイルの何を直すかを示す（#4513）
    ident = FIELDS["id"]
    (tmp_path / "answers").mkdir()
    (tmp_path / "answers" / f"{ident}.json").write_text(json.dumps({"result": "released", "version": version}), encoding="utf-8")
    with pytest.raises(external.ExchangeError, match=rf"{ident}\.json の version"):
        external.read_answer(tmp_path, ident)


@pytest.mark.parametrize("body", [{"result": "released", "version": "main abc1234"}, {"result": "rejected"}])
def test_a_one_line_distribution_id_and_a_rejection_are_taken(tmp_path, body):
    ident = FIELDS["id"]
    (tmp_path / "answers").mkdir()
    (tmp_path / "answers" / f"{ident}.json").write_text(json.dumps(body), encoding="utf-8")
    assert external.read_answer(tmp_path, ident) == body


# --- 計画の記録の保存先 ----------------------------------------------------------------------------


def test_the_detached_run_writes_its_output_under_the_plan_record_dir(tmp_path, monkeypatch):
    """linked worktree から起動しても、記録はメインディレクトリに書き、その worktree を片付けた後も読める（#4243-9）。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    main, linked = tmp_path / "main", tmp_path / "linked"
    main.mkdir()
    git_sandbox.sh(main, "init", "-q", "-b", "main")
    git_sandbox.sh(main, "commit", "-q", "--allow-empty", "-m", "init")
    git_sandbox.sh(main, "worktree", "add", "-q", "-b", "side", str(linked))
    seen = {}

    class _Proc:
        pid = 4242

    real = run.subprocess.Popen

    def popen(argv, **kw):
        if not hasattr(kw.get("stdout"), "name"):
            return real(argv, **kw)
        seen["argv"], seen["log"] = argv, kw["stdout"].name
        return _Proc()

    monkeypatch.setattr(run.subprocess, "Popen", popen)
    assert run.detach("p6", linked) == 4242
    where = main.resolve() / ".ndf" / "parallel" / "p6"
    assert seen["argv"][-3:] == ["lanes", "run", "p6"]
    assert seen["log"] == str(where / run.RUN_LOG)
    assert run.record_dir(linked, "p6") == where
    git_sandbox.sh(main, "worktree", "remove", "--force", str(linked))
    assert run.record_dir(main, "p6") == where and (where / run.RUN_LOG).is_file()


def test_a_recovery_line_is_a_warning_when_the_record_dir_cannot_be_found(tmp_path, monkeypatch, capsys):
    """起動し直しの行は、保存先を求められなければ（作業ディレクトリが消えたなど）警告にして続ける。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    spec = {"cwd": str(tmp_path / "gone"), "plan": "p6"}
    run._log_recovery(spec, "a", "w", "r1", "s1", "理由")
    assert run.RUN_LOG in capsys.readouterr().err
