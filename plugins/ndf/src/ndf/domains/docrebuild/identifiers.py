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
from typing import NamedTuple, Optional

from ndf.adapters.publish import repo_refs


class _Found(NamedTuple):
    """見つけた識別子。`text` は文書に書かれた形、`key` は比べる値（大文字と小文字を区別しない種類は小文字にそろえる）。"""

    kind: str
    key: str
    text: str


# ファイル名の拡張子。国別などのトップレベルドメインと同じ綴り（`md`・`py`・`sh`・`rs`）もファイル名として読む
_FILE_EXTENSIONS = frozenset(
    "md mdx txt rst adoc csv tsv log lock json jsonl json5 toml yaml yml ini cfg conf env xml html htm css scss svg png jpg jpeg gif webp "
    "pdf py pyi pyc ipynb js jsx mjs cjs ts tsx vue sh bash zsh bats rs rb pl pm ps cc cpp hpp java kt swift php sql tf mk ml mm so "
    "zip gz tar tgz patch diff bundle sample example tmp bak old orig".split()
)
# 文脈によらずホスト名とみなす末尾の語。コードの名前（`logger.info`・`subprocess.run`・`match.group`）と同じ綴りの語は入れず、
# `_is_host` がほかの手がかり（ポート番号・ハイフン・2 語の末尾）で見分ける
_HOST_SUFFIXES = frozenset(
    # 汎用
    "com net org edu gov mil int arpa biz xyz io dev app ai cloud tech online site website shop blog wiki network systems solutions "
    "services agency digital company technology software hosting academy consulting engineering "
    # 組織の内側と、公開の DNS に無い名前
    "local localdomain internal intranet intra lan corp onion consul svc "
    # 国別（コードの名前・拡張子と同じ綴りの語を除く）
    "ac ad ae af ag al am ao aq ar au aw az ba bb bd be bf bg bh bi bj bm bn bo br bs bt bw bz ca cf cg ch ci ck cl cm cn co cr cu "
    "cv cw cx cy cz de dj dk dm dz ec ee eg er es et eu fi fj fk fm fo fr ga gb gd gf gg gh gi gl gm gn gp gq gr gs gu gw gy hk hm hn "
    "hr ht hu ie il im io iq ir it je jm jo jp ke kg kh ki km kn kp kr kw ky kz la lb lc li lk lr lu lv ly ma mc me mg mh mn mo mp mq "
    "mr mt mu mw mx mz na nc nf ng ni nl nr nu nz om pa pe pf pg ph pk pn pt pw qa ro ru rw sa sb sc sd se sg si sk sl sm sn "
    "sr ss su sv sx sy sz tc tg tj tk tl tm tn tt tv tw tz ua ug uk us uy uz va vc ve vg vn vu wf ws ye yt za zm zw".split()
)
# 国別の末尾の前に置く語（`example.co.in`・`example.com.py`）
_SECOND_LEVEL = frozenset("com co net org gov edu ac go or ne".split())

# URL（引用符・括弧・`|`・日本語の手前まで）
_URL = re.compile(r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://[!#-&*-;=?-\[\]-_a-{}~]+")
_DOTTED = re.compile(
    r"(?<![A-Za-z0-9_.-])(?P<name>(?:[A-Za-z0-9][A-Za-z0-9-]*\.)+[A-Za-z][A-Za-z0-9-]+)(?![A-Za-z0-9_-])(?!\.[A-Za-z0-9])(?P<port>:\d{2,5}(?!\d))?"
)
_IPV4 = re.compile(r"(?<![A-Za-z0-9_.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![A-Za-z0-9_])(?!\.\d)", re.ASCII)
_IPV6 = re.compile(r"(?<![A-Za-z0-9_:.])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![A-Za-z0-9_:])")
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


def _is_host(name: str, port: Optional[str]) -> bool:
    """ドットでつないだ名前 `name` がホスト名か。ファイル名とコードの名前（`gate.py`・`logger.info`）なら偽。"""
    *labels, last = name.lower().split(".")
    if last in _HOST_SUFFIXES or last.startswith("xn--"):
        return True
    if len(labels) > 1 and labels[-1] in _SECOND_LEVEL and len(last) == 2:
        return True
    # 一覧に無い末尾は、コードの名前に使えないハイフンかポート番号があればホスト名とみなす
    return last not in _FILE_EXTENSIONS and (port is not None or any("-" in label for label in labels))


def _hosts(line: str) -> Iterator[_Found]:
    for m in _DOTTED.finditer(line):
        if _is_host(m["name"], m["port"]):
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


def _without_trailing_marks(text: str) -> str:
    """文の終わりの句読点・強調の `*`・リンクの文字列を閉じる `]` を除いた値。"""
    text = text.rstrip(".,;:!?*")
    return text.rstrip("].,;:!?*") if "[" not in text else text


def _identifiers(lines: Iterable[str]) -> Iterator[_Found]:
    """行の中の識別子。種類の順に返し、重なりは除かない。"""
    for line in lines:
        for m in _URL.finditer(line):
            yield _Found("url", _without_trailing_marks(m[0]), _without_trailing_marks(m[0]))
        yield from _hosts(line)
        yield from (_Found("ip", m[0], m[0]) for m in _IPV4.finditer(line))
        yield from _ipv6(line)
        yield from (_Found("email", m[0].lower(), m[0]) for m in _EMAIL.finditer(line))
        yield from (
            _Found("path", _without_trailing_marks(m[0]), _without_trailing_marks(m[0]))
            for pattern in _PATHS
            for m in pattern.finditer(line)
        )
        yield from _repos(line)


def new_identifiers(added: Sequence[str], known: Sequence[str]) -> list[str]:
    """足した行 `added` の識別子のうち、`known` の本文に無いもの（現れた順。重ねない）。"""
    found = list(_identifiers(added))
    if not found:
        return []
    have = {(f.kind, f.key) for text in known for f in _identifiers(text.splitlines())}
    return list(dict.fromkeys(f.text for f in found if (f.kind, f.key) not in have))
