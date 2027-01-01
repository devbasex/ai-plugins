"""ブランチ戦略の設定（`.ndf/project.json` のセクション `branch_strategy`）の値の読み口。

スキーマの検査と、ファイル・コミットからの読み取りは `ndf.core.branch_strategy` が持つ。hook も読むので、標準ライブラリと `identity` だけを使う。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from ndf import identity

SECTION = identity.BRANCH_STRATEGY_SECTION
PR_KINDS = ("sprint", "doc", "release")
# 承認の対象（`approval.target`）のうち、本番ブランチへ入れる変更の PR そのもの。ほかは版上げの PR
PRODUCTION_PR = "production_pr"
# 環境の定義を持つキー（#5465）
ENVIRONMENTS = "deploy_environments"
# リリース方式を持つキー
RELEASE_STRATEGY = "release_strategy"


@dataclass(frozen=True)
class Strategy:
    """スキーマを通ったセクション（不変の値として扱う。`section` を書き換えない）。"""

    section: dict

    @property
    def release_strategy(self) -> str:
        return self.section[RELEASE_STRATEGY]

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
    def approval_paths(self) -> tuple[str, ...]:
        """承認の要る所のパターン（`approval.required_paths`。無ければ空で、どの PR も当たらない。#7958）。"""
        approval = self.section["approval"]
        return tuple(approval["required_paths"]) if "required_paths" in approval else ()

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
