"""文書の行から識別子を抜き出し、既知の本文に無いものを見分ける（#5392 の決定 1 の手順 2）。

識別子は URL・ホスト名・IP アドレス・メールアドレス・絶対パス・`owner/name`。見落とすと公開して取り消せず、拾いすぎても人が見るだけで
済むので、区別できない形は識別子として数える。既知の本文からも同じ関数で抜き出し、種類と値の全体で比べる（既知の
`https://docs.example.com/guide/public` は、新しい `https://docs.example.com/guide` を既知にしない）。
"""

from __future__ import annotations

import contextlib
import ipaddress
import pkgutil
import re
from collections.abc import Iterable, Iterator, Sequence
from typing import NamedTuple

from ndf.adapters.publish import repo_refs


class _Found(NamedTuple):
    """見つけた識別子。`text` は文書に書かれた形、`key` は比べる値（大文字と小文字を区別しない種類は小文字にそろえる）。"""

    kind: str
    key: str
    text: str
    # 記号で囲まれていない値。空白を置かずに続く文が混ざりうる
    loose: bool = False


# ファイル名とみなす末尾の語。`md`・`py`・`sh`・`rs` は国別のトップレベルドメインでもあるが、文書に多いファイル名として読む。
# 環境の名前などホスト名の末尾になりうる語（`old`・`env`・`sample`・`so`）は入れない
_FILE_EXTENSIONS = frozenset(
    "md mdx txt rst adoc csv tsv log lock json jsonl json5 toml yaml yml ini cfg conf xml html htm css scss svg png jpg jpeg gif webp "
    "pdf py pyi pyc ipynb js jsx mjs cjs ts tsx vue sh bash zsh bats rs rb cpp hpp java kt swift php sql "
    "zip gz tar tgz patch diff".split()
)
# コードの名前の先頭に置く語と、その実体。続く名前が実体に本当にある（`os.getcwd`）ときだけコードとみなす（`os.prod` は数えない）。
# 読み込んでも副作用の無い標準ライブラリに限る
_CODE_ROOTS = {
    "logger": "logging.Logger",
    **{
        name: name
        for name in (
            "argparse ast asyncio base64 collections contextlib copy csv dataclasses datetime enum fnmatch functools glob hashlib importlib "
            "inspect io ipaddress itertools json logging math operator os pathlib pickle random re shlex shutil signal socket sqlite3 stat "
            "string subprocess sys tempfile textwrap threading time tomllib traceback types typing unittest urllib uuid zipfile"
        ).split()
    },
}
# 大文字と小文字が混ざっていても（`DB.Example.Net`）ホスト名とみなす末尾の語
_NETWORK_SUFFIXES = frozenset(
    "com net org edu gov io dev app ai cloud jp network onion local internal intranet lan corp prod production staging stg svc".split()
)
# ホスト名の形だが、製品の名前として書かれるもの
_PRODUCT_NAMES = frozenset(("ASP.NET", "ADO.NET", "VB.NET"))
# 国別の末尾の前に置く語（`example.co.in`・`example.com.py`）
_SECOND_LEVEL = frozenset("com co net org gov edu ac go or ne".split())

# 文の終わりの句読点と、強調の `*`
_TRAILING_MARKS = ".,;:!?*"
_URL_START = re.compile(r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://")
# URL を囲む記号と、その終わり。囲まれた URL は、日本語や全角の括弧も終わりの記号まで値に含める
_URL_CLOSERS = {"<": ">", "`": "`", '"': '"', "'": "'"}
_LINK_OPENER = "]("
# 囲まれていない URL を終わらせる記号。`・`・`：`・全角の開き括弧などは日本語のパスの一部になりうるので、終わりとみなさない
_PROSE_STOPS = frozenset('<>`"|、。，．')
_BRACKETS = {")": "(", "]": "[", "}": "{"}
_WIDE_BRACKETS = {"）": "（", "」": "「", "』": "『", "】": "【", "〉": "〈", "》": "《", "］": "［", "｝": "｛"}
# 値に直接続く文の始まりになる助詞。後ろにパスやクエリの区切りがあれば、値の一部なので数えない
_PARTICLE = re.compile(r"(?:を|に|へ|と|が|は|も|で|の|や|か|より|まで|など)(?=[^/?#=&%\\]*$)")
# 日本語の文が直接続いた値の、ASCII の部分（パスの区切りで終わるものは、区切りの後の日本語もパスなので数えない）
_ASCII_HEAD = re.compile(r"[!-~]*[^\x00-\x20\x7f-\U0010ffff/?#=&%\\](?=[^\x00-\x7f])")
_DOTTED = re.compile(
    r"(?<![A-Za-z0-9_-])(?<![A-Za-z0-9_]\.)(?P<name>(?:[A-Za-z0-9][A-Za-z0-9-]*\.)+[A-Za-z][A-Za-z0-9-]+)(?![A-Za-z0-9_-])(?!\.[A-Za-z0-9])"
    r"(?:(?P<call>\(\))|(?P<port>:[0-9]{2,5}(?![0-9])))?"
)
_IPV4_VALUE = r"(?:(?:25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])\.){3}(?:25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])(?![A-Za-z0-9_])(?!\.[0-9])"
_IPV4 = re.compile(r"(?<![A-Za-z0-9_.])" + _IPV4_VALUE)
# 末尾に IPv4 を埋め込んだ形（`::ffff:192.0.2.1`）を先に試し、全体を 1 つのアドレスとして読む
_IPV6 = re.compile(
    r"(?<![A-Za-z0-9_:.])[0-9A-Fa-f]{0,4}(?:(?::[0-9A-Fa-f]{0,4}){1,6}:" + _IPV4_VALUE + r"|(?::[0-9A-Fa-f]{0,4}){2,7}(?![A-Za-z0-9_:]))"
)
# 識別子か閉じ括弧に続く `[` がまだ閉じていない（添字・スライスの中）
_SUBSCRIPT = re.compile(r"[A-Za-z0-9_)\]]\[[^\[\]]*$")
# スライス式の要素になりうる並び。数字と英字の混ざった `fd00` は数えない
_SLICE_PART = re.compile(r"\d*|[A-Fa-f]+", re.ASCII)
_EMAIL = re.compile(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# 絶対パスの 1 階層。2 階層以上を絶対パスと数える（`/goal` のような 1 階層はコマンドの名前と区別できない）
_LEVEL = r"[^\s/\"'`<>()\[\]|{}:*、。，「」（）]+"
_PATHS = (
    re.compile(r"(?<![A-Za-z0-9_.~/<>}$-])/[A-Za-z0-9_.@+-]+(?:/" + _LEVEL + r")+"),
    # 1 つ目の階層に日本語などを含むもの。語か閉じ括弧に続く `/` は「保存/読み出し/削除」の区切りなので数えない
    re.compile(r"(?<![\w.~/<>}$）」』】)\]-])/(?=[^\s/]*[^\x00-\x7f])" + _LEVEL + r"(?:/" + _LEVEL + r")+"),
    re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:\\[^\s\"'`<>|、。「」（）]+"),  # Windows
)
# 前後に階層の続かない `owner/name`。相対パス（`a/b/c`・`../a/b`・`docs/`）の一部は当てない
_REPO_NAME = re.compile(r"(?<![A-Za-z0-9_./~$-])(?P<repo>[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100})(?![A-Za-z0-9._/-])")
# `owner/name` と同じ形の、よく使う言い回し
_SLASHED_WORDS = frozenset(("and/or", "n/a", "i/o", "a/b", "ci/cd", "tcp/ip"))


def _url_end(line: str, start: int, body: int) -> int:
    """`start` から始まる URL の終わり。`body` は `://` の後ろ。囲む記号か、開いていない括弧か、文の側の記号の手前までとする。"""
    closer = _URL_CLOSERS.get(line[start - 1 : start])
    in_link = line[:start].endswith(_LINK_OPENER)
    stops = frozenset(closer) if closer else frozenset() if in_link else _PROSE_STOPS
    brackets = {} if closer else _BRACKETS if in_link else {**_BRACKETS, **_WIDE_BRACKETS}
    openers = frozenset(brackets.values())
    opened: list[str] = []
    for at in range(body, len(line)):
        char = line[at]
        if char.isspace() or char in stops:
            return at
        if char in openers:
            opened.append(char)
        elif char in brackets and (not opened or opened.pop() != brackets[char]):
            return at
    return len(line)


def _is_loose(line: str, start: int) -> bool:
    """`start` から始まる値が、囲む記号にもリンクの `](` にも続いていないか。"""
    return line[start - 1 : start] not in _URL_CLOSERS and not line[:start].endswith(_LINK_OPENER)


def _urls(line: str) -> Iterator[_Found]:
    """URL。日本語を含むパスとクエリも値に含める。囲まれていなければ、空白を置かずに続く文も値に入る（`_is_known` が見分ける）。"""
    for m in _URL_START.finditer(line):
        text = line[m.start() : _url_end(line, m.start(), m.end())].rstrip(_TRAILING_MARKS)
        yield _Found("url", text, text, _is_loose(line, m.start()))


def _is_code_name(name: str) -> bool:
    """ドットでつないだ名前 `name` が、コードの名前だと分かるか。

    標準ライブラリに実在する名前（`os.getcwd`）と、大文字と小文字の混ざった語を含む名前（`git.Git`・`json.JSONDecodeError`）を数える。
    ホスト名は大文字か小文字のどちらかにそろえて書くためである。"""
    root, _, rest = name.partition(".")
    if root in _CODE_ROOTS:
        with contextlib.suppress(ImportError, AttributeError):  # noqa: NDF402 利用者の入力: 実在しない名前はコードとみなさない
            pkgutil.resolve_name(f"{_CODE_ROOTS[root]}.{rest}")
            return True
    mixed = any(label != label.lower() and label != label.upper() for label in name.split("."))
    return mixed and name.lower().rpartition(".")[2] not in _NETWORK_SUFFIXES


def _is_host(name: str, *, called: bool, port: bool) -> bool:
    """ドットでつないだ名前 `name` がホスト名か。ファイル名・コードの名前と分かるものだけを除く。`called` は `()` が、`port` はポート番号が
    続くこと。`gate.py:356` は行番号なので、ファイル名はポート番号より先に見る。

    `db.prod` と `config.prod` は形では区別できないので、どちらもホスト名として数える。"""
    *labels, last = name.lower().split(".")
    if len(labels) > 1 and labels[-1] in _SECOND_LEVEL and len(last) == 2:
        return True
    if last in _FILE_EXTENSIONS:
        return False
    return port or not (called or name in _PRODUCT_NAMES or _is_code_name(name))


def _hosts(line: str) -> Iterator[_Found]:
    for m in _DOTTED.finditer(line):
        if _is_host(m["name"], called=m["call"] is not None, port=m["port"] is not None):
            yield _Found("host", m["name"].lower(), m["name"])


def _ipv6(line: str) -> Iterator[_Found]:
    """IPv6 アドレス。添字の中のスライス式（`values[::2]`・`rows[1::2]`）と、値の無い `::` は除く。"""
    for m in _IPV6.finditer(line):
        text = m[0][:-1] if m[0].endswith(":") and not m[0].endswith("::") else m[0]  # `fd00::1: 説明` の区切り
        parts = text.split(":")
        if not any(parts):
            continue
        if len(parts) <= 3 and all(map(_SLICE_PART.fullmatch, parts)) and _SUBSCRIPT.search(line, 0, m.start()):
            continue
        with contextlib.suppress(ValueError):  # noqa: NDF402 利用者の入力: 時刻などアドレスでない並び
            yield _Found("ip", ipaddress.IPv6Address(text).compressed, text)


def _repos(line: str) -> Iterator[_Found]:
    """GitHub の URL・`owner/name#番号`・単独の `owner/name`。ファイルの相対パス（`docs/design.md`）と分数・日付は除く。"""
    names = sorted(repo_refs(line))
    for m in _REPO_NAME.finditer(line):
        name = m["repo"].rstrip(".")
        extension = name.rpartition(".")[2].lower() if "." in name else ""
        # `next.js` のような名前のリポジトリは多いので、`js` はファイル名とみなさない
        is_file = extension in _FILE_EXTENSIONS and extension != "js"
        if not (is_file or name.endswith("/") or name.lower() in _SLASHED_WORDS or not re.search(r"[A-Za-z]", name)):
            names.append(name)
    yield from (_Found("repo", name.lower().removesuffix(".git"), name) for name in names)


def _identifiers(lines: Iterable[str]) -> Iterator[_Found]:
    """行の中の識別子。種類の順に返し、重なりは除かない。"""
    for line in lines:
        yield from _urls(line)
        yield from _hosts(line)
        yield from (_Found("ip", m[0], m[0]) for m in _IPV4.finditer(line))
        yield from _ipv6(line)
        yield from (_Found("email", m[0].lower(), m[0]) for m in _EMAIL.finditer(line))
        for m in (m for pattern in _PATHS for m in pattern.finditer(line)):
            path = m[0].rstrip(_TRAILING_MARKS)
            yield _Found("path", path, path, _is_loose(line, m.start()))
        yield from _repos(line)


def _before_prose(found: _Found) -> Iterator[str]:
    """空白を置かずに続く文を除いた値の候補（`https://…/guideを読む` なら `https://…/guide`）。囲まれた値には無い。"""
    if found.loose:
        yield from (found.key[: m.start()].rstrip(_TRAILING_MARKS) for m in _PARTICLE.finditer(found.key))


def _known_keys(found: _Found) -> Iterator[tuple[str, str]]:
    """既知の本文にある値から、既知とみなす（種類、値）。文が直接続いた値は、文を除いた値も既知とする。"""
    yield found.kind, found.key
    yield from ((found.kind, value) for value in _before_prose(found))
    head = _ASCII_HEAD.match(found.key) if found.loose else None
    if head:
        yield found.kind, head[0].rstrip(_TRAILING_MARKS)


def _is_known(found: _Found, have: frozenset[tuple[str, str]]) -> bool:
    """値の全体が既知か、既知の値に助詞から始まる文が直接続いているか。助詞で始まらない続き（`…/a・社内`）は新しい値とみなす。"""
    return (found.kind, found.key) in have or any((found.kind, value) in have for value in _before_prose(found))


def new_identifiers(added: Sequence[str], known: Sequence[str]) -> list[str]:
    """足した行 `added` の識別子のうち、`known` の本文に無いもの（現れた順。重ねない）。"""
    found = list(_identifiers(added))
    if not found:
        return []
    have = frozenset(key for text in known for f in _identifiers(text.splitlines()) for key in _known_keys(f))
    return list(dict.fromkeys(f.text for f in found if not _is_known(f, have)))
