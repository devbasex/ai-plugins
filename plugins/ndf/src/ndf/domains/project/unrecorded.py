"""解析の記録が無いリポジトリでの、設定（`.ndf/project.json`）の新しさの判定（#7428）。

解析の記録は git に載らないので、取り出したばかりのリポジトリには無い。代わりに次の 2 つを読んで決める。

- 設定が名指しするもの（CI のジョブ・compose のファイル・テストの場所・ブランチ）が、今のリポジトリにあるか
- 設定の今の値がコミットされた時点（基準のコミット）から、設定の元になる入力がどう変わったか

合わない所を示せるときだけ `stale`、入力が変わっていないか設定に関わらない変化だけなら `fresh`、どちらとも言えなければ `unknown` にする。
GitHub は呼ばず、ファイルを書かない。
"""

from __future__ import annotations

import fnmatch
import json
import time
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ruamel.yaml import YAML

from ndf.adapters import git
from ndf.contracts import limits
from ndf.core.json_pointer import value_of
from ndf.domains.project import analysis_record, check, measure_repo, write
from ndf.domains.project.items import obj, seq, value_digest
from ndf.domains.project.protect import workflow_doc
from ndf.domains.records import files

# 測定が中身を読まないデプロイの定義。変わっても設定に響くかを決められない
UNMEASURED = ("amplify.yml", "samconfig.toml", "buildspec.yml", "appspec.yml")


class Findings(NamedTuple):
    """`stale` は設定に合わない所、`unsure` は合うか決められない所（どちらも理由の文）。"""

    stale: list[str]
    unsure: list[str]


def judge_unrecorded(root: Path, force: bool) -> check.Judged:
    """`check.judge` の判定。解析の記録が無くて決まらないときだけ、Git の履歴と設定の中身から決める。"""
    got = check.judge(root, force)
    if got.kind != check.UNKNOWN:
        return got
    dirs = check.repo_dirs(root)
    try:
        return _judge_by_history(dirs.top, obj(check.load(dirs.main)))
    except measure_repo.TimeUp:
        return check.Judged(check.UNKNOWN, [*got.reasons, "時間切れ"])
    except git.GitError as exc:
        raise check.CheckError(str(exc)) from exc


def _judge_by_history(repo: git.Git, decl: dict[str, Any]) -> check.Judged:
    deadline = time.monotonic() + limits.seconds("project.measure")
    now = measure_repo.Tree(repo.workdir(), deadline)
    found = _lost_references(now, decl)
    branches = _branches(repo, now.remote, decl)
    base, doubt = _baseline(repo, decl)
    drift = _drift(repo, measure_repo.Tree(now.root, deadline, base), now, decl) if base is not None else Findings([], [])
    stale = found + branches.stale + drift.stale
    unsure = branches.unsure + ([doubt] if doubt else []) + drift.unsure
    inputs = len(check.inputs(repo, now.files))
    if stale:
        return check.Judged(check.STALE, stale, inputs)
    if unsure:
        return check.Judged(check.UNKNOWN, unsure, inputs)
    return check.Judged(check.FRESH, [], inputs)


def _has_path(tree: measure_repo.Tree, path: str) -> bool:
    """追跡ファイルか、その上のディレクトリか、glob に当たるものがあるか。"""
    name = path.removeprefix("./").rstrip("/")
    return name in ("", ".") or any(p == name or p.startswith(f"{name}/") or fnmatch.fnmatchcase(p, name) for p in tree.files)


def _jobs(tree: measure_repo.Tree, path: str) -> dict[str, Any]:
    """ワークフローのジョブの ID → 名前（無ければ None）。読めなければ空。"""
    return {str(k): obj(v).get("name") for k, v in obj(workflow_doc(YAML(typ="safe"), tree.text(path)).get("jobs")).items()}


def _has_job(tree: measure_repo.Tree, ref: str) -> bool:
    """`<ワークフロー>#<ジョブの ID か名前>` のジョブがあるか。ワークフローを読めなければ、あるものとして扱う。"""
    path, _, job = ref.partition("#")
    if path not in tree.files:
        return False
    jobs = _jobs(tree, path)
    return not job or not jobs or job in jobs or job in jobs.values()


def _lost_references(tree: measure_repo.Tree, decl: dict[str, Any]) -> list[str]:
    """テストの設定が名指しするもののうち、今のリポジトリに無いもの。"""
    out: list[str] = []
    for suite in seq(value_of(decl, "/test/suites")):
        where = f"合わない項目: test（{suite['name']}）"
        out += [f"{where} の CI のジョブが無い: {j}" for j in seq(suite.get("ci_jobs")) if not _has_job(tree, j)]
        # 一部だけ無い場所は、例外を置くときだけ作るディレクトリなどがあるので、合わないとは決めない
        paths = seq(suite.get("paths"))
        if paths and not any(_has_path(tree, p) for p in paths):
            out.append(f"{where} のテストの場所が無い: {'・'.join(paths)}")
        composes = seq(value_of(suite, "/container/compose_files"))
        out += [f"{where} の compose のファイルが無い: {p}" for p in composes if not _has_path(tree, p)]
    return out


def _branches(repo: git.Git, remote: str, decl: dict[str, Any]) -> Findings:
    """設定のブランチのうちリモートの参照に無いもの。全部のブランチを取得する clone でなければ、無いとは決めない。"""
    declared = check.declared_branches(decl)
    present = check.branch_state(repo, declared, remote)["present"]
    lost = [b for b in dict.fromkeys(declared) if b not in present]
    if not lost:
        return Findings([], [])
    refspecs = repo.attempt("config", "--get-all", f"remote.{remote}.fetch").stdout.split()
    whole = any("refs/heads/*:" in r for r in refspecs) and not _shallow_commits(repo)
    if whole:
        return Findings([f"合わない項目: branch_strategy のブランチがリモートに無い: {b}" for b in lost], [])
    return Findings(
        [], [f"branch_strategy のブランチが手元の参照に無い（一部のブランチだけの clone か、リモートが無い）: {b}" for b in lost]
    )


def _shallow_commits(repo: git.Git) -> list[str]:
    """浅い clone の履歴の切れ目のコミット。浅くなければ空。"""
    path = Path(repo.workdir()) / repo.run("rev-parse", "--git-path", "shallow").strip()
    return path.read_text(encoding="utf-8").split() if path.is_file() else []


def _analyzed_digest(doc: Any) -> str:
    """解析が決める項目の値と、解析の書いた値の指紋の指紋。人だけが書く項目の変更では変わらない。"""
    return value_digest([*(obj(doc).get(k) for k in write.ITEM_KEYS), analysis_record.written_digests(doc)])


def _settings_of(entry: Optional[tuple[str, Any]]) -> Any:
    try:
        return json.loads(entry[1]) if entry is not None else None
    except ValueError:  # noqa: NDF401 ファイル: 過去のコミットの読めない設定は、今の値と違うものとして扱う
        return None


def _baseline(repo: git.Git, decl: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """(基準のコミット, 決められない理由)。基準は、設定の今の値が続いている範囲で最も古いコミット。
    浅い clone の切れ目に当たれば、そこからの変化は読めるが、その前の変化は分からないので両方を返す。"""
    if not analysis_record.written_digests(decl):
        return None, "解析が書いた設定ではない（analysis.written に指紋が無い）"
    name = files.relpath("project")
    log = repo.attempt("rev-list", "HEAD", "--", f":(top){name}")
    want, base = _analyzed_digest(decl), None
    with repo.object_reader() as read:
        for sha in log.stdout.split() if log.returncode == 0 else []:
            if _analyzed_digest(_settings_of(read(f"{sha}:{name}")[0])) != want:
                break
            base = sha
    if base is None:
        return None, f"今の {name} がコミットされていない"
    if base in _shallow_commits(repo):
        return base, "履歴が浅く、設定を書いた時点が分からない（git fetch --unshallow で履歴を取ると判定できる）"
    return base, None


def _test_view(tree: measure_repo.Tree, deps: dict[str, dict[str, str]]) -> dict[str, Any]:
    """テストの測定の結果。根拠の行の番号は、関係の無い行の増減で動くので外す。"""
    got = measure_repo.measure_test(tree, deps, measure_repo.compose_texts(tree))
    return {**got, "evidence": [{k: v for k, v in e.items() if k != "line"} for e in seq(got.get("evidence"))]}


def _may_affect(base: measure_repo.Tree, now: measure_repo.Tree, path: str) -> bool:
    """測定が中身を読まない入力 `path` の変化が、設定に響きうるか。ワークフローは、ジョブの並びとテストを走らせる行だけを見る。"""
    if not fnmatch.fnmatchcase(path, check.WORKFLOWS):
        return path.rsplit("/", 1)[-1] in UNMEASURED
    views = [(_jobs(t, path), [ln.strip() for ln in t.text(path).splitlines() if measure_repo.TEST_WORDS.search(ln)]) for t in (base, now)]
    return views[0] != views[1]


def _runners(view: dict[str, Any]) -> set[str]:
    return {r["runner"] for r in seq(value_of(view, "/candidates/runners"))}


def _services(view: dict[str, Any]) -> set[str]:
    return set(seq(value_of(view, "/candidates/compose_services")))


def _test_drift(before: dict[str, Any], after: dict[str, Any], decl: dict[str, Any]) -> list[str]:
    """基準からのテストの測定の変化のうち、設定に合わなくなったもの。"""
    suites = seq(value_of(decl, "/test/suites"))
    commands = " ".join(f"{s['runner']} {s['command']}" for s in suites)
    used = {value_of(s, "/container/service") for s in suites}
    old, new = _runners(before), _runners(after)
    return [
        *(f"合わない項目: test に足されたテストの実行器が無い: {r}" for r in sorted(new - old) if r not in commands),
        *(f"合わない項目: test の実行器がリポジトリから消えた: {r}" for r in sorted(old - new) if r in commands),
        *(f"合わない項目: test のコンテナのサービスが消えた: {s}" for s in sorted((_services(before) - _services(after)) & used)),
    ]


def _drift(repo: git.Git, base: measure_repo.Tree, now: measure_repo.Tree, decl: dict[str, Any]) -> Findings:
    """基準のコミットから今までの入力の変化が、設定に響くか。"""
    old_inputs = check.inputs(repo, base.files)
    changed = check.diff(old_inputs, check.inputs(repo, now.files))
    if not changed:
        return Findings([], [])
    kept = [old_inputs[p] for p in changed if p in old_inputs]
    if None in repo.blobs(*kept):
        return Findings([], ["設定を書いた時点の入力を読めない（一部のオブジェクトだけの clone）"])
    old_deps, new_deps = measure_repo.dependencies(base), measure_repo.dependencies(now)
    before, after = _test_view(base, old_deps), _test_view(now, new_deps)
    old_names, new_names = ({n for names in d.values() for n in names} for d in (old_deps, new_deps))
    libraries = {x["name"] for x in seq(value_of(decl, "/materials/seeds/libraries"))}
    stale = _test_drift(before, after, decl)
    stale += [f"合わない項目: materials のライブラリが依存から消えた: {n}" for n in sorted((old_names - new_names) & libraries)]
    moved = [
        *(["test"] if before != after else []),
        *(["materials"] if libraries and old_names != new_names else []),
    ]
    unsure = [f"入力が変わり、{k} が今も合うかを決められない（{'・'.join(changed)}）" for k in moved]
    unsure += [f"変わった入力が設定に響くかを決められない: {p}" for p in changed if _may_affect(base, now, p)]
    return Findings(stale, unsure)
