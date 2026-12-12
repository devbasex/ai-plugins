"""文書の行から識別子を抜き出し、既知の本文に無いものを見分ける（#5392 の決定 1 の手順 2）。

識別子は URL・ホスト名・IP アドレス・メールアドレス・絶対パス・`owner/name`。見落とすと公開して取り消せず、拾いすぎても人が見るだけで
済むので、区別できない形は識別子として数える。既知の本文からも同じ関数で抜き出し、種類と値の全体で比べる（既知の
`https://docs.example.com/guide/public` は、新しい `https://docs.example.com/guide` を既知にしない）。
"""

from __future__ import annotations

import contextlib
import ipaddress
import re
from collections.abc import Iterable, Iterator, Sequence
from typing import NamedTuple

from ndf.adapters.publish import repo_refs


class _Found(NamedTuple):
    """見つけた識別子。`text` は文書に書かれた形、`key` は比べる値（大文字と小文字を区別しない種類は小文字にそろえる）。"""

    kind: str
    key: str
    text: str


# ファイル名とみなす末尾の語。`md`・`py`・`sh`・`rs` は国別のトップレベルドメインでもあるが、文書に多いファイル名として読む。
# 環境の名前などホスト名の末尾になりうる語（`old`・`env`・`sample`・`so`）は入れない
_FILE_EXTENSIONS = frozenset(
    "md mdx txt rst adoc csv tsv log lock json jsonl json5 toml yaml yml ini cfg conf xml html htm css scss svg png jpg jpeg gif webp "
    "pdf py pyi pyc ipynb js jsx mjs cjs ts tsx vue sh bash zsh bats rs rb cpp hpp java kt swift php sql "
    "zip gz tar tgz patch diff".split()
)
# ホスト名とみなさないコードの名前。ここに無い名前は、`()` が続くとき（`foo.bar()`）だけコードとみなす
_CODE_NAMES = frozenset(
    "logger.debug logger.info logger.warning logger.error json.dumps json.loads os.path os.path.join os.environ sys.argv sys.path "
    "sys.exit subprocess.run".split()
)
# 国別の末尾の前に置く語（`example.co.in`・`example.com.py`）
_SECOND_LEVEL = frozenset("com co net org gov edu ac go or ne".split())

# 文の終わりの句読点と、強調の `*`
_TRAILING_MARKS = ".,;:!?*"
_URL_START = re.compile(r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://")
# URL を囲む記号と、その終わり。囲まれた URL は、日本語や全角の括弧も終わりの記号まで値に含める
_URL_CLOSERS = {"<": ">", "`": "`", '"': '"', "'": "'"}
_LINK_OPENER = "]("
# 囲まれていない URL を終わらせる、文の側の記号
_PROSE_STOPS = frozenset('<>`"|、。，．・；：！？「」『』（）【】〈〉《》［］｛｝“”…')
_BRACKETS = {")": "(", "]": "[", "}": "{"}
_DOTTED = re.compile(
    r"(?<![A-Za-z0-9_-])(?<![A-Za-z0-9_]\.)(?P<name>(?:[A-Za-z0-9][A-Za-z0-9-]*\.)+[A-Za-z][A-Za-z0-9-]+)(?![A-Za-z0-9_-])(?!\.[A-Za-z0-9])"
    r"(?P<call>\(\))?"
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
    stops = frozenset(closer) if closer else frozenset() if line[:start].endswith(_LINK_OPENER) else _PROSE_STOPS
    opened: list[str] = []
    for at in range(body, len(line)):
        char = line[at]
        if char.isspace() or char in stops:
            return at
        if closer is None and char in _BRACKETS.values():
            opened.append(char)
        elif closer is None and char in _BRACKETS:
            if not opened or opened.pop() != _BRACKETS[char]:
                return at
    return len(line)


def _urls(line: str) -> Iterator[_Found]:
    """URL。日本語を含むパスとクエリも値に含める。空白を置かずに続く文（`https://…/guideを読む`）は区別できないので、値に含める。"""
    for m in _URL_START.finditer(line):
        text = line[m.start() : _url_end(line, m.start(), m.end())].rstrip(_TRAILING_MARKS)
        yield _Found("url", text, text)


def _is_host(name: str, *, called: bool) -> bool:
    """ドットでつないだ名前 `name` がホスト名か。ファイル名・コードの名前と分かるものだけを除く。`called` は `()` が続くこと。

    `db.prod` と `config.prod` は形では区別できないので、どちらもホスト名として数える。"""
    *labels, last = name.lower().split(".")
    if len(labels) > 1 and labels[-1] in _SECOND_LEVEL and len(last) == 2:
        return True
    return not (called or last in _FILE_EXTENSIONS or name in _CODE_NAMES)


def _hosts(line: str) -> Iterator[_Found]:
    for m in _DOTTED.finditer(line):
        if _is_host(m["name"], called=m["call"] is not None):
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
        paths = (m[0].rstrip(_TRAILING_MARKS) for pattern in _PATHS for m in pattern.finditer(line))
        yield from (_Found("path", path, path) for path in paths)
        yield from _repos(line)


def new_identifiers(added: Sequence[str], known: Sequence[str]) -> list[str]:
    """足した行 `added` の識別子のうち、`known` の本文に無いもの（現れた順。重ねない）。"""
    found = list(_identifiers(added))
    if not found:
        return []
    have = {(f.kind, f.key) for text in known for f in _identifiers(text.splitlines())}
    return list(dict.fromkeys(f.text for f in found if (f.kind, f.key) not in have))
