"""worker が書いた結果ファイルから `ndf worker run` の結果を組むところ（`core/worker.py` の部品）。

- 結果ファイルの status をコピーする（ok・gate・stopped。#1682）。gate は承認ゲートの結果、stopped と欠け（gaps）の付いた ok は
  欠けを付けた incomplete にする
- `--require-output` の名前（作業の定義の outputs。#3908）は、結果ファイルの `outputs` にあり、値が結果 JSON の
  `outputs` の形（`contracts/schemas/result.schema.json` の `$defs/outputs`）に合うかを確かめる。無いか形が違えば
  欠け（`kind` が `output`）にし、そろえば ok の結果の `outputs` に載せる（プランのステップが標準出力から読み、後の工程へ渡す）
- 前の試行の結果ファイルは、最初の子の起動の直前に消す（`FreshResult`。#1959）。起動の前の確かめ（スロット・アカウントの
  確かめ直し・CLI の下限・承認の照らし直し）のどれかで止まると、子は起動しない。先に消すと一度も動かないまま前の結果を
  失うので、最後に打たれる照らし直し（`claude_precheck.precheck_claude`）が通った最初の 1 回で消す
- `product_version` のバージョン番号の形は、結果 JSON の定義でなく `--require-version-number` を受けたときだけ確かめる
  （バージョン番号を持たないリポジトリでは出したものを指す値を返す。#4513）
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli, contracts
from ndf.adapters import claude, git_remote
from ndf.contracts import internal, result, worker_paths
from ndf.contracts.causes import HELD_COMMITS
from ndf.contracts.worker_kinds import PRODUCT_VERSION
from ndf.contracts.exit_codes import GATE, OK, STOPPED
from ndf.core import change_request

log = logging.getLogger(__name__)

# 結果 JSON の tool（このモジュールは `ndf worker run` の部品なので、サブコマンド `worker` の名前を使う）
TOOL = cli.tool_of("ndf.core.worker")
# 工程どうしで渡す値の形（結果 JSON の outputs）
OUTPUTS_SCHEMA = result.SCHEMA + "#/$defs/outputs"
# バージョン番号の形（バージョン番号を持つリポジトリの product_version。#4513）
VERSION_NUMBER_SCHEMA = result.SCHEMA + "#/$defs/version_number"


def _gap_of(raw: object) -> dict[str, str]:
    """gaps の要素 1 つ。形の違う要素（kind・name・reason が空でない文字列でない）も捨てず、中身を理由にコピーした欠けにする。"""
    keys = ("kind", "name", "reason")
    if isinstance(raw, dict) and all(isinstance(raw.get(k), str) and raw[k] for k in keys):
        return {k: raw[k] for k in keys}
    shown = json.dumps(raw, ensure_ascii=False, default=str)
    return {"kind": "work", "name": "gap", "reason": f"形の違う gap（kind・name・reason を空でない文字列で書く）: {shown}"}


def gaps_of(report: Mapping[str, Any]) -> list[dict[str, str]]:
    """結果ファイルの gaps。形の違う gaps を黙って捨てると、作業を残した ok が完了に化けるので、欠けとして残す。"""
    raw = report.get("gaps")
    if raw is None or raw == []:
        return []
    return [_gap_of(g) for g in (raw if isinstance(raw, list) else [raw])]


def _output_gap(report: Mapping[str, Any], name: str, version_number: bool = False) -> Optional[dict[str, str]]:
    """必須の名前 `name` の欠け。結果ファイルの `outputs` に無いか、値が形に合わなければ欠け、合えば None。

    形は結果 JSON の `$defs/outputs` に加えて、工程の文脈の形（`contracts.internal.CONTEXT`。後の工程が読む形）でも確かめる。
    `change_request` は有無だけを見る。スキーマの誤りの文は秘匿の前の値を含むので、形は `guard_change_request` が値を出さずに確かめる。
    `version_number` が真なら `product_version` を `$defs/version_number`（バージョン番号の形）でも確かめる（#4513）。
    """
    have = result.outputs_of(report)
    if name not in have:
        return {"kind": "output", "name": name, "reason": "作業の結果ファイルの outputs に無い"}
    if name == change_request.OUTPUT_KEY:
        return None
    errs = contracts.schema_errors({name: have[name]}, OUTPUTS_SCHEMA) or contracts.schema_errors({name: have[name]}, internal.CONTEXT)
    if not errs and version_number and name == PRODUCT_VERSION:
        errs = [f"バージョン番号（例 1.2.3）でない: {e}" for e in contracts.schema_errors(have[name], VERSION_NUMBER_SCHEMA)]
    if not errs:
        return None
    return {"kind": "output", "name": name, "reason": f"作業の結果ファイルの outputs の値の形が違う: {'; '.join(errs)}"}


class Checked(NamedTuple):
    """`require_outputs` の結果。`report` は欠けを足した（か元の）結果ファイル、`outputs` は確かめを通った値、`missing` は通らなかった名前。"""

    report: Any
    outputs: Optional[dict[str, Any]]
    missing: tuple[str, ...]


def _passed_outputs(report: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    """確かめを通った名前 `names` の値（結果ファイルの `outputs` から取り出す）。"""
    return {n: report["outputs"][n] for n in names}


def _gate_outputs(report: dict[str, Any], required: Sequence[str], version_number: bool) -> Checked:
    """判断を求めた（gate の）結果ファイルの確かめ。欠けで止めずに gate のまま返し、通った値と通らなかった名前を分ける（#4513）。"""
    passed = [n for n in required if _output_gap(report, n, version_number) is None]
    passed_names = set(passed)
    missing = tuple(n for n in required if n not in passed_names)
    if not passed:
        return Checked(report, None, missing)
    return Checked(report, _passed_outputs(report, passed), missing)


def require_outputs(report: Any, required: Sequence[str], *, version_number: bool = False) -> Checked:
    """ok の結果ファイルの `outputs` を `required`（`--require-output`）の名前で確かめる（#3908）。

    欠け（無い・形の違う値）があれば欠けを `gaps` に足したコピーと None と欠けた名前、無ければ `report` と確かめた名前の値だけの
    outputs。gate（判断を求めた）なら `report` のまま、確かめを通った値（無ければ None）と通らなかった名前を返す。
    ok・gate でないか `required` が空なら `report` と None。欠けの付いた ok は `outcome_of` が incomplete にする。
    `version_number` が真なら `product_version` をバージョン番号の形でも確かめる（`ndf answer work` が決める。#4513）。
    確かめた outputs を結果ファイルの中へ戻さないのは、worker が同じキーを結果ファイルに書いて確かめを迂回できないためである。
    """
    if not (isinstance(report, dict) and required):
        return Checked(report, None, ())
    if report.get("status") == GATE:
        return _gate_outputs(report, required, version_number)
    if report.get("status") != OK:
        return Checked(report, None, ())
    missing = [g for name in required if (g := _output_gap(report, name, version_number))]
    if missing:
        return Checked({**report, "gaps": gaps_of(report) + missing}, None, tuple(g["name"] for g in missing))
    return Checked(report, {name: report["outputs"][name] for name in required}, ())


def guard_change_request(checked: Checked, guard: change_request.Guard) -> Checked:
    """確かめた outputs に `change_request` があれば、形の確かめと秘匿を通した値に置き換える（#4431）。

    形の誤りは値を outputs から外し、欠け（`change_request`）を `gaps` に足す（`require_outputs` の欠けと同じ形。`outcome_of` が
    incomplete にする）。形を通した項目だけを秘匿に通し、照会に失敗した項目は本文を保存せず `withheld` にする。
    """
    key = change_request.OUTPUT_KEY
    if checked.outputs is None or key not in checked.outputs:
        return checked
    items, errs = change_request.check_items(checked.outputs[key])
    if errs:
        gap = {"kind": "output", "name": key, "reason": f"処理の記録の形が違う: {'; '.join(errs)}"}
        rest = {k: v for k, v in checked.outputs.items() if k != key}
        report = {**checked.report, "gaps": gaps_of(checked.report) + [gap]} if isinstance(checked.report, dict) else checked.report
        return Checked(report, None if not rest else rest, (*checked.missing, key))
    guarded = {"items": change_request.guard_items(items, guard)}
    return Checked(checked.report, {**checked.outputs, key: guarded}, checked.missing)


def drop_outputs_file(wd: worker_paths.WorkDir, result_file: Path) -> None:
    """worker が outputs の値を書いた一時ファイル（`worker_paths.outputs_file`）を消す。秘匿の前の値を、受け渡しの後に残さない（#4431）。"""
    name = worker_paths.outputs_file(result_file).name
    try:
        worker_paths.remove_file(wd, name)
    except (worker_paths.EntryError, OSError) as exc:  # ファイル: 消せなくても、終えた作業の結果は返す
        log.warning("outputs の一時ファイルを消せない", extra={"file": str(wd.path / name), "error": str(exc)})


def seal_result(wd: worker_paths.WorkDir, name: str, report: Any, checked: Checked) -> None:
    """結果ファイル `name` の `change_request` を、`guard_change_request` が伏せた値に書き換える。伏せた値が無ければ欄ごと外す（#4431）。

    結果ファイルは作業の後も保存先に残るので、秘匿の前の引用と理由を残さない。`report` は書き換える前の結果ファイルの中身。
    """
    key = change_request.OUTPUT_KEY
    have = result.outputs_of(report) if isinstance(report, dict) else {}
    if key not in have:
        return
    rest = {k: v for k, v in have.items() if k != key}
    if checked.outputs is not None and key in checked.outputs:
        rest[key] = checked.outputs[key]
    sealed = {k: v for k, v in report.items() if k != "outputs"} | ({"outputs": rest} if rest else {})
    try:
        worker_paths.write_file(wd, name, result.dumps_line(sealed) + "\n", owner_only=True)
    except (worker_paths.EntryError, OSError) as exc:  # ファイル: 書き換えられなくても、終えた作業の結果は返す
        log.warning("結果ファイルの処理の記録を伏せた値に書き換えられない", extra={"file": str(wd.path / name), "error": str(exc)})


def settle_report(
    wd: worker_paths.WorkDir, name: str, report: Any, required: Sequence[str], guard: change_request.Guard, *, version_number: bool = False
) -> Checked:
    """読んだ結果ファイルの outputs を確かめて伏せ（`require_outputs`・`guard_change_request`）、残る結果ファイルも伏せる（`seal_result`）。"""
    checked = guard_change_request(require_outputs(report, required, version_number=version_number), guard)
    seal_result(wd, name, report, checked)
    return checked


def outcome_of(
    kind: str,
    result_file: Path,
    report: Any,
    items: list[dict[str, Any]],
    metrics: dict[str, Any],
    *,
    outputs: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """worker が書いた結果ファイルの status をコピーした `worker run` の結果（#1682）。

    結果ファイルの status を読まずに ok を返すと、作業を残した worker の「判断が要る」「できなかった」が完了に
    化けるためである。gate（判断が要る）は承認ゲートの結果にし、stopped（できなかった）と欠け（gaps）の付いた ok は
    欠けを付けた incomplete にする。`report` は委譲の後に 1 回だけ読んで解いた結果ファイルで、無いか形が違えば bad_report。
    ok の結果には `outputs`（`require_outputs` が確かめた値）だけを載せる（結果ファイルの確かめていない値は渡さない）。
    gate の結果にも確かめを通った `outputs` を載せる（通らなかった名前は `checked_outcome` が `metrics` に載せる。#4513）。
    起動の回数は `metrics` の `attempts`（`ndf worker run` が結果へ載せる値）から読む。
    """
    status = report.get("status") if isinstance(report, dict) else None
    if not isinstance(report, dict) or status not in (OK, GATE, STOPPED):
        return result.stopped(
            TOOL, "bad_report", f"作業 {kind} の結果ファイルを読めないか status が無い: {result_file}", items=items, metrics=metrics
        )
    said = told if isinstance(told := report.get("summary"), str) and told else "（要約なし）"
    gaps = gaps_of(report)
    if status == OK and not gaps:
        summary = f"作業 {kind} の worker が完了した（起動 {metrics['attempts']} 回）: {said}"
        return result.result(TOOL, OK, summary, items, metrics, outputs=outputs)
    if status == GATE:
        routes = given if isinstance(given := report.get("routes"), dict) and given else {"retry": None, "cancel": None}
        return result.result(TOOL, GATE, f"作業 {kind} の worker が判断を求めた: {said}", items, metrics, routes=routes, outputs=outputs)
    held = _held_of(report) if status == STOPPED else None
    if held is not None:
        detail = f"作業 {kind} の worker がマージを止めた: {said}"
        return result.stopped(TOOL, HELD_COMMITS, detail, items=items, metrics=metrics, outputs={"held": held})
    gaps = gaps or [{"kind": "work", "name": kind, "reason": said}]
    return result.stopped(TOOL, "incomplete", f"作業 {kind} の worker が作業を残した: {said}", items=items, metrics=metrics, gaps=gaps)


def _held_of(report: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """原因が `held_commits` で、`outputs.held` の形が合う結果ファイルの停止の値（形が違えばほかの停止と同じく incomplete にする）。

    push 先の URL が認証情報か利用者名を残すか、相対パスのときも受けない（記録と質問に載せず、別のリポジトリへ解かせない。#4987）。"""
    cause, held = report.get("cause"), result.outputs_of(report).get("held")
    if not isinstance(cause, dict) or cause.get("kind") != HELD_COMMITS or held is None:
        return None
    if contracts.schema_errors({"held": held}, OUTPUTS_SCHEMA):
        return None
    url = held["url"]
    usable = not git_remote.carries_credential(url) and not git_remote.is_relative_path(url)
    return held if usable and git_remote.without_credentials(url) == url else None


class Uncleared(Exception):
    """起動の前に、前の試行の結果ファイルを消せなかった（リンクなど）。"""


class FreshResult:
    """前の試行の結果ファイル `name` を消す時点を決める。`cleared` が偽の間は、残った前の結果を今回の結果と見なさない。

    承認の再確認が要る起動（照らし直し `verify` がある）では、最初の子の起動の前の確かめがすべて通った後に消す
    （`LaunchOptions.ready`）。承認の再確認が要らない起動では、作った時点で消す。
    """

    def __init__(self, wd: worker_paths.WorkDir, name: str, verify: Optional[Callable[[], Optional[str]]]) -> None:
        self.wd, self.name, self._verify = wd, name, verify
        self.cleared = False
        if verify is None:
            self._clear()

    def _clear(self) -> None:
        try:
            worker_paths.remove_file(self.wd, self.name)
        except worker_paths.EntryError as exc:
            raise Uncleared(str(exc)) from None
        self.cleared = True

    def ready(self) -> None:
        """子を起動する直前、起動の前の確かめがすべて通った後に打つ（`LaunchOptions.ready`）。最初の 1 回で前の結果ファイルを消す。"""
        if not self.cleared:
            self._clear()

    @property
    def options(self) -> claude.LaunchOptions:
        """子の起動の選び方。照らし直しの無い起動は `verify` と `ready` を置かない（起動の費用を足さない）。"""
        if self._verify is None:
            return claude.LaunchOptions()
        return claude.LaunchOptions(verify=self._verify, ready=self.ready)


def checked_outcome(kind: str, result_file: Path, checked: Checked, items: list[dict[str, Any]], metrics: dict[str, Any]) -> dict[str, Any]:
    """`require_outputs` の確かめの結果から `outcome_of` を組む。gate なら通らなかった名前を `metrics.missing_outputs` に載せる（#4513）。"""
    gate = isinstance(checked.report, dict) and checked.report.get("status") == GATE
    held = {**metrics, result.MISSING_OUTPUTS: list(checked.missing)} if gate and checked.missing else metrics
    return outcome_of(kind, result_file, checked.report, items, held, outputs=checked.outputs)
