"""cross 系（cross-review・cross-refactoring）の収束ループが共通に使う部品。

- `participants`: 相手役の割り当て（ランタイムの表の既定の席から、修正担当を除く）と、相手役の 1 回の起動の組み立て
- `oscillation`: 指摘の同じさのキーと、振動（前々ラウンドの指摘が前ラウンドで消えて戻った）の判定
- `worktree`: 作業場所の worktree の登録の確かめ・オーナー（ホストと時刻）つきの lock・オーナーのいない lock の片付け・
  再開の前の確かめ・origin への同期・片付け
- `workspace`: PR の head から切り離した作業場所の用意・専用の作業場所の同期・片付け（#4912）
- `location`: 作業場所の保存先（保存先の表の行 `cross-work`。#3106）

作業ごとの部品（`ndf.domains.crossreview` など）はここを使い、兄弟の `domains` を import しない。
"""
