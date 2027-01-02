"""割り当てた CPU の数を、実行器のワーカーの数として渡す（#8210）。

渡し方は 3 つで、実行器ごとの名前は事実の表 `check-runners` が持つ。

- 環境変数: `NDF_CHECK_CPUS` はいつも渡し、実行器の変数は、見えない所（`npm run` の中など）で動いても効くよう、表のすべてを渡す
- 書き換え: コマンドに割り当てより大きい並列の数が書いてあれば、割り当ての数にする（`-n 8` → `-n 4`）
- 引数の追加: 環境変数が届かない実行器で、数を書いていなければ足す（`playwright test` → `playwright test --workers=4`）

書き換えるのは、実行器の語と、その実行器の並列の引数だと見分けられた所だけである。見分けられなければコマンドを変えない。
設定のファイルで直列と決めた実行器（`config_serial`）には、数を渡さない。渡すと、直列で流すはずのテストが並列で動く。
"""

from __future__ import annotations

import logging
import re
import shlex
from collections.abc import Collection, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from ndf.adapters.git import Git, GitError, nul_paths
from ndf.contracts import facts
from ndf.testing import weight

log = logging.getLogger(__name__)

TABLE = "check-runners"
# 割り当てた CPU の数。実行器の設定のファイルとスクリプトが読める
CPUS_ENV = "NDF_CHECK_CPUS"
# コンテナでコマンドを打つサブコマンドと、値を取らない選択肢。ほかの選択肢は、次の語を値と読む
_CONTAINER_RUNS = frozenset({"run", "exec"})
_BARE_OPTIONS = frozenset({"--rm", "-T", "-t", "-i", "-it", "-ti", "--tty", "--no-TTY", "--interactive", "--no-deps", "--build", "--init"})
# `npm run jest` の `jest` は実行器でなくスクリプトの名前である（`uv run` の後ろは実行器）
_SCRIPT_LAUNCHERS = frozenset({"npm", "pnpm", "yarn"})
# 語の間にあれば、前後が別の単純コマンドになる文字と、リダイレクトの文字
_BOUNDARY = re.compile(r"[;&|()\n]")
_COMMENT = re.compile(r"#[^\n]*")
_REDIRECT = re.compile(r"\d*[<>]")


class _Word(NamedTuple):
    """コマンドの文字列の中の語。`value` は引用を外した値、`start`・`end` は文字列の中の位置。"""

    value: str
    start: int
    end: int


class _Edit(NamedTuple):
    """文字列の `start` から `end` までを `text` に替える（同じ位置なら差し込む）。"""

    start: int
    end: int
    text: str


class Given(NamedTuple):
    """検査の子へ渡すもの。`command` は並列の数を割り当てに収めたコマンド、`env` は今の環境へ重ねる環境変数。"""

    command: str
    env: dict[str, str]


def assign(command: str, cpus: int, cwd: Path, suites: Sequence[Mapping[str, object]], environ: Mapping[str, str]) -> Given:
    """`cwd` で流す `command` へ、割り当て `cpus` の渡し方を決める。`suites` は、実行器の見えないコマンドを見分ける設定の suite。"""
    serial = frozenset() if cpus == 1 else _serial_runners(cwd)  # 1 なら、渡しても直列のままである
    return Given(_fit_numbers(command, cpus, suites, serial), _worker_env(cpus, environ, serial))


def _serial_runners(cwd: Path) -> frozenset[str]:
    """`cwd` の下の設定のファイルに、直列で流すと書いてある実行器。"""
    return frozenset(row["runner"] for row in facts.rows(TABLE) if "config_files" in row and _is_serial(cwd, row))


def _is_serial(cwd: Path, row: Mapping[str, Any]) -> bool:
    patterns = row["config_files"]
    paths = [path for one in patterns for path in cwd.glob(one)]
    try:
        paths += [cwd / name for name in nul_paths(Git(cwd).run("ls-files", "-z", "--", *(f":(glob)**/{one}" for one in patterns)))]
    except GitError as exc:  # git の外では、打つ場所のファイルだけを見る
        log.debug("実行器の設定のファイルを git から探せない", extra={"error": str(exc)})
    return any(re.search(row["config_serial"], _text(path)) for path in paths)


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:  # noqa: NDF401 ファイル: 読めない設定のファイルには、直列と書いていないとみなす
        return ""


def _worker_env(cpus: int, environ: Mapping[str, str], serial: Collection[str]) -> dict[str, str]:
    """検査の子へ渡す環境変数。利用者が割り当てより小さい数を決めていれば、その数を残す。"""
    names = [name for row in facts.rows(TABLE) if row["runner"] not in serial and "env" in row for name in row["env"]]
    return {CPUS_ENV: str(cpus), **{name: str(_smaller(environ.get(name), cpus)) for name in names}}


def _smaller(value: str | None, cpus: int) -> int:
    return min(int(value), cpus) if value is not None and value.isdigit() and int(value) > 0 else cpus


def _fit_numbers(command: str, cpus: int, suites: Sequence[Mapping[str, object]], serial: Collection[str]) -> str:
    """並列の数が `cpus` を超えないコマンド。"""
    edits = [edit for words in _located_commands(command) for edit in _command_edits(words, cpus, suites, serial)]
    for edit in sorted(edits, reverse=True):
        command = command[: edit.start] + edit.text + command[edit.end :]
    return command


def _located_commands(command: str) -> list[list[_Word]]:
    """単純コマンドごとの語と位置。重さの判定（`weight.split_commands`）と同じ語に分けられなければ空。"""
    if "<<" in command:
        return []  # ヒアドキュメントの中身をコマンドと取り違えない
    groups: list[list[_Word]] = [[]]
    end = 0
    for found in weight.WORD_OR_COMMENT.finditer(command):
        if not found.group(1):
            continue  # コメント。後ろの改行が区切りになる
        gap = _COMMENT.sub("", command[end : found.start()].replace("\\\n", ""))
        end = found.end()
        if _REDIRECT.search(gap):
            continue  # リダイレクトの先
        if _BOUNDARY.search(gap):
            groups.append([])
        if _REDIRECT.fullmatch(command, found.start(), end + 1):
            continue  # `2>&1` の記述子の番号
        try:
            value = "".join(shlex.split(found.group()))
        except ValueError:  # 読めない引用のあるコマンドは書き換えない
            return []
        groups[-1].append(_Word(value, found.start(), end))
    groups = [words for words in groups if words]
    return groups if [[word.value for word in words] for words in groups] == weight.split_commands(command) else []


def _command_edits(words: list[_Word], cpus: int, suites: Sequence[Mapping[str, object]], serial: Collection[str]) -> Iterator[_Edit]:
    values = [word.value for word in words]
    for row in facts.rows(TABLE):
        at = _runner_at(values, row["runner"])
        if at is not None:
            can_add = row["runner"] not in serial and not (at >= 2 and values[at - 1] == "run" and values[at - 2] in _SCRIPT_LAUNCHERS)
            yield from _edits_after_runner(words[at:], row, cpus, weight.is_container(values), can_add)
            return
    for suite in suites:
        added = weight.declared_args(values, suite)
        row = next((one for one in facts.rows(TABLE) if one["runner"] == suite.get("runner")), None)
        if added is not None and row is not None:
            declared = len(weight.split_commands(str(suite["command"]))[-1])
            yield from _number_edits(words[len(words) - len(added) - declared :], row["flags"], cpus, everything=False)
            return


def _runner_at(words: Sequence[str], runner: str) -> int | None:
    """実行器の語の添字。コンテナで流すなら、実行器と同じ名前のサービスとイメージを取り違えない。"""
    if not weight.is_container(words):
        return weight.runner_position(words, runner)
    start = _inside_container(words)
    found = None if start is None else weight.runner_position(words[start:], runner)
    return None if start is None or found is None else start + found


def _inside_container(words: Sequence[str]) -> int | None:
    """コンテナの中で打つコマンドの先頭の添字（`run`・`exec` の後ろの、サービスかイメージの次）。見分けられなければ None。"""
    run = next((i for i, word in enumerate(words) if word in _CONTAINER_RUNS), None)
    if run is None:
        return None
    at = run + 1
    while at < len(words) and words[at].startswith("-"):
        at += 1 if words[at] in _BARE_OPTIONS or "=" in words[at] else 2
    return at + 1 if at + 1 < len(words) else None


def _edits_after_runner(words: list[_Word], row: Mapping[str, Any], cpus: int, in_container: bool, can_add: bool) -> list[_Edit]:
    """実行器の語から始まる `words` の書き換え。書いた数が無く、環境変数も届かなければ引数を足す。"""
    args = words[1:]
    makes_parallel = _runner_flags(row, "parallel")
    in_subcommand = _in_subcommand(args, row)
    parallel = next((word for word in args if _flag_of(word.value, makes_parallel)), None)
    if makes_parallel and (parallel is None or not in_subcommand):
        return []  # 並列にしていない
    # pest の `-p` は並列にするフラグで、数は `-p8` と続けたときだけ読む。単独のフラグは、数の引数とみなさない
    numbered = [word for word in args if word.value not in makes_parallel]
    hidden = in_container or "env" not in row  # 環境変数で渡せない
    if hidden and can_add and in_subcommand and _lacks_number(args, numbered, row):
        # artisan は `--without-tty` がサブコマンドのすぐ後ろに無いと落ちるので、並列の引数があればその後ろへ足す
        after = parallel or (args[0] if "add_after" in row else words[0])
        return [_Edit(after.end, after.end, f" {row['add']}={cpus}")]
    return list(_number_edits(numbered, row["flags"], cpus, everything=hidden))


def _runner_flags(row: Mapping[str, Any], key: str) -> Sequence[str]:
    """表の行の、実行器によっては無い引数の並び。"""
    return row[key] if key in row else ()


def _in_subcommand(args: Sequence[_Word], row: Mapping[str, Any]) -> bool:
    """並列の引数を取るサブコマンド（`add_after`）か。サブコマンドの無い実行器は、いつも取る。"""
    return "add_after" not in row or (len(args) > 0 and args[0].value == row["add_after"])


def _lacks_number(args: Sequence[_Word], numbered: Sequence[_Word], row: Mapping[str, Any]) -> bool:
    """引数（`add`）を足せる実行器で、並列の数も、直列にする引数（`serial`）も書いていないか。"""
    if "add" not in row or any(_flag_of(word.value, row["flags"]) for word in numbered):
        return False
    return not any(word.value.split("=")[0] in _runner_flags(row, "serial") for word in args)


def _number_edits(words: Sequence[_Word], flags: Sequence[str], cpus: int, everything: bool) -> Iterator[_Edit]:
    """並列の引数の値の書き換え。`everything` なら、数でない値（`auto`・`50%`）も割り当ての数にする。"""
    for i, word in enumerate(words):
        flag = _flag_of(word.value, flags)
        if flag is None:
            continue
        joined = word.value != flag
        if not joined and i + 1 == len(words):
            continue
        value = word.value[len(flag) :].removeprefix("=") if joined else words[i + 1].value
        if not (int(value) > cpus if value.isdigit() else everything and _is_share(value)):
            continue
        if joined:
            equal = "=" if word.value[len(flag) :].startswith("=") else ""
            yield _Edit(word.start, word.end, f"{flag}{equal}{cpus}")
        else:
            yield _Edit(words[i + 1].start, words[i + 1].end, str(cpus))


def _is_share(value: str) -> bool:
    """マシンのコアの数から決まる並列の数（`auto`・`logical`・`50%`）か。"""
    return value in ("auto", "logical") or value.endswith("%")


def _flag_of(word: str, flags: Sequence[str]) -> str | None:
    """`word` が並列の引数なら、その名前（`--workers=4` → `--workers`、`-n4` → `-n`）。"""
    for flag in flags:
        value = word[len(flag) :]
        if word == flag or (
            word.startswith(flag) and (value.startswith("=") or (not flag.startswith("--") and (value.isdigit() or _is_share(value))))
        ):
            return flag
    return None
