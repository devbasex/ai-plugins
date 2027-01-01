"""`ndf run --detach`: 会話のプロセスと分離した tmux のセッションの中で、シェルの繰り返しで `ndf run` を動かす（#5855）。

- 打つごとに専用の tmux のサーバー（`-L ndf-run-<リポジトリ>-<連番>`）を新しく起動し、同じ名前のセッションを切り離して作って、すぐに戻る。
  利用者の既にあるサーバーにも中継の `ndf-lanes` にも相乗りしない。起動した時点の環境（`CLAUDE_CONFIG_DIR` を含む）がそのまま入る
- セッションの中は、シェルの繰り返しで `ndf run <引数>... --detached <マーカー>` を打つ。異常（終了コードの表の `failed`・表に無い値。シグナルで
  落ちたときを含む）で終われば同じ引数で起動し直し（記録は DBOS にあるので続きから進む）、ほかの表の値（結果 JSON を出して終えた）なら
  抜けてセッションとサーバーを閉じる。起動し直しの回数は `run.detach` の `count` まで。
  表の `relaunch` で終われば、`ndf run` が導入の記録から探してマーカーの隣（`<マーカー>.next`）へ書いた新しいバージョンの `bin/ndf` で、
  回数に数えずに同じ引数で起動し直す（#5856）。新しい `bin/ndf` が書かれていなければ異常として数える
- 承認の回答（`--approve`・`--reject`）と最初からのやり直し（`--restart`。#6481）は最初の 1 回だけに付け、起動し直し（バージョンの更新でも）には付けない（#5876）。
  付けたままだと、回答を使った後に落ちたとき、人が読んでいない次の承認を通してしまう。回答を記録へ書いた後に落ちたなら、
  承認の工程が記録の回答を 1 回だけ使う（工程が違えば使わない）。書く前に落ちたなら、起動し直しは承認待ちで止まる
- `--detached` の `ndf run` は、Issue を始める前にログインを確かめる（`login`）
- 起動したセッションは、記録の保存先の `detached-runs/<名前>.json` に Issue の番号と一緒に残し、`ndf run --status` がつなぐコマンドを添える。
  繰り返しを抜けたら消す。サーバーが無ければ（kill された）読まない
- tmux は必須。無ければ起動せず、理由と入れ方を返す
- `ndf run --stop` で止めた Issue はマーカーから外す（`drop_issue`）。繰り返しが起動し直す `ndf run` は、マーカーに残る番号だけを進める（`still_listed`）。
  外して空になったセッションは、中の `ndf run` が止まりを記録して抜けるのを待ってから閉じる（`close_emptied`。#5874）
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Optional, Sequence

from ndf import identity
from ndf.contracts import exit_codes, facts, limits, result
from ndf.core.json_files import write_json
from ndf.domains.relay import session_env
from ndf.domains.relay.tmux import Tmux
from ndf.domains.run import flow, halt, stops

LIMIT = "run.detach"
PREFIX = "ndf-run-"
FOLDER = "detached-runs"
INSTALL = (
    "--detach は、会話が止まっても ndf run を動かし続けるために、会話と別のプロセスの tmux のサーバーの中で動かす。"
    "tmux を入れてからもう一度打つ（macOS: brew install tmux、Debian・Ubuntu: sudo apt-get install tmux）。"
    "常駐サービスなどが自分で見張るなら、--detach を付けずに ndf run を打つ"
)
# 新しいバージョンの `bin/ndf` を書くファイルの、マーカーのパスへ足す後ろ
NEXT = ".next"
# tmux のセッションの中で回す繰り返し。$1 は抜けたら消すマーカーのファイル、$2 は打つ ndf、$3 は最初の 1 回だけに付ける
# 承認の回答（無ければ空）、残りは ndf の引数。
# 起動し直しの上限で諦めたら、マーカーに残る Issue ごとに止まりの記録（`stops`）を記録の保存先（マーカーの 1 つ上）の `stops/` へ書く
LOOP = """f=$1; ndf=$2; a=$3; shift 3
n=0
while :; do
  rm -f "$f{next}"
  if [ -n "$a" ]; then "$ndf" "$@" "$a"; rc=$?; a=; else "$ndf" "$@"; rc=$?; fi
  case " {final} " in *" $rc "*) break ;; esac
  if [ "$rc" -eq {relaunch} ] && [ -s "$f{next}" ]; then
    ndf=$(cat "$f{next}"); echo "ndf run が新しいバージョンのために終わった。$ndf で起動し直す" >&2; continue
  fi
  n=$((n+1))
  if [ "$n" -gt {limit} ]; then
    why="ndf run が終了コード $rc で終わった。{limit} 回起動し直しても終わらないので止める"; echo "$why" >&2
    s="${{f%/*}}/../{stops}"; at=$(date -u +%Y-%m-%dT%H:%M:%S+00:00)
    for i in $(tr -c '0-9' ' ' < "$f"); do
      mkdir -p "$s" && printf '{{"issue": %s, "kind": "{kind}", "limit": {limit}, "exit_code": %s, "detail": "%s", "at": "%s"}}\n' \
        "$i" "$rc" "$why" "$at" > "$s/$i.json"
    done
    break
  fi
  echo "ndf run が終了コード $rc で終わった。同じ引数で起動し直す（$n/{limit} 回目）" >&2
done
rm -f "$f" "$f{next}"
"""


class Session(NamedTuple):
    """起動したセッション。サーバー（`-L` のソケット）とセッションは同じ名前。"""

    name: str
    issues: list[int]

    @property
    def attach(self) -> str:
        return f"tmux -L {self.name} attach -t ={self.name}"

    def fields(self) -> dict[str, Any]:
        return {"server": self.name, "session": self.name, "attach": self.attach}


def attach_of(mark: Optional[str]) -> Optional[str]:
    """`--detached` のマーカー `mark` のセッションの画面へ入るコマンド。`--detach` で動かしていなければ None。"""
    return Session(Path(mark).stem, []).attach if mark else None


def loop_script() -> str:
    """繰り返しの台本。抜けるのは、表の値のうち異常（`failed`）とバージョンの更新（`relaunch`）を除いたもの。"""
    again = {exit_codes.code_of("failed"), exit_codes.code_of("relaunch")}
    final = " ".join(str(r["code"]) for r in facts.rows(exit_codes.TABLE) if r["code"] not in again)
    count = int(limits.value(LIMIT, "count"))
    return LOOP.format(
        final=final, relaunch=exit_codes.code_of("relaunch"), limit=count, next=NEXT, stops=stops.FOLDER, kind=stops.RELAUNCH_LIMIT
    )


def relaunching(data: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """Issue の記録 `data` が、新しいバージョンで起動し直すために止まったものなら、そのバージョン（記録の `relaunch`）。違えば None。"""
    return data.get("relaunch") if data.get("status") == flow.STOPPED else None


def relaunch_result(tool: str, detail: str, entry: str, mark: Optional[str], **fields: Any) -> dict[str, Any]:
    """新しいバージョンの `bin/ndf`（`entry`）で起動し直すために終える結果。`--detached` のマーカー `mark` があれば 繰り返しが次に打つ
    `bin/ndf` として、`entry` をその隣へ書く。"""
    if mark is not None:
        Path(f"{mark}{NEXT}").write_text(entry, encoding="utf-8")
    return result.stopped(tool, "relaunch", detail, **fields)


def server(environ: Mapping[str, str], name: str) -> Tmux:
    """サーバー `name`（`-L`）の tmux。"""
    return Tmux(environ, limits.seconds(LIMIT), socket=name)


def server_prefix(main: Path) -> str:
    """このリポジトリのサーバーの名前の前置き `ndf-run-<リポジトリ>-`。tmux の名前に使えない字は `-` にする。"""
    return f"{PREFIX}{re.sub(r'[^A-Za-z0-9_-]', '-', main.name)}-"


def _unused_server(main: Path, environ: Mapping[str, str]) -> str:
    """まだサーバーの無い `ndf-run-<リポジトリ>-<連番>`。"""
    head = server_prefix(main)
    n = 1
    while server(environ, f"{head}{n}").has(f"{head}{n}"):
        n += 1
    return f"{head}{n}"


def sessions(folder: Path, environ: Mapping[str, str]) -> list[Session]:
    """記録の保存先 `folder` に残した、サーバーが動いているセッション。"""
    found = [Session(path.stem, _issues(path)) for path in sorted((folder / FOLDER).glob(f"{PREFIX}*.json"))]
    return [s for s in found if s.issues and server(environ, s.name).has(s.name)]


def with_tmux(folder: Path, environ: Mapping[str, str], items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """進み具合の行のうち `--detach` で動かしている Issue に、人がつないで画面を見る・入力に回答する tmux のセッションを添える。"""
    attached = {n: s.fields() for s in sessions(folder, environ) for n in s.issues}
    return [{**i, "tmux": attached[n]} if (n := int(i["name"][1:])) in attached else dict(i) for i in items]


def any_alive(folder: Path, environ: Mapping[str, str]) -> bool:
    """記録の保存先 `folder` に残したセッションのどれかのサーバーが動いているか（Issue を持たない `ndf supervisor` のセッションも数える）。"""
    return any(server(environ, path.stem).has(path.stem) for path in (folder / FOLDER).glob(f"{PREFIX}*.json"))


def listed_issues(folder: Path, name: str) -> list[int]:
    """記録の保存先 `folder` に残したセッション `name` の Issue の番号。記録が無ければ空。"""
    return _issues(folder / FOLDER / f"{name}.json")


def _issues(path: Path) -> list[int]:
    """残したセッションの Issue の番号。書きかけ・消えかけで読めなければ空。"""
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    issues = got.get("issues") if isinstance(got, dict) else None
    return issues if isinstance(issues, list) else []


def drop_issue(folder: Path, environ: Mapping[str, str], number: int) -> list[Session]:
    """動いているセッションのマーカーから Issue `number` を外し、外した後のセッションを返す（Issue が残らなければ `issues` が空）。"""
    out = []
    for found in sessions(folder, environ):
        if number in found.issues:
            rest = [n for n in found.issues if n != number]
            write_json(folder / FOLDER / f"{found.name}.json", {"issues": rest})
            out.append(Session(found.name, rest))
    return out


def still_listed(mark: Path, numbers: Sequence[int]) -> list[int]:
    """繰り返しのマーカー `mark` に残る Issue の番号（`--stop` で外したものを除く）。マーカーが無ければ `numbers` のまま。"""
    return [n for n in numbers if n in _issues(mark)] if mark.is_file() else list(numbers)


def close_emptied(folder: Path, environ: Mapping[str, str], name: str, until: float) -> bool:
    """Issue の残らないセッション `name` が自分で抜けるのを `until`（`time.monotonic` の時刻）まで待ち、残っていれば閉じる。閉じたか。"""
    tmux = server(environ, name)
    gone = halt.wait_until(lambda: not tmux.has(name), until) or tmux.kill(name).ok or not tmux.has(name)
    if gone:
        (folder / FOLDER / f"{name}.json").unlink(missing_ok=True)
    return gone


class Launched(NamedTuple):
    """起動の結果。`session` が None なら起動せずに止まった（前提が無い）。"""

    detail: str
    session: Optional[Session] = None


def launched_result(tool: str, got: Launched, **fields: Any) -> dict[str, Any]:
    """起動の結果 `got` の結果 JSON。起動したセッションを items に置いて `fields` を添え、起動せずに止まったならその理由を返す。"""
    if got.session is None:
        return result.stopped(tool, "precondition", got.detail)
    items = [{"kind": "session", "name": got.session.name, "result": "started", **got.session.fields()}]
    return result.result(tool, result.OK, got.detail, items=items, **fields)


def tmux_missing(environ: Mapping[str, str]) -> Optional[str]:
    """tmux が無ければ、理由と入れ方の文。あれば None。"""
    exe = server(environ, "").exe
    return None if shutil.which(exe) is not None else f"tmux が見つからない（{exe}）。{INSTALL}"


def split_answer(argv: Sequence[str]) -> tuple[list[str], str]:
    """`argv` を、承認の回答（`--approve`・`--reject <理由>`。略した形・`=` の形を含む）と `--restart` を除いた引数と、
    最初の 1 回だけに付ける 1 語（`--approve`・`--reject=<理由>`・`--restart`。無ければ空）に分ける（#5876・#6481）。
    `--restart` は回答と一緒に渡せない（`cli` が断る）ので、1 語に収まる。

    argparse が受けた後の引数なので、`--ap` 以上なら `--approve`、`--rej` 以上なら `--reject`、`--rest` 以上なら `--restart` の略
    （`--a`・`--re` は他と紛れて通らない。`--res` は `ndf supervisor` の `--resume` の略なので取らない）。"""
    rest: list[str] = []
    answer = ""
    tokens = iter(argv)
    for token in tokens:
        name, eq, value = token.partition("=")
        if len(name) >= len("--ap") and "--approve".startswith(name):
            answer = "--approve"
        elif len(name) >= len("--rej") and "--reject".startswith(name):
            answer = f"--reject={value if eq else next(tokens, '')}"
        elif len(name) >= len("--rest") and "--restart".startswith(name):
            answer = "--restart"
        else:
            rest.append(token)
    return rest, answer


def start_detached(
    argv: Sequence[str], issues: Sequence[int], main: Path, folder: Path, environ: Mapping[str, str], sub: str = "run"
) -> Launched:
    """`argv`（`--detach` を除いた `ndf <sub>` の引数）を、新しく起動した専用の tmux のサーバーの中の繰り返しで動かす。

    `sub` は打つサブコマンド（`ndf supervisor --detach` は `supervisor`。#5880）。承認の回答は最初の 1 回だけに付ける（`split_answer`。#5876）。"""
    busy = [s for s in sessions(folder, environ) if set(s.issues) & set(issues)]
    if busy:
        names = ", ".join(f"{s.name}（{s.attach}）" for s in busy)
        return Launched(f"同じ Issue を進めているセッションがある: {names}")
    stops.unset(folder, issues)  # 前の回の止まりの記録を、新しく起動した回の理由と取り違えない
    name = _unused_server(main, environ)
    mark = folder / FOLDER / f"{name}.json"
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(json.dumps({"issues": list(issues)}), encoding="utf-8")
    ndf = identity.entrypoint(identity.load().root)
    rest, answer = split_answer(argv)
    command = ["sh", "-c", loop_script(), name, str(mark), str(ndf), answer, sub, *rest, "--detached", str(mark)]
    started = server(environ, name).start(name, main, command, session_env.tool_env(environ))
    if not started.ok:
        mark.unlink(missing_ok=True)
        return Launched(f"tmux のセッションを作れない: {started.detail}")
    session = Session(name, list(issues))
    return Launched(
        f"tmux のセッション {name} で ndf {sub} を動かし始めた。進み具合は ndf {sub} --status、画面は {session.attach}", session
    )
