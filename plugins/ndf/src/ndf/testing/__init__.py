"""テスト基盤（#1142 の T1）。

- 同時実行のスロット: `weight`（重さの判定）・`limits`（上限の値）・`capacity`（マシンから決める既定）・`machine`（作業マシンの CPU とメモリ）・
  `outside_load`（外の負荷）・`workers`（実行器のワーカーの数）・`slots`（スロットの取得・待ち・メモリの監視）・
  `records`（スロットの記録の追記と集計）・`command`（サブコマンド `test-slot`）
- 隔離と揺れない待ち: `isolation`（本物の状態の保存先への書き込みを拒む部品。pytest に依らず、テストの前提 `forbid_real_state` は `tests/testing/_real_state.py` が持つ）・`waits`（待たずに戻ることの確かめ）
- テスト環境の回収の判定: `testenv`
- 範囲のテスト: `scoped`（設定の `scope_command` のキーと、範囲の判定）
- 振る舞いの確認の起動: `behavior`
"""
