"""文書の行から識別子を抜き出し、既知の本文に無いものを見分ける（#5392 の決定 1 の手順 2）。

識別子は URL・ホスト名・IP アドレス・メールアドレス・絶対パス・`owner/name`。見落とすと公開して取り消せず、拾いすぎても人が見るだけで
済むので、区別できない形は識別子として数える。既知の本文からも同じ関数で抜き出し、種類と値の全体で比べる（既知の
`https://docs.example.com/guide/public` は、新しい `https://docs.example.com/guide` を既知にしない）。
"""

from __future__ import annotations

import contextlib
import functools
import ipaddress
import re
from collections.abc import Iterable, Iterator, Sequence
from typing import NamedTuple, Optional

from ndf import identity
from ndf.adapters.publish import repo_refs


class _Found(NamedTuple):
    """見つけた識別子。`text` は文書に書かれた形、`key` は比べる値（大文字と小文字を区別しない種類は小文字にそろえる）。"""

    kind: str
    key: str
    text: str
    # 値に文が直接続いているかもしれないときの、文と括弧の補足を除いた値の候補。既知の本文の側だけで使う
    without_prose: tuple[str, ...] = ()


# ファイル名とみなす末尾の語。`md`・`py`・`sh`・`rs` は国別のトップレベルドメインでもあるが、文書に多いファイル名として読む。
# 環境の名前などホスト名の末尾になりうる語（`old`・`env`・`sample`・`so`）は入れない
_FILE_EXTENSIONS = frozenset(
    "md mdx txt rst adoc csv tsv log lock json jsonl json5 toml yaml yml ini cfg conf xml html htm css scss svg png jpg jpeg gif webp "
    "pdf py pyi pyc ipynb js jsx mjs cjs ts tsx vue sh bash zsh bats rs rb cpp hpp java kt swift php sql "
    "zip gz tar tgz patch diff".split()
)
# コードだと分かる標準ライブラリ・組み込み型・ロガーの名前（先頭の語と、続く名前）。実行中の Python に問い合わせると、OS とバージョンで
# 結果が変わるので、よく使うものを表で持つ。表に無い名前はホスト名として数える
_PATH_MEMBERS = "cwd exists glob home iterdir mkdir open parent parents parts rename resolve stat stem suffix touch unlink"
_CODE_MEMBERS = {
    "Path": _PATH_MEMBERS,
    "ast": "dump parse walk",
    "asyncio": "gather run sleep",
    "base64": "b64decode b64encode",
    "collections": "abc defaultdict deque namedtuple",
    "concurrent": "futures",
    "contextlib": "closing contextmanager suppress",
    "copy": "copy deepcopy",
    "csv": "reader writer",
    "dataclasses": "asdict astuple dataclass field fields replace",
    "datetime": "datetime datetime.fromisoformat datetime.now datetime.strptime datetime.utcnow timedelta timezone timezone.utc",
    "dict": "fromkeys get items keys pop setdefault update values",
    "enum": "auto",
    "fnmatch": "fnmatch",
    "functools": "cache partial reduce wraps",
    "glob": "glob iglob",
    "hashlib": "md5 sha1 sha256",
    "importlib": "metadata reload resources util",
    "inspect": "getsource signature",
    "itertools": "chain count groupby islice product",
    "json": "dump dumps load loads",
    "list": "append extend insert pop sort",
    "logger": "critical debug error exception info warning",
    "logging": "critical debug error exception info warning Logger.debug Logger.error Logger.info Logger.warning",
    "math": "ceil floor inf isclose sqrt",
    "operator": "attrgetter itemgetter",
    "os": "chdir chmod chown close environ environ.get fsync getcwd getenv getpid kill listdir lstat makedirs mkdir open path path.abspath "
    "path.basename path.dirname path.exists path.isdir path.isfile path.join path.realpath pipe popen read remove rename replace rmdir "
    "scandir stat symlink unlink walk write",
    "pathlib": " ".join(f"Path.{member}" for member in _PATH_MEMBERS.split()),
    "pickle": "dump dumps load loads",
    "random": "choice randint sample shuffle",
    "re": "compile escape findall finditer fullmatch match search split sub",
    "set": "add discard update",
    "shlex": "join quote split",
    "shutil": "copy copyfile copytree move rmtree which",
    "signal": "alarm signal",
    "socket": "create gethostname socket",
    "str": "encode endswith format join lower removeprefix removesuffix replace split splitlines startswith strip upper",
    "subprocess": "call run Popen.communicate Popen.kill Popen.poll Popen.terminate Popen.wait",
    "sys": "argv executable exit modules path platform stderr stdin stdout stdout.write version",
    "tempfile": "gettempdir mkdtemp mkstemp",
    "textwrap": "dedent indent",
    "threading": "local Event.set Event.wait Thread.join Thread.start",
    "time": "monotonic sleep strftime time",
    "typing": "cast",
    "unittest": "mock mock.patch",
    "urllib": "parse parse.quote parse.urlparse parse.urlsplit request request.urlopen",
    "uuid": "uuid4",
}
_CODE_NAMES = frozenset(f"{root}.{member}" for root, members in _CODE_MEMBERS.items() for member in members.split())
# モジュールとクラスの名前（`git.Git`・`json.JSONDecodeError`）。モジュールは小文字の英字だけ、クラスは大文字で始まり小文字を含む
_CLASS_NAME = re.compile(r"(?:[a-z]+\.)+[A-Z][A-Za-z0-9]*[a-z][A-Za-z0-9]*")
# クラスの名前の形でも（`db.example.Net`）ホスト名とみなす末尾の語
_NETWORK_SUFFIXES = frozenset(
    "com net org edu gov io dev app ai cloud jp network onion local internal intranet lan corp prod production staging stg svc".split()
)
# ホスト名の形だが、製品の名前として書かれるもの
_PRODUCT_NAMES = frozenset(("ASP.NET", "ADO.NET", "VB.NET"))
# 国別の末尾の前に置く語（`example.co.in`・`example.com.py`）
_SECOND_LEVEL = frozenset("com co net org gov edu ac go or ne".split())

# 囲まれていない値の末尾から除く、文の終わりの句読点と強調の `*`。値の途中にあるもの（`…/a！社内`）は値の一部とみなす
_TRAILING_MARKS = ".,;:!?*！？：；・…"
_URL_START = re.compile(r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://")
# URL を囲む記号と、その終わり。囲まれた URL は、日本語や全角の括弧も終わりの記号まで値に含める
_CLOSERS = {"<": ">", "`": "`", '"': '"', "'": "'"}
_LINK_OPENER = "]("
# 囲まれていない URL を終わらせる記号。`・`・`：`・全角の開き括弧などは日本語のパスの一部になりうるので、終わりとみなさない
_PROSE_STOPS = frozenset('<>`"|、。，．')
_BRACKETS = {")": "(", "]": "[", "}": "{"}
_WIDE_BRACKETS = {"）": "（", "」": "「", "』": "『", "】": "【", "〉": "〈", "》": "《", "］": "［", "｝": "｛"}
# 値に直接続く文の終わり。直後が「。」なら用言の終わりのかな（`…/guideを読む。`）、「、」なら接続の形（`…/guideを開いて、`）
_SENTENCE_ENDS = {"。": tuple("うくぐすつぬぶむるたい"), "、": ("て", "で", "ば", "と", "から", "ので")}
# 値に直接続く文の始まりになりうる助詞
_PARTICLE = re.compile(r"[をにで]")
# パスとクエリの区切り。この後ろの部分だけに文が続きうる
_SEPARATOR = re.compile(r"[/?#=&%\\]")
_DOTTED = re.compile(
    r"(?<![A-Za-z0-9_-])(?<![A-Za-z0-9_]\.)(?P<name>(?:[A-Za-z0-9][A-Za-z0-9-]*\.)+[A-Za-z][A-Za-z0-9-]+)(?![A-Za-z0-9_-])(?!\.[A-Za-z0-9])"
    r"(?:(?P<call>\(\))|(?P<port>:[0-9]{1,5}(?![0-9])))?"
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
# 囲む記号かリンクの `](` の直後から始まる絶対パスと、その 2 階層以上の形
_ENCLOSED_PATH = re.compile(r"(?:[<`\"']|\]\()(?=/|[A-Za-z]:\\)")
# 階層の名前は空白を含みうる（`/Program Files/…`）
_TWO_LEVELS = re.compile(r"/[^/]+/[^/\s]|[A-Za-z]:\\[^\s]")
# コマンドを囲む記号の直後に続く、コマンドを使うことを表す動詞（「を打つ」「と入力する」「を実行する」「を呼ぶ」）。活用の形まで見て、
# 「を打ち合わせ資料に」「を実行環境に」のような別の語と、名前を表す「と呼ぶ」は当てない
_COMMAND_VERB = re.compile(
    r"\s*(?:[をと]打(?:[つてた]|っ[てた]|ちます|とう)|と入力(?:する|すれば|し[てたま、])|を(?:実行|起動)(?:する|すれば|し[てたま、])"
    r"|を呼(?:ぶ|べば|んで|んだ|びます|び出(?:す|せば|し[てたま、])))"
)
# コマンドの引数の絶対パス。空白を含みうるので、次の絶対パスかオプションの手前までとする。引用符で囲まれた引数は `_ENCLOSED_PATH` が当てる
_ARGUMENT_PATH = re.compile(
    r"(?:(?<![\w.~/\"'-])/|(?<![\w\"'])[A-Za-z]:\\)(?:(?!\s+(?:/|--|[A-Za-z]:\\|$)).)*",
)
# 前後に階層の続かない `owner/name`。相対パス（`a/b/c`・`../a/b`・`docs/`）の一部は当てない
_REPO_NAME = re.compile(r"(?<![A-Za-z0-9_./~$-])(?P<repo>[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100})(?![A-Za-z0-9._/-])")
# `owner/name` と同じ形の、よく使う言い回し
_SLASHED_WORDS = frozenset(("and/or", "n/a", "i/o", "a/b", "ci/cd", "tcp/ip"))


def _url_end(line: str, start: int, body: int) -> int:
    """`start` から始まる URL の終わり。`body` は `://` の後ろ。囲む記号か、開いていない括弧か、文の側の記号の手前までとする。"""
    closer = _CLOSERS.get(line[start - 1 : start])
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


def _is_enclosed(line: str, start: int, end: int) -> bool:
    """`line[start:end]` が、記号で囲まれているか、リンク先か。全体が値なので、末尾の記号も値に含める。"""
    if line[:start].endswith(_LINK_OPENER):  # 後ろにタイトルが続くこともある（`[手順](https://… "題")`）
        return True
    return start > 0 and line[end : end + 1] != "" and _CLOSERS.get(line[start - 1]) == line[end]


def _without_prose(text: str, following: str) -> Iterator[str]:
    """`text` の末尾に文が直接続いているかもしれないとき、文の始まりになりうる助詞ごとに、その手前までの値。`following` は `text` の直後の文字。"""
    if following not in _SENTENCE_ENDS or not text.endswith(_SENTENCE_ENDS[following]):
        return
    last = max((m.end() for m in _SEPARATOR.finditer(text)), default=0)
    for particle in _PARTICLE.finditer(text, last):
        before = text[: particle.start()].rstrip(_TRAILING_MARKS)
        yield before
        if before.endswith("）") and "（" in before:
            yield before[: before.rindex("（")].rstrip(_TRAILING_MARKS)


def _located(kind: str, text: str, following: str, *, enclosed: bool) -> _Found:
    """URL か絶対パス。囲まれていなければ、末尾の句読点を除き、文を除いた値の候補も求める。`following` は `text` の直後の文字。"""
    if enclosed:
        return _Found(kind, text, text)
    plain = text.rstrip(_TRAILING_MARKS)
    return _Found(kind, plain, plain, tuple(_without_prose(text, following)))


@functools.cache
def _skill_call() -> re.Pattern[str]:
    """自分の Skill を呼ぶコマンドの先頭（`/<前置き><Skill の名前> `）。前置きは動いている間に変わらないので、`plugin.json` を読むのは 1 回だけにする。"""
    return re.compile(rf"/{re.escape(identity.load().prefix)}(?P<skill>[a-z0-9-]+)\s+")


def _skill_arguments(line: str, start: int, end: int) -> Optional[int]:
    """囲まれた `line[start:end]` が、実在する自分の Skill を呼ぶコマンドなら、引数の始まりの位置。コマンドと確かめられなければ None。

    `/<前置き>pr archive/config` はディレクトリの名前にもなりうるので、Skill が実在し、閉じる記号の後ろに `_COMMAND_VERB` の動詞が
    続くときだけ認める。"""
    if _COMMAND_VERB.match(line, end + 1) is None:
        return None
    call = _skill_call().match(line, start, end)
    if call is None or not (identity.ROOT / "skills" / call["skill"] / "SKILL.md").is_file():
        return None
    return call.end()


def _urls(line: str) -> Iterator[_Found]:
    """URL。日本語を含むパスとクエリも値に含める。"""
    for m in _URL_START.finditer(line):
        start, end = m.start(), _url_end(line, m.start(), m.end())
        yield _located("url", line[start:end], line[end : end + 1], enclosed=_is_enclosed(line, start, end))


def _absolute_paths(line: str) -> Iterator[_Found]:
    """絶対パス。記号で囲まれたものは、空白や括弧も含めて囲みの終わりまでを値とする。リンク先は空白か閉じ括弧までとする。

    囲まれたものが Skill を呼ぶコマンドなら、全体ではなく、引数の絶対パスを 1 つずつ値とする。"""
    enclosed = set()
    for m in _ENCLOSED_PATH.finditer(line):
        start = m.end()
        closer = _CLOSERS.get(m[0])
        end = line.find(closer, start) if closer else _url_end(line, start, start)
        if end < 0 or not _TWO_LEVELS.match(line, start, end):
            continue
        arguments = _skill_arguments(line, start, end) if closer else None
        spans = [(start, end)] if arguments is None else [a.span() for a in _ARGUMENT_PATH.finditer(line, arguments, end)]
        for first, last in spans:
            if _TWO_LEVELS.match(line, first, last):
                enclosed.add(first)
                yield _located("path", line[first:last], "", enclosed=True)
    for m in (m for pattern in _PATHS for m in pattern.finditer(line)):
        if m.start() not in enclosed:
            yield _located("path", m[0], line[m.end() : m.end() + 1], enclosed=False)


def _is_code_name(name: str) -> bool:
    """ドットでつないだ名前 `name` が、コードの名前だと分かるか。大文字と小文字が混ざるだけの名前（`Db01.test`）は数えない。"""
    if name in _CODE_NAMES:
        return True
    if name.lower().rpartition(".")[2] in _NETWORK_SUFFIXES:
        return False
    return _CLASS_NAME.fullmatch(name) is not None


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
        yield from _absolute_paths(line)
        yield from _repos(line)


def _known_keys(found: _Found) -> Iterator[tuple[str, str]]:
    """既知の本文の識別子を、比べる（種類、値）にする。値に直接続く文を除いた候補も足す。

    足した行の側では除かない。`…/guideで手順を確認する` は、既知の `…/guide` に続く文とも、新しい URL とも読めるためである。既知の側で
    除いた値は、すでに本文に書かれている文字列なので、既知に足しても新しい値は公開されない。"""
    yield from ((found.kind, value) for value in (found.key, *found.without_prose))


def new_identifiers(added: Sequence[str], known: Sequence[str]) -> list[str]:
    """足した行 `added` の識別子のうち、`known` の本文に無いもの（現れた順。重ねない）。"""
    found = list(_identifiers(added))
    if not found:
        return []
    have = frozenset(key for text in known for f in _identifiers(text.splitlines()) for key in _known_keys(f))
    return list(dict.fromkeys(f.text for f in found if (f.kind, f.key) not in have))
