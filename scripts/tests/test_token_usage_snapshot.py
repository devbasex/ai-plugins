"""`scripts/token-usage-snapshot.py` を小さな合成の記録で確かめる（#893）。

会話は conductor だけの最小の形にし、呼び出しの回数で換算の値を決める（1 回 = U_COST）。
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "token-usage-snapshot.py"
WT = "/tmp/ndf-worktrees/acme--secret-repo/pr7"
UNTIL = "2026-09-10T12:00:00Z"
U = {
    "input_tokens": 10,
    "cache_read_input_tokens": 1000,
    "output_tokens": 100,
    "cache_creation_input_tokens": 200,
    "cache_creation": {"ephemeral_1h_input_tokens": 200, "ephemeral_5m_input_tokens": 0},
}


def _jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def _ts(minute: int) -> str:
    return f"2026-09-10T{minute // 60:02d}:{minute % 60:02d}:00.000Z"


def session(claude: Path, sid: str, version: str, start: int, calls: int, pr: int) -> None:
    """版 `version` の会話を 1 件作る。`start` 分から 1 分おきに `calls` 回の応答を置き、PR を 1 本作る。"""
    rows = [
        {
            "type": "user",
            "isMeta": True,
            "timestamp": _ts(start),
            "cwd": "/work/secret-repo",
            "message": {
                "content": [
                    {"type": "text", "text": f"Base directory for this skill: /h/.claude/plugins/cache/ai-plugins/ndf/{version}/skills/x"}
                ]
            },
        }
    ]
    for i in range(calls):
        content = (
            [{"type": "tool_use", "id": f"t{sid}", "name": "Bash", "input": {"command": f"cd {WT} && gh pr create"}}] if i == 0 else []
        )
        rows.append(
            {
                "type": "assistant",
                "timestamp": _ts(start + 1 + i),
                "version": "2.1.200",
                "cwd": "/work/secret-repo",
                "message": {"id": f"{sid}-m{i}", "model": "claude-opus-5", "usage": U, "content": content},
            }
        )
        if i == 0:
            rows.append(
                {
                    "type": "user",
                    "timestamp": _ts(start + 1),
                    "message": {
                        "content": [
                            {"type": "tool_result", "tool_use_id": f"t{sid}", "content": f"https://github.com/acme/secret-repo/pull/{pr}"}
                        ]
                    },
                }
            )
    _jsonl(claude / "-work-secret-repo" / f"{sid}.jsonl", rows)


def record(out: Path, name: str, released: str, until: str | None, versions: list[str]) -> None:
    meta = {"by": ["version"], "released": released, "sessions": 0}
    if until is not None:
        meta["until"] = until
    put(out, name, {"per_pr": [{"version": v} for v in versions], "per_role": [], "external": [], "meta": meta})


def put(out: Path, name: str, data: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with (out / "records.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"name": name, "record": data, "reading": []}, ensure_ascii=False) + "\n")


def record_lines(out: Path) -> list[dict]:
    return [json.loads(x) for x in (out / "records.jsonl").read_text(encoding="utf-8").splitlines()]


def rec(out: Path, name: str) -> dict:
    [line] = [x for x in record_lines(out) if x["name"] == name]
    return line["record"]


def latest(out: Path) -> str:
    return (out / "latest.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def tag_repo(tmp_path_factory) -> Path:
    """正式版のタグを持つリポジトリ（CHANGELOG.md を置かない）。配る版 10.3.0 のタグはまだ打たれていない。

    中身はどのテストでも同じで、スクリプトはタグを読むだけなので、git の起動を 1 回にまとめる。
    """
    repo = tmp_path_factory.mktemp("repo")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@e"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "c"], cwd=repo, check=True)
    for tag in ("ndf--v10.0.0", "ndf--v10.1.0", "ndf--v10.1.5", "ndf--v10.2.0", "ndf--v10.2.1-dev.1", "mcp-x--v1.0.0"):
        subprocess.run([*git, "tag", tag], cwd=repo, check=True)
    return repo


def load_snapshot():
    """スクリプトを子のプロセスにせず読み込む。`@dataclass` がモジュールを引けるよう先に登録する。"""
    name = "token_usage_snapshot"
    if name in sys.modules:
        return sys.modules[name]
    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def build(tmp: Path, repo: Path) -> dict:
    claude = tmp / "claude"
    session(claude, "aaaaaaaa-0000-0000-0000-000000000001", "10.0.0", 0, 2, 1)
    session(claude, "aaaaaaaa-0000-0000-0000-000000000002", "10.1.0", 10, 2, 2)
    session(claude, "aaaaaaaa-0000-0000-0000-000000000003", "10.2.0", 20, 4, 3)  # 前の行の 2 倍
    session(claude, "aaaaaaaa-0000-0000-0000-000000000004", "10.3.0", 690, 5, 4)  # 1.25 倍・打ち切りの 30 分以内
    _jsonl(
        tmp / "codex" / "2026/09/10/rollout-a.jsonl",
        [
            {"timestamp": _ts(12), "type": "session_meta", "payload": {"cwd": WT}},
            {
                "timestamp": _ts(13),
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {"total_token_usage": {"input_tokens": 5000, "cached_input_tokens": 4000, "output_tokens": 50}},
                },
            },
        ],
    )
    (tmp / "kiro").mkdir()
    out = tmp / "out"
    record(out, "2026-08-01", "9.0.0", None, ["9.0.0", "10.0.0"])  # 打ち切りの時刻を持たない記録は最も古い
    record(out, "2026-09-05", "10.1.0", "2026-09-05T00:00:00Z", ["10.0.0", "10.1.0-dev.1", "10.1.0"])
    record(out, "2026-09-20", "10.9.0", "2026-09-20T00:00:00Z", ["10.9.0"])  # 打ち切りより後の記録は取らない
    return {
        "claude": tmp / "claude",
        "codex": tmp / "codex",
        "kiro": tmp / "kiro",
        "usage": tmp / "usage",  # 手元の帳簿を読まない
        "out": out,
        "repo": repo,
    }


def run(env: dict, *args: str, until: str | None = UNTIL) -> subprocess.CompletedProcess:
    cmd = [
        sys.executable,
        str(SCRIPT),
        "--claude-root",
        str(env["claude"]),
        "--codex-root",
        str(env["codex"]),
        "--kiro-root",
        str(env["kiro"]),
        "--usage-root",
        str(env["usage"]),
        "--out",
        str(env["out"]),
        "--repo",
        str(env["repo"]),
        *args,
    ]
    if until:
        cmd += ["--until", until]
    return subprocess.run(cmd, capture_output=True, text=True)


def ok(env: dict, *args: str, until: str | None = UNTIL) -> subprocess.CompletedProcess:
    p = run(env, *args, until=until)
    assert p.returncode == 0, p.stdout + p.stderr
    return p


def section(md: str, head: str) -> str:
    part = md.split(f"## {head}", 1)[1]
    return part.split("\n## ", 1)[0]


# --- AC6: 2 つのファイルと名前 ---------------------------------------------------


def test_appends_one_line_named_by_until_date_without_new_files(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    before = len(record_lines(env["out"]))
    ok(env, "--released", "10.3.0")
    assert sorted(f.name for f in env["out"].iterdir()) == ["latest.md", "records.jsonl"]
    assert len(record_lines(env["out"])) == before + 1
    data = rec(env["out"], "2026-09-10")
    assert latest(env["out"]).startswith("<!-- record: 2026-09-10 -->\n")
    assert data["meta"]["released"] == "10.3.0"
    assert data["meta"]["previous"] == "2026-09-05"
    assert data["meta"]["until"] == UNTIL
    assert data["meta"]["by"] == ["version", "mode", "model", "cc", "reviewers"]
    assert set(data) == {"per_pr", "per_role", "external", "meta"}


def test_ledger_rows_join_the_record(tmp_path, tag_repo):
    """計画が起動した claude -p の使用量も、token-usage.py の通常の実行と同じく記録へ入る。"""
    env = build(tmp_path, tag_repo)
    row = {"at": _ts(21), "ndf_version": "10.2.0", "kind": "work", "model": "claude-opus-5", "usage": U, "seconds": 60.0}
    lost = row | {"at": _ts(300)}  # どの会話の範囲にも入らない行
    _jsonl(env["usage"] / "x.jsonl", [row, lost])
    ok(env, "--released", "10.3.0")
    data = rec(env["out"], "2026-09-10")
    assert {(x["layer"], x["role"]) for x in data["per_role"] if x["agent_type"] == "claude -p"} == {("worker", "work")}
    # 寄せ先の無い行は token-usage.py の JSON と同じく meta の unlinked_ledger に入り、.md の要約にも出る
    assert data["meta"]["unlinked_ledger"] == 1
    assert "帳簿の寄せ先が無い" not in data["meta"]["skipped"]
    assert "寄せ先の無い帳簿の行: 1 件" in latest(env["out"])


def test_other_version_on_same_date_gets_suffix(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    record(env["out"], "2026-09-10", "10.2.5", "2026-09-10T01:00:00Z", ["10.1.0", "10.2.0"])
    ok(env, "--released", "10.3.0")
    assert rec(env["out"], "2026-09-10")["meta"]["released"] == "10.2.5"
    assert rec(env["out"], "2026-09-10-2")["meta"]["released"] == "10.3.0"


def test_without_previous_and_min_version_is_two(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    for f in env["out"].iterdir():
        f.unlink()
    assert run(env, "--released", "10.3.0").returncode == 2
    ok(env, "--released", "10.3.0", "--min-version", "10.2.0")
    data = rec(env["out"], "2026-09-10")
    assert data["meta"]["previous"] is None
    assert {r["version"] for r in data["per_pr"]} == {"10.2.0", "10.3.0"}


def test_empty_previous_record_passes_its_floor_on(tmp_path, tag_repo):
    # 前の記録が行を持たない（会話の記録の無い CI で書いた）ときは、その記録の表の始まりを引き継ぐ
    env = build(tmp_path, tag_repo)
    for f in env["out"].iterdir():
        f.unlink()
    meta = {"until": "2026-09-01T00:00:00Z", "released": "10.2.0", "min_version": "10.2.0"}
    put(env["out"], "2026-09-01", {"per_pr": [], "meta": meta})
    ok(env, "--released", "10.3.0")
    data = rec(env["out"], "2026-09-10")
    assert data["meta"]["min_version"] == "10.2.0"
    assert {r["version"] for r in data["per_pr"]} == {"10.2.0", "10.3.0"}


# --- AC7: 表と注意 ---------------------------------------------------------------


def test_table_starts_at_last_version_of_previous_record(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    ok(env, "--released", "10.3.0")
    data = rec(env["out"], "2026-09-10")
    assert [r["version"] for r in data["per_pr"]] == ["10.1.0", "10.2.0", "10.3.0"]
    table = section(latest(env["out"]), "版ごとの差")
    rows = [line for line in table.splitlines() if line.startswith("| 10.")]
    assert [r.split(" | ")[0] for r in rows] == ["| 10.1.0", "| 10.2.0", "| 10.3.0"]
    assert " - |" in rows[0] and "+100%" in rows[1] and "+25%" in rows[2]


def test_md_has_layer_table_and_rebuild_command(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    ok(env, "--released", "10.3.0")
    md = latest(env["out"])
    assert "| 10.2.0 | conductor | 1 |" in section(md, "版と層ごとの呼び出しとキャッシュ")
    assert f"--until {UNTIL}" in section(md, "作り方")
    assert "--min-version 10.1.0" in section(md, "作り方")


def test_notes_list_each_mechanical_case(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    session(env["claude"], "aaaaaaaa-0000-0000-0000-000000000005", "10.2.0", 40, 4, 5)
    session(env["claude"], "aaaaaaaa-0000-0000-0000-000000000006", "10.2.0", 60, 4, 6)
    ok(env, "--released", "10.3.0")
    lines = section(latest(env["out"]), "比べるときの注意").splitlines()
    few = next(line for line in lines if "2 件以下" in line)
    assert "10.1.0" in few and "10.3.0" in few and "10.2.0" not in few
    missing = next(line for line in lines if "表に出ない版" in line)
    assert "10.1.5" in missing and "10.2.0" not in missing and "10.0.0" not in missing
    assert "-dev" not in missing and "1.0.0" not in missing
    live = next(line for line in lines if "進行中" in line)
    assert "10.3.0" in live and "10.1.0" not in live and "10.2.0" not in live


def test_versions_missing_from_the_table_come_from_tags_without_changelog():
    """「表に出ない版」は正式版のタグから作り、CHANGELOG.md に触れず「読めない」と書かない。"""
    snap = load_snapshot()
    diffs = [({"version": v, "sessions_with_pr": 3}, 0.0, None) for v in ("10.1.0", "10.2.0", "10.3.0")]
    s = snap.Snapshot("10.3.0", UNTIL, 0.0, "2026-09-10", "10.1.0", None, diffs, [], {}, [], {"10.0.0", "10.1.0", "10.1.5", "10.2.0"})
    lines = snap.notes(s)
    missing = next(line for line in lines if "表に出ない版" in line)
    assert "10.1.5" in missing and "10.2.0" not in missing and "10.0.0" not in missing
    assert not any("CHANGELOG" in line or "読めない" in line for line in lines)


def test_many_missing_versions_show_count_and_range_instead_of_each():
    """表に出ない版が多いときは、全部を並べずに件数と範囲で示す（#6601）。"""
    snap = load_snapshot()
    tags = {f"10.0.{i}" for i in range(1, 8)}
    s = snap.Snapshot("10.1.0", UNTIL, 0.0, "2026-09-10", "10.0.0", None, [], [], {}, [], tags)
    missing = next(line for line in snap.notes(s) if "表に出ない版" in line)
    assert "8 版（10.0.1〜10.1.0）" in missing
    assert "10.0.4" not in missing


def test_changelog_argument_is_gone(capsys):
    snap = load_snapshot()
    with pytest.raises(SystemExit) as e:
        snap.main(["--released", "10.3.0", "--changelog", "CHANGELOG.md"])
    assert e.value.code == 2 and "--changelog" in capsys.readouterr().err


# --- AC8: 差の大きい版 -----------------------------------------------------------


def test_only_versions_beyond_30_percent_are_listed(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    p = ok(env, "--released", "10.3.0")
    [line] = [x for x in p.stdout.splitlines() if x.startswith("差の大きい版:")]
    assert "10.2.0" in line and "10.3.0" not in line and "10.1.0" not in line


def test_no_large_difference_prints_none(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    p = ok(env, "--released", "10.3.0", "--min-version", "10.3.0")
    assert "差の大きい版: 無し" in p.stdout.splitlines()


# --- AC9: 走らせ直し -------------------------------------------------------------


def test_rerun_with_same_until_rewrites_same_name_identically(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    ok(env, "--released", "10.3.0")
    first = (env["out"] / "records.jsonl").read_text()
    names = sorted(f.name for f in env["out"].iterdir())
    ok(env, "--released", "10.3.0")
    assert (env["out"] / "records.jsonl").read_text() == first
    assert sorted(f.name for f in env["out"].iterdir()) == names
    assert rec(env["out"], "2026-09-10")["meta"]["previous"] == "2026-09-05"


def test_rerun_with_other_until_same_version_uses_same_name(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    ok(env, "--released", "10.3.0")
    ok(env, "--released", "10.3.0", until="2026-09-10T13:00:00Z")
    assert [x["name"] for x in record_lines(env["out"])].count("2026-09-10") == 1
    assert "2026-09-10-2" not in [x["name"] for x in record_lines(env["out"])]
    data = rec(env["out"], "2026-09-10")
    assert data["meta"]["until"] == "2026-09-10T13:00:00Z"
    assert data["meta"]["previous"] == "2026-09-05"


# --- AC10: 秘匿 ------------------------------------------------------------------


def test_outputs_carry_no_body_path_repository_or_session_id(tmp_path, tag_repo):
    env = build(tmp_path, tag_repo)
    p = ok(env, "--released", "10.3.0")
    for text in ((env["out"] / "records.jsonl").read_text(), latest(env["out"]), p.stdout):
        for secret in ("secret-repo", "acme", "aaaaaaaa-0000", "/work/", "/tmp/ndf-worktrees", "Base directory", str(tmp_path)):
            assert secret not in text, secret


def test_layer_rows_keep_ledger_roles_out_of_p_and_rewrites():
    """帳簿の役（P・書き直しを持たない）は、層の P と 1 起動あたりの書き直しの分母に入らない。"""
    import importlib.util

    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("token_usage_snapshot", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclass が自分のモジュールを引く
    spec.loader.exec_module(mod)
    seat = {"version": "10.2.0", "layer": "worker", "count": 2, "p": 30_000, "k": 4, "w5": 0, "w1h": 100}
    seat |= {"rewrites": 2, "rewrites_after_5m": 1}
    ledger = {"version": "10.2.0", "layer": "worker", "count": 6, "k": 8, "w5": 0, "w1h": 100}
    [row] = mod.layer_rows([seat, ledger])
    assert row[2] == "8" and row[3] == "30.0k"  # 起動は 8、P は席の 2 起動だけで割る
    assert row[4] == "7.0" and row[9] == "1.00"  # k は全起動、書き直しは席の 2 起動で割る
    [only] = mod.layer_rows([ledger])
    assert only[3] == "-" and only[7] == "-" and only[9] == "-"


def test_no_comparable_version_says_the_difference_was_not_computed():
    """比べる版が無いときに、差が ±30% の内だったと書かない（観測値の無い状態を「差が小さい」と読ませない）。"""
    import importlib.util

    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("token_usage_snapshot", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclass が自分のモジュールを引く
    spec.loader.exec_module(mod)
    assert mod._reading_lines([], []) == ["前の版と比べられる版が無いため、版ごとの差は算出できなかった（PR を作った会話のある版: 0 件）。"]
    one = [({"version": "1.0.0"}, 1.0, None)]
    assert mod._reading_lines([], one)[0].endswith("（PR を作った会話のある版: 1 件）。")
    two = [({"version": "1.0.0"}, 1.0, None), ({"version": "1.0.1"}, 1.1, 0.1)]
    assert mod._reading_lines([], two)[0].startswith("差の大きい版は無い")


# --- #2976: 1 本の記録 -----------------------------------------------------------


def test_reading_written_into_latest_md_moves_to_its_line(tmp_path, tag_repo):
    """`latest.md` へ書き足した読み取りは、次の記録で書き直される前に、その記録の行の `reading` へ移る。"""
    env = build(tmp_path, tag_repo)
    ok(env, "--released", "10.3.0")
    md = latest(env["out"])
    head, tail = md.split("## 読み取り\n", 1)
    (env["out"] / "latest.md").write_text(
        head + "## 読み取り\n\n- **10.2.0（+100%）**: 書き足した読み取り\n\n## 集計の出力" + tail.split("## 集計の出力", 1)[1]
    )
    ok(env, "--released", "10.4.0", until="2026-09-11T12:00:00Z")
    assert rec(env["out"], "2026-09-11")["meta"]["previous"] == "2026-09-10"
    [line] = [x for x in record_lines(env["out"]) if x["name"] == "2026-09-10"]
    assert line["reading"] == ["- **10.2.0（+100%）**: 書き足した読み取り"]
    assert latest(env["out"]).startswith("<!-- record: 2026-09-11 -->\n")


def test_same_until_tie_breaks_like_the_old_file_names():
    """打ち切りが同じ記録どうしは、1 組ずつのファイルの頃と同じく `<名前>.json` の並びで最後のものを取る。"""
    snap = load_snapshot()
    meta = {"until": "2026-09-24T00:00:00Z"}
    records = [("2026-09-24", {"meta": meta | {"released": "1.0.0"}}), ("2026-09-24-2", {"meta": meta | {"released": "1.0.1"}})]
    # 旧: sorted で "2026-09-24-2.json" < "2026-09-24.json" のため 2026-09-24 を取っていた
    assert snap.previous_record(records, "2.0.0", snap.tu.parse_ts("2026-09-25T00:00:00Z"))[0] == "2026-09-24"


def test_migrated_records_are_readable_per_version():
    """移し替えた過去の記録から、版ごとの値を読める。"""
    snap = load_snapshot()
    records = snap.read_records(Path(__file__).resolve().parents[2] / "docs/metrics/ndf-token-usage")
    assert len(records) >= 227
    versions = {r["version"] for _, data in records for r in data["per_pr"]}
    assert "10.27.75" in versions


# --- #6601: 対象の会話が 0 件 ---------------------------------------------------


def test_no_session_writes_nothing_and_says_where_and_what_next(tmp_path, tag_repo):
    """記録の置き場が無く会話が 0 件なら、書かずに 3 で止まり、置き場ごとの件数と次に確かめることを出す。"""
    env = build(tmp_path, tag_repo)
    env["claude"] = tmp_path / "nowhere"
    before = (env["out"] / "records.jsonl").read_text()
    p = run(env, "--released", "10.3.0")
    assert p.returncode == 3, p.stdout + p.stderr
    assert (env["out"] / "records.jsonl").read_text() == before
    assert not (env["out"] / "latest.md").exists()
    assert "書き出した" not in p.stdout
    found, hint = p.stderr.strip().splitlines()
    assert "--claude-root 置き場が無い" in found and "--codex-root 1 件" in found
    assert hint.startswith("次に確かめること: --claude-root")
    assert str(tmp_path) not in p.stderr


def test_no_session_newer_than_min_version_points_at_min_version(tmp_path, tag_repo):
    """ndf の会話はあるが表の最初の版より古いだけなら、会話の版の範囲と --min-version を指す。"""
    env = build(tmp_path, tag_repo)
    p = run(env, "--released", "10.9.5", "--min-version", "10.9.5")
    assert p.returncode == 3, p.stdout + p.stderr
    found, hint = p.stderr.strip().splitlines()
    assert "--claude-root 4 件" in found and "ndf の会話 4 件" in found
    assert "10.0.0〜10.3.0" in hint and "--min-version" in hint
