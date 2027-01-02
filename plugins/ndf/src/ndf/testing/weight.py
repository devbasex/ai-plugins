"""重い処理の判定（#2711 の決定 4）。ファイルもプロセスも触らない純粋な関数だけを置く。

判定は設定（`.ndf/project.json` の `test.suites`）の `runner` と `command` だけを照らし、テストの実行器かを一覧で決めない。
持つのは並列の指定の語の表、コマンドの位置を探すときに読み飛ばすラッパーの表、対象と取り違えるサブコマンドの表、
実行器を中で呼ぶコマンドの表、値がパスに見える選択肢の表だけである。`composer.json` の `scripts` とフォルダーの有無は、
呼び手が渡す読み手（`ScriptReader`・`FolderCheck`）から受け取る。
hook の `strict` がラッパーの表を読むため、標準ライブラリだけを読む（`contracts/hooks/imports.json` の `stdlib_only`）。
"""

from __future__ import annotations

import itertools
import re
import shlex
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import PurePosixPath

# 並列の指定の語（この表を持つのはこのモジュールだけ）
PARALLEL_FLAGS = ("-n", "--numprocesses", "-j", "--jobs", "--parallel", "--maxWorkers")
# 直後の語を必ず値に取るもの。`--parallel` は値を取らない実行器（`php artisan test`）があるので、ほかの選択肢と同じに読む（#8240）
_PARALLEL_VALUE_FLAGS = tuple(flag for flag in PARALLEL_FLAGS if flag != "--parallel")
_SHORT_PARALLEL_FLAGS = tuple(flag for flag in PARALLEL_FLAGS if not flag.startswith("--"))
# 後ろの語へコマンドの位置を渡すラッパーと起動の語
WRAPPERS = frozenset({"env", "timeout", "nice", "nohup", "time", "exec", "command", "stdbuf", "ionice", "xargs"})
# コンテナの実行系の既定のコマンド（`ndf.domains.worktree.container` もこの値を使う）
DOCKER = "docker"
# コンテナの中で打つ語（`docker compose run … <runner>`）も、後ろの語へコマンドの位置を渡す（#6374）
CONTAINER_LAUNCHERS = frozenset({DOCKER, "docker-compose", "podman"})
LAUNCHERS = (
    frozenset({"uv", "uvx", "python", "python3", "php", "npx", "pnpm", "yarn", "npm", "bunx", "poetry", "pipx"}) | CONTAINER_LAUNCHERS
)
# テストを流すサブコマンド（実行器 → 語）。対象の語に数えない（`vitest run` は対象の指定の無い全体の実行。#7407）
RUN_SUBCOMMANDS = {"vitest": "run", "playwright": "test"}
# 実行器を中で呼ぶコマンドとサブコマンド（実行器 → 語。`php artisan test` は phpunit を流す。#7736）
RUNNER_FRONTS = {"phpunit": ("artisan", "test")}
# `composer <名前>` は `composer.json` の `scripts` の中身で見分ける（#7736）。起動の語に入れると `composer require phpunit/phpunit` まで当たる
COMPOSER = "composer"
_COMPOSER_RUN = frozenset({"run", "run-script"})
_COMPOSER_DIRECTORY = ("-d", "--working-dir")
# scripts の中で、後ろの語をコマンドへ渡すかを決めるマーカー
_NO_ADDITIONAL_ARGS = "@no_additional_args"
_ADDITIONAL_ARGS = "@additional_args"
# コマンドを打つ場所から見たディレクトリを受け、その `composer.json` の `scripts`（無ければ空）を返す
ScriptReader = Callable[[str], Mapping[str, object]]
# コマンドを打つ場所から見たパスを受け、フォルダーがあるかを返す
FolderCheck = Callable[[str], bool]
# 値がパスに見えても、流すテストの指定ではない選択肢（`vitest run --root apps/web a.test.ts` の `apps/web`。#7784）
_VALUE_FLAGS = (
    *("-c", "--config", "--configuration", "-r", "--root", "--rootdir", "--rootDir", "--dir", "--confcutdir", "--basetemp", "--project"),
    *("--cov", "--coverage-html", "--ignore", "--exclude", "-W", "-k", "-t", "--testNamePattern", "-g", "--grep"),
)
# 順番を待たせずに流すファイルの数の上限。根拠は docs/ndf/fragments/detail/ci/06323-7784.md
LIGHT_FILES = 4
# 1 語で何本ものファイルを指す書き方の文字と、ファイルの名前（拡張子があり、後ろに行の番号が付いてもよい）
_GLOB = re.compile(r"[*?{]")
_FILE_NAME = re.compile(r".*\.[A-Za-z]\w*(:\d+)*")
# シェルの区切り（単純コマンドの境）とリダイレクトを作る文字
_SEPARATOR_CHARS = frozenset(";&|()\n")
_REDIRECT_CHARS = frozenset("<>&|")
# シェルの状態を変えるか文字を出すだけで、すぐ終わるコマンド（重いコマンドと一緒に待っても困らず、`cd` などは分けると意味が変わる）
SHELL_ONLY = frozenset(
    {"cd", "pushd", "popd", "export", "unset", "set", "shopt", "source", ".", "ulimit", "umask", "echo", "printf", "true", ":"}
)

# ヒアドキュメントの始まりから終わりの語の行まで（3 つ目の組は、始まりの行の残り）
_HEREDOC = re.compile(r"""(?<!<)<<-?[ \t]*(['"]?)(\w+)\1([^\n]*)\n.*?^\t*\2$""", re.DOTALL | re.MULTILINE)

# 引用と `\` を含む語の部品と、語（2 文字目からは `#` も入る）か、語の先頭の `#` から改行の手前までのコメント
_WORD_PART = r"""\\[^\n]|'[^']*'|"(?:\\.|[^"\\])*"|[^\s;&|()<>\\'"#]"""
WORD_OR_COMMENT = re.compile(rf"((?:{_WORD_PART})(?:{_WORD_PART}|#)*)|#[^\n]*", re.DOTALL)

WHOLE = "whole"
SCOPE = "scope"


def _tokens(text: str) -> list[str] | None:
    # `shlex` のコメントの扱いは、行末の改行と、語の途中の `#` の後ろまで捨てるので使わない（#8152）
    text = WORD_OR_COMMENT.sub(r"\1", text)
    lexer = shlex.shlex(text, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:  # noqa: NDF401 利用者の入力: 閉じない引用符のコマンドは語に分けられない
        return None


def split_commands(text: str) -> list[list[str]]:
    """シェルのコマンドの文字列を単純コマンドの語の並びへ分ける。読めない文字列は空の一覧を返す。"""
    tokens = _tokens(text)
    return _group_tokens(tokens) if tokens is not None else []


def commands_before(text: str, is_heavy: Callable[[str], bool]) -> list[list[str]]:
    """重い単純コマンドより前にあり、分けて打てる単純コマンド（#7737）。重いものが無ければ空。

    重いコマンドとパイプでつながるもの（出力を渡す）と、シェルの状態を変えるか文字を出すだけのもの（`SHELL_ONLY`・変数の代入）は除く。
    ヒアドキュメントの中身はコマンドとして読まない。中身を見分けられない `<<` が残れば空を返す。
    `is_heavy` には、`composer <名前>` を移動先の `composer.json` で見分けられるよう、前に並ぶ `cd` を付けた 1 つの単純コマンドを渡す。
    """
    text = _HEREDOC.sub(r"\3", text)
    before: list[list[str]] = []
    moves: list[list[str]] = []
    for pipeline in [] if "<<" in text else _split_pipelines(text):
        if any(is_heavy(" && ".join(map(shlex.join, [*moves, words]))) for words in pipeline):
            return before
        moves += [words for words in pipeline if words[0] == "cd"]
        before += [words for words in pipeline if not _is_shell_only(words)]
    return []


def _is_shell_only(words: Sequence[str]) -> bool:
    """シェルの状態を変えるか文字を出すだけの単純コマンド（`SHELL_ONLY`・変数の代入）か。"""
    return words[0] in SHELL_ONLY or all("=" in word for word in words)


def only_tests(text: str, is_test: Callable[[str], bool]) -> bool:
    """テストがあり、ほかの単純コマンドが、`_is_shell_only` のものと、テストの出力をパイプで受けるものだけか（#8140）。

    `is_test` には、`commands_before` の `is_heavy` と同じく、前に並ぶ `cd` を付けた 1 つの単純コマンドを渡す。
    """
    moves: list[list[str]] = []
    found = passes_output = False  # passes_output: 直前の単純コマンドが、テストの出力を渡すか
    for words, piped in _piped_commands(text):
        if is_test(" && ".join(map(shlex.join, [*moves, words]))):
            found = passes_output = True
        elif not (piped and passes_output):
            if not _is_shell_only(words):
                return False
            passes_output = False
            moves += [words] if words[0] == "cd" else []
    return found


def _piped_commands(text: str) -> Iterator[tuple[list[str], bool]]:
    """単純コマンドを、前のコマンド（`( … )` の組を含む）の出力をパイプで受けるかと組にして順に返す。"""
    tokens = _tokens(text)
    if tokens is None:
        return
    separators = ""
    for is_separator, group in itertools.groupby(tokens, lambda token: set(token) <= _SEPARATOR_CHARS):
        if is_separator:
            separators = "".join(group).strip("()\n")
            continue
        for words in _group_tokens(list(group)):
            yield words, separators in ("|", "|&")


def _split_pipelines(text: str) -> list[list[list[str]]]:
    """コマンドの文字列を、パイプでつながる単純コマンドの組へ分ける。"""
    tokens = _tokens(text)
    if tokens is None:
        return []
    chunks: list[list[str]] = [[]]
    for token in tokens:
        if set(token) <= _SEPARATOR_CHARS and token.strip("\n") not in ("|", "|&"):
            chunks.append([])
        else:
            chunks[-1].append(token)
    return [group for group in map(_group_tokens, chunks) if group]


def _group_tokens(tokens: list[str]) -> list[list[str]]:
    """字句の並びを、区切りで単純コマンドへ分ける。リダイレクトとその先の語・記述子の番号は除く。"""
    commands: list[list[str]] = [[]]
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if _is_redirect(token):
            i += 2  # リダイレクトとその先の語を読み飛ばす
            continue
        if token.isdigit() and i + 1 < len(tokens) and _is_redirect(tokens[i + 1]):
            i += 1  # `2>&1` の記述子の番号
            continue
        if set(token) <= _SEPARATOR_CHARS:
            commands.append([])
        else:
            commands[-1].append(token)
        i += 1
    return [c for c in commands if c]


def _is_redirect(token: str) -> bool:
    return ("<" in token or ">" in token) and set(token) <= _REDIRECT_CHARS


def _basename(word: str) -> str:
    return PurePosixPath(word).name


def _after_assignments(words: Sequence[str]) -> int:
    """先頭に並ぶ環境変数の代入の次の語の添字。"""
    return next((i for i, word in enumerate(words) if "=" not in word or word.startswith("-")), len(words))


def runner_position(words: Sequence[str], runner: str) -> int | None:
    """`runner` がコマンドの位置にある語の添字。無ければ None。

    コマンドの位置は、先頭の語（環境変数の代入を除く）か、先頭がラッパーか起動の語のときはその後ろの語のうち
    パスの最後の要素が `runner` と一致する最初の語である。
    """
    i = _after_assignments(words)
    if i >= len(words):
        return None
    if _basename(words[i]) == runner:
        return i
    if _basename(words[i]) not in WRAPPERS | LAUNCHERS:
        return None
    for j in range(i + 1, len(words)):
        if _basename(words[j]) == runner:
            return j
    return None


def is_container(words: Sequence[str]) -> bool:
    """コンテナの実行系で起動するコマンドか。先頭の語（環境変数の代入と、ラッパーとその選択肢・数の値を除く）で見る。"""
    for word in words:
        name = _basename(word)
        if name in CONTAINER_LAUNCHERS:
            return True
        if not (name in WRAPPERS or "=" in word or word.startswith("-") or word[:1].isdigit()):
            return False
    return False


def has_container(command: str | Sequence[str]) -> bool:
    """コンテナの実行系で起動する単純コマンドがあるか。"""
    return any(is_container(words) for words in _simple_commands(command))


def _has_parallel(args: Sequence[str]) -> bool:
    for arg in args:
        if arg in PARALLEL_FLAGS or any(arg.startswith(flag + "=") for flag in PARALLEL_FLAGS if flag.startswith("--")):
            return True
        # 短い指定へ数を続けた形（`-n4`・`-j8`）
        if any(arg.startswith(flag) and arg[len(flag) :].isdigit() for flag in _SHORT_PARALLEL_FLAGS):
            return True
    return False


def parallel_count(command: str | Sequence[str], suites: Iterable[Mapping[str, object]], scripts: ScriptReader | None = None) -> int | None:
    """テストのコマンドに書いた並列の数（`-n 2`・`--maxWorkers=2`。テストが何本もあれば最大）。数を書いていないテストがあれば None（#8176）。

    `suites` は `classify` と同じ。テストの実行器か設定の `command` の後ろだけを見て、`| head -n 5` の数を取り違えない。
    """
    suite_list = [s for s in suites if is_test_suite(s)]
    counts = [_parallel_value(args) for _, _, words in _expanded_commands(command, scripts) for args in _test_args(words, suite_list)]
    numbers = [count for count in counts if count is not None]
    return max(numbers) if numbers and len(numbers) == len(counts) else None


def _test_args(words: list[str], suites: Iterable[Mapping[str, object]]) -> list[list[str]]:
    """テストの単純コマンドなら、実行器の後ろの語（実行器が見えなければ、設定の `command` とその後ろの語）。テストでなければ空。"""
    declared = None
    for suite in suites:
        args = _runner_args(words, suite)
        if args is not None:
            return [args]
        added = declared_args(words, suite)
        if added is not None:
            declared = [*split_commands(_declared_command(suite))[-1], *added]
    return [] if declared is None else [declared]


def _parallel_value(args: Sequence[str]) -> int | None:
    """並列の指定の数（最後に書いたもの。0 は並列にしない 1）。書いていないか、`auto` のように数でなければ None。"""
    found = None
    for arg, following in itertools.zip_longest(args, args[1:], fillvalue=""):
        flag, _, value = arg.partition("=")
        short = next((f for f in _SHORT_PARALLEL_FLAGS if arg.startswith(f) and arg[len(f) :].isdigit()), None)
        if short is not None:
            found = arg[len(short) :]
        elif flag in PARALLEL_FLAGS:
            found = value or following
    return max(1, int(found)) if found is not None and found.isdigit() else None


def _looks_like_path(word: str) -> bool:
    """パス・ファイル名・テストの節点（`tests/a.py`・`a.py`・`.`・`a.py::t`）に見える語か。"""
    return "/" in word or "." in word or "::" in word


def _drop_values(args: Sequence[str], flags: Sequence[str]) -> Iterator[str]:
    """値を取る選択肢 `flags` とその直後の語を除いた語を、元の順で返す。"""
    words = iter(args)
    for arg in words:
        if arg in flags:
            next(words, None)
            continue
        yield arg


def _targets(args: Sequence[str]) -> list[str]:
    """対象の語（選択肢でも、選択肢の値でも、並列の指定の値でもない語）。

    実行器ごとの選択肢の表は持たないので、`=` を含まない選択肢の直後の語は、パスに見えなければ選択肢の値として読む
    （`pytest --tb short` の `short` を対象と取り違えて全体の実行を軽いと判定しない。迷う語は重い側へ倒す）。
    """
    out: list[str] = []
    after_option = False
    for arg in _drop_values(args, _PARALLEL_VALUE_FLAGS):
        if arg.startswith("-") or "=" in arg:
            after_option = arg.startswith("-") and "=" not in arg
            continue
        value, after_option = after_option, False
        if value and not _looks_like_path(arg):
            continue
        out.append(arg)
    return out


def is_test_suite(suite: Mapping[str, object]) -> bool:
    """設定の suite がテストか（`kind` が `lint` でなければテスト。既定は `test`）。"""
    return suite.get("kind") != "lint"


def classify(
    command: str | Sequence[str],
    suites: Iterable[Mapping[str, object]],
    *,
    scoped: bool = False,
    scripts: ScriptReader | None = None,
    folders: FolderCheck | None = None,
) -> str | None:
    """重い処理なら種類（`whole` / `scope`）、重くなければ None を返す。

    `command` は文字列（シェルのコマンド）か語の並び（そのまま 1 つの単純コマンドとして読む）。
    `suites` は設定のうちテストの suite（`kind` が `lint` でないもの）を渡す。
    フォルダーか、`LIGHT_FILES` を超える数のファイルを挙げたテストは `scope` にする（#7784）。
    設定の `command` の後ろに引数を足したコマンドは、足した語を `runner` の後ろの語と同じに読む（#8106）。
    ただし、足した対象の語にファイル名の形でないものがあれば、対象を絞ったとみなさず `scope` にする（#8140）。
    `scoped` が真なら、残りの軽い範囲のテストも `scope` にする（#6374）。
    `scripts` を渡すと、`composer <名前>` を `scripts` の中身のコマンドで判定する（#7736）。
    `folders` を渡すと、パスに見えない語（`tests` など）もフォルダーかを確かめる。
    """
    suite_list = [s for s in suites if is_test_suite(s)]
    if isinstance(command, str) and any(_equals_declared(command, s) for s in suite_list):
        return WHOLE
    for directory, in_container, words in _expanded_commands(command, scripts):
        check = _folders_from(directory, folders)
        kind = _classify_words(words, suite_list, scoped, _folders_in_container(check) if in_container else check)
        if kind:
            return kind
    return None


def _folders_from(directory: str, folders: FolderCheck | None) -> FolderCheck:
    """`directory` へ移った後のコマンドの語を、`folders` で確かめる関数。`folders` が無ければいつも偽。"""
    return lambda path: folders is not None and folders(str(PurePosixPath(directory, path)))


def _folders_in_container(folders: FolderCheck) -> FolderCheck:
    """コンテナの中のフォルダーは打つ場所から確かめられないので、ファイル名の形でない語（`tests` など）もフォルダーと読む関数（#7804）。"""
    return lambda path: folders(path) or not _is_file_name(path)


def _is_file_name(path: str) -> bool:
    return _FILE_NAME.fullmatch(PurePosixPath(path).name) is not None


def _simple_commands(command: str | Sequence[str]) -> list[list[str]]:
    """文字列は単純コマンドへ分け、語の並びはそのまま 1 つの単純コマンドとして返す。"""
    return split_commands(command) if isinstance(command, str) else [list(command)]


def _expanded_commands(command: str | Sequence[str], scripts: ScriptReader | None) -> Iterator[tuple[str, bool, list[str]]]:
    """単純コマンドを、打つディレクトリ・コンテナの中で動くかと組にして順に返す。

    `composer <名前>` の後ろには、`scripts` の中身の単純コマンドを続ける。`composer` をコンテナで起動すれば、中身もコンテナの中で動く。
    """
    directory = "."
    for words in _simple_commands(command):
        in_container = is_container(words)
        yield directory, in_container, words
        if len(words) == 2 and words[0] == "cd":
            directory = str(PurePosixPath(directory, words[1]))
        if scripts is not None:
            for script_directory, line in _composer_commands(words, directory, scripts, frozenset()):
                yield script_directory, in_container or is_container(line), line


def _composer_commands(
    words: list[str], directory: str, scripts: ScriptReader, seen: frozenset[tuple[str, str]]
) -> Iterator[tuple[str, list[str]]]:
    """`composer <名前>` が流す単純コマンド。scripts がほかの scripts を呼べばたどる（`seen` は呼び元。輪を止める）。"""
    call = _composer_call(words, directory)
    if call is None or call[:2] in seen:
        return
    directory, name, extra = call
    entries = scripts(directory).get(name)
    for entry in entries if isinstance(entries, list) else [entries]:
        for line in _script_lines(entry, extra) if isinstance(entry, str) else []:
            yield directory, line
            yield from _composer_commands(line, directory, scripts, seen | {(directory, name)})


def _composer_call(words: Sequence[str], directory: str) -> tuple[str, str, list[str]] | None:
    """`composer` の呼び出しの（ディレクトリ、名前、後ろの語）。`composer` がコマンドの位置に無いか、名前が無ければ None。"""
    pos = runner_position(words, COMPOSER)
    rest = iter(words[pos + 1 :] if pos is not None else [])
    for word in rest:
        option, _, value = word.partition("=")
        if option in _COMPOSER_DIRECTORY:
            directory = str(PurePosixPath(directory, value or next(rest, "")))
        elif not word.startswith("-") and word not in _COMPOSER_RUN:
            return directory, word, [w for w in rest if w != "--"]
    return None


def _script_lines(entry: str, extra: list[str]) -> list[list[str]]:
    """scripts の 1 行を単純コマンドへ分ける。`@php`・`@composer`・`@<名前>` は打つ形へ直し、最後のコマンドに `extra` を続ける。"""
    lines = split_commands(entry)
    if lines and _NO_ADDITIONAL_ARGS not in lines[-1]:
        lines[-1] = [*lines[-1], *extra]
    return [_at_words_as_typed([w for w in line if w not in (_NO_ADDITIONAL_ARGS, _ADDITIONAL_ARGS)]) for line in lines]


def _at_words_as_typed(words: list[str]) -> list[str]:
    if not words or not words[0].startswith("@"):
        return words
    name = words[0][1:]
    return [name, *words[1:]] if name in ("php", COMPOSER) else [COMPOSER, name, *words[1:]]


def is_lint(command: str | Sequence[str], suites: Iterable[Mapping[str, object]], *, scripts: ScriptReader | None = None) -> bool:
    """`suites`（静的解析の suite）のどれかを走らせるコマンドか（#6714）。

    設定の `command` と一致するか、`command` の語をその順ですべて含む（`npm run typecheck -w apps/web`）か、`runner` がコマンドの位置に
    あれば真。対象の広さは見ない（型検査は 1 ファイルを渡しても全体を読む）。
    `scripts` は `classify` と同じ。
    """
    suite_list = list(suites)
    if isinstance(command, str) and any(_equals_declared(command, s) for s in suite_list):
        return True
    return any(_runs_lint(words, s) for _, _, words in _expanded_commands(command, scripts) for s in suite_list)


def _runs_lint(words: Sequence[str], suite: Mapping[str, object]) -> bool:
    # `runner` が起動の語（`npm` など）なら、`npm install` まで静的解析と取り違えるので `command` だけで見る
    if suite.get("runner") not in WRAPPERS | LAUNCHERS and _runner_args(words, suite) is not None:
        return True
    commands = split_commands(_declared_command(suite))
    declared = commands[-1] if commands else []
    while declared and "=" in declared[0]:
        declared = declared[1:]  # 環境変数の代入
    pos = runner_position(words, _basename(declared[0])) if declared else None
    if pos is None:
        return False
    rest = iter(words[pos + 1 :])
    return all(word in rest for word in declared[1:])  # `in` が読み進めるので、語の順も見る


def _classify_words(words: list[str], suites: list[Mapping[str, object]], scoped: bool, folders: FolderCheck) -> str | None:
    if any(declared_args(words, s) == [] for s in suites):
        return WHOLE
    for suite in suites:
        runner, added = suite.get("runner"), declared_args(words, suite)
        for args in (added, _runner_args(words, suite)):
            kind = None if args is None else _classify_args(args, runner, scoped, folders)
            if kind:
                return kind
        if added is not None and not _all_file_names(added, runner):
            return SCOPE
    return None


def _declared_command(suite: Mapping[str, object]) -> str:
    """設定の suite の `command`（無ければ空の文字列）。"""
    command = suite.get("command")
    return str(command) if command else ""


def _equals_declared(command: str, suite: Mapping[str, object]) -> bool:
    """コマンドの文字列の全体が、前後の空白を除いて設定の `command` と一致するか。"""
    declared = _declared_command(suite)
    return bool(declared) and command.strip() == declared.strip()


def declared_args(words: list[str], suite: Mapping[str, object]) -> list[str] | None:
    """設定の `command` の最後の単純コマンドがあれば、その後ろに足した語（一致すれば空）。無ければ None（#8106）。

    設定のコマンドは、先頭か、環境変数の代入の後ろか、ラッパー（`WRAPPERS`）の後ろから探す（#8152）。
    """
    commands = split_commands(_declared_command(suite))
    if not commands:
        return None
    declared = commands[-1]
    start = _after_assignments(words)
    wrapped = start < len(words) and _basename(words[start]) in WRAPPERS
    positions = range(len(words) if wrapped else start + 1)
    return next((words[i + len(declared) :] for i in positions if words[i : i + len(declared)] == declared), None)


def _runner_args(words: Sequence[str], suite: Mapping[str, object]) -> list[str] | None:
    """suite の `runner`（空でない文字列）か、それを中で呼ぶコマンドがコマンドの位置にあれば、その後ろの語。無ければ None。"""
    runner = suite.get("runner")
    if not isinstance(runner, str) or not runner:
        return None
    pos = runner_position(words, runner)
    return _front_args(words, runner) if pos is None else list(words[pos + 1 :])


def _front_args(words: Sequence[str], runner: str) -> list[str] | None:
    """`runner` を中で呼ぶコマンド（`RUNNER_FRONTS`）なら、サブコマンドを除いた後ろの語。ほかのサブコマンドなら None。"""
    if runner not in RUNNER_FRONTS:
        return None
    front, subcommand = RUNNER_FRONTS[runner]
    pos = runner_position(words, front)
    if pos is None:
        return None
    args = list(words[pos + 1 :])
    at = next((i for i, arg in enumerate(args) if not arg.startswith("-")), None)
    return args[:at] + args[at + 1 :] if at is not None and args[at] == subcommand else None


def _runner_targets(args: Sequence[str], runner: object) -> list[str]:
    """対象の語。先頭の語が `runner` のサブコマンドなら対象に数えない。"""
    targets = _targets(args)
    return targets[1:] if targets and targets[0] == RUN_SUBCOMMANDS.get(str(runner)) else targets


def _names_many(args: Sequence[str], runner: object, folders: FolderCheck) -> bool:
    """対象に、フォルダーか、`LIGHT_FILES` を超える数のファイルを挙げたか。パスが選択肢の値だけなら、対象を絞っていないので真。"""
    targets = _runner_targets(list(_drop_values(args, _VALUE_FLAGS)), runner)
    if runner in LAUNCHERS:  # `npm run dev` の `dev` は、同じ名前のフォルダーがあっても対象でない
        folders = _folders_from(".", None)
    paths = {target.split("::")[0] for target in targets}
    return not paths or len(paths) > LIGHT_FILES or any(_is_folder(p, folders) for p in paths)


def _all_file_names(args: Sequence[str], runner: object) -> bool:
    """対象の語がすべてファイル名の形か。`--` は値を取らないので、後ろの語を選択肢の値と読まない。"""
    words = [arg for arg in _drop_values(args, _VALUE_FLAGS) if arg != "--"]
    return all(_is_file_name(target.split("::")[0]) for target in _runner_targets(words, runner))


def _is_folder(path: str, folders: FolderCheck) -> bool:
    """何本ものファイルを指す語か。確かめられないものは、拡張子の無いパスをフォルダーと読む（重い側へ倒す）。"""
    if _GLOB.search(path) or path.endswith("/") or folders(path):
        return True
    return _looks_like_path(path) and not _is_file_name(path)


def _classify_args(args: Sequence[str], runner: object, scoped: bool, folders: FolderCheck) -> str | None:
    """テストのコマンドの後ろの語の重さ。並列の指定で SCOPE、対象が全体なら WHOLE、対象が多ければ SCOPE。ほかは `scoped` なら SCOPE、偽なら None。"""
    if _has_parallel(args):
        return SCOPE
    if all(target == "." for target in _runner_targets(args, runner)):
        return WHOLE
    return SCOPE if scoped or _names_many(args, runner, folders) else None
