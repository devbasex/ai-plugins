"""ブランチ戦略の設定を読む部品（#3672・#3681）。

設定は `.ndf/project.json` のセクション `branch_strategy` の 1 か所にあり、解析の `ndf project branch-strategy` だけが
作る・更新する・消す。工程の部品（worktree の用意・スプリント・リリース・マージ）はこの部品だけを読む。

- `.ndf/project.json` に無くした項目が残れば止まり、位置と `ndf settings migrate` を理由に出す（#4882。`contracts.settings_renames`）
- セクションが無い・スキーマ（`$defs/BranchStrategy`）に落ちるときは止まる。既定値へ倒さない（I3）
- 組み合わせの規則 R3〜R15 はスキーマの `allOf` が持つ。値の等しさを比べる R1 と、環境の名前の参照を比べる R11（#5465）は
  JSON Schema で書けないので `validate` が同じ番号で確かめる

スキーマの SSOT はコントラクト（`contracts/schemas/ndf-settings/project.schema.json`）である。
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional

from jsonschema import Draft202012Validator

from ndf import contracts, identity
from ndf.adapters.git import Git, GitError
from ndf.contracts import settings_renames
from ndf.core.canonical_digest import canonical_json as canonical_json
from ndf.core.canonical_digest import sha256_of
from ndf.core import json_pointer

SECTION = identity.BRANCH_STRATEGY_SECTION
# 利用先のリポジトリの設定の保存先（`.ndf`）
DECL_DIR = identity.FIXED_WORDS["ndf_settings_dir"]
PROJECT = f"{DECL_DIR}/project.json"
# 設定の保存先の下のファイルの名前（コミットの中身を読む口が引く）
PROJECT_FILE = PROJECT.rpartition("/")[2]
# 作成・測定のサブコマンド（停止理由の文に載せる）
COMMAND = "ndf project branch-strategy"
SCHEMA = contracts.schema_path("ndf-settings/project")
DEF = "BranchStrategy"
PR_KINDS = ("sprint", "doc", "release")
# 承認の対象（`approval.target`）のうち、本番ブランチへ入れる変更の PR そのもの。ほかは版上げの PR
PRODUCTION_PR = "production_pr"
# リリースブランチの名前の書式の既定（設定 `release.branch` が無いとき。`{version}` を置き換える）。`domains/release` の名前の
# 書式と、並列開発の耐久ワークフローが版上げの PR を見つける口（`progress/plan/release_ports.py`）が読む
RELEASE_BRANCH_DEFAULT = "release/v{version}"
# 名前の書式の置き換えの語（`{plugin}` は単位の名前）
VERSION_SLOT, PLUGIN_SLOT = "{version}", "{plugin}"
# 停止理由の区分（`contracts/facts/exit-codes.json` の id）
PRECONDITION, UNREADABLE, VIOLATION = "precondition", "unreadable", "failed"
# 環境の定義を持つキー（#5465）
ENVIRONMENTS = "deploy_environments"
# 早送りのマージのコミットの trailer（書く側は release の land、読む側は project の測定）
TRAILER_PR, TRAILER_HEAD, TRAILER_TIP = "NDF-Landed-PR", "NDF-Approved-Head", "NDF-Tip"


class StrategyError(contracts.ContractError):
    """設定を読めない・使えない。`reason` は利用者へ出す文、`exit_id` は終了コードの区分の id。"""

    def __init__(self, reason: str, exit_id: str = PRECONDITION) -> None:
        super().__init__(reason)
        self.reason = reason
        self.exit_id = exit_id


@dataclass(frozen=True)
class Strategy:
    """スキーマを通ったセクション（不変の値として扱う。`section` を書き換えない）。"""

    section: dict

    @property
    def release_strategy(self) -> str:
        return self.section["release_strategy"]

    @property
    def production(self) -> str:
        return self.section["branches"]["production"]

    @property
    def base(self) -> str:
        return self.section["branches"]["base"]

    @property
    def verify_branches(self) -> list[dict]:
        """検証ブランチ（`branches.verify`。無ければ空。書き換えない）。1 件は `branch` と、あれば `deploy`（workflow の名前か、
        結果を読む `command` の object）・`include_base`・`merge_actor`。"""
        branches = self.section["branches"]
        return branches["verify"] if "verify" in branches else []

    @property
    def environments(self) -> list[dict]:
        """環境（`deploy_environments`。無ければ空。書き換えない。#5465）。"""
        return self.section[ENVIRONMENTS] if ENVIRONMENTS in self.section else []

    def environments_of(self, branch: str) -> list[tuple[int, dict]]:
        """ブランチ `branch` へのマージが反映する環境の位置と 1 件のすべて。`channel` は `branches` の値へ置き換えて比べる。"""
        names = {"production": self.production, "base": self.base}
        return [(i, e) for i, e in enumerate(self.environments) if (e["branch"] if "branch" in e else names[e["channel"]]) == branch]

    def production_approval(self) -> Optional[bool]:
        """本番ブランチへのマージに人の承認が必要かの明示の設定。フェーズで決めるときは None（#6065）。

        ベースブランチと本番ブランチが別なら、本番へ入るのは版上げの PR で、必須の `approval` がその承認の設定なので、常に真
        （環境の `approval: false` と矛盾しても問う側に倒す）。同じなら `approval` はどのリポジトリにもあり意思を表さないので、
        本番ブランチの環境の `approval` だけを見る。1 つでも真なら真、すべてが偽なら偽、書いていない環境があれば None。"""
        if self.base != self.production:
            return True
        marks = [env.get("approval") for _, env in self.environments_of(self.production)]
        if True in marks:
            return True
        return False if marks and None not in marks else None

    @property
    def merge_actor(self) -> str:
        return self.section["merge"]["actor"]

    def merge_actor_into(self, branch: str) -> str:
        """`branch` への PR をマージする主体。検証ブランチの `merge_actor`、無ければ `merge.actor`（#7046）。"""
        row = next((v for v in self.verify_branches if v["branch"] == branch), {})
        return str(row["merge_actor"]) if "merge_actor" in row else self.merge_actor

    @property
    def merge_method(self) -> str:
        return self.section["merge"]["method"]

    @property
    def merge_commit(self) -> str:
        return self.section["merge"]["commit"]

    @property
    def merge_admin(self) -> Any:
        """`merge.admin` の値（真偽の判定は呼び手が `is True` で行う）。"""
        return self.section["merge"]["admin"]

    @property
    def approval_target(self) -> str:
        return self.section["approval"]["target"]

    @property
    def approval_via(self) -> str:
        return self.section["approval"]["via"]

    @property
    def approval_bots(self) -> tuple[str, ...]:
        """レビューの承認を数える bot の login（`approval.bots`。無ければ空で、bot の承認を数えない）。"""
        approval = self.section["approval"]
        return tuple(approval["bots"]) if "bots" in approval else ()

    @property
    def version_store(self) -> dict:
        """版数の保存先（`release.version_store`。書き換えない）。"""
        return self.section["release"]["version_store"]

    @property
    def ci_workflow(self) -> Optional[str]:
        """出すコミットのチェックの結果が足りないときに起動する、CI のワークフローのファイル名（`release.ci.workflow`。#7372）。"""
        release = self.section["release"]
        return release["ci"].get("workflow") if "ci" in release else None

    @property
    def ci_checks(self) -> list[str]:
        """必須のチェックに加えて、成功するまで出さないチェックの名前（`release.ci.checks`。#7372）。"""
        release = self.section["release"]
        return list(release["ci"]["checks"]) if "ci" in release and "checks" in release["ci"] else []

    @property
    def stable(self) -> Optional[dict]:
        """stable と dev の 2 つのリリースチャンネルを持つ形の、stable を出す条件（`release.stable`。#7451）。この形でなければ None。"""
        return self.section["release"].get("stable")

    @property
    def has_version_number(self) -> bool:
        """バージョン番号を持つか（版数の保存先の種類 `release.version_store.kind` が `none` でない。#4513）。"""
        return self.version_store.get("kind") != "none"

    @property
    def version_form(self) -> str:
        """バージョンの形（`release.version_form`。無ければ `semver`。#6422）。"""
        release = self.section["release"]
        return str(release["version_form"]) if "version_form" in release else "semver"

    @property
    def release_plugin(self) -> Optional[str]:
        """版数を持つプラグインの名前（`release.plugin`。無ければ None）。"""
        return self.section["release"].get("plugin")

    def sprint_start_ref(self) -> str:
        """スプリントブランチを切る元のブランチの名前（スプリントの起点）。"""
        return self.base if self.section["sprint"]["start"] == "base" else self.production

    def pr_target(self, kind: str, sprint_branch: Optional[str] = None, integrated: bool = False) -> str:
        """PR の種類（`sprint`・`doc`・`release`）ごとのマージ先のブランチ名。

        `sprint` はスプリントの PR（ベースブランチ。`trunk` ではベースブランチと本番ブランチが同じ）、`release` は
        版上げの PR（本番ブランチ）。`doc` は設計 PR と確定仕様化の PR で、`sprint.doc_prs` が `base` ならベースブランチ、
        `sprint` ならスプリントブランチ（`sprint_branch` に渡す。渡さなければ ValueError）。
        `integrated` はスプリントのマージを終えた後の PR（確定仕様化）。`trunk` ではスプリントブランチが本番へ入った後
        なので、スプリントの PR と同じマージ先にする。
        """
        if kind not in PR_KINDS:
            raise ValueError(f"PR の種類は {'・'.join(PR_KINDS)} のどれか: {kind!r}")
        if kind == "release":
            return self.production
        if integrated and self.release_strategy == "trunk":
            return self.base
        if kind == "doc" and self.section["sprint"]["doc_prs"] == "sprint":
            if not sprint_branch:
                raise ValueError("doc_prs が sprint の設定では、設計 PR のマージ先にスプリントブランチを渡す")
            return sprint_branch
        return self.base


def without_version_number(read: Callable[[], Strategy]) -> bool:
    """`read` が返す設定のリポジトリがバージョン番号を持たないか（`Strategy.has_version_number` の否定）。
    設定が無いか読めなければ偽（バージョン番号を持つリポジトリとして確かめる）。"""
    try:
        return not read().has_version_number
    except StrategyError:  # noqa: NDF401 利用者の入力: 設定の無いリポジトリは今のとおりバージョン番号を持つリポジトリとして確かめる
        return False


@contracts.cached_reader
def _schema() -> tuple[dict, Draft202012Validator]:
    """project のスキーマの全体と、`$defs/BranchStrategy` の検証器（1 プロセスに 1 回だけ読む）。"""
    try:
        root = contracts.load_json(SCHEMA)
    except contracts.ContractError as exc:
        raise StrategyError(str(exc), UNREADABLE) from None
    if not isinstance(root.get("$defs"), dict) or DEF not in root["$defs"]:
        raise StrategyError(f"{SCHEMA}: $defs/{DEF} が無い", UNREADABLE)
    return root, Draft202012Validator({"$schema": root.get("$schema"), "$defs": root["$defs"], "$ref": f"#/$defs/{DEF}"})


def _rule_of(schema_path: list, root: dict) -> str:
    """jsonschema の誤りの位置から、落ちた規則（`allOf` の行の title）を引く。行の外なら `shape`。"""
    for i, tok in enumerate(schema_path):
        if tok == "allOf" and i + 1 < len(schema_path):
            row = root["$defs"][DEF]["allOf"][schema_path[i + 1]]
            return row["title"] if "title" in row else "shape"
    return "shape"


def _r1_failed(section: Any) -> bool:
    """R1: `trunk` のときだけベースブランチと本番ブランチが同じ。"""
    if not isinstance(section, dict) or "release_strategy" not in section:
        return False
    branches = section["branches"] if isinstance(section.get("branches"), dict) else {}
    same = branches.get("base") is not None and branches.get("base") == branches.get("production")
    return (section["release_strategy"] == "trunk") != same


def _r11_failed(section: Any) -> list[str]:
    """R11: 環境の名前は重複せず、`release.deliveries[].environment` は定義した環境の名前を指す。落ちたキーの位置を返す。"""
    if not isinstance(section, dict):
        return []
    envs = section[ENVIRONMENTS] if isinstance(section.get(ENVIRONMENTS), list) else []
    names = [e.get("name") for e in envs if isinstance(e, dict)]
    failed = [f"/{ENVIRONMENTS}/{i}/name" for i, n in enumerate(names) if n in names[:i]]
    release = section["release"] if isinstance(section.get("release"), dict) else {}
    rows = release["deliveries"] if isinstance(release.get("deliveries"), list) else []
    for i, row in enumerate(rows):
        ref = row.get("environment") if isinstance(row, dict) else None
        if ref is not None and ref not in names:
            failed.append(f"/release/deliveries/{i}/environment")
    return failed


def validate(section: Any) -> list[dict]:
    """セクションをスキーマで検査し、落ちた規則とキーの位置（`{"rule", "pointer"}`）を返す。空なら通った。"""
    root, validator = _schema()
    failed: list[dict] = []
    seen = set()
    for err in validator.iter_errors(section):
        key = (_rule_of(list(err.absolute_schema_path), root), json_pointer.join(err.absolute_path))
        if key not in seen:
            seen.add(key)
            failed.append({"rule": key[0], "pointer": key[1]})
    if _r1_failed(section):
        failed.append({"rule": "R1", "pointer": "/branches"})
    failed += [{"rule": "R11", "pointer": p} for p in _r11_failed(section)]
    return sorted(failed, key=lambda f: (f["rule"], f["pointer"]))


def _read_files(read: Callable[[str], Optional[str]]) -> dict[str, dict]:
    text = read(PROJECT_FILE)
    if text is None:
        return {}
    try:
        return {"project": json.loads(text)}
    except ValueError as exc:
        raise StrategyError(f"`{PROJECT}` を JSON として読めない（{exc}）", UNREADABLE) from None


def _check_files(files: dict[str, dict], root: Path, committed: bool = False) -> Strategy:
    """読んだ設定の中身を検査して型にする。`root` は移行のコマンドの文に載せるリポジトリの根。

    `committed` はコミット済みの設定（マージ先のブランチなど）を読むとき真にする。その場で消す項目（読み手が無い）だけは
    止めずに除いて読む。項目を消す変更の Pull Request の検査が、まだ項目を持つマージ先の設定を読めずに落ちないため（#3881）。
    作業場所の設定は従来どおり止め、`ndf settings migrate` へ案内する。"""
    project = files.get("project")
    if not isinstance(project, dict) or SECTION not in project:
        command = COMMAND
        raise StrategyError(
            f"`{PROJECT}` にセクション `{SECTION}` がありません。`{command} init --kind <種類>`"
            f"（既存のリポジトリは `{command} measure`）で作ってください"
        )
    if committed:
        project = settings_renames.without_dropped("project", project)
    removed = settings_renames.old_keys_detail("project", project, root)
    if removed:  # スキーマの検証の前に見る（何を打てばよいかを理由にする）
        raise StrategyError(removed)
    failed = validate(project[SECTION])
    if failed:
        where = "、".join(f"{f['rule']} `{f['pointer'] or '/'}`" for f in failed)
        raise StrategyError(f"`{PROJECT}` の `{SECTION}` がスキーマに落ちる: {where}", VIOLATION)
    return Strategy(project[SECTION])


def of_project(project: Mapping[str, Any]) -> Strategy:
    """読み込み済みの `.ndf/project.json` の中身のセクションを、`load` と同じ検査で型にする（ファイルを読まない。#3908）。"""
    return _check_files({"project": dict(project)}, Path("."))


def load(root: Path) -> Strategy:
    """メインディレクトリのセクションを読み、無くした項目とスキーマで検査して型にする（I1・I3）。"""
    ndf = Path(root) / DECL_DIR

    def read(name: str) -> Optional[str]:
        path = ndf / name
        try:
            return path.read_text(encoding="utf-8") if path.is_file() else None
        except (OSError, UnicodeDecodeError) as exc:
            raise StrategyError(f"`{DECL_DIR}/{name}` を読めない（{exc}）", UNREADABLE) from None

    return _check_files(_read_files(read), Path(root))


def project_phase(project: Mapping[str, Any]) -> Optional[str]:
    """読み込み済みの `.ndf/project.json` の中身の `phase`。無ければ None。スキーマの enum の外の値も None。"""
    value = project.get("phase")
    return value if value in _schema_phases() else None


def _schema_phases() -> list:
    return _schema()[0]["properties"]["phase"]["enum"]


def load_at_ref(root: Path, ref: str, git: Optional[Git] = None) -> Strategy:
    """指定したブランチのセクションを `git show <ref>:.ndf/<file>` で読み、`load` と同じ検査をする。"""
    g = git or Git(cwd=Path(root))
    try:
        if g.attempt("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode != 0:
            raise StrategyError(f"ref `{ref}` がありません。取得してから打ち直してください")

        def read(name: str) -> Optional[str]:
            done = g.attempt("show", f"{ref}:{DECL_DIR}/{name}")
            return done.stdout if done.returncode == 0 else None

        return _check_files(_read_files(read), Path(root), committed=True)
    except GitError as exc:
        raise StrategyError(f"ref `{ref}` の設定を読めない（{exc}）", UNREADABLE) from None


def load_at_commit(git: Git, commit: str) -> Strategy:
    """コミット `commit` の `.ndf/` の設定を git を 1 回だけ起動して読み（`cat-file --batch`）、`load` と同じ検査をする。

    `load_at_ref` と同じく無くした項目・トップレベルの形・スキーマを検査する。ref の有無は確かめないので、解決済みのコミットに使う。"""
    return load_at_commits(git, commit)[0]


def config_paths(commit: str) -> list[str]:
    """コミット（かツリー）`commit` の `.ndf/` の設定のファイルを `cat-file --batch` で読む名前。"""
    return [f"{commit}:{PROJECT}"]


def load_at_commits(git: Git, *commits: str) -> list[Strategy]:
    """複数のコミットの設定を、git を 1 回だけ起動して読む（`load_at_commit` と同じ検査。`commits` の順）。"""
    try:
        got = git.blobs(*(path for commit in commits for path in config_paths(commit)))
    except GitError as exc:
        raise StrategyError(f"`{', '.join(commits)}` の設定を読めない（{exc}）", UNREADABLE) from None
    width = len(config_paths(""))
    return [load_from_blobs(got[i * width : (i + 1) * width], commit, git.cwd) for i, commit in enumerate(commits)]


def load_from_blobs(blobs: list[Optional[bytes]], commit: str, cwd: Optional[Path]) -> Strategy:
    """`config_paths(commit)` の順に読んだ blob（無ければ None）から設定を作り、`load` と同じ検査をする。git を起動しない。"""
    found = dict(zip((PROJECT_FILE,), blobs))

    def read(name: str) -> Optional[str]:
        blob = found[name]
        if blob is None:
            return None
        try:
            return blob.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise StrategyError(f"`{commit}` の `{DECL_DIR}/{name}` を読めない（{exc}）", UNREADABLE) from None

    return _check_files(_read_files(read), cwd if cwd is not None else Path("."), committed=True)


def get(strategy: Strategy, pointer: str) -> Any:
    """セクションの中の 1 つの値を JSON Pointer で引く。無ければ StrategyError。"""
    if pointer and not pointer.startswith("/"):
        raise StrategyError(f"`{pointer}` は JSON Pointer ではありません（`/` で始める）", UNREADABLE)
    found, value = json_pointer.resolve(strategy.section, pointer)
    if not found:
        raise StrategyError(f"`{pointer}` はセクションにありません", UNREADABLE)
    return value


def digest_of(value: Any) -> str:
    """正規化した JSON の SHA-256（計画のハッシュとスナップショットのハッシュ）。"""
    return sha256_of(value)


def snapshot(strategy: Strategy, source: str) -> dict:
    """スプリントの開始時にスナップショットとして書くセクションの全体（決定 9）。`digest` は正規化した JSON の SHA-256。"""
    section = copy.deepcopy(strategy.section)
    return {"source": source, "digest": digest_of(section), "section": section}


def _leaves(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict) and value:
        out: dict[str, Any] = {}
        for k, v in value.items():
            out.update(_leaves(v, f"{prefix}/{json_pointer.escape(k)}"))
        return out
    return {prefix: value}


def snapshot_diff(snap: dict, now: Strategy) -> list[str]:
    """スナップショットと今のセクションの違うキーの位置を昇順で並べる（I13）。同じなら空。"""
    a, b = _leaves(snap["section"]), _leaves(now.section)

    def differs(key: str) -> bool:
        return key not in a or key not in b or canonical_json(a[key]) != canonical_json(b[key])

    return sorted(k for k in set(a) | set(b) if differs(k))


# まとめたリリース（未マージのスプリントの PR を本番ブランチへ入れて組む。#5119）の、設定と名前から決める判断。
# 組み立ての耐久ワークフロー（`progress`）と `domains.release`（組み立て・投入）が同じ規則を読むので、ここに置く。
# まとめの PR（上げるユニットの無いまとめたリリースの承認の対象。#5119）のブランチ名。番号は小さい順に `-` でつなぐ（設定では変えない）
BUNDLE_BRANCH = "release/bundle-{numbers}"
_BUNDLE = re.compile(r"release/bundle-(?P<numbers>[1-9][0-9]*(?:-[1-9][0-9]*)*)")


class Route(NamedTuple):
    """版上げの経路。`release_pr` が偽なら版上げの PR を作らない。`bump` が偽なら版数・タグ・Release を作らない。"""

    release_pr: bool
    bump: bool
    source: str | None
    target: str
    sync: bool
    collects_units: bool = False


def route_of(strategy: Strategy) -> Route:
    """設定から版上げの経路を決める。"""
    sec = strategy.section
    rs = sec["release_strategy"]
    prod, base = strategy.production, strategy.base
    versioned = sec["release"]["version_store"]["kind"] != "none"
    if strategy.approval_target == PRODUCTION_PR:
        return Route(False, False, None, prod, False)
    if rs == "merge_base_branch":
        return Route(True, versioned, base, prod, True)
    if rs == "release_branch":
        return Route(True, True, prod, prod, True, collects_units=True)
    return Route(True, True, prod, prod, False)


def bundle_unsupported(strategy: Strategy) -> Optional[str]:
    """設定がまとめたリリース（未マージのスプリントの PR を本番ブランチへ入れて組む。#5119）の対象でなければ理由の文、対象なら None。

    対象は、範囲の種類が `trunk`（版上げの PR の起点が本番ブランチ）で、`merge.commit` が `merge` で、バージョン番号を持つ設定である。
    `squash`・`rebase` は GitHub のマージコミットの件名（含む PR を数える元）を作らず、バージョン番号の無い設定は版上げの PR を作らない。"""
    route = route_of(strategy)
    if not route.release_pr or route.collects_units or (route.source == strategy.base and strategy.base != strategy.production):
        return f"リリース方式 {strategy.release_strategy} は、範囲の種類が trunk でない（未マージのスプリントの PR を入れて組むのは trunk だけ）"
    if strategy.merge_commit != "merge":
        return f"merge.commit が {strategy.merge_commit} で、merge でない（スプリントの PR のマージコミットの件名から含む PR を数える）"
    if not strategy.has_version_number:
        return "バージョン番号を持たない設定（version_store が none）は、版上げの PR もまとめの PR も作らない"
    return None


def bundle_branch(numbers: Iterable[int]) -> str:
    """まとめの PR のブランチ名（番号を小さい順に `-` でつなぐ）。番号が空なら `ValueError`。"""
    found = sorted(set(numbers))
    if not found:
        raise ValueError("まとめの PR のブランチ名には 1 つ以上の PR の番号が必要")
    return BUNDLE_BRANCH.format(numbers="-".join(str(n) for n in found))


def is_bundle_branch(name: str) -> bool:
    """ブランチ名がまとめの PR の書式か。"""
    return _BUNDLE.fullmatch(name) is not None
