"""重なってもマージで解くファイルの一覧を、設定から読んで計画の記録へ同期する（#5298）。

設定（計画のリポジトリの主の作業ディレクトリの `.ndf/project.json` の `workflow.merge_files`）を読む処理（`read_merge_files`）と、
計画の記録（イベント `merge_files_set`）へ書く処理（`sync_merge_files`）を分ける。読む処理は DB のトランザクションの外で済ませ、
書く処理だけを計画のロックの下に置く。どちらも例外で計画の操作を止めない（読めない設定は空の一覧と診断にする）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional

import sqlalchemy as sa

from ndf import contracts
from ndf.adapters import run_log
from ndf.adapters.git import GitError, main_worktree_of
from ndf.adapters.secret_lines import SECRET_VALUE
from ndf.core import branch_strategy
from ndf.core.branch_strategy import PROJECT as PROJECT_FILE
from ndf.progress import lane, model, store
from ndf.progress.lane.merge_files import build_merge_files

KEY = "merge_files"
# 一覧の形（設定のスキーマの `$defs/MergeFiles`。`core/plan/units_files.py` の `LIMITS_SCHEMA` と同じ、断片つきの読み方）
MERGE_FILES_SCHEMA = f"{branch_strategy.SCHEMA}#/$defs/MergeFiles"
# 行の先頭から書いた資格情報の代入（`password = <値>`・`GITHUB_TOKEN=<値>`）と認証ヘッダー（`Authorization: Bearer <値>`）。
# 代入を行の先頭に限るのは、パスの途中の同じ名前（`fixtures/token=expired.json`）と分けるため
CREDENTIAL_LINE = re.compile(
    r"(?i)^\s*(?:export\s+)?[\"']?(?:[a-z0-9]+[_-])*"
    r"(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|credentials?|(?:proxy-)?authorization)"
    r"(?:[_-][a-z0-9]+)*[\"']?\s*[=:]\s*\S"
    # 単独の `Bearer <値>` は行の先頭に限る。パスの途中の語（`docs/Bearer authentication.md`）を資格情報とみなさないため
    r"|^\s*bearer\s+[a-z0-9._~+/=-]{8,}"
)
# 行の途中に書いた資格情報: 認証ヘッダーの `X-Access-Token: <値>`（コマンドの引用符の中を含む。`run_log.SECRET_SHAPES` は小文字の
# `x-access-token:` だけを拾う）と、URL のクエリとフラグメントの資格情報のパラメーター（`?token=<値>`・`#access_token=<値>`）
CREDENTIAL_IN_TEXT = re.compile(
    r"(?i)(?<![\w/-])x-access-token\s*:\s*\S"
    r"|://\S*?[?#&;][^=\s?#&;]*(?:token|password|passwd|secret|api[-_]?key|access[-_]?key|credentials?|signature)[^=\s?#&;]*="
)
# パスとして書いた語（空白で区切った語のうち、`/` を含み `://` を含まない語）の最初の `/` より後ろ。ここに現れる `=`・`:` は
# ファイル名の一部（`fixtures/http-authorization=example.json`）なので、ログ向けの規則を当てる前に `_` へ置き換える
PATH_TAIL = re.compile(r"(?<!\S)(?![^\s]*://)([^\s/]*/)(\S*)")
# 読む直前の設定ファイルのスタンプ: （`st_ino`, `st_mtime_ns`, `st_size`）
Stamp = tuple[int, int, int]


class MergeFilesRead(NamedTuple):
    """設定から読んだ一覧と診断。`path` は読んだ設定ファイル（主の作業ディレクトリを求められなければ None）、`stamp` は読む直前の
    そのファイルのスタンプ（ファイルが無ければ None）。"""

    files: tuple[str, ...]
    invalid: Optional[str]
    path: Optional[Path]
    stamp: Optional[Stamp]


@dataclass
class MergeSource:
    """読んだ結果 `read` を入れて渡す、書き換えられる入れ物。同期がロックの下で読み直したとき、`read` を置き換える。
    これで、同期が実際に使った値をコマンドの結果（`warnings`）が同じ方法で受け取る。"""

    read: MergeFilesRead


def _file_stamp(path: Path) -> Optional[Stamp]:
    try:
        st = path.stat()
    except OSError:  # noqa: NDF401 ファイル: 設定ファイルが無い（読む間に消えた場合を含む）は、スタンプの無い空の一覧として扱う
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def _unusable(reason: str, path: Optional[Path], stamp: Optional[Stamp]) -> MergeFilesRead:
    return MergeFilesRead((), reason, path, stamp)


def _paths_neutralized(line: str) -> str:
    """パスとして書いた語の最初の `/` より後ろの `=`・`:` を `_` に置き換えた行（検査にだけ使い、保存しない）。"""
    return PATH_TAIL.sub(lambda m: m.group(1) + re.sub(r"[=:]", "_", m.group(2)), line)


def _secret_shaped(line: str) -> bool:
    """資格情報を含む行か。次のどれかに当たれば真。

    - トークンに固有の形（`SECRET_VALUE`）。行の原文に当てる
    - ログに書く前に伏せる形: URL の資格情報・`Authorization:`・`X-Access-Token:`（`run_log.secret_spans`）と、コマンド引数の
      `--token=<値>`・JSON の `"token": "<値>"`・環境変数の代入 `GH_TOKEN=<値>`（`run_log.STRUCTURED_SECRETS`）
    - 行の先頭から書いた資格情報の代入・行の先頭の `Bearer <値>`（`CREDENTIAL_LINE`）と、行の途中の `X-Access-Token:` ヘッダー・
      URL のクエリとフラグメントの資格情報のパラメーター（`CREDENTIAL_IN_TEXT`）

    後ろの 2 つは、パスとして書いた語の `=`・`:` を除いた行（`_paths_neutralized`）に当てる。ファイル名の一部の `token=`・
    `authorization=`・`authorization:` を代入やヘッダーとみなさないためである。
    """
    if SECRET_VALUE.search(line):
        return True
    neutral = _paths_neutralized(line)
    if run_log.secret_spans(neutral, []) or CREDENTIAL_LINE.search(neutral) or CREDENTIAL_IN_TEXT.search(neutral):
        return True
    return any(pattern.search(neutral) for pattern in run_log.STRUCTURED_SECRETS)


def _root_fixable(line: str) -> bool:
    """先頭に `/` を付ければ（ルートのファイルを指す書き方にすれば）資格情報の形に当たらなくなる行か。"""
    return not line.startswith("/") and not _secret_shaped("/" + line)


def _checked_setting(setting: Any, path: Path, stamp: Optional[Stamp]) -> MergeFilesRead:
    """`workflow.merge_files` の値を、スキーマ・資格情報の形・パターンの作りやすさの順で確かめる。最初に失敗した所で止める。

    gitignore のコメント行（`#` で始まる行）はパスの判定に使わないので、一覧から除いて保存しない。資格情報の形
    （`_secret_shaped`）の行がある一覧は、gitignore の書式として正しくても計画の記録（共有の DB）へ保存せず、空の一覧と診断にする。
    診断は警告に出し、計画の記録（`merge_files_set`）にも残る。取り違えて貼った値を載せないよう、診断は設定のキー・配列の位置・
    誤りの種類だけで書き、一覧の値（パターンの原文・スキーマの誤りの文）を含めない。位置は設定の配列の位置で書く。
    """
    places = contracts.broken_places(setting, MERGE_FILES_SCHEMA)
    if places:
        return _unusable(f"{PROJECT_FILE} の workflow.{KEY} の形が違う: {'; '.join(places)}", path, stamp)
    lines = [(at, line) for at, line in enumerate(setting) if not line.startswith("#")]
    found = [(at, line) for at, line in lines if _secret_shaped(line)]
    if found:
        secret = "".join(f"[{at}]" for at, _ in found)
        fixable = "".join(f"[{at}]" for at, line in found if _root_fixable(line))
        hint = f"。{fixable} がルートのファイルを指すなら、先頭に / を付けて書く（/<ファイル名>）" if fixable else ""
        return _unusable(f"{PROJECT_FILE} の workflow.{KEY} の {secret} が資格情報の形に当たる{hint}", path, stamp)
    patterns = [line for _, line in lines]
    try:
        build_merge_files(patterns)
    except ValueError:
        # 一覧全体で作れないときだけ、1 行ずつ作り直して位置を求める
        return _unusable(f"{PROJECT_FILE} の workflow.{KEY}{_broken_line(lines)} のパターンを作れない", path, stamp)
    return MergeFilesRead(tuple(patterns), None, path, stamp)


def _broken_line(lines: list[tuple[int, str]]) -> str:
    """作れない最初の行の位置（`[<i>]`）と誤りの種類。1 行ずつでは作れる（行の組み合わせで作れない）なら空。"""
    for at, line in lines:
        try:
            build_merge_files([line])
        except ValueError as exc:
            return f"[{at}]（{type(exc.__cause__ or exc).__name__}）"
    return ""


def load_setting(path: Path) -> MergeFilesRead:
    """設定ファイル `path` から一覧を求める。ファイルかキーが無ければ空（診断なし）。"""
    stamp = _file_stamp(path)
    if stamp is None:
        return MergeFilesRead((), None, path, None)
    try:
        project = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # ValueError は JSON の誤りと UTF-8 として読めない場合
        # 誤りの文は読めなかった所の文字を含みうるので、種類だけを書く
        return _unusable(f"{PROJECT_FILE} を JSON として読めない（{type(exc).__name__}）", path, stamp)
    workflow = project.get("workflow") if isinstance(project, dict) else None
    if not isinstance(workflow, dict) or KEY not in workflow:
        return MergeFilesRead((), None, path, stamp)
    return _checked_setting(workflow[KEY], path, stamp)


def read_merge_files(cwd: Path) -> MergeFilesRead:
    """計画のリポジトリの主の作業ディレクトリの設定から、一覧と診断を求める。例外を出さない。

    主の作業ディレクトリを求められなければ、空の一覧とその誤りの文で返す（空は検査を厳しくする向きで、待ちが増えるだけである）。
    """
    try:
        root = main_worktree_of(cwd)
    except GitError as exc:
        return _unusable(f"設定のある主の作業ディレクトリを求められない: {exc}", None, None)
    return load_setting(root / PROJECT_FILE)


def _reread_if_changed(source: MergeSource) -> None:
    """読んだ後に設定ファイルのスタンプが変わっていれば、読み直して `source.read` を置き換える（変わっていなければ読まない）。"""
    read = source.read
    if read.path is not None and _file_stamp(read.path) != read.stamp:
        source.read = load_setting(read.path)


def sync_merge_files(conn: sa.Connection, pid: str, source: MergeSource, actor: str) -> None:
    """設定ファイルが `source.read` の後に変わっていれば読み直し、記録の最後の（一覧, 診断）と違うときだけ `merge_files_set` を追記する。

    計画のロック（`lane.lock_plan`）を取った直後に、同じトランザクションの中で呼ぶ（`plan.change_lanes`・`plan.add_lane`・
    `plan.start_plan`・`plan.check_created` が呼ぶ）。ロックの下でスタンプを見るので、読む順とロックを取る順が逆になっても、
    後からロックを取った側がその時点の設定を書き、古い一覧で記録を巻き戻さない。比べる値は最後の `merge_files_set` だけを
    読んで求める（計画の全履歴を読まない）。書き込み元 `actor` はオーガナイザーのコマンドなら `organizer`、観測なら `workflow`。
    計画をロックの下で読み込んだ後に同期する呼び出し元は、読み込んだ値と比べる `sync_against` を使う。
    """
    last = store.read_last_of_kind(conn, pid, lane.MERGE_FILES_SET)
    sync_against(conn, pid, source, actor, _recorded_of(last.draft.payload if last is not None else None))


def sync_against(
    conn: sa.Connection, pid: str, source: MergeSource, actor: str, recorded: tuple[list[str], Optional[str]]
) -> Optional[int]:
    """`sync_merge_files` の比較と追記を、記録の最後の（一覧, 診断）`recorded` を渡して行う。追記した事象の番号を返す（書かなければ None）。

    ロックの下で計画を読み込んだ呼び出し元（観測の比べ直し）が、読み込んだ計画の値（`PlanView.merge_files` の行と
    `merge_files_invalid`）を渡す。最後の `merge_files_set` を別に問い合わせないので、比べ直しのたびの SQL が増えない。
    """
    _reread_if_changed(source)
    read = source.read
    if (list(read.files), read.invalid) == (list(recorded[0]), recorded[1]):
        return None
    return store.append_latest(conn, pid, [model.EventDraft(lane.MERGE_FILES_SET, actor, payload=_set_payload(read))])[0]


def sync_view(conn: sa.Connection, pid: str, source: MergeSource, actor: str, view: lane.PlanView) -> lane.PlanView:
    """ロックの下で読み込んだ計画 `view` の一覧・診断と比べて同期し、同期後の計画を返す（追記しなければ `view` のまま）。

    最後の `merge_files_set` を別に問い合わせない（`sync_against`）。追記したときは計画を読み直さず、追記した一覧・診断・
    事象の番号を `view` へ写す（`synced_view`）。設定を読み直したら `source.read` が置き換わる。
    """
    recorded = (list(view.merge_files.lines), view.merge_files_invalid)
    seq = sync_against(conn, pid, source, actor, recorded)
    if seq is None:
        return view
    return synced_view(view, source.read, seq)


def _set_payload(read: MergeFilesRead) -> dict[str, Any]:
    """`merge_files_set` の中身。診断が無ければ `invalid` を載せない。"""
    return {"files": list(read.files), **({"invalid": read.invalid} if read.invalid is not None else {})}


def _recorded_of(payload: Optional[dict[str, Any]]) -> tuple[list[str], Optional[str]]:
    """`merge_files_set` の中身（`_set_payload` が書いた値）から読む（一覧, 診断）。中身が無ければ（空の一覧, 診断なし）。"""
    if payload is None:
        return ([], None)
    return (list(payload["files"]), payload.get("invalid"))


def synced_view(view: lane.PlanView, read: MergeFilesRead, seq: int) -> lane.PlanView:
    """`sync_against` が番号 `seq` で追記した一覧と診断を、読み込み済みの計画 `view` へ写した値。

    写し方は畳み込みと同じ `lane.apply_merge_files` に任せる。計画とレーンの履歴を読み直さずに、判定へ新しい一覧を使うためである。"""
    return lane.apply_merge_files(view, _set_payload(read), seq, build=True)
