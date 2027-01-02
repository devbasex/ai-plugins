from __future__ import annotations

import pytest

from ndf.testing import weight

PYTEST = {"name": "pytest", "runner": "pytest", "command": "uv run --frozen --project . pytest . -q -n 4"}
VITEST = {"name": "factory", "runner": "vitest", "command": "npm --prefix factory run check"}
LINT = {"name": "lint", "runner": "ruff", "kind": "lint", "command": "ruff check ."}
SUITES = [PYTEST, VITEST, LINT]


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("uv run --frozen --project . pytest . -q -n 4", "whole"),  # 設定の command と一致
        ("cd sub && npm --prefix factory run check", "whole"),  # 最後の単純コマンドが一致
        ("python3 -m pytest a.py -n 3", "scope"),  # 並列の指定
        ("timeout 600 pytest tests/x.py --numprocesses=2 2>&1 | tail", "scope"),
        ("uv run pytest -q", "whole"),  # 対象が無い
        ("/usr/bin/env FOO=1 pytest .", "whole"),
        ("npx vitest", "whole"),
        ("pytest tests/test_a.py -q", None),  # 並列の指定の無い 1 ファイル
        ("grep pytest .", None),  # コマンドの位置に無い
        ("echo pytest -n 4", None),
        ("ruff check .", None),  # lint は数えない
        ("pytest 'unbalanced", None),  # 読めない文字列は重くない
    ],
)
def test_classify(command, kind):
    assert weight.classify(command, SUITES) == kind


@pytest.mark.parametrize(
    ("command", "kind", "scoped_kind"),
    [
        # サブコマンドは対象でない: 対象の指定が無ければ、scoped によらず全体（#7407）
        ("npx vitest run", "whole", "whole"),
        ("npx vitest run --shard=1/3", "whole", "whole"),
        ("vitest --reporter dot run", "whole", "whole"),
        ("npx playwright test --project chromium", "whole", "whole"),
        # 対象の指定があれば範囲テスト
        ("npx vitest run a.test.ts", None, "scope"),
        ("vitest run --project unit src/a.test.ts", None, "scope"),
        ("vitest run run", None, "scope"),  # 2 つ目の語は絞り込みの語
        ("npx playwright test e2e/a.spec.ts", None, "scope"),
        # サブコマンドを持たない実行器では、同じ綴りの語も対象
        ("pytest test", None, "scope"),  # フォルダーかを確かめる関数を渡さなければ、名前だけでは決めない
    ],
)
def test_runner_subcommand_is_not_a_target(command, kind, scoped_kind):
    suites = [{"runner": "vitest"}, {"runner": "playwright"}, {"runner": "pytest"}]
    assert weight.classify(command, suites) == kind
    assert weight.classify(command, suites, scoped=True) == scoped_kind


def test_word_list_is_read_as_one_command():
    assert weight.classify(["python", "-m", "pytest", "-n", "2", "a.py"], SUITES) is not None
    assert weight.classify(["pytest", "a.py"], SUITES) is None


def test_no_ndf_settings_means_not_heavy():
    assert weight.classify("pytest . -n 8", []) is None


def test_split_commands_drops_redirects_and_separators():
    assert weight.split_commands("a b > out.txt 2>&1; c && d | e\nf") == [["a", "b"], ["c"], ["d"], ["e"], ["f"]]


# --- 現状固定テスト（split_commands: リダイレクト・記述子の番号・区切り・引用・読めない文字列） ---


@pytest.mark.parametrize(
    ("text", "commands"),
    [
        ("", []),
        ("a>b", [["a"]]),  # 空白の無いリダイレクトも先の語ごと読み飛ばす
        ("a>", [["a"]]),
        ("a 2>err.txt b", [["a", "b"]]),
        ("a 2 > f", [["a"]]),  # 離れた番号も、次がリダイレクトなら記述子として読み飛ばす
        ("a 1>&2 b", [["a", "b"]]),
        ("a &> log b", [["a", "b"]]),
        ("a >| f b", [["a", "b"]]),
        ("a >>f b", [["a", "b"]]),
        ("a <> f b", [["a", "b"]]),
        ("a <<< 'x' b", [["a", "b"]]),
        ("a & b", [["a"], ["b"]]),
        ("a |& b", [["a"], ["b"]]),
        ("x;;y", [["x"], ["y"]]),
        ("(a; b)", [["a"], ["b"]]),
        ("a\n\nb", [["a"], ["b"]]),  # 空のコマンドは残さない
        ("a ';' b", [["a"], ["b"]]),  # 引用した区切りも区切りとして読む（今の振る舞い）
        ("a 'b c' \"d\"", [["a", "b c", "d"]]),
        ("a\tb\r c", [["a", "b", "c"]]),
        ("FOO=1 a", [["FOO=1", "a"]]),
        ("a # c", [["a"]]),  # コメントは読まない
        ("echo 'x", []),  # 閉じない引用は読めない
    ],
)
def test_split_commands_current_behavior(text, commands):
    assert weight.split_commands(text) == commands


# --- 現状固定テスト（classify に語の並びを渡す: 設定の一致・runner の無い suite・並列・対象・suite の順） ---

DECLARED = [{"runner": "pytest", "command": "pytest tests/a.py -q"}, {"runner": "vitest", "command": "cd x && vitest run"}]
RUNNERS = [{"runner": "pytest"}, {"runner": "vitest"}]


@pytest.mark.parametrize(
    ("words", "suites", "kind"),
    [
        (["pytest", "tests/a.py", "-q"], DECLARED, "whole"),  # 設定の command と語の並びが一致
        (["vitest", "run"], DECLARED, "whole"),  # 設定の最後の単純コマンドと一致
        (["cd", "x"], DECLARED, None),  # 最後でない単純コマンドは一致に数えない
        (["pytest", "b.py"], DECLARED, None),
        (["pytest", "-n", "2", "b.py"], DECLARED, "scope"),
        (["pytest", "--jobs", "3"], DECLARED, "scope"),
        (["pytest", "-n4"], DECLARED, "scope"),
        (["make", "-j8", "test"], [{"runner": "make"}], "scope"),  # -j へ数を続けた形も -j 8 と同じ
        (["make", "-jx", "out/test"], [{"runner": "make"}], "scope"),  # -jx は並列の指定でない。拡張子の無いパスはフォルダーと読む
        (["pytest", "--numprocesses=2", "a"], DECLARED, "scope"),
        (["pytest", "--maxWorkers=2"], DECLARED, "scope"),
        (["pytest", "-j"], DECLARED, "scope"),
        (["pytest", "-n", "4", "."], RUNNERS, "scope"),  # 並列の指定は対象より先に見る
        (["pytest"], DECLARED, "whole"),  # 対象が無い
        (["pytest", "."], DECLARED, "whole"),
        (["pytest", "-x=1"], DECLARED, "whole"),  # = を含む語は対象でない
        (["pytest", ".", "-k", "x"], DECLARED, "whole"),  # パスに見えない選択肢の値は対象に数えない
        (["pytest", "--tb", "short"], RUNNERS, "whole"),
        (["pytest", "-x", "tests/a.py"], RUNNERS, None),  # パスに見える語は選択肢の後でも対象
        (["pytest", "-q", "a.py::t"], RUNNERS, None),
        (["/usr/bin/pytest", "."], RUNNERS, "whole"),
        (["npx", "vitest"], RUNNERS, "whole"),  # 先の suite が外れても次の suite を見る
        (["vitest", "a.ts"], RUNNERS, None),
        (["pytest", "a.py", "b.py"], [{"runner": "vitest"}, {"runner": "pytest"}], None),
        (["make", "pytest"], RUNNERS, None),
        (["A=1", "B=2"], RUNNERS, None),
        ([], [{"runner": "pytest"}, {"command": ""}], None),
        (["pytest", "a"], [{"runner": None}, {"runner": ""}, {"runner": 3}, {"runner": "pytest"}], None),  # 文字列でない runner は飛ばす
        (["pytest", "a"], [{"runner": "pytest"}, {"runner": "pytest", "command": "pytest a"}], "whole"),  # 設定の一致を runner より先に見る
        (["x"], [{"command": "x"}], "whole"),  # runner が無くても設定の一致は数える
        (["x", "a"], [{"command": "'unb"}], None),  # 読めない設定は一致しない
    ],
)
def test_classify_word_list_current_behavior(words, suites, kind):
    assert weight.classify(words, suites) == kind


# --- 現状固定テスト（I-010: _targets をステップに分ける前に、並列の指定の値と選択肢の値の読み飛ばしを記録する） ---


@pytest.mark.parametrize(
    ("args", "targets"),
    [
        (["-n", "4", "."], ["."]),
        (["--tb", "-n", "4", "short"], []),  # 並列の指定とその値は、直前の選択肢の値の待ちを切らない
        (["-n"], []),
        (["-n", "-n", "x"], ["x"]),  # 並列の指定の直後の語は、並列の指定でも値として読み飛ばす
        (["--jobs", "3", "b"], ["b"]),
        (["--tb", "short", "a"], ["a"]),
        (["-q", "b", "c"], ["c"]),  # 選択肢の直後のパスに見えない語は値
        (["-k", "a.py"], ["a.py"]),  # パスに見える語は選択肢の直後でも対象
        (["-x=1", "b"], ["b"]),  # = を含む選択肢は値を待たない
        (["K=V", "b"], ["b"]),
        ([], []),
    ],
)
def test_targets_current_behavior(args, targets):
    assert weight._targets(args) == targets


@pytest.mark.parametrize("args", [["--parallel", "tests/Unit/ATest.php"], ["tests/Unit/ATest.php", "--parallel"]])
def test_file_next_to_parallel_is_a_target_and_judged_the_same(args):
    """`--parallel` は値を取らないので、直後のファイルも対象に数える（#8240）。"""
    assert weight._targets(args) == ["tests/Unit/ATest.php"]
    assert weight.classify(["php", "artisan", "test", *args], [{"runner": "phpunit"}]) == "scope"


@pytest.mark.parametrize("flag", ["-n", "--numprocesses", "-j", "--jobs", "--maxWorkers", "--parallel"])
def test_number_after_a_parallel_flag_is_not_a_target(flag):
    assert weight._targets([flag, "2", "tests/a.py"]) == ["tests/a.py"]
    assert weight._targets(["tests/a.py", flag, "2"]) == ["tests/a.py"]


def test_split_commands_drops_the_redirect_targets():
    text = "pytest -q > /w/r.txt; cat < in.txt >> out"
    assert weight.split_commands(text) == [["pytest", "-q"], ["cat"]]


# --- 静的解析（#6714） ---

TYPECHECK = {"name": "typecheck", "runner": "tsc", "kind": "lint", "command": "npm run typecheck"}


@pytest.mark.parametrize(
    ("command", "lint"),
    [
        ("npm run typecheck", True),
        ("npx tsc --noEmit -p .", True),
        ("npm run typecheck -w apps/web", True),
        ("npm --prefix apps/web run typecheck", True),  # 間に語が入っても、順が同じなら同じスクリプト
        ("cd apps/web && CI=1 npm run typecheck 2>&1 | tail -20", True),
        ("npm run lint", False),
        ("npm install", False),
        ("npx vitest run a.test.ts", False),
        ("grep tsc package.json", False),
    ],
)
def test_lint_is_recognized_by_its_command_words_and_runner(command, lint):
    assert weight.is_lint(command, [TYPECHECK]) is lint


def test_lint_whose_runner_is_a_launcher_is_recognized_by_its_command_only():
    suite = {**TYPECHECK, "runner": "npm", "command": "CI=1 npm run typecheck"}
    assert weight.is_lint("npm run typecheck", [suite])
    assert not weight.is_lint("npm install", [suite])


# --- PHP の打ち方（#7736） ---

PHPUNIT = {"name": "unit", "runner": "phpunit", "command": "docker compose exec -T app ./vendor/bin/phpunit"}
PHPSTAN = {"name": "stan", "runner": "phpstan", "kind": "lint", "command": "docker compose exec -T app ./vendor/bin/phpstan analyse"}


@pytest.mark.parametrize(
    ("command", "kind", "scoped_kind"),
    [
        ("php vendor/bin/phpunit", "whole", "whole"),
        ("php -d memory_limit=1G vendor/bin/phpunit tests/ATest.php", None, "scope"),
        ("php artisan test", "whole", "whole"),
        ("./artisan test", "whole", "whole"),
        ("docker compose exec -T app php artisan test", "whole", "whole"),
        ("php artisan --env=testing test --parallel", "scope", "scope"),
        ("php artisan test tests/Feature/ATest.php", None, "scope"),
        ("php artisan migrate", None, None),
        ("php artisan make:test ATest", None, None),
        ("docker compose exec -T app php artisan migrate", None, None),
        ("php -v", None, None),
    ],
)
def test_php_and_artisan_run_the_phpunit_suite(command, kind, scoped_kind):
    assert weight.classify(command, [PHPUNIT]) == kind
    assert weight.classify(command, [PHPUNIT], scoped=True) == scoped_kind


def test_artisan_test_is_heavy_only_with_a_phpunit_suite():
    assert weight.classify("php artisan test", SUITES, scoped=True) is None


@pytest.mark.parametrize(
    ("command", "lint"),
    [
        ("php vendor/bin/phpstan analyse", True),
        ("php -d memory_limit=1G vendor/bin/phpstan analyse", True),
        ("composer stan", True),
        ("composer check", True),
        ("composer test", False),
        ("composer install", False),
        ("php artisan migrate", False),
    ],
)
def test_php_and_composer_run_the_phpstan_suite(command, lint):
    assert weight.is_lint(command, [PHPSTAN], scripts=_composer_scripts) is lint


def _composer_scripts(directory):
    """composer.json のあるディレクトリごとの scripts。"""
    return {
        ".": {
            "test": "vendor/bin/phpunit",
            "laravel": ["@php artisan config:clear --ansi", "@php artisan test"],
            "stan": "@php vendor/bin/phpstan analyse",
            "check": ["@stan", "@composer test"],
            "fixed": "phpunit @no_additional_args",
            "loop": ["@loop", "echo done"],
            "format": "pint",
            "broken": {"not": "a script"},
            "post-install-cmd": ["Vendor\\Class::method", 3],
        },
        "api": {"unit": "phpunit"},
    }.get(directory, {})


@pytest.mark.parametrize(
    ("command", "kind", "scoped_kind"),
    [
        ("composer test", "whole", "whole"),
        ("composer laravel", "whole", "whole"),
        ("composer check", "whole", "whole"),  # ほかの scripts を呼ぶ
        ("composer run-script test", "whole", "whole"),
        ("docker compose exec -T app composer test", "whole", "whole"),
        ("composer test -- tests/ATest.php", None, "scope"),  # 後ろの語は scripts のコマンドへ渡る
        ("composer fixed -- tests/ATest.php", "whole", "whole"),
        ("cd api && composer unit", "whole", "whole"),  # scripts は打つディレクトリの composer.json から読む
        ("composer -d api unit", "whole", "whole"),
        ("composer --working-dir=api unit", "whole", "whole"),
        ("composer unit", None, None),
        ("composer install", None, None),
        ("composer require --dev phpunit/phpunit", None, None),
        ("composer format", None, None),
        ("composer broken", None, None),
        ("composer post-install-cmd", None, None),
        ("composer loop", None, None),
        ("composer", None, None),
    ],
)
def test_composer_script_is_judged_by_its_contents(command, kind, scoped_kind):
    assert weight.classify(command, [PHPUNIT], scripts=_composer_scripts) == kind
    assert weight.classify(command, [PHPUNIT], scoped=True, scripts=_composer_scripts) == scoped_kind


# --- フォルダーと、ファイルの数（#7784） ---


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("npx vitest run apps/web/test infra/test a.test.ts", "scope"),  # 起きたことの形
        ("docker compose exec -T app pytest backend/tests", "scope"),  # 外から確かめられないパス
        ("pytest tests", "scope"),  # パスに見えない名前も、フォルダーがあれば当たる
        ("cd sub && pytest unit", "scope"),  # 移動先から見る
        ("pytest unit", None),
        ("pytest tests/v1.2 -q", "scope"),
        ("pytest a.b/", "scope"),
        ("vitest run 'src/*.test.ts'", "scope"),
        ("vitest run --root apps/web", "scope"),  # 対象を絞っていない
        # ファイルだけなら待たない
        ("vitest run apps/web/test/a.test.ts:12 b.test.ts", None),
        ("vitest run --root apps/web src/a.test.ts", None),
        ("vitest run a.test.ts -t 'GET /users'", None),
        ("pytest -c sub/pyproject.toml --rootdir sub sub/test_a.py", None),
        ("pytest 'tests/test_a.py::test_b[x/y]'", None),
        ("phpunit --filter ATest::testB tests/ATest.php", None),
    ],
)
def test_folder_target_is_heavy_and_file_targets_are_not(command, kind):
    folders = {"tests", "sub", "sub/unit"}.__contains__
    suites = [{"runner": "vitest"}, {"runner": "pytest"}, {"runner": "phpunit"}]
    assert weight.classify(command, suites, folders=folders) == kind


@pytest.mark.parametrize("runner", ["vitest run", "pytest"])
def test_files_over_the_limit_are_heavy(runner):
    suites = [{"runner": "vitest"}, {"runner": "pytest"}]
    files = [f"tests/a{i}.py" for i in range(weight.LIGHT_FILES + 1)]
    assert weight.classify(f"{runner} {' '.join(files[:-1])}", suites) is None
    assert weight.classify(f"{runner} {' '.join(files)}", suites) == "scope"
    # 同じファイルの中のテストは、`::` で挙げればいくつでも 1 つ。行の番号で挙げれば別々に数える
    assert weight.classify(f"{runner} {' '.join(f'a.py::t{i}' for i in range(9))}", suites) is None
    assert weight.classify(f"{runner} {' '.join(f'a.test.ts:{i}' for i in range(9))}", suites) == "scope"


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("docker compose exec -T app pytest tests", "scope"),
        ("docker compose exec -T app vitest run src", "scope"),
        ("docker compose exec -T app pytest tests/", "scope"),
        ("docker compose exec -T app pytest tests/unit", "scope"),
        ("docker compose exec -T app pytest tests/test_a.py", None),
        ("FOO=1 timeout -k 5 60 podman exec app pytest tests", "scope"),  # ラッパーの後ろのコンテナの実行系
        ("docker compose exec -T app composer test -- tests", "scope"),  # scripts の中身もコンテナの中で動く
        ("docker compose exec -T app composer test -- tests/ATest.php", None),
        # 選択肢の値はフォルダーと読まない
        ("docker compose exec -T app pytest -k name tests/test_a.py", None),
        ("docker compose exec -T app pytest tests/test_a.py --tb short", None),
        ("docker compose exec -T app vitest run a.test.ts -t name", None),
        ("docker compose exec -T app npm run dev", None),  # 起動の語の後ろの名前は対象でない
        # コンテナを使わない起動では、名前だけの語をフォルダーと読まない
        ("pytest tests", None),
        ("uv run --project docker pytest tests", None),
        ("timeout 60 pytest docker", None),
        ("composer test -- tests", None),
    ],
)
def test_bare_folder_name_is_heavy_only_in_a_container(command, kind):
    suites = [{"runner": "vitest"}, {"runner": "pytest"}, {"runner": "phpunit"}, {"runner": "npm"}]
    assert weight.classify(command, suites, scripts=_composer_scripts, folders=lambda path: False) == kind


def test_npm_script_named_like_a_folder_is_not_a_folder_target():
    assert weight.classify("npm run dev", [{"runner": "npm"}], folders=lambda path: True) is None


# --- 設定の `command` の後ろに引数を足したコマンド（#8106） ---

SCRIPTED = {"name": "script", "command": "cd app && ./check.sh all"}


@pytest.mark.parametrize(
    ("command", "kind", "scoped_kind"),
    [
        ("cd app && ./check.sh all --durations=30", "whole", "whole"),
        ("./check.sh all --durations 30 2>&1 | tail", "whole", "whole"),
        (["./check.sh", "all", "-x"], "whole", "whole"),
        ("./check.sh all -n 4", "scope", "scope"),
        ("./check.sh all tests/unit/", "scope", "scope"),  # フォルダー
        ("./check.sh all tests/a.py", None, "scope"),  # 4 つまでのファイルに絞れば軽い
        ("./check.sh all a.py b.py c.py d.py e.py", "scope", "scope"),
        ("./check.sh", None, None),  # 設定のコマンドより短い
        ("./check.sh fast --durations=30", None, None),
        ("echo ./check.sh all --durations=30", None, None),
    ],
)
def test_arguments_added_to_the_declared_command(command, kind, scoped_kind):
    assert weight.classify(command, [SCRIPTED]) == kind
    assert weight.classify(command, [SCRIPTED], scoped=True) == scoped_kind


# --- 足した語がファイル名の形でなければ、対象を絞ったとみなさない（#8140） ---

NPM = {"name": "npm", "runner": "npm", "command": "npm test"}


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("./check.sh all fast", "scope"),
        ("./check.sh all a b c d", "scope"),
        ("./check.sh all tests/a.py fast", "scope"),  # 1 つでも違えば待つ
        ("./check.sh all tests/a.py -- fast", "scope"),  # `--` は値を取らない
        ("./check.sh all tests/a.py::test_b --tb short", None),  # 選択肢とその値は対象に数えない
        ("npm test unit", "scope"),  # `runner` と `command` の両方に当たる
        ("npm test src/a.test.ts", None),
        ("npm test -- src/a.test.ts", None),
        ("npm run dev", None),  # `runner` だけに当たる
    ],
)
def test_words_added_to_the_declared_command_must_all_be_file_names(command, kind):
    assert weight.classify(command, [SCRIPTED, NPM]) == kind


# --- 行末のコメントと、前に付けた環境変数の代入・ラッパー（#8152） ---


@pytest.mark.parametrize(
    ("text", "commands"),
    [
        ("a # x\nb", [["a"], ["b"]]),  # コメントは改行の手前で終わる
        ("# it's\na;# x\nb", [["a"], ["b"]]),  # コメントの中の引用符は読まない。区切りの直後の `#` もコメント
        ('a \'# b\' "c \\" # d" e', [["a", "# b", 'c " # d', "e"]]),
        ("a#b 'c'#d \\#e \\ #f", [["a#b", "c#d", "#e", " #f"]]),
    ],
)
def test_comment_starts_only_at_the_head_of_a_word_and_ends_before_the_newline(text, commands):
    assert weight.split_commands(text) == commands


@pytest.mark.parametrize("command", ["pytest tests/a.py # x\n./b.sh", "pytest tests/a.py\n./b.sh"])
def test_heavy_command_on_the_next_line_is_heavy(command):
    suites = [{"runner": "vitest", "command": "./b.sh"}, {"runner": "pytest", "command": "pytest"}]
    assert weight.classify(command, suites) == "whole"


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("CI=1 npm test", "whole"),
        ("CI=1 npm test unit", "scope"),
        ("timeout 60 npm test unit", "scope"),
        ("npm test unit", "scope"),
        ("CI=1 timeout -k 5 60 env A=1 npm test", "whole"),
        ("CI=1 npm test src/a.test.ts", None),
        ("timeout 60 npm test src/a.test.ts", None),
        ("CI=1 npm install", None),
        ("CI=1 echo npm test", None),
        ("CI=1", None),
    ],
)
def test_declared_command_is_found_after_assignments_and_wrappers(command, kind):
    assert weight.classify(command, [{"runner": "vitest", "command": "npm test"}]) == kind


def test_declared_command_that_has_its_own_assignment_is_found():
    suites = [{"runner": "vitest", "command": "CI=1 npm test"}]
    assert weight.classify("CI=1 npm test unit", suites) == "scope"
    assert weight.classify("A=1 CI=1 npm test unit", suites) == "scope"
