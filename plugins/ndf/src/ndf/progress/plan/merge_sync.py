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
from ndf.adapters.git import GitError, main_worktree_of
from ndf.adapters import run_log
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
    # 単独の `Bearer <値>` は行の先頭に限る。パスの途中の語（`docs/Bearer authentication.md`）を資格情報とみなさないため。
    # コマンドの中の値は、ヘッダー（`run_log.SECRET_SHAPES` の `Authorization:`）と下の引数の書式で拾う
    r"|^\s*bearer\s+[a-z0-9._~+/=-]{8,}"
    # curl の利用者名とパスワード（`-u <名前>:<パスワード>`・`-u<名前>:<パスワード>`・`--user=<名前>:<パスワード>`）と
    # OAuth のトークン（`--oauth2-bearer <値>`・`--oauth2-bearer=<値>`）
    r"|(?<![\w-])(?:-u\s*|--user(?:\s*=\s*|\s+))[\"']?[^\s:\"']*:[^\s\"']"
    r"|(?<![\w-])--oauth2-bearer(?:\s*=\s*|\s+)[\"']?[^\s\"']"
    # URL のクエリとフラグメントの資格情報（`https://host/p?token=<値>`・`https://host/cb#access_token=<値>`）と署名
    # （`X-Amz-Signature=<値>`・`X-Goog-Signature=<値>`・`sig=<値>`）。URL の語はパスとして扱わないので、ここで拾う
    r"|://\S*[?&#](?:[a-z0-9_-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|credentials?|signature)"
    r"[a-z0-9_-]*|sig)=[^&#\s]"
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
    """認証情報を含む行か。次のどれかに当たれば真。

    - トークンに固有の形（`SECRET_VALUE`。行の原文に当てる）
    - ログに書く前に伏せる形: URL の資格情報・`Authorization:`・`X-Access-Token:`（`run_log.secret_spans`）と、コマンド引数の
      `--token=<値>`・JSON の `"token": "<値>"`・環境変数の代入 `GH_TOKEN=<値>`（`run_log.STRUCTURED_SECRETS`）
    - 行の先頭から書いた資格情報の代入・行の先頭の `Bearer <値>`・curl の `-u`・`--user`・`--oauth2-bearer` の値・URL のクエリと
      フラグメントの資格情報と署名（`CREDENTIAL_LINE`）

    後ろの 2 つは、パスとして書いた語の `=`・`:` を除いた行（`_paths_neutralized`）に当てる。ファイル名の一部の `token=`・
    `authorization=`・`authorization:` を代入やヘッダーとみなさないためである。
    """
    if SECRET_VALUE.search(line):
        return True
    neutral = _paths_neutralized(line)
    if run_log.secret_spans(neutral, []) or CREDENTIAL_LINE.search(neutral):
        return True
    return any(pattern.search(neutral) for pattern in run_log.STRUCTURED_SECRETS)


def _root_fixable(line: str) -> bool:
    """先頭に `/` を付ければ（ルートのファイルを指す書き方にすれば）秘密の形に当たらなくなる行か。"""
    return not line.startswith("/") and not _secret_shaped("/" + line)


def _checked_setting(setting: Any, path: Path, stamp: Optional[Stamp]) -> MergeFilesRead:
    """`workflow.merge_files` の値を、スキーマ・秘密の形・パターンの作りやすさの順で確かめる。最初に失敗した所で止める。

    gitignore のコメント行（`#` で始まる行）はパスの判定に使わないので、一覧から除いて保存しない。診断は警告に出し、計画の記録
    （`merge_files_set`）にも残る。取り違えて貼った認証情報を載せないよう、設定のキー・配列の位置・誤りの種類だけで書き、
    入力の値（パターンの原文・スキーマの誤りの文）を含めない。秘密の形（`_secret_shaped`）の行がある一覧は、gitignore の
    書式として正しくても保存しない（空の一覧と診断にする）。位置は設定の配列の位置で書く。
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
        return _unusable(f"{PROJECT_FILE} の workflow.{KEY} の {secret} が秘密の形に当たる{hint}", path, stamp)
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
    """
    _reread_if_changed(source)
    last = store.read_last_of_kind(conn, pid, lane.MERGE_FILES_SET)
    recorded: tuple[list[str], Optional[str]] = ([], None)
    if last is not None and last.draft.payload is not None:
        recorded = (list(last.draft.payload["files"]), last.draft.payload.get("invalid"))
    read = source.read
    if (list(read.files), read.invalid) == recorded:
        return
    new: dict[str, Any] = {"files": list(read.files), **({"invalid": read.invalid} if read.invalid is not None else {})}
    store.append_latest(conn, pid, [model.EventDraft(lane.MERGE_FILES_SET, actor, payload=new)])
