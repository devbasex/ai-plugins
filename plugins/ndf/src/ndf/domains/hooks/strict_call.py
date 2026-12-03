"""直の `gh pr merge` の引数を、GitHub CLI（cobra と pflag）と同じ規則で読む（`strict` の guard の部品。#5133）。

読んだ結果は `MergeCall` に入れ、マージ先・対象・方式のほか、GitHub CLI が引数の誤りで終える指定やヘルプの表示を見分ける。
利用者が書いた値は、案内に写さないよう名前か有無だけを持つ。標準ライブラリだけで書く（`strict` と同じくシステムの python3 でも動く）。
"""

from __future__ import annotations

import re
from typing import Dict, Iterator, List, NamedTuple, Optional, Tuple
from urllib.parse import urlsplit

_URL_RE = re.compile(r"^https?://([^/]+)/([^/]+/[^/]+)/pull/[0-9]+")
# `gh pr merge` の値を取る引数（`gh help pr merge` の FLAGS。`--flag=値` の形も値つきとして読む）
_VALUE_FLAGS = frozenset(
    {"-A", "--author-email", "-b", "--body", "-F", "--body-file", "-t", "--subject", "--match-head-commit", "-R", "--repo"}
)
# 短い名前を長い名前に変える方式の指定（同じ指定の後の値を有効にするため、名前を 1 つにそろえる）
_SHORT_ALIASES = {"-m": "--merge", "-s": "--squash", "-r": "--rebase"}
# マージの方式を選ぶ引数
_METHOD_FLAGS = frozenset(_SHORT_ALIASES.values())
# GitHub CLI は `--help` を真偽値の指定として定義し、`-h` を定義しない。pflag は定義の無い `-h` に達した時点でヘルプを表示して
# 読み取りを終える（後の指定や `-h=false` では取り消せない）
_HELP_SHORT = "-h"
# マージの本文の指定（`-b`・`--body` と、ファイルから読む `-F`・`--body-file`）
_BODY_TEXT_FLAGS = frozenset({"-b", "--body"})
_BODY_PATH_FLAGS = frozenset({"-F", "--body-file"})
# 空と確定できる値（シェルが引用を外すと空になる語）
_EMPTY_WORDS = frozenset({"", '""', "''"})
# pflag の真偽値の引数が真と読む値（`strconv.ParseBool`。`--flag=値` の値）
_PFLAG_TRUE = frozenset({"1", "t", "T", "true", "TRUE", "True"})
# pflag の真偽値の引数が偽と読む値。真とも偽とも読めない値は、GitHub CLI が引数の誤りで止める
_PFLAG_FALSE = frozenset({"0", "f", "F", "false", "FALSE", "False"})
# GitHub CLI が 1 つしか受けない、自動マージとマージの条件の指定（`gh pr merge` の引数の検査）
_EXCLUSIVE_FLAGS = ("--auto", "--disable-auto", "--admin")
# `-R`・`--repo`
_REPO_FLAGS = frozenset({"-R", "--repo"})
# シェルが展開しうる字（変数・置換・ブレース・ワイルドカード・チルダ）。真偽値の指定の値にあれば、展開後の値を確かめられない
_EXPANDABLE = re.compile(r"[$`{}*?\[~]")
# `gh pr merge` が受ける指定（`gh help pr merge` の FLAGS と、継承した `--help`）。ほかの名前は GitHub CLI が引数の誤りで終える。
# 拒否理由にはこの名前だけを出し、ほかは数だけを出す（名前の字にも資格情報が収まる）。`_SHORT_ALIASES` の短い名前は解析で
# 長い名前に変えるので入れない
_KNOWN_FLAGS = frozenset({*_EXCLUSIVE_FLAGS, "-d", "--delete-branch", "--help"}) | _VALUE_FLAGS | _METHOD_FLAGS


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
    有効な値が空でないと確定したか（GitHub CLI がファイルを読む）、`body_file_unsure` は `-F`・`--body-file` の有効な値がシェルの
    展開を含み、展開後に空かを確かめられないか。`help` は、ヘルプを表示するだけで終わると確定できたときだけ真にする。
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
    body_file_unsure: bool = False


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
        name = _SHORT_ALIASES[short] if short in _SHORT_ALIASES else short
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


def _url_host(url: str) -> Optional[str]:
    """PR の URL のホスト（小文字）。ユーザー情報とポートを除く（GitHub CLI も `url.Hostname()` で読む）。読めなければ None。"""
    try:
        return urlsplit(url).hostname
    except ValueError:  # noqa: NDF401 利用者の入力: 形の違う URL はホストを読めない
        return None


class _FlagReading:
    """`gh pr merge` の指定を前から順に読む途中の値（`_merge_flags` が使う）。"""

    def __init__(self, repo_of_env: Tuple[Optional[str], str]) -> None:
        self.repo_of_env = repo_of_env
        self.host, self.repo = repo_of_env
        self.match_head: Optional[str] = None
        self.valued: Dict[str, None] = {}
        self.switches: Dict[str, Optional[str]] = {}
        self.invalid: List[str] = []
        self.unexpanded: List[str] = []
        self.missing: List[str] = []
        self.unknown = 0
        self.repo_flag = self.help_short = self.body_text = self.body_file = self.body_file_unsure = False

    def read(self, name: str, value: Optional[str]) -> None:
        """指定を 1 つ読む。"""
        if name == _HELP_SHORT:
            self.help_short = True  # `_split_args` はここで読み取りを終えている
        elif name not in _KNOWN_FLAGS:
            self.unknown += 1  # GitHub CLI（pflag）は未知の指定で引数の誤りを返す。名前は資格情報が収まりうるので数だけ
        elif name in _VALUE_FLAGS:
            self._read_valued(name, value)
        elif value is not None and value not in _PFLAG_TRUE | _PFLAG_FALSE:
            # pflag は読めない値で引数の誤りを返し、後の指定で上書きしない。展開する値は、展開後が読めるかを確かめられない
            (self.unexpanded if _EXPANDABLE.search(value) else self.invalid).append(name)
        else:
            self.switches[name] = _switch(value)  # pflag と同じく、同じ指定は正しく読めた後の値で上書きする

    def _read_valued(self, name: str, value: Optional[str]) -> None:
        """値を取る指定を読む。値の無い指定は pflag の引数の誤り。ほかの値は名前だけ持つ（本文などを案内に写さない）。"""
        if value is None:
            self.missing.append(name)
        elif name in _REPO_FLAGS:
            # GitHub CLI は空の `--repo` を指定なしとして `GH_REPO` へ戻す（cmdutil の repo_override）
            self.host, self.repo = _split_repo(value) if value else self.repo_of_env
            self.repo_flag = bool(value)
        elif name == "--match-head-commit":
            self.match_head = value
        else:
            self.valued[name] = None
            self.body_text = self.body_text or name in _BODY_TEXT_FLAGS
            if name in _BODY_PATH_FLAGS:  # GitHub CLI は空の値をファイルの指定なしとして扱う。展開する値は空かを確かめられない
                self.body_file_unsure = bool(_EXPANDABLE.search(value))
                self.body_file = value not in _EMPTY_WORDS and not self.body_file_unsure


def _merge_flags(flags: List[Tuple[str, Optional[str]]], repo_of_env: Tuple[Optional[str], str]) -> MergeCall:
    """`gh pr merge` の指定から、マージ先・`--match-head-commit`・方式・表せない指定・読めない値を埋めた呼び出し（対象は空）。"""
    got = _FlagReading(repo_of_env)
    for name, value in flags:
        got.read(name, value)
    help_long = got.switches.pop("--help", "") is None  # `--help` は真偽値で、有効な値が真ならヘルプ（偽なら何もしない）
    method, unsupported = _effective_switches(got.switches)
    # GitHub CLI は指定の読み取りの誤りをヘルプより先に返す（`-h` より前の誤り、`--help` なら全体の誤り）。誤りの出力には
    # 指定の名前や値が出るので、誤りのありうる呼び出しはヘルプとせず、名前を伏せた案内へ回す
    errors = got.unknown or got.missing or got.invalid or got.unexpanded
    return MergeCall(
        got.repo,
        got.host,
        match_head=got.match_head,
        method=method,
        unsupported=(*got.valued, *unsupported),
        invalid=tuple(got.invalid),
        unexpanded=tuple(got.unexpanded),
        unknown=got.unknown,
        missing=tuple(got.missing),
        repo_flag=got.repo_flag,
        help=bool((got.help_short or help_long) and not errors),
        body_text=got.body_text,
        body_file=got.body_file,
        body_file_unsure=got.body_file_unsure,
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


def _switch(value: Optional[str]) -> Optional[str]:
    """値を取らない指定の値。値が無いか真（`_PFLAG_TRUE`）なら None、ほか（`false` や読めない値）はその値。"""
    return None if value is None or value in _PFLAG_TRUE else value


def _parse_merge(args: List[str], gh_repo: Optional[str], added: bool) -> Optional[MergeCall]:
    """`gh` の後ろの語 `args` を読んだ `gh pr merge` の呼び出し。`pr merge` でなければ None。

    `-R`・`--repo` が無ければ `gh_repo`（環境変数 `GH_REPO`、`[HOST/]OWNER/REPO`）をマージ先にする。`added` は、引数を足しうる
    包む語（`xargs`）を外した呼び出しか。ヘルプは、包む語が引数を足さず、シェルの展開で引数が変わらないと確かめられたときだけ確定する。
    """
    # リダイレクト（`2>/dev/null`）は字句を読むときに外してある。引用した `'>'` は位置引数として残る（strict_shell）
    positional, flags = _split_args(args)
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
    fixed = not added and not any(_EXPANDABLE.search(word) for word in args)
    return flagged._replace(repo=repo, host=host, target=target, extra=tuple(targets[1:]), help=flagged.help and fixed)
