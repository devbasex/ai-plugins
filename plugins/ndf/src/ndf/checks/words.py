"""禁止語の規則: 用語集が廃止した語（各語の `deprecated` と `deprecated_standalone`）と禁止語（`check.banned.words`）を書かない。

単独でマッチする廃止した語（`deprecated_standalone`。1 文字の語など）は、前後が漢字の出現に当てない（「開発版」「出版」に当てない）。
廃止した語を含む項目の名前（「実行計画」に対する「スプリント実行計画」）と、その語を廃止した項目の `deprecated_except` の語
（「テスト実行計画」など別の分野の正しい語）の中の出現にも当てない。

用語集の保存先はリポジトリの用語集の設定（`.ndf/glossary.json` の `source`）から求める。設定の `check.banned.migrating`
に書いた廃止した語（移行中の語）は、この規則では照らさず、規則 `banned-word-migrating`（`migrating`）が出現を数える。その件数は
ラチェット（`ratchet.json`）が基準と比べ、増えたら落とす（既存の用例を許し、新しく書いた出現で落とす）。
避ける語の例として廃止した語を挙げる文書は、規則のデータ `words.examples` にファイルと語を書いて外す。用語集の設定が無い
リポジトリでは、この規則は何も見ない。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Set
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ndf import identity
from ndf.checks.model import Finding, Scope, Source, read_json

KATAKANA = r"゠-ヿ"
ONLY_KATAKANA = re.compile(rf"^[{KATAKANA}]+$")
ONLY_ASCII = re.compile(r"^[\x00-\x7f]+$")
RULE = "banned-word"
# 移行中の語の出現を数える規則（ラチェットを当てる）
MIGRATING_RULE = "banned-word-migrating"
# 移行中の語の当たりの理由に足す文
MIGRATING = "（移行中の語。件数をラチェットの基準より増やさない）"
# 漢字の範囲（CJK 統合漢字・拡張 A・互換漢字と「々」）。単独でマッチする語の前後に来てはならない字
KANJI = "㐀-䶿一-鿿豈-﫿々"


@dataclass(frozen=True)
class BannedWords:
    """禁止する語 → 理由と、単独でマッチする語（前後が漢字の出現に当てない語）の集合と、廃止した語 → 当てない語の集まり。

    `migrating` は移行中の語（`check.banned.migrating`）→ 理由で、`reasons` に含めない。
    """

    reasons: dict[str, str]
    standalone: frozenset[str]
    exempt: Mapping[str, frozenset[str]] = field(default_factory=dict)
    migrating: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Matcher:
    """1 つの規則が行に当てるもの。正規表現・語 → 理由・廃止した語 → 当てない語の集まり。

    `kept` があれば、当たった語のうち `kept` の語だけを当たりにする（ほかの語は、長い語を先に当てるためだけに正規表現へ入れる）。
    """

    rule: str
    found: re.Pattern[str]
    words: Mapping[str, str]
    exempt: Mapping[str, Collection[str]]
    kept: Optional[Collection[str]] = None


def _read(path: Path) -> Any:
    return read_json(path, "用語集を読めない")


def banned_words(repo_root: Path, config_name: str) -> BannedWords:
    """禁止する語 → 理由（替える語）と単独でマッチする語。用語集の設定（設定の保存先の下の `config_name`）が無ければ空。"""
    config_path = repo_root / identity.FIXED_WORDS["ndf_settings_dir"] / config_name
    if not config_path.is_file():
        return BannedWords({}, frozenset())
    config = _read(config_path)
    glossary = _glossary_from(repo_root, config)
    standalone = _standalone_from(glossary)
    every = {**standalone, **_words_from(config, glossary)}
    moving = _migrating_from(config) - set(_banned_from(config))
    reasons = {w: r for w, r in every.items() if w not in moving}
    migrating = {w: f"{r}{MIGRATING}" for w, r in every.items() if w in moving}
    return BannedWords(reasons, frozenset(standalone), _exempt_from(glossary), migrating)


def _glossary_from(repo_root: Path, config: Mapping[str, Any]) -> dict[str, Any]:
    """用語集の `source` に、語の断片（設定の `terms_dir` の `*.json`。1 語 1 ファイル）を足したもの。"""
    glossary = _read(repo_root / config["source"])
    parts = sorted((repo_root / config["terms_dir"]).glob("*.json")) if "terms_dir" in config else []
    return {**glossary, "terms": [*glossary["terms"], *(_read(p) for p in parts)]}


def _banned_from(config: Mapping[str, Any]) -> list[str]:
    """禁止語（用語集の設定の `check.banned.words`）。無ければ空。"""
    return list(config["check"]["banned"]["words"]) if "banned" in config["check"] else []


def _migrating_from(config: Mapping[str, Any]) -> frozenset[str]:
    """移行中の廃止した語（用語集の設定の `check.banned.migrating`）。無ければ空。"""
    banned = config["check"]["banned"] if "banned" in config["check"] else {}
    return frozenset(banned["migrating"]) if "migrating" in banned else frozenset()


def _listed(term: Mapping[str, Any], key: str) -> list[str]:
    return list(term[key]) if key in term else []


def _exempt_from(glossary: Mapping[str, Any]) -> dict[str, frozenset[str]]:
    """廃止した語 → 当てない語の集まり（その語を含む項目の名前と、その語を廃止した項目の `deprecated_except` の語）。"""
    names = [t["term"] for t in glossary["terms"]]
    exempt: dict[str, set[str]] = {}
    for term in glossary["terms"]:
        for w in (*_listed(term, "deprecated"), *_listed(term, "deprecated_standalone")):
            exempt.setdefault(w, set()).update(_listed(term, "deprecated_except"))
    for w, phrases in exempt.items():
        phrases.update(n for n in names if w in n)
    return {w: frozenset(p) for w, p in exempt.items() if p}


def _exempted(line: str, start: int, end: int, phrases: Collection[str]) -> bool:
    """行の `start`〜`end` の出現が、`phrases` のどれかの出現の中に収まるか。"""
    for phrase in phrases:
        for m in re.finditer(re.escape(phrase), line):
            if m.start() <= start and end <= m.end():
                return True
    return False


def _replacements(glossary: Mapping[str, Any], key: str) -> dict[str, list[str]]:
    """廃止した語 → 替える語（その語を `key` に持つ項目の名前。用語集の並び、重なりは 1 つ）。"""
    found: dict[str, list[str]] = {}
    for term in (t for t in glossary["terms"] if key in t):
        for w in term[key]:
            names = found.setdefault(w, [])
            names += [] if term["term"] in names else [term["term"]]
    return found


def _guide(names: list[str]) -> str:
    """替える語の案内。複数の項目が持つ語は、意味で選ぶ語を並べる（1 つに決めつけない。#3787）。"""
    if len(names) == 1:
        return f"「{names[0]}」と書く"
    return f"意味に合わせて{''.join(f'「{n}」' for n in names)}のどれかで書く"


def _words_from(config: dict[str, Any], glossary: dict[str, Any]) -> dict[str, str]:
    """用語集の設定と用語集から、禁止する語 → 理由（廃止した語は替える語、禁止語は「禁止語」）を作る。

    同じ廃止した語を複数の項目が持つときは、どの項目の語も理由に挙げ、意味で選ばせる。
    """
    words = {w: f"廃止した語。{_guide(names)}" for w, names in _replacements(glossary, "deprecated").items()}
    words.update({w: "禁止語" for w in _banned_from(config)})
    return words


def _standalone_from(glossary: dict[str, Any]) -> dict[str, str]:
    """単独でマッチする廃止した語（`deprecated_standalone`）→ 理由。複数の項目が持つ語は、どの項目の語も理由に挙げる。"""
    return {w: f"廃止した語（単独の出現）。{_guide(names)}" for w, names in _replacements(glossary, "deprecated_standalone").items()}


def _part(word: str, standalone: bool) -> str:
    escaped = re.escape(word)
    if standalone:
        return rf"(?<![{KANJI}]){escaped}(?![{KANJI}])"
    if ONLY_ASCII.match(word):
        return rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])"
    if ONLY_KATAKANA.match(word):
        return rf"(?<![{KATAKANA}]){escaped}(?![{KATAKANA}])"
    return escaped


def pattern(words: Mapping[str, str], standalone: Set[str] = frozenset()) -> re.Pattern[str] | None:
    """長い語から当てる正規表現。ASCII の語とカタカナだけの語は同じ字種の語の内側に、単独の語は漢字の間に当てない。"""
    ordered = sorted(words, key=len, reverse=True)
    return re.compile("|".join(_part(w, w in standalone) for w in ordered)) if ordered else None


def check(scope: Scope, rules: dict[str, Any]) -> list[Finding]:
    """プラグインの下のすべての文字のファイルから、禁止する語（移行中の語を除く）を行ごとに拾う。

    正規表現は、禁止する語のどれかを含む行だけに当てる（全部の行に当てると、この検査の時間の半分を占める。#8177）。"""
    conf = rules["words"]
    banned = _shared_banned(scope, conf)
    found_pattern = pattern(banned.reasons, banned.standalone)
    if found_pattern is None:
        return []
    matcher = Matcher(RULE, found_pattern, banned.reasons, banned.exempt)
    found = []
    for src in _text_sources(scope, conf):
        allowed = _examples(conf["examples"], scope.plugin_rel(src))
        for no, line in _lines_with(src.text, banned.reasons):
            found += _line_findings(matcher, src, no, line, allowed)
    return found


def migrating(scope: Scope, rules: dict[str, Any]) -> list[Finding]:
    """移行中の語の出現を 1 件ずつ拾う（件数はラチェットが基準と比べる）。除き方は `check` と同じ。

    移行中の語のどれかを含む行だけに正規表現を当てる。正規表現にはほかの禁止する語も入れ、
    移行中の語を含む長い廃止した語（`banned-word` が行ごとに落とす語）の中の出現を数えない。
    """
    conf = rules["words"]
    banned = _shared_banned(scope, conf)
    every = {**banned.reasons, **banned.migrating}
    found_pattern = pattern(every, banned.standalone) if banned.migrating else None
    if found_pattern is None:
        return []
    matcher = Matcher(MIGRATING_RULE, found_pattern, every, banned.exempt, frozenset(banned.migrating))
    found = []
    for src in _text_sources(scope, conf):
        allowed = _examples(conf["examples"], scope.plugin_rel(src))
        for no, line in _lines_with(src.text, banned.migrating):
            found += _line_findings(matcher, src, no, line, allowed)
    return found


def added_hits(hits: Collection[Finding], before: Mapping[str, Any]) -> int:
    """移行中の語の出現 `hits`（`migrating`）のうち、変更の前の用語集の設定 `before` では移行中でなかった語の件数。"""
    known = tuple(_detail(w, "") for w in _migrating_from(before))
    return sum(not f.detail.startswith(known) for f in hits)


def _shared_banned(scope: Scope, conf: Mapping[str, Any]) -> BannedWords:
    """禁止する語。1 回の検査で用語集の設定と用語集を 1 回だけ読み、`check` と `migrating` で共有する（`scope.shared`）。"""
    key = f"{__name__}.banned"
    if key not in scope.shared:
        scope.shared[key] = banned_words(scope.repo_root, conf["glossary_config"])
    return scope.shared[key]


def _text_sources(scope: Scope, conf: Mapping[str, Any]) -> list[Source]:
    return [src for src in scope.sources if src.path.name not in conf["skip_files"]]


def _lines_with(text: str, words: Collection[str]) -> list[tuple[int, str]]:
    """`words` のどれかを含む行の、行の番号（1 始まり）と本文。行の順に並べる。"""
    starts: set[int] = set()
    for w in words:
        at = text.find(w)
        while at >= 0:
            starts.add(text.rfind("\n", 0, at) + 1)
            at = text.find(w, at + len(w))
    rows = []
    for start in sorted(starts):
        end = text.find("\n", start)
        rows.append((text.count("\n", 0, start) + 1, text[start : end if end >= 0 else len(text)]))
    return rows


def _line_findings(matcher: Matcher, src: Source, no: int, line: str, allowed: set[str]) -> list[Finding]:
    """1 行の当たり。例として許した語（`allowed`）と当てない語（`matcher.exempt`）の中の出現を除く。"""
    hits = [m.group() for m in matcher.found.finditer(line) if m.group() not in allowed and not _exempt_hit(line, m, matcher.exempt)]
    hits = hits if matcher.kept is None else [w for w in hits if w in matcher.kept]
    return [Finding(matcher.rule, src.rel, no, _detail(w, matcher.words[w])) for w in hits]


def _detail(word: str, reason: str) -> str:
    """指摘の文。語で始める（`added_hits` が語を見分ける）。"""
    return f"「{word}」: {reason}"


def _exempt_hit(line: str, m: re.Match[str], exempt: Mapping[str, Collection[str]]) -> bool:
    """当てない語の中の出現か。当てない語の出現は、廃止した語が当たった行でだけ探す。"""
    return m.group() in exempt and _exempted(line, m.start(), m.end(), exempt[m.group()])


def _examples(examples: dict[str, dict[str, Any]], rel: str) -> set[str]:
    """そのファイルが言い換える前の語の例として挙げてよい語（規則のデータ `words.examples`。プラグインの根からのパス）。"""
    return set(examples[rel]["words"]) if rel in examples else set()
