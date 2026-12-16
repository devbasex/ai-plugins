"""`ndf issues handoff-check`: 外へ渡す文から、渡せないものと人が決めるものを見つける（#6298）。

値はどれも作り物である。
"""

from __future__ import annotations

import logging
from pathlib import Path

from ndf.domains.backlog import handoff

NAMES = "# 内輪の名前\nacme-secret-repo\nProject Falcon\n\n"
TEXT = "\n".join(
    [
        "acme-secret-repo で試した結果を共有します。",
        "手順は https://example.invalid/docs にあり、/home/dev/work/notes.md に書いた。",
        "トークンは ghp_" + "a" * 20 + " だった。",
        "費用は 12,000 円で、成功は 85% だった。",
        "連絡は taro@example.invalid へ。田中さんが確認した。",
        "Falcon だけでは当たらないが PROJECT FALCON は当たる。",
    ]
)


def _write(tmp_path: Path, name: str, text: str) -> str:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def _kinds(items: list[dict], handling: str) -> set[str]:
    return {i["kind"] for i in items if i["handling"] == handling}


def test_blocked_and_human_kinds_are_separated(tmp_path, run_issues):
    got = run_issues("handoff-check", "--file", _write(tmp_path, "text.md", TEXT), "--names", _write(tmp_path, "names.txt", NAMES))
    assert got["status"] == "stopped" and got["cause"]["kind"] == "precondition"
    assert _kinds(got["items"], "cannot_pass") == {"internal_name", "url", "local_path", "secret"}
    assert _kinds(got["items"], "human_decides") == {"amount", "percentage", "email", "honorific_name"}
    names = [i for i in got["items"] if i["kind"] == "internal_name"]
    assert [(i["line"], i["column"], i["length"]) for i in names] == [(1, 1, 16), (6, 19, 14)]
    assert (got["metrics"]["blocked"], got["metrics"]["human"], got["metrics"]["names"]) == (5, 4, 2)


def test_only_human_kinds_pass_with_the_list(tmp_path, run_issues):
    got = run_issues("handoff-check", "--file", _write(tmp_path, "text.md", "予算は $300 で、山田様に 3割 を頼む。"))
    assert got["status"] == "ok"
    assert [i["kind"] for i in got["items"]] == ["amount", "honorific_name", "percentage"]


def test_overlapping_hits_keep_the_blocked_kind():
    # URL の中の名前とパスは URL として、メールアドレスの中の名前は名前としてだけ数える
    text = "https://example.invalid/acme-secret-repo/a/b と dev@acme-secret-repo.invalid"
    got = handoff.find(text, ["acme-secret-repo"])
    assert [(i["kind"], i["handling"]) for i in got] == [("url", "cannot_pass"), ("internal_name", "cannot_pass")]


def test_undetectable_kinds_are_written_in_the_result(tmp_path, run_issues):
    got = run_issues("handoff-check", "--file", _write(tmp_path, "text.md", "問題は無い。"))
    assert got["status"] == "ok" and got["items"] == []
    assert "identifying_phrase" in {u["kind"] for u in got["metrics"]["undetectable"]}


def test_text_and_names_are_not_written_out(tmp_path, run_issues, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    got = run_issues("handoff-check", "--file", _write(tmp_path, "text.md", TEXT), "--names", _write(tmp_path, "names.txt", NAMES))
    shown = repr(got) + caplog.text + capsys.readouterr().err
    for value in ("acme-secret-repo", "Falcon", "example.invalid", "notes.md", "ghp_", "12,000", "taro", "田中"):
        assert value.lower() not in shown.lower(), value


def test_unreadable_file_stops_without_its_content(tmp_path, run_issues):
    path = tmp_path / "text.md"
    path.write_bytes(b"acme-secret-repo \xff")
    got = run_issues("handoff-check", "--file", str(path))
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid"
    assert "acme" not in repr(got)
