"""文書の本文がコマンドとして動く書き方の guard（#3699・#6218）。

区切りを引用符で囲まないヒアドキュメントの本文のコマンド置換と、文書の引数の二重引用符の中のバッククォートを止める。

区切りを引用符で囲まない（`<<EOF`・`<<-EOF`）と、シェルは本文のバッククォートと `$(` をコマンドとして実行する。
AI が文書の断片（`` `パス` ``）を本文に入れると、そのパスがコマンドとして動く。

- 止めるのは、本文（区切りの行まで）にバッククォートか `$(` がある呼び出しだけ
- 引用符で囲んだ区切り（`<<'EOF'`・`<<"EOF"`・`<<\\EOF`）・変数だけの本文・ヒアドキュメントの無いコマンドは通す
- here-string（`<<<`）はヒアドキュメントではないので見ない
- 文書の引数（`--body`・`--title`・`git` の `-m` など）は、二重引用符の中に直に書いたバッククォートだけを止める。`"$(…)"` は通す
- 止めた記録は hook の計測（guard の名前 `heredoc`・判定 `deny`）に残る
"""

from __future__ import annotations

import os
import re

from ndf.domains.hooks import strict_shell
from ndf.domains.hooks.context import _SHELLS, _is_c_option
from ndf.domains.hooks.verdict import Verdict, deny

# ヒアドキュメントの開きと、区切りの語の字面（引用・エスケープ・メタ文字でない字の並び。`\"` の対は `bash -c "…"` の中の引用）
_OPEN = re.compile(r"""(?<!<)<<-?\s*((?:'[^']*'|"[^"]*"|\\"[^"]*\\"|\\.|[^\s;&|()<>'"\\`])+)""")
# 終わりの行が無くても開きと読む区切りの語。ほかの形は、ビットシフト（`1<<3`）と見分けるため終わりの行があるときだけ読む
_PLAIN_WORD = re.compile(r"""(['"]?)[A-Za-z_][A-Za-z0-9_]*\1""")
_QUOTING = re.compile(r"""['"\\]""")
_HELP = (
    "区切りを引用符で囲んで（<<'EOF'）打ち直す。"
    "本文で値を使うなら、環境変数で渡してスクリプトの中で読む（例: NAME=値 python3 - <<'EOF' の中で os.environ[\"NAME\"]）"
)
# 文書の本文を値に取るオプション。長い名前はどのコマンドでも、短い名前はコマンドごとに見る
_TEXT_OPTIONS = frozenset({"--body", "--title", "--notes", "--message", "--subject", "--description", "--comment"})
_SHORT_TEXT_OPTIONS = {"git": re.compile(r"-[A-Za-z]*?m"), "gh": re.compile(r"-[A-Za-z]*?[btn]")}
_TEXT_HELP = (
    "本文はファイル（gh は --body-file・--notes-file、git commit は -F）か、区切りを引用符で囲んだヒアドキュメント"
    "（\"$(cat <<'EOF' … EOF)\"）で渡し、題などの短い文は単一引用符で囲む。コマンドの結果を入れるなら $(…) で書く"
)


def unquoted_substitution(command: str) -> str | None:
    """区切りを引用符で囲まず、本文にバッククォートか `$(` があるヒアドキュメントの区切りの語。無ければ None。

    開きを見つけたら（引用符の有無によらず）区切りの行までの本文を読み飛ばし、その次の行から開きを探し直す。
    本文の中の `<<EOF` の文字（ヒアドキュメントを説明する文書など）は、シェルが開きとして読まないので開きとしない。
    1 行に開きが並べば、本文はその順に続く。
    """
    lines = command.split("\n")
    i = 0
    while i < len(lines):
        start = i + 1
        for m in _OPEN.finditer(lines[i]):
            word = _QUOTING.sub("", m.group(1))
            if not _PLAIN_WORD.fullmatch(m.group(1)) and not _closes(lines[start:], word):
                continue
            end = _end(lines, start, word)
            body = "\n".join(lines[start:end])
            if word == m.group(1) and ("`" in body or "$(" in body):
                return word
            start = end + 1
        i = start
    return None


def _end(lines: list[str], start: int, word: str) -> int:
    """`start` 行目から探した、区切りの語 `word` だけの行の番号。区切りが無ければ行の数（末尾まで本文）。"""
    return next((j for j in range(start, len(lines)) if lines[j].strip() == word), len(lines))


def _closes(lines: list[str], word: str) -> bool:
    """`lines` に区切りの語 `word` だけの行があるか。`bash -c "…"` などの中では、外側の閉じる引用と括弧が後ろに付いてよい。"""
    return any(line.strip() == word or line.strip().rstrip("\"')") == word for line in lines)


def backquoted_text_option(command: str) -> str | None:
    """値の二重引用符の中に直にバッククォートがある、文書の引数のオプション。無ければ None。

    コマンド置換と `bash -c` 系の中のコマンドも見る。シェルが構文の誤りで実行しない文は None。
    """
    if "`" not in command:
        return None
    try:
        commands = [part for part in strict_shell.parts(command) if not isinstance(part, str)]
    except ValueError:  # noqa: NDF401 利用者の入力: 構文の誤りの文はシェルも実行しない
        return None
    for tokens in commands:
        words = [token for token in tokens if not isinstance(token, strict_shell.Redirect)]
        found = _backquoted_option(words)
        if found:
            return found
        for script in _scripts_run_by(tokens, words):
            found = backquoted_text_option(script)
            if found:
                return found
    return None


def _backquoted_option(words: list[str]) -> str | None:
    """単純なコマンド 1 つの語のうち、値にバッククォートがある文書の引数のオプション。値は次の語か、同じ語の続き。"""
    short: list[re.Pattern[str]] = []
    previous = ""
    for word in words:
        if any(isinstance(script, strict_shell.QuotedBackquote) for script in getattr(word, "scripts", ())):
            name, equals, _ = word.partition("=")
            if equals and name in _TEXT_OPTIONS:
                return name
            if previous in _TEXT_OPTIONS or any(option.fullmatch(previous) for option in short):
                return previous
            attached = next((m for option in short if (m := option.match(word))), None)
            if attached:
                return attached.group()
        name = os.path.basename(word)
        if name in _SHORT_TEXT_OPTIONS:
            short.append(_SHORT_TEXT_OPTIONS[name])
        previous = word
    return None


def _scripts_run_by(tokens: list[str], words: list[str]) -> list[str]:
    """コマンドの語の中の置換のスクリプトと、`bash -c` 系の引数のスクリプト。"""
    scripts = [script for token in tokens for script in getattr(token, "scripts", ())]
    if any(os.path.basename(word) in _SHELLS for word in words):
        scripts += [str(word) for option, word in zip(words, words[1:]) if _is_c_option(option)]
    return scripts


def check(ctx, svc) -> Verdict | None:
    word = unquoted_substitution(ctx.command)
    if word is not None:
        return deny(
            f"区切りを引用符で囲まないヒアドキュメント（<<{word}）の本文にバッククォートか $( があり、"
            f"シェルが本文をコマンドとして実行するので止めた。{_HELP}"
        )
    option = backquoted_text_option(ctx.command)
    if option is not None:
        return deny(
            f"文書の引数（{option}）の二重引用符の中にバッククォートがあり、シェルが本文をコマンドとして実行するので止めた。{_TEXT_HELP}"
        )
    return None
