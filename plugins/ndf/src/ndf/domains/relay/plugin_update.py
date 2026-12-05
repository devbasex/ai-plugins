"""中継のプラグインの更新: 導入元の選び方と更新の結果の読み取り（純粋な関数）と、錠の中で 2 つのコマンドを打つ手順（#3812）。

- 導入元は、有効な `ndf@` の導入のうち `installPath` がラッパーの動いている根と一致するちょうど 1 件である（I4）。
  一致が無ければ、根と同じキャッシュの親を指す有効な行（`claude.same_cache_rows`）がちょうど 1 件のときその行である（外で上がった導入。#3909）。
  錠を待つ前に決めて ID・スコープを保持し、更新の前と起動先の確認のたびに、その導入が今も有効かを一覧で確かめる
- 更新はマーケットプレイス → NDF の順に `claude plugin` を打ち、結果を `read_update` の表で `updated`・`up_to_date`・`failed` に分ける
- 次の子が読む起動先（`Target`）は、更新の成否とは別に導入の一覧を読み直して決める（I8）
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional, Sequence

from ndf.adapters import claude
from ndf.adapters.claude import Ran
from ndf.core import actors
from ndf.domains.relay import claude_args, signals
from ndf.domains.relay.hub_decide import _major

RESULTS = ("updated", "up_to_date", "skipped", "failed")
# 更新のコマンドが成功した結果（`to` が入ったバージョンを表し、確認の `launched` と比べられる。#3909）
COMMAND_SUCCEEDED = frozenset(RESULTS[:2])
# 導入元が決まらない理由
LIST_UNREADABLE = "導入済みのプラグインの一覧を読めない"
NO_MATCH = "動いている導入先と一致する有効な NDF の導入が無い"
SHARED_PATH = "同じ導入先を複数のスコープが指す"
MANY_CACHED = "同じマーケットプレイスのキャッシュを指す有効な NDF の導入が複数ある"
ORIGIN_GONE = "保持した NDF の導入が一覧に無いか、無効になった"
# 新しいバージョンへ上げたときの `updateOutcome`（2026-11-19 に Claude Code 2.1.328 で実測）
UPDATED_OUTCOME = "updated"
# 理由の 1 行の長さの上限（文字）
REASON_CHARS = 200
_PATH = re.compile(r"\S*/\S*")


class Origin(NamedTuple):
    """更新する導入（ID・マーケットプレイス・スコープ）。"""

    plugin_id: str
    marketplace: str
    scope: str


class Target(NamedTuple):
    """次の子が読む起動先。分からなければ両方 None。"""

    version: Optional[str]
    root: Optional[Path]


UNKNOWN = Target(None, None)


class Updated(NamedTuple):
    """更新の結果。`result` は `RESULTS` のどれか。`target` は一覧で確かめた起動先（I8）。"""

    result: str
    before: Optional[str]
    after: Optional[str]
    reason: str
    target: Target = UNKNOWN


def find_origin(
    listed: Optional[Sequence[Mapping[str, Any]]], root: Path, version: Optional[str], environ: Mapping[str, str]
) -> Origin | str:
    """導入元をちょうど 1 件選ぶ。根と一致する行が先で、無ければ同じキャッシュの親の行（`version`・`environ` は `same_cache_rows` へ）。選べなければ理由の文。"""
    if listed is None:
        return LIST_UNREADABLE
    mine = root.resolve()
    hits = [e for e in listed if claude.is_ndf(e) and Path(e["installPath"]).resolve() == mine]
    if len(hits) > 1:
        return SHARED_PATH
    if not hits:
        hits = claude.same_cache_rows(listed, root, version, environ)
        if not hits:
            return NO_MATCH
        if len(hits) > 1:
            return MANY_CACHED
    plugin_id = hits[0]["id"]
    return Origin(plugin_id, claude.marketplace_of(plugin_id), hits[0]["scope"])


def held_row(listed: Optional[Sequence[Mapping[str, Any]]], origin: Origin) -> Optional[Mapping[str, Any]]:
    """一覧のうち導入元と同じ ID・スコープのちょうど 1 件。無い・複数・無効なら None。"""
    if listed is None:
        return None
    hits = [e for e in listed if e.get("id") == origin.plugin_id and e.get("scope") == origin.scope]
    if len(hits) != 1 or hits[0].get("enabled") is not True:
        return None
    return hits[0]


def find_target(listed: Optional[Sequence[Mapping[str, Any]]], origin: Origin) -> Target:
    """一覧のうち導入元と同じ ID・スコープの有効な 1 件の `version`・`installPath`。決まらなければ `UNKNOWN`。"""
    hit = held_row(listed, origin)
    if hit is None:
        return UNKNOWN
    version, path = hit.get("version"), hit.get("installPath")
    if not isinstance(version, str) or not isinstance(path, str):
        return UNKNOWN
    return Target(version, Path(path))


def _last_json(stdout: str) -> Optional[dict[str, Any]]:
    """標準出力のうち JSON のオブジェクトとして読める最後の行。"""
    for line in reversed(stdout.splitlines()):
        try:
            data = json.loads(line)
        except ValueError:  # noqa: S112 外部コマンド: 人向けの行は読み飛ばし、JSON の行を探す
            continue
        if isinstance(data, dict):
            return data
    return None


def _brief(payload: Optional[Mapping[str, Any]], ran: Ran) -> str:
    """失敗の理由の 1 行（`failureCode` と `message` の 1 行目。パスは伏せる）。"""
    if ran.code is None:
        return ran.error
    if payload is None:
        return f"終了コード {ran.code}・JSON の行が無い"
    parts = [v.strip().splitlines()[0] for v in (payload.get("failureCode"), payload.get("message")) if isinstance(v, str) and v.strip()]
    text = "・".join(parts) if parts else f"outcome={payload.get('outcome')}"
    return _PATH.sub("<パス>", text)[:REASON_CHARS]


def _checked(label: str, ran: Ran) -> Updated | dict[str, Any]:
    """コマンド 1 つの結果。成功なら JSON の行、失敗なら `failed` の結果（表の 1・2 行）。"""
    payload = _last_json(ran.stdout) if ran.code is not None else None
    if ran.code == 0 and payload is not None and payload.get("outcome") == "ok":
        return payload
    return Updated("failed", None, None, f"{label}: {_brief(payload, ran)}")


def read_update(market: Ran, plugin: Optional[Ran]) -> Updated:
    """2 つのコマンドの結果から更新の結果を決める（詳細設計の「処理の手順」の表を上から当てる）。"""
    checked = _checked("マーケットプレイスを更新できない", market)
    if isinstance(checked, Updated):
        return checked
    if plugin is None:
        return Updated("failed", None, None, "NDF の更新を打っていない")
    payload = _checked("NDF を更新できない", plugin)
    if isinstance(payload, Updated):
        return payload
    outcome = payload.get("updateOutcome")
    before, after = _str_or_none(payload.get("oldVersion")), _str_or_none(payload.get("newVersion"))
    unreadable = Updated("failed", before, after, f"読めない結果: updateOutcome={outcome}")
    if before is None or after is None:
        return unreadable
    if outcome == "up_to_date" and before == after:
        return Updated("up_to_date", before, after, "新しいバージョンは無い")
    if outcome == UPDATED_OUTCOME and before != after:
        return Updated("updated", before, after, f"{before} から {after} へ上げた")
    return unreadable


def _str_or_none(value: Any) -> Optional[str]:
    """文字列ならそのまま、それ以外は None。"""
    return value if isinstance(value, str) else None


def major_changed(own: str, target: Target) -> bool:
    """起動先のメジャーバージョンがラッパーと違うか。起動先が不明なら偽（I8）。"""
    if target.version is None:
        return False
    return _major(target.version) != _major(own)


# メジャーバージョンで止まったときの続け方（#5214 の決定 6）。起動し直しは `ndf relay run` で、`claude` 関数を置いていない
# 環境（fish・--no-claude-function）でもラッパーから続ける。
# 1 行に埋め込む値（会話 ID・作業ディレクトリ・計画名）は、POSIX のシェルでも fish でも引用なしで 1 つの語として読まれる形
# （`_PLAIN`）のときだけ入れ、それ以外は `<会話の ID>` などの仮の名前を出す。シェルごとに引用の規則が違い
# （fish はシングルクォートの中でも \ が効く）、どのシェルにも安全な引用は無いので、値を引用して埋め込まない。
# 仮の名前にした値の読み方は relay.md の「プラグインの更新とラッパーのバージョン」にある
_PLAIN = re.compile(r"[A-Za-z0-9/][A-Za-z0-9._/@+=:,-]*")
# 端末のラッパーの元の起動の引数のうち、続けるときに並べ直すもの。最初の入力と会話の選び方は今回の起動のものと替え、すべての
# セッションに付く引数（権限の制限など。`claude_args.Parsed.carried`）は保つ。引数の値は 1 行へ展開しない（r3-1）。
# 除くオプションは引数の分解（`claude_args`）と同じ規則から作る（r5-7）。最初の入力は位置引数か、内側の -- の後ろの語である。
# 引数の表は停止の 1 行を組むときだけ読む（一覧などのほかのコマンドの起動で読まない。r6-7）
_KEPT = (
    "元の起動で claude に渡した引数（claude で起動したならその引数、ndf relay run で起動したならその中で claude に渡した引数。"
    "元の区切りの -- は移さず、ラッパーの --prompt はその値ごと外す）から、最初の入力（内側の -- の後ろに置いたなら -- ごと）と、"
    "{options} を値ごと除いたもの（--disallowedTools・--settings などの権限の指定は値ごと残し、区切りの -- の後ろに置く）"
)


def kept_args() -> str:
    """続けるときに並べ直す元の引数の説明（`MAJOR_AGAIN_NEXT`・`MAJOR_AGAIN_RESUME` の `{kept}`）。"""
    return _KEPT.format(options="・".join(claude_args.per_session()))


# 端末のラッパー: カットポイント（`ndf-next` のブロック・/ndf:restart）で新しい会話を始める前。ブロックは claude の入力欄に貼るのでシェルを通らない
MAJOR_AGAIN_NEXT = (
    "作業ディレクトリ {cwd} で ndf relay run -- の後ろに{kept}を並べて起動し直し、ndf-next のブロックの中身を最初の入力にする"
)
# 端末のラッパー: 最初のセグメントを新しい会話で起動する前（子はまだ起動していない）。`--name` などラッパーの引数と
# claude の引数を取り違えないよう、claude から起動したときは `--` の後ろに元の引数を置く
# 元から --resume で始めた起動も、最初の入力がまだ届いていないので、最初の入力と --resume を含む元の引数をそのまま並べる（r5-6）
MAJOR_AGAIN_FIRST = (
    "作業ディレクトリ {cwd} で、claude で起動していたなら ndf relay run -- の後ろに元の引数（最初の入力と --resume も含めてそのまま）を並べて、"
    "ndf relay run で起動していたなら --prompt なども含めて同じコマンドをもう一度打って起動し直す"
)
# 端末のラッパー: 同じ会話を続ける起動（アカウントの替え・子の終了や止まりからの起動し直し）の前
MAJOR_AGAIN_RESUME = "作業ディレクトリ {cwd} で ndf relay run -- の後ろに{kept}と --resume {session} を並べて打ち、同じ会話を続ける"
# 計画の外の名前つきのラッパー（`ndf relay spawn`）。どれも登録簿の作業ディレクトリと起動引数で起動し直す（r4-1）。
# 最初の子の起動の前は restart（登録したときの最初の入力を送り直す。元から --resume で登録していても同じ。r4-6）。
# 途中は restart の --resume・--fresh（登録時の権限の指定を保ち、最初の入力と会話の選び方だけを今回の起動で替える。登録簿は書き換えない。r4-5）。
# `ndf` は打った作業ディレクトリの導入を選ぶので、どれも登録したときの作業ディレクトリで打つよう示す（r8-12）
MAJOR_AGAIN_NAMED_FIRST = "作業ディレクトリ {cwd} で tmux の外から ndf relay restart {name} を打つ"
# `--after` は止まった起動のラッパーの pid。同じ停止からの打ち直しに最初の結果を返させる（r6-1）
MAJOR_AGAIN_NAMED_RESUME = (
    "作業ディレクトリ {cwd} で tmux の外から ndf relay restart {name} --resume {session} --after {pid} を打ち、"
    "登録時の引数の権限の指定のまま同じ会話を続ける"
)
# カットポイントは、ブロックを出した会話を --resume で続け、ハブが送る決まった指示（`hub.REDO_NEXT_PROMPT`）でブロックを
# もう一度出させる。新しいバージョンのラッパーがそれを通常のカットポイントとして新しい会話へ移す。ブロックの中身はファイルにも
# コマンドの引数にも出さず、利用者も貼らない（r8-1〜r8-7）
MAJOR_AGAIN_NAMED_NEXT = (
    "作業ディレクトリ {cwd} で tmux の外から ndf relay restart {name} --resume {session} --after {pid} --redo-next を打つ。"
    "ndf-next のブロックを出した会話を続けてブロックをもう一度出させ、新しいバージョンのラッパーが新しい会話へ移す"
)
# 並列開発計画のレーン。端末から単独で起動するとレーンの名前・役割・計画が引き継がれないので、計画の再開で戻す
MAJOR_AGAIN_PLAN = (
    "計画を始めたリポジトリを開き、始めたときと同じ環境で ndf lanes start --resume {plan} を打つ（計画はリポジトリと保存先を作業ディレクトリから決め、"
    "再開した環境を見守りの設定に残す）。これは計画全体の再開で、実行中のほかのレーンにも再開を指示し、"
    "ラッパーの無いレーンは起動し直す。ほかのレーンを止めたままにしたいときは打たずにオーガナイザーへ伝える"
)
# カットポイントで新しい会話へ渡すはずだった ndf-next のブロック（`unsent`）。前置きを付けず、続け方が会話の選び方を決める
UNSENT_NEXT = "cut-block"
# 起動し直しで送るはずだった入力が届いていないときの前置き（`unsent` の種類ごと）
MAJOR_UNSENT = {
    # 端末・名前つきのラッパーへ `ndf relay answer` で渡した回答
    "answer": "渡そうとした回答は会話に届いていない。{again}。続けた会話で同じ回答をもう一度入力する",
    # 計画のレーンの回答は計画に記録してあり、計画が届け直す（手で入れ直すと二重になる）
    "answer_plan": "渡そうとした回答は会話に届いていないが、計画に記録してあり計画が届け直すので、入力し直さない。{again}",
    # 文脈の運用上限で頼もうとした引継ぎ（`switch_decide.HANDOVER_PROMPT`）
    "handover": (
        "文脈の量が運用上限を超えたので引継ぎを頼もうとしたが、その指示は会話に届いていない。{again}。"
        "続けた会話で、引継ぎ文書を更新して確かめ、ndf-next のブロックを出して終えるよう頼む"
    ),
}


def major_again(
    environ: Mapping[str, str],
    named: Optional[str],
    resume: Optional[str],
    first_section: bool,
    cwd: str,
    unsent: Optional[str] = None,
) -> str:
    """メジャーバージョンで止まったときに案内する続け方。

    `named` はリレーハブが起動した名前つきのラッパーの名前（端末のラッパーは None）。`resume` は同じ会話を続ける起動の
    会話 ID、`first_section` は最初のセグメントか、`cwd` はラッパーの作業ディレクトリ、`unsent` は起動し直しで送るはずだった
    入力の種類（`answer`・`handover`・カットポイントの `UNSENT_NEXT`。無ければ None）。計画のレーンは計画の再開、名前つきのラッパーは
    `ndf relay restart`（最初の起動の前は登録時の入力のまま、会話の続きは `--resume`、カットポイントは `--resume` と `--redo-next`）、
    端末のラッパーは `ndf relay run` で戻す。カットポイントの `resume` は ndf-next のブロックを出した会話の ID である。
    """
    plan = actors.relay_plan(environ)
    where = _plain_or(cwd, "<作業ディレクトリ>")
    session = None if resume is None else _plain_or(resume, "<会話の ID>")
    if plan:
        again = MAJOR_AGAIN_PLAN.format(plan=_plain_or(plan, "<計画名>"))
    elif named is not None:
        again = _named_again(named, session, first_section, where, unsent == UNSENT_NEXT)
    else:
        again = _terminal_again(where, session, first_section, unsent == UNSENT_NEXT)
    if unsent is None or unsent == UNSENT_NEXT:
        return again
    key = "answer_plan" if unsent == "answer" and plan else unsent
    return MAJOR_UNSENT[key].format(again=again)


def _terminal_again(where: str, session: Optional[str], first_section: bool, cut: bool) -> str:
    """端末のラッパーの続け方。カットポイントでは、利用者が画面のブロックを新しい会話の最初の入力にする。"""
    if cut or (session is None and not first_section):
        return MAJOR_AGAIN_NEXT.format(cwd=where, kept=kept_args())
    if first_section:  # 最初の子の起動の前は、--resume で始めた起動でも最初の入力を含めて打ち直す（会話の選び方より先に見る。r5-6）
        return MAJOR_AGAIN_FIRST.format(cwd=where)
    return MAJOR_AGAIN_RESUME.format(cwd=where, session=session, kept=kept_args())


def _plain_or(value: str, placeholder: str) -> str:
    """どのシェルでも引用なしで 1 つの語として読まれる形なら値を、そうでなければ仮の名前を返す。"""
    return value if _PLAIN.fullmatch(value) else placeholder


def _named_again(name: str, session: Optional[str], first_section: bool, cwd: str, cut: bool) -> str:
    pid = os.getpid()  # 止まるラッパーのプロセス（状態ファイルの pid と同じ。restart --after に入れる）
    # 名前は `named_cap` の形（英小文字・数字・_・-）に限られているので、そのまま埋め込める。
    # 最初の子の起動の前は、元から --resume で登録したラッパーでも登録時の入力をそのまま渡す（会話の選び方より先に見る。r4-6）
    if first_section:
        return MAJOR_AGAIN_NAMED_FIRST.format(cwd=cwd, name=name)
    template = MAJOR_AGAIN_NAMED_NEXT if cut else MAJOR_AGAIN_NAMED_RESUME
    return template.format(cwd=cwd, name=name, session=session or "<会話の ID>", pid=pid)


@dataclass
class Updater:
    """錠（`lock`）の中で 2 つのコマンドを打ち、起動先を一覧で確かめる手（`Settings.update`。`confirm` は `Settings.confirm`）。

    一覧（`listed`）と 2 つのコマンド（`run`）は、どれも同じ `cwd`・`env` で打つ。導入元は錠を待つ前に決めて保持する
    （待つ間に先に錠を取ったラッパーが同じ導入を上げると、`installPath` が動いている根と一致しなくなるため）。
    保持した導入元は、錠の中で更新する前と起動先を確かめるたびに、今も有効かを一覧で確かめる。
    """

    root: Path
    cwd: Path
    env: Mapping[str, str]
    timeout: float
    lock: Path
    run: Callable[..., Ran] = claude.run_plugin
    listed: Callable[..., Optional[list[dict[str, Any]]]] = claude.list_plugins
    # ラッパーの起動時に読んだ自分のバージョン（同じキャッシュの導入を選ぶのに使う。#3909）
    version: Optional[str] = None
    origin: Optional[Origin] = field(default=None, init=False)

    def __call__(self) -> Updated:
        if self.origin is None:
            listed = self._list()
            found = self._origin_in(listed)
            if isinstance(found, str):
                return Updated("failed" if listed is None else "skipped", None, None, found)
        try:
            self.lock.parent.mkdir(parents=True, exist_ok=True)
            with signals.held(self.lock, self.timeout) as got:
                if not got:
                    return Updated("failed", None, None, f"別のラッパーの更新を {self.timeout:g} 秒待っても終わらない", self.confirm())
                return self._update()
        except OSError as exc:  # 錠を作れなくても今のバージョンで続ける（I2）
            return Updated("failed", None, None, f"錠を取れない: {type(exc).__name__}", self.confirm())

    def _update(self) -> Updated:
        origin = self.origin
        if origin is None:
            raise RuntimeError("導入元を決めずに錠の中へ入らない")
        listed = self._list()
        if listed is None:  # 待つ間に別のラッパーが上げたかもしれないので、起動先は読み直して渡す（I8）
            return Updated("failed", None, None, LIST_UNREADABLE, self.confirm())
        if held_row(listed, origin) is None:
            return Updated("skipped", None, None, ORIGIN_GONE)
        market = self.run(["marketplace", "update", origin.marketplace, "--json"], self.timeout, self.env, self.cwd)
        plugin = None
        if market.code == 0:
            plugin = self.run(["update", origin.plugin_id, "-y", "--json", "--scope", origin.scope], self.timeout, self.env, self.cwd)
        return read_update(market, plugin)._replace(target=self.confirm())

    def confirm(self) -> Target:
        """錠を取らず更新もせずに、一覧を 1 回読み直して起動先を返す。導入元が未定なら同じ一覧から先に決める。

        保持した導入元が無効になっていれば `UNKNOWN`（無効な導入のバージョンを起動先として扱わない）。
        """
        listed = self._list()
        origin = self._origin_in(listed)
        if isinstance(origin, str):
            return UNKNOWN
        return find_target(listed, origin)

    def _origin_in(self, listed: Optional[Sequence[Mapping[str, Any]]]) -> Origin | str:
        """導入元を返す。未定なら `listed` から決めて保持し、決められなければ理由の文字列を返す。"""
        if self.origin is None:
            found = find_origin(listed, self.root, self.version, self.env)
            if isinstance(found, str):
                return found
            self.origin = found
        return self.origin

    def _list(self) -> Optional[list[dict[str, Any]]]:
        return self.listed(cwd=self.cwd, env=self.env)
