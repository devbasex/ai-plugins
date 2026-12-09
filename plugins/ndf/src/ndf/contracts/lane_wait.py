"""ターンを終える合図（#5350）: 並列開発計画のレーンで、NDF のコマンドが自分では進められない待ちに入ったときに結果の要約へ入れる 1 文。

フェーズの待ちの結果（`progress.run_view.phase_report`）・計画へ出したリリース承認ゲートの結果（`progress.gate.entry.present`）・
レーンの `/goal` の終わりの条件（`progress.lane.launch.GOAL_END`）・本文の待ちの検査（hook の `stop_wait`）が同じ文を読む。
hook が読むので、ほかのモジュールを読み込まない。
"""

TURN_END = "応答を終える（耐久ワークフローが起動し直す）"
