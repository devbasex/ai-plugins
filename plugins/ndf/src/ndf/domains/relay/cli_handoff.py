"""`ndf relay handoff`: 引継ぎ文書を書かせ、終わりを待つ（#6609・#6850）。`relay/cli.py` から分けた。

    ndf relay handoff <名前> --wait <秒>     # 名前つきのラッパー 1 本の会話へ頼み、済むか上限の秒まで待つ
    ndf relay handoff <名前> --switch --hold --wait <秒>  # 引継ぎの後に会話を切り替え、人の入力まで待たせる
    ndf relay handoff --all --wait <秒>      # 動いているすべてのラッパーの会話へ同時に頼む
    ndf relay handoff --progress             # 待っている間の進みを会話ごとに読む

`--switch --hold` のほかは会話を切り替えない。
結果の items は会話ごとに 1 件（`handoff_ask.item`。名前・役・進みの状態・済んだか・引継ぎ文書の場所・更新した時刻・済まなかった理由）。
引継ぎの頼みを受けられない古いラッパー（`wrapper.json` に対応の項目が無い）には頼みを書かず、待たずに済まなかったものとして返す（#6674）。
上限は会話ごとに同じ秒で、すべての会話を並べて待つ。上限を過ぎた会話は済んでいないものとして返し、ほかの会話の結果は捨てない。
待ちを終えるとき（済んだ・上限・中断）は頼みを消すので、後からラッパーが入力することはなく、会話は今までどおり続く。
"""

from __future__ import annotations

import argparse
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from ndf import cli, identity
from ndf.contracts import limits, result
from ndf.domains.relay import handoff_ask, hub, registry

# 結果 JSON の tool の名前はサブコマンドの名前（SSOT は `cli.COMMANDS`）
TOOL = cli.tool_of(f"{__package__}.cli")
HELP = (
    "会話を切り替えずに引継ぎ文書を今の状態に直させ、済むか上限の秒まで待つ"
    "（--switch --hold なら直した後に新しい会話へ切り替え、人の入力まで待たせる。--progress で進みを読む）"
)


def run(args: argparse.Namespace) -> int:
    state_dir = identity.load().state_dir
    if args.switch != args.hold or (args.hold and args.name is None):
        return result.emit(result.stopped(TOOL, "invalid", "--switch と --hold は、名前を 1 つ渡して一緒に付ける"))
    if args.progress:
        rows = read_progress(state_dir)
        return result.emit(result.result(TOOL, result.OK, f"引継ぎを待っている会話: {len(rows)} 本", items=rows))
    if args.wait is None or args.wait <= 0:
        return result.emit(result.stopped(TOOL, "invalid", "--wait に 0 より大きい秒を渡す"))
    if args.name is not None:
        registry.wrapper_dir(state_dir, args.name)  # 名前の形を確かめる（違えば RegistryError）
    names = [args.name] if args.name is not None else registry.busy_names(state_dir)
    rows = ask_and_wait(state_dir, names, args.wait, args.hold)
    missed = [r for r in rows if not r["done"]]
    what = "新しい会話へ切り替え、人の入力を待たせた会話" if args.hold else "引継ぎ文書を直した会話"
    summary = f"{what}: {len(rows) - len(missed)} / {len(rows)} 本"
    if not missed:
        return result.emit(result.result(TOOL, result.OK, summary, items=rows))
    gaps = [{"kind": "handoff", "name": r["name"], "reason": r["reason"]} for r in missed]
    return result.emit(result.stopped(TOOL, "incomplete", summary, items=rows, gaps=gaps))


class _Waiting:
    """1 回の待ち。頼んだラッパーの保存先と、決まった会話ごとの結果を持つ。"""

    def __init__(self, state_dir: Path, names: list[str], wait: float, hold: bool):
        self.roles = _roles(state_dir)
        self.attempt, self.start = uuid.uuid4().hex, time.time()
        self.deadline, self.wait = self.start + wait, wait
        self.size = int(limits.value("relay.transcript-tail", "count"))
        self.count = len(names)
        feature = handoff_ask.HOLD if hold else handoff_ask.ASK
        self.asked: dict[str, Path] = {}
        self.final: dict[str, dict[str, Any]] = {}
        for name in names:
            directory = registry.wrapper_dir(state_dir, name)
            if not identity.lock_held(directory / registry.LOCK_FILE):
                self.final[name] = handoff_ask.item(name, self.roles.get(name), handoff_ask.NOT_DONE, handoff_ask.NOT_RUNNING)
                continue
            state = registry.state_or_none(directory)
            if not handoff_ask.accepts(state, feature):  # 頼みを受けられない古いラッパーには書かず、待たない（#6674）
                self.final[name] = handoff_ask.item(name, self.roles.get(name), handoff_ask.NOT_DONE, handoff_ask.old_wrapper(state))
                continue
            handoff_ask.ask_conversation(directory, self.attempt, self.start, self.deadline, hold)
            self.asked[name] = directory

    def look(self) -> bool:
        """まだ決まらない会話の進みを読み、済んだものを決める。すべて決まったか。"""
        for name in self.asked.keys() - self.final.keys():
            row = _conversation_progress(name, self.roles.get(name), self.asked[name], self.size)
            if row is not None and row["done"]:
                self.final[name] = row
        return len(self.final) == self.count

    def close(self) -> list[dict[str, Any]]:
        """決まらなかった会話を済まなかったものに直し、頼みを消して、会話ごとの結果を名前の順で返す。"""
        for name in self.asked.keys() - self.final.keys():
            role = self.roles.get(name)
            row = _conversation_progress(name, role, self.asked[name], self.size) or handoff_ask.item(name, role, handoff_ask.WAITING)
            self.final[name] = handoff_ask.past_deadline(row, self.wait)
        return [self.final[name] for name in sorted(self.final)]

    def drop(self) -> None:
        for directory in self.asked.values():
            handoff_ask.drop_request(directory, self.attempt)


def ask_and_wait(state_dir: Path, names: list[str], wait: float, hold: bool) -> list[dict[str, Any]]:
    """動いているラッパーへ頼みを書き、すべてが済むか上限の秒まで待って、会話ごとの結果を名前の順で返す。待ちを終えたら頼みを消す。"""
    waiting = _Waiting(state_dir, names, wait, hold)
    tick = limits.value("relay.tick", "interval")
    try:
        while not waiting.look() and time.time() < waiting.deadline:
            time.sleep(min(tick, waiting.deadline - time.time()))
        return waiting.close()
    finally:
        waiting.drop()


def read_progress(state_dir: Path) -> list[dict[str, Any]]:
    """頼みを持つ動いているラッパーの、今の進み（名前の順）。"""
    roles = _roles(state_dir)
    size = int(limits.value("relay.transcript-tail", "count"))
    names = registry.busy_names(state_dir)
    rows = (_conversation_progress(name, roles.get(name), registry.wrapper_dir(state_dir, name), size) for name in names)
    return [row for row in rows if row is not None]


def _conversation_progress(name: str, role: Optional[str], directory: Path, size: int) -> Optional[dict[str, Any]]:
    """頼みがあれば、その進み。頼みが無ければ None。"""
    request = handoff_ask.read_request(directory)
    if request is None:
        return None
    return handoff_ask.progress(name, role, directory, request, registry.read_state(directory), size)


def _roles(state_dir: Path) -> dict[str, Optional[str]]:
    """登録簿の名前ごとの役（`ndf relay spawn --role`）。登録簿に無いラッパーは役を持たない。"""
    return {name: entry.get("role") for name, entry in registry.read_registry(hub.hub_dir(state_dir)).items()}


def parser(sub: Any, help_text: str) -> None:
    """`handoff` の parser を `sub` へ足す。"""
    p = sub.add_parser("handoff", help=help_text, description=help_text)
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("name", nargs="?", help="頼む名前つきのラッパー")
    target.add_argument("--all", action="store_true", help="動いているすべての名前つきのラッパーへ頼む")
    target.add_argument("--progress", action="store_true", help="待っている間の進みを会話ごとに読む（頼まない）")
    p.add_argument("--switch", action="store_true", help="引継ぎの後に会話を新しいものへ切り替える（--hold と一緒に、名前を渡して付ける）")
    p.add_argument("--hold", action="store_true", help="切り替えた新しい会話を、人の入力まで動かさずに待たせる（--switch と一緒に付ける）")
    p.add_argument("--wait", type=float, help="会話ごとに待つ上限の秒（--progress のほかは必須）")
