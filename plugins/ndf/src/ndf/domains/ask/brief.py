"""依頼の 6 見出し（#7795）と、前の形の依頼の 4 項目（#7572）の、見出しと順番を持つただ 1 つの場所。

3 つの欄（`SUBJECT`）を持つ質問と検証リクエストは、「頼んでいること」「対象」の 2 行と 6 つの見出しで組む（`headed`）。
持たないものは、前の形の 4 項目（頼んでいること・対象・背景・すぐ起きること）で見せる。

質問と検証リクエストを人へ見せるときに、足した項目を今のフロントが読む項目へ写し（`projected`）、全文の Markdown を
組む（`full_text`）。写した形は保存しない。`ndf ask` に残さない承認の行などには、見出しと中身の並び（`own_rows`）を付ける。4 項目の無い前の形の質問には、ID の行だけを足す。
資料は、出す前に確かめた結果（`materials` の `opened`）に合わせて見せる。確かめていないものには、必ずそう書く。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from typing import Any, NamedTuple, Optional
from urllib.parse import urlsplit

from ndf.contracts import limits
from ndf.domains.ask import approval_proof, evidence, files, first_read, materials, permit, shape, verify
from ndf.domains.ask.first_read import Section
from ndf.domains.ask.summary import (
    ASKS_FOR,
    BACKGROUND,
    BLOCKED,
    HAPPENS_NEXT,
    MATERIALS,
    PROBLEM,
    PURPOSE,
    SUBJECT,
    TARGET,
    asks_label,
    is_approval,
    is_headed,
)

# 実物を読めなかったバージョンに書く文
UNREAD = "読めなかった"
# 題を読めなかった対象の名前の後ろに書く文
NO_TITLE = "（題を読めなかった）"
# 質問と検証リクエストの、依頼の 6 見出しの中身の項目。前の形には無い
BRIEF = "brief"
_ADVICE, _EFFECTS, _FACTS = "advice", "effects", "facts"
# 項目の名前 → 見出し。見せる順に並び、始めの 2 つは 6 つの見出しの前に 1 行ずつ置く
_LINES = {ASKS_FOR: "頼んでいること", TARGET: "対象"}
_HEADINGS = {
    **SUBJECT,
    _ADVICE: "推す回答と理由",
    _EFFECTS: "選ぶとどうなるか",
    _FACTS: "分かったこと・資料",
}
_AT_ONCE, _NO_MATERIAL = "すぐ起きること", "資料は無い"
# 推奨の項目を持たない、承認の行とバージョンを出すかの質問の「推す回答と理由」の文
_NO_OWN_ADVICE = "推す回答は無い。検査の結果と、確かめていないことを読んで決める"
_MATERIAL, _UNOPENED = "資料", "開けるかを確かめていない資料"
_NO_EXCERPT = "（GitHub から抜粋を取れなかった。リンクを開いて読む）"
_STATES = {files.WAITING: "回答を待っている", files.ANSWERED: "回答済み", files.RETRACTED: "取り下げ済み"}
_FENCE = re.compile("`{3,}")
_COMMIT = re.compile("[0-9a-f]{40}")
_COMMIT_SHOWN = 7


class _Place(NamedTuple):
    """開く URL の形ごとの、フロントのリンクの種類と根拠の種類。"""

    form: re.Pattern[str]
    link: str
    evidence: str


_PLACES = (
    _Place(re.compile(r"/pull/\d+$"), "pr", "issue"),
    _Place(re.compile(r"/issues/\d+$"), "issue", "issue"),
    _Place(re.compile(r"/commit/[0-9a-f]+$"), "diff", "output"),
    _Place(re.compile(""), "doc", "file"),  # ほかの URL は文書
)


def _url_kinds(url: str) -> _Place:
    return next(place for place in _PLACES if place.form.search(url))


class OwnTexts(NamedTuple):
    """`ndf run` と `ndf supervisor` が自分で組む行の、依頼の 6 見出しの中身（推す回答を除く）。名前は `headed` の `key` と同じ。"""

    premise: str
    problem: str
    to_decide: str
    effects: str
    facts: str


# 見出しの中身を書く欄の名前。初見の確かめが、直す所をこの名前で返す
_WRITTEN_IN = {_ADVICE: shape.RECOMMENDATION, _EFFECTS: "options", _FACTS: "findings"}
# NDF が足す語（見出しなど）を、利用者の段階に合わせる関数
Say = Callable[[str], str]


def _is_request(question: Mapping[str, Any]) -> bool:
    return question.get("kind") == verify.KIND


def _asked_part(question: Mapping[str, Any]) -> Mapping[str, Any]:
    """人が読む欄を持つ所: 質問か、検証リクエストのリクエスト。"""
    part: Mapping[str, Any] = question["request"] if _is_request(question) else question
    return part


def _is_briefed(question: Mapping[str, Any]) -> bool:
    """6 見出しか 4 項目か資料を持つ形か。検証リクエストの対象とすぐ起きることは、前の形も持つので数えない。"""
    if is_headed(_asked_part(question)):
        return True
    if _is_request(question):
        return BACKGROUND in question["request"] or MATERIALS in question["request"]
    return any(key in question for key in (ASKS_FOR, TARGET, BACKGROUND, HAPPENS_NEXT, MATERIALS))


def _title_with_version(material: Mapping[str, Any]) -> str:
    """資料の題とバージョン。"""
    if "version" not in material:
        return str(material["title"])
    version = material["version"]
    return f"{material['title']}（バージョン {version[:_COMMIT_SHOWN] if _COMMIT.fullmatch(version) else version}）"


def _material_text(material: Mapping[str, Any]) -> str:
    """資料の題・バージョン・開く所。"""
    note = f"（{material['note']}）" if "note" in material else ""
    return f"{_title_with_version(material)} {material.get('url') or material['place']}{note}"


def _four(question: Mapping[str, Any], say: Say) -> list[tuple[str, Optional[str]]]:
    """4 項目の見出しと中身。書かれていない項目の中身は None。"""
    label = asks_label(question)
    asks = None if label is None else say(label)
    if _is_request(question):
        request = question["request"]
        target, background, following = verify.target_text(question), request.get(BACKGROUND), request[PURPOSE]
    else:
        target = _material_text(question[TARGET]) if TARGET in question else None
        background, following = question.get(BACKGROUND), question.get(HAPPENS_NEXT)
    return [(_LINES[ASKS_FOR], asks), (_LINES[TARGET], target), ("背景", background), (_AT_ONCE, following)]


def rows(given: Mapping[str, Any], say: Say = str) -> list[dict[str, str]]:
    """4 項目のキーを持つ `given`の、見出し `name` と中身 `text` の並び。書かれていない項目は入らない。"""
    return [{"name": say(name), "text": text} for name, text in _four(given, say) if text is not None]


def headed(question: Mapping[str, Any], say: Say = str) -> list[dict[str, str]]:
    """依頼の 6 見出しの形の質問か検証リクエスト（写す前の形）の、「頼んでいること」「対象」と 6 つの見出しの中身。見せる順にいつも 8 件。"""
    part, is_request = _asked_part(question), _is_request(question)
    texts = {
        **{name: part[name] for name in SUBJECT},
        ASKS_FOR: say(str(asks_label(question))),
        TARGET: verify.target_text(question) if is_request else _material_text(question[TARGET]),
        _ADVICE: "\n".join(_advice_lines(question, say)),
        _EFFECTS: "\n".join(_effect_lines(question, say)),
        _FACTS: "\n".join(_known_lines(question, say)) or say(_NO_MATERIAL),
    }
    return _in_order(texts, say)


def own_rows(asks_for: str, target: Mapping[str, Any], texts: OwnTexts) -> list[dict[str, str]]:
    """推奨と選択肢の項目を持たない、`ndf run` の承認の行とバージョンを出すかの質問の中身。`headed` と同じ見出しと順の 8 件。"""
    lines = {ASKS_FOR: str(asks_label({ASKS_FOR: asks_for})), TARGET: _material_text(target), _ADVICE: _NO_OWN_ADVICE}
    return _in_order({**lines, **texts._asdict()}, str)


def sentences(*parts: str) -> str:
    """文の並びを「。」でつないだ文。AI の書いた文の終わりの「。」とは重ねない。"""
    return "。".join(part.strip().removesuffix("。") for part in parts)


def _in_order(texts: Mapping[str, str], say: Say) -> list[dict[str, str]]:
    return [{"key": key, "name": say(name), "text": texts[key]} for key, name in (_LINES | _HEADINGS).items()]


def _front_rows(question: Mapping[str, Any], say: Say) -> list[dict[str, str]]:
    """今のフロントの項目と端末の質問の文で、先頭に見せる行。6 見出しの形では 3 つの欄を先に置く。"""
    if not is_headed(_asked_part(question)):
        return rows(question, say)
    by_key = {row["key"]: row for row in headed(question, say)}
    at_once = [] if _is_request(question) else [{"name": say(_AT_ONCE), "text": question[HAPPENS_NEXT]}]
    return [*(by_key[key] for key in (*SUBJECT, *_LINES)), *at_once]


def _advice_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    return [say(verify.NO_ADVICE)] if _is_request(question) else _advice(question, say)


def _effect_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    """選択肢ごとに変わることと、すぐ起きること。検証リクエストは、回答の 3 つのそれぞれで起きることだけを持つ。"""
    at_once = [] if _is_request(question) else [f"{say(_AT_ONCE)}: {question[HAPPENS_NEXT]}"]
    return [*map(_option_text, question["options"]), *at_once]


def _known_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    """分かったこと・根拠の場所・資料。抜粋と全文は長いので、今の項目（`evidence`・`preparation`）で見せる。"""
    known = [] if _is_request(question) else [*question["findings"], *map(_evidence_named, question["evidence"])]
    return [*known, *_material_lines(question, say), *_not_read_lines(question, say)]


def led(said: str, shown: Sequence[Mapping[str, str]]) -> str:
    """文 `said` の先頭に、見出しと中身の並び `shown`（`rows` か `headed` の形）を 1 行ずつ置いた文。"""
    return "\n".join([*(f"{row['name']}: {row['text']}" for row in shown), said])


def issue_named(name: str, title: str) -> str:
    """Issue の番号 `name` と題。読めなかった題（空）は、そう書く。"""
    return f"{name}『{title}』" if title else f"{name}{NO_TITLE}"


def issue_target(name: str, title: str, link: str, updated: Optional[str]) -> dict[str, str]:
    """Issue（`name` は人が読む番号）を対象にする形。バージョンは最後に変わった時刻。読めなかった題（空）と時刻（None）は、そう書く。"""
    kind = "github" if urlsplit(link).hostname == "github.com" else "url"
    return {
        "kind": kind,
        "place": link,
        "title": f"Issue {issue_named(name, title)}",
        "version": f"{updated} に更新" if updated else UNREAD,
    }


def issue_evidence(link: str, note: str, excerpt: str) -> dict[str, Any]:
    """質問の根拠の Issue 1 つ（`ask.schema.json` の `evidence`。抜粋は渡した文で、切らず伏せない）。"""
    return {"kind": "issue", "ref": link, "url": link, "note": note, "excerpt": excerpt, "clipped": False, "redacted": False}


def file_evidence(ref: str, note: str, excerpt: str) -> dict[str, Any]:
    """質問の根拠のファイルの場所 1 つ（`ask.schema.json` の `evidence`。抜粋は渡した文で、切らず伏せない）。"""
    return {"kind": "file", "ref": ref, "note": note, "excerpt": excerpt, "clipped": False, "redacted": False}


def _head_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    """先頭に見せる行。残していない質問は ID を持たないので、ID の行も無い。"""
    lines = [f"{row['name']}: {row['text']}" for row in _front_rows(question, say)] if _is_briefed(question) else []
    return [*lines, *_id_lines(question, say)]


def _id_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    if "id" not in question:
        return []
    times = files.times_revised(question)
    ident = files.short_id(question["id"]) + (f"（直し {times} 回目）" if times else "")
    return [f"{say('依頼の ID')}: {ident}"]


def _materials(question: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """見出しと、対象か資料の並び。検証リクエストの対象は資料の形でなく、守りの質問の対象は止めた操作で開く物ではないので、入らない。"""
    given = _asked_part(question)
    target = [("対象", question[TARGET])] if TARGET in question and not permit.holds_operation(question) else []
    return [*target, *((_MATERIAL, m) for m in (given[MATERIALS] if MATERIALS in given else []))]


def _is_unopened(material: Mapping[str, Any]) -> bool:
    """開けるかを確かめていないか。確かめる前に残した資料は、結果（`opened`）を持たない。"""
    return material.get("opened") not in (materials.CONFIRMED, materials.INLINE)


def _unopened_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    return [f"{say(_UNOPENED)}: {_material_text(m)}" for _, m in _materials(question) if _is_unopened(m)]


def _not_read_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    """初めて読む人に通じるかを確かめずに出したことの 1 行。確かめて通じたものと、確かめないリクエスト（NDF が組んだものなど）では空。"""
    text = first_read.not_read_text(question[files.FIRST_READ]) if files.FIRST_READ in question else None
    return [] if text is None else [say(text)]


def reading_sections(question: Mapping[str, Any]) -> list[Section]:
    """初見の AI に読ませる、質問か検証リクエスト（残す形）の題と見出しごとの文。資料と根拠は題と場所だけで、中身と、出した理由・直した経緯・状態は入れない。"""
    given = {k: v for k, v in question.items() if k != files.FIRST_READ}
    is_request, part = _is_request(given), _asked_part(given)
    title = Section("title", "検証リクエスト", part["title"]) if is_request else Section("question", "質問", given["question"])
    rows = [
        Section(_WRITTEN_IN[row["key"]] if row["key"] in _WRITTEN_IN else row["key"], row["name"], row["text"])
        for row in _rows_with_key(given)
    ]
    steps = [Section("steps", "手順", verify.procedure_text(given))] if is_request else []
    return [title, *rows, *steps]


def _rows_with_key(question: Mapping[str, Any]) -> list[dict[str, str]]:
    """見出しと中身の並び。前の形の質問では、書かれた欄と、選択肢・推奨・分かったことを並べる。"""
    if is_headed(_asked_part(question)):
        return headed(question)
    four = zip((ASKS_FOR, TARGET, BACKGROUND, PURPOSE if _is_request(question) else HAPPENS_NEXT), _four(question, str), strict=True)
    blocked = [(BLOCKED, "決めないと止まるもの", question[BLOCKED])] if BLOCKED in question else []
    lines = {
        _ADVICE: _advice_lines(question, str),
        _EFFECTS: map(_option_text, question["options"]),
        _FACTS: _known_lines(question, str),
    }
    known = [(key, _HEADINGS[key], "\n".join(texts)) for key, texts in lines.items()]
    return [{"key": key, "name": name, "text": text} for key, name, text in (*((k, *row) for k, row in four), *blocked, *known) if text]


def _chunks(body: str) -> list[tuple[str, bool]]:
    """全文を根拠の抜粋 1 件の上限ごとに分けた文と、前の文と同じ行の続きか。続きでない文は、改行を挟んでつなぐと全文に戻る。

    行と字は、フロントと同じく改行と UTF-16 で数える。違う数え方で分けると、フロントが黙って切るためである。"""
    rows, chars = int(limits.value(evidence.LIMIT, "count")), int(limits.value(evidence.LIMIT, evidence.MAX_CHARS))
    out: list[tuple[str, bool]] = []
    held: list[str] = []
    for line in body.removesuffix("\n").split("\n"):
        if held and (len(held) == rows or text_units("\n".join([*held, line])) > chars):
            out.append(("\n".join(held), False))
            held = []
        if text_units(line) > chars:
            step = chars if text_units(line) == len(line) else chars // 2
            out += [(line[at : at + step], at > 0) for at in range(0, len(line), step)]
        else:
            held.append(line)
    return [*out, ("\n".join(held), False)] if held else out


def text_units(text: str) -> int:
    """フロントが数える字の数（UTF-16）。"""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _material_evidence(label: str, material: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """資料を根拠の形にする。確かめる前に残した資料と GitHub の外の URL は、見せる中身が無いので根拠にしない。"""
    note = f"{label}: {_title_with_version(material)}"
    if material.get("opened") == materials.INLINE:
        parts, path = _chunks(material["body"]), evidence.split_place(material["place"])[0]
        for i, (text, goes_on) in enumerate(parts, 1):
            part = f"（{i}/{len(parts)}{'。前の行の続き' if goes_on else ''}）" if len(parts) > 1 else ""
            yield {
                "kind": "output", "ref": f"{material['place']}{part}", "command": f"cat {path}", "note": note,
                "excerpt": text, "clipped": False, evidence.REDACTED: material[evidence.REDACTED],
            }  # fmt: skip
    elif material["kind"] == "github" and "opened" in material:
        place, url = material["place"], material["url"]
        row = {
            "kind": _url_kinds(url).evidence,
            "ref": place,
            "url": url,
            "note": note,
            "excerpt": _NO_EXCERPT,
            "clipped": False,
            evidence.REDACTED: False,
        }
        if row["kind"] == "output":
            row["command"] = f"git show --no-patch --format=%B {material['version']}"
        yield {**row, **{key: material[key] for key in ("excerpt", "clipped", evidence.REDACTED) if key in material}}


def _shown_evidence(question: Mapping[str, Any], kinds: Collection[str] = ("github", "inline")) -> list[dict[str, Any]]:
    """根拠と、種類が `kinds` の対象と資料を根拠の形にしたもの。"""
    return [
        *question["evidence"],
        *(row for label, m in _materials(question) if m["kind"] in kinds for row in _material_evidence(label, m)),
    ]


def _links_with_materials(question: Mapping[str, Any]) -> dict[str, Any]:
    """リンクの項目。URL のある資料も入れる。1 つも無ければ項目も無い。"""
    rows = [
        {"kind": _url_kinds(url).link, "url": url, "title": m["title"]}
        for _, m in _materials(question)
        if (url := m.get("url")) is not None
    ]
    links = [*(question["links"] if "links" in question else []), *rows]
    return {"links": links} if links else {}


def _preparation_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    """検証リクエストの準備の後ろに足す、確かめた資料。`inline` は全文を続ける。"""
    out = []
    for _, m in _materials(question):
        if m.get("opened") == materials.INLINE:
            out += [f"{say(_MATERIAL)}: {_title_with_version(m)} {m['place']}", m["body"].removesuffix("\n")]
        elif not _is_unopened(m):
            out.append(f"{say(_MATERIAL)}: {_material_text(m)}")
    return out


def projected(question: Mapping[str, Any], say: Say = str) -> dict[str, Any]:
    """今のフロントが読む項目へ、見出しと資料を写した質問。6 見出しの形には、見せる順の中身（`BRIEF`）も足す。学ぶ問いは頼みごとではないので、短い ID だけを足す。"""
    out = {**question, "short_id": files.short_id(question["id"])} if "id" in question else dict(question)
    if files.is_learn(question):
        return out
    is_new = is_headed(_asked_part(question))
    if is_new:
        out[BRIEF] = headed(question, say)
    head, unchecked = _head_lines(question, say), [*_unopened_lines(question, say), *_not_read_lines(question, say)]
    if not _is_request(question):
        shown = {
            "findings": [*head, *question["findings"], *unchecked],
            "evidence": _shown_evidence(question),
            **_links_with_materials(question),
            # 今のフロントは、この項目が無いと質問を読めない
            **({BLOCKED: question[PROBLEM]} if is_new else {}),
        }
        return {**out, **shown}
    request = question["request"]
    # 見出しがあれば、目的は「すぐ起きること」か「決めたいこと」の行に入っている
    purpose = head if _is_briefed(question) else [*head, request[PURPOSE]]
    preparation = "\n".join([request["preparation"], *_preparation_lines(question, say), *unchecked])
    return {
        **out,
        "request": {**request, TARGET: verify.front_target(request[TARGET]), PURPOSE: "\n".join(purpose), "preparation": preparation},
    }


def question_with_brief(question: Mapping[str, Any], say: Say) -> str:
    """フロントの無い会話で聞く質問の文。先頭に見出しの行を置く。"""
    return "\n".join([*_head_lines(question, say), question["question"]])


def material_names(question: Mapping[str, Any]) -> list[str]:
    """Issue に書いてよい資料の行。手元だけのファイル（`inline`）は、題とバージョンだけにする。"""
    return [_title_with_version(m) if m["kind"] == "inline" else _material_text(m) for _, m in _materials(question)]


def full_text(question: Mapping[str, Any], revised: Sequence[str] = ()) -> str:
    """残した質問か検証リクエスト（写す前の形）の全文の Markdown。`revised` は直した経緯（1 回ごとの文。古い順）。"""
    if _is_request(question):
        title = f"検証リクエスト: {question['request']['title']}"
    else:
        title = f"{'承認の依頼' if is_approval(question) else '質問'}: {question['question']}"
    head, body = (_headed_parts if is_headed(_asked_part(question)) else _four_parts)(question)
    rest = [
        _bullet_section("出した理由", _reason_rows(question)),
        _bullet_section("直した経緯", [*revised]),
        _bullet_section("状態", _state_rows(question)),
    ]
    return "\n\n".join([f"# {title}", _bulleted([*head, *_not_read_lines(question, str)]), *(part for part in (*body, *rest) if part)])


def _headed_parts(question: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """6 見出しの形の全文の、先頭の行と、6 つの見出しの章（検証リクエストは手順の章も）。"""
    texts = {row["key"]: row["text"] for row in headed(question)}
    lists = {_ADVICE: _advice_lines(question, str), _EFFECTS: _effect_lines(question, str)}
    texts |= {key: _bulleted(lines) for key, lines in lists.items()} | {_FACTS: _facts_text(question) or _NO_MATERIAL}
    lines = [*(f"{name}: {texts[key]}" for key, name in _LINES.items()), *_id_lines(question, str)]
    steps = [verify.procedure_text(question).strip()] if _is_request(question) else []
    return lines, [*(f"## {name}\n\n{texts[key]}" for key, name in _HEADINGS.items()), *steps]


def _facts_text(question: Mapping[str, Any]) -> str:
    """全文の「分かったこと・資料」の中身。根拠の抜粋と、質問の中で読む全文も続ける。"""
    known = [] if _is_request(question) else [_bulleted(question["findings"]), *map(_evidence_text, _shown_evidence(question, ("github",)))]
    return "\n\n".join(part for part in (*known, _materials_text(question)) if part)


def _four_parts(question: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """前の形の全文の、先頭の行と章。"""
    if _is_request(question):
        aim = "" if _is_briefed(question) else verify.aim_text(question)
        body = [f"{aim}{verify.work_text(question)}".strip()]
    else:
        body = [
            _bullet_section("分かったこと", question["findings"]),
            _evidence_section(question),
            _bullet_section("選択肢", [_option_text(o) for o in question["options"]]),
            _bullet_section("推奨", _advice(question, str)),
        ]
    found = _materials_text(question)
    return _head_lines(question, str), [*body, f"## 資料\n\n{found}" if found else ""]


def _materials_text(question: Mapping[str, Any]) -> str:
    """資料とリンクの箇条書きと、質問の中で読む全文。無ければ空。"""
    bodies = (_inline_body(m) for _, m in _materials(question))
    return "\n".join(part for part in (_bulleted(_material_lines(question, str)), *bodies) if part)


def _material_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    """対象と資料とリンクを 1 行ずつ。対象も入れるのは、開けるかを確かめていないことを読めるようにするためである。"""
    links = question["links"] if "links" in question else []
    return [*(_material_row(m, say) for _, m in _materials(question)), *(f"{link['title']}: {link['url']}" for link in links)]


def _bulleted(lines: Sequence[str]) -> str:
    return "\n".join(f"- {line}" for line in lines)


def _bullet_section(name: str, lines: list[str]) -> str:
    """見出しと箇条書き。中身が無ければ空。"""
    return f"## {name}\n\n{_bulleted(lines)}" if lines else ""


def _material_row(material: Mapping[str, Any], say: Say) -> str:
    """「資料」の 1 行。"""
    return f"{say(_UNOPENED)}: {_material_text(material)}" if _is_unopened(material) else _material_text(material)


def _inline_body(material: Mapping[str, Any]) -> str:
    """質問の中で読む全文。ほかの資料では空。"""
    if material.get("opened") != materials.INLINE:
        return ""
    body = _fenced(material["body"].removesuffix("\n"))
    return f"\n{_title_with_version(material)} の全文:\n\n{body}"


def _evidence_section(question: Mapping[str, Any]) -> str:
    """根拠と、GitHub の資料の抜粋。`inline` は「資料」の章に全文を書く。無ければ空。"""
    rows = _shown_evidence(question, ("github",))
    return "\n\n".join(["## 根拠", *map(_evidence_text, rows)]) if rows else ""


def _fenced(text: str) -> str:
    """文の中の囲みで切れないよう、それより長い囲みで囲む。"""
    fence = "`" * max([3, *(len(found) + 1 for found in _FENCE.findall(text))])
    return f"{fence}\n{text}\n{fence}"


def _evidence_text(row: Mapping[str, Any]) -> str:
    """根拠 1 つの場所と抜粋。"""
    clipped = "（抜粋は一部）" if row["clipped"] else ""
    return f"- {_evidence_named(row)}{clipped}\n\n{_fenced(row['excerpt'])}"


def _evidence_named(row: Mapping[str, Any]) -> str:
    """根拠 1 つの場所と、何を示すか。"""
    return " ".join(str(row[key]) for key in ("ref", "url", "command", "note") if key in row)


def _option_text(option: Mapping[str, Any]) -> str:
    compared = "".join(f"／{name}: {value}" for name, value in option["compare"].items()) if "compare" in option else ""
    name = option["shown" if "shown" in option else "label"]
    sample = f"\n  見本: {option['sample']}" if "sample" in option else ""
    return f"{name}: {option['changes']}{compared}{sample}"


def _advice(question: Mapping[str, Any], say: Say) -> list[str]:
    more = (("推奨が変わる条件", "changes_if"), ("後から変えられるか", "reversible"))
    return [shape.recommended_text(question), *(f"{say(name)}: {question[key]}" for name, key in more if key in question)]


def _reason_rows(question: Mapping[str, Any]) -> list[str]:
    """出した理由: 区分・決めないと止まるもの・元の行・出した会話。"""
    rows = [f"区分: {question['source']}"]
    if BLOCKED in question and not is_headed(question):  # 6 見出しの形では、`PROBLEM` の章で読める
        rows.append(f"決めないと止まるもの: {question[BLOCKED]}")
    if (decided := question.get("decide")) is not None:
        rows.append(f"元の行: Issue {decided['issue']} の `{decided[approval_proof.CONDITION]}`")
    if "session" not in question:  # 残していない質問は、出した会話がそのまま聞く
        return rows
    session = question["session"]
    return [
        *rows,
        f"出した会話: {'不明（会話の外の工程が出したものを含む）' if session is None else session}（{question[files.ASKED_AT]}）",
    ]


def _state_rows(question: Mapping[str, Any]) -> list[str]:
    if "state" not in question:
        return []
    rows, answer, retracted = [_STATES[question["state"]]], question["answer"], question[files.RETRACTED]
    if answer is not None:
        by = "" if answer["by"] is None else f"（{answer['by']}）"
        step = f" 手順 {answer['step']}" if answer.get("step") is not None else ""
        rows.append(f"回答: {files.said(answer)}{step}{by} {answer['at']}")
        if read := files.read_revision_note(question):
            rows.append(read)
        if verify.SUBSTITUTION in answer:
            rows.append(f"代わりに確かめた環境: {answer[verify.SUBSTITUTION]}")
    if retracted is not None:
        rows.append(f"取り下げた理由: {retracted['reason']} {retracted['at']}")
    return rows
