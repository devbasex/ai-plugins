"""承認ゲートの直前の MVV 判定（`ndf records mvv gate`。#3745・#3017・#3959）。

工程の定義で承認ゲート（設計・リリース）の直前に置く判定のステップの本体。進め方によらず、判定する PR のベースブランチの
承認済みの MVV があれば LLM のアダプター（`ndf.adapters.llm`）で判定を打ち（`mvv.mvv_validate_sprint`。同じ材料の「従う」は
記録を再利用する）、承認ゲートを省けるか（`ndf.progress.gate.checks.may_skip`）を出力の `mvv_gate` に書く。進め方（pace）と
承認ゲートの区分は省くかだけを決め、省けるのは fast・auto の設計承認ゲートだけである（リリース承認ゲートは #4105 まで省かない）。
承認ゲートのステップ（`ndf.progress.run`）はその結果だけを読み、省けるなら回答した者 `service:mvv` の承認で通す。

MVV とレッドラインのパスは PR のベースのコミットから 1 度だけ読み（worktree のファイルは読まない）、差分も同じコミットと head の組から読む。
差分を読んだ後の結果は、PR のコメントへ書く直前に PR を読み直し、head かマージ先が変わっていれば書かずに止める。コメントには判定した head を載せる。
判定の材料は、共通原則の本文（`contracts/data/ndf-common-principles.md`）・プロジェクト MVV の本文・PR の本文と差分。
レッドライン（必ず人の承認が要る操作）は共通原則とプロジェクト MVV の表から引き、C1〜C4 の当たる範囲と未公開環境の定義の文と
一緒に材料の先に置く。定義は開発の起点のものだけを GitHub から読む。回答の当たらない判定は、受けた直後に定義と突き合わせて
環境を番号に置き換えるので、環境の名前は記録・出力・コメントに出ない（#5037）。
判定を打てないときは承認ゲートを省かず、理由を `why` に書いて人へ問う。失敗の原因は定型文と手元の診断の記録の識別子だけを
結果と PR に載せる（`failure_text`）。PR を読めた後の結果は、決めた終わり方でだけ判定の記録（`checks.note`）を PR のコメントへ載せる。

設計の判定の入力に `reviewed`（設計の PR のレビューの結果。#3702）があれば、作業場所のブランチから PR を探さず、レビューした PR を
そのリポジトリを指すリモートから読んで判定する。判定の前の head かマージ先がレビューと違えば、判定もコメントもせず `StaleReview`。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts, identity
from ndf.adapters import github_pulls, llm, publish, run_log
from ndf.adapters.git import Git, GitError, repo_of_url
from ndf.adapters.github import Authored, GitHub, GitHubError, Pull, Unread, branch_file_room
from ndf.contracts import causes, internal, limits
from ndf.core import issue_docs, merge_approval, places, production_merge, release_config
from ndf.domains.records import design_check_rules, environments, files, jsonfile, jsonl, mvv
from ndf.domains.records import environments_decide as ed
from ndf.domains.records import mvv_decide as md
from ndf.domains.records import mvv_material_decide as mm
from ndf.progress import definition, stages
from ndf.progress.gate.checks import ExemptBasis, MvvFacts, judge_exemptions, judgeable, may_skip, note, refusals
from ndf.progress.model import EXEMPT_COMMIT_KEY, EXEMPT_KEY, MVV_DEFINITION_KEY, exempt_lines, exempt_view
from ndf.progress.model import MVV_GATE_STEPS, MVV_PACES, MVV_SKIP_GATES, NO_SKIP

# 承認する PR の番号を持つ入力のキー（設計の判定の `--expect-pr`。判定する PR は作業場所のブランチで決まる）
EXPECT_PR = "expect_pr"
# 判定の回答のスキーマ（contracts/schemas/mvv-verdict.schema.json）
VERDICT_SCHEMA = "mvv-verdict"
# 判定の 1 回の呼び出しの上限
JUDGE_LIMIT = "supervise.judge-step"
# 承認ゲートの区分（設計は作業場所のブランチの PR、リリースは文脈の pr を判定する）
DESIGN, RELEASE = "design", "release"
# 区分 → 判定のステップの id（`progress.model` の 1 か所の表）と、そのステップを持ちうる工程の文書の名前（`stages/<名前>.json`。
# 設計はモードによって工程「設計」か「ドキュメントレビュー」が持つ）
GATE_STEPS = MVV_GATE_STEPS
# 承認ゲートが人の回答を待つと決まった判定の入力のキー（`--ask-human`）と、省かない理由
ASK_HUMAN = "ask_human"
ASKED = "この承認ゲートは人の回答を待つと決まっているので、MVV 判定で省かない"
GATE_STAGES = {DESIGN: ("design", "document-review"), RELEASE: ("deploy",)}
# 省けない区分（リリース）の判定が why に足す理由（#3959 の決定 3）
OBJECTION_KEPT = "承認でない回答（変更要求か却下）が残るので、MVV 判定で省かない"
RELEASE_KEPT = "リリース承認ゲートは、保留を読む PR の範囲が決まるまで（#4105）MVV 判定で省かない"
# 手元のどの参照にも MVV の設定が無いときの理由（`mvv_declared_locally`。#3959）
NO_DECL = "MVV の設定が手元の HEAD にもリモートの追跡ブランチにも無いため、MVV 判定を打たない"
# 記録を読めないときの保留の頭（#3959）
RECORDS_UNREADABLE = "MVV の記録（mvv-validation.jsonl）を読めない: "
# 省ける判定のときに読む設計文書の「人へ残す判断」の表で、省かない理由の頭の文（#2912 の決定 7）
TABLE_KEPT = "設計文書の『人へ残す判断』の表に、レッドラインに当たる判断がある: "
TABLE_UNREADABLE = "設計文書の本文を読めないため、『人へ残す判断』の表を確かめられない: "
# 先に読んだ設計文書の表だけで省かないと決まり、残りの設計文書を読まなかったときに添える文（#5037）
TABLES_LEFT = "先に読んだ設計文書だけで承認が必要と決まったので、『人へ残す判断』の表を確かめていない設計文書がある: "
# 当たらない判定を受けた後に、起点の未公開環境の定義が変わった・読めないときの省かない理由（#5037）
DEFINITION_MOVED = "判定の間に開発の起点の未公開環境の定義が変わったか、読み直せないため、当たらない判定で承認ゲートを省かない"
# 材料の共通原則の本文で、当たる範囲のセクションの代わりに置く文（#5037）
SCOPE_ABOVE = "レッドラインの一覧のすぐ下に書いた、当たる範囲と未公開環境の定義の文のとおり。"
# 判定の 1 回の呼び出し（質問・材料・回答のスキーマ・上限の秒 → 回答。キーワード `before_retry` は打ち直しの起動の直前に呼ぶ
# 確かめ。`llm.ask` と同じ）。テストはスタブへ差し替える
Ask = Callable[..., llm.JudgeAnswer]
# 文の並びから、定義の公開しない値を伏せた文の並びを作る関数（`environments_decide.masker`）
Mask = Callable[[Sequence[str]], list[str]]
# 判定のコメントの最後の行（識別子の行）の頭
NOTE_MARK = f"<!-- {identity.FIXED_WORDS['workflow_namespace']}:mvv-note "
# 判定するリポジトリ（root）と解いたリモート名から、GitHub の接続先を開く。テストは偽物へ差し替える
OpenHub = Callable[[Path, str, Optional[str]], GitHub]


class GateError(Exception):
    """判定を打てない（PR が無い・LLM が回答しない）。承認ゲートは省かずに人へ問う。"""


class OtherPull(Exception):
    """判定する PR が入力の `EXPECT_PR` と違う。PR の中身を読まず、判定もコメントもしない。"""


class StaleReview(Exception):
    """判定の前の PR の head かマージ先が、レビューした対象（入力 `reviewed`）と違う。判定せずにレビューからやり直す。"""


class _Moved(Exception):
    """LLM の打ち直しを起動する直前に PR が動いていた・読み直せなかった。`outcome` は止まった結果（コメントを書かない）。"""

    def __init__(self, outcome: dict[str, Any]) -> None:
        super().__init__(outcome["stopped_by"]["kind"])
        self.outcome = outcome


def boundary_paths(root: Path, ref: str) -> tuple[str, ...]:
    """コミット `ref` の進め方の設定のレッドラインのパス（設定かキーが無ければ空。形が壊れていれば `jsonfile.JsonFileError`）。

    worktree のファイルでなくベースのコミットから読む（PR が規則を緩めても、今回の変更にはベースの規則が効く。#3959）。
    """
    where = f"{ref}:{files.relpath('pace')}"
    (raw,) = Git(root).blobs(where)
    if raw is None:
        return ()
    try:
        decl = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise jsonfile.JsonFileError(f"{where} の進め方の設定を JSON として解けない: {exc}") from exc
    if not isinstance(decl, dict):
        raise jsonfile.JsonFileError(f"{where} の進め方の設定が JSON の object でない")
    if "boundary_paths" not in decl:
        return ()
    held = decl["boundary_paths"]
    # 書き損じた設定を「保護するパスが無い」と読むと、保護したパスを変える PR を人の承認なしに通しうる（壊れた設定は人へ問う）
    if not isinstance(held, list) or not all(isinstance(p, str) for p in held):
        raise jsonfile.JsonFileError(f"{where} の boundary_paths が文字列の配列でない")
    return tuple(held)


def mvv_declared_locally(root: Path, remote: str) -> bool:
    """手元の HEAD かリモート `remote` の追跡ブランチのどれかのコミットに、MVV の設定があるか（ネットワークに出ない。#3959）。

    どこにも無いと確かめられたときだけ偽にし、PR の取得とベースの取得を省く。手元が古くて見落としても、判定を打たずに人へ
    問うだけで、承認ゲートを省く側へは倒れない。どれも取得しない `Git.offline` で、blob を読まずにツリーだけでパスの有無を見る
    （部分クローンで未取得の blob を無いと読まない）。worktree の未追跡の下書きは数えない。
    - `git ls-tree HEAD -- <パス>` が行を返せば真（MVV を導入したリポジトリでは、git の起動はこの 1 回）
    - 無ければ、追跡ブランチの指すコミットのツリーをパスの階層ごとにたどる（`_in_trees`）
    - git が失敗した・ツリーが手元に無くて確かめられなければ真にし、今までどおり PR とベースを取得する経路へ進む
    """
    g = Git.offline(root)
    path = mvv.decl_path()
    try:
        if g.run("ls-tree", "HEAD", "--", path).strip():
            return True
        tips = g.run("rev-parse", f"--remotes={remote}").split()
        return _in_trees(g, tips, path) is not False
    except GitError:  # noqa: NDF401 外部コマンド: 手元で確かめられなければ、MVV があるものとして今までの経路（PR とベースの取得）へ進む
        return True


def _in_trees(g: Git, commits: list[str], path: str) -> Optional[bool]:
    """コミット `commits` のどれかのツリーに `path` があれば真、どれにも無いと確かめられれば偽、手元のツリーが欠けて
    確かめられないコミットがあれば None。階層ごとに `git cat-file --batch` を 1 回起動し、ツリーだけを読む。

    同じコミット・同じサブツリーを指す ID は 1 度だけ問い合わせる。次の階層のツリーが 1 つも見つからなければ、そこで起動を止める。
    """
    wanted = list(dict.fromkeys(f"{c}^{{tree}}" for c in commits))
    parts = path.split("/")
    unsure = False
    for depth, name in enumerate(parts):
        if not wanted:
            break
        raw = g.run_bytes("cat-file", "--batch", stdin="".join(f"{w}\n" for w in wanted).encode("utf-8"))
        missed, hits = _find_entries(raw, len(wanted), name.encode("utf-8"))
        unsure = unsure or missed
        if depth == len(parts) - 1:
            return True if hits else (None if unsure else False)
        wanted = list(dict.fromkeys(oid for oid, is_tree in hits if is_tree))
    return None if unsure else False


def _find_entries(raw: bytes, count: int, name: bytes) -> tuple[bool, list[tuple[str, bool]]]:
    """`git cat-file --batch` の `count` 件の応答から、各ツリーの `name` のエントリー（オブジェクト ID, ツリーか）を集める。

    最初の値は、手元に無い・ツリーでない応答があったか。応答はオフセットで走査し、本体や残りの応答をコピーしない。
    """
    missed, pos = False, 0
    hits: list[tuple[str, bool]] = []
    for _ in range(count):
        end = raw.find(b"\n", pos)
        if end < 0:  # 応答が途中で切れた
            return True, hits
        head = raw[pos:end].split(b" ")
        pos = end + 1
        if len(head) != 3:  # `<名前> missing` など、本体の続かない応答
            missed = True
            continue
        body_end = pos + int(head[2])
        if head[1] != b"tree":
            missed = True
        else:
            hit = _tree_entry(raw, pos, body_end, name, len(head[0]) // 2)
            if hit is not None:
                hits.append(hit)
        pos = body_end + 1
    return missed, hits


def _tree_entry(raw: bytes, start: int, end: int, name: bytes, width: int) -> Optional[tuple[str, bool]]:
    """`raw[start:end]` のツリーの本体で `name` のエントリーを探し、（オブジェクト ID, ツリーか）を返す。無ければ None。"""
    pos = start
    while pos < end:
        space = raw.index(b" ", pos, end)
        nul = raw.index(b"\0", space, end)
        if nul - space - 1 == len(name) and raw.startswith(name, space + 1):
            return raw[nul + 1 : nul + 1 + width].hex(), raw[pos:space] == b"40000"
        pos = nul + 1 + width
    return None


def snapshot_facts(root: Path, snap: mvv.Snapshot, inputs: Mapping[str, Any]) -> tuple[MvvFacts, str]:
    """機械の検査の事実（PR の本文と変えたファイルを除く）と、プロジェクト MVV の本文。

    どれもベースの MVV `snap` とそのコミットから作り、worktree の MVV の設定・本文・進め方の設定は読まない（#3959）。
    """
    ref = inputs["mvv_ref"] if isinstance(inputs.get("mvv_ref"), str) else None
    paths = boundary_paths(root, snap.commit)
    approved = snap.state == md.State.APPROVED and snap.path is not None
    body = snap.path.read_text(encoding="utf-8") if approved and snap.path is not None else ""
    sha = snap.sha256 if approved else None
    return MvvFacts(snap.state, sha, sha, ref, str(inputs.get("mode")), boundary_paths=paths), body


def _is_worktree_of(where: Path, root: Path) -> bool:
    """作業場所 `where` が `root` と同じリポジトリか。同じパスなら Git を呼ばず、違うパスのときだけ共通ディレクトリを比べる。"""
    try:
        if where.resolve() == root.resolve():
            return True
        return places.common_dir(where) == places.common_dir(root)
    except (places.PlaceError, OSError):  # noqa: NDF401 外部コマンド: worktree でないパスは同じリポジトリでないとして呼ぶ側の GateError で止める
        return False


def release_pr(inputs: Mapping[str, Any]) -> int:
    """リリースの承認ゲートで判定する PR の番号（文脈の `pr`）。GitHub へつながない。無ければ `GateError`。"""
    if not isinstance(inputs.get("pr"), int):
        raise GateError("文脈にスプリントの PR の番号（pr）が無い")
    return int(inputs["pr"])


def pr_number(root: Path, gate: str, inputs: Mapping[str, Any], hub: GitHub) -> int:
    """判定する PR の番号。無い・決められなければ `GateError`。

    設計の入力に `reviewed` があれば、その番号（`hub` はそのリポジトリ）。リリースは文脈の `pr`。設計は作業場所（入力の `worktree`。無ければ `root`）のブランチの開いた PR で、文脈の `design_pr` は
    読まない（プランの経路の入力に無いので、`NDF_STAGE_INPUT` と `--machine` の両方で同じ PR を選ぶため。#3959 の決定 5）。
    作業場所が判定するリポジトリの worktree でなければ、そのブランチ名で PR を探さない。マージ先が判定するリポジトリで、head も
    同じリポジトリのもの（フォークの同名ブランチを除く）を数え、1 件に決まらなければ止める（どれにもコメントを書かない）。
    """
    if gate == RELEASE:
        return release_pr(inputs)
    reviewed = _reviewed_input(gate, inputs)
    if reviewed is not None:
        return int(reviewed["pr"])
    where = Path(inputs["worktree"]) if isinstance(inputs.get("worktree"), str) else root
    if not _is_worktree_of(where, root):
        raise GateError(f"作業場所 {where} が判定するリポジトリの worktree でない")
    branch = Git(where).run("rev-parse", "--abbrev-ref", "HEAD").strip()
    opened = hub.open_pulls_of_head(branch, enough=2)
    if not opened:
        raise GateError(f"ブランチ {branch} の開いた設計の PR が無い")
    if len(opened) > 1:
        raise GateError(f"ブランチ {branch} の開いた PR が複数あり、判定する PR を 1 つに決められない")
    return opened[0].number


def _reviewed_input(gate_name: str, inputs: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """設計の判定の入力 `reviewed`（レビューした `repo`・`pr`・`head`・`base`）。無ければ None。"""
    held = inputs.get(stages.REVIEWED_KEY) if gate_name == DESIGN else None
    return held if isinstance(held, Mapping) else None


def remote_of_repo(root: Path, default: str, repo: str) -> tuple[str, str]:
    """URL が `repo`（`<所有者>/<リポジトリ>`）を指すリモートの名前と、その URL の `<所有者>/<リポジトリ>`（呼び手が URL を
    読み直さないため）。`default` が指せばそれ。無ければ `GateError`。"""
    urls = Git(root).fetch_urls()
    for name in sorted(urls, key=lambda n: n != default):  # 既定の名前が先。残りは git の並びのまま
        found = repo_of_url(urls[name])
        if found is not None and found.casefold() == repo.casefold():
            return name, found
    raise GateError(f"レビューしたリポジトリ {repo} を指すリモートが無い")


def review_prs(gate_name: str, number: int) -> list[int]:
    """保留を読む PR。設計は判定する PR、リリースは #4105 まで空（読まない。省かないので人が回答する）。"""
    return [number] if gate_name == DESIGN else []


def _repo_of(where: Mapping[str, Any]) -> Optional[str]:
    root = where.get("root")
    if root is None:
        return None
    try:
        return mvv.repo_key(Path(root))
    except mvv.MvvError:  # noqa: NDF401 外部コマンド: メインディレクトリを解けなければ、診断の記録の repo を null にして書く
        return None


def failure_text(kind: str, exc: BaseException | str, where: Mapping[str, Any]) -> str:
    """失敗の原因を、PR のコメントと承認資料へ載せてよい文（「<定型文>（診断の記録 <id>）」）に変える（#3959）。

    例外の文は返す文に入れない。例外の文には手元のパス・社内の Git ホスト名・他のリポジトリへの参照が入りえ、伏せる処理は
    形の決まらない値を見分けないためである。全文は秘密の値だけを伏せて手元の診断の記録（`mvv.record_failure`）へ書く。
    `where` の `gate`・`pr`・`head` を記録に写し（無ければ null）、`root` があれば記録の `repo` を解く。記録に書けなくても例外を
    出さず「<定型文>（診断の記録に書けない）」を返す。GitHub も公開範囲の照会も呼ばない。
    """
    return f"{mm.STOP_REASONS[kind]}（{diagnosis(kind, exc, where)}）"


def diagnosis(kind: str, exc: BaseException | str, where: Mapping[str, Any]) -> str:
    """`failure_text` の括弧の中（「診断の記録 <id>」か「診断の記録に書けない」）。診断の記録を 1 件だけ書く。

    1 つの失敗を複数の理由に載せるときは、これを 1 回だけ呼び、どの理由からも同じ識別子を指す。
    """
    row = {
        "at": jsonl.now(),
        "repo": _repo_of(where),
        **{k: where.get(k) for k in ("gate", "pr", "head")},
        "kind": kind,
        "cause": run_log.redact(str(exc)),
    }
    try:
        ident = mvv.record_failure(row)
    except (OSError, internal.InternalError):  # noqa: NDF401 ファイル: 記録に書けないことを理由の文に残して呼ぶ側へ返す
        return "診断の記録に書けない"
    return f"診断の記録 {ident}"


def judge_with(
    ask: Ask,
    basis: ExemptBasis,
    before_retry: Optional[Callable[[], None]] = None,
) -> mvv.Judge:
    """`mvv.mvv_validate_sprint` へ渡す判定の関数。回答の判定の語と、費用・判定の中身（理由・レッドライン・根拠・当たらない判定）を返す。

    当たらない判定は `basis` と突き合わせた残す形に置き換え、定義を読んだコミットを添える。自由記述（理由・レッドライン・根拠）は
    ここでは伏せず、記録へ足す直前に `_validated_row` が伏せる（#5037）。
    `before_retry` は、回答が形に合わず `ask` が LLM を起動し直す直前に呼ぶ確かめ（`ask` へそのまま渡す）。例外で打ち直しを止める。
    """
    schema = contracts.load_json(contracts.schema_path(VERDICT_SCHEMA))

    def judge(inputs: Mapping[str, str]) -> tuple[str, Mapping[str, Any]]:
        got = ask(inputs["question"], inputs["material"], schema, limits.seconds(JUDGE_LIMIT), before_retry=before_retry)
        if not got.ok:
            # `got.cause` には形に合わなかった回答の先頭と検証の誤りが入り、判定役が写した定義の値が途中で切れて残りうる。
            # 伏せ字では切れた値を見分けられないので、診断の記録へは失敗の種類と打った回数だけを渡す（#5037）
            raise GateError(f"MVV 判定の回答が無い（種類 {causes.kind_of(got.cause) or '不明'}・{got.attempts} 回）")
        told = {k: got.answer[k] for k in FREE_TEXT}
        kept = {EXEMPT_KEY: judge_exemptions(got.answer[EXEMPT_KEY], basis), EXEMPT_COMMIT_KEY: basis.commit}
        return str(got.answer["verdict"]), {"usd": got.cost, **told, **kept}

    return judge


# 判定の中身のうち自由記述の欄（定義の値を伏せる対象）
FREE_TEXT = ("reasons", "boundary", "basis")


def masked_details(row: Mapping[str, Any], mask: Mask) -> dict[str, Any]:
    """`row` の自由記述の欄（`FREE_TEXT`）を、文字列の配列なら `mask` で伏せ、ほかの形ならそのまま写した値。無い欄は含めない。"""
    out: dict[str, Any] = {}
    for k in FREE_TEXT:
        held = row.get(k)
        if isinstance(held, list) and all(isinstance(s, str) for s in held):
            out[k] = mask(held)
        elif k in row:
            out[k] = held
    return out


def withheld_values(d: ed.Definition) -> tuple[str, ...]:
    """判定の自由記述から伏せる値。定義の `private` に、すべての環境の名前（判定役へ渡さない `ended` の環境も）を足す。

    環境の名前は当たらない判定では番号へ置き換えるが、理由・レッドライン・根拠に写されると番号へ置き換わらない。
    名前に未公開のホスト名などを書く定義も、`private` が空の定義もあるので、名前は `private` に依らず伏せる（#5037）。
    """
    return tuple(dict.fromkeys([*ed.private_values(d), *(e.name for e in d.environments)]))


def _verdict(row: Mapping[str, Any]) -> dict[str, Any]:
    return {"verdict": row["verdict"], **{k: row[k] for k in md.VERDICT_DETAILS if k in row}}


class _Judging:
    """PR を読んだ後の 1 回の判定（`_judged`）。失敗の原因は `failure_text` の定型文と診断の記録の識別子だけを結果に入れる。"""

    def __init__(self, root: Path, gate_name: str, hub: GitHub, number: int, pull: Pull) -> None:
        self.root, self.gate, self.hub, self.number, self.pull = root, gate_name, hub, number, pull
        # `pull` と MVV の `version` は判定のコメントの識別子（`_note_key`）の入力
        self.where = {"root": root, "gate": gate_name, "pr": number, "head": pull.head_sha, "pull": pull, "version": None}
        # 伏せる値と伏せる関数。定義を読むたびに `withhold` で足す
        self.withheld: tuple[str, ...] = ()
        self.mask: Mask = ed.masker(())

    def withhold(self, definition: ed.Definition) -> None:
        """`definition` の伏せる値を、これまでに読んだ定義の値に足す（後の定義から消えた値も伏せ続ける。#5037）。"""
        values = tuple(dict.fromkeys([*self.withheld, *withheld_values(definition)]))
        if values != self.withheld:
            self.withheld, self.mask = values, ed.masker(values)

    def recorded(self, out: dict[str, Any]) -> dict[str, Any]:
        return _recorded(self.hub, self.number, out, self.where, self.mask if self.withheld else None)

    def text(self, kind: str, exc: BaseException | str) -> str:
        return failure_text(kind, exc, self.where)

    def stopped(self, kind: str, why: list[str], noted: bool = True, holds: Optional[list[str]] = None) -> dict[str, Any]:
        """判定を持たずに終わる。`noted` なら判定の記録を PR のコメントへ書く（材料が今の PR に属さないときは書かない）。"""
        out = mm.stop_outcome(self.gate, kind, why, holds, pull=(self.number, self.pull.head_sha))
        return self.recorded(out) if noted else out

    def moved(self) -> Optional[dict[str, Any]]:
        """PR を読み直し、判定の材料にした head・マージ先・本文のどれかが (1) と違えば、止まった結果（コメントを書かない）を返す。

        本文も材料なので照らす（本文の編集では head が変わらない）。読み直せないときも、材料が今の PR と同じか確かめられないので止める。
        マージ先のブランチの HEAD が進んだかは照らさない（判定はベースのコミット `snap.commit` に固定し、その HEAD と照らすのは
        #4106 が判定を使う時点である）。
        """
        try:
            again = self.hub.pull(self.number)
        except GitHubError as exc:
            why = ["判定の間に PR を読み直せない: " + self.text("pr_reread_failed", exc)]
            return self.stopped("pr_reread_failed", why, noted=False)
        if (again.head_sha, again.base_ref, again.body) == (self.pull.head_sha, self.pull.base_ref, self.pull.body):
            return None
        moved = f"{self.pull.base_ref}@{self.pull.head_sha} → {again.base_ref}@{again.head_sha}"
        if again.body != self.pull.body:
            moved += "（本文が変わった）"
        return self.stopped("pr_moved", [self.text("pr_moved", moved)], noted=False)

    def still_current(self) -> None:
        """手順 (7): LLM の打ち直しを起動する直前に `moved` で確かめ、動いていれば `_Moved` で起動を止める。

        1 回目の起動の前は確かめない。差分を読み終えてから 1 回目を起動するまでは数秒で、その間に PR が動くことはまれである。
        確かめると LLM で判定するたびに PR の読み取りが 1 回増えるが、起動を省ける場面はほとんど無い。打ち直しは 1 回目の回答を
        待った後なので PR が動いていることがあり、読み取りが増えるのも打ち直すときだけである（#3959）。
        """
        stop = self.moved()
        if stop is not None:
            raise _Moved(stop)

    def posted_if_current(self, out: dict[str, Any]) -> dict[str, Any]:
        """手順 (9): `moved` で確かめ、材料が (1) のままなら結果 `out` を PR のコメントへ書く。

        LLM の回答を待つ間にも PR は更新されうるので、書く直前にも確かめる。動いていた・読めなければ結果を捨て、コメントを書かずに
        止める（更新前の材料への判定を今の変更への判定と読ませない。#3959）。
        """
        stop = self.moved()
        return stop if stop is not None else self.recorded(out)


def _base_snapshot(j: _Judging, remote: str, inputs: Mapping[str, Any]) -> tuple[mvv.Snapshot, MvvFacts, str]:
    """手順 (2): PR のマージ先をリモート `remote` から取得し、ベースの MVV を 1 度だけ読んで事実を作る（MVV・事実・MVV の本文）。"""
    Git(j.root).fetch_branch_or_raise(remote, j.pull.base_ref)
    snap = mvv.current(j.root, md.signals_ref(j.pull.base_ref, remote), allow_mismatch=True)
    facts, project = snapshot_facts(j.root, snap, inputs)
    return snap, facts, project


def _diff(j: _Judging, remote: str, snap: mvv.Snapshot) -> tuple[Optional[list[dict[str, Any]]], Optional[dict[str, Any]]]:
    """手順 (4): `snap.commit` と head の組の差分。読めなければ（None, 結果）。PR が動いたかは書く直前に確かめる（手順 (9)）。"""
    try:
        return mvv.compare_files(j.hub, Git(j.root), remote, snap.commit, j.pull.head_sha), None
    except (GitHubError, GitError, mm.DiffError) as exc:
        return None, j.stopped("diff_unreadable", ["変えたファイルを読めない: " + j.text("diff_unreadable", exc)])


class _Records(NamedTuple):
    """手順 (5) で読んだ記録（読めなければ `rows` が None）と、保留（読まない区分では None）。"""

    rows: Optional[list[dict[str, Any]]]
    broken: list[jsonl.Broken]
    holds: Optional[list[str]]


def _read_records(j: _Judging, snap: mvv.Snapshot, warnings: list[dict[str, Any]]) -> _Records:
    """手順 (5): 記録を 1 回だけ読み、保留を求める（同じ行を判定の再利用にも渡す）。

    読めなければ判定を止めず、保留を読めない理由の 1 件にして、判定は再利用を省いて LLM で打つ。"""
    prs = review_prs(j.gate, j.number)
    try:
        rows, broken = mvv.validation_rows(j.root)
        repo = mvv.repo_key(j.root) if prs else ""
    except (OSError, UnicodeDecodeError, internal.InternalError, mvv.MvvError, identity.IdentityError) as exc:
        return _Records(None, [], [RECORDS_UNREADABLE + j.text("records_unreadable", exc)] if prs else None)
    warnings += jsonl.broken_items(mvv.record_path("mvv-validation"), broken)
    if not prs:
        return _Records(rows, broken, None)
    repos, now = (repo, j.hub.repo), (snap.version, snap.sha256)
    found = md.review_holds(mvv.review_rows(rows), len(broken), repos, prs, now, hidden=publish.WITHHELD)
    return _Records(rows, broken, found)


def _pull_to_judge(root: Path, gate_name: str, inputs: Mapping[str, Any], hub: GitHub) -> int:
    """判定する PR の番号（`pr_number`）。入力の `EXPECT_PR` と違えば `OtherPull`。"""
    number = pr_number(root, gate_name, inputs, hub)
    if EXPECT_PR in inputs and number != inputs[EXPECT_PR]:
        raise OtherPull()
    return number


def _require_unmoved(reviewed: Optional[Mapping[str, Any]], pull: Pull) -> None:
    """判定の直前に読んだ PR の head とマージ先が、レビューした対象 `reviewed`（無ければ照らさない）と違えば `StaleReview`。"""
    if reviewed is not None and (pull.head_sha, pull.base_ref) != (reviewed["head"], reviewed["base"]):
        was, now = f"{reviewed['base']}@{reviewed['head']}", f"{pull.base_ref}@{pull.head_sha}"
        raise StaleReview(f"PR がレビューの後に変わった（レビュー {was}、今 {now}）")


def _judge_inputs(gate_name: str, number: int, project: str, body: Optional[str], rows: list[dict[str, Any]], scope: str) -> dict[str, str]:
    """LLM への質問と判定の材料（共通原則・プロジェクト MVV・PR の本文と差分。レッドラインと、当たる範囲と定義の文 `scope` を先に置く）。

    共通原則の本文の当たる範囲のセクションは `scope` を指す 1 行に差し替える。定義が無いときに当たる範囲の条件だけを渡さず、
    あるときに同じ文を 2 度渡さないためである（#5037）。
    """
    raw = mvv.principles_text()
    section = ed.scope_section(raw)
    shared = raw.replace(section, f"{section.splitlines()[0]}\n\n{SCOPE_ABOVE}", 1)
    materials = {
        "NDF の共通原則": shared,
        "プロジェクト MVV": project,
        f"Pull Request #{number} の本文": body if body is not None else "",
        "変えたファイルと差分": mm.patch_material(rows),
    }
    return {"gate": gate_name, "question": mm.SYSTEM, "material": mm.prompt(mm.redlines(shared, project), scope, materials)}


def _judged(
    where: tuple[Path, str, Optional[str]],
    gate_name: str,
    inputs: Mapping[str, Any],
    open_hub: OpenHub,
    ask: Ask,
    warnings: list[dict[str, Any]],
) -> dict[str, Any]:
    # 手順 (1): 判定する PR と head を決める。ここまでの失敗は `gate` が受ける（書く先の PR が決まっていない）。
    # `where` は判定するリポジトリ・リモート名・解き済みの `<所有者>/<リポジトリ>`（無ければ None）。リモート名は `gate` が
    # 1 度だけ解き、GitHub の接続先とベースの取得の両方に使う
    root, remote, slug = where
    hub = open_hub(root, remote, slug)
    number = _pull_to_judge(root, gate_name, inputs, hub)
    j = _Judging(root, gate_name, hub, number, hub.pull(number))
    # 判定したマージ先を、どの終わり方の出力にも置く（会話で回答を受ける前に、今の対象の判定かを照らす。#4795）
    return {**_judge_pull(j, remote, inputs, ask, warnings), "base": j.pull.base_ref}


def _judge_pull(j: _Judging, remote: str, inputs: Mapping[str, Any], ask: Ask, warnings: list[dict[str, Any]]) -> dict[str, Any]:
    """手順 (2) 以降: 決めた PR を判定する。"""
    hub, number, gate_name = j.hub, j.number, j.gate
    reviewed = _reviewed_input(gate_name, inputs)
    _require_unmoved(reviewed, j.pull)
    try:
        snap, facts, project = _base_snapshot(j, remote, inputs)
        j.where["version"] = snap.version
    except (GitError, mvv.MvvError, jsonfile.JsonFileError, identity.IdentityError, OSError) as exc:
        return j.stopped("base_unreadable", ["ベースの MVV を読めない: " + j.text("base_unreadable", exc)])
    # 手順 (3): 検査 1 だけが判定を止める。承認済みの MVV が無いリポジトリの出力と PR を今と同じにする（コメントを書かない）
    unjudgeable = judgeable(facts)
    if unjudgeable is not None:
        return j.stopped("mvv_unapproved", [unjudgeable], noted=False)
    rows, stop = _diff(j, remote, snap)
    if rows is None:
        assert stop is not None
        return stop
    facts = mvv.pr_facts(hub, number, facts, rows, j.pull)
    rec = _read_records(j, snap, warnings)
    facts = replace(facts, review_holds=tuple(rec.holds) if rec.holds is not None else ())
    # 手順 (6): 差分の全体が材料に載らない PR は、省いた部分を判定できないため LLM を呼ばずに人へ問う
    cut = mm.incomplete_patches(rows)
    if cut:
        stop = j.stopped("incomplete_patches", [*refusals(facts, gate_name), *cut], noted=False, holds=rec.holds)
        return j.posted_if_current(stop)
    # 定義は判定の材料なので、承認の対象と同じ照会で判定の前に読む。読めなければ C1〜C4 はすべて当たるとして判定する
    targeted = _read_targeted(j, rows)
    definition = targeted.definition
    j.withhold(definition)
    basis = ed.basis_of(definition)
    facts = replace(facts, exempt_basis=basis if definition.state == ed.DEFINED else None)
    held = {MVV_DEFINITION_KEY: {"state": str(definition.state), "commit": definition.commit, "repo": hub.repo}}
    asked = _judge_inputs(gate_name, number, project, facts.body, rows, ed.block(mvv.principles_text(), definition))

    def outcome_of(row: Mapping[str, Any], unrecorded: Optional[str]) -> dict[str, Any]:
        why = [] if unrecorded is None else ["判定を記録（mvv-validation.jsonl）に書けない: " + j.text("records_unwritable", unrecorded)]
        verdict = _verdict(row)
        skip, why = _skip_decision(facts, verdict, gate_name, inputs, recorded=unrecorded is None, why=why)
        if inputs.get(ASK_HUMAN):
            skip, why = False, [ASKED, *why]  # 省かない判定は、マージの承認の証跡の行を書かない
        return {**mm.gate_outcome(gate_name, verdict, skip, why, rec.holds, pull=(number, j.pull.head_sha)), **held}

    def complete(row: Mapping[str, Any]) -> None:
        nonlocal targeted
        targeted = _read_before_skip(j, outcome_of(row, None), targeted)

    # 手順 (7): 機械の検査 2〜6 が外れても判定は打つ（省かない理由として why に載る）。LLM の打ち直しを起動する直前に PR を
    # 照らし、動いていれば打ち直さない
    try:
        row, unrecorded = _validated_row(j, judge_with(ask, basis, j.still_current), asked, rec, complete)
    except _Moved as stop:
        return stop.outcome
    except GateError as exc:
        why = ["MVV 判定を打てない: " + j.text("llm_no_answer", exc), *refusals(facts, gate_name)]
        return j.posted_if_current({**j.stopped("llm_no_answer", why, noted=False, holds=rec.holds), **held})
    return j.posted_if_current(_bound(j, outcome_of(row, unrecorded), targeted, reviewed))


def _validated_row(
    j: _Judging, judge: mvv.Judge, asked: Mapping[str, str], rec: _Records, complete: Callable[[Mapping[str, Any]], None]
) -> tuple[dict[str, Any], Optional[str]]:
    """手順 (7): LLM で判定するか記録を再利用し、記録に足した行と、足せなかったときの原因を返す。

    `complete` は、行を記録へ足す前に、省くのに要る残りの読み取り（`_read_before_skip`）を打つ。定義を読み直せば伏せる値が `j` に足される
    ので、その後に伏せる。判定を待つ間に `private` へ足された値も、記録とコメントに残さない。再利用した行にも今の伏せ方を当てる
    （伏せる値だけを足した定義でも、判定の材料と再利用のキーは変わらず、前の判定の文がそのまま写るため。#5037）。
    """

    def refine(row: dict[str, Any]) -> dict[str, Any]:
        complete(row)
        return {**row, **masked_details(row, j.mask)}

    read = None if rec.rows is None else (rec.rows, rec.broken)
    return mvv.mvv_validate_sprint(j.root, asked, judge, reuse=rec.rows is not None, read=read, refine=refine)


def _skip_decision(
    facts: MvvFacts, verdict: Any, gate_name: str, inputs: Mapping[str, Any], *, recorded: bool, why: Sequence[str]
) -> tuple[bool, list[str]]:
    """手順 (8): 承認ゲートを省くかと、省かない理由（`why` の後ろへ足したもの）を返す。副作用は無い。

    工程の入力の進め方 `pace`・`NO_SKIP` と区分 `gate_name` は省くかだけを決める。記録に行の無い判定（`recorded` が偽）では
    省かない。
    """
    ok, reasons = may_skip(facts, verdict, gate_name)
    skip = ok and recorded
    out = [*why, *reasons]
    pace = inputs.get("pace")
    if inputs.get(NO_SKIP):
        skip, out = False, [*out, OBJECTION_KEPT]
    if pace not in MVV_PACES:
        skip, out = False, [f"進め方 {pace} は承認ゲートを MVV 判定で省かない", *out]
    if gate_name not in MVV_SKIP_GATES:
        skip, out = False, [*out, RELEASE_KEPT]
    return skip, out


def _design_paths(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """差分の設計文書のうち、head に本文があるもの（削除したものは読まない）。

    旧い形（`issues/issue-<番号>-design*.md`）の設計文書も含め、本文は差分の元のパスで読む。旧い形で開いた設計 PR の
    「人へ残す判断」の表を見落として承認ゲートを省かないため（PR 5371 の r1-1）。
    """
    return [
        str(r["filename"])
        for r in rows
        if issue_docs.design_issues(issue_docs.current_path(str(r["filename"]))) and r.get("status") != "removed"
    ]


class _Targeted(NamedTuple):
    """判定の前に 1 回の照会で読んだ、承認の対象・設計文書の表の番号・読めなかった後続の要求・未公開環境の定義（#5037）。

    `failed` は最初の要求の失敗の診断の記録を指す文（`diagnosis`）。空でなければ `target` は空で、どの設計文書も読めていない。
    `later` は最初の要求に収まらず、まだ読んでいない設計文書（承認ゲートを省く判定でだけ `_read_before_skip` が読む）。
    `moved` は、判定の後に読み直した定義が判定の前と違うか読めないか。"""

    target: dict[str, Any]
    numbers: dict[str, Optional[tuple[str, ...]]]
    unread: list[Unread]
    definition: ed.Definition
    failed: str = ""
    later: tuple[str, ...] = ()
    moved: bool = False


def _read_targeted(j: _Judging, rows: Sequence[Mapping[str, Any]]) -> _Targeted:
    """`_target` を判定の前に打つ。最初の要求が失敗しても判定は止めず、定義を読めない・承認の対象が無い値を返す。

    最初の要求でマージ先の設定・定義と、残りのスロットに収まる設計文書の head の本文を読む。収まらなかった文書は判定の後、
    省く判定でだけ読む（#4409・#2912 の決定 7）。設定・定義・本文は同じ要求なので、失敗の診断の記録は 1 件だけ書く。"""
    paths = _design_paths(rows)
    try:
        return _target(j.hub, j.pull, paths)
    except (GitHubError, GitError) as exc:
        return _Targeted({}, dict.fromkeys(paths), [], environments.unread_github(exc), diagnosis("base_unreadable", exc, j.where))


def _bound(j: _Judging, outcome: dict[str, Any], targeted: _Targeted, reviewed: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """承認ゲートを省く判定にだけ、承認の対象 `target` を持たせ、差分の設計文書の「人へ残す判断」の表を確かめる。

    値は判定の前に読んだ `targeted` を使い、照会をもう一度送らない。最初の要求が失敗していれば、設定とすべての文書を読めなかったとして
    省かない。後続の要求だけが失敗したときは、その要求に載せた文書だけを読めなかったとし、要求ごとに 1 件の診断の記録を指す。
    判定の後の読み取りは `_read_before_skip` が済ませている。表に番号を持つ行か、本文の無い・切られた・読めなかった・読まなかった設計文書か、
    判定の後に変わった定義があれば、`skip` を偽にして `target` を外し、`why` に理由を足す。`reviewed`（設計のレビューの結果）が
    あれば、承認の記録と文字で照らすので `target` のリポジトリの表記をレビューの結果にそろえる。前に人が承認した行かは問わない。
    省けない判定はそのまま返す。
    """
    if not outcome["skip"]:
        return outcome
    if targeted.failed:
        why = [*outcome["why"], f"マージ先の設定を読めない: {mm.STOP_REASONS['base_unreadable']}（{targeted.failed}）"]
        return {**outcome, "skip": False, "why": [*why, *(_table_unreadable(p, targeted.failed) for p in targeted.numbers)]}
    kept = _kept_reasons(targeted.numbers, _unread_refs(j, targeted.unread))
    if targeted.later:
        kept.append(f"{TABLES_LEFT}{len(targeted.later)} 件")
    if targeted.moved:
        kept.append(DEFINITION_MOVED)
    if kept:
        return {**outcome, "skip": False, "why": [*outcome["why"], *kept]}
    return {**outcome, "target": targeted.target if reviewed is None else {**targeted.target, "repo": reviewed["repo"]}}


def _relies_on_exemptions(outcome: Mapping[str, Any]) -> bool:
    """省く判定が当たらない判定に頼るか（当たらない判定が 1 件でもあるか。省く判定では、どれも定義に合っている）。"""
    verdict = outcome.get("verdict")
    return isinstance(verdict, Mapping) and bool(verdict.get(EXEMPT_KEY))


def _scope_of(d: ed.Definition) -> tuple[Any, ...]:
    """当たらない判定の番号が指す中身（状態・起点・環境ごとの名前・段階・対象・終わり）。`private` とコミットは含めない。"""
    return (d.state, d.base, tuple((e.name, e.stage, e.targets, e.ended) for e in d.environments))


def _read_before_skip(j: _Judging, outcome: Mapping[str, Any], targeted: _Targeted) -> _Targeted:
    """省く判定で、最初の要求に収まらなかった設計文書と、当たらない判定に頼るなら今の起点の定義を、1 回の照会で読み足す。

    判定の前に読んだ定義だけで当たらない判定を受けると、LLM の回答を待つ間に起点で環境が終わった（公開した）ときに、
    人の承認が要る操作を省きうる。読み直した定義の伏せる値は `j` に足す。省かない判定と、最初の要求の失敗か読み済みの
    設計文書だけで省かないと決まる判定では、結果が変わらないので照会を打たず、承認資料の提示を待たせない（#5037）。
    """
    if not outcome["skip"] or targeted.failed or any(n is None or n for n in targeted.numbers.values()):
        return targeted
    selections = {p: github_pulls.whole_blob_at(j.pull.head_sha, p) for p in targeted.later}
    recheck = _relies_on_exemptions(outcome)
    if recheck:
        selections.update(release_config.start_selections())
    if not selections:
        return targeted
    got, unread = j.hub.aliased_partial(selections)
    moved = False
    if recheck:
        now = environments.current_from(j.hub, got)
        j.withhold(now)
        moved = _scope_of(now) != _scope_of(targeted.definition)
    numbers = {**targeted.numbers, **_table_numbers(got, targeted.later)}
    return targeted._replace(numbers=numbers, unread=[*targeted.unread, *unread], later=(), moved=moved)


def _table_unreadable(path: str, ref: str) -> str:
    """設計文書 `path` の本文を読めなかったときの省かない理由。`ref` は診断の記録を指す括弧の中（`diagnosis`）。"""
    return f"{TABLE_UNREADABLE}{path}（{mm.STOP_REASONS['table_unreadable']}。{ref}）"


def _unread_refs(j: _Judging, unread: Sequence[Unread]) -> dict[str, str]:
    """失敗した後続の要求ごとに診断の記録を要求の順に 1 件だけ書き、その要求に載せた文書のパスから同じ識別子を引けるようにする。"""
    refs: dict[str, str] = {}
    for u in unread:
        ref = diagnosis("table_unreadable", u.error, j.where)
        for p in u.names:
            refs[p] = ref
    return refs


def _kept_reasons(found: Mapping[str, Optional[tuple[str, ...]]], refs: Mapping[str, str]) -> list[str]:
    """設計文書ごとの省かない理由を `found` の順に返す（読めなかった・本文が無い・表に番号を持つ行がある）。"""
    kept: list[str] = []
    for p, numbers in found.items():
        if p in refs:
            kept.append(_table_unreadable(p, refs[p]))
        elif numbers is None:
            kept.append(f"{TABLE_UNREADABLE}{p}（本文が無い）")
        elif numbers:
            kept.append(f"{TABLE_KEPT}{p}（{'・'.join(numbers)}）")
    return kept


def _table_numbers(got: Mapping[str, Any], paths: Sequence[str]) -> dict[str, Optional[tuple[str, ...]]]:
    """応答 `got` のパスごとの本文から、「人へ残す判断」の表の番号を出てくる順に重複なく返す。

    本文が無い（Blob でない・応答に無い）パスと、切り詰められた（`isTruncated`）パスは None。
    切られた本文では後ろにある表の行を見落とし、省く側へ倒れるので読まない。
    """
    out: dict[str, Optional[tuple[str, ...]]] = {}
    for p in paths:
        text = github_pulls.whole_text(got.get(p))
        out[p] = None if text is None else design_check_rules.redline_numbers(text)
    return out


def _target(hub: GitHub, pull: Pull, paths: Sequence[str]) -> _Targeted:
    """判定した PR の承認の対象（出力 `mvv_gate.target`）、設計文書 `paths` の表の番号（`_table_numbers`）、未公開環境の定義を読む。

    マージ先の設定・定義・head の本文を `GitHub.branch_file_with` の同じ要求で読む（開発の起点が既定ブランチと違うときだけ、起点の
    定義を読む照会が 1 回増える）。設計文書は最初の要求に収まる分だけを載せ、残り（`later`）は判定の後に省く判定でだけ読む。
    残りを判定の前に読むと、省かない判定でも照会が増え、その応答を待つ間 LLM の起動が遅れるため（#5037）。
    マージ先の設定を読めなければ本番へ反映され得るとして扱う。最初の要求の失敗は `GitHubError` を送出する。
    """
    start = release_config.start_selections()
    first = list(paths[: branch_file_room(len(start))])
    selections = {**start, **{p: github_pulls.whole_blob_at(pull.head_sha, p) for p in first}}
    found, got, unread = hub.branch_file_with(pull.base_ref, production_merge.PROJECT_FILE, selections)
    verdict = production_merge.judge_project_text(found.text, pull.base_ref, source_repo=found.repo, repo=hub.repo)
    production = production_merge.reaches_production(verdict)
    target = {"repo": hub.repo, "pr": pull.number, "base": pull.base_ref, "head": pull.head_sha, "production": production}
    definition = environments.current_from(hub, got)
    return _Targeted(target, _table_numbers(got, first), unread, definition, later=tuple(paths[len(first) :]))


def post_note(hub: GitHub, number: int, text: str) -> publish.Published:
    """判定の記録を PR のコメントへ書く（`publish.Publisher` を通す）。"""
    return publish.Publisher(hub).comment(number, text)


def _recorded(hub: GitHub, number: int, outcome: dict[str, Any], where: Mapping[str, Any], mask: Optional[Mask] = None) -> dict[str, Any]:
    """判定の結果（省く・省かないの両方）を PR へ載せ、人が後から確かめられるようにする。

    本文に識別子（`_note_key`）を入れ、同じ書き手の編集されていないコメントに同じ識別子があれば、投稿せずにそれを判定の
    記録にする（打ち直しでコメントを増やさない）。`mask`（伏せる値が無ければ None）は識別子の行を除く本文の全体に当て、
    投稿済みの判定のコメントにも当てる（`_posted_note`。#5037）。
    マージに使える承認の証跡は、省くと決めた判定でもここでは書かない。判定は回答と排他できないので、変更要求・却下の後に
    承認が並びうる。書くのは、`service:mvv` の承認を確定する `next` である（`progress.gate.mvv_trail`。#4520 の決定 7）。
    書けなければ判定を保ったまま省かない側へ倒し、`noted` を偽にする（原因は `failure_text` の定型文と識別子だけ）。
    """
    exempted = exempt_lines(exempt_view(outcome["verdict"]), hub.repo)
    text = note(outcome["gate"], outcome["verdict"], outcome["why"], outcome["holds"], outcome.get("head"), exempted)
    marker = f"{NOTE_MARK}{_note_key(hub, number, outcome, where)} -->"
    try:
        url = _posted_note(hub, number, marker, mask)
        if url is None:
            body = f"{text.rstrip()}\n\n{marker}\n"
            url = post_note(hub, number, body if mask is None else _masked_note(body, mask)).url
    except GitHubError as exc:
        why = [*outcome["why"], "判定の記録を PR に書けない: " + failure_text("note_unwritten", exc, where)]
        kept = {k: v for k, v in outcome.items() if k != "target"}
        return {**kept, "skip": False, "why": why, "noted": False}
    return {**outcome, "noted": True, "note_url": url}


def _note_key(hub: GitHub, number: int, outcome: Mapping[str, Any], where: Mapping[str, Any]) -> str:
    """判定のコメントの識別子。判定の入力（区分・リポジトリ・PR・マージ先・HEAD・本文と題・MVV のバージョン）と結論
    （判定の値か判定できなかった種類・省くか・保留・当たらない判定）から作る。理由の文は入れない。"""
    pull, verdict, stopped = where["pull"], outcome["verdict"], outcome.get("stopped_by")
    concluded = verdict.get("verdict") if isinstance(verdict, Mapping) else stopped and stopped["kind"]
    held = [outcome["gate"], hub.repo, number, pull.base_ref, pull.head_sha, pull.body, getattr(pull, "title", "")]
    held += [where["version"], concluded, outcome["skip"], outcome["holds"]]
    if isinstance(verdict, Mapping) and verdict.get(EXEMPT_KEY):
        held += [verdict[EXEMPT_KEY], verdict[EXEMPT_COMMIT_KEY]]  # 当たらない判定はコメントに載るので、違えば新しいコメントにする
    return hashlib.sha256(json.dumps(held, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def _is_note(body: str) -> bool:
    """コメントの本文が判定の記録か（最後の行が識別子の行か。引用しただけのコメントは当たらない）。"""
    return body.rstrip().rpartition("\n")[2].startswith(NOTE_MARK)


def _masked_note(body: str, mask: Mask) -> str:
    """判定の記録の本文を `mask` で伏せる。最後の識別子の行は、後の判定が探すので変えない。"""
    text, mark, rest = body.rpartition(NOTE_MARK)
    return mask([text])[0] + mark + rest


def _posted_note(hub: GitHub, number: int, marker: str, mask: Optional[Mask]) -> Optional[str]:
    """識別子の行 `marker` を持つ、token の利用者と同じアカウントが書いた、編集されていない判定のコメントの URL。無ければ None。

    利用者は判定のコメントがあるときだけ読む。`mask` が None なら、見つけたページで読むのをやめる。`mask` があれば全ページを読み、
    伏せる値が残る判定のコメントを、識別子によらず伏せた本文へ置き換える（`_replaced`）。前の head への判定にも値は残るためである。
    """
    found: Optional[str] = None
    leaking: list[tuple[Authored, str]] = []
    for page in hub.comment_pages(number):
        for c in page:
            if c.edited or not _is_note(c.body) or not merge_approval.same_writer(c, hub.viewer()):
                continue
            clean = c.body if mask is None else _masked_note(c.body, mask)
            if clean != c.body:
                leaking.append((c, clean))
            elif found is None and marker in c.body:
                found = c.url
        if found is not None and mask is None:
            return found
    for c, clean in leaking:
        url = _replaced(hub, number, c, clean)
        if found is None and marker in clean:
            found = url
    return found


def _replaced(hub: GitHub, number: int, old: Authored, body: str) -> str:
    """判定のコメント `old` を、伏せた本文 `body` の新しいコメントへ置き換え、その URL を返す。

    本文の更新では、GitHub の編集の履歴から伏せる前の本文を読めるので、投稿し直してから元を消す（先に消すと、投稿の失敗で記録を失う）。
    """
    url = post_note(hub, number, body).url
    hub.delete_comment(old.comment_id)
    return url


def has_gate(mode: Any, gate_name: str) -> bool:
    """モード `mode` の定義が承認ゲート `gate_name` のステップを持つか（定義の無いモードは持たない）。"""
    if mode not in definition.modes():
        return False
    return any(st.kind == "gate" and st.gate == gate_name for st in definition.load_definition(str(mode)).steps())


def gate(
    root: Path,
    gate_name: str,
    inputs: Mapping[str, Any],
    hub: OpenHub,
    ask: Ask = llm.ask,
    warnings: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """承認ゲートの直前の MVV 判定を打ち、出力 `mvv_gate` の値を返す（`mm.gate_outcome`）。進め方によらず判定を打つ（#3959）。

    判定のステップはモードを問わず流れ（工程の出力 `mvv_gate` をどのモードでもそろえる）、承認ゲートを持たないモードでは判定しない。
    入力 `reviewed` があれば、そのリポジトリを指すリモートを使う（無ければ判定を打てないとして人へ問う）。レビューの後に
    PR が変わっていれば `StaleReview` を上げる。PR を読む前の失敗だけをここで受け、判定を持たない結果にする（PR を読んだ後の失敗は `_judged` が受ける）。
    MVV 判定の記録に読めない行があれば `warnings` へ足す。`inputs` の `NO_SKIP` が真なら、承認でない回答が残る工程の
    判定として省かない（#4520）。判定する PR が入力の `EXPECT_PR` と違えば `OtherPull`。
    """
    if not has_gate(inputs.get("mode"), gate_name):
        return mm.stop_outcome(gate_name, "no_gate", [f"モード {inputs.get('mode')} は承認ゲート {gate_name} を持たない"])
    try:
        remote = Git(root).remote()
        reviewed = _reviewed_input(gate_name, inputs)
        slug = None
        if reviewed is not None:
            remote, slug = remote_of_repo(root, remote, str(reviewed["repo"]))
        if not mvv_declared_locally(root, remote):
            # MVV を導入していないリポジトリは、GitHub にも取得にも出ずに検査 1 と同じ理由で止める（PR を読まないので pr・head は無い）
            return mm.stop_outcome(gate_name, "mvv_unapproved", [NO_DECL])
        return _judged((root, remote, slug), gate_name, inputs, hub, ask, [] if warnings is None else warnings)
    except (GateError, GitError, GitHubError, identity.IdentityError, OSError) as exc:
        why = ["MVV 判定を打てない: " + failure_text("no_pr", exc, {"root": root, "gate": gate_name})]
        return mm.stop_outcome(gate_name, "no_pr", why)
