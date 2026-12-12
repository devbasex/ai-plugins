"""ステートマシンの型と純粋な判断。

ステートマシンの状態の SSOT は進行の事象（追記だけ）で、行の今の状態は事象を畳み込んで求める（`fold`）。
事象の種類ごとの書き手と遷移はコントラクト `contracts/workflow/progress.json` が持ち（I6 の SSOT）、
事象を追記する関数（`store.append_events`）は書く前に `check_event` を通す。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Optional

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from ndf import contracts, identity
from ndf.contracts import internal

TABLE = "workflow/progress.json"
SCHEMA = "workflow/progress.schema.json"
# 行の事象の from に書く「まだ無い行」のマーカー
NEW = "new"
# ステートマシンの識別子に入れるリポジトリの短いキーの長さ（sha256 の 16 進の桁数）
REPO_KEY_LENGTH = 12
# リポジトリごとの記録の階層と、その名前（リポジトリに 1 つ。#5300 の決定 5）
REPO_LEVEL, REPO_ISSUES = "repo", "issues"
# ステートマシンのワークフロー（耐久ワークフロー）が事象を書くときの書き手（progress.json の actors のキー）
WORKFLOW_ACTOR = "workflow"
# スプリントの文脈のスキーマ
CONTEXT = internal.CONTEXT
# 工程の定義の `metadata.ndf` の形
NDF_SCHEMA = "workflow/ndf.schema.json"
# 承認ゲートを MVV 判定で省ける進め方（文脈の pace の一部）・省いた回答の回答した者・判定の結果を持つ文脈のキー
MVV_PACES = contracts.schema_enum(CONTEXT, "/$defs/mvv_pace")
MVV_SERVICE, MVV_KEY = "service:mvv", "mvv_gate"
# 画面モックを確かめるステップ（工程「ドキュメントレビュー」。承認資料の「画面モック」の欄と承認の記録の流し直しが参照する）
MOCK_STEP = "design-mock"
# 画面モックを確かめるステップの出力のキー（`workflow/context.schema.json` の `$defs/screen_mock`。承認資料の「画面モック」の欄が読む）
SCREEN_MOCK_KEY = "screen_mock"
# 判定の入力に、省かない判定のときだけ足すキー（工程の定義の inputs ではない。`ndf records mvv gate` が読む）
NO_SKIP = "no_skip"
# 起きたリリースの追認の回答を示す payload のキー（事前の承認と取り違えない。#4520）
AFTER_RELEASE = "after_release"
# 承認ゲートの区分 → その手前の MVV 判定のステップの id（工程の定義 stages/design.json・deploy.json の `<区分>-mvv`。表は 1 か所）
MVV_GATE_STEPS = {gate: f"{gate}-mvv" for gate in contracts.schema_enum(CONTEXT, "/$defs/mvv_gate/properties/gate")}
# 承認ゲートが人の回答を待つと決まった工程の MVV 判定へ渡す引数（`ndf records mvv gate`。判定は打つが省かない。#4795）
ASK_HUMAN_FLAG = "--ask-human"
# ステートマシンの ID を受ける引数（`ndf records mvv gate`・`ndf records issues`・`ndf worktree remove`・`ndf loop close-plan`）
MACHINE_FLAG = "--machine"
# MVV 判定で省いてよい承認ゲートの区分。リリース承認ゲートは保留を読む PR の範囲が決まるまで省かない（#3959 の決定 3。#4105 が足す）
MVV_SKIP_GATES: tuple[str, ...] = ("design",)
# 承認ゲートの質問の id の長さ（sha256 の頭）
QUESTION_ID_LENGTH = 16


class ProgressTableError(contracts.ContractError):
    """ステートマシンの状態と事象の表（progress.json）が読めない・形が違う・語が食い違う。"""


class Refused(Exception):
    """不変条件・書き手・遷移で操作を断った。`current_id` は同じステートマシンが既にあるときの今の識別子。"""

    def __init__(self, reason: str, current_id: Optional[str] = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.current_id = current_id


# --- 状態と事象の表 ----------------------------------------------------------------------


@dataclass(frozen=True)
class EventRule:
    """事象の種類 1 つの決まり。`from_` は書ける今の行の状態（None ならどれでも）、`state` は事象の後の状態。"""

    level: str
    kind: str
    actors: frozenset[str]
    scope: str
    from_: Optional[tuple[str, ...]]
    state: Optional[str | tuple[str, ...]]
    # 書き手 → その書き手が開ける・閉じられるリクエストの種類（body の kind）。無い書き手は限らない
    request_kinds: Mapping[str, frozenset[str]] = field(default_factory=dict)
    # 中身の形（progress.json の payloads の名前）。None なら中身の形を確かめない
    payload: Optional[str] = None


def _state_names(raw: dict[str, Any]) -> set[str]:
    names = {s for states in raw["row_states"].values() for s in states}
    return names | {s for t in raw["table_states"].values() for s in t["states"]}


def _listed(value: Optional[str | list[str]]) -> list[str]:
    """表の 1 つの値か配列を配列にする。無ければ空。"""
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def _request_kinds(ev: dict[str, Any]) -> dict[str, frozenset[str]]:
    """事象の決まりの `request_kinds`（書き手 → 開ける・閉じられるリクエストの種類）。書いていなければ限らない。"""
    if "request_kinds" not in ev:
        return {}
    return {a: frozenset(k) for a, k in ev["request_kinds"].items()}


def _event_errors(raw: dict[str, Any], names: set[str]) -> list[str]:
    errs = []
    for ev in raw["events"]:
        where = f"{ev['level']}/{ev['kind']}"
        errs += [f"{where}: 知らない書き手 {a}" for a in ev["actors"] if a not in raw["actors"]]
        errs += [f"{where}: 知らない状態 {s}" for s in _listed(ev.get("from")) if s != NEW and s not in names]
        errs += [f"{where}: 知らない状態 {s}" for s in _listed(ev.get("state")) if s not in names]
        errs += [f"{where}: 種類を限る書き手 {a} が書き手に無い" for a in _request_kinds(ev) if a not in ev["actors"]]
        if "payload" in ev and ev["payload"] not in raw["payloads"]:
            errs.append(f"{where}: 知らない中身の形 {ev['payload']}")
    dup = contracts.duplicates(f"{ev['level']}/{ev['kind']}" for ev in raw["events"])
    return errs + [f"事象の種類が 2 つある: {d}" for d in dup]


def _consistency_errors(raw: dict[str, Any]) -> list[str]:
    """状態の語・書き手の語が表の中で食い違っていないか。"""
    names = _state_names(raw)
    errs = [f"表示の語が無い状態: {s}" for s in sorted(names - set(raw["labels"]))]
    errs += [f"終わりの状態の一覧に知らない状態: {s}" for s in raw["terminal"] if s not in names]
    errs += [
        f"{lv}: 初めの状態 {t['initial']} が状態の一覧に無い" for lv, t in raw["table_states"].items() if t["initial"] not in t["states"]
    ]
    kinds = {ev["kind"] for ev in raw["events"]}
    errs += [f"理由が要る事象の一覧に知らない種類: {k}" for k in raw["reason_required"] if k not in kinds]
    errs += [f"中身の形がスキーマとして誤り: {e.message}" for e in _payload_schema_errors(raw["payloads"])]
    return errs + _event_errors(raw, names)


def _payload_schema(payloads: Mapping[str, Any], name: str) -> dict[str, Any]:
    """中身の形 `name` を確かめるスキーマ（2020-12 の検証器で読む）。形どうしの参照を解けるよう、`payloads` を `$defs` に置く。"""
    return {**payloads[name], "$defs": dict(payloads)}


def _payload_schema_errors(payloads: Mapping[str, Any]) -> list[SchemaError]:
    """中身の形の全体（`$defs` に並べた 1 つのスキーマ）を 1 回だけ確かめる。形ごとに `$defs` を付けて確かめ直さない。"""
    try:
        Draft202012Validator.check_schema({"$defs": dict(payloads)})
    except SchemaError as exc:
        return [exc]
    return []


@contracts.cached_reader
def table() -> dict[str, Any]:
    """ステートマシンの状態と事象の表。形と語の食い違いを確かめてから返す（1 プロセスに 1 回だけ読む）。"""
    raw = contracts.load_as(TABLE, ProgressTableError)
    with contracts.raised_as(ProgressTableError):
        contracts.require_schema(raw, SCHEMA, ProgressTableError, "ステートマシンの状態と事象の表")
    errs = _consistency_errors(raw)
    if errs:
        raise ProgressTableError(f"ステートマシンの状態と事象の表が食い違う: {'; '.join(errs)}")
    return raw


@contracts.cached_reader
def _payload_validator(name: str) -> Draft202012Validator:
    """事象の中身の形 `name`（progress.json の `payloads`）の検証器。スキーマ自体は表を読むとき（`table`）に確かめてある。"""
    return Draft202012Validator(_payload_schema(table()["payloads"], name))


def payload_errors(rule: EventRule, payload: Any) -> list[str]:
    """事象の中身がコントラクトの形に合わない場所と理由（`<場所>: <理由>`）。形を持たない事象と、合う中身は空。"""
    if rule.payload is None:
        return []
    return contracts.validator_errors(_payload_validator(rule.payload), payload)


@contracts.cached_reader
def rules() -> dict[tuple[str, str], EventRule]:
    """（階層, 事象の種類）→ 決まり。"""
    out = {}
    for ev in table()["events"]:
        state = ev.get("state")
        out[(ev["level"], ev["kind"])] = EventRule(
            ev["level"],
            ev["kind"],
            frozenset(ev["actors"]),
            ev["scope"],
            tuple(ev["from"]) if "from" in ev else None,
            tuple(state) if isinstance(state, list) else state,
            _request_kinds(ev),
            ev.get("payload"),
        )
    return out


def label(state: Optional[str]) -> str:
    """状態の表示の語（未着手・実行中など）。状態が無ければ空。"""
    return table()["labels"][state] if state else ""


def gate_label(gate: str) -> str:
    """承認ゲートの種類の表示の語（設計 Pull Request のマージ・本番系へ届く操作）。"""
    return table()["gates"][gate]


def question_id(machine_id: str, rev: int, stage: str, step: str, anchor: int) -> str:
    """承認ゲートの質問の id。待ちに入った事象の番号（`anchor`）を含むため、変更要求で流し直した質問は別の id になる。"""
    text = f"{machine_id}\0{rev}\0{stage}\0{step}\0{anchor}"
    return hashlib.sha256(text.encode()).hexdigest()[:QUESTION_ID_LENGTH]


def mvv_skip(done: Mapping[str, Mapping[str, Any]], before: Optional[str], gate: Optional[str]) -> Optional[dict[str, Any]]:
    """承認ゲート `gate` を省くと決めた MVV 判定。無ければ None。

    読むのは承認ゲートの直前のステップ `before`（専用の判定 `ndf records mvv gate`）の済んだ結果（`done`）の出力 `MVV_KEY`
    だけである（#3745）。先のステップ（設計など）が出力に省けると書いても採らず、直前の判定が止めた承認ゲートは省かない。
    省いてよい区分（`MVV_SKIP_GATES`）の判定で、レビューの保留を確かめて 0 件だった（`hold_checked`）ものだけを採る。
    `holds` のキーが無い（更新前の NDF が書いた判定）・`null`（保留を読む前に止まった）・保留がある判定は採らない（#3959 の決定 3）。
    """
    report = done[before] if before is not None and before in done else None
    held = _outputs(report).get(MVV_KEY) if report is not None else None
    if not mvv_counted(held, gate):
        return None
    return held if isinstance(held, dict) and held.get("gate") == gate and held.get("skip") is True else None


def release_gate() -> str:
    """リリース承認ゲートの区分の語（コントラクト `workflow/progress.json` の gates の行。表に無ければ `StopIteration`）。
    import の時点で表を読まない（スキーマの定数を読み直すときに、ほかのコントラクトを開かない）。"""
    return next(g for g in table()["gates"] if g == "release")


def reading_skip(
    done: Mapping[str, Mapping[str, Any]], before: Optional[str], gate: Optional[str], waiting_gate: bool, in_lane: bool
) -> bool:
    """読み手役のステップを打たずに済ませるか（#4446 の決定 2）。

    直前の MVV 判定が同じゲートを省くと決めたとき（承認ゲートの待ちの記録 `waiting_gate` があれば人に問うので打つ）と、
    計画のレーンの行にあるスプリントのリリース承認ゲートの前（リリースはまとめたリリースに入り、オーガナイザーが問う直前に
    版上げの PR を読み手役に読ませる）で済ませる。設計承認ゲートの前はレーンでも打つ。
    """
    if not waiting_gate and mvv_skip(done, before, gate) is not None:
        return True
    return gate == release_gate() and in_lane


def hold_checked(held: Any) -> bool:
    """判定の出力 `held` がレビューの保留を確かめて 0 件だったか（`holds` が空のリスト）。"""
    return isinstance(held, dict) and isinstance(held.get("holds"), list) and not held["holds"]


def mvv_counted(held: Any, gate: Optional[str]) -> bool:
    """区分 `gate` の判定 `held` を、承認ゲートを省く判定として数えてよいか。

    省いてよい区分（`MVV_SKIP_GATES`）で、レビューの保留を確かめて 0 件だった（`hold_checked`）ときだけ真。
    `mvv_skip` と `mvv_answer_void` が同じ式で決める。
    """
    return gate in MVV_SKIP_GATES and hold_checked(held)


def mvv_answer_void(payload: Mapping[str, Any], gate: Optional[str]) -> bool:
    """回答の事象の payload が、回答として数えない MVV 判定の回答か（#3959 の決定 3）。

    回答した者が `MVV_SERVICE` で、区分 `gate`（呼び手がステップか問い合わせの区分で渡す。payload の `gate` は読まない）が省いてよい
    区分でないか、添えた判定の写しが保留を確かめた証拠を持たないなら真。更新前の NDF が書いた回答はここに当たる。
    """
    if payload.get("by") != MVV_SERVICE:
        return False
    return not mvv_counted(payload.get(MVV_KEY), gate)


def _outputs(report: Mapping[str, Any]) -> Mapping[str, Any]:
    """済んだステップの出力（形が違えば空）。"""
    got = report["outputs"] if "outputs" in report else None
    return got if isinstance(got, dict) else {}


# 見た対象（事象の `seen`）で、承認資料のハッシュを持つキー
MATERIAL_KEY = "material_sha256"


def mvv_answer(step: str, kind: str, answer: str, held: Optional[Mapping[str, Any]], gate_id: str) -> tuple[dict[str, Any], str]:
    """MVV 判定で承認ゲートを省いた回答の事象の payload と理由。回答した者は `MVV_SERVICE`、判定の結果（`mvv_skip`）を `MVV_KEY` に添える。

    人の回答と同じく質問の id（`gate_id`）・区分（`gate`）・見た対象（`seen`。判定した PR の head）を持つ。回答を読む前の検証
    （`gate.recheck`）が今の head と比べ、判定の後に進んでいれば待ちへ戻して人へ問う。承認済みのコミット（`ndf answer head`）もここから読む。
    """
    gate = held.get("gate") if held is not None else None
    head = held.get("head") if held is not None else None
    # 判定した PR の承認の対象（`mvv_gate.target`）を、人の回答と同じ形で見た対象に残す（デプロイのマージが読む。#4409）
    target = held.get("target") if held is not None and isinstance(held.get("target"), dict) else {}
    bound = {k: target[k] for k in ("repo", "pr", "base", "production") if k in target}
    payload = {
        "answer": answer,
        "step": step,
        "kind": kind,
        "notes": None,
        "by": MVV_SERVICE,
        "gate": gate,
        "gate_id": gate_id,
        # 形は gate.Target.as_dict（承認資料は作らないので sha256 は無い）
        "seen": {"head": head if isinstance(head, str) else None, MATERIAL_KEY: None, **bound},
        MVV_KEY: dict(held) if held is not None else None,
    }
    return payload, f"MVV 判定で承認ゲート {gate} を省いた"


# 閲覧範囲を限れない保存先へ書く判定の自由記述の置き換え（件数は保つ。#3959）
MVV_WITHHELD = "伏せた（全文は今回の判定のコメントで読む）"


# 根拠の項目として共有してよい形（Mission・Vision・Value <番号>・共通原則の C<番号>・レッドラインの P<番号>。頭に「スプリント 」を
# 付けた形も認める）。モデルが書いたほかの文字列は、閲覧範囲を限れない保存先と資料へ写さない（#3959）
_SHARED_BASIS = re.compile(r"(?:スプリント )?(?:Mission|Vision|Value [0-9]{1,3})|[CP][0-9]{1,3}")


def mvv_basis_shared(raw: Any) -> Any:
    """判定の根拠の項目 `raw` のうち、`_SHARED_BASIS` の形に合う文字列だけ。配列でなければそのまま返す。"""
    return [b for b in raw if isinstance(b, str) and _SHARED_BASIS.fullmatch(b)] if isinstance(raw, list) else raw


def mvv_stored_view(held: Any) -> Any:
    """判定の出力 `held` から自由記述（理由・レッドライン・保留・`why` の各要素）を `MVV_WITHHELD` に置き換えた写し。

    根拠の項目は MVV と共通原則の項目の形に合うものだけを残す（`mvv_basis_shared`）。件数・`skip`・判定の語・
    `holds` が空の配列か null か・`stopped_by`・`noted`・`note_url`・`pr`・`head` は残すので、`mvv_skip` と `hold_checked` の結果は変わらない。object でなければそのまま返す。"""
    if not isinstance(held, dict):
        return held

    def hidden(raw: Any) -> Any:
        return [MVV_WITHHELD for _ in raw] if isinstance(raw, list) else raw

    out = {**held, **{k: hidden(held[k]) for k in ("why", "holds") if k in held}}
    verdict = held.get("verdict")
    if isinstance(verdict, dict):
        out["verdict"] = {**verdict, **{k: hidden(verdict[k]) for k in ("reasons", "boundary") if k in verdict}}
        if "basis" in verdict:
            out["verdict"]["basis"] = mvv_basis_shared(verdict["basis"])
    return out


# --- 当たらない判定（`exempted`）の残す形（#5037。突き合わせは `gate.checks.judge_exemptions`） ---------------------

# 判定の応答と記録の行で、当たらない判定と、突き合わせた定義を読んだコミットを持つキー
EXEMPT_KEY, EXEMPT_COMMIT_KEY = "exempted", "exempted_commit"
# 判定の出力 `mvv_gate` で、判定に使った未公開環境の定義の状態・コミット・リポジトリを持つキー（定義のファイルの名前）
_DEFINITION_FILE = "environments.json"
MVV_DEFINITION_KEY = _DEFINITION_FILE.removesuffix(".json")
# 当たらない判定の番号の形（共通原則の C1〜C4。C5 以降と P は受けない）
EXEMPT_ITEM = re.compile(r"C[1-4]")
# 番号 → 組が合う操作（`item` と `operation` の組の唯一の定義）
EXEMPT_OPERATIONS = {"C1": ("secret_use",), "C2": ("authz_change",), "C3": ("data_change", "data_move"), "C4": ("delete",)}
# 対象との一致の確かめ方と、戻し方の値
EXEMPT_MATCHED_BY = ("config_file", "host", "resource_name")
EXEMPT_RESTORE = ("rerun", "regenerate", "refetch", "reissue")
# 残す形の 6 つの欄（この順）
EXEMPT_FIELDS = tuple("item environment target operation matched_by restore".split())
# 定義へのリンクの形（読んだコミットの定義のファイル。保存先の起点は表 locations の設定の行から引く）
_EXEMPT_DEFINITION = "https://github.com/{repo}/blob/{commit}/{root}/" + _DEFINITION_FILE


@dataclass(frozen=True)
class ExemptGroup:
    """1 つのコミットの定義で受理した、残す形の行。"""

    commit: str
    rows: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class ExemptView:
    """当たらない判定の一覧。行はそれぞれ、受理したときの定義を読んだコミットのまとまりに入る。"""

    groups: tuple[ExemptGroup, ...] = ()

    @classmethod
    def of(cls, rows: Iterable[tuple[str, Mapping[str, Any]]]) -> "ExemptView":
        """コミットと行の組を、最初に出た順にコミットごとへまとめる。"""
        grouped: dict[str, list[dict[str, Any]]] = {}
        for commit, row in rows:
            grouped.setdefault(commit, []).append(dict(row))
        return cls(tuple(ExemptGroup(commit, tuple(held)) for commit, held in grouped.items()))


def exempt_text(row: Mapping[str, Any]) -> str:
    """残す形の 1 件を文にする。合わないものは、番号（C1〜C4 の形のときだけ）と「定義に合わない」だけを書く。"""
    if row.get("matched") is not True:
        item = row.get("item")
        head = f"当たらない判定（{item}）" if isinstance(item, str) and EXEMPT_ITEM.fullmatch(item) else "当たらない判定"
        return f"{head}: 定義に合わない"
    item, environment, target, operation, matched_by, restore = (row[k] for k in EXEMPT_FIELDS)
    return f"当たらない判定: {item}・環境 {environment}・対象 {target}・`{operation}`・`{matched_by}`・`{restore}`"


def exempt_view(verdict: Any) -> ExemptView:
    """MVV 判定 `verdict` の当たらない判定（`exempted` と `exempted_commit`）の一覧。判定が無い・形が違えば空。"""
    held = verdict if isinstance(verdict, dict) else {}
    rows, commit = held.get(EXEMPT_KEY), held.get(EXEMPT_COMMIT_KEY)
    if not isinstance(rows, list):
        return ExemptView()
    return ExemptView.of([(commit if isinstance(commit, str) else "", row) for row in rows if isinstance(row, dict)])


def exempt_lines(view: ExemptView, repo: str) -> list[str]:
    """見出し「当たらない判定」の下に、コミットごとの定義へのリンクとその文を並べる。一覧が空なら空のリスト。"""
    if not view.groups:
        return []
    lines = ["### 当たらない判定"]
    for group in view.groups:
        link = _EXEMPT_DEFINITION.format(repo=repo, commit=group.commit, root=identity.FIXED_WORDS["ndf_settings_dir"])
        lines += ["", f"定義を読んだコミット: {link if group.commit else '無し（定義を読めない）'}", ""]
        lines += [f"- {exempt_text(row)}" for row in group.rows]
    return lines


def branch_prefix(kind: str) -> str:
    """ブランチの接頭辞（sprint・issue・design・release）。"""
    return table()["branch_prefixes"][kind]


# 設計ブランチの接頭辞の後: `issue-` を 1 つ外した先頭の、`-` で区切って続く数字だけの語の並び
DESIGN_HEAD = re.compile(r"(?:issue-)?([0-9]+(?:-[0-9]+)*)(?=-|$)")


def design_branch_issues(head: str) -> frozenset[int]:
    """設計ブランチの head（`design/issue-2489`・`design/4049-4050-x`）が持つ課題の番号。設計ブランチでなければ空集合（#4050 の決定 27）。

    接頭辞の後から `issue-` を 1 つ外し、先頭から `-` で区切って続く数字だけの語を集める（最初の数字でない語で止まる）。
    """
    prefix = branch_prefix("design")
    if not head.startswith(prefix):
        return frozenset()
    m = DESIGN_HEAD.match(head[len(prefix) :])
    return frozenset(int(n) for n in m.group(1).split("-")) if m else frozenset()


def is_terminal(state: Optional[str]) -> bool:
    return state in table()["terminal"]


# --- 事象と行 ----------------------------------------------------------------------------


@dataclass(frozen=True)
class EventDraft:
    """書く前の事象。`row_key` が無ければステートマシン全体の事象。`rev` はスプリントの定義の改訂。"""

    kind: str
    actor: str
    row_key: Optional[str] = None
    state: Optional[str] = None
    reason: Optional[str] = None
    payload: Optional[dict[str, Any]] = None
    dedupe_key: Optional[str] = None
    rev: Optional[int] = None


@dataclass(frozen=True)
class Event:
    """書いた事象。`seq` はステートマシンごとの番号、`at` は書いた時刻（UTC）。"""

    seq: int
    at: datetime
    draft: EventDraft

    def as_dict(self) -> dict[str, Any]:
        d = self.draft
        return {
            "seq": self.seq,
            "at": self.at.isoformat(),
            "rev": d.rev,
            "row_key": d.row_key,
            "kind": d.kind,
            "state": d.state,
            "actor": d.actor,
            "reason": d.reason,
            "payload": d.payload,
        }


@dataclass(frozen=True)
class RowState:
    """行の今の状態と、状態を最後に変えた事象。"""

    state: str
    seq: int
    at: Optional[datetime]
    reason: Optional[str] = None
    payload: Optional[dict[str, Any]] = None


def machine_id(level: str, repo: str, name: str) -> str:
    """ステートマシンの識別子 `<階層>:<リポジトリの短いキー>:<名前>`。同じ 3 つの値から常に同じ文字列（決定 15）。"""
    key = hashlib.sha256(repo.encode()).hexdigest()[:REPO_KEY_LENGTH]
    return f"{level}:{key}:{name}"


def repo_machine_id(repo: str) -> str:
    """リポジトリごとの記録（階層 `repo`）のステートマシンの識別子。リポジトリに 1 つで、工程も状態も持たない（#5300 の決定 5）。

    人に聞く一覧の拒否（`issues_refused`）と完全な削除の写し（`issues_purged`）を、スプリントをまたいで読めるように置く。"""
    return machine_id(REPO_LEVEL, repo, REPO_ISSUES)


def resulting_state(level: str, draft: EventDraft) -> Optional[str]:
    """事象の後の状態。決まりが 1 つの状態を持てばそれ、複数なら下書きの値、無ければ None。"""
    rule = rules()[(level, draft.kind)]
    return rule.state if isinstance(rule.state, str) else draft.state


def recorded(level: str, draft: EventDraft) -> EventDraft:
    """書く事象。状態は決まりで定まる値（`resulting_state`）にする。"""
    return replace(draft, state=resulting_state(level, draft))


def rows_for(level: str, events: Iterable[Event], draft: EventDraft) -> dict[str, RowState]:
    """下書きを確かめる行の今の状態。スプリントの行は下書きの定義の改訂の事象だけで畳む。"""
    return fold(events, draft.rev if level == "sprint" else None)


def fold(events: Iterable[Event], rev: Optional[int] = None) -> dict[str, RowState]:
    """事象から行の今の状態を畳み込む。`rev` を渡せばその改訂の事象だけを使う。状態の無い事象は状態を変えない。"""
    rows: dict[str, RowState] = {}
    for ev in events:
        d = ev.draft
        if d.row_key is None or (rev is not None and d.rev != rev) or d.state is None:
            continue
        rows[d.row_key] = RowState(d.state, ev.seq, ev.at, d.reason, d.payload)
    return rows


def table_state(level: str, events: Iterable[Event]) -> Optional[str]:
    """ステートマシン全体の状態。状態を持たない階層（レーン）は None。"""
    spec = table()["table_states"].get(level)
    if spec is None:
        return None
    state = spec["initial"]
    for ev in events:
        if ev.draft.row_key is None and ev.draft.state is not None:
            state = ev.draft.state
    return state


# --- 書き手と遷移の確かめ ----------------------------------------------------------------


def check_writer(level: str, kind: str, actor: str) -> EventRule:
    """事象の種類と書き手の組が表にあるかを確かめ、決まりを返す。無ければ `Refused`（I6）。"""
    rule = rules().get((level, kind))
    if rule is None:
        raise Refused(f"{level} のステートマシンに事象 {kind} は無い")
    if actor not in rule.actors:
        raise Refused(f"{level} のステートマシンの事象 {kind} を {actor} は書けない（書けるのは {', '.join(sorted(rule.actors))}）")
    return rule


def _check_fields(level: str, rule: EventRule, draft: EventDraft) -> None:
    if draft.kind in table()["reason_required"] and (draft.reason is None or not draft.reason.strip()):
        raise Refused(f"事象 {draft.kind} には理由が要る")
    if level == "sprint" and draft.rev is None:
        raise Refused(f"スプリントの事象 {draft.kind} に定義の改訂が無い")
    if rule.scope == "row" and draft.row_key is None:
        raise Refused(f"事象 {draft.kind} には行のキーが要る")
    if rule.scope == "table" and draft.row_key is not None:
        raise Refused(f"事象 {draft.kind} はステートマシン全体の事象で、行 {draft.row_key} には書けない")
    if isinstance(rule.state, tuple) and draft.state not in rule.state:
        raise Refused(f"事象 {draft.kind} の状態は {', '.join(rule.state)} のどれか（渡された値 {draft.state}）")
    errs = payload_errors(rule, draft.payload)
    if errs:
        raise Refused(f"事象 {draft.kind} の中身がコントラクトの形と違う: {'; '.join(errs)}")


def check_event(level: str, rows: Mapping[str, RowState], whole: Optional[str], draft: EventDraft) -> None:
    """1 件の事象が、今の行の状態とステートマシン全体の状態から許されるかを確かめる。許されなければ `Refused`。

    `whole` はステートマシン全体の今の状態（`table_state`）。完了か中止のステートマシンには何も書けない。
    """
    rule = check_writer(level, draft.kind, draft.actor)
    _check_fields(level, rule, draft)
    if whole is not None and is_terminal(whole):
        raise Refused(f"ステートマシンは{label(whole)}で、事象 {draft.kind} を書けない")
    if draft.row_key is None or rule.from_ is None:
        return
    current = rows[draft.row_key].state if draft.row_key in rows else NEW
    if current not in rule.from_:
        now = "まだ無い" if current == NEW else label(current)
        allowed = "・".join("まだ無い" if s == NEW else label(s) for s in rule.from_)
        raise Refused(f"行 {draft.row_key} は{now}で、事象 {draft.kind} を書けない（書けるのは {allowed} の行）")


def _body_kind(payload: Any) -> Any:
    """リクエストを開いた事象の payload の `body` の `kind`。形が違えば None。"""
    body = payload.get("body") if isinstance(payload, dict) else None
    return body.get("kind") if isinstance(body, dict) else None


def request_events(level: str) -> tuple[frozenset[str], frozenset[str]]:
    """階層 `level` の、種類を限る決まり（`request_kinds`）を持つリクエストの事象の種類と、そのうちリクエストを作る事象
    （`from` が `new` だけ）の種類。キャッシュしない。組む時間は追記 1 回あたり約 3 マイクロ秒で、その追記の SQLite の
    コミット（約 4 ミリ秒）の 0.1% に満たないため、SSOT の決まりの外に写しを持つ理由が無い。"""
    found = [r for r in rules().values() if r.level == level and r.request_kinds]
    return frozenset(r.kind for r in found), frozenset(r.kind for r in found if r.from_ == (NEW,))


def check_request_kind(level: str, events: Iterable[Event], draft: EventDraft) -> None:
    """種類を限られた書き手（`request_kinds`）が、限られた種類のリクエストだけを開き、開いているものだけを閉じるかを確かめる。

    リクエストを作る事象（`from` が `new` だけ）は下書きの `body` の `kind` を見る。閉じる事象は、対象を開いた事象の `kind` と、
    まだ閉じていないかを見る。外れれば `Refused`。
    """
    rule = rules()[(level, draft.kind)]
    allowed = rule.request_kinds.get(draft.actor)
    if allowed is None:
        return
    names = ", ".join(sorted(allowed))
    # 計画ではレーン名も行のキーに使うので、同じキーのリクエストの事象（種類を限る決まりを持つ開閉の事象）だけを見る
    requests, opening = request_events(level)
    same = [ev.draft for ev in events if ev.draft.row_key == draft.row_key and ev.draft.kind in requests]
    if draft.kind in opening:
        # リクエストの事象は行の状態を持たず `from: new` の確かめを通るので、同じキーの事象があれば既にあるとして断る
        kind = _body_kind(draft.payload)
        if same or kind not in allowed:
            raise Refused(f"{draft.actor} が開けるのは新しいキーの {names} のリクエストだけで、{draft.row_key}（{kind}）は開けない")
        return
    # 同じキーの事象の先頭がリクエストを開いた事象で、下書きと同じ種類（閉じる事象）があれば既に閉じている
    first = same[0] if same else None
    opened = first is not None and first.kind in opening and _body_kind(first.payload) in allowed
    if not opened or any(d.kind == draft.kind for d in same):
        raise Refused(f"{draft.actor} が閉じられるのは開いている {names} のリクエストだけで、{draft.row_key} は閉じられない")


def apply(level: str, rows: Mapping[str, RowState], draft: EventDraft, seq: int) -> dict[str, RowState]:
    """事象を書いた後の行の状態（続けて確かめる下書きのために、書く前に求める）。"""
    out = dict(rows)
    state = resulting_state(level, draft)
    if draft.row_key is not None and state is not None:
        out[draft.row_key] = RowState(state, seq, None, draft.reason, draft.payload)
    return out
