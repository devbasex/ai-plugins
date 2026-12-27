"""段階に合わせて、文の専門の語と漢字を直す（#6700。設計は docs/ndf/detail/beginner-mode.md の「文の検査と直し」）。

段階の決まりは `contracts/beginner/stages.json` の行、漢字の表は `kanji.json`、言い換えと読みの直しは `plain-words.json` が持ち、
段階の名前で分岐しない。直す順は、言い換え → 辞書の読み → 形態素解析の読みで、コード・URL・パスと、付いているふりがなは変えない。
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping
from functools import lru_cache
from typing import Any

from ndf import contracts

# 漢字の文字の、Unicode の名前の始まり
HAN = ("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH")
# 数えるもの: 言い換えた語・ふりがなを付けた語・かなに開いた語・読みが分からず残した漢字・段階の長さを超えた文
COUNTS = ("words", "ruby", "kana", "unreadable", "long_sentences")
# 辞書の `verb`（一段の動詞の「る」を除いた形）に続く、「する」の活用の置き換え
_ICHIDAN = {"する": "る", "すれ": "れ", "し": "", "さ": "ら", "でき": "られ"}
_VERB = r"(?P<verb>する|すれ|し(?!か)|さ(?=れ)|でき)?"
_RUBY = re.compile(r"｜([^《》\n]*)《([^》\n]*)》")
# 変えない所: コード・付いているふりがな・URL・絶対パス
_KEPT = re.compile(r"```.*?```|`[^`\n]*`|｜[^《》\n]*《[^》\n]*》|https?://[!-~]+|(?<!\S)~?/[^\s、。]+", re.S)
_SENTENCE = re.compile(r"(?<=[。！？\n])")
# ふりがなを付ける品詞。ほかはかなに開く
_NOUNS = {"名詞", "接頭辞", "接尾辞"}
_TO_HIRAGANA = {code: code - 0x60 for code in range(ord("ァ"), ord("ヶ"))}
# 語の端が続いていれば別の語とみなす、同じ種類の文字（端の文字の種類 → 前に続く文字・後に続く文字）
_JOINED = (
    (re.compile("[A-Za-z0-9]"), r"(?<![A-Za-z0-9_./-])", r"(?!\.?[A-Za-z0-9_/-])"),
    (re.compile("[ァ-ヶー]"), "(?<![ァ-ヶー])", "(?![ァ-ヶー])"),
    (re.compile("[一-龠々]"), "(?<![一-龠々])", "(?![一-龠々])"),
)


def _is_han(char: str) -> bool:
    return unicodedata.name(char, "").startswith(HAN)


def stage_named(stage: str) -> dict[str, Any]:
    """段階の行（`stages.json`）。"""
    return next(row for row in contracts.load_json("beginner/stages.json")["stages"] if row["stage"] == stage)


def usable_kanji(stage: str) -> str:
    """段階で使ってよい漢字の全部（表の先頭の行から、段階の表の行まで）。"""
    rows, last = contracts.load_json("beginner/kanji.json")["rows"], stage_named(stage)["kanji"]
    end = next(i for i, row in enumerate(rows) if row["id"] == last)
    return "".join(row["chars"] for row in rows[: end + 1])


def _usable_forms(stage: str) -> set[str]:
    """使ってよい漢字と、同じに扱う異なる字体。"""
    usable = set(usable_kanji(stage))
    return usable | {form for form, char in contracts.load_json("beginner/kanji.json")["variants"].items() if char in usable}


def kanji_outside(text: str, stage: str) -> list[dict[str, Any]]:
    """`text` の中の、段階の表の外の漢字と場所（行と、行の中の文字の位置。どちらも 1 から）。"""
    usable = _usable_forms(stage)
    return [
        {"kind": "outside-kanji", "char": char, "line": line, "column": column}
        for line, words in enumerate(text.splitlines(), 1)
        for column, char in enumerate(words, 1)
        if char not in usable and _is_han(char)
    ]


def ruby_in_brackets(text: str) -> str:
    """ふりがな `｜漢字《かんじ》` を、`<ruby>` を出せない所（端末・Slack）の書き方 `漢字（かんじ）` にする。"""
    return _RUBY.sub(r"\1（\2）", text)


def _outside_kept(text: str, fix: Callable[[str], str]) -> str:
    """変えない所（`_KEPT`）を残し、ほかを `fix` で直す。"""
    out, end = [], 0
    for kept in _KEPT.finditer(text):
        out += [fix(text[end : kept.start()]), kept.group()]
        end = kept.end()
    return "".join([*out, fix(text[end:])])


def _borders(word: str) -> tuple[str, str]:
    """`word` の前と後ろに同じ種類の文字が続かないことを見る正規表現。"""
    before = next((b for kind, b, _ in _JOINED if kind.match(word[0])), "")
    after = next((a for kind, _, a in _JOINED if kind.match(word[-1])), "")
    return before, after


def _any_of(words: list[str]) -> str:
    """`words` のどれかが、もっと長い語の一部でない所に当たる正規表現（長い語を先に当てる）。"""
    return "|".join(re.escape(word).join(_borders(word)) for word in sorted(words, key=len, reverse=True))


@lru_cache(maxsize=1)
def _tokenizer() -> Any:
    from sudachipy import Dictionary, SplitMode

    return Dictionary(dict="small").tokenizer(mode=SplitMode.C)


class Fixer:
    """段階の行 1 つに合わせて文を直し、直した数を `counts` に足す。"""

    def __init__(self, row: Mapping[str, Any]) -> None:
        data = contracts.load_json("beginner/plain-words.json")
        self.counts: Counter[str] = Counter(dict.fromkeys(COUNTS, 0))
        self._longest = row["sentence_max"]
        self._usable = _usable_forms(row["stage"])
        key, self._form = data["forms"][row["terms"]]["use"], data["forms"][row["terms"]]["form"]
        # 語を残す書き方か。残すなら、言い換えを添えるのは初めて出す所だけにする
        self._keeps_word = "{word}" in self._form
        self._words = {w["word"]: {"plain": w[key], "verb": w.get("verb")} for w in data["words"] if key in w}
        # もう並べて書いてある所。もう一度並べない
        both = [form["form"] for form in data["forms"].values() if "{word}" in form["form"]]
        written = [w for w in data["words"] if "beside" in w and w["word"] in self._words]
        self._pairs = {form.format(plain=w["beside"], word=w["word"]): w["word"] for w in written for form in both}
        self._word = re.compile(f"(?:(?P<pair>{_any_of([*self._pairs])})|(?P<word>{_any_of([*self._words])})){_VERB}")
        self._readings = {r["word"]: r["reading"] for r in data["readings"] if self._has_outside(r["word"])}
        # 後ろは限らない（「一度見る」「版数」でも読みは同じ）
        self._reading = re.compile("|".join(_borders(word)[0] + re.escape(word) for word in self._readings)) if self._readings else None

    def fix(self, text: str) -> str:
        """直した文。ふりがなは `｜漢字《かんじ》` で付ける。同じ文にもう一度当てても変わらない。"""
        seen: set[str] = set()
        out = _outside_kept(text, lambda part: self._word.sub(lambda m: self._plain(m, seen), part))
        if self._reading is not None:
            reading = self._reading
            out = _outside_kept(out, lambda part: reading.sub(lambda m: self._read_by_dictionary(m.group()), part))
        out = _outside_kept(out, lambda part: "".join(self._read(s) for s in _SENTENCE.split(part)))
        if self._longest is not None:
            self.counts["long_sentences"] += sum(len(s.strip()) > self._longest for s in _SENTENCE.split(_RUBY.sub(r"\1", out)))
        return out

    def _has_outside(self, text: str) -> bool:
        return any(char not in self._usable and _is_han(char) for char in text)

    def _plain(self, found: re.Match[str], seen: set[str]) -> str:
        """語 1 つの言い換え。語を残す段階では、初めて出す所だけに言い換えを並べる。"""
        word = found["word"] or self._pairs[found["pair"]]
        plain, verb, ending = self._words[word]["plain"], self._words[word]["verb"], found["verb"]
        if self._keeps_word:
            if word in seen:
                return found.group()
            seen.add(word)
        elif ending is not None and verb is not None:
            self.counts["words"] += 1
            return verb + _ICHIDAN[ending]
        new = self._form.format(plain=plain, word=word) + ("" if ending is None else ending)
        self.counts["words"] += new != found.group()
        return new

    def _read_by_dictionary(self, word: str) -> str:
        return self._with_reading(word, self._readings[word], noun=all(_is_han(char) for char in word))

    def _with_reading(self, word: str, reading: str, *, noun: bool) -> str:
        self.counts["ruby" if noun else "kana"] += 1
        return f"｜{word}《{reading}》" if noun else reading

    def _read(self, sentence: str) -> str:
        """表の外の漢字を含む語に読みを付ける。無い文は解析しない。"""
        if not self._has_outside(sentence):
            return sentence
        out = []
        for token in _tokenizer().tokenize(sentence):
            word = token.surface()
            reading = token.reading_form().translate(_TO_HIRAGANA)
            if not self._has_outside(word):
                out.append(word)
            elif not reading or token.is_oov() or any(_is_han(char) for char in reading):
                self.counts["unreadable"] += sum(self._has_outside(char) for char in word)
                out.append(word)
            else:
                out.append(self._with_reading(word, reading, noun=token.part_of_speech()[0] in _NOUNS))
        return "".join(out)
