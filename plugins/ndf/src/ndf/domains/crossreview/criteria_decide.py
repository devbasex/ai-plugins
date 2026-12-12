"""指摘の基準と重要度（#3941。純粋な関数）。

- 基準の文は `contracts/data/review-criteria.json`、重要度の尺度と収束の妨げになるか（`blocking`）は
  `contracts/domains/severities.json` が持つ。相手役と修正担当への指示はここで組む
- 相手役は基準に当たる指摘だけを重要度つきで書き、critical・major には起きることの 1 文（`impact`）を添える。ジャーナルへ入れるときは
  1 文の無い critical・major を minor へ下げ、重要度の無い・知らない値の指摘は 1 文があれば major、無ければ minor にする
  （#4014。`effective_severity`）。分からない重要度（None）を
  収束の妨げになる側に倒すのは、ジャーナルへ入れる処理を通らない行（引き継いだ行・前のバージョンの行）を読むときである
- 重点（基準 3）は `.ndf/review.json` の `version: 1` の `focus` だけを読む。`version: 2`・`3` のプロファイルは
  読まず、形が違えば `ReviewDeclInvalid`（黙って無視しない）
- 同じ `version: 1` の `limits` は、ラウンドの数（`design_rounds`・`code_rounds`・`extension_rounds`。#5120）と、費用と時間の上限
  （`seconds`・`usd`。#2468）である。どれも省ける
- レビューの単位の指示（`NDF_UNIT_FILE`）があれば、単位の範囲と例外を相手役と修正担当の両方へ渡す（`unit_block`。#4369）
- 基準 5（プロジェクト MVV に反しないか）は、ベースブランチの MVV が承認済みのときだけ指示に載せる。MVV の本文と
  NDF の共通原則は、起動の始めに保存したスナップショットのパスで渡す（#4076）
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf import contracts
from ndf.contracts import facts, settings_renames, writing
from ndf.contracts.result import SEVERITIES
from ndf.domains.records.mvv_decide import State

if TYPE_CHECKING:
    from ndf.domains.records.mvv import Snapshot

TABLE = "data/review-criteria.json"
# 読む設定のバージョン
DECL_VERSION = 1
# 文書の基準を足す指示の相手
REVIEWER, FIXER = "reviewer", "fixer"
# 指摘の行の欄のうち、このモジュールと判定役の判断も読むもの。指摘に一度でも示された保護の種類と、判定役の確認の結果、
# その中の「確認で下げた」を表す欄（#4363。書くのは `journal`）
PROTECT, CHECK, LOWERED = "protect", "check", "lowered"
# 指摘の行の欄のうち、相手役が挙げた元の重要度（#4014）
RAISED_SEVERITY = "raised_severity"
# 修正担当の会話を保存するかのキー（#4013）
FIXER_SESSIONS = "fixer_sessions"
# 修正担当に読ませる copy-dup の直し方の README の設定のキーと、その中のキー（#5233）
COPY_DUP, COPY_DUP_KEYS = "copy_dup", ("code", "readme", "section")
# 設定の値に置けない文字（指示のコマンドの単一引用符を崩す `'` と、改行などの制御文字）
_UNQUOTABLE = re.compile(r"['\x00-\x1f\x7f]")
# 読ませるセクションの見出しの行（1〜6 個の `#` と半角空白の後に文字がある ATX 見出し）
_HEADING = re.compile(r"#{1,6} \s*\S")
# 項目の文の、読む先を入れる場所
_COPY_DUP_SLOT = re.compile(r"\{(commit|readme|section|code|extract)\}")


class ReviewDeclInvalid(ValueError):
    """`.ndf/review.json` の形が違うか、cross-review が読まないバージョンである。"""


class CopyDupDecl(NamedTuple):
    """`.ndf/review.json` の `copy_dup`（#5233）。`code` は対象のディレクトリ（`/` で終わり、リポジトリの根からの相対のパスが
    `code` で始まるファイルが対象）、`readme` はリポジトリの根から README への相対のパス、`section` は読ませるセクションの見出しの行。"""

    code: str
    readme: str
    section: str


class ReadmeOffer(NamedTuple):
    """修正担当に読ませる README の手順: 取得元を確かめたコミット・その設定・確かめた README の blob の ID（#5233・PR 5710 の r2-3）。"""

    commit: str
    decl: CopyDupDecl
    blob: str


# 設定の `limits` のラウンドの数のキー（設計 PR の通常ラウンド・実装 PR の通常ラウンド・予備延長枠の基本の大きさ。#5120）
ROUND_KEYS = ("design_rounds", "code_rounds", "extension_rounds")


class ProjectLimits(NamedTuple):
    """`.ndf/review.json` の `limits`（#2468・#5120）。ラウンドの数・秒・費用（ドル）で、書かれないものは None。"""

    design_rounds: Optional[int] = None
    code_rounds: Optional[int] = None
    extension_rounds: Optional[int] = None
    seconds: Optional[float] = None
    usd: Optional[float] = None


@contracts.cached_reader
def _table() -> dict[str, Any]:
    return dict(contracts.load_json(TABLE))


def severity_of(value: Any) -> Optional[str]:
    """尺度にある重要度ならそのまま、ほか（無い・知らない値）は None。"""
    return value if isinstance(value, str) and value in facts.ids(SEVERITIES) else None


def blocking(severity: Optional[str]) -> bool:
    """収束の妨げになる重要度か。分からない重要度（None）は妨げになる側に倒す。"""
    return severity is None or bool(facts.value(SEVERITIES, severity, "blocking"))


def at_least_blocking(severity: Optional[str]) -> str:
    """収束の妨げになる重さならそのまま、ほか（分からない重要度を含む）は妨げになる重さのうち最も軽いもの（major）。"""
    return severity if severity is not None and blocking(severity) else _lightest_blocking()


def _rank(severity: Optional[str]) -> int:
    """重さの順位。分からない重要度は収束の妨げになる重さのうち最も軽いものと同じに数える。"""
    return int(facts.value(SEVERITIES, severity if severity is not None else _lightest_blocking(), "rank"))


def _edge(blocking: bool, pick: Callable[..., Mapping[str, Any]]) -> str:
    """収束の妨げになるか（`blocking`）で分けた重さのうち、`pick`（min か max）で順位の端にあるもの。"""
    return str(pick(facts.rows(SEVERITIES, blocking=blocking), key=lambda r: int(r["rank"]))["id"])


def _lightest_blocking() -> str:
    """収束の妨げになる重さのうち最も軽いもの（major）。"""
    return _edge(True, min)


def heaviest() -> str:
    """尺度で最も重い重さ（critical。#4850 の決定 3 の延長ラウンドの判定が使う）。"""
    return _edge(True, max)


def heaviest_light() -> str:
    """収束の妨げにならない重さのうち最も重いもの（minor）。"""
    return _edge(False, max)


def _has_impact(impact: object) -> bool:
    """起きることの 1 文を持つか（空白を除いて空でない文字列。`raised_decide.nonblank_text` と同じ規則）。"""
    return isinstance(impact, str) and bool(impact.strip())


def effective_severity(severity: Optional[str], impact: object) -> str:
    """ジャーナルの行に書く重要度（#4014）。`severity` は `severity_of` を通した値。1 文の無い収束の妨げになる重さと
    重要度の無い指摘は、妨げにならない重さのうち最も重いもの（minor）へ下げ、1 文のある重要度の無い指摘は妨げになる
    重さのうち最も軽いもの（major）にする。妨げにならない重さは 1 文の有無によらずそのまま。"""
    if severity is not None and not blocking(severity):
        return severity
    if not _has_impact(impact):
        return heaviest_light()
    return severity if severity is not None else _lightest_blocking()


def is_lowered(row: Mapping[str, Any]) -> bool:
    """判定役の確認で下げた指摘か（#4363）。"""
    check = row.get(CHECK)
    return isinstance(check, Mapping) and bool(check.get(LOWERED))


def downgraded(row: Mapping[str, Any]) -> bool:
    """ジャーナルへ入れるときに minor へ下げた行か（#4014）。`raised_severity` の無い行（引き継いだ行・前のバージョンの行）と、
    判定役の確認で下げた行（#4363）は偽。"""
    if "raised_severity" not in row or is_lowered(row):
        return False
    return blocking(severity_of(row["raised_severity"])) and row.get("severity") == heaviest_light()


def heavier(known: Optional[str], raised: Optional[str]) -> Optional[str]:
    """同じ指摘が出し直されたときに残す重要度（重い方。同じ重さなら前の値）。"""
    return raised if _rank(raised) > _rank(known) else known


def heavier_raised(known: Optional[str], raised: Optional[str]) -> Optional[str]:
    """同じ指摘が出し直されたときに残す元の重要度（`raised_severity`）。収束の判定の `heavier` と違い、尺度にある値を
    無い値（None）より優先し、両方あれば重い方（同じ重さなら前の値）を残す。ジャーナルへ入れる順によらず同じ値になる（#4014）。"""
    if known is None or raised is None:
        return raised if known is None else known
    return heavier(known, raised)


def protect_kinds() -> tuple[str, ...]:
    """保護の種類（秘密・認証認可・利用者のデータ・戻せない操作・人の安全。#4363）。"""
    return tuple(_table()["kinds"]["protect"])


def filed_kinds() -> tuple[str, ...]:
    """直さずに残すときに起票する指摘の種類（#3780）。"""
    return tuple(_table()["kinds"]["filed"])


def track_kinds() -> tuple[str, ...]:
    """判定役が回答の `tracks` に書く指摘の種類の全部（保護の種類と、利用者に届いた不具合・承認資料の正しさ。#4363）。"""
    return (*protect_kinds(), *_table()["kinds"]["other"])


def verify_text() -> Mapping[str, Any]:
    """判定役への指示の文（#4363）。"""
    return _table()["verify"]


def protect_of(value: object) -> tuple[str, ...]:
    """値が並びなら、保護の種類だけを表の順で重ねずに返す。並びでなければ空（#4363）。"""
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(kind for kind in protect_kinds() if kind in value)


def focus_of(raw: Any, where: str) -> tuple[str, ...]:
    """`.ndf/review.json` の中身から重点の並び。`version: 1` だけを読み、ほかのバージョンと形の違いは `ReviewDeclInvalid`。"""
    version = raw.get("version") if isinstance(raw, Mapping) else None
    if isinstance(version, bool) or version != DECL_VERSION:
        raise ReviewDeclInvalid(
            f"{where} の version が {version!r}。cross-review は version 1 の focus だけを読む"
            "（profile・profiles のプロファイルは読まない。version 1 の focus に書き直す）"
        )
    focus = raw.get("focus")
    if not isinstance(focus, list) or not all(isinstance(x, str) and x.strip() for x in focus):
        raise ReviewDeclInvalid(f'{where} の focus の形が違う（{{"version": 1, "focus": ["<重点>", ...]}} を書く）')
    return tuple(x.strip() for x in focus)


THREAT_SCOPE = "threat_scope"


def threat_scope_of(raw: Mapping[str, Any], where: str) -> str:
    """`.ndf/review.json` の中身（`focus_of` が version を確かめた後）から、プロジェクトがレビューで防ぐと決めた脅威の範囲（#5304 の決定 4）。
    キーが無ければ空文字。文字列なら前後の空白を除いた値。文字列でなければ `ReviewDeclInvalid`。
    例外の文は結果 JSON に出るので、書かれた値は載せない（誤って貼られた認証情報を出さない）。"""
    if THREAT_SCOPE not in raw:
        return ""
    value = raw[THREAT_SCOPE]
    if not isinstance(value, str):
        raise ReviewDeclInvalid(f"{where} の {THREAT_SCOPE} の形が違う。文字列を書く")
    return value.strip()


def fixer_sessions_of(raw: Mapping[str, Any], where: str) -> bool:
    """`.ndf/review.json` の中身（`focus_of` が version を確かめた後）から、修正担当の会話を保存するか（#4013）。
    キーが無ければ偽。真偽値でなければ `ReviewDeclInvalid`（どちらの側にも黙って倒さない）。"""
    if FIXER_SESSIONS not in raw:
        return False
    value = raw[FIXER_SESSIONS]
    if not isinstance(value, bool):
        raise ReviewDeclInvalid(f"{where} の {FIXER_SESSIONS} が {value!r}。true か false を書く")
    return value


def copy_dup_of(raw: Mapping[str, Any], where: str) -> Optional[CopyDupDecl]:
    """`.ndf/review.json` の中身から copy-dup の直し方の README の設定（#5233）。キーが無ければ None。形が違えば
    `ReviewDeclInvalid`（どちらの側にも黙って倒さない。例外の文に書かれた値は載せない）。"""
    if COPY_DUP not in raw:
        return None
    value = raw[COPY_DUP]
    wrong = ReviewDeclInvalid(
        f'{where} の {COPY_DUP} の形が違う（{{"code": "<対象のディレクトリ。/ で終わる>", "readme": "<README のパス>", '
        '"section": "<## で始まる見出しの行>"} を書く。パスはリポジトリの根からの正規化した相対のパスで、\' と改行を含めない）'
    )
    if not isinstance(value, Mapping) or set(value) != set(COPY_DUP_KEYS):
        raise wrong
    texts = [value[key] for key in COPY_DUP_KEYS]
    if not all(isinstance(t, str) and t and not _UNQUOTABLE.search(t) for t in texts):
        raise wrong
    code, readme, section = texts
    if not code.endswith("/") or not _git_relative(code[:-1]) or not _git_relative(readme) or not _HEADING.match(section):
        raise wrong
    return CopyDupDecl(code, readme, section)


def _git_relative(path: str) -> bool:
    """`git show <コミット>:<パス>` と前方一致に使える、正規化した相対のパスか（`/` で始まらず、`:` と空・`.`・`..` の要素が無い）。"""
    return not path.startswith("/") and ":" not in path and all(part not in ("", ".", "..") for part in path.split("/"))


def _positive_finite(got: object) -> bool:
    """`seconds`・`usd` の範囲。スキーマの exclusiveMinimum 0 と maximum（倍精度の最大値）と同じ。"""
    return isinstance(got, (int, float)) and not isinstance(got, bool) and 0 < got <= sys.float_info.max


def _rounds_ok(got: object) -> bool:
    """ラウンドの数のキーの範囲。スキーマの integer・minimum 1 と同じく、整数は大きさを問わず受け、`4.0` のような小数表記は
    有限の整数値だけを受ける（倍精度の上限は秒と費用だけに当てる）。"""
    if isinstance(got, bool):
        return False
    if isinstance(got, float):
        return got.is_integer() and got >= 1
    return isinstance(got, int) and got >= 1


def _setting_name(pointer: str) -> str:
    """JSON Pointer（`/limits/rounds`）を設定の中の呼び名（`limits.rounds`）にする。"""
    return ".".join(settings_renames.tokens(pointer))


def _legacy_rounds_detail(raw: Mapping[str, Any], where: str) -> Optional[str]:
    """旧版のキー（改名表の `review` の行で消すもの。`limits.rounds`）が残るときの停止の文。無ければ `None`。
    キーの名前は改名表の行から取る。書かれた値は載せない。移行の手順は `settings_renames.migrate_steps` の共通の文で案内する。"""
    found = settings_renames.legacy_keys("review", raw)
    if not found:
        return None
    keys = "・".join(_setting_name(k.old) for k in found)
    return (
        f"{where} に旧いキー {keys} がある。ラウンドの数は {'・'.join(ROUND_KEYS)} の 3 つに置き換えて廃止した。"
        f"{settings_renames.migrate_steps(None)}"
    )


def project_limits_of(raw: Mapping[str, Any], where: str) -> ProjectLimits:
    """`.ndf/review.json` の中身（`focus_of` が version を確かめた後）から、書かれた上限（#2468・#5120）。`limits` と各キーは省ける。
    ラウンドの数の 3 つのキー（`ROUND_KEYS`）は 1 以上の整数値（JSON Schema の integer と同じく `4.0` も受け、`int` にして返す）、
    `seconds`・`usd` は正の有限の数だけを受ける。旧版のキー `limits.rounds` は廃止の理由と移行の手順を示して止め、ほかの知らないキー
    と形の違いも `ReviewDeclInvalid`。例外の文は結果 JSON に出るので、書かれた値と知らないキーの名前は載せない（誤って貼られた
    認証情報を出さない）。"""
    if "limits" not in raw:
        return ProjectLimits()
    value = raw["limits"]
    if not isinstance(value, Mapping):
        raise ReviewDeclInvalid(_unknown_keys(where))
    legacy = _legacy_rounds_detail(raw, where)
    if legacy is not None:
        raise ReviewDeclInvalid(legacy)
    if not set(value) <= set(ProjectLimits._fields):
        raise ReviewDeclInvalid(_unknown_keys(where))
    for key, got in value.items():
        if key in ROUND_KEYS and not _rounds_ok(got):
            raise ReviewDeclInvalid(f"{where} の limits.{key} の形か範囲が違う。1 以上の整数を書く")
        if key not in ROUND_KEYS and not _positive_finite(got):
            raise ReviewDeclInvalid(f"{where} の limits.{key} の形か範囲が違う。正の数を書く")
    return ProjectLimits(**{key: int(got) if key in ROUND_KEYS else got for key, got in value.items()})


def _unknown_keys(where: str) -> str:
    keys = "・".join(ProjectLimits._fields)
    return f"{where} の limits の形が違う。{keys} だけを持つオブジェクトを書く"


def approved(mvv: Optional[Snapshot]) -> Optional[Snapshot]:
    """承認済みの MVV ならそのまま返す。MVV が無いか承認済みでなければ None。"""
    return mvv if mvv is not None and mvv.state == State.APPROVED else None


def mvv_item(value: object, items: Sequence[str]) -> Optional[str]:
    """相手役が指摘の `mvv` に書いた MVV の項目（例: `Value 5`）。前後の空白を除き、`items` に無ければ None。"""
    item = value.strip() if isinstance(value, str) else None
    return item if item in items else None


def _mvv_lines(who: str, mvv: Optional[Snapshot]) -> list[str]:
    """MVV の指摘の書き方・扱い方の文（`who` は `reviewer` か `fixer`）。承認済みの MVV が無ければ空。"""
    t = _table()
    return [t["mvv"][who].format(number=t["mvv_number"])] if approved(mvv) else []


def mvv_shape(mvv: Optional[Snapshot]) -> str:
    """相手役が出す指摘の JSON に足すキー `mvv` の説明。承認済みの MVV が無ければ空文字列。"""
    t = _table()
    return str(t["mvv"]["shape"].format(number=t["mvv_number"])) if approved(mvv) else ""


def criteria_lines(focus: Sequence[str], mvv: Optional[Snapshot] = None) -> list[str]:
    """基準の行（番号の順）。重点があるときだけ基準 3 を、承認済みの MVV があるときだけ基準 5 を足す。"""
    t = _table()
    items = dict(t["criteria"])
    if focus:
        items[t["focus_criterion"]] = f"{t['focus_label']}: {' / '.join(focus)}"
    if (held := approved(mvv)) is not None:
        items[t["mvv_number"]] = t["mvv_criterion"].format(version=held.version, path=held.path, principles=held.principles_path)
    return [f"{n}. {items[n]}" for n in sorted(items, key=int)]


def reviewer_block(focus: Sequence[str], mvv: Optional[Snapshot] = None) -> list[str]:
    """相手役への「指摘の基準」のセクション。"""
    t = _table()
    names = "・".join(facts.ids(SEVERITIES))
    impact = t["impact"]["reviewer"].format(
        blocking="・".join(facts.ids(SEVERITIES, blocking=True)),
        light_first=heaviest_light(),
        light="・".join(facts.ids(SEVERITIES, blocking=False)),
    )
    return [
        "## 指摘の基準",
        "次のどれかに当たるものだけを指摘として書く。見つけたものはこのラウンドですべて書き、次のラウンドへ残さない。",
        *criteria_lines(focus, mvv),
        f"書かないもの: {'・'.join(t['not_written'])}",
        f"対応のアクションの無いもの（{'・'.join(t['no_action'])}）は指摘にしない。",
        t["protect"]["reviewer"].format(kinds="・".join(protect_kinds())),
        f"重要度 severity は {names} から選ぶ。{impact}",
        *_mvv_lines("reviewer", mvv),
    ]


def fixer_impact(row: Mapping[str, Any]) -> str:
    """修正担当へ渡す指摘の行の末尾に添える起きることの 1 文（行が `impact` を持たなければ空。#4014）。"""
    impact = row.get("impact")
    return f"— {_table()['impact']['fixer_label']}: {impact.strip()}" if _has_impact(impact) else ""


def citation_text(error: Mapping[str, Any], version: int) -> str:
    """根拠の記述の誤り `error`（`mvv_decide.citation_errors` の 1 件）の指摘の文。`version` は承認済みのバージョン。行がずれても
    同じ文になるよう、行の番号を入れない。"""
    t = _table()["mvv"]
    reason = t["citation_reasons"][error["kind"]].format(version=version)
    return str(t["citation"].format(path=error["path"], cited=error["cited"], version=version, reason=reason))


def fixer_tests_by_run() -> str:
    """修正担当への指示にいつも足す、テストは `run` が実行するので自分では打たない旨の文（`test.ci.only` によらない。#4850 の決定 5）。"""
    return str(_table()["fixer_tests_by_run"])


def fixer_scope(design_pr: bool, with_design: bool = False) -> str:
    """修正担当へ渡す、直してよい範囲と直してはいけない範囲の文。設計の PR は設計書と要求仕様書を直してよい文（#5304 の決定 5）。
    `with_design` は承認済みの設計の文書を渡せた実装の PR のとき真で、偽なら設計でなく PR の範囲で決める。"""
    return str(_table()["fixer_scope"]["design" if design_pr else "with_design" if with_design else "pr_only"])


def reviewer_scope(with_design: bool) -> str:
    """相手役へ渡す、範囲の外の指摘を critical・major にしない文。`with_design` は承認済みの設計の文書を渡せた実装の PR のとき真で、
    設計の外も範囲の基準に入れる。退行の文と、範囲によらず重要度を下げない 2 つの例外が続く（#5304 の決定 5）。"""
    t = _table()["reviewer_scope"]
    return "\n".join([t["with_design" if with_design else "pr_only"], t["regression"], t["protect"], t["redline"]])


def design_gap_howto() -> str:
    """設計の不足の返し方と、例外を人に問う区分で返す書き方（#5304 の決定 6）。"""
    return str(_table()["design_gap_howto"])


def fixer_self_review() -> str:
    """最後のラウンドで critical と同じに扱う項目が無いときに、修正担当へ `self_review` を求める文（責了。#4850 の決定 3）。"""
    return str(_table()["fixer_self_review"])


def _fence(output: str) -> str:
    """出力を入れるコードのブロックの囲い（出力の中のどの ` の並びより長く、3 つ以上）。"""
    return "`" * max(3, 1 + max((len(m) for m in re.findall(r"`+", output)), default=0))


def _failure_lines(key: str, failures: Sequence[tuple[str, str]]) -> list[str]:
    """`run` が実行して落ちたコマンドの行（無ければ空）。`key` は前置きと行の形を持つ表のキー。"""
    if not failures:
        return []
    t = _table()[key]
    lines = [str(t["lead"])]
    for command, output in failures:
        fence = _fence(output)
        lines += [str(t["command"]).format(command=command), f"{fence}text", output, fence]
    return lines


def _ci_failure_lines(ci: Sequence[str], ci_tests: Sequence[str]) -> list[str]:
    """ラウンドを始める時点で分かっていた CI の失敗の行（無ければ空）。"""
    if not ci and not ci_tests:
        return []
    c = _table()["fixer_ci_failed"]
    lines = [str(c["lead"])]
    lines += [str(c["check"]).format(name=name) for name in ci]
    lines += [str(c["test"]).format(test=test) for test in ci_tests]
    return lines


def fixer_failure_lines(
    tests: Sequence[tuple[str, str]], ci: Sequence[str] = (), ci_tests: Sequence[str] = (), lint: Sequence[tuple[str, str]] = ()
) -> list[str]:
    """`run` が実行して落ちたテストと静的解析（どちらもコマンドと出力の末尾の組）と、ラウンドを始める時点で分かっていた CI の失敗（失敗したチェックの
    名前とテストの id）を修正担当への指示の行にする（無ければ空。#4850 の決定 6・7）。
    出力はテストのプロセスが書いたデータなので、コードのブロックに入れて指示と分ける（囲いは出力の中のどの ` の並びより長くする）。"""
    return [*_failure_lines("fixer_test_failed", tests), *_failure_lines("fixer_lint_failed", lint), *_ci_failure_lines(ci, ci_tests)]


def fixer_requirements_copy() -> str:
    """要求仕様のコピーを変える PR で、修正担当への指示に足すコピーへの指摘の扱い（#4543 の決定 7）。"""
    return str(_table()["document"]["requirements_copy"])


def copy_dup_extract() -> str:
    """README から読ませるセクションを抜き出す awk のプログラム（見出しの行は環境変数 `H` で渡す）。修正担当に打たせるコマンドと、
    続ける会話の手順が同じかの判定が、同じ規則で抜き出すために、ここからだけ得る（PR 5710 の r3-3）。"""
    return str(_table()["document"][COPY_DUP]["extract"])


def copy_dup_extract_each() -> str:
    """`copy_dup_extract` の前に、区切りの行（環境変数 `S`）で状態を戻す規則を足したプログラム。複数の本文を 1 回の awk で抜き出す。"""
    return str(_table()["document"][COPY_DUP]["restart"]) + copy_dup_extract()


def fixer_copy_dup(commit: str, decl: CopyDupDecl) -> str:
    """設定したプロジェクトで修正担当への指示に足す、copy-dup の関数の指摘を直すときに `commit` の README のセクションを読ませる項目（#5233）。"""
    values = {"commit": commit, "extract": copy_dup_extract(), **decl._asdict()}
    return _COPY_DUP_SLOT.sub(lambda m: values[m.group(1)], str(_table()["document"][COPY_DUP]["fixer"]))


def fixer_block(focus: Sequence[str], mvv: Optional[Snapshot] = None, design_gap: bool = False) -> list[str]:
    """修正担当への「指摘の基準」のセクション。見送りの区分 `design_gap` の説明は、その区分を選べるとき（`design_gap`。
    `fix_brief.offers_design_gap`）だけ入れる（#5304 の決定 6）。"""
    t = _table()
    return [
        "## 指摘の基準",
        "指摘ごとに次の基準のどれかに当たるかを確かめ直す。当たれば直す（fixed）。当たらなければ対象のファイルを変えず、"
        "どの基準にも当たらない理由を添えて見送る（deferred）。",
        *criteria_lines(focus, mvv),
        f"当たらないもの: {'・'.join(t['not_written'])}",
        t["out_of_scope"] + t["defer"] + (t["defer_design_gap"] if design_gap else ""),
        *_mvv_lines("fixer", mvv),
    ]


class Previous(NamedTuple):
    """今回の相手役の全員が読んだ前のラウンド。`head` はその head、`diff` は `head` から今の head までの差分のファイル。"""

    head: str
    diff: Path


def unit_block(role: str, unit: str) -> list[str]:
    """レビューの単位の指示のファイルの中身 `unit` と、役 `role`（`REVIEWER`・`FIXER`）の扱いの文（#4369 の決定 8）。
    `unit` が空なら空。"""
    if not unit:
        return []
    text = _table()["unit"]
    return [text["heading"], unit.rstrip(), text[role]]


def document_line(documents: bool, rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """判定役の指示の「指摘の基準」に足す行（#4363）。文書を含む PR（`documents`）で、渡す指摘 `rows` に文書の指摘がありうる
    ときは、文書の基準の 1 行と、文書の種類ごとの読み手のセクションと、補足の扱いの段落（`writing.supplement_rules`）と、その行が指す 4 つの型と 2 つの区分のセクション。ほかは空で、
    基準を読めなければ `writing.CriteriaBroken`。4 つの型は想定した読み手で判定するので、読み手の表も渡す。

    文書の指摘がありうるのは、`path` が Markdown の指摘と、`path` の無い指摘（場所が分からないので含める）である。
    本文は指示に埋め込む。ファイルを読ませると、文書の指摘を確かめるたびに Tool の呼び出しと入力の token が増える。"""
    if not documents or all(_in_code(row.get("path")) for row in rows):
        return []
    return [
        _document_item(),
        _table()["document"]["excerpt"],
        writing.readers_section(),
        writing.supplement_rules(),
        writing.types_section(),
    ]


def _in_code(path: object) -> bool:
    """指摘の `path` が、Markdown でないファイルを指すか（`path` が無ければ偽）。"""
    return isinstance(path, str) and bool(path) and not path.endswith(".md")


def _document_item() -> str:
    """文書の基準（基準 6）の 1 行。"""
    doc = _table()["document"]
    return f"{doc['number']}. {doc['text']}"


def document_block(role: str, documents: bool, previous: Optional[Previous] = None) -> list[str]:
    """文書を含む PR（`documents`）の指示に足す「文書の指摘の基準」のセクション（#4285 の決定 4〜6）。含まなければ空。

    `role` は `REVIEWER`（相手役）か `FIXER`（修正担当）。`previous` は今回の相手役の全員が読んだ
    前のラウンドで、比較元に使える前のラウンドが無ければ None。基準の本文を読めなければ `writing.CriteriaBroken`。"""
    if not documents:
        return []
    doc = _table()["document"]
    lines = ["## 文書の指摘の基準", "この PR は文書を変えているので、次の基準を足す。", _document_item()]
    if role == REVIEWER:
        lines += doc["fields"]
        if previous is not None:
            lines.append(doc["since"].format(since=previous.head, diff=previous.diff))
    else:
        lines.append(doc["fixer"])
    return [*lines, writing.criteria().rstrip()]
