"""Issue の管理先（GitHub か Redmine か）の判定と、Redmine の設定・参照の書き方・作業の全体のブランチの判定（#5418）。

HTTP も状態ディレクトリも読まない純粋な関数だけを置く。GitHub か Redmine かを分けるのはこのモジュールだけで、
工程の各コマンドは `kind_of(main) == "redmine"` だけで分け、ほかの値では今の経路を通す。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Optional
from urllib.parse import urlsplit

from ndf.contracts.closing import CLOSING, TICKET_MARK
from ndf.core import places

# 管理先の値 `redmine`
REDMINE = "redmine"
# 人に見せる文と GitHub に書く文で、番号の前に置く記号（管理先の値 → 記号。表に無い管理先は GitHub と同じ `#`）。GitHub は `#` の後が数字の形だけを
# 参照と読むので、`#R12` は GitHub の同じ番号の Issue・PR へのリンクにならない（#7145）
_ISSUE_MARK = "#"
_TICKET_MARKS = {REDMINE: TICKET_MARK}
# チケットの番号の前に付く記号として読む形（正規表現）: `#R12` と、前に書いた `redmine#12`・人が書く `R#12`
TICKET_MARK_FORMS = r"(?:#R|(?:\bredmine|\bR)#)"
_NUMBER_FORM = re.compile(rf"(?:{TICKET_MARK_FORMS}|#)?([0-9]+)")
# 抽出条件の設定のキー
FILTER_KEY = "issues.redmine.filter"
SUMMARY_FORM = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_PREFIX_FORM = re.compile(r"[a-z0-9-]+(/[a-z0-9-]+)*/")
_BARE = re.compile(r"(?<![\w/#])#(\d+)\b")


class ConfigError(ValueError):
    """設定の項目の誤り。`str` の先頭が項目名（例: `issues.redmine.statuses.done`）。"""


class RefError(ValueError):
    """チケットの参照かブランチの要約の書き方の誤り。"""


@dataclass(frozen=True)
class RedmineConfig:
    """`issues.redmine` と環境変数 `REDMINE_SERVER`。`url` は GitHub に書く参照の URL（任意）、`endpoint` は接続先の識別に使う URL
    （`REDMINE_SERVER`、無ければ `url`）。実際の接続先と資格情報は redmine-cli が決める（#5574）。"""

    url: Optional[str]
    url_public: bool
    endpoint: Optional[str]
    project: str
    statuses: Mapping[str, int]
    branch_prefix: str
    include_subprojects: bool = False


def _project_doc(main: Path) -> Any:
    """メインディレクトリ `main` の `.ndf/project.json`。`main` から直に読み、git を起動しない（PR 5508 の指摘 r1-2）。"""
    try:
        return json.loads((main / places.file_relpath("project")).read_text(encoding="utf-8"))
    except (OSError, ValueError, places.PlaceError):  # noqa: NDF401 ファイル: 読めない・壊れた設定は未設定として扱う
        return None


def _issues_section(doc: Any) -> Mapping[str, Any]:
    """設定の本文 `doc` の `issues`。`doc` か `issues` が表でなければ空。"""
    issues = doc.get("issues") if isinstance(doc, Mapping) else None
    return issues if isinstance(issues, Mapping) else {}


def kind_of(main: Path) -> Optional[str]:
    """`.ndf/project.json` の `issues.primary`。値は丸めない（`markdown` は `markdown`）。未設定・読めない・`unknown` は None。"""
    value = _issues_section(_project_doc(main)).get("primary")
    return value if isinstance(value, str) and value and value != "unknown" else None


def redmine_main(cwd: Path) -> Optional[Path]:
    """`cwd` のリポジトリの管理先が Redmine なら、そのメインディレクトリ。ほかの管理先と git の外は None。git を起動しない。"""
    try:
        main = places.layout_main_dir(cwd)
    except places.PlaceError:  # noqa: NDF401 外部コマンド: git の外は設定を持たないので、Redmine として扱わない
        return None
    return main if kind_of(main) == REDMINE else None


def _https(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.startswith("https://") or not urlsplit(value).hostname:
        raise ConfigError(f"{field} は https:// で始まる URL で書く: {value!r}")
    return value.rstrip("/")


# 設計とスプリントの PR の head の接頭辞
PROCESS_PREFIXES = ("sprint/", "design/")
# NDF が作るブランチの接頭辞（チケットのブランチの接頭辞はこれと重ねられない）
NDF_PREFIXES = (*PROCESS_PREFIXES, "feat/", "release/")


def redmine_config(main: Path, env: Mapping[str, str]) -> RedmineConfig:
    """`issues.redmine` を読んで確かめる。誤りは `ConfigError`。`REDMINE_SERVER` が無くてもここでは止めない。"""
    raw = _issues_section(_project_doc(main)).get("redmine")
    if not isinstance(raw, Mapping):
        raise ConfigError("issues.redmine が無い")
    url = _https(raw["url"], "issues.redmine.url") if "url" in raw else None
    given = env.get("REDMINE_SERVER")
    endpoint = given.rstrip("/") if given else url
    project = raw.get("project")
    if not isinstance(project, str) or not project:
        raise ConfigError("issues.redmine.project は文字列で書く")
    found = raw.get("statuses")
    if not isinstance(found, Mapping):
        raise ConfigError("issues.redmine.statuses は done・rejected・reopen を持つ表で書く")
    statuses: dict[str, int] = {}
    for key in ("done", "rejected", "reopen"):
        value = found.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            raise ConfigError(f"issues.redmine.statuses.{key} は整数で書く: {value!r}")
        statuses[key] = value
    prefix = raw.get("branch_prefix")
    if not isinstance(prefix, str) or not _PREFIX_FORM.fullmatch(prefix):
        raise ConfigError(f"issues.redmine.branch_prefix は英小文字・数字・ハイフン・/ で書き、/ で終える: {prefix!r}")
    for own in NDF_PREFIXES:
        if prefix.startswith(own) or own.startswith(prefix):
            raise ConfigError(f"issues.redmine.branch_prefix {prefix!r} は NDF の接頭辞 {own!r} と重なる")
    include = raw["include_subprojects"] if "include_subprojects" in raw else False
    if not isinstance(include, bool):
        raise ConfigError(f"issues.redmine.include_subprojects は true か false で書く: {include!r}")
    return RedmineConfig(url, url is not None, endpoint, project, statuses, prefix, include)


def written_filter(main: Path) -> tuple[Any, ...]:
    """管理先が Redmine なら、書かれた対象のチケットの抽出条件（`FILTER_KEY`。#7178）の 1 件。書かれていなければ空。形は確かめない。"""
    issues = _issues_section(_project_doc(main))
    raw = issues.get("redmine")
    written = issues.get("primary") == REDMINE and isinstance(raw, Mapping) and "filter" in raw
    return (raw["filter"],) if written else ()


def has_filter(main: Path) -> bool:
    """抽出条件が書かれているか。形の誤った条件も「書かれている」。"""
    return bool(written_filter(main))


def endpoint_of(url: str) -> str:
    """接続先の識別子（`url` の SHA-256 の先頭 16 文字）。"""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def _url_origin(url: str) -> Optional[str]:
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    port = parts.port
    default = 443 if parts.scheme.lower() == "https" else 80
    host = parts.hostname.lower()
    return f"{parts.scheme.lower()}://{host}" + (f":{port}" if port and port != default else "")


def _ticket_base(cfg: RedmineConfig) -> str:
    base = cfg.url or cfg.endpoint
    if base is None:
        raise RefError("接続先の URL が無い（issues.redmine.url か環境変数 REDMINE_SERVER）")
    return base


def parse_ref(text: str, cfg: RedmineConfig) -> int:
    """`#R123`・`redmine#123`・`R#123`・`<url>/issues/123`・`#123`・`123` をチケット番号にする。誤りは `RefError`。"""
    hint = "#R<番号> か <url>/issues/<番号> で書く"
    value = text.strip()
    simple = _NUMBER_FORM.fullmatch(value)
    if simple:
        return int(simple.group(1))
    base = _ticket_base(cfg)
    parts = urlsplit(value)
    path = re.sub(r"\.json$", "", parts.path.rstrip("/"))
    found = re.fullmatch(r"(.*)/issues/(\d+)", path)
    mine = urlsplit(base)
    try:
        same = _url_origin(value) is not None and _url_origin(value) == _url_origin(base)
    except ValueError:
        same = False
    if not (found and same and found.group(1) == mine.path.rstrip("/")):
        raise RefError(f"チケットを指す参照として読めない: {text!r}（{hint}）")
    return int(found.group(2))


def issue_number(text: str) -> int:
    """コマンドの引数の番号（`12`・`#12`・`#R12`・`redmine#12`・`R#12`）。ほかの形は `ValueError`（argparse の `type` に渡す）。"""
    found = _NUMBER_FORM.fullmatch(text.strip())
    if found is None:
        raise ValueError(f"Issue の番号として読めない: {text!r}")
    return int(found[1])


def mark_of(kind: Optional[str]) -> str:
    """管理先 `kind`（`kind_of` の値）の番号の前に置く記号（`#R` か `#`）。"""
    return _TICKET_MARKS[kind] if kind in _TICKET_MARKS else _ISSUE_MARK


def ticket_ref(number: int) -> str:
    """Redmine のチケットの参照（`#R<番号>`）。"""
    return f"{mark_of(REDMINE)}{int(number)}"


def is_ticket_ref(text: str) -> bool:
    """`text` がチケットの参照（`#R12`・`redmine#12`・`R#12`）か。`#12` だけの形は GitHub の番号なので偽。"""
    return re.fullmatch(rf"{TICKET_MARK_FORMS}[0-9]+", text) is not None


def shown_ref(main: Path | str, number: int) -> str:
    """メインディレクトリ `main` のリポジトリの Issue の番号を、人が読む文に書く形（Redmine なら `#R<番号>`、ほかは `#<番号>`）。
    GitHub の PR の番号には使わない（管理先によらず `#<番号>`）。"""
    return f"{mark_of(kind_of(Path(main)))}{int(number)}"


class TicketLink(NamedTuple):
    """人が読む文に書くチケットの名前（`#R<番号>`）と URL（接続先が分からなければ None）。"""

    name: str
    url: Optional[str]


def ticket_link(main: Path | str, number: int, env: Mapping[str, str]) -> Optional[TicketLink]:
    """`main` のリポジトリの管理先が Redmine なら、チケット `number` の名前と URL。ほかの管理先は None。"""
    if kind_of(Path(main)) != REDMINE:
        return None
    try:
        cfg = redmine_config(Path(main), env)
    except ConfigError:  # 設定が壊れていても、名前は出してリンクだけを省く
        return TicketLink(ticket_ref(number), None)
    base = cfg.url or cfg.endpoint
    return TicketLink(ticket_ref(number), None if base is None else f"{base}/issues/{int(number)}")


def number_rule(cwd: Path) -> str:
    """`cwd`（メインディレクトリか作業場所）のリポジトリで書く番号の決まりの 1 文。管理先が Redmine でなければ空（#7145）。"""
    if redmine_main(cwd) is None:
        return ""
    return (
        "番号の書き方: このリポジトリの Issue は Redmine のチケットである。人が読む文・コミット・PR の本文・Issue では、チケットは `#R番号`"
        "（例: `#R12`）、GitHub の PR は `#番号` と書き、チケットを `#番号` だけで書かない。"
    )


def writing_rule(cwd: Path) -> str:
    """`cwd` で動く AI へ渡す指示の末尾に足す、番号の書き方の決まり。管理先が Redmine でなければ空（#7145）。"""
    rule = number_rule(cwd)
    if not rule:
        return ""
    return (
        f"\n\n{rule}上の材料と指示に `#番号` とあっても、それがチケットなら `#R番号` に直して書く。"
        "回答の JSON の番号の欄と、`after: #番号` の行の形は変えない。\n"
    )


def ref_prefix(main: Path) -> str:
    """PR の本文などから拾う参照の種類。`redmine` のリポジトリなら `redmine`、ほかは空（`ref_forms` へ渡す）。"""
    return REDMINE if kind_of(main) == REDMINE else ""


def ref_forms(prefix: str) -> str:
    """`ref_prefix` の種類 `prefix` の、番号の前に付く記号として読む形（正規表現）。空なら GitHub の `#` だけ。"""
    return TICKET_MARK_FORMS if prefix == REDMINE else _ISSUE_MARK


def bare_refs(text: str, numbers: Collection[int]) -> tuple[str, ...]:
    """対象の番号を `#<番号>` だけの形か closing keywords の形で書いた箇所（`#R<番号>`・`redmine#<番号>` は返さない）。"""
    wanted = {int(n) for n in numbers}
    found: list[str] = []
    for line in text.splitlines():
        hits = [m.group(0) for m in CLOSING.finditer(line) if _bare_number(m.group(1)) in wanted]
        if not hits:
            hits = [m.group(0) for m in _BARE.finditer(line) if int(m.group(1)) in wanted]
        found.extend(hits)
    return tuple(found)


def _bare_number(target: str) -> Optional[int]:
    return int(target[1:]) if re.fullmatch(r"#\d+", target) else None


def prefix_fits(doc: Any, branch: str) -> Optional[bool]:
    """設定の本文 `doc` が `redmine` で、`branch` が `<branch_prefix><数字>-` で始まるか。`redmine` で接頭辞を読めなければ None。"""
    issues = _issues_section(doc)
    if issues.get("primary") != REDMINE:
        return False
    raw = issues.get("redmine")
    prefix = raw.get("branch_prefix") if isinstance(raw, Mapping) else None
    if not isinstance(prefix, str) or not _PREFIX_FORM.fullmatch(prefix):
        return None
    return re.match(re.escape(prefix) + r"\d+-", branch) is not None


def run_issue(branch: str, main: Path) -> Optional[int]:
    """`ndf run` の作業ブランチの名前の Issue の番号。`run/<番号>` と、`redmine` では `<branch_prefix><番号>-` で始まる名前（#7045）。ほかは None。

    後の形は `ndf worktree create --ticket` が作る作業の全体のブランチと同じで、名前だけでは見分けられない。"""
    found = re.fullmatch(r"run/(\d+)", branch)
    if found is None:
        doc = _project_doc(main)
        if prefix_fits(doc, branch) is not True:
            return None
        found = re.match(re.escape(_issues_section(doc)["redmine"]["branch_prefix"]) + r"(\d+)-", branch)
    return int(found[1]) if found else None


def is_work_branch(branch: str, main: Path) -> bool:
    """作業の全体のブランチか。`sprint/` は接頭辞だけで照らし、`redmine` では `<branch_prefix><数字>-` も。git を読まない。"""
    return branch.startswith("sprint/") or prefix_fits(_project_doc(main), branch) is True


def work_branch_name(cfg: RedmineConfig, number: int, summary: str) -> str:
    """`<branch_prefix><番号>-<要約>`。要約の形の誤りは `RefError`。"""
    if not SUMMARY_FORM.fullmatch(summary):
        raise RefError(f"要約は英小文字・数字を - でつないだ形で書く（{SUMMARY_FORM.pattern}）: {summary!r}")
    return f"{cfg.branch_prefix}{int(number)}-{summary}"


def endpoint_key(url: str) -> str:
    """接続先をそろえた文字列（スキーム・ホスト・ポート・ベースパス。末尾の `/` と既定のポートの違いを除く）。URL として読めなければ元の値。"""
    origin = _url_origin(url)
    return url.rstrip("/") if origin is None else origin + urlsplit(url).path.rstrip("/")


# --- Redmine のチケットの読み書きの型（#5418）。HTTP も状態ディレクトリも読まない。`core/issue_body.py` と `domains/` の両方が読む ---


class WriteError(Exception):
    """書き込みが反映済みにならずに停止した。`kind` は停止理由（`field`・`unknown`・`rejected`・`unconfirmed`・`mismatch`・`conflict`・
    `filter`（起票の内容が抽出条件に当たらない）・`invalid`・`lock`・`redmine`）、`number` は対象か起票した番号、`fields` は断った・反映されなかった項目の名前、`ident` は下書きの識別子、
    `errors` は 422 で Redmine が返した理由の文。
    """

    def __init__(
        self,
        kind: str,
        detail: str,
        *,
        number: Optional[int] = None,
        fields: tuple[str, ...] = (),
        ident: Optional[str] = None,
        errors: tuple[str, ...] = (),
    ) -> None:
        super().__init__(detail)
        self.kind = kind
        self.number = number
        self.fields = fields
        self.ident = ident
        self.errors = errors


class CopyUnavailable(Exception):
    """キーを持たないプロセスで、チケットのコピーが無い（キーを持つ会話で `ndf tickets show <番号>` を打つとコピーが置かれる）。"""


class Overwrite(NamedTuple):
    """NDF の今回の更新でない本文の変更の履歴（上書きの報告）。"""

    journal_id: int
    user_id: Optional[int]
    created_on: Optional[str]


@dataclass(frozen=True)
class WriteResult:
    """書き込みの結果。`sent` は Redmine へ送ったか（反映済みの記録・同じ値で送らなかったときは偽）、`skipped` は送らなかった理由、
    `overwritten` は上書きした履歴（`None` は「確かめられない」）、`closed` は書いた後の `is_closed`。
    """

    number: int
    sent: bool = True
    skipped: Optional[str] = None
    body: Optional[str] = None
    overwritten: Optional[tuple[Overwrite, ...]] = ()
    closed: Optional[bool] = None
    ident: Optional[str] = None


@dataclass(frozen=True)
class Note:
    """チケットの履歴 1 件。`text` は注記（空のこともある）、`details` は変えた項目。"""

    id: int
    user_id: Optional[int]
    created_on: Optional[str]
    text: str
    details: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class Ticket:
    """読んだチケット。`raw` は `adapters/redmine.to_ticket` の辞書（`is_closed` は決めた `bool`）、`read_at` は読んだ時刻（ISO 8601 の UTC）。"""

    raw: Mapping[str, Any]
    read_at: str
    notes: tuple[Note, ...] = field(default=(), compare=False)

    @classmethod
    def of(cls, raw: Mapping[str, Any], read_at: str) -> "Ticket":
        """`to_ticket` の辞書から作る。`is_closed` が決まっていなければ `ValueError`（`read.with_closed` を通す）。"""
        if not isinstance(raw.get("is_closed"), bool):
            raise ValueError(f"チケット {ticket_ref(raw['number'])} の is_closed が決まっていない（read.with_closed を通す）")
        notes = tuple(Note(j["id"], j["user_id"], j["created_on"], j["notes"], tuple(j["details"])) for j in raw["journals"])
        return cls(dict(raw), read_at, notes)

    def __getattr__(self, name: str) -> Any:
        # `to_ticket` の項目（number・subject・description・status_id・is_closed・closed_on・project_id・updated_on・last_journal_id…）をそのまま読む
        try:
            return self.__dict__["raw"][name]
        except KeyError:
            raise AttributeError(name) from None
