"""重なってもマージで解くファイルの一覧（`workflow.merge_files`）を設定から読み、計画の記録へ同期する（#5298 の受け入れ条件 1・9・10）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf import contracts
from ndf.adapters.git import GitError
from ndf.progress import lane, store
from ndf.progress import plan
from ndf.progress.lane.merge_files import MergeFiles, build_merge_files
from ndf.progress.plan import cli as plan_cli
from ndf.progress.plan import merge_sync
from ndf.progress.plan.merge_sync import MergeFilesRead, MergeSource, read_merge_files, sync_merge_files
from plan_cli_calls import run_cli as _cli
from plan_cli_calls import write_plan_file as _plan_file
from plan_decls import REPO, doc
from plan_decls import decl as _decl

# 受け入れ条件 10: このリポジトリの設定の一覧。期待値は検査用のデータに置く（テストの本文が文書のパスを名指すと、
# 文書だけの変更でもこのテストが文書向けの CI で走る）
THE_SIX = tuple(json.loads((Path(__file__).with_name("merge_files_this_repo.json")).read_text(encoding="utf-8")))
# 一覧の 6 件のうち、1 つのファイルを指す行と、ディレクトリの下を指す行（`<dir>/*`）
ONE_FILE, UNDER_DIR = THE_SIX[2], THE_SIX[3]
REPO_ROOT = Path(__file__).resolve().parents[4]


def _doc():
    return doc(_decl("a", [[1]], touches=("src/a",)), _decl("b", [[2]], touches=("src/b",)), rules=["develop へ出す"])


def _project(root: Path, workflow) -> Path:
    path = root / ".ndf" / "project.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "workflow": workflow}), encoding="utf-8")
    return path


def _view(st, pid):
    with store.transaction(st) as conn:
        return lane.read_plan(conn, pid)[0]


def _kinds(st, pid):
    with store.transaction(st) as conn:
        return [e.draft.kind for e in store.read_events(conn, pid)]


def _plan(st, start=True, merge=None):
    with store.transaction(st) as conn:
        return plan.check_created(conn, plan.make_plan(conn, REPO, _doc(), start), merge)


def _read(files=(), invalid=None, path=None, stamp=None):
    return MergeFilesRead(tuple(files), invalid, path, stamp)


def _sync(st, pid, read, actor="organizer"):
    source = MergeSource(read)
    with store.transaction(st) as conn:
        lane.lock_plan(conn, pid)
        sync_merge_files(conn, pid, source, actor)
    return source


# --- 一覧の型 ---------------------------------------------------------------------------------------


def test_the_six_paths_of_this_repository_match_only_their_own_files():
    got = build_merge_files(THE_SIX)
    assert got.matches(UNDER_DIR.replace("*", "a.json")) and got.matches(ONE_FILE)
    assert got.matches(THE_SIX[5])
    # 先頭に / の無い複数の階層のパターンは、根からの位置に固定される
    assert not got.matches(f"x/{ONE_FILE}") and not got.matches("src/a")


def test_an_empty_list_matches_nothing_and_has_no_negation():
    got = build_merge_files(())
    assert got == MergeFiles((), None, False) and not got.matches("src/a")


def test_a_negated_pattern_is_remembered_and_excludes_its_file():
    got = build_merge_files(["docs", "!docs/private.md"])
    assert got.negated and got.matches("docs/a.md") and not got.matches("docs/private.md")


def test_a_pattern_that_cannot_be_built_raises_value_error():
    with pytest.raises(ValueError):
        build_merge_files(["!"])


def test_the_six_paths_pass_the_settings_schema_of_this_repository():
    # 受け入れ条件 1。この設定へ一覧を書く受け入れ条件 10 は、導入済みの NDF が新しいキーを読めるようになるリリースの後に行う
    project = json.loads((REPO_ROOT / ".ndf" / "project.json").read_text(encoding="utf-8"))
    project["workflow"] = {**project["workflow"], "merge_files": list(THE_SIX)}
    assert contracts.schema_errors(project, "schemas/ndf-settings/project.schema.json") == []


# --- 設定を読む --------------------------------------------------------------------------------------


@pytest.mark.parametrize("workflow", [None, {}, {"stages": {}}], ids=["no-file", "no-workflow-key", "no-merge-files-key"])
def test_an_absent_list_reads_as_empty_without_a_diagnosis(repo, workflow):
    if workflow is not None:
        _project(repo, workflow)
    got = read_merge_files(repo)
    assert (got.files, got.invalid) == ((), None)


def test_a_written_list_is_read_in_order_with_the_file_it_came_from(repo):
    path = _project(repo, {"merge_files": list(THE_SIX)})
    got = read_merge_files(repo)
    assert (got.files, got.invalid, got.path) == (THE_SIX, None, path) and got.stamp is not None


def test_the_list_is_read_from_the_main_worktree_of_a_linked_worktree(repo, tmp_path):
    import subprocess

    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--allow-empty", "-qm", "i"],
        check=True,
    )
    linked = tmp_path / "linked"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", str(linked)], check=True)
    _project(repo, {"merge_files": ["a.md"]})
    _project(linked, {"merge_files": ["b.md"]})
    assert read_merge_files(linked).files == ("a.md",)


# 設定の値の検査は、主の作業ディレクトリを求めず（git を起動せず）設定ファイルを直接読む `load_setting` で確かめる。
# 主の作業ディレクトリから読むことは、上の linked worktree のテストが確かめる


BROKEN_JSON = object()


def _loaded(tmp_path, value):
    """`workflow.merge_files` が `value` の設定ファイルを読む（`BROKEN_JSON` なら JSON として読めない本文）。"""
    path = tmp_path / "project.json"
    path.write_text("{" if value is BROKEN_JSON else json.dumps({"workflow": {"merge_files": value}}), encoding="utf-8")
    return merge_sync.load_setting(path)


@pytest.mark.parametrize(
    ("body", "word"),
    [
        (BROKEN_JSON, "JSON"),
        (None, "merge_files"),
        ("docs/a.md", "merge_files"),
        (["a.md", 1], "merge_files"),
        ([""], "merge_files"),
        (["a.md", "!"], "merge_files[1]"),
        (["a.md", "[z-a].md"], "merge_files[1]"),
    ],
    ids=["broken-json", "null", "string", "number", "empty-string", "bad-pattern", "reversed-range"],
)
def test_an_invalid_setting_reads_as_an_empty_list_with_a_diagnosis_and_never_raises(tmp_path, body, word):
    got = _loaded(tmp_path, body)
    assert got.files == () and got.invalid is not None and word in got.invalid


def test_the_diagnosis_names_the_place_but_not_the_value(tmp_path):
    # 診断は計画の記録（共有の DB）にも残るので、取り違えて貼った値を載せない
    got = _loaded(tmp_path, ["a.md", {"token": "ghp_leaked"}])
    assert got.invalid is not None and "1" in got.invalid and "ghp_leaked" not in got.invalid


@pytest.mark.parametrize(
    "line",
    [
        "ghp_" + "A" * 36,
        "Authorization: Bearer abcdefgh12345678",
        "password = hunter2-leaked",
        "api_key=leaked-value",
        "GITHUB_TOKEN=leaked-value",
        "https://leaked1234567890@example.com/repo",
        'curl -H "Authorization: Bearer abcdefgh12345678" https://example.com',
        "x-access-token:leaked-value",
        'curl -H "X-Access-Token: leaked-value" https://example.com',
        'curl -H "x-access-token:   leaked-value" https://example.com',
        "gh api --token=leaked-value repos/o/r",
        "https://example.com/p?token=leaked-value",
        "curl -u admin:leaked-value https://example.com",
        "curl -uadmin:leaked-value https://example.com",
        "curl --user=admin:leaked-value https://example.com",
        "curl --oauth2-bearer=leaked-value https://example.com",
        "curl --oauth2-bearer leaked-value https://example.com",
        "https://bucket.s3.amazonaws.com/k?X-Amz-Date=1&X-Amz-Signature=leaked-value",
        "https://example.com/callback#access_token=leaked-value",
        "https://example.com/cb#state=1&access_token=leaked-value",
        "X-Access-Token: @leaked-value",
        "curl -HX-Access-Token:leaked-value https://example.com",
        "curl -H 'X-Auth: Bearer leaked-value' https://example.com",
        'curl -u "my user:leaked-value" https://example.com',
        "curl -u ORG/user:leaked-value https://example.com",
        "curl -su admin:leaked-value https://example.com",
        "https://example.com/cb?code=leaked-value&state=xyz",
        "https://example.com/cb#access%5Ftoken=leaked-value",
        "curl --oauth2-bearer=-leaked-value https://example.com",
        "curl -sHX-Access-Token:leaked-value https://example.com",
        "curl -U user:leaked-value https://example.com",
        "curl --proxy-user user:leaked-value https://example.com",
        "curl -H 'X-Auth: Basic leaked' https://example.com",
        "https://example.com/cb?code=leaked-value",
        "> X-Auth: Bearer leaked-value",
        'curl --cookie "sid=leaked-value" https://example.com',
        "curl -H 'X-Custom: 'Bearer\\ leaked-value https://example.com",
        "https://example.com/?a=1;sig=leaked-value",
        "https://example.com/#/callback?code=leaked-value&state=abc",
        "-https://example.com/?sig=leaked-value",
    ],
    ids=[
        "token-shape",
        "auth-header",
        "password-assignment",
        "api-key-assignment",
        "env-assignment",
        "url-userinfo",
        "header-in-command",
        "x-access-token",
        "x-access-token-header-in-command",
        "x-access-token-with-spaces",
        "option-in-command",
        "url-query",
        "curl-user-option",
        "curl-user-option-glued",
        "curl-user-option-equals",
        "curl-oauth2-bearer-equals",
        "curl-oauth2-bearer",
        "signed-url",
        "url-fragment",
        "url-fragment-after-other-key",
        "x-access-token-starting-with-at",
        "x-access-token-glued-to-short-option",
        "bearer-in-custom-header",
        "curl-user-quoted-with-space",
        "curl-user-with-slash",
        "curl-user-in-combined-short-options",
        "oauth-callback-code",
        "percent-encoded-fragment-key",
        "oauth2-bearer-starting-with-dash",
        "header-in-combined-short-options",
        "proxy-user-short",
        "proxy-user-long",
        "short-basic-credential",
        "oauth-code-without-state",
        "curl-verbose-header",
        "cookie",
        "concatenated-header",
        "semicolon-signature",
        "fragment-query-code",
        "diff-removed-line",
    ],
)
def test_a_line_holding_a_credential_is_neither_kept_nor_shown(tmp_path, line):
    # gitignore の書式として正しくても、一覧に入れず（記録へ保存せず）、診断には位置だけを書く
    got = _loaded(tmp_path, ["a.md", line])
    assert got.files == () and got.invalid is not None and "[1]" in got.invalid and line not in got.invalid
    assert "leaked" not in got.invalid and "abcdefgh" not in got.invalid


def test_comment_lines_are_not_kept(tmp_path):
    # パスの判定に使わないコメント行は記録へ保存しない（検出の形に当たらない値を貼っても残らない）
    got = _loaded(tmp_path, ["# 貼り間違えた値 abcdefgh12345678", "docs/a.md"])
    assert (got.files, got.invalid) == (("docs/a.md",), None)


def test_a_root_file_that_looks_like_an_assignment_is_refused_with_a_hint(tmp_path):
    # ルートの `token=expired.json` は代入と区別できないので断り、先頭に / を付ける書き方を値を出さずに案内する
    got = _loaded(tmp_path, ["docs/a.md", "token=expired.json"])
    assert got.files == () and got.invalid is not None and "[1]" in got.invalid and "/<ファイル名>" in got.invalid
    assert "expired" not in got.invalid


def test_a_root_file_with_a_colon_is_refused_with_the_hint_that_actually_works(tmp_path):
    # 案内どおり先頭に / を付けた `/authorization:example.json` は通る（上のパスの名前のテスト）
    got = _loaded(tmp_path, ["authorization:example.json"])
    assert got.files == () and got.invalid is not None and "[0] がルートのファイルを指すなら" in got.invalid


def test_no_slash_hint_when_a_slash_would_not_help(tmp_path):
    # トークンの形は / を付けても断るので、案内を出さない
    got = _loaded(tmp_path, ["ghp_" + "A" * 36])
    assert got.files == () and got.invalid is not None and "/<ファイル名>" not in got.invalid


def test_a_root_file_written_with_a_leading_slash_is_kept(tmp_path):
    got = _loaded(tmp_path, ["/token=expired.json", "docs/a.md"])
    assert (got.files, got.invalid) == (("/token=expired.json", "docs/a.md"), None)
    assert build_merge_files(got.files).matches("token=expired.json")


@pytest.mark.parametrize(
    "name",
    [
        "fixtures/token=expired.json",
        "fixtures/authorization=example.json",
        "fixtures/http-authorization=example.json",
        "fixtures/*authorization=example.json",
        "/authorization:example.json",
        "docs/Bearer authentication.md",
        "docs/Bearer tokens explained.md",
        "src/-utils/a:b",
    ],
)
def test_an_assignment_like_name_inside_a_path_is_not_a_secret(tmp_path, name):
    # 資格情報の名前はファイル名の一部にも現れるので、パスとして書いた語の `=`・`:` は代入やヘッダーとみなさない
    got = _loaded(tmp_path, [name, "docs/a.md"])
    assert (got.files, got.invalid) == ((name, "docs/a.md"), None)


def test_a_directory_without_a_main_worktree_reads_as_empty_with_a_diagnosis(tmp_path, monkeypatch):
    def broken(_cwd):
        raise GitError("求められない")

    monkeypatch.setattr(merge_sync, "main_worktree_of", broken)
    got = read_merge_files(tmp_path)
    assert got.files == () and got.invalid is not None and "求められない" in got.invalid and got.path is None


# --- 計画の記録へ同期する ----------------------------------------------------------------------------


def test_sync_writes_the_list_once_and_not_again_while_it_is_the_same(opened):
    pid = _plan(opened)
    assert _view(opened, pid).merge_files == MergeFiles((), None, False)
    _sync(opened, pid, _read(THE_SIX))
    _sync(opened, pid, _read(THE_SIX), actor="workflow")
    view = _view(opened, pid)
    assert _kinds(opened, pid).count(lane.MERGE_FILES_SET) == 1
    assert view.merge_files.lines == THE_SIX and view.merge_files.matches(ONE_FILE)
    assert view.merge_files_invalid is None and view.merge_files_seq > 0


def test_sync_records_a_diagnosis_even_when_the_list_stays_empty_and_clears_it_when_fixed(opened):
    pid = _plan(opened)
    _sync(opened, pid, _read((), "JSON として読めない"))
    assert _view(opened, pid).merge_files_invalid == "JSON として読めない"
    _sync(opened, pid, _read((), "JSON として読めない"))
    _sync(opened, pid, _read(()))
    assert _view(opened, pid).merge_files_invalid is None
    assert _kinds(opened, pid).count(lane.MERGE_FILES_SET) == 2


def test_a_list_read_before_the_file_changed_is_read_again_under_the_lock(repo, opened):
    # 設定を読んだ後に別の操作が新しい一覧を同期したとき、古い読み取り結果で記録を巻き戻さない
    pid = _plan(opened)
    path = _project(repo, {"merge_files": ["old.md"]})
    stale = read_merge_files(repo)
    _project(repo, {"merge_files": ["new-first.md", "new-second.md"]})
    source = _sync(opened, pid, stale)
    assert _view(opened, pid).merge_files.lines == ("new-first.md", "new-second.md")
    assert source.read.files == ("new-first.md", "new-second.md") and source.read.path == path


def test_an_unchanged_file_is_not_read_again_under_the_lock(repo, opened, monkeypatch):
    pid = _plan(opened)
    _project(repo, {"merge_files": ["a.md"]})
    fresh = read_merge_files(repo)
    monkeypatch.setattr(merge_sync, "load_setting", lambda _path: pytest.fail("変わっていないファイルを読み直した"))
    source = _sync(opened, pid, fresh)
    assert _view(opened, pid).merge_files.lines == ("a.md",) and source.read is fresh


# --- 書き込みの経路が同期する -------------------------------------------------------------------------


def test_create_plan_syncs_the_list_before_it_returns(opened):
    pid = _plan(opened, merge=MergeSource(_read(THE_SIX)))
    assert _view(opened, pid).merge_files.lines == THE_SIX


def test_the_command_syncs_after_the_lock_and_before_the_change_reads_the_plan(opened):
    pid = _plan(opened)
    with store.transaction(opened) as conn:
        plan.change_lanes(conn, pid, [("a", {"touches": ["src/a2"]})], "触る場所", how=plan.Changing(merge=MergeSource(_read(THE_SIX))))
    kinds = _kinds(opened, pid)
    assert kinds.index(lane.MERGE_FILES_SET) < kinds.index("lane_changed")
    assert _view(opened, pid).merge_files.lines == THE_SIX


def test_a_refused_change_leaves_no_synced_list(opened, refused):
    pid = _plan(opened)

    def refuse(conn):
        plan.change_lanes(conn, pid, [("a", {"after": ["nothing"]})], "断る", how=plan.Changing(merge=MergeSource(_read(THE_SIX))))

    assert "nothing" in refused(opened, refuse) and lane.MERGE_FILES_SET not in _kinds(opened, pid)


def test_a_lane_added_after_the_sync_sees_the_synced_list(opened):
    pid = _plan(opened)
    with store.transaction(opened) as conn:
        plan.add_lane_with(conn, pid, _decl("c", [[3]], touches=("src/c",)), plan.Adding(merge=MergeSource(_read(THE_SIX))))
    assert _view(opened, pid).merge_files.lines == THE_SIX


def test_start_plan_syncs_the_list_and_never_refuses_for_it(opened):
    pid = _plan(opened, start=False)
    with store.transaction(opened) as conn:
        plan.start_plan(conn, pid, merge=MergeSource(_read(THE_SIX)))
    view = _view(opened, pid)
    assert view.state == lane.RUNNING and view.merge_files.lines == THE_SIX


def test_a_list_that_matches_no_lane_place_breaks_neither_the_check_nor_the_start(opened):
    # 受け入れ条件 9: 一覧のパスがどのレーンの触る場所にも当たらなくても、計画の検査と起動は失敗しない
    pid = _plan(opened, merge=MergeSource(_read(["no/such/file.md", "no/such/dir/*"])))
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
        assert lane.plan_errors(view, rows) == []
        assert plan.start_plan(conn, pid, merge=MergeSource(_read(["no/such/file.md"]))) == lane.RUNNING


# --- コマンド -----------------------------------------------------------------------------------------


def _init(repo, capsys, tmp_path):
    code, out = _cli(capsys, "init", _plan_file(tmp_path / "plan.json", _doc()))
    assert code == 0, out
    return out["metrics"]["plan"]


def test_init_and_set_sync_the_list_of_the_main_worktree(repo, capsys, tmp_path):
    _project(repo, {"merge_files": list(THE_SIX)})
    name = _init(repo, capsys, tmp_path)
    code, out = _cli(capsys, "set", name, "a", "--touches", "src/a2", "--reason", "触る場所")
    assert code == 0 and "warnings" not in out
    code, out = _cli(capsys, "status", name)
    assert code == 0 and "merge_files_invalid" not in out["metrics"]


def test_set_reports_a_broken_list_as_a_warning_and_still_changes_the_lane(repo, capsys, tmp_path):
    name = _init(repo, capsys, tmp_path)
    _project(repo, {"merge_files": None})
    code, out = _cli(capsys, "set", name, "a", "--touches", "src/a2", "--reason", "触る場所")
    assert code == 0 and any("merge_files" in w for w in out["warnings"])
    # 診断は計画の記録に残り、status が読める。設定を直せば次の同期で消える
    _, status = _cli(capsys, "status", name)
    assert "merge_files" in status["metrics"]["merge_files_invalid"]
    _project(repo, {"merge_files": ["a.md"]})
    code, out = _cli(capsys, "set", name, "a", "--touches", "src/a3", "--reason", "触る場所")
    assert code == 0 and "warnings" not in out
    _, status = _cli(capsys, "status", name)
    assert "merge_files_invalid" not in status["metrics"]


def test_the_warning_reads_the_list_the_sync_used_not_the_one_read_before_it(repo, capsys, tmp_path, monkeypatch):
    # 前処理が読んだ後に設定が壊れ、同期がロックの下で読み直した値を警告が使う
    name = _init(repo, capsys, tmp_path)
    _project(repo, {"merge_files": ["a.md"]})
    reading = plan_cli._BEFORE["set"]

    def read_then_break(a, cwd):
        reading(a, cwd)
        _project(repo, {"merge_files": None})

    monkeypatch.setitem(plan_cli._BEFORE, "set", read_then_break)
    code, out = _cli(capsys, "set", name, "a", "--touches", "src/a2", "--reason", "触る場所")
    assert code == 0 and any("merge_files" in w for w in out["warnings"])
