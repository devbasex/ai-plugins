import os
import sys

from ndf.adapters import claude, claude_choice, model_chooser, redmine
from ndf.cli import main
from ndf.domains.records import issues_entry, usage
from ndf.domains.relay import plan_claude
from ndf.progress import command

# 下の層の call_claude は中継の部品を読めないので、全層より上のエントリポイントで確かめを差し込む（#3604 #3864 の U12）
claude.set_relay_checks(plan_claude)
# 起動した子の使用量の行も、下の層は使用量ログの部品を読めないので同じ所で差し込む（#1959 の決定 6）
claude.set_launch_recorder(usage)
# 起動のモデルと effort を選ぶ処理も、下の層の起動の部品が読めないので同じ所で差し込む（#2944）
claude_choice.set_launch_chooser(model_chooser)
# Issue の文書の移行と片付けも、progress は domains を読めないので同じ所で差し込む（#5300 の決定 3・5）
command.set_issue_docs(issues_entry)
# Redmine の API キーは起動の直後（引数を読む前）に環境から外して持ち、子のプロセスへ引き継がない（#5418）。
# 子の表の X0（cli.py）は AD3 の adapters を読めないので、全層より上のこの所で呼ぶ
redmine.take_key(os.environ)
sys.exit(main())
