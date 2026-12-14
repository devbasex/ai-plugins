"""リリースの手順のサブコマンド（登録・引数の解析）・設定 `release` の読み取り・名前の書式の現状。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from ndf import cli
from ndf.domains.release import cli_args, names_decide
from ndf.domains.release import cli as release_cli
from ndf.domains.release import ndf_settings as decl_mod

from ._fakes import FakeHub, init_repo, pull, strategy, write_json


def test_release_steps_is_registered_and_stops_with_cause(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.COMMANDS[release_cli.TOOL] == release_cli.__name__
    hub = FakeHub(pulls={7: pull(base="develop")})
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    code = release_cli.main(["approval-check", "--pr", "7", "--production", "main"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["status"] == "stopped" and out["cause"]["kind"] == "not_applicable" and code != 0


def test_approval_check_skips_sprint_pulls_on_trunk(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """trunk で本番宛てでも、head がリリースブランチの書式に合わない PR は証跡を読まず not_applicable で終える。"""
    hub = FakeHub(pulls={7: pull(ref="sprint/x")})
    # 判定はマージ先の設定で行う（#4795）
    hub.files = {"main": (json.dumps({"version": 1, "branch_strategy": strategy("plugin").section}), "c1")}
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(release_cli.land, "gauge", lambda *a, **k: pytest.fail("証跡を読んだ"))
    code = release_cli.main(["approval-check", "--pr", "7", "--production", "main"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["status"] == "stopped" and out["cause"]["kind"] == "not_applicable" and code != 0
    assert hub.requests == []


def _options(parser: argparse.ArgumentParser) -> dict[str, list[tuple]]:
    """サブコマンドごとの引数の (名前, 必須, 既定, 選択肢, 型, 種類)。"""
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return {
        name: [
            (a.option_strings[0], a.required, a.default, tuple(a.choices) if a.choices else None, a.type, type(a).__name__)
            for a in sp._actions
            if a.option_strings and a.dest != "help"
        ]
        for name, sp in sub.choices.items()
    }


def test_release_steps_parser_current_behavior() -> None:
    """現状固定（_parser）: サブコマンドの並びと、サブコマンドごとの引数の必須・既定・選択肢・型。"""
    common = [("--root", False, ".", None, None, "_StoreAction"), ("--repo", False, None, None, None, "_StoreAction")]

    def req(name: str, type_: type | None = None, choices: tuple | None = None) -> tuple:
        return (name, True, None, choices, type_, "_StoreAction")

    def opt(name: str, default: str | None = None, choices: tuple | None = None) -> tuple:
        return (name, False, default, choices, None, "_StoreAction")

    target = [
        req("--base"),
        req("--production"),
        req("--channel", choices=("production", "dev")),
        opt("--level", "patch", ("major", "minor", "patch")),
        opt("--plugin"),
        ("--units", False, (), None, None, "_StoreAction"),
        ("--pr", False, None, None, int, "_StoreAction"),
    ]
    pr = req("--pr", int)
    expected = {
        # `--prs` は PR をマージして組む assemble だけが受ける（materials は受けない。#5119）
        "assemble": common + target + [("--prs", False, [], None, cli_args.pin_arg, "_StoreAction")],
        "materials": common + target + [opt("--out")],
        "present": common + [pr, opt("--material"), ("--reask", False, False, None, None, "_StoreTrueAction")],
        "answer": common
        + [
            pr,
            opt("--answer", choices=("approved", "rejected")),
            opt("--presented"),
            ("--resume", False, None, None, int, "_StoreAction"),
            opt("--material-sha256"),
            ("--presentation", False, None, None, int, "_StoreAction"),
            opt("--after"),
            opt("--judged-base"),
            opt("--judged-config"),
            req("--by", choices=("user", "mvv")),
        ],
        "approval-check": common + [pr, req("--production")],
        "approval-state": common + [pr],
        "notes": common + [pr],
        "pull-checks": common + [pr],
        "merge": common + [pr, req("--budget", float), opt("--approval")],
        "dispatch-merge": common
        + [
            pr,
            req("--approval", int),
            opt("--deadline"),
            ("--wait-run", False, None, None, int, "_StoreAction"),
            ("--wait-listed", False, False, None, None, "_StoreTrueAction"),
            ("--wait-queue", False, False, None, None, "_StoreTrueAction"),
            ("--recheck", False, False, None, None, "_StoreTrueAction"),
            ("--redispatch", False, False, None, None, "_StoreTrueAction"),
            ("--reopen", False, False, None, None, "_StoreTrueAction"),
            ("--after-cancel", False, None, None, int, "_StoreAction"),
        ],
        "record": common
        + [
            pr,
            req("--production"),
            opt("--production-sha"),
            opt("--version"),
            ("--environment", False, [], None, None, "_AppendAction"),
            ("--target", False, [], None, None, "_AppendAction"),
            ("--observed", False, [], None, None, "_AppendAction"),
            ("--correct-targets", False, False, None, None, "_StoreTrueAction"),
            opt("--reason"),
        ],
        "record-acceptance": common
        + [
            pr,
            req("--version"),
            req("--commit"),
            ("--release-pr", False, None, None, int, "_StoreAction"),
            ("--included", True, None, None, int, "_AppendAction"),
            opt("--unit"),
            opt("--reason"),
        ],
        "verification-record": common + [pr, req("--record"), opt("--records")],
        "records": common
        + [
            pr,
            opt("--version"),
            ("--release", False, None, None, int, "_StoreAction"),
            opt("--unit"),
            ("--bodies", False, False, None, None, "_StoreTrueAction"),
            ("--issues", False, None, None, int, "_StoreAction"),
            ("--pr-body-only", False, False, None, None, "_StoreTrueAction"),
            ("--merged-commit", False, False, None, None, "_StoreTrueAction"),
            ("--landed", False, False, None, None, "_StoreTrueAction"),
        ],
        "publish": common + [req("--revision"), opt("--since")],
        "notes-check": common + [req("--file")],
        "sync-base": common + [req("--main-dir"), req("--base")],
        "config-snapshot": common + [req("--out")],
        "config-check": common + [req("--before")],
        "cleanup": common + [("--branch", True, None, None, None, "_AppendAction")],
        # 書き足しの後の HEAD の確かめと片付け（組み立てのプランの手順 `guide-head`。PR 5319 の r2-7・r2-8・r4-3）
        "guide-head": common + [req("--remote"), req("--branch"), req("--worktree")],
    }
    got = _options(release_cli._parser())
    assert list(got) == list(expected) == list(release_cli.HANDLERS)
    assert got == expected


def test_release_steps_parser_parses_and_requires_a_command() -> None:
    """現状固定（_parser）: サブコマンドは必須で、引数は名前空間の属性になる。"""
    parser = release_cli._parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])
    args = parser.parse_args(["cleanup", "--branch", "a", "--branch", "b"])
    assert vars(args) == {"command": "cleanup", "root": ".", "repo": None, "branch": ["a", "b"]}
    # merge のブランチの名前は設定（branch_strategy.branches）から読み、引数で受けない
    args = parser.parse_args(["merge", "--pr", "3", "--budget", "1.5"])
    assert (args.pr, args.budget) == (3, 1.5) and not hasattr(args, "base")


def test_ndf_settings_parse_reads_every_key(tmp_path: Path) -> None:
    """現状固定（_parse）: すべてのキーを読む。`undistributed` は既定（テストのファイルの表）へ足す形で、無ければ空。生の設定を `raw` に持つ。"""
    init_repo(tmp_path)
    raw = {
        "version": 1,
        "steps": [{"name": "a", "stage": "verify", "command": ["echo", "{version}"], "writes": ["x"], "timeout_seconds": 5}],
        "undistributed": ["docs/"],
        "bump_undistributed": True,
    }
    write_json(decl_mod.path_of(tmp_path), raw)
    got = decl_mod.load(tmp_path)
    assert got == decl_mod.NdfSettings((decl_mod.Step("a", "verify", ("echo", "{version}"), ("x",), 5.0),), ("docs/",), True)
    assert got.raw == raw
    write_json(decl_mod.path_of(tmp_path), {"version": 1, "undistributed": []})
    assert decl_mod.load(tmp_path) == decl_mod.NdfSettings(undistributed=())
    write_json(decl_mod.path_of(tmp_path), {"version": 1})
    assert decl_mod.load(tmp_path) == decl_mod.NdfSettings()


# NOTE: 現状固定。timeout_seconds に真偽の true を書くと 1 秒として通る（bool は int の一種）。直すなら別の変更で行う。
def test_ndf_settings_parse_accepts_bool_timeout_as_number(tmp_path: Path) -> None:
    init_repo(tmp_path)
    write_json(
        decl_mod.path_of(tmp_path), {"version": 1, "steps": [{"name": "a", "stage": "dev", "command": ["t"], "timeout_seconds": True}]}
    )
    assert decl_mod.load(tmp_path).steps == (decl_mod.Step("a", "dev", ("t",), (), 1.0),)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"version": 2}, "設定の version が 1 でない: 2"),
        ({}, "設定の version が 1 でない: None"),
        ({"version": "1"}, "設定の version が 1 でない: '1'"),
        ({"version": 1, "steps": {}}, "steps は配列"),
        ({"version": 1, "bump_undistributed": "yes"}, "bump_undistributed は真偽"),
        ({"version": 1, "bump_undistributed": None}, "bump_undistributed は真偽"),
        ({"version": 1, "undistributed": "x"}, "undistributed は文字列の配列"),
        ({"version": 1, "steps": [1]}, "steps の行がオブジェクトでない: 1"),
        (
            {"version": 1, "steps": [{"name": "a", "stage": "x", "command": ["t"]}]},
            "steps の行の name か stage（production, dev, verify, report）が違う: {'name': 'a', 'stage': 'x', 'command': ['t']}",
        ),
        ({"version": 1, "steps": [{"name": "a", "stage": "dev", "command": []}]}, "steps の a の command は空でない文字列の配列"),
        (
            {"version": 1, "steps": [{"name": "a", "stage": "production", "command": ["t"], "github_auth": True}]},
            "steps の a の github_auth は真偽で、真にできるのは段階 report だけ",
        ),
        (
            {"version": 1, "steps": [{"name": "a", "stage": "dev", "command": ["t"], "timeout_seconds": 0}]},
            "steps の a の timeout_seconds は正の数",
        ),
        ({"version": 1, "steps": [{"name": "a", "stage": "dev", "command": ["t"], "writes": "x"}]}, "writes は文字列の配列"),
    ],
)
def test_ndf_settings_parse_errors(tmp_path: Path, raw: dict, message: str) -> None:
    """現状固定（_parse）: 形の違う設定は、キーごとの文言の `NdfSettingsError`。"""
    init_repo(tmp_path)
    write_json(decl_mod.path_of(tmp_path), raw)
    with pytest.raises(decl_mod.NdfSettingsError) as caught:
        decl_mod.load(tmp_path)
    assert str(caught.value) == message


def test_ndf_settings_load_errors_name_the_file(tmp_path: Path) -> None:
    """現状固定（load）: 読めない・オブジェクトでない設定はファイルのパスを書いた `NdfSettingsError`。"""
    init_repo(tmp_path)
    path = decl_mod.path_of(tmp_path)
    assert path == tmp_path / ".ndf" / "release.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[1]", encoding="utf-8")
    with pytest.raises(decl_mod.NdfSettingsError) as caught:
        decl_mod.load(tmp_path)
    assert str(caught.value) == f"{path} が JSON のオブジェクトでない"
    path.write_text("{bad", encoding="utf-8")
    with pytest.raises(decl_mod.NdfSettingsError) as caught:
        decl_mod.load(tmp_path)
    assert str(caught.value).startswith(f"{path} を読めない: ")


def test_release_steps_args_table_matches_handlers() -> None:
    """ハンドラーの表（HANDLERS）は引数の表（ARGS）のハンドラーを同じ順に持つ。"""
    assert list(release_cli.HANDLERS.values()) == list(release_cli.ARGS)


def test_name_formats_current_behavior() -> None:
    """現状固定（I-021）: 名前の書式の作る側と読み戻す側。タグは基底のバージョン（接尾辞を落とす）で作り、
    リリースブランチは接尾辞もビルドのメタデータも残す。リリースブランチの `{plugin}` は空で埋め、`{version}` の無い書式は読み戻さない。"""
    default = names_decide.NameFormats(None)
    assert default.branch_of("1.2.3-dev.4") == "release/v1.2.3-dev.4" and default.branch_of("1.2.3+b.1") == "release/v1.2.3+b.1"
    with pytest.raises(names_decide.version_decide.VersionError, match="バージョンとして読めない"):
        default.branch_of("1.2")
    assert default.version_of_branch("release/v1.2.3-dev.4") == "1.2.3-dev.4" and default.is_release_branch("release/v1.2.3-dev.4")
    assert not default.is_release_branch("release/v01.2.3")
    with pytest.raises(names_decide.FormatMismatch, match=r"リリースブランチ（release/v\{version\}）でない: 'release/v1.2'"):
        default.version_of_branch("release/v1.2")

    custom = names_decide.NameFormats("{plugin}/v{version}/{version}", branch="{plugin}rel/{version}")
    assert custom.tag_of("a.b", "1.2.3-dev.4") == "a.b/v1.2.3/1.2.3"
    assert custom.version_of_tag("a.b", "a.b/v1.2.3/1.2.3") == "1.2.3" and custom.version_of_tag("a.b", "a.b/v1.2.3/1.2.4") is None
    assert custom.branch_of("1.2.3") == "rel/1.2.3" and custom.version_of_branch("rel/1.2.3") == "1.2.3"
    assert not custom.is_release_branch("a.brel/1.2.3")

    fixed = names_decide.NameFormats("latest", branch="release")
    assert fixed.tag_of("app", "1.2.3") == "latest" and fixed.version_of_tag("app", "latest") is None
    assert fixed.branch_of("1.2.3") == "release" and not fixed.is_release_branch("release")
    with pytest.raises(names_decide.FormatMismatch):
        fixed.version_of_branch("release")
