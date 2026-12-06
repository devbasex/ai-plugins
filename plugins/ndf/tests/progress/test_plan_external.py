"""外のオーガナイザーとのファイルのやり取り（file-organizer）と、計画の記録の保存先（parallel）（#3097・#2439）。"""

from __future__ import annotations

import json

import git_sandbox
import pytest

from ndf.contracts import facts
from ndf.progress.plan import external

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


SECRET_LINK = "https://user:token@github.com/o/r/pull/900"


@pytest.mark.parametrize("bundle", [SECRET_LINK, "0900", 0, True, 1.5])
def test_a_released_bundle_that_is_not_a_positive_pr_number_is_refused_without_its_value(tmp_path, bundle):
    # まとめの PR をリンクで返しても、未処理の例外でなく直せる回答の誤りとして断る（PR 5212 の r9-7）。
    # 誤りの文は回答の値を写さない（認証情報を含むリンクが標準出力へ出ない。r10-1）
    ident = FIELDS["id"]
    (tmp_path / "answers").mkdir()
    body = {"result": "released", "version": "10.28.0", "bundle": bundle}
    (tmp_path / "answers" / f"{ident}.json").write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(external.ExchangeError, match=rf"{ident}\.json の bundle") as got:
        external.read_answer(tmp_path, ident)
    assert "token" not in str(got.value) and (not isinstance(bundle, str) or bundle not in str(got.value))


@pytest.mark.parametrize("bundle", [900, "900", None])
def test_a_released_bundle_takes_the_number_or_its_decimal_text(tmp_path, bundle):
    # 文脈の release_bundle と同じ 10 進の文字列も受ける（Factory が文脈の値を引き継ぐ。r10-5）
    ident = FIELDS["id"]
    (tmp_path / "answers").mkdir()
    body = {"result": "released", "version": "10.28.0", "bundle": bundle}
    (tmp_path / "answers" / f"{ident}.json").write_text(json.dumps(body), encoding="utf-8")
    assert external.read_answer(tmp_path, ident)["bundle"] == bundle


def test_a_rejection_is_taken_whatever_bundle_it_carries(tmp_path):
    # 却下は出力を文脈へ写さないので、表示用に添えた PR のリンクがあっても却下を受ける（r10-4）
    ident = FIELDS["id"]
    (tmp_path / "answers").mkdir()
    (tmp_path / "answers" / f"{ident}.json").write_text(json.dumps({"result": "rejected", "bundle": SECRET_LINK}), encoding="utf-8")
    assert external.read_answer(tmp_path, ident)["result"] == "rejected"


@pytest.mark.parametrize("body", [{"result": "released", "version": "main abc1234"}, {"result": "rejected"}])
def test_a_one_line_distribution_id_and_a_rejection_are_taken(tmp_path, body):
    ident = FIELDS["id"]
    (tmp_path / "answers").mkdir()
    (tmp_path / "answers" / f"{ident}.json").write_text(json.dumps(body), encoding="utf-8")
    assert external.read_answer(tmp_path, ident) == body


def test_the_detached_keeper_writes_its_output_under_the_plan_record_dir(tmp_path, monkeypatch):
    """linked worktree から起動しても、記録はメインディレクトリに書き、その worktree を片付けた後も読める（#4243-9）。"""
    from ndf.progress.plan import keep, run

    git_sandbox.isolate_git(tmp_path, monkeypatch)
    main, linked = tmp_path / "main", tmp_path / "linked"
    main.mkdir()
    git_sandbox.sh(main, "init", "-q", "-b", "main")
    git_sandbox.sh(main, "commit", "-q", "--allow-empty", "-m", "init")
    git_sandbox.sh(main, "worktree", "add", "-q", "-b", "side", str(linked))
    seen = {}

    class _Proc:
        pid = 4242

    real = keep.subprocess.Popen

    def popen(argv, **kw):
        if not hasattr(kw.get("stdout"), "name"):
            return real(argv, **kw)
        seen["argv"], seen["log"] = argv, kw["stdout"].name
        return _Proc()

    monkeypatch.setattr(keep.subprocess, "Popen", popen)
    assert keep.detach("p6", linked, {}) == 4242
    where = main.resolve() / ".ndf" / "parallel" / "p6"
    assert seen["argv"][-3:] == ["lanes", "keep", "p6"]
    assert seen["log"] == str(where / run.RUN_LOG)
    assert run.record_dir(linked, "p6") == where
    git_sandbox.sh(main, "worktree", "remove", "--force", str(linked))
    assert run.record_dir(main, "p6") == where and (where / run.RUN_LOG).is_file()


def test_a_recovery_line_is_a_warning_when_the_record_dir_cannot_be_found(tmp_path, monkeypatch, capsys):
    """起動し直しの行は、保存先を求められなければ（作業ディレクトリが消えたなど）警告にして続ける。"""
    from ndf.progress.plan import run

    git_sandbox.isolate_git(tmp_path, monkeypatch)
    spec = {"cwd": str(tmp_path / "gone"), "plan": "p6"}
    run._log_recovery(spec, "a", "w", "r1", "s1", "理由")
    assert run.RUN_LOG in capsys.readouterr().err


# --- 知らせとレーンの今の値（#4304 の受け入れ条件 7） -----------------------------------------------------------------

NOTICE = {
    "kind": "touches_overlap",
    "lane": "loop-a",
    "with": ["loop-b"],
    "files": ["src/x.py"],
    "detail": "重なった",
    "at": "2026-11-30T01:00:00Z",
}
LANE = {"lane": "loop-a", "sprint_state": "s1", "touches": ["src/x.py"], "after_proposed": [], "at": "2026-11-30T01:00:00Z"}


def test_a_notice_is_written_under_notices_with_an_id_from_its_content(tmp_path):
    body = external.notice_body(NOTICE, "11.0.0")
    path, created = external.write_notice(tmp_path, body)
    assert created and path.parent == tmp_path / "notices"
    assert external.exchange_file(path.relative_to(tmp_path).as_posix()) == "organizer-notice"
    assert json.loads(path.read_text(encoding="utf-8")) == body
    assert set(body) == set(facts.value("ndf-files", "organizer-notice", "fields"))
    assert external.notice_body({**NOTICE, "at": "2026-11-30T02:00:00Z"}, "11.0.0")["id"] == body["id"]


def test_a_notice_with_the_same_id_is_not_overwritten(tmp_path):
    body = external.notice_body(NOTICE, "11.0.0")
    path, _ = external.write_notice(tmp_path, body)
    again = external.write_notice(tmp_path, {**body, "detail": "別の文"})
    assert again == (path, False)
    assert json.loads(path.read_text(encoding="utf-8"))["detail"] == "重なった"


def test_two_stalls_of_one_lane_are_two_notices(tmp_path):
    stall = {"kind": "lane_stalled", "lane": "loop-a", "with": [], "files": [], "detail": "止まった"}
    first = external.notice_body({**stall, "at": "2026-11-30T01:00:00Z"}, "11.0.0")
    second = external.notice_body({**stall, "at": "2026-11-30T03:00:00Z"}, "11.0.0")
    assert first["id"] != second["id"]
    assert external.write_notice(tmp_path, first)[1] and external.write_notice(tmp_path, second)[1]
    assert len(list((tmp_path / "notices").iterdir())) == 2


@pytest.mark.parametrize("build", [external.notice_body, external.lane_body])
def test_notice_and_lane_bodies_refuse_fields_that_differ_from_the_table(build):
    base = NOTICE if build is external.notice_body else LANE
    with pytest.raises(external.ExchangeError):
        build({**base, "extra": 1}, "11.0.0")
    with pytest.raises(external.ExchangeError):
        build({k: v for k, v in base.items() if k != "lane"}, "11.0.0")


def test_a_lane_value_is_replaced_and_an_emptied_touch_is_an_empty_list(tmp_path):
    path = external.write_lane(tmp_path, external.lane_body(LANE, "11.0.0"))
    assert path == tmp_path / "lanes" / "loop-a.json"
    assert external.exchange_file(path.relative_to(tmp_path).as_posix()) == "organizer-lane"
    external.write_lane(tmp_path, external.lane_body({**LANE, "touches": []}, "11.0.0"))
    assert json.loads(path.read_text(encoding="utf-8"))["touches"] == []
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_read_lanes_skips_the_own_file_and_unreadable_files(tmp_path):
    external.write_lane(tmp_path, external.lane_body(LANE, "11.0.0"))
    external.write_lane(tmp_path, external.lane_body({**LANE, "lane": "loop-b"}, "11.0.0"))
    (tmp_path / "lanes" / "broken.json").write_text("{", encoding="utf-8")
    assert list(external.read_other_lanes(tmp_path, "loop-a")) == ["loop-b"]


def test_overlaps_returns_the_lanes_and_files_that_collide():
    own = {"touches": ["src/x.py", "docs/a.md"]}
    others = {"loop-b": {"touches": ["src/x.py"]}, "loop-c": {"touches": []}, "loop-d": {"touches": ["other/y.py"]}}
    assert external.lane_overlaps(own, others) == [("loop-b", ["src/x.py"])]


# --- スプリントの PR の作成・マージの時点（lane_notice.publish） -----------------------------------------------------------


class _FakeGit:
    def __init__(self, files):
        self.files = files

    def changed_files(self, base, head):
        return list(self.files)


def _publish(root, name, step_kind, files, stage_id="pull-request", step_id=None, merge="merged", status="ok"):
    from types import SimpleNamespace

    from ndf.progress import lane
    from ndf.progress.gate import lane_notice

    reader = lane.GitReader(lambda: lane.BaseRef("origin", "main", "origin/main"), lambda: _FakeGit(files))
    env = {"NDF_ORGANIZER_DIR": str(root), "NDF_ORGANIZER_LANE": name, "NDF_VERSION": "11.0.0"}
    step = SimpleNamespace(id=step_id or ("pr-merge" if step_kind == "merge" else "pr"), kind=step_kind)
    report = {"status": status, "metrics": {} if merge is None else {"merge": merge}}
    return lane_notice.write_lane_values(
        reader, env, SimpleNamespace(machine_id=f"state-{name}"), SimpleNamespace(id=stage_id), step, report
    )


def _lane_file(root, name):
    return json.loads((root / "lanes" / f"{name}.json").read_text(encoding="utf-8"))


def test_creating_the_sprint_pr_writes_the_lane_value_and_merging_empties_it(tmp_path):
    assert _publish(tmp_path, "loop-a", "work", ["src/x.py", "docs/a.md"]) == []
    held = _lane_file(tmp_path, "loop-a")
    assert held["touches"] == ["docs/a.md", "src/x.py"] and held["sprint_state"] == "state-loop-a" and held["ndf_version"] == "11.0.0"
    assert set(held) == set(facts.value("ndf-files", "organizer-lane", "fields"))
    assert _publish(tmp_path, "loop-a", "merge", ["ignored"]) == []
    assert _lane_file(tmp_path, "loop-a")["touches"] == []


@pytest.mark.parametrize("merge", ["deferred", None])
def test_a_merge_step_that_did_not_merge_keeps_the_touches(tmp_path, merge):
    """マージを先送りした（PR が開いたままの）結果では、触る場所を空にしない（#4304 の決定 12）。"""
    _publish(tmp_path, "loop-a", "work", ["src/x.py"])
    assert _publish(tmp_path, "loop-a", "merge", [], merge=merge) == []
    assert _lane_file(tmp_path, "loop-a")["touches"] == ["src/x.py"]


@pytest.mark.parametrize("merge", ["merged", "already"])
def test_the_release_merge_of_the_deploy_stage_empties_the_touches(tmp_path, merge):
    """先送りしたマージは、デプロイのステップ `release`（中の `release-merge`）がマージした時点で空にする。"""
    _publish(tmp_path, "loop-a", "work", ["src/x.py"])
    _publish(tmp_path, "loop-a", "merge", [], merge="deferred")
    assert _publish(tmp_path, "loop-a", "release", [], stage_id="deploy", step_id="release", merge=merge) == []
    assert _lane_file(tmp_path, "loop-a")["touches"] == []


def test_a_later_lane_that_overlaps_writes_a_notice_and_proposes_to_wait(tmp_path):
    _publish(tmp_path, "loop-a", "work", ["src/x.py"])
    _publish(tmp_path, "loop-b", "work", ["src/x.py", "src/y.py"])
    notices = [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "notices").iterdir()]
    assert [(n["kind"], n["lane"], n["with"], n["files"]) for n in notices] == [("touches_overlap", "loop-b", ["loop-a"], ["src/x.py"])]
    assert set(notices[0]) == set(facts.value("ndf-files", "organizer-notice", "fields"))
    assert _lane_file(tmp_path, "loop-b")["after_proposed"] == ["loop-a"]
    assert _lane_file(tmp_path, "loop-a")["after_proposed"] == []


def test_publishing_again_does_not_duplicate_the_notice(tmp_path):
    _publish(tmp_path, "loop-a", "work", ["src/x.py"])
    _publish(tmp_path, "loop-b", "work", ["src/x.py"])
    _publish(tmp_path, "loop-b", "work", ["src/x.py"])
    assert len(list((tmp_path / "notices").iterdir())) == 1


def test_nothing_is_written_outside_the_pull_request_stage_or_without_a_destination(tmp_path):
    assert _publish(tmp_path, "loop-a", "work", ["src/x.py"], stage_id="design") == []
    assert _publish(tmp_path, "loop-a", "review", ["src/x.py"]) == []
    assert not (tmp_path / "lanes").exists()
    from types import SimpleNamespace

    from ndf.progress import lane
    from ndf.progress.gate import lane_notice

    reader = lane.GitReader(lambda: None, lambda: None)
    step = SimpleNamespace(id="pr", kind="work")
    stage = SimpleNamespace(id="pull-request")
    assert lane_notice.write_lane_values(reader, {}, SimpleNamespace(machine_id="m"), stage, step, {"status": "ok"}) == []


def test_a_failed_write_is_a_warning_not_an_error(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("x", encoding="utf-8")
    warnings = _publish(blocked, "loop-a", "work", ["src/x.py"])
    assert len(warnings) == 1 and "レーンの今の値を書けなかった" in warnings[0]
