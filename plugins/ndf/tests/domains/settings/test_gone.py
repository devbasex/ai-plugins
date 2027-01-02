"""公開の設定から外したキーを書いてあると `ndf` のコマンドが始まる前に止まり、示されたとおりに直すと動く（#7719）。"""

from __future__ import annotations

import io
import json
import shlex
import sys
import types
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from gone_rows import DAYS, FULL, SESSIONS, put_rows, write_settings
from settings_records import records

from ndf import cli, identity
from ndf.contracts import causes, result
from ndf.core import settings as core
from ndf.core import upgrades
from ndf.domains.settings import upgrades as settings_upgrades

SECRET = "ghp_" + "a" * 36


class World:
    """リポジトリと、ユーザー・所有PC の設定の保存先。`ndf` のコマンドをリポジトリの中から打つ。"""

    def __init__(self, base: Path, capsys: pytest.CaptureFixture[str], calls: list[list[str]]):
        self.root, self.host, self.calls, self._capsys = base / "repo", base / "config" / "ndf" / "settings", calls, capsys
        self.new_repo(self.root)

    def new_repo(self, root: Path) -> Path:
        root.mkdir(parents=True)
        git_sandbox.sh(root, "init", "-q")
        return root

    def path(self, scope: str) -> Path:
        folder = self.root / ".ndf"
        return {"repo": folder / "settings.json", "local": folder / "settings.local.json"}.get(scope, self.host / f"{scope}.json")

    def put(self, scope: str, data: dict[str, Any]) -> Path:
        return write_settings(self.path(scope), data)

    def ndf(self, *argv: str) -> dict[str, Any]:
        """コマンドの結果 JSON。形と終了コードも確かめる。"""
        self._capsys.readouterr()
        code = cli.main(list(argv))
        got = json.loads(self._capsys.readouterr().out.splitlines()[-1])
        assert result.errors(got, code) == []
        return got

    def runs(self, *argv: str) -> bool:
        """作り物のサブコマンドが、止まらずに呼ばれたか。"""
        before = len(self.calls)
        assert cli.main(["fake", *argv]) in (0, causes.exit_code("invalid"))
        return len(self.calls) > before

    def reason(self, *argv: str) -> str:
        """作り物のサブコマンドを呼ばずに停止理由。"""
        before = len(self.calls)
        got = self.ndf("fake", *argv)
        assert (got["status"], got["cause"]["kind"], len(self.calls)) == ("stopped", "invalid", before)
        return got["cause"]["detail"]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> World:
    calls: list[list[str]] = []
    fake = types.ModuleType("fake_sub")
    fake.main = lambda argv: calls.append(argv) or 0  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fake_sub", fake)
    monkeypatch.setitem(cli.COMMANDS, "fake", "fake_sub")
    monkeypatch.setattr(core, "CONTAINER_MARKERS", ())
    monkeypatch.delenv("NDF_IN_CONTAINER", raising=False)
    made = World(tmp_path, capsys, calls)
    monkeypatch.chdir(made.root)
    put_rows(monkeypatch)
    return made


def _migrate(world: World) -> None:
    shown = world.ndf("settings", "migrate", "--root", str(world.root))
    assert world.ndf("settings", "migrate", "--root", str(world.root), "--apply", shown["metrics"]["digest"])["status"] == "ok"


@pytest.mark.parametrize("scope", ["repo", "local", "user", "pc"])
def test_どの保存先に書いてあっても値と理由と直し方を示して止まり_直すと動く(world: World, scope: str) -> None:
    path = world.put(scope, {"queue": {"sample_days": 30}, "kids": {"stage": "g3"}} if scope != "repo" else {"queue": {"sample_days": 30}})
    why = world.reason()
    assert path.name in why and f"{DAYS}: 書いてある値は 30" in why
    assert "NDF が内部で決める値にした" in why and "既定は 90" in why
    if scope == "repo":
        assert f"ndf settings migrate --root {shlex.quote(str(world.root))}" in why
        _migrate(world)
    else:
        assert f"ndf settings unset {DAYS} --scope {scope}" in why
        assert world.ndf("settings", "unset", DAYS, "--scope", scope)["items"][0]["changed"] is True
        assert json.loads(path.read_text(encoding="utf-8")) == {"version": 1, "kids": {"stage": "g3"}}  # ほかのキーは残る
    assert world.runs()


def test_ほかのファイルに書いた外したキーも_1_回で全部並ぶ(world: World) -> None:
    write_settings(world.root / ".ndf" / "review.json", {"sample_sessions": True})
    world.put("pc", {"queue": {"sample_days": 90, "sample_full": 4}})
    why = world.reason()
    assert all(key in why for key in (DAYS, FULL, SESSIONS))
    assert "review.json" in why and "pc.json" in why


def test_外したキーが無ければ止まらず_読めないファイルを停止理由にしない(world: World) -> None:
    assert world.runs()
    (world.root / ".ndf").mkdir()
    world.path("repo").write_text("{", encoding="utf-8")
    assert world.runs()
    world.put("pc", {"queue": {"sample_days": 30}})
    assert DAYS in world.reason()  # 読めないファイルがあっても、ほかのファイルは見る


def test_秘密の形の値は_止まる文にも設定のコマンドにも記録にも出ない(world: World) -> None:
    world.put("pc", {"queue": {"sample_full": SECRET}})
    world.put("repo", {"queue": {"sample_full": [SECRET]}})
    said = [
        world.reason(),
        world.ndf("settings", "list"),
        world.ndf("settings", "migrate", "--root", str(world.root)),
        world.ndf("settings", "unset", FULL, "--scope", "pc"),
        records(),
    ]
    assert FULL in said[0] and records()
    assert SECRET not in json.dumps(said, ensure_ascii=False)


@pytest.mark.parametrize("form", ["--root {}", "--root={}", "--cwd {}", "--repo {}"])
def test_引数で名指しした別のリポジトリも_扱い始める前に見る(world: World, tmp_path: Path, form: str) -> None:
    other = world.new_repo(tmp_path / "other")
    argv = form.format(other).split(" ")
    assert world.runs(*argv)
    write_settings(other / ".ndf" / "settings.json", {"queue": {"sample_days": 30}})
    assert f"ndf settings migrate --root {shlex.quote(str(other))}" in world.reason(*argv)
    assert world.runs() and world.runs("--repo", "owner/repo")


def test_作業場所では_そのファイルとメインディレクトリの個人設定を見る(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git_sandbox.sh(world.root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x")
    tree = tmp_path / "tree"
    git_sandbox.sh(world.root, "worktree", "add", "-q", str(tree))
    monkeypatch.chdir(tree)
    world.put("repo", {"queue": {"sample_days": 30}})  # メインディレクトリだけが古い: 直した作業場所は止めない
    assert world.runs()
    world.put("local", {"queue": {"sample_days": 30}})
    assert f"--scope local --root {shlex.quote(str(world.root))}" in world.reason()


def test_止めないコマンドは決まったものだけで_外したキーがあっても動く(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli.KEEPS_RUNNING == {"settings", "hooks", "statusline", "notify", "relay", "worker", "self"}
    world.put("repo", {"queue": {"sample_days": 30}})
    for name in sorted(cli.KEEPS_RUNNING):
        monkeypatch.setitem(cli.COMMANDS, name, "fake_sub")
        assert cli.main([name]) == 0
    assert len(world.calls) == len(cli.KEEPS_RUNNING)


def test_list_は外したキーを消し方と一緒に示し_知らないキーと二重に数えない(world: World) -> None:
    world.put("pc", {"queue": {"sample_days": 30}, "nothing": {"known": 1}})
    items = world.ndf("settings", "list")["items"]
    (left,) = [i for i in items if i["kind"] == "gone-setting"]
    assert (left["key"], left["scope"], left["value"], left["reason"], left["then"]) == (DAYS, "pc", 30, "internal", 90)
    assert f"unset {DAYS} --scope pc" in left["next"]
    assert [i["key"] for i in items if i["kind"] == "unknown-setting"] == ["nothing"]


def test_リポジトリのファイルの外したキーも_1_つずつ_unset_で消せる(world: World) -> None:
    path = world.put("repo", {"queue": {"sample_days": 30, "sample_full": 4}})
    assert world.ndf("settings", "unset", DAYS, "--scope", "repo")["status"] == "ok"
    assert json.loads(path.read_text(encoding="utf-8")) == {"version": 1, "queue": {"sample_full": 4}}
    assert world.ndf("settings", "unset", DAYS, "--scope", "repo")["items"][0]["changed"] is False


def test_ユーザーの設定から消せるのは_外したキーだけ(world: World) -> None:
    path = world.put("user", {"kids": {"stage": "g3"}})
    got = world.ndf("settings", "unset", "kids.stage", "--scope", "user")
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "refused")
    assert "g3" in path.read_text(encoding="utf-8")


def _receive(world: World, monkeypatch: pytest.MonkeyPatch, scope: str, data: dict[str, Any]) -> dict[str, Any]:
    raw = json.dumps({"version": 1, **data}).encode()
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(raw)))
    return world.ndf("settings", "receive", "--scope", scope)


@pytest.mark.parametrize("scope", ["user", "pc"])
def test_コンテナでは元の_PC_での直し方を示し_receive_は外したキーを断って前のコピーを残す(
    world: World, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    monkeypatch.setenv("NDF_IN_CONTAINER", "1")
    path = world.put(scope, {"queue": {"sample_days": 30}})
    before = path.read_bytes()
    why = world.reason()
    assert "元の PC" in why and f"ndf settings receive --scope {scope}" in why
    assert world.ndf("settings", "unset", DAYS, "--scope", scope)["cause"]["kind"] == "refused"
    got = _receive(world, monkeypatch, scope, {"queue": {"sample_days": 31}})
    assert got["cause"]["kind"] == "refused" and f"{DAYS}: 書いてある値は 31" in got["cause"]["detail"]
    assert path.read_bytes() == before
    assert _receive(world, monkeypatch, scope, {"kids": {"stage": "g3"}})["status"] == "ok"
    assert world.runs()


@pytest.mark.parametrize(("value", "same"), [(90, True), (30, False)])
def test_書いてある値が外した時点の既定と同じかを示す(world: World, value: int, same: bool) -> None:
    world.put("pc", {"queue": {"sample_days": value}})
    assert ("書いてある値は、外した時点の既定と同じ" in world.reason()) is same


# --- 実際に外したキー（#7758・#7759・#7760）---

INTERNAL, CONSTANT, UNUSED = "NDF が内部で決める値にした", "値を固定した", "読む所が無かった"
TAKEN = {  # キー → （外した理由の文, 外した時点の既定）
    "queue.discover_min_seconds": (INTERNAL, 21600),
    "queue.history_days": (INTERNAL, 90),
    "queue.judge_interval_seconds": (INTERNAL, 300),
    "run.conflicts": (INTERNAL, 5),
    "run.repairs": (INTERNAL, 3),
    "queue.merge_full": (CONSTANT, None),
    "queue.theme_mix_count": (CONSTANT, 1),
    "queue.theme_mix_days": (CONSTANT, 7),
    "queue.theme_mix_head": (CONSTANT, 5),
    "queue.theme_mix_left": (CONSTANT, 2),
    "instructions.released.source": (CONSTANT, None),
    "release.debt.block_lines": (INTERNAL, 6),
    "release.debt.max_attempts": (INTERNAL, 2),
    "release.debt.max_duplicate_lines": (INTERNAL, 10),
    "release.debt.max_net_lines": (INTERNAL, 300),
    "release.debt.max_new_complex": (INTERNAL, 0),
    "release.debt.max_new_duplicates": (INTERNAL, 1),
    "release.debt.max_place_lines": (INTERNAL, 600),
    "release.debt.max_places": (INTERNAL, 10),
    "release.debt.max_touches": (INTERNAL, 3),
    "release.debt.max_unused": (INTERNAL, 2),
    "release.queue.changed_lines": (INTERNAL, 1000),
    "release.queue.ci_time_ratio": (CONSTANT, 0.667),
    "release.queue.elapsed_hours": (INTERNAL, 24),
    "release.queue.merged_pulls": (INTERNAL, 10),
    "release.queue.same_failures": (INTERNAL, 3),
    "backlog.dependents_steps": (CONSTANT, [[0, 1], [1, 5], [2, 8], [3, 13], [5, 20]]),
    "backlog.harm_guide": (CONSTANT, {"全体": [13, 20], "機能": [5, 8], "表示": [2, 3], "なし": [1, 1]}),
    "backlog.large_min_size": (CONSTANT, None),
    "backlog.large_slot_ratio": (CONSTANT, 0.5),
    "backlog.margin_steps": (CONSTANT, 1),
    "backlog.scale": (CONSTANT, [1, 2, 3, 5, 8, 13, 20]),
    "backlog.size_exponent": (CONSTANT, 0.3),
    "estimate.allocation_minutes": (UNUSED, None),
    "estimate.records_dir": (UNUSED, None),
    "estimate.scale": (CONSTANT, None),
    "glossary.format": (UNUSED, "json"),
    "glossary.max_lines": (INTERNAL, None),
    "review.fixer_sessions": (UNUSED, False),
    "review.limits": (UNUSED, None),  # 5 個のキーを親ごと 1 行にした
}
# 親ごと 1 行にした `review.limits` の下のキー
LIMITS = [f"review.limits.{name}" for name in ("code_rounds", "design_rounds", "extension_rounds", "seconds", "usd")]
EACH_KEY = [*(key for key in TAKEN if key != "review.limits"), *LIMITS]


def test_外したのは全部で_44_個で_分け方の数も設計のとおり() -> None:
    """作り物の行を足す `world` を使わず、配る表だけを見る。"""
    assert {key for key, row in core.gone_keys().items() if row.stops} == TAKEN.keys() and len(EACH_KEY) == 44
    reasons = [reason for reason, _then in TAKEN.values()]
    assert (reasons.count(INTERNAL), reasons.count(CONSTANT)) == (20, 15)


def test_外したキーは_一覧にもスキーマにも文書にも出ない(world: World) -> None:
    shown = {i["key"] for i in world.ndf("settings", "schema")["items"]}
    assert "queue.concurrency" in shown and not {*TAKEN, *EACH_KEY} & {*core.definitions(), *shown}
    page = (identity.ROOT / "docs/contracts/ndf-settings.md").read_text(encoding="utf-8")
    assert "`queue.concurrency`" in page and [key for key in (*TAKEN, *EACH_KEY) if f"`{key}`" in page] == []


@pytest.mark.parametrize("scope", ["repo", "pc"])
@pytest.mark.parametrize("key", TAKEN)
def test_外したキーのどれを書いても止まり_示したコマンドで直すと動く(world: World, key: str, scope: str) -> None:
    found = core.gone_keys()[key].definition
    data: Any = 12
    for name in reversed(found.pointer if scope == "repo" else key.split(".")):
        data = {name: data}
    if scope == "repo":  # 書かないと、消した後の設定がスキーマに合わない
        if key == "instructions.released.source":
            data["released"]["pattern"] = "^v(?P<version>.+)$"
        if found.file == "review.json":
            data["focus"] = []
    path = write_settings(world.root / ".ndf" / found.file if scope == "repo" else world.path(scope), data)
    if path.name == "estimate.json":
        path.write_text(json.dumps(data), encoding="utf-8")  # このファイルのスキーマだけが version を持たない
    why, (reason, then) = world.reason(), TAKEN[key]
    assert f"{key}: 書いてある値は 12。{reason}" in why
    assert ("既定は" not in why) if then is None else (f"外した時点の既定は {json.dumps(then, ensure_ascii=False)}）" in why)
    (left,) = [i for i in world.ndf("settings", "list")["items"] if i["kind"] == "gone-setting"]
    assert left["key"] == key
    if scope == "repo":
        assert "ndf settings migrate" in why
        _migrate(world)
    else:
        assert f"ndf settings unset {key} --scope pc" in why
        world.ndf("settings", "unset", key, "--scope", "pc")
    assert world.runs()


@pytest.mark.parametrize("key", EACH_KEY)
def test_外したキーのどれが残っていても_旧いキーを済みと記録したリポジトリに対応の項目が出る(world: World, key: str) -> None:
    files = {d.file for d in core.definitions().values()}
    top, *below = key.split(".")
    own = f"{top}.json" in files
    data: Any = 12
    for name in reversed(below if own else [top, *below]):
        data = {name: data}
    write_settings(world.root / ".ndf" / (f"{top}.json" if own else core.SHARED_FILE), data)
    write_settings(world.root / ".ndf" / "upgrades.json", {"items": {"old-keys": {"state": "done", "ndf_version": "12.10.0"}}})
    shown = settings_upgrades.run(world.root, None, None, None, None)["items"]
    states = {i["id"]: i["state"] for i in shown if i["kind"] == "upgrade"}
    assert (states["old-keys"], states["gone-keys"]) == ("done", "open")


def test_対応の項目は_44_個を対象にし_ndf_supervisor_が止まったときに打つコマンドを示す() -> None:
    (item,) = [i for i in upgrades.all_items() if i.id == "gone-keys"]
    assert f"設定 {len(EACH_KEY)} 個" in item.steps and item.approval
    for command in (
        "`ndf supervisor --status`",
        "`ndf settings migrate --root <リポジトリ>`",
        "`ndf settings migrate --root <リポジトリ> --apply <差分のハッシュ>`",
        "`ndf settings unset <キー> --scope <スコープ>`",
        "`ndf settings upgrades --root <リポジトリ> --done gone-keys`",
    ):
        assert command in item.steps


@pytest.mark.parametrize("scope", ["repo", "pc"])
def test_止めない外したキーは_書いてあっても動き続け_消す案内だけが出る(world: World, scope: str) -> None:
    left = {"lint_slots": {"max_runs": 1}, "test_slots": {"max_runs": 2, "scoped": True}}
    path = world.root / ".ndf" / "resources.json" if scope == "repo" else world.path(scope)
    write_settings(path, left if scope == "repo" else {"resources": left})
    assert world.runs()
    assert world.ndf("settings", "get", "resources.test_slots.max_runs", "--root", str(world.root))["items"][0]["value"] == 2
    if scope == "repo":
        _migrate(world)
        assert json.loads(path.read_text(encoding="utf-8")) == {"version": 1, "test_slots": {"max_runs": 2}}
    else:
        assert world.ndf("settings", "unset", "resources.lint_slots", "--scope", scope)["items"][0]["changed"] is True
