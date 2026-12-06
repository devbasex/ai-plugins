"""禁止語の規則: 用語集が廃止した語（各語の `deprecated` と `deprecated_standalone`）と禁止語（`check.banned.words`）を書かない。

単独でマッチする廃止した語（`deprecated_standalone`。1 文字の語など）は、前後が漢字の出現に当てない（「開発版」「出版」に当てない）。
廃止した語を含む項目の名前（「実行計画」に対する「スプリント実行計画」）と、その語を廃止した項目の `deprecated_except` の語
（「テスト実行計画」など別の分野の正しい語）の中の出現にも当てない。

用語集の保存先はリポジトリの用語集の設定（`.ndf/glossary.json` の `source`）から求める。設定の `check.banned.skip_deprecated`
に書いた廃止した語は照らさない（既存の用例を移し終えるまで、追加した行の用語チェックだけで照らす語）。
避ける語の例として廃止した語を挙げる文書は、規則のデータ `words.examples` にファイルと語を書いて外す。用語集の設定が無い
リポジトリでは、この規則は何も見ない。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Set
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ndf import identity
from ndf.checks.model import Finding, Scope, Source, read_json

KATAKANA = r"゠-ヿ"
ONLY_KATAKANA = re.compile(rf"^[{KATAKANA}]+$")
ONLY_ASCII = re.compile(r"^[\x00-\x7f]+$")
# 漢字の範囲（CJK 統合漢字・拡張 A・互換漢字と「々」）。単独でマッチする語の前後に来てはならない字
KANJI = "㐀-䶿一-鿿豈-﫿々"


@dataclass(frozen=True)
class BannedWords:
    """禁止する語 → 理由と、単独でマッチする語（前後が漢字の出現に当てない語）の集合と、廃止した語 → 当てない語の集まり。"""

    reasons: dict[str, str]
    standalone: frozenset[str]
    exempt: Mapping[str, frozenset[str]] = field(default_factory=dict)


def _read(path: Path) -> Any:
    return read_json(path, "用語集を読めない")


def banned_words(repo_root: Path, config_name: str) -> BannedWords:
    """禁止する語 → 理由（替える語）と単独でマッチする語。用語集の設定（設定の保存先の下の `config_name`）が無ければ空。"""
    config_path = repo_root / identity.FIXED_WORDS["ndf_settings_dir"] / config_name
    if not config_path.is_file():
        return BannedWords({}, frozenset())
    config = _read(config_path)
    glossary = _read(repo_root / config["source"])
    skip = _skipped_deprecated(config)
    standalone = {w: r for w, r in _standalone_from(glossary).items() if w not in skip}
    reasons = {**standalone, **_words_from(config, glossary, skip)}
    return BannedWords(reasons, frozenset(standalone), _exempt_from(glossary))


def _skipped_deprecated(config: Mapping[str, Any]) -> frozenset[str]:
    """照らさない廃止した語（用語集の設定の `check.banned.skip_deprecated`）。無ければ空。"""
    banned = config["check"]["banned"] if "banned" in config["check"] else {}
    return frozenset(banned["skip_deprecated"]) if "skip_deprecated" in banned else frozenset()


def _listed(term: Mapping[str, Any], key: str) -> list[str]:
    return list(term[key]) if key in term else []


def _exempt_from(glossary: Mapping[str, Any]) -> dict[str, frozenset[str]]:
    """廃止した語 → 当てない語の集まり（その語を含む項目の名前と、その語を廃止した項目の `deprecated_except` の語）。"""
    names = [t["term"] for t in glossary["terms"]]
    exempt: dict[str, set[str]] = {}
    for term in glossary["terms"]:
        for w in _listed(term, "deprecated"):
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


def _words_from(config: dict[str, Any], glossary: dict[str, Any], skip: Set[str] = frozenset()) -> dict[str, str]:
    """用語集の設定と用語集から、禁止する語 → 理由（廃止した語は替える語、禁止語は「禁止語」）を作る。

    同じ廃止した語を複数の項目が持つときは、用語集で先に出る項目の語を理由に書く。`skip` の廃止した語は入れない。
    """
    words: dict[str, str] = {}
    for term in (t for t in glossary["terms"] if "deprecated" in t):
        for w in (w for w in term["deprecated"] if w not in skip):
            words.setdefault(w, f"廃止した語。「{term['term']}」と書く")
    banned = config["check"]["banned"]["words"] if "banned" in config["check"] else []
    words.update({w: "禁止語" for w in banned})
    return words


def _standalone_from(glossary: dict[str, Any]) -> dict[str, str]:
    """単独でマッチする廃止した語（`deprecated_standalone`）→ 理由。同じ語は先に出る項目の語を理由に書く。"""
    words: dict[str, str] = {}
    for term in (t for t in glossary["terms"] if "deprecated_standalone" in t):
        for w in term["deprecated_standalone"]:
            words.setdefault(w, f"廃止した語（単独の出現）。「{term['term']}」と書く")
    return words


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
    """プラグインの下のすべての文字のファイルから、禁止する語を行ごとに拾う。"""
    conf = rules["words"]
    banned = banned_words(scope.repo_root, conf["glossary_config"])
    words = banned.reasons
    found_pattern = pattern(words, banned.standalone)
    if found_pattern is None:
        return []
    found = []
    for src in scope.sources:
        if src.path.name in conf["skip_files"]:
            continue
        allowed = _examples(conf["examples"], scope.plugin_rel(src))
        found += _check_source(src, found_pattern, words, allowed, banned.exempt)
    return found


def _check_source(
    src: Source,
    found_pattern: re.Pattern[str],
    words: dict[str, str],
    allowed: set[str],
    exempt: Mapping[str, Collection[str]],
) -> list[Finding]:
    """1 つのファイルから、例として許した語（`allowed`）と当てない語（`exempt`）の中の出現を除いて禁止する語を行ごとに拾う。"""
    found = []
    for no, line in enumerate(src.text.splitlines(), 1):
        hits = [m.group() for m in found_pattern.finditer(line) if m.group() not in allowed and not _exempt_hit(line, m, exempt)]
        found += [Finding("banned-word", src.rel, no, f"「{w}」: {words[w]}") for w in hits]
    return found


def _exempt_hit(line: str, m: re.Match[str], exempt: Mapping[str, Collection[str]]) -> bool:
    """当てない語の中の出現か。当てない語の出現は、廃止した語が当たった行でだけ探す。"""
    return m.group() in exempt and _exempted(line, m.start(), m.end(), exempt[m.group()])


def _examples(examples: dict[str, dict[str, Any]], rel: str) -> set[str]:
    """そのファイルが言い換える前の語の例として挙げてよい語（規則のデータ `words.examples`。プラグインの根からのパス）。"""
    return set(examples[rel]["words"]) if rel in examples else set()
