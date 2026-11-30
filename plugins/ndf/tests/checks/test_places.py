"""規則 places: 保存先のパスを自分で求める形と、保存先の表の行どうしの決まりへの違反を落とす。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ndf.checks import places, run
from ndf.checks.model import Scope, load_rules

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
DOMAINS = "contracts/domains"


def _rows(table: str) -> list[dict]:
    return json.loads((PLUGIN_ROOT / DOMAINS / f"{table}.json").read_text(encoding="utf-8"))["rows"]


def _exempt_modules() -> list[str]:
    params = load_rules()[places.RULE]["params"]
    return sorted({name for key in params for name in params[key]})


@pytest.fixture
def checked(plugin, rules):
    """保存先の表と例外のモジュールを持つプラグインを作り、足したファイルを検査して `(ファイル名, 行)` を返す。"""
    for table in ("locations", "ndf-files"):
        dest = plugin.root / DOMAINS / f"{table}.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(PLUGIN_ROOT / DOMAINS / f"{table}.json", dest)
    for module in _exempt_modules():
        rel = "src/" + module.replace(".", "/")
        if (PLUGIN_ROOT / rel).is_dir():
            plugin.write(f"{rel}/__init__.py", '"""x"""\n')
        else:
            plugin.write(f"{rel}.py", '"""x"""\n')

    def run_check(files: dict[str, str]) -> list[tuple[str, int]]:
        for rel, text in files.items():
            plugin.write(rel, text)
        found = places.check(plugin.scope(), rules)
        assert {f.rule for f in found} <= {places.RULE}
        return [(Path(f.path).name, f.line) for f in found]

    return run_check


@pytest.mark.parametrize(
    "code",
    [
        'facts.value("locations", "worktrees", "path")',
        'facts.value("locations", x, "root")',
        'facts.value("locations", x, col="path")',
        'facts.rows("locations")',
        'facts.row("locations", x)',
        'facts.table("locations")',
        'tables.load("domains/locations.json")',
        "Git(cwd).common_dir()",
        "repo.common_dir()",
        'g.run("rev-parse", "--git-common-dir")',
        'g.run("rev-parse", "--absolute-git-dir")',
        'top / ".ndf" / "new-store"',
        'top / ".ndf/new-store"',
        'Path(top, ".ndf", "new-store")',
        'os.path.join(top, ".ndf", "new-store")',
        'identity.FIXED_WORDS["ndf_settings_dir"] + "/new-store"',
        'top / identity.FIXED_WORDS["ndf_settings_dir"] / "new-store" / name',
        'Path(".worktrees-x") / "a" if x else Path(".ndf") / "new-store"',
        'f".ndf/new-store/{name}"',
        'top / ".ndf" / "backlog"',
        'f"{top}/.ndf/new-store"',
        'str(top) + "/.ndf/new-store"',
        'top.joinpath(".ndf", "new-store")',
        "f\"{top}/{identity.FIXED_WORDS['ndf_settings_dir']}/new-store\"",
        'Git(cwd).toplevel() / ".ndf" / "var"',
        'top / ".ndf" / "tmp" / "x"',
        'top / ".worktrees" / ".ndf"',
        'top / ".cross_refactoring" / "a.json"',
        'top / ".ndf" / "worktree.local.json"',
        'f"{top}/.ndf/var/state"',
        'str(top) + "/.ndf-evidence/"',
        'top.joinpath(".ndf", "var")',
        'os.path.join(top, ".worktrees")',
    ],
)
def test_a_caller_that_works_out_a_path_itself_is_a_finding(checked, code):
    assert checked({"src/ndf/a.py": f'"""doc"""\n\ny = {code}\n'}) == [("a.py", 3)]


@pytest.mark.parametrize(
    "code",
    [
        'facts.value("locations", x, "env")',
        'facts.value("ndf-files", "pace", "path")',
        "places.common_dir(cwd)",
        'places.resolve("ndf-tmp", cwd) / "ndf-deps"',
        'top / ".ndf" / "project.json"',
        'top / ".ndf" / name',
        'f"{top}/.ndf/project.json"',
        'str(top) + "/.ndf/review.json"',
        'top.joinpath(".ndf", "project.json")',
        '".ndf/tmp/x"',
        'Path(".worktrees") / name',
        'top / ".ndf-statusline.lock"',
        '"メインディレクトリの .ndf か review.json がシンボリックリンク"',
        "a / b + len(c)",
    ],
)
def test_listed_paths_and_the_allowed_forms_are_not_findings(checked, code):
    assert checked({"src/ndf/a.py": f'"""doc"""\n\ny = {code}\n'}) == []


def test_docstrings_and_files_outside_the_product_code_are_not_read(checked):
    code = '".ndf/new-store"\n'
    assert checked({"src/ndf/a.py": f'""".ndf/new-store"""\n\n\ndef f():\n    """{code.strip()[1:-1]}"""\n'}) == []
    assert checked({"tests/test_a.py": f"x = {code}"}) == []


def test_exempt_modules_may_read_the_table_and_the_git_directory(checked):
    reading = '"""x"""\n\nfacts.rows("locations")\ny = ".ndf/new-store"\n'
    assert checked({"src/ndf/core/places.py": reading, "src/ndf/checks/spec_model.py": reading}) == []
    assert checked({"src/ndf/adapters/git.py": '"""x"""\n\nGit(cwd).common_dir()\n'}) == []
    # git ディレクトリを読む例外は、表を読む例外ではない
    assert checked({"src/ndf/adapters/git.py": reading}) == [("git.py", 3), ("git.py", 4)]


def test_an_exempt_module_that_does_not_exist_is_a_finding(checked, rules):
    rules[places.RULE]["params"]["git_dir_exempt"].append("ndf.core.no_such_module")
    assert checked({}) == [("rules.json", 1)]


def test_a_plugin_without_the_table_is_not_checked(plugin, rules):
    plugin.write("src/ndf/a.py", 'y = top / ".ndf" / "new-store"\n')
    assert places.check(plugin.scope(), rules) == []


def test_the_current_table_keeps_the_rules_between_rows():
    assert places._table_shape(_rows("locations")) == []
    assert places._table_shape([{"id": "s", "root": "state", "path": "x", "tracked": False}]) == []


_PARENT = {"id": "p", "root": "main", "path": ".ndf/var", "tracked": False, "class": "machine"}
_CHILD = {"id": "c", "root": "main", "path": ".ndf/var/c", "tracked": False, "class": "machine", "ignored_by": "p"}


@pytest.mark.parametrize(
    "rows,bad",
    [
        ([{k: v for k, v in _PARENT.items() if k != "class"}], "p"),
        ([_PARENT, _CHILD | {"ignored_by": "none"}], "c"),
        ([_PARENT, _CHILD, _CHILD | {"id": "d", "path": ".ndf/var/c/d", "ignored_by": "c"}], "d"),
        ([_PARENT | {"tracked": True}, _CHILD], "c"),
        ([_PARENT, _CHILD | {"path": ".ndf/c"}], "c"),
        ([_PARENT | {"root": "state"}], "p"),
    ],
)
def test_a_row_that_breaks_a_rule_between_rows_is_named(rows, bad):
    found = places._table_shape(rows)
    assert len(found) == 1 and found[0].startswith(f"{bad}: ")


def test_a_broken_row_is_a_finding_on_the_table_file(checked, plugin):
    path = plugin.root / DOMAINS / "locations.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["rows"].append({"id": "new", "root": "main", "path": ".ndf/new", "tracked": False})
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    assert [name for name, _ in checked({})] == ["locations.json"]


def test_the_product_code_has_no_findings():
    scope = Scope(PLUGIN_ROOT.parents[1], PLUGIN_ROOT, "ndf")
    found = run.select(scope, load_rules(), [places.RULE])
    assert [(f.path, f.line, f.detail) for f in found] == []


def _table_text(rows: list[dict]) -> str:
    """1 行に 1 つの行を書いた表。表の n 番目の行はファイルの n+1 行目になる。"""
    return '{"rows": [\n' + ",\n".join(json.dumps(row) for row in rows) + "\n]}\n"


def test_a_table_row_finding_points_at_the_line_of_its_id(checked, plugin, rules):
    rows = [
        {"id": "ok", "root": "state", "path": "ok", "tracked": False},
        {"id": "bad", "root": "main", "path": ".ndf/bad", "tracked": False},
        # id をそのまま探せない行は 1 行目を指す
        {"id": "a:b", "root": "main", "path": ".ndf/a", "tracked": False},
    ]
    checked({f"{DOMAINS}/locations.json": _table_text(rows)})
    found = places.check(plugin.scope(), rules)
    reason = "追跡しない行の `class` は shared・machine・scratch のどれか"
    assert [(f.path.rsplit("/", 1)[-1], f.line, f.detail) for f in found] == [
        ("locations.json", 3, f"表の行: bad: {reason}"),
        ("locations.json", 1, f"表の行: a:b: {reason}"),
    ]


_UNLISTED = "保存先の表に行の無いパスを直に書く"
_JOINED = "追跡しない保存先のパスを自分で起点に足す（`ndf.core.places` から引く）"


@pytest.mark.parametrize(
    "code,details",
    [
        ('top / ".ndf" / "local.json"', [_JOINED]),
        ('".ndf/local.json"', []),
        ('top / ".ndf" / "shared.json"', []),
        # ファイルの行の末尾の `/` は除いて当てる
        ('top / ".ndf" / "kept"', []),
        # 保存先の表に無い行を指すファイルの行は数えない
        ('top / ".ndf" / "orphan.json"', [_UNLISTED]),
        # 同じパスのファイルの行は、後の行の `tracked` を使う
        ('top / ".ndf" / "twice.json"', []),
    ],
)
def test_file_rows_are_joined_to_the_path_of_their_location(checked, plugin, rules, code, details):
    locations = [{"id": "settings", "root": "repo", "path": ".ndf", "tracked": True}]
    files = [
        {"location": "settings", "path": "local.json", "tracked": False},
        {"location": "settings", "path": "shared.json", "tracked": True},
        {"location": "settings", "path": "kept/", "tracked": True},
        {"location": "nowhere", "path": "orphan.json", "tracked": False},
        {"location": "settings", "path": "twice.json", "tracked": False},
        {"location": "settings", "path": "twice.json", "tracked": True},
    ]
    checked(
        {
            f"{DOMAINS}/locations.json": _table_text(locations),
            f"{DOMAINS}/ndf-files.json": _table_text(files),
            "src/ndf/a.py": f"y = {code}\n",
        }
    )
    assert [f.detail for f in places.check(plugin.scope(), rules)] == details


def test_a_plugin_without_the_file_table_lists_no_files(checked, plugin, rules):
    (plugin.root / DOMAINS / "ndf-files.json").unlink()
    assert checked({"src/ndf/a.py": 'y = top / ".ndf" / "project.json"\n'}) == [("a.py", 1)]
