"""質問を出す前に、指す先の分からない言い方・説明の無い番号だけの言及・利用者の言語でない文を見つける（#7586）。

`ndf ask open` と `ndf ask forward` だけが呼ぶ。`ndf supervisor` と `ndf run` が組む質問は、止めると工程が止まるので見ない。
言い方の表は `contracts/ask/wording.json` が持つ。表に無い言語では、言い方と番号を見ず、言語だけを見る。
かぎ括弧の中の引用と、バッククォートの中のコードと、URL の中は見ない。
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, NamedTuple

from ndf import contracts
from ndf.adapters.git import Git, GitError
from ndf.domains.ask import evidence

TABLE = "ask/wording.json"
EVERYWHERE = "everywhere"  # 表の `stops` の値: どの項目でも止める
NUMBER, LANGUAGE = "number", "language"  # 表に無い誤りの種類
_JA = "ja"
_LANGUAGE_CODE = re.compile(r"(?P<primary>[A-Za-z]{2,3})(?:[-_][A-Za-z0-9]+)*")
_JAPANESE = re.compile("[぀-ヿ一-鿿]")
_KANA = re.compile("[ぁ-ゖァ-ヺ]")
_LETTER = re.compile(r"[^\W\d_]")
_CODE = re.compile(r"(`+).+?\1|https?://[^\s、。，．）」』]+", re.DOTALL)
_QUOTE = re.compile(r"「[^」]*」|『[^』]*』")

_REF = r"(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#\d+"
_MENTION = re.compile(r"(?<![/&#])(?:(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#(?P<number>\d+)(?![0-9A-Za-z_])")
# 番号の直後の題か説明: `#12「題」`・`#12（説明）`・`#12: 説明`
_DESCRIBED_AFTER = re.compile(r"[ \t　]*(?:[「『（(\[【]\s*[^\s#」』）)\]】]|[:：—]\s*[^\s#])")
# 番号の直前の題: `「題」#12`
_TITLED_BEFORE = re.compile(r"[」』]\s*$")
# 説明の後ろに番号だけを括った所: `移行の計画（#12・PR #13）`。`PR（#12）` は説明に数えない
_KIND = r"(?:Issue|PR)?\s*"
_BRACKETED = re.compile(rf"[^\s。、（(](?<!Issue)(?<!PR)\s*[（(]{_KIND}{_REF}(?:[\s、,・と]*{_KIND}{_REF})*\s*[）)]")


@contracts.cached_reader
def _table() -> dict[str, Any]:
    """言い方の表。項目ごとに読み直さない。"""
    return contracts.load_json(TABLE)


class Found(NamedTuple):
    """直す所の並び（種類・項目の場所・当たった文・理由・書き直し方）。`stops` は質問を止めるもの、`notices` は知らせるだけのもの。"""

    stops: list[dict[str, str]]
    notices: list[dict[str, str]]


class _Text(NamedTuple):
    """質問の中の文 1 つと、項目の場所。"""

    path: tuple[str, ...]
    text: str

    @property
    def is_headline(self) -> bool:
        """一覧に 1 行で出る文か。前に指す先を書く所が無いので、厳しく見る。"""
        return len(self.path) == 1 and self._has("headlines")

    @property
    def is_label(self) -> bool:
        """選択肢の名前か。`forward` では変えられず、短い見出しなので、止めずに知らせる。"""
        return self.path[-1] == "label"

    @property
    def is_prose(self) -> bool:
        """利用者の言語で書く文か。"""
        return self.is_headline or not self._has("names")

    @property
    def is_place(self) -> bool:
        return self._has("places")

    @property
    def is_text(self) -> bool:
        return not self._has("not_text")

    def _has(self, group: str) -> bool:
        """場所に、表の項目の組 `group` の名前があるか。"""
        return not set(_table()["fields"][group]).isdisjoint(self.path)

    def row(self, kind: str, found: str, reason: str, rewrite: str) -> dict[str, str]:
        return {"kind": kind, "name": "/".join(self.path), "found": found, "reason": reason, "rewrite": rewrite}


def check(given: Any, language: str, cwd: Path) -> Found:
    """質問・検証リクエスト・学ぶ問い `given` の、言語 `language` での直す所。形に誤りのある `given` も受ける。"""
    code = _LANGUAGE_CODE.fullmatch(language.strip())
    if code is None:
        row = _Text(("--language",), language).row(LANGUAGE, language, "利用者の言語のコードでない", "ja や en のように書く")
        return Found([row], [])
    primary = code["primary"].lower()
    every = list(_strings_in(given))
    texts = [t for t in every if t.is_text]
    foreign = _foreign_rows(texts, primary, language)
    table = _table()["rows"]
    if primary not in table:
        return Found(foreign, [])
    places = [t.text for t in every if t.is_place]
    judged = [*_phrase_rows(texts, table[primary]), *_number_rows(texts, places, cwd)]
    return Found([*foreign, *(row for stops, row in judged if stops)], [row for stops, row in judged if not stops])


def _strings_in(value: Any, path: tuple[str, ...] = ()) -> Iterator[_Text]:
    """入れ子の中の文と、その場所。"""
    if isinstance(value, str) and path:
        yield _Text(path, value)
    elif isinstance(value, (Mapping, list)):
        for key, inner in value.items() if isinstance(value, Mapping) else enumerate(value):
            yield from _strings_in(inner, (*path, str(key)))


def _covered(pattern: re.Pattern[str], text: str) -> str:
    """当たった所を、場所をずらさずに見えなくした文。"""
    return pattern.sub(lambda m: "\0" * len(m[0]), text)


def _is_foreign(text: str, primary: str) -> bool:
    """日本語なのにかなも漢字も無い文か、ほかの言語なのにかなのある文か。"""
    said = _covered(_CODE, text)
    if primary == _JA:
        return _LETTER.search(said) is not None and _JAPANESE.search(said) is None
    return _KANA.search(_covered(_QUOTE, said)) is not None


def _foreign_rows(texts: list[_Text], primary: str, language: str) -> list[dict[str, str]]:
    """利用者の言語で書いていない文の行。"""
    reason = f"利用者の言語（{language}）で書いていない文がある"
    rewrite = f"この文を {language} で書き直す。コマンドと出力はバッククォートで囲む"
    return [t.row(LANGUAGE, t.text, reason, rewrite) for t in texts if t.is_prose and _is_foreign(t.text, primary)]


def _phrase_rows(texts: list[_Text], rules: list[dict[str, str]]) -> Iterator[tuple[bool, dict[str, str]]]:
    """言い方の表 `rules` に当たった所の行と、質問を止めるか。"""
    for text in texts:
        for rule in rules:
            stops = text.is_headline or (rule["stops"] == EVERYWHERE and not text.is_label)
            yield from ((stops, row) for row in _phrases(text, rule))


def _phrases(text: _Text, rule: Mapping[str, str]) -> list[dict[str, str]]:
    """言い方の行 `rule` に当たった所。同じ言い方は 1 回だけ返す。"""
    said = _covered(_QUOTE, _covered(_CODE, text.text))
    phrases = dict.fromkeys(m[0] for m in re.finditer(rule["pattern"], said))
    return [text.row(rule["kind"], phrase, rule["reason"], rule["rewrite"]) for phrase in phrases]


def _number_rows(texts: list[_Text], places: list[str], cwd: Path) -> Iterator[tuple[bool, dict[str, str]]]:
    """番号だけの言及の行と、質問を止めるか。"""
    for text, mention in _bare_numbers(texts, places, cwd):
        rewrite = f"{mention}「題」のように題か説明を添えるか、対象・資料・根拠のどれかに挙げる"
        yield text.is_headline, text.row(NUMBER, mention, "番号だけでは、何の話か分からない", rewrite)


def _bare_numbers(texts: list[_Text], places: list[str], cwd: Path) -> list[tuple[_Text, str]]:
    """題も説明も無く、根拠・対象・資料の場所 `places` にも無い番号と、その文。同じ文の中で説明した番号は除く。"""
    found = [(text, mention, bare) for text in texts for mention, bare in _issue_numbers(text.text)]
    if not any(bare for _, _, bare in found):
        return []
    own = _asked_repo(cwd)
    listed = {_number_key(m["url"] or m["repo"], m["number"], own) for m in map(evidence.ISSUE.match, places) if m is not None}
    described = {(text, _number_key(m["repo"], m["number"], own)) for text, m, bare in found if not bare}
    rows = {}
    for text, mention, _ in found:
        key = _number_key(mention["repo"], mention["number"], own)
        if key not in listed and (text, key) not in described:
            rows[text, mention[0]] = None
    return list(rows)


def _issue_numbers(text: str) -> Iterator[tuple[re.Match[str], bool]]:
    """文の中の番号と、題も説明も無いか。"""
    bracketed = [m.span() for m in _BRACKETED.finditer(text)]
    for mention in _MENTION.finditer(_covered(_QUOTE, _covered(_CODE, text))):
        titled = _DESCRIBED_AFTER.match(text, mention.end()) or _TITLED_BEFORE.search(text, 0, mention.start())
        yield mention, titled is None and not any(start < mention.start() < end for start, end in bracketed)


def _number_key(repo: str | None, number: str, own: str) -> tuple[str, int]:
    """番号の指す先。リポジトリの名前が無ければ、打った所のリポジトリ `own` のもの。"""
    return (repo or own).lower(), int(number)


def _asked_repo(cwd: Path) -> str:
    """打った所のリポジトリの名前。GitHub のリモートが無ければ空（名前の無い番号どうしだけを比べる）。"""
    try:
        return Git(cwd).remote_repo()
    except GitError:  # noqa: NDF401 外部コマンド: リモートの無いリポジトリでも質問は出せる
        return ""
