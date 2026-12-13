import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Optional

from ndf.adapters import claude, claude_choice, model_chooser, redmine
from ndf.cli import main
from ndf.core import acceptance_port
from ndf.domains.records import issues_entry, usage
from ndf.domains.relay import plan_claude
from ndf.domains.tickets import progress_port
from ndf.progress import command, tickets_port


def _ticket_bodies(main_dir: Path, issues: Sequence[int]) -> Mapping[int, Optional[str]]:
    """`loop/acceptance` はチケットの本文を読むコマンドだけが使うので、起動のたびには読み込まず、呼ばれたときに読み込む。"""
    from ndf.domains.loop import acceptance

    return acceptance.ticket_bodies(main_dir, issues)


# 下の層の call_claude は中継の部品を読めないので、全層より上のエントリポイントで確かめを差し込む（#3604 #3864 の U12）
claude.set_relay_checks(plan_claude)
# 起動した子の使用量の行も、下の層は使用量ログの部品を読めないので同じ所で差し込む（#1959 の決定 6）
claude.set_launch_recorder(usage)
# 起動のモデルと effort を選ぶ処理も、下の層の起動の部品が読めないので同じ所で差し込む（#2944）
claude_choice.set_launch_chooser(model_chooser)
# Issue の文書の移行と片付けも、progress は domains を読めないので同じ所で差し込む（#5300 の決定 3・5）
command.set_issue_docs(issues_entry)
# progress がチケットを読み書きする部品も、progress は domains を読めないので同じ所で差し込む（#5418）
tickets_port.set_tickets(progress_port.ProgressTickets())
# チケットの本文を手元の確認の記録と合わせて読む処理も、release は loop を読めないので同じ所で差し込む（#5418）
acceptance_port.set_reader(_ticket_bodies)
# Redmine の API キーは起動の直後（引数を読む前）に環境から読んで持ち、記録で伏せる。子のプロセスへはそのまま受け継がせる（#5591）。
# 子の表の X0（cli.py）は AD3 の adapters を読めないので、全層より上のこの所で呼ぶ
redmine.take_key(os.environ)
sys.exit(main())
