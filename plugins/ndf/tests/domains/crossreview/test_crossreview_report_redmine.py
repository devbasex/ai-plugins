"""cross-review の記録の公開が、起票先 Redmine へ起票する経路（#5418 の Task 10）。偽の Redmine と偽の GitHub を使う。"""

from __future__ import annotations

from pathlib import Path

import fake_redmine
from tickets_world import KEY, project

from ndf.adapters import redmine
from ndf.domains.crossreview import cli_report, store
from ndf.domains.tickets import context_of, read

from ._repos import Repos
from .test_crossreview_report import _filing, _left_state, _report_of


def test_issue_5418_8_report_files_to_redmine_once_and_writes_only_the_reference(
    repos: Repos, tmp_path: Path, capsys, monkeypatch, hub
) -> None:
    github = _filing(monkeypatch, hub, repos, "redmine")
    monkeypatch.setattr(redmine, "_held", KEY)
    read.reset_cache()
    project(repos.main)
    fake = fake_redmine.FakeRedmine()
    ctx = context_of(
        repos.main,
        cwd=repos.main,
        env={"REDMINE_URL": "https://redmine.example.test", "HOME": str(tmp_path)},
        state=tmp_path / "t" / "o" / "r",
        transport=fake,
    )
    monkeypatch.setattr(cli_report.tickets, "context_of", lambda main: ctx)
    state_dir = tmp_path / "st"
    path = state_dir / store.STATE_NAME.format(pr=7)
    store.write_object(path, _left_state())
    for _ in range(2):
        _report_of(state_dir, capsys)
    made = [n for n in fake.issues if n > 100]
    assert made == [101] and github.issues == []
    assert store.read_object(path)["findings"][0]["issue"] == "redmine#101"
    assert "redmine#101" in hub.comments[-1][2] and "https://redmine" not in hub.comments[-1][2]


def test_issue_5418_8_report_does_not_publish_the_values_of_a_broken_redmine_setting(
    repos: Repos, tmp_path: Path, capsys, monkeypatch, hub, caplog
) -> None:
    _filing(monkeypatch, hub, repos, "redmine")
    project(repos.main)
    monkeypatch.setenv("REDMINE_URL", "http://user:pass@redmine.internal.test")
    state_dir = tmp_path / "st"
    path = state_dir / store.STATE_NAME.format(pr=7)
    store.write_object(path, _left_state())
    _report_of(state_dir, capsys)
    comment = hub.comments[-1][2]
    assert cli_report.REDMINE_UNREADABLE in comment
    for written in (comment, path.read_text(encoding="utf-8")):
        assert "redmine.internal" not in written and "user:pass" not in written
    # 詳しい理由は手元のログにだけ出す
    assert "REDMINE_URL" in caplog.text
