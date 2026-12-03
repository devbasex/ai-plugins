"""本番チャネルへのマージを見る `strict` の guard（docs/specifications/ndf-rebuild.md の決定 91）。

AI が Bash で直に打つ `gh pr merge` を、マージ先のリポジトリの設定（`.ndf/project.json` の `branch_strategy` の
`release.deliveries`）で判定する。
自動で本番へ届く設定のリポジトリでは止め、マージ先とマージの方式を引き継いだ `ndf ci merge` のコマンドを案内する
（#5133 の決定 2・5）。hook の中では通信しないため Pull Request のマージ先のブランチを確かめられず、承認を省く判定はしない。

- 止めるのは、worktreeの設定が `automatic` のときと、マージ先（`-R`・`--repo`・`GH_REPO`・PR の URL）を明示し、それが作業
  ディレクトリのリポジトリと同じだと確かめられないときだけ。ほかのマージ先の設定を読めないとき（`unknown`・マージ先を明示せず
  作業ディレクトリを決められない・リポジトリでない）は、NDF が無いときと同じく通す。マージ先を明示しない呼び出しはリモートを読まない
- マージ先のリポジトリは、`cd` で移った先の作業ディレクトリと `-R`・`--repo`・環境変数 `GH_REPO` で決める（#2446・#2838）
- `cd` の先が展開（`$`・`` ` ``）や `-` を含むとき、`pushd`・`popd` のときは、移った先を決められない（マージ先を明示した呼び出しは止める）
- サブシェル（`(`…`)`）の中の `cd`・`export` は閉じた後に戻し、パイプラインと裏で走らせる（`&`）コマンドの `cd`・`export` は
  後の文へ持ち越さない（どれも別のシェルで走る）。対にならない `)` の後は作業ディレクトリを決められない
- マージ先の初期値は hook の起動時の環境変数 `GH_REPO`（Bash の Tool と同じセッションの環境）
- シェルの字句は `strict_shell` が Bash の規則で読む。読めない・設定を読めないときは止める（自分の失敗で止める側へ倒す）
- マージ先は Pull Request の URL（`gh pr merge https://github.com/<owner>/<repo>/pull/<番号>`）からも決める
- 制御構文の語（`if` / `then` / `do` など）と包む語（`env -i`・`sudo -u x`・`xargs` など）の後ろのコマンドも読み、
  `bash -c` / `sh -c` / `eval` の引数と、Bash が実行する置換（`$(...)`・`` `...` ``・プロセス置換・引用しないヒアドキュメントの
  本文の置換）は中のスクリプトとして読み直す
- `-c` 無しで起動したシェル（標準入力・ヒアドキュメント・ファイルからスクリプトを読む）と `source`・`.` は中を読めないので止める

標準ライブラリだけで書く。環境が無いときのエントリポイント（システムの `python3`）も、依存の import より先にこれを呼ぶ。
"""

from __future__ import annotations

import json
import os
import re
import shlex
import time
from pathlib import Path
from typing import Dict, Iterator, List, NamedTuple, Optional, Tuple, Union
from urllib.parse import urlsplit

from ndf import identity
from ndf.adapters import git as git_mod
from ndf.adapters import git_parse
from ndf.core import production_merge
from ndf.domains.hooks import strict_shell, tables
from ndf.domains.hooks.verdict import Verdict, deny
from ndf.testing import weight

# git の設定の値の 1 文字（エスケープした文字・二重引用符・その他）
_CONFIG_CHAR = re.compile(r'\\(.)|(")|(.)')
# マージ先のリポジトリの設定（ブランチ戦略の設定の届け先の行を読む）
_PROJECT_FILE = production_merge.PROJECT_FILE
# ブランチ戦略の設定の保存先（`core.branch_strategy` は jsonschema に依るので、ここでは標準ライブラリで読む）
_SECTION = identity.BRANCH_STRATEGY_SECTION
_DELIVERIES_KEY = f"{_SECTION}.release.deliveries"
# マージの承認の証跡のマーカーの語（`core.merge_approval.MERGE_MARK` の中身）
MERGE_MARK_WORD = identity.MERGE_MARK_WORD
# コメントの本文をファイルから読む引数（`gh pr comment`・`gh issue comment` の `--body-file`・`-F`、`gh api` の `--input`）
_BODY_FILE_FLAGS = ("--body-file", "-F", "--input")

# guard の表（hooks/guards.json）でのこの guard の名前
GUARD_NAME = "merge-production"

# 後ろにコマンドが続く制御構文の語
_KEYWORDS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}"})
# `-c` の引数をスクリプトとして読むシェル
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
# 中のスクリプトを読み直す深さの上限（超えたら止める）
_MAX_DEPTH = 8
_URL_RE = re.compile(r"^https?://([^/]+)/([^/]+/[^/]+)/pull/[0-9]+")
# gh が `-R` の代わりに対象のリポジトリとして読む環境変数（https://cli.github.com/manual/gh_help_environment）
_GH_REPO = identity.env_name("gh-repo")
# gh が対象のホストとして読む環境変数
_GH_HOST = identity.env_name("gh-host")
# 対象が PR の番号か github.com の PR の URL なら、その番号（ASCII の数字だけ。全角の数字は GitHub CLI がブランチ名として読む）
_PR_NUMBER = re.compile(r"(?:https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/pull/)?([0-9]+)")
# `ndf ci merge` が扱うホスト
_GITHUB_HOST = git_parse.GITHUB_HOST
# マージの方式（`--merge`・`--squash`・`--rebase`）と、PR の画面のマージボタンでの名前
_SCREEN_METHODS = {"--merge": "Create a merge commit", "--squash": "Squash and merge", "--rebase": "Rebase and merge"}
# `gh pr merge` の値を取る引数（`gh help pr merge` の FLAGS。`--flag=値` の形も値つきとして読む）
_VALUE_FLAGS = frozenset(
    {"-A", "--author-email", "-b", "--body", "-F", "--body-file", "-t", "--subject", "--match-head-commit", "-R", "--repo"}
)
# マージの方式を選ぶ引数
_METHOD_FLAGS = frozenset({"--merge", "--squash", "--rebase"})
# 短い名前を長い名前に変える方式の指定（同じ指定の後の値を有効にするため、名前を 1 つにそろえる）
_SHORT_ALIASES = {"-m": "--merge", "-s": "--squash", "-r": "--rebase"}
# GitHub CLI は `--help` を真偽値の指定として定義し、`-h` を定義しない。pflag は定義の無い `-h` に達した時点でヘルプを表示して
# 読み取りを終える（後の指定や `-h=false` では取り消せない）
_HELP_SHORT = "-h"
# マージの本文の指定（`-b`・`--body` と、ファイルから読む `-F`・`--body-file`）
_BODY_TEXT_FLAGS = frozenset({"-b", "--body"})
_BODY_PATH_FLAGS = frozenset({"-F", "--body-file"})
# pflag の真偽値の引数が真と読む値（`strconv.ParseBool`。`--flag=値` の値）
_PFLAG_TRUE = frozenset({"1", "t", "T", "true", "TRUE", "True"})
# pflag の真偽値の引数が偽と読む値。真とも偽とも読めない値は、GitHub CLI が引数の誤りで止める
_PFLAG_FALSE = frozenset({"0", "f", "F", "false", "FALSE", "False"})
# GitHub CLI が 1 つしか受けない、自動マージとマージの条件の指定（`gh pr merge` の引数の検査）
_EXCLUSIVE_FLAGS = ("--auto", "--disable-auto", "--admin")
# `-R`・`--repo`
_REPO_FLAGS = frozenset({"-R", "--repo"})
# シェルの展開なしに 1 つに決まる対象（番号・github.com の PR の URL・`<所有者>:<ブランチ>`・ブランチ名）とマージ先
_LITERAL_TARGET = re.compile(
    r"[0-9]+|https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/pull/[0-9]+|(?:[A-Za-z0-9._-]+:(?!/))?[A-Za-z0-9._/][A-Za-z0-9._/-]*"
)
_LITERAL_REPO = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
# 別のホストの、シェルの展開なしに 1 つに決まる PR の URL とホスト
_LITERAL_URL = re.compile(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/pull/[0-9]+")
_LITERAL_HOST = re.compile(r"[A-Za-z0-9.-]+(?::[0-9]+)?")
# シェルが展開しうる字（変数・置換・ブレース・ワイルドカード・チルダ）。真偽値の指定の値にあれば、展開後の値を確かめられない
_EXPANDABLE = re.compile(r"[$`{}*?\[~]")
# `gh pr merge` が受ける指定（`gh help pr merge` の FLAGS と、継承した `--help`）。ほかの名前は GitHub CLI が引数の誤りで終える。
# 拒否理由にはこの名前だけを出し、ほかは数だけを出す（名前の字にも資格情報が収まる）。`_SHORT_ALIASES` の短い名前は解析で
# 長い名前に変えるので入れない
_KNOWN_FLAGS = frozenset({*_EXCLUSIVE_FLAGS, "-d", "--delete-branch", "--help"}) | _VALUE_FLAGS | _METHOD_FLAGS
# 指定を確かめる手順として案内するヘルプ。無い指定を含む呼び出しの直し方として、マージの呼び出しの形をとらないヘルプを示す
_HELP_COMMAND = "gh help pr merge"
# 元の `--match-head-commit` として引き継げる、完全な SHA
_FULL_SHA = re.compile(r"[0-9a-f]{40}")
# hook の入力の、Tool の引数のキー（`context.HookContext.tool_input` も読む）
TOOL_INPUT = "tool_input"
# 作業ディレクトリを移す語のうち、移った先を字句から決められないもの
_UNKNOWN_DIR_COMMANDS = frozenset({"pushd", "popd"})
# ファイルのスクリプトを今のシェルで読む語
_SOURCES = frozenset({"source", "."})
# 前に付いても後ろのコマンドを打つ語
# 重い処理の判定のラッパー（`weight.WRAPPERS`）に、権限と端末を変えて後ろを打つ語を足す
_WRAPPERS = weight.WRAPPERS | {"sudo", "doas", "setsid"}
# 包む語の後ろで読み直す、打つコマンドの語
_WRAPPED_TARGETS = _SHELLS | {"gh", "eval"}

_MERGE_HELP = "NDF のマージの手順（マージ先を確かめ、本番なら承認を求めてからマージする）で打つ"


class MergeCall(NamedTuple):
    """`gh pr merge` の呼び出し。

    `repo` は Pull Request の URL・`-R`・`--repo`・`GH_REPO` の `owner/repo`（無ければ None）、`host` はそれに書いたホスト、
    `target` は対象（番号・URL・ブランチ名）、`match_head` は `--match-head-commit` の値、`method` はマージの方式
    （`merge`・`squash`・`rebase`）、`unsupported` は `ndf ci merge` で表せない指定の名前、`extra` は対象の後ろに残った
    引数（GitHub CLI は対象を 1 つしか受けない）、`invalid` は GitHub CLI が真偽値として読めない値を書いた指定の名前（`--squash=on`
    の `--squash`）、`unexpanded` はシェルが展開する値を書いた真偽値の指定の名前（`--squash=$X`。展開後の値を hook は確かめられない）、
    `unknown` は `gh pr merge` に無い指定の数（名前は持たない。GitHub CLI は引数の誤りで終える）、`missing` は値が要るのに
    値の無い指定の名前（末尾の `-R`。明示した空の値 `--repo=` とは分ける）、`repo_flag` は `-R`・`--repo` に空でない値を書いたか
    （GitHub CLI は対象の無い呼び出しを引数の誤りで終える。`GH_REPO` は数えない）、`help` はヘルプを表示するだけで終わるか
    （`-h` に達したか、`--help` の有効な値が真）、`body_text` は `-b`・`--body` を書いたか、`body_file` は `-F`・`--body-file` の
    有効な値が空でないか（GitHub CLI がファイルを読む）。
    値は持たない（拒否理由に利用者の書いた値を写さない）。
    """

    repo: Optional[str]
    host: Optional[str] = None
    target: Optional[str] = None
    match_head: Optional[str] = None
    method: Optional[str] = None
    unsupported: Tuple[str, ...] = ()
    extra: Tuple[str, ...] = ()
    invalid: Tuple[str, ...] = ()
    unexpanded: Tuple[str, ...] = ()
    unknown: int = 0
    missing: Tuple[str, ...] = ()
    repo_flag: bool = False
    help: bool = False
    body_text: bool = False
    body_file: bool = False


class ShellContext(NamedTuple):
    """文を打つシェルの環境。作業ディレクトリ `here`（決められなければ None）とマージ先 `gh_repo`（`GH_REPO` の値、無ければ None）。
    `script` は Bash の Tool に渡したコマンドの全文（ヒアドキュメントの本文を含む。証跡のマーカーを探す）。
    `gh_host` は環境変数 `GH_HOST` の値（無ければ None）。"""

    here: Optional[Path]
    gh_repo: Optional[str]
    script: str = ""
    gh_host: Optional[str] = None


def judge(payload: dict, off: frozenset) -> Tuple[Optional[Verdict], Optional[float]]:
    """エントリポイントが呼ぶ判定と所要のミリ秒。`NDF_HOOK_OFF` で止めていれば `(None, None)`。"""
    if tables.is_off(GUARD_NAME, off):
        return None, None
    began = time.monotonic()
    gh_repo = os.environ.get(_GH_REPO) or None  # noqa: NDF501 利用者の入力: 空の GH_REPO は未設定と同じ
    gh_host = os.environ.get(_GH_HOST) or None  # noqa: NDF501 利用者の入力: 空の GH_HOST は未設定と同じ
    verdict = check(payload, str(payload.get("cwd") or os.getcwd()), gh_repo, gh_host)
    return verdict, round((time.monotonic() - began) * 1000, 3)


def check(raw_payload: object, root: str, gh_repo: Optional[str] = None, gh_host: Optional[str] = None) -> Optional[Verdict]:
    """止める回答か None。Bash の PreToolUse 以外は None。`gh_repo`・`gh_host` は hook の起動時の環境変数 `GH_REPO`・`GH_HOST`。

    GitHub CLI の設定（資格情報も入る `hosts.yml`）は読まない。"""
    text = _command_text(raw_payload)
    if text is None or not _mentions_merge(text):
        return None
    return _script_denial(text, ShellContext(Path(root), gh_repo, text, gh_host), 0)


def _script_denial(text: str, ctx: ShellContext, depth: int) -> Optional[Verdict]:
    """スクリプト 1 つの判定。読めない・深すぎるときは止める。`ctx.here` が None なら作業ディレクトリを決められない。"""
    if depth > _MAX_DEPTH:
        return deny(f"入れ子のスクリプトが深く、本番チャネルへのマージかを確かめられない。{_MERGE_HELP}")
    try:
        parts = list(strict_shell.parts(text))
    except strict_shell.ShellSyntaxError as error:
        return deny(
            f"リダイレクト（{error.operator}）の後ろに転送先が無く、Bash は構文の誤りで実行しない。"
            f"{error.operator} の後ろに転送先（ファイル名など）を書いて打ち直す。"
        )
    except ValueError:
        return deny(f"シェルの字句を読めず、本番チャネルへのマージかを確かめられない。{_MERGE_HELP}")
    return _first_denial(parts, ctx, depth)


def _mentions_merge(text: str) -> bool:
    """字句を読む前の粗い絞り込み（`gh` と、`merge` か本文をファイルから読む引数を含むか）。"""
    return "gh" in text and ("merge" in text or any(flag in text for flag in _BODY_FILE_FLAGS))


def _first_denial(parts: List[Union[List[str], str]], ctx: ShellContext, depth: int = 0) -> Optional[Verdict]:
    """`cd` で作業ディレクトリを、`export GH_REPO=...` でマージ先を移しながら、最初に止める `gh pr merge` の判定。無ければ None。

    サブシェルの `(` で今の値を退避して `)` で戻す。パイプラインと `&` のコマンドの移動は後の文へ持ち越さない。
    """
    saved: List[ShellContext] = []
    for i, raw in enumerate(parts):
        if isinstance(raw, str):
            ctx = _subshell_step(raw, saved, ctx)
            continue
        # 語と転送先の置換は Bash が実行するので、文の種類によらず先に検査する（cd の文・転送先・ヒアドキュメントの本文でも）
        verdict = _scripts_denial(ctx, _substitutions(raw), depth)
        if verdict is not None:
            return verdict
        raw = [word for word in raw if not isinstance(word, strict_shell.Redirect)]
        if not raw:
            continue
        words = _command_words(raw)
        moved = _moved(ctx, raw, words)
        if moved is not None:
            if not _in_own_shell(parts, i):
                ctx = moved
            continue
        # 文の前の一時的な代入（`GH_REPO=x gh ...`）はその文だけの環境にし、後の文へ持ち越さない
        call_ctx = _assigned_ctx(ctx, raw[: len(raw) - len(words)])
        verdict = _statement_denial(call_ctx, words, depth)
        if verdict is not None:
            return verdict
    return None


def _subshell_step(raw: str, saved: List[ShellContext], ctx: ShellContext) -> ShellContext:
    """区切りの字句 1 つの処理。`(` で今の値を `saved` へ退避し、`)` で戻す（退避が無ければ作業ディレクトリを決められない）。"""
    if raw == "(":
        saved.append(ctx)
    elif raw == ")":
        return saved.pop() if saved else ctx._replace(here=None)
    return ctx


def _statement_denial(ctx: ShellContext, words: List[str], depth: int) -> Optional[Verdict]:
    """文 1 つの判定（読めないスクリプト → 中のスクリプト → `gh pr merge` の呼び出しの順）。止めなければ None。"""
    return _unreadable_script_denial(words) or _inner_denial(ctx, words, depth) or _call_verdict(ctx, words)


def _moved(ctx: ShellContext, raw: List[str], words: List[str]) -> Optional[ShellContext]:
    """作業ディレクトリかマージ先を移す文（`cd`・`pushd`・`popd`・代入だけ・`export`・`unset GH_REPO`・`unset GH_HOST`）なら移った後の値。ほかは None。"""
    head = words[:1]
    if head == ["cd"] or head and head[0] in _UNKNOWN_DIR_COMMANDS:
        return ctx._replace(here=_cd(ctx.here, words))
    if not words or head == ["export"]:
        return _assigned_ctx(ctx, raw)
    if head == ["unset"] and (_GH_REPO in words[1:] or _GH_HOST in words[1:]):
        return ctx._replace(gh_repo=None if _GH_REPO in words[1:] else ctx.gh_repo, gh_host=None if _GH_HOST in words[1:] else ctx.gh_host)
    return None


def _in_own_shell(parts: List[Union[List[str], str]], i: int) -> bool:
    """`i` 番目の文が別のシェルで走るか（パイプラインの一部か、`&` で裏で走る）。

    改行で並んだ文は区切りの字句を挟まずに続くので、前後が語の並び（list）のときは区切りではない。
    """
    before = parts[i - 1] if i > 0 and isinstance(parts[i - 1], str) else None
    after = parts[i + 1] if i + 1 < len(parts) and isinstance(parts[i + 1], str) else None
    return before in strict_shell.PIPES or after in strict_shell.PIPES or after == strict_shell.BACKGROUND


def _assigned_ctx(ctx: ShellContext, words: List[str]) -> ShellContext:
    """語の並びの中の `GH_REPO=<値>`・`GH_HOST=<値>` を移した環境。"""
    return ctx._replace(gh_repo=_assigned_value(words, _GH_REPO, ctx.gh_repo), gh_host=_assigned_value(words, _GH_HOST, ctx.gh_host))


def _assigned_value(words: List[str], name: str, current: Optional[str]) -> Optional[str]:
    """語の並びの中の `<name>=<値>` の最後の値（無ければ `current`）。空の値は外す。"""
    for word in words:
        if word.startswith(f"{name}="):
            current = word[len(name) + 1 :] or None  # noqa: NDF501 利用者の入力: 空の GH_REPO=・GH_HOST= は指定を外す
    return current


def _unreadable_script_denial(words: List[str]) -> Optional[Verdict]:
    """中を読めないスクリプトを走らせる文（`-c` 無しのシェル・`source`・`.`）なら止める。"""
    name = os.path.basename(words[0]) if words else ""
    if name in _SOURCES:
        where = f"{name} がファイル"
    elif name in _SHELLS and _shell_script(words) is None:
        where = f"{name} が -c 無しで" + ("標準入力・ヒアドキュメント" if _reads_stdin(words) else "スクリプトのファイル")
    else:
        return None
    return deny(
        f"{where}からスクリプトを読み、中の gh pr merge が本番チャネルへのマージかを確かめられない。`bash -c '...'` で渡すか、{_MERGE_HELP}"
    )


def _reads_stdin(words: List[str]) -> bool:
    """シェルがスクリプトを標準入力から読むか（スクリプトのファイルの引数が無いか、`-s` を持つ）。"""
    it = iter(words[1:])  # リダイレクトは字句を読むときに外してある（strict_shell）
    for word in it:
        if word in ("-o", "+o"):
            next(it, None)
        elif word.startswith("-") and not word.startswith("--") and "s" in word:
            return True
        elif not word.startswith(("-", "+")):
            return False
    return True


def _inner_denial(ctx: ShellContext, words: List[str], depth: int) -> Optional[Verdict]:
    """`bash -c`・`eval` の中のスクリプトの判定。中に `gh` と `merge` が無ければ None。"""
    return _scripts_denial(ctx, _inner_scripts(words), depth)


def _scripts_denial(ctx: ShellContext, scripts: List[str], depth: int) -> Optional[Verdict]:
    """中のスクリプトの並びのうち、最初に止めるものの判定。`gh` と `merge` を含まないスクリプトは読まない。"""
    for inner in scripts:
        if _mentions_merge(inner):
            verdict = _script_denial(inner, ctx, depth + 1)
            if verdict is not None:
                return verdict
    return None


def _substitutions(raw: List[str]) -> List[str]:
    """語と転送先で Bash が実行する置換の中のスクリプト（字句を読むときに `strict_shell.Word.scripts` へ入れたもの）。"""
    return [script for word in raw for script in getattr(word, "scripts", ())]


def _inner_scripts(words: List[str]) -> List[str]:
    found: List[str] = []
    head = os.path.basename(words[0]) if words else ""
    if head == "eval":
        found.append(" ".join(words[1:]))
    elif head in _SHELLS:
        script = _shell_script(words)
        if script is not None:
            found.append(script)
    return found


def _shell_script(words: List[str]) -> Optional[str]:
    """シェルの `-c` の引数。`-c` が無ければ None。"""
    for i, word in enumerate(words[1:-1], start=1):
        if word.startswith("-") and not word.startswith("--") and "c" in word:
            return words[i + 1]
    return None


def _call_verdict(ctx: ShellContext, words: List[str]) -> Optional[Verdict]:
    call = _merge_call(words, ctx.gh_repo)
    if call is not None:
        return _judge(ctx.here, call, ctx.gh_host)
    return _writes_merge_mark(ctx.here, words, ctx.script)


def _comment_call(words: List[str]) -> Optional[List[str]]:
    """`gh pr comment`・`gh issue comment`・`gh api` の呼び出しなら `gh` の後ろの語。ほかは None。"""
    words = _command_words(words)
    if not words or os.path.basename(words[0]) != "gh":
        return None
    positional = [w for w in words[1:] if not w.startswith("-")]
    if positional[:2] in (["pr", "comment"], ["issue", "comment"]) or positional[:1] == ["api"]:
        return words[1:]
    return None


def _writes_merge_mark(here: Optional[Path], words: List[str], text: str) -> Optional[Verdict]:
    """コメントを書く `gh` の呼び出しで、コマンドの全文か本文のファイルにマージの承認の証跡のマーカーがあれば止める（#4409 の決定 7）。

    証跡は NDF の回答の経路（工程の承認ゲート・MVV 判定・`ndf ci answer`）だけが書く。本文のファイルを読めない
    （標準入力 `-`・無いパス）ときは通す。防ぐ相手はうっかりで、読めないコメントをすべて止めると通常のコメントも止まる。
    """
    args = _comment_call(words)
    if args is None:
        return None
    if MERGE_MARK_WORD in text or any(MERGE_MARK_WORD in _body_file(here, path) for path in _body_files(args)):
        return deny(
            f"本文にマージの承認の証跡のマーカー（{MERGE_MARK_WORD}）がある。証跡は承認ゲートへの回答（`ndf answer`・"
            "`ndf plan next --answer <回答> --by human`）だけが書く。Bash のコメントで書かない"
        )
    return None


def _body_files(args: List[str]) -> List[str]:
    """本文をファイルから読む引数の値（`--body-file x`・`--body-file=x`・`-F x`・`--input x`）。"""
    found: List[str] = []
    it = iter(args)
    for word in it:
        if word in _BODY_FILE_FLAGS:
            found.append(next(it, ""))
        elif word.startswith(tuple(f"{flag}=" for flag in _BODY_FILE_FLAGS if flag.startswith("--"))):
            found.append(word.split("=", 1)[1])
    return found


def _body_file(here: Optional[Path], path: str) -> str:
    """本文のファイルの中身（`gh api -F <キー>=@<パス>` の `@` の後ろも読む）。標準入力 `-`・読めないパスは空。"""
    path = path.split("=@", 1)[1] if "=@" in path else path.removeprefix("@")
    if not path or path == "-":
        return ""
    target = Path(os.path.expanduser(path))
    if not target.is_absolute():
        if here is None:
            return ""
        target = here / target
    try:
        return target.read_text(encoding="utf-8")
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 本文のファイルを読めなければ通す（うっかりだけを防ぐ）
        return ""


def _command_text(raw: object) -> Optional[str]:
    if not isinstance(raw, dict) or raw.get("hook_event_name") != "PreToolUse" or raw.get("tool_name") != "Bash":
        return None
    tool_input = raw.get(TOOL_INPUT)
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return command if isinstance(command, str) else None


def _cd(here: Optional[Path], words: List[str]) -> Optional[Path]:
    """移った先の作業ディレクトリ。展開・`-`・`pushd`・`popd` で字句から決められなければ None。"""
    args = words[1:]
    if words[0] != "cd" or any(a.startswith("-") or "$" in a or "`" in a for a in args):
        return None
    target = Path(os.path.expanduser(args[0] if args else "~"))
    if target.is_absolute():
        return target
    return None if here is None else here / target


def _command_words(words: List[str]) -> List[str]:
    """前に付く変数の代入・制御構文の語・包む語を外した、実際に打つコマンドの語。"""
    i = 0
    while i < len(words):
        word = words[i]
        if word in _KEYWORDS or "=" in word.split("/")[0] and not word.startswith("-"):
            i += 1
        elif _is_wrapper(word):
            i = _after_wrapper(words, i + 1)
        else:
            break
    return words[i:]


def _is_wrapper(word: str) -> bool:
    """前に付いても後ろのコマンドを打つ語か（後ろの語のうち gh・シェル・eval から読み直す）。"""
    return os.path.basename(word) in _WRAPPERS


def _after_wrapper(words: List[str], start: int) -> int:
    """包む語の後ろで、打つコマンド（`gh`・シェル・`eval`）の位置。無ければ包む語の直後の語の位置。"""
    for j in range(start, len(words)):
        if os.path.basename(words[j]) in _WRAPPED_TARGETS:
            return j
    return start


def _split_repo(value: Optional[str]) -> Tuple[Optional[str], str]:
    """`[HOST/]OWNER/REPO` のホスト（小文字）と `OWNER/REPO`。

    GitHub CLI（go-gh の `repository.Parse`）が拒む形（空の要素がある・要素が 2 つか 3 つでない。末尾の `/` も空の要素）は、
    元の値をそのまま返す。値は `_LITERAL_REPO` に合わず、作業ディレクトリのリポジトリとも一致しないので、コマンドを示さない。
    """
    if not value:
        return None, ""
    parts = value.split("/")
    return (parts[0].lower(), "/".join(parts[1:])) if len(parts) == 3 and all(parts) else (None, value)


def _long_flag(word: str, rest: Iterator[str]) -> Tuple[str, Optional[str]]:
    """`--name`・`--name=値` の指定。値を取る引数（`_VALUE_FLAGS`）は、`=` が無ければ次の語を値にする。"""
    name, has_value, value = word.partition("=")
    if has_value:
        return name, value
    # 値の要る指定が末尾にあれば値は None（pflag は値の欠落を引数の誤りにする。明示した空の値 `--repo=` の "" とは分ける）
    return name, next(rest, None) if name in _VALUE_FLAGS else None


def _short_flags(word: str, rest: Iterator[str]) -> List[Tuple[str, Optional[str]]]:
    """`-sd` のような短い引数の連なりを、pflag（`parseSingleShortArg`）と同じ規則で読む。

    各字について、直後が `=` で後ろに字があればその後ろを値にして終える（`-s=true`・`-R=x`）。値を取らない指定（未知の字を含む）は
    次の字へ進む（`-s=` の `=` は次の字として読み、未知の指定になる）。値を取る引数（`-R`）は、後ろの字があればそれを値にし
    （`-Rowner/repo`。`-R=` の値は `=`）、無ければ次の語を値にする。次の語も無ければ値を None にする（値の欠落）。定義の無い `-h` は
    ヘルプとして `_HELP_SHORT` を返して終える。`_SHORT_ALIASES` の短い引数は長い名前（`-s` は `--squash`）で返す。"""
    flags: List[Tuple[str, Optional[str]]] = []
    for i in range(1, len(word)):
        shorthands = word[i:]
        short = f"-{shorthands[0]}"
        if short == _HELP_SHORT:
            flags.append((_HELP_SHORT, None))
            break
        name = _SHORT_ALIASES.get(short, short)
        if len(shorthands) > 2 and shorthands[1] == "=":
            flags.append((name, shorthands[2:]))
            break
        if name not in _VALUE_FLAGS:
            flags.append((name, None))
            continue
        flags.append((name, shorthands[1:] or next(rest, None)))
        break
    return flags


def _split_args(args: List[str]) -> Tuple[List[str], List[Tuple[str, Optional[str]]]]:
    """`gh pr merge` の引数を、引数でない語と、指定（名前と値。値を取らない指定の値は None）に分ける。

    値を取る引数（`_VALUE_FLAGS`）の値を、対象と取り違えない。
    """
    positional: List[str] = []
    flags: List[Tuple[str, Optional[str]]] = []
    it = iter(args)
    for word in it:
        if word == "--":
            positional.extend(it)
        elif word.startswith("--"):
            flags.append(_long_flag(word, it))
        elif word.startswith("-") and len(word) > 1:
            shorts = _short_flags(word, it)
            flags.extend(shorts)
            if shorts and shorts[-1][0] == _HELP_SHORT:
                break  # pflag は `-h` でヘルプを表示して読み取りを終える。後ろの語は読まない
        else:
            positional.append(word)
    return positional, flags


def _merge_call(words: List[str], gh_repo: Optional[str] = None) -> Optional[MergeCall]:
    """`gh pr merge` の呼び出し。`-R`・`--repo` が無ければ `gh_repo`（環境変数 `GH_REPO`、`[HOST/]OWNER/REPO`）をマージ先にする。"""
    words = _command_words(words)
    if not words or os.path.basename(words[0]) != "gh":
        return None
    # リダイレクト（`2>/dev/null`）は字句を読むときに外してある。引用した `'>'` は位置引数として残る（strict_shell）
    positional, flags = _split_args(words[1:])
    if positional[:2] != ["pr", "merge"]:
        return None
    flagged = _merge_flags(flags, _split_repo(gh_repo))
    host, repo = flagged.host, flagged.repo
    targets = positional[2:]
    for url in map(_URL_RE.match, targets):
        if url:
            host, repo = _url_host(url.group(0)) or url.group(1).lower(), url.group(2)
            break
    target = targets[0] if targets else None
    return flagged._replace(repo=repo, host=host, target=target, extra=tuple(targets[1:]))


def _url_host(url: str) -> Optional[str]:
    """PR の URL のホスト（小文字）。ユーザー情報とポートを除く（GitHub CLI も `url.Hostname()` で読む）。読めなければ None。"""
    try:
        return urlsplit(url).hostname
    except ValueError:  # noqa: NDF401 利用者の入力: 形の違う URL はホストを読めない
        return None


def _merge_flags(flags: List[Tuple[str, Optional[str]]], repo_of_env: Tuple[Optional[str], str]) -> MergeCall:
    """`gh pr merge` の指定から、マージ先・`--match-head-commit`・方式・表せない指定・読めない値を埋めた呼び出し（対象は空）。"""
    host, repo = repo_of_env
    match_head: Optional[str] = None
    valued: Dict[str, None] = {}
    switches: Dict[str, Optional[str]] = {}
    invalid: List[str] = []
    unexpanded: List[str] = []
    unknown = 0
    missing: List[str] = []
    repo_flag = help_short = body_text = body_file = False
    for name, value in flags:
        if name == _HELP_SHORT:
            help_short = True  # `_split_args` はここで読み取りを終えている
        elif name not in _KNOWN_FLAGS:
            unknown += 1  # GitHub CLI（pflag）は未知の指定で引数の誤りを返す。名前は資格情報が収まりうるので数だけ
        elif name in _VALUE_FLAGS and value is None:
            missing.append(name)  # 値の要る指定の値が無い（pflag の引数の誤り）
        elif name in _REPO_FLAGS:
            # GitHub CLI は空の `--repo` を指定なしとして `GH_REPO` へ戻す（cmdutil の repo_override）
            host, repo = _split_repo(value) if value else repo_of_env
            repo_flag = bool(value)
        elif name in _BODY_TEXT_FLAGS | _BODY_PATH_FLAGS:
            valued[name] = None  # 本文は名前だけ（値を案内に写さない）
            body_text = body_text or name in _BODY_TEXT_FLAGS
            body_file = bool(value) if name in _BODY_PATH_FLAGS else body_file
        elif name == "--match-head-commit":
            match_head = value
        elif name in _VALUE_FLAGS:
            valued[name] = None  # 値を取る指定は名前だけ（本文などを案内に写さない）
        elif value is not None and value not in _PFLAG_TRUE | _PFLAG_FALSE:
            # pflag は読めない値で引数の誤りを返し、後の指定で上書きしない。展開する値は、展開後が読めるかを確かめられない
            (unexpanded if _EXPANDABLE.search(value) else invalid).append(name)
        else:
            switches[name] = _switch(value)  # pflag と同じく、同じ指定は正しく読めた後の値で上書きする
    help_long = switches.pop("--help", "") is None  # `--help` は真偽値で、有効な値が真ならヘルプ（偽なら何もしない）
    method, unsupported = _effective_switches(switches)
    return MergeCall(
        repo,
        host,
        match_head=match_head,
        method=method,
        unsupported=(*valued, *unsupported),
        invalid=tuple(invalid),
        unexpanded=tuple(unexpanded),
        unknown=unknown,
        missing=tuple(missing),
        repo_flag=repo_flag,
        help=help_short or help_long,
        body_text=body_text,
        body_file=body_file,
    )


def _effective_switches(switches: Dict[str, Optional[str]]) -> Tuple[Optional[str], List[str]]:
    """値を取らない指定の最後の値（真なら None）から、マージの方式と、`ndf ci merge` で表せない指定を決める。

    方式は真の方式の指定がちょうど 1 つのときだけ。表せない指定は、真なら名前（`--disable-auto`）、偽や読めない値なら
    `名前=値`（`--disable-auto=false` は解除ではない）で返す。
    """
    methods = [name for name, value in switches.items() if name in _METHOD_FLAGS and value is None]
    method = methods[0][2:] if len(methods) == 1 else None
    unsupported = [name if value is None else f"{name}={value}" for name, value in switches.items() if not (method and name == methods[0])]
    return method, unsupported


def _judge(here: Optional[Path], call: MergeCall, gh_host: Optional[str] = None) -> Optional[Verdict]:
    """worktreeの設定が `automatic` のときと、明示したマージ先が作業ディレクトリのリポジトリと同じだと確かめられないときに止める。

    マージ先の設定を読めないほかの場合（`unknown`・マージ先を明示せず作業ディレクトリを決められない・リポジトリでない）は通す
    （#5133 の決定 5）。マージ先を明示した呼び出しは、作業ディレクトリを調べる行より先に照らす（リポジトリの外から `-R` で打っても
    通さない）。同じかは、所有者名・リポジトリ名と、マージ先のホスト（`_target_host`）とリモートのホストの両方で照らす。マージ先の
    ホストを決められなければ、同じだと確かめられないとして止める（作業ディレクトリの設定を別のホストの PR に当てない）。
    マージ先を明示しない呼び出しは、worktreeの設定だけで決め、リモートの設定は読まない（照らす相手が無く、案内も
    リモートを使わない）。設定が `automatic` なら、リモートを読めなくても止める（届け先の設定は利用者の指定なので、NDF がリモートを
    読めないことを理由に承認を省かない）。
    """
    if call.help:
        return None  # ヘルプを表示するだけで、マージも自動マージの解除もしない。止めずに通す
    repo_root = None if here is None else _repo_root(here)
    gh_host = gh_host.lower() if gh_host else None
    remote_host: Optional[str] = None
    target_host = _target_host(call, gh_host)
    undecided = bool(call.repo) and target_host is None
    if call.repo:
        url = None if repo_root is None else _remote_url(repo_root)
        origin = slug_of_url(url) if url else None
        remote_host = _remote_host(url)
        if origin is None or origin.lower() != call.repo.lower() or undecided or target_host != remote_host:
            return deny(
                f"マージ先 {_shown_repo(call.repo)}（-R・--repo・GH_REPO か Pull Request の URL）は作業ディレクトリ"
                f" {here or '（決められない）'} のリポジトリ（{_shown_repo(origin) if origin else '不明'}）と同じだと確かめられず、"
                "マージ先の設定を読めないため、直の gh pr merge を止めた。"
                + _guide(call, call.repo, _guide_host(call, gh_host, remote_host), undecided)
            )
    elif repo_root is None:
        return None
    verdict = production_merge.automatic_rows(_deliveries(repo_root))
    if verdict is not production_merge.Verdict.AUTOMATIC:
        return None
    return deny(
        f"{repo_root} は本番チャネルへのマージが自動で本番へ届く（{_DELIVERIES_KEY}）。hook の中では Pull Request のマージ先を"
        f"確かめられないため、直の gh pr merge を止めた。" + _guide(call, call.repo, _guide_host(call, gh_host, remote_host), undecided)
    )


def _remote_host(url: Optional[str]) -> Optional[str]:
    """リモートの URL のリポジトリのホスト。GitHub の接続先（`ssh.github.com` を含む。`git_parse.repo_of_url` の定義）は github.com。"""
    if not url:
        return None
    return _GITHUB_HOST if git_parse.repo_of_url(url) else host_of_url(url)


def _target_host(call: MergeCall, gh_host: Optional[str]) -> Optional[str]:
    """マージ先を明示した呼び出しのマージ先のホスト（小文字）。決められなければ None。

    PR の URL・`-R`・`GH_REPO` に書いたホスト、無ければ環境変数 `GH_HOST` で決める。どちらも無ければ決めない。GitHub CLI は
    ホストを省いた `-R`・`GH_REPO` を既定のホストで解決し、既定のホストは設定に登録したホストが 1 件ならそのホストになる
    （github.com とは限らない）。hook はその設定のファイル（資格情報も入る `hosts.yml`）を読まず、作業ディレクトリのリモートの
    ホストでも補わない。
    """
    return call.host or gh_host


def _guide_host(call: MergeCall, gh_host: Optional[str], remote_host: Optional[str]) -> Optional[str]:
    """コマンドを示さない理由に使うホスト。URL・`-R`・`GH_REPO` のホスト・`GH_HOST`・リモートのホストのうち、最初の github.com でない
    もの（#5133 の設計の決定 2 の表の、github.com だと確かめられない条件）。github.com 以外のホストが一つも見つからない場合は、
    マージ先を明示していればマージ先のホスト（`_target_host`。決められなければ None）、明示していなければ None を返す。

    この値は抑止の根拠にだけ使い、画面や代わりの手順の操作先には使わない（`GH_HOST` は PR の URL のホストより弱い。操作先は
    `call.host`、つまり URL・`-R`・`GH_REPO` に書いたホストだけ）。"""
    known = [host for host in (call.host, gh_host, remote_host) if host]
    return next((host for host in known if host != _GITHUB_HOST), _target_host(call, gh_host) if call.repo else None)


def _switch(value: Optional[str]) -> Optional[str]:
    """値を取らない指定の値。値が無いか真（`_PFLAG_TRUE`）なら None、ほか（`false` や読めない値）はその値。"""
    return None if value is None or value in _PFLAG_TRUE else value


def _shown_repo(repo: str) -> str:
    """拒否理由に出すマージ先。形を確かめた `<所有者>/<リポジトリ>` だけを出し、ほかの値は写さない（資格情報が混ざりうる）。"""
    return repo if _LITERAL_REPO.fullmatch(repo) else "（形を確かめられない値）"


def _shown_host(host: str) -> str:
    """拒否理由に出すホスト。形を確かめたホスト名だけを出し、ほかの値は写さない。"""
    return host if _LITERAL_HOST.fullmatch(host) else "（形を確かめられないホスト）"


def _shown_flags(items: Tuple[str, ...]) -> str:
    """拒否理由に出す指定の名前。形を確かめた名前（偽の値 `=false` などは添える）だけを出し、ほかは数だけを出す。"""
    shown: List[str] = []
    for item in items:
        name, _, value = item.partition("=")
        if name in _KNOWN_FLAGS and (not value or value in _PFLAG_FALSE):
            shown.append(item)
    hidden = len(items) - len(shown)
    return "・".join([*shown, *([f"名前を示せない指定 {hidden} 個"] if hidden else [])])


def _guide(call: MergeCall, repo: Optional[str], host: Optional[str], undecided: bool = False) -> str:
    """止めた呼び出しの打ち直しの案内。表の上から順に照らし、最初に当たった行の文を返す（#5133 の詳細設計「hook の案内」）。

    コマンドを示すのは、元の呼び出しと同じ PR を同じ条件でマージできると確かめられるときだけ。`host` は `_guide_host` の値
    （github.com でないホストがあればそのホスト）で、コマンドを示さない理由にだけ使う。画面や代わりの手順で示す操作先は、
    URL・`-R`・`GH_REPO` に書いたホスト（`call.host`）だけにする。案内には利用者が書いた値を写さず、形を確かめたホスト名・所有者名・リポジトリ名・
    番号と指定の名前だけを出す。`undecided` は、マージ先を明示したのにホストを決められない（`_target_host` が None）こと。
    """
    return _host_refusal(call, host, undecided) or _call_refusal(call, repo) or _command_guide(call)


def _host_refusal(call: MergeCall, host: Optional[str], undecided: bool = False) -> Optional[str]:
    """GitHub CLI が何もしない呼び出しと、操作か接続先のために `ndf ci merge` を示せない呼び出しの案内。無ければ None。

    先に `_argument_refusal`（引数の誤り）を照らし、何もしない呼び出しには解除もマージも勧めない。次に、マージ先を
    明示したのにホストを決められない呼び出し（`undecided`）に、ホストを補う形を求める。自動マージの解除の画面も、どのホストの
    PR かを決めてから案内する。最後に自動マージの解除と、github.com でない接続先を見る。
    """
    refusal = _argument_refusal(call)
    if refusal:
        return refusal
    if undecided:
        return _undecided_host_way(call)
    if [name for name in _EXCLUSIVE_FLAGS if name in call.unsupported] == ["--disable-auto"]:
        if call.body_file:
            # GitHub CLI は解除の前に本文のファイルを読み、読めなければ何もしない。hook は読めるかを確かめない
            return (
                " 元の呼び出しは自動マージの解除（--disable-auto）だが、GitHub CLI は解除の前に -F・--body-file のファイルを読み、"
                "読めなければ何もしない。hook はそのファイルを読めるかを確かめないので、解除の手順は示さない。"
                "解除には本文は要らないので、-F・--body-file を外して打ち直す。"
            )
        where = f"マージ先 {_shown_host(call.host)} の" if call.host else "マージ先のホストの"
        return (
            " 元の呼び出しは自動マージの解除（--disable-auto）で、マージではない。`ndf ci merge` では解除できない。"
            f"マージはせず、{where} Pull Request の画面で自動マージを解除する（Disable auto-merge）。"
        )
    if host is not None and host != _GITHUB_HOST:
        return (
            " `ndf ci merge` は github.com の Pull Request だけを扱う。マージ先のホスト（PR の URL・-R・GH_REPO・GH_HOST・"
            f"作業ディレクトリのリモート）に {_shown_host(host)} がある。" + _other_host_way(call)
        )
    return None


def _argument_refusal(call: MergeCall) -> Optional[str]:
    """GitHub CLI が引数の誤りで終える呼び出しの案内。無ければ None。

    GitHub CLI と同じ順に照らす。指定の読み取り（pflag。無い指定・値の欠落・読めない値）、位置引数の数（cobra の `Args`）、
    `--repo` と対象の組み合わせ・方式の重複・同時に受けない指定・本文の指定の重複（`gh pr merge` の RunE）。ヘルプを表示するだけの
    呼び出し（cobra は引数の検査の前に表示して終える）は、`_judge` が止めずに通すのでここには来ない。
    """
    if call.unknown:
        return (
            f" 元の呼び出しには、gh pr merge に無い指定が {call.unknown} 個ある。GitHub CLI は無い指定を見つけた時点で引数の誤りで"
            f"終わり、何もしない。指定の名前と綴りを {_HELP_COMMAND} で確かめ、引数を見直してから打ち直す。"
        )
    if call.missing:
        return (
            f" 元の呼び出しの {_shown_flags(call.missing)} に値が無い。GitHub CLI は値の無い指定を引数の誤りとして終わり、何もしない。"
            "値を書いて打ち直す。"
        )
    if call.invalid:
        return (
            f" 元の呼び出しの {_shown_flags(call.invalid)} の値は、GitHub CLI が真偽値として読めない値で、元の呼び出しは引数の誤りで"
            "終わり、何もしない。値を直してから打ち直す。"
        )
    if call.unexpanded:
        return (
            f" 元の呼び出しの {_shown_flags(call.unexpanded)} の値は、シェルが展開するので、hook は GitHub CLI が受け取る値を確かめられない。"
            "その指定を、値を付けない形（真のとき）か、外した形（偽のとき）で書いて打ち直す。"
        )
    return _count_refusal(call)


def _count_refusal(call: MergeCall) -> Optional[str]:
    """位置引数の数と、`gh pr merge` が 1 つしか受けない指定の誤り（`_argument_refusal` の後半）。無ければ None。"""
    if call.extra:
        return (
            f" 対象の後ろに引数が {len(call.extra)} 個残っている。GitHub CLI は対象を 1 つしか受けず、2 つ以上なら引数の誤りで"
            "終わり、何もしない。展開される値なら展開後の数を確かめられない。Pull Request の番号か URL を 1 つだけ書いて打ち直す。"
        )
    if call.repo_flag and call.target is None:
        return (
            " 対象を省いた呼び出しに -R・--repo を付けると、GitHub CLI は引数の誤りで終わり、何もしない。"
            "Pull Request の番号か URL を付けて打ち直す。"
        )
    methods = [name for name in sorted(_METHOD_FLAGS) if name in call.unsupported]
    if len(methods) > 1:
        return (
            f" GitHub CLI は {'・'.join(sorted(_METHOD_FLAGS))} を 1 つしか受けず、元の呼び出し（{'・'.join(methods)}）は引数の誤りで"
            "終わり、何もしない。方式を 1 つに決めてから打ち直す。"
        )
    exclusive = [name for name in _EXCLUSIVE_FLAGS if name in call.unsupported]
    if len(exclusive) > 1:
        return (
            f" GitHub CLI は {'・'.join(_EXCLUSIVE_FLAGS)} を 1 つしか受けず、元の呼び出し（{'・'.join(exclusive)}）は引数の誤りで"
            "終わり、何もしない。どの操作をするかを決めてから打ち直す。"
        )
    if call.body_text and call.body_file:
        return (
            " GitHub CLI は本文の指定（-b・--body と -F・--body-file）を 1 つしか受けず、元の呼び出しは引数の誤りで終わり、何もしない。"
            "どちらかを外して打ち直す。"
        )
    return None


def _undecided_host_way(call: MergeCall) -> str:
    """マージ先を明示したのにホストを決められない呼び出しに、ホストを補う形を求める。

    PR の URL のほか、`-R` にホストを足して元の対象（番号・ブランチ名）のまま打ち直す形も示す（ブランチ名で指定した利用者に、
    PR の URL を調べる手順を増やさない）。所有者名・リポジトリ名は、形を確かめた値だけを出す。
    """
    repo = call.repo if call.repo and _LITERAL_REPO.fullmatch(call.repo) else "<所有者>/<リポジトリ>"
    # GitHub CLI は空でない `-R` に対象を求めるので、対象を省いた呼び出しには、ホストと対象を一度に補う形を示す
    target = "元の対象（番号かブランチ名）のまま" if call.target is not None else "Pull Request の番号（かブランチ名）を付けて"
    return (
        " マージ先のホストが -R・GH_REPO・GH_HOST に無い。GitHub CLI はホストを設定から選ぶ（登録したホストが 1 件ならそのホスト）ので、"
        "どのホストの Pull Request か確かめられない。hook は資格情報の入る GitHub CLI の設定のファイルを読まない。"
        "ホストを含む Pull Request の URL（https://<ホスト>/<所有者>/<リポジトリ>/pull/<番号>）を書くか、"
        f"`-R <ホスト>/{repo}` のように -R にホストを足し、{target}打ち直す。"
    )


def _other_host_way(call: MergeCall) -> str:
    """別のホストの PR をマージする手順の案内。対象・操作先のホスト・元の操作が確定したときだけ、代わりの手順を示す。

    操作先のホストは URL・`-R`・`GH_REPO` に書いたホスト（`call.host`）だけにする。`GH_HOST` やリモートのホストは、抑止の根拠には
    なっても、GitHub CLI が PR の URL のホストを優先するので、操作先とは限らない。画面のマージは元の方式を選べるときだけ勧める。

    別のホストでは、完全な SHA かを先に照らし、その後に引き継げない指定、対象とマージ先を照らす。`--match-head-commit` が
    あれば、head の一致の条件を保てる手順だけを示す。GitHub CLI はマージ先が merge queue を必須にしていればキューに入れるが、
    hook はその設定を確かめられないので、REST API の直接のマージは、キューが必須でないと確かめたときの手順としてだけ示す。
    """
    if call.match_head is not None and not _FULL_SHA.fullmatch(call.match_head.lower()):
        return (
            "--match-head-commit の値は完全な SHA（40 桁）ではなく、元の呼び出しは head と一致せずマージされない。"
            "確かめたコミットの完全な SHA（40 桁）を --match-head-commit に書いて打ち直す。"
        )
    if call.unsupported:
        return (
            f"元の呼び出しの指定（{_shown_flags(call.unsupported)}）のため、直接のマージと同じ操作だと確かめられず、代わりの手順は"
            "示さない。マージするなら、これらの指定を外して打ち直す。"
        )
    if call.target is None:
        return "対象を省いた呼び出しは、作業中のブランチの設定が追跡する Pull Request を対象にする。Pull Request の URL を補って打ち直す。"
    target_fixed = _LITERAL_TARGET.fullmatch(call.target) or _LITERAL_URL.fullmatch(call.target)
    if not (target_fixed and call.repo and _LITERAL_REPO.fullmatch(call.repo)):
        return (
            "対象かマージ先に、変数・ブレース・ワイルドカードなどシェルが展開しうる記号か、案内で扱えない文字・形がある。"
            "Pull Request の URL を、それらを使わずに書いて打ち直す。"
        )
    host = call.host
    if host is None or not _LITERAL_HOST.fullmatch(host):
        return (
            "マージ先のホストを PR の URL・-R・GH_REPO で確かめられず、どのホストの Pull Request を操作するかを示せない。"
            "ホストを含む Pull Request の URL を書いて打ち直す。"
        )
    if call.match_head is None:
        return _screen_merge_way(call, host)
    method = f"merge_method に {call.method}" if call.method else "merge_method に選んだ方式（元の呼び出しは方式を選んでいない）"
    return (
        f"元の呼び出しは、PR の head が {call.match_head} と一致するときだけマージする。画面のマージボタンはこの条件を確かめないので使わない。"
        "マージ先のブランチが merge queue を必須にしていると、GitHub CLI は直接マージせずにキューへ入れ、方式もキューの設定に従う。"
        "hook はその設定を確かめられないので、REST API の直接のマージを元の呼び出しと同じ操作としては示さない。"
        f"マージ先のブランチの設定で merge queue が必須でないと確かめたときだけ、承認を得たうえで、{host} の REST API の Pull Request のマージに、"
        f"sha に {call.match_head}、{method} を渡してマージする。必須なら、承認を得た手順でキューへ入れる。"
    )


def _screen_merge_way(call: MergeCall, host: str) -> str:
    """`--match-head-commit` の無い別のホストの呼び出しに、画面でのマージを、元の方式を引き継いで案内する。"""
    where = f"マージ先 {host} の Pull Request の画面"
    if call.method is None:
        return (
            "元の呼び出しはマージの方式（merge・squash・rebase）を選んでいない。方式を決めてから、"
            f"{where}でその方式を選ぶか、承認を得た手順でその方式でマージする。"
        )
    label = _SCREEN_METHODS[f"--{call.method}"]
    return (
        f"{where}で、元の呼び出しと同じ方式（--{call.method}。画面では {label}）を選んでマージするか、承認を得た手順で同じ方式で"
        "マージする。その方式を選べない（リポジトリの設定で許可されていない）なら、ほかの方式ではマージしない。"
    )


def _call_refusal(call: MergeCall, repo: Optional[str]) -> Optional[str]:
    """元の呼び出しの指定を同じ条件で引き継げないときの案内（コマンドを示さない）。引き継げれば None。"""
    if call.unsupported:
        return (
            f" 元の呼び出しの指定（{_shown_flags(call.unsupported)}）は `ndf ci merge` で表せず、同じ条件でマージできない。"
            "マージするなら、これらの指定を外して打ち直す。"
        )
    if call.match_head is not None and not _FULL_SHA.fullmatch(call.match_head.lower()):
        return (
            " --match-head-commit の値は完全な SHA（40 桁）ではなく、`ndf ci merge` へそのまま引き継ぐと条件が変わる。"
            "確かめたコミットの完全な SHA（40 桁）を --match-head-commit に書いて打ち直す。"
        )
    if (call.target is not None and not _LITERAL_TARGET.fullmatch(call.target)) or (repo and not _LITERAL_REPO.fullmatch(repo)):
        return (
            " 対象かマージ先に、変数・ブレース・ワイルドカードなどシェルが展開しうる記号か、案内で扱えない文字・形がある。"
            "そのまま引き継げないので、Pull Request の番号か URL を、それらを使わずに書いて打ち直す。"
        )
    if call.target is None:
        return (
            " 対象を省いた呼び出しは、作業中のブランチの設定が追跡する Pull Request を対象にし、ブランチ名からは決められない。"
            "Pull Request の番号か URL を補って打ち直す。"
        )
    if not call.repo:
        return (
            " マージ先を書いていないので、同じ Pull Request を指すと確かめられない。Pull Request の URL か、"
            "`-R <ホスト>/<所有者>/<リポジトリ>` と番号（またはブランチ名）を付けて打ち直す。"
        )
    if ":" in call.target and not _PR_NUMBER.fullmatch(call.target):
        return " 対象が <所有者>:<ブランチ> の形なので、Pull Request の番号か URL を付けて打ち直す。"
    return None


def _command_guide(call: MergeCall) -> str:
    """マージ先・対象・方式・`--match-head-commit` を引き継いだ `ndf ci merge` の案内（`_call_refusal` が None のときだけ呼ぶ）。"""
    if call.repo is None or call.target is None:
        raise ValueError("マージ先と対象のある呼び出しだけを案内する")
    # 番号は、対象の全体が番号か PR の URL のときだけ取り出す（`fix/pull/5085` はブランチ名）
    number = _PR_NUMBER.fullmatch(call.target)
    target = ["--pr", number.group(1)] if number else ["--pr-head", call.target]
    command = [identity.FIXED_WORDS["entrypoint"], "ci", "merge", "--repo", call.repo, *target]
    if call.match_head is not None:
        command += ["--match-head-commit", call.match_head]
    if call.method is None:
        return (
            " マージの方式がまだ選ばれていない。選んだ方式（merge・squash・rebase）を末尾の --method の後ろに足して打つ"
            f"（書式: `{_command_text_of(command)} --method`）。"
        )
    return f" 次のコマンドで打つ: `{_command_text_of(command)} --method {shlex.quote(call.method)}`"


def _command_text_of(words: List[str]) -> str:
    """`ndf ci merge` の語を、シェルの引数 1 つずつに引用してつないだコマンド。"""
    return " ".join(shlex.quote(word) for word in words)


def _repo_root(here: Path) -> Optional[Path]:
    for candidate in (here, *here.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _git_dir(repo_root: Path) -> Optional[Path]:
    """設定を持つ git のディレクトリ。worktree の `.git` ファイルは共通のディレクトリまでたどる。"""
    dot = repo_root / ".git"
    if dot.is_dir():
        return dot
    try:
        line = dot.read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: .git を読めなければ git のディレクトリは無い
        return None
    if not line.startswith("gitdir:"):
        return None
    gitdir = (repo_root / line[len("gitdir:") :].strip()).resolve()
    try:
        common = (gitdir / "commondir").read_text(encoding="utf-8").strip()
    except OSError:
        return gitdir
    return (gitdir / common).resolve()


def _linked_git_dir(dot: Path) -> Optional[Path]:
    """`gitdir: <X>` のファイルが指す管理ディレクトリの実パス（`X` は `.git` を持つディレクトリから解く）。"""
    try:
        line = dot.read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: .git を読めなければメインディレクトリは求められない
        return None
    if not line.startswith("gitdir:"):
        return None
    return Path(os.path.realpath(dot.parent / line[len("gitdir:") :].strip()))


def _config_value(raw: str) -> str:
    """git の設定の値を読む。エスケープを外し、二重引用符の外の `#`・`;` から後ろはコメントとして除く。"""
    out: list[str] = []
    quoted = False
    for found in _CONFIG_CHAR.finditer(raw.strip()):
        escaped, quote, char = found.groups()
        if quote:
            quoted = not quoted
            continue
        if char in ("#", ";") and not quoted:
            break
        out.append(escaped or char)
    return "".join(out).strip()


def _config_lines(text: str) -> Iterator[Tuple[str, str]]:
    """git の config の見出し以外の行を、属するセクションの見出し（最初の見出しより前は空）との組で返す。どちらも前後の空白を除く。"""
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            section = line
        else:
            yield section, line


def _core_worktree(common: Path) -> Optional[Path]:
    """共通ディレクトリの `config` の `core.worktree` が指すディレクトリ（相対の値は共通ディレクトリから解く）。無ければ None。"""
    try:
        text = (common / "config").read_text(encoding="utf-8")
    except OSError:  # noqa: NDF401 ファイル: 設定を読めなければ core.worktree は無い
        return None
    found = None
    for section, line in _config_lines(text):
        key, has_value, value = line.partition("=")
        if section.lower() != "[core]" or not has_value or key.strip().lower() != "worktree":
            continue
        value = _config_value(value)
        found = Path(os.path.realpath(common / value)) if value else None
    return found


def main_dir_of(root: Path) -> Optional[Path]:
    """`.git` を持つ `root` のリポジトリの主 worktree の最上位。git を起動せず、ファイルを読んで求める（求められなければ None）。

    定義は `adapters.git.main_worktree_of` と同じ（git ディレクトリと共通ディレクトリが同じ worktree）。共通の git の
    ディレクトリの親はメインディレクトリとみなさず、候補の `.git` が同じ共通ディレクトリを指すときだけ返す。
    """
    dot = root / ".git"
    if dot.is_dir():
        return root
    gitdir = _linked_git_dir(dot)
    if gitdir is None:
        return None
    try:
        text = (gitdir / "commondir").read_text(encoding="utf-8")
    except FileNotFoundError:  # commondir が無いのは管理ディレクトリを外に保存するメインディレクトリ（--separate-git-dir）
        return root
    except OSError:  # noqa: NDF401 ファイル: commondir を読めなければメインディレクトリは求められない
        return None
    common = Path(os.path.realpath(gitdir / text.strip()))
    configured = _core_worktree(common) if common.name != ".git" else None  # サブモジュールなど
    candidate = configured if configured is not None else common.parent
    found = candidate / ".git"
    if found.is_dir():
        return candidate if Path(os.path.realpath(found)) == common else None
    return candidate if found.is_file() and _linked_git_dir(found) == common else None


def _remote_url(repo_root: Path) -> Optional[str]:
    """リモート名（メインディレクトリの `.ndf/worktree.json` の `remote`、無ければ既定）の URL。読めなければ None。

    linked worktree からもメインディレクトリ（`main_dir_of`）の設定を読む（`Git.remote()` と同じ設定）。
    """
    git_dir = _git_dir(repo_root)
    main_dir = main_dir_of(repo_root)
    if git_dir is None or main_dir is None:
        return None
    try:
        header = f'[remote "{git_mod.remote_of(main_dir)}"]'
        text = (git_dir / "config").read_text(encoding="utf-8")
    except (OSError, git_mod.RemoteError):  # noqa: NDF401 ファイル: 設定か設定を読めなければリモートは不明
        return None
    for section, line in _config_lines(text):
        if section == header and line.replace(" ", "").startswith("url="):
            return line.split("=", 1)[1].strip()
    return None


def _remote_slug(repo_root: Path) -> Optional[str]:
    """リモートの URL の `owner/repo`。読めなければ None。"""
    url = _remote_url(repo_root)
    return slug_of_url(url) if url else None


def host_of_url(url: str) -> Optional[str]:
    """git の URL（https・ssh・scp の形）のホスト（小文字）。読めなければ None。"""
    tail = url.strip()
    if "://" in tail:
        try:
            return urlsplit(tail).hostname
        except ValueError:  # noqa: NDF401 利用者の入力: 形の違う URL はホストを読めない
            return None
    found = re.match(r"(?:[^@/\s]+@)?([^:/\s]+):", tail)
    return found.group(1).lower() if found else None


def slug_of_url(url: str) -> Optional[str]:
    """git の URL（https・ssh・scp の形）の `owner/repo`。"""
    tail = url.rstrip("/")
    if tail.endswith(".git"):
        tail = tail[: -len(".git")]
    parts = tail.replace(":", "/").split("/")
    return "/".join(parts[-2:]) if len(parts) >= 2 and all(parts[-2:]) else None


def _deliveries(repo_root: Path) -> object:
    """ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）。ファイルを読めなければ None。

    届け先の規則（`release.deliveries` と `release.cd` の読み方）は判定の部品 `core.production_merge` が持つ（#4409 の決定 2）。
    """
    try:
        data = json.loads((repo_root / _PROJECT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 設定を読めないことを None で返し、判定の部品が unknown にする
        return None
    return data.get(_SECTION) if isinstance(data, dict) else None
