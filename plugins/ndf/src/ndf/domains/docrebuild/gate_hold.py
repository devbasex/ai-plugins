"""`ndf document-rebuild gate` が欠けで止まる前の、直しの保存（#5392 の決定 1 の手順 1〜6）。

順序はここだけが持ち、git の操作は `held_fix` が持つ。直しを作業場所の外（bundle）に残してから作業場所を進めるので、どこで止まっても
直しは失われない。import の向きは `gate` → このモジュールの一方向なので、引数の `run`（`gate.Run`）と `exc`（`gate.Incomplete`）の型は書かない。
"""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git
from ndf.contracts import result
from ndf.domains.docrebuild import drive, held_fix
from ndf.domains.records import mvv, reading

log = logging.getLogger(__name__)

Push = Callable[[Any, str], None]


@dataclass
class DocState:
    """設計 PR の文書の、worker の前と後の中身。報告との突き合わせ・変更の検出・直しの保存が、同じ中身と同じ検査の結果を使う。

    文書を git に読ませると clean フィルタが動き、Git LFS では中身が別のストアへ写る。そのため、公開前の検査を通すまでは、
    変換しない中身（`held_fix.read_docs`）だけで比べる。`docs` はパスから固定した head の blob で、`modes` はそのモード、`fixable` は直してよい文書である。
    `staged` は、worker の後のインデックスが固定した head と違う文書である（worker の前は `same_tree` が同じと確かめてある）。"""

    docs: Mapping[str, str] = field(default_factory=dict)
    modes: Mapping[str, str] = field(default_factory=dict)
    fixable: tuple[str, ...] = ()
    dirty: Mapping[str, Optional[str]] = field(default_factory=dict)
    before: held_fix.DocsRead = held_fix.NO_DOCS
    after: held_fix.DocsRead = held_fix.NO_DOCS
    staged: frozenset[str] = frozenset()
    _places: Optional[held_fix.Places] = None
    _checked: Optional[tuple[dict[str, str], Optional[held_fix.Hold]]] = None
    # 新しい識別子の検査が既知とする本文（`checked` が読む）と、最後に書いた確認の記録
    known: Sequence[str] = ()
    saved: Optional[held_fix.CheckRecord] = None

    def save(self, run: Any, rec: held_fix.CheckRecord) -> None:
        """確認の記録を書く。最後に書いたものと同じなら書かない。"""
        if rec != self.saved:
            held_fix.write_check_record(run.repo, rec)
            self.saved = rec

    def read_after(self, run: Any) -> None:
        """worker が終えた後の作業場所を読む。worker の前と同じディレクトリでなければ `Precondition`。"""
        self.after = held_fix.read_docs(run.args.cwd, self.docs, self.before.root)
        self.staged = held_fix.staged_docs(run.g, run.pr.head_sha, self.docs)

    def places(self, run: Any) -> held_fix.Places:
        """作業場所と git ディレクトリの中の場所。1 回の確認で 1 度だけ引く。"""
        if self._places is None:
            self._places = held_fix.find_places(run.g)
        return self._places

    def index_lines(self, paths: Sequence[str]) -> tuple[str, ...]:
        """`paths` に何もステージしていないときのインデックスの行。固定した head の tree を読んだ結果（`docs`・`modes`）から組む。"""
        return tuple(f"{self.modes[path]} {self.docs[path]} 0\t{path}" for path in paths)

    def originals(self, paths: Sequence[str]) -> tuple[str, ...]:
        """`paths` の、worker の前の状態の行（`CheckRecord.originals`）。"""
        return tuple(f"{self.before.state(path, len(self.docs[path]))}\t{path}" for path in paths)

    def readable(self) -> tuple[str, ...]:
        """直してよい文書のうち、worker の前に通常ファイルとして読めたもの。"""
        return tuple(path for path in self.fixable if isinstance(self.before.contents[path], bytes))

    def changed(self) -> list[str]:
        """worker の前と中身（変換しないもの）が違う文書。"""
        return [path for path in self.docs if self.before.contents[path] != self.after.contents[path]]

    def changed_beyond_contents(self) -> list[str]:
        """worker の前と、実行ビットかインデックスの行が違う文書。直してよいのは作業ファイルの中身だけなので、どの文書でも範囲の外に数える。"""
        return sorted(self.staged | (self.before.executable ^ self.after.executable))

    def current(self, path: str) -> bytes:
        """worker が終えた時点の中身。通常ファイルとして読めなければ `Precondition`。"""
        data = self.after.contents[path]
        if isinstance(data, drive.Precondition):
            raise data
        return data

    def raw_id(self, path: str) -> str:
        """worker が終えた時点の中身を、変換せずに blob にしたときの id。"""
        return mvv.blob_id(self.current(path), len(self.docs[path]))

    def head_ids(self, path: str) -> dict[str, str]:
        """worker の前の中身を変換せずに求めた id から、固定した head の blob への読み替え。"""
        data = self.before.contents[path]
        return {mvv.blob_id(data, len(self.docs[path])): self.docs[path]} if isinstance(data, bytes) else {}

    def checked(self, run: Any) -> tuple[dict[str, str], Optional[held_fix.Hold]]:
        """直した文書を公開前の検査に通した結果（`held_fix.public_check`）。1 回の確認で 1 度だけ検査する。"""
        if self._checked is None:
            raw = {path: self.current(path) for path in self.changed() if path in self.fixable}
            if not raw:
                self._checked = {}, None
                return self._checked
            before, self.known = held_fix.head_texts(run.g, run.pr.head_sha, self.docs)
            self._checked = held_fix.public_check(self.places(run), run.args.state_dir, raw, before, self.known, run.publish_all)
        return self._checked

    def held_gaps(self, run: Any) -> list[dict[str, str]]:
        """直した文書のうち、公開前の検査で保留にしたものの欠け。"""
        hold = self.checked(run)[1]
        reason = "公開前の検査で止めた（PR へ書く前に伏せる値か、PR に無い識別子がある）"
        return [] if hold is None else [{"kind": hold.kind, "name": path, "reason": reason} for path in hold.paths]

    def matches(self, run: Any, path: str, claimed: str) -> bool:
        """worker が書いたハッシュ `claimed` が、文書 `path` の今の中身のものか。

        変換した中身のハッシュと比べるのは、変換しない中身と合わず、公開前の検査を通ったときだけである。合っても検査を通ったことには
        ならない（`held_gaps` が確かめる）。"""
        if claimed == self.raw_id(path):
            return True
        if path not in self.changed():
            return claimed == self.docs[path]
        return path in self.fixable and self.checked(run)[0].get(path) == claimed


def status_without(g: Any, docs: Sequence[str]) -> list[str]:
    """文書 `docs` を除いた、未コミットの変更のパス。除いた文書の中身を git に読ませない（`DocState`）。"""
    if not docs:
        return g.status_paths()
    excluded = (f":(top,exclude,literal){path}" for path in docs)
    return git.parse_status_z(g.run("status", "--porcelain", "-z", "--untracked-files=all", "--", ":/", *excluded))


def uncommitted_paths(run: Any, head: str) -> list[str]:
    """作業場所（HEAD はコミット `head`）の未コミットの変更のパス。同じ作業場所の前の確認が直した文書は、git に読ませずに比べる。"""
    scope = held_fix.HeldScope(run.repo, run.args.gate, run.pr.number)
    recs = [rec for rec in held_fix.records_for(scope) if rec.worktree == str(run.args.cwd)]
    compared, left = held_fix.left_fixes(run.g, run.args.cwd, head, recs)
    return sorted([*status_without(run.g, compared), *left])


def _merge_target_tip(run: Any) -> str:
    """PR のマージ先の、リモートの先頭。追跡参照が手元に無ければ（対象のブランチだけを追跡する作業場所）取得する。"""
    ref = f"refs/remotes/{run.remote}/{run.pr.base_ref}"
    tip = run.g.commit_or_none(ref)
    if tip is not None:
        return tip
    run.g.fetch_branch_or_raise(run.remote, run.pr.base_ref)
    return run.g.rev_parse(ref)


def fix_message(run: Any) -> str:
    """直した文書のコミットの件名。"""
    return f"Docs: 読み手役の指摘で設計 PR の文書を直す（#{run.pr.number}）"


def only_committed(run: Any, seen: DocState, rec: held_fix.CheckRecord, blobs: Mapping[str, str]) -> held_fix.CheckRecord:
    """候補を、コミットする文書 `blobs` だけにした記録。変わったら書き直す（変換すると head と同じ文書は直しでない）。

    変換で中身が変わった文書には、次の確認が変更の有無を比べるための行（`CheckRecord.fixed`）も足す。"""
    if not rec.candidates:
        return rec
    kept = {name: tuple(row for row in getattr(rec, name) if row.partition("\t")[2] in blobs) for name in ("index", "originals")}
    converted = [(path, blob) for path, blob in blobs.items() if blob != seen.raw_id(path)]
    fixed = tuple(f"{seen.after.state(path, len(blob))}\t{seen.modes[path]} {blob} 0\t{path}" for path, blob in converted)
    rec = replace(rec, candidates=tuple(blobs), fixed=fixed, **kept)
    seen.save(run, rec)
    return rec


def _commit(run: Any, seen: DocState, scratch: Path, rec: held_fix.CheckRecord, blobs: Mapping[str, str]) -> str:
    """`blobs` のコミットを作る。確認の id の行は、確認の記録と合わせて、中断の後に NDF の直しだと見分けるのに使う（決定 3）。"""
    message = f"{fix_message(run)}\n\n{held_fix.CHECK_TRAILER}: {rec.check}\n"
    return held_fix.commit_blobs(seen.places(run), scratch, rec, blobs, message, held_fix.PublicRules(seen.known, run.publish_all))


def commit_fixes(run: Any, seen: DocState, rec: held_fix.CheckRecord, blobs: Mapping[str, str]) -> str:
    """欠けの無い回に、公開前の検査を通った `blobs`（文書のパスから blob）だけをコミットにし、作業場所をそこへ進める。

    作業ファイルは読み直さない。確認の記録は worker が終えた時に書いてある（`keep_record`）ので、HEAD を進めた後に止まっても、
    欠けで止まる回と同じ手掛かりが残る。"""
    with tempfile.TemporaryDirectory(prefix="hold-", dir=run.args.state_dir) as tmp:
        commit = _commit(run, seen, Path(tmp), rec, blobs)
        held_fix.advance(seen.places(run), Path(tmp), commit, rec, blobs, run.repo)
    return commit


def reserve_record(run: Any, seen: DocState, rec: held_fix.CheckRecord) -> None:
    """worker を起動する前に、直しうる文書（`rec.candidates`）を比べる元の記録を書く。書けなければ `OSError` で、worker を起動させない。

    worker の後に初めて書くと、書けなかったときに、検査していない直しが残るのに、次の確認がそれを `git status` から外す手掛かりが無い。"""
    if rec.candidates:
        seen.save(run, replace(rec, withdrawn=True))


def keep_record(run: Any, seen: DocState, rec: held_fix.CheckRecord, finished: bool) -> None:
    """worker が終えた後、検査やコミットの前に、確認の記録の候補を、直した文書だけにする。直した文書が無ければ記録を消す。

    どこで止まっても、次の確認が、検査していない中身を git に読ませずに済む（`uncommitted_paths`）。worker が途中で止まった回
    （`finished` が偽）の直しは書きかけかもしれないので、取り下げのマーカーを付けたままにして、続きに使わせない。"""
    if rec.candidates:
        seen.save(run, replace(rec, withdrawn=not finished))
    elif seen.saved is not None:
        held_fix.drop_check_record(run.repo, seen.saved)
        seen.saved = None


def write_review_pending(run: Any, commit: str, docs: Sequence[str]) -> None:
    """再レビュー待ちの行を書く。"""
    reading.append_doc({"kind": "review_pending", **run.base(), "commit": commit, "docs": list(docs)})


def gap_result(exc: Any, note: str = "") -> dict[str, Any]:
    """欠けの `incomplete` の結果。`note` は停止の理由に足す文。"""
    return result.stopped(drive.TOOL, exc.kind, f"{exc.detail}。{note}" if note else exc.detail, gaps=exc.gaps)


def _log_step(check: str, step: int) -> None:
    """決定 1 の手順 `step` を終えた。パスと本文は出さない。"""
    log.info("欠けの前の直しの保存が進んだ", extra={"check": check, "step": step})


def hold_fixes(run: Any, seen: DocState, rec: held_fix.CheckRecord, exc: Any, push: Push) -> dict[str, Any]:
    """欠けで止まる前に、候補（`rec.candidates`）の直しを残して設計 PR へ送り、`incomplete` の結果を返す。

    CI は待たない。公開前の検査で保留にした直しは、作業場所にだけ残す。記録のインデックスの行は、固定した head の tree から
    組んである。worker の前にインデックスが head と同じことを確かめてある（`same_tree`）ので、確認の間に利用者がステージした中身を基準にしない。"""
    docs = rec.candidates
    seen.save(run, rec)
    _log_step(rec.check, 1)
    if not docs:
        return gap_result(exc)
    blobs, hold = seen.checked(run)
    if hold is not None:
        seen.save(run, replace(rec, hold=hold))
        where = "、".join(hold.paths)
        return gap_result(exc, f"直しは公開前の検査（{hold.kind}）で止め、コミットも push もせず作業場所に残した: {where}")
    _log_step(rec.check, 2)
    blobs = {path: blob for path, blob in blobs.items() if blob != seen.docs[path]}
    rec = only_committed(run, seen, rec, blobs)
    docs = rec.candidates
    if not docs:
        return gap_result(exc)
    base_tip = _merge_target_tip(run)
    with tempfile.TemporaryDirectory(prefix="hold-", dir=run.args.state_dir) as tmp:
        scratch = Path(tmp)
        commit = _commit(run, seen, scratch, rec, blobs)
        _log_step(rec.check, 3)
        scope = held_fix.HeldScope(run.repo, rec.gate, rec.pr)
        held_fix.write_bundle(seen.places(run), scratch, scope, rec.check, commit, base_tip)
        held_fix.advance(seen.places(run), scratch, commit, rec, blobs, run.repo)
    _log_step(rec.check, 4)
    write_review_pending(run, commit, docs)
    _log_step(rec.check, 5)
    try:
        push(run, commit)
    except drive.Precondition as failed:
        return gap_result(exc, f"直した文書はコミット {commit} に残したが、送れていない。{failed.detail}")
    _log_step(rec.check, 6)
    return gap_result(exc, f"直した文書はコミット {commit} にして設計 PR へ送った")
