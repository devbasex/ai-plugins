"""まとめの PR（上げる単位が無いまとめたリリースの承認の対象。#5119）が、入った後の本番ブランチの版数を変えないことを、マージの前に確かめる。

まとめの PR は版数を変えない PR である。ただし、それはブランチ名では保証されない。公開（`tagging.publish`）は、版数をファイルに持つ
保存先では PR の名前を見ず、マージのコミットとその第 1 親で保存先のすべての単位の版数を、マージの後の設定と登録で比べて、変わっていれば
タグと GitHub Release を作る。確かめを置かなければ、リリース記録の無いタグが出る。

そこで、実際のマージ結果（本番ブランチの先頭と PR の HEAD をメモリの上でマージしたツリー。`git_merge.merged_tree`）の設定と登録から保存先と単位を作り、
公開と同じ `tagging.versions_changed` で、本番ブランチの先頭と比べる。作業場所も index も変えず、GitHub の API も呼ばない。
"""

from __future__ import annotations

from typing import Optional

from ndf.adapters import git as git_mod
from ndf.adapters import git_merge
from ndf.adapters.github import Pull
from ndf.core import branch_strategy
from ndf.domains.release import plugins, pull_pins, tagging
from ndf.domains.release import version_store as store_mod

# `direct` のまとめの PR を入れられないときの理由（GitHub のマージの API は PR の HEAD しか確かめず、マージ先の先頭を確かめられない）
DIRECT_REFUSAL = (
    "マージ先が direct で、確かめの後に本番ブランチが進んでもマージを止められない（head が本番ブランチの先頭を含まない場合も同じ）。"
    "merge.method を strict か merge-queue にするか、組み立て直す"
)


def drift_refusal(
    repo: str, repo_git: Optional[git_mod.Git], remote: Optional[str], production: str, pull: Pull, tip: Optional[str]
) -> Optional[str]:
    """まとめの PR `pull` が版数を変えるか、確かめられなければ、拒む理由の文。通れば None。

    `tip` は `_gate` が読んだ本番ブランチの先頭、`remote` は設定のリモート名（`origin` を決め打ちしない）。設定のリモートから本番ブランチと
    PR の HEAD を 1 回の取得で読み、取得した SHA が `pull.head_sha` と `tip` と違えば打ち直す。"""
    number = pull.number
    if tip is None or repo_git is None or remote is None:
        return "まとめの PR の版数を確かめる作業場所か本番ブランチの先頭が無く、確かめられない"
    head = pull.head_sha
    done = repo_git.fetch_reported(remote, f"{git_mod.HEADS}{production}", f"refs/pull/{number}/head")
    if done.returncode != 0:
        return f"{remote} から本番ブランチと PR の先頭を取得できない（Git は 2.41 以降が要る）: {git_mod.mask_urls(done.stderr.strip())}"
    got = pull_pins.fetched_shas(done.stdout)
    if got != [tip, head]:
        return f"#{number} の HEAD か本番ブランチが確かめの間に動いた（取得 {[s[:12] for s in got]}、確かめた {[tip[:12], head[:12]]}）。打ち直す"
    try:
        tree, conflicted = git_merge.merged_tree(repo_git, tip, head)
        if conflicted:
            return f"まとめの PR が本番ブランチと衝突する（{', '.join(conflicted)}）。組み立て直す"
        drift = tagging.bundle_drift(repo_git, repo, tip, tree)
    except (git_mod.GitError, branch_strategy.StrategyError, store_mod.StoreError, plugins.PluginsError) as exc:
        return f"まとめの PR が版数を変えないことを確かめられない: {exc}"
    if drift:
        changed = ", ".join(f"{unit.name}: {version}" for unit, version in drift)
        return f"まとめの PR が版数を変えている（{changed}）。版数の変更はスプリントの PR から外し、組み立て直す"
    return None
