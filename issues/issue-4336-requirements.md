# #4336 の要求仕様書: まとめ Issue #5393 の要求仕様書を指す

元の Issue: https://github.com/devbasex/ai-plugins/issues/4336

Issue の題: 「ndf progress: 工程が incomplete で止まると wait・next が gaps の無い結果で「結果の形の誤り」になり、結果 JSON を返さない」。題は、起票した時点（11.0.26）の不具合を書いたもので、今の振る舞いではない。

題の意味: 11.2.0 までは、プランを持たない工程（ステップの列を持つプランの JSON を流さず、スクリプト・Skill・worker を直に流す工程。工程「Pull Request」など）が停止理由 `incomplete`（確かめの記録や材料に欠けがある）で止まると、待ちのコマンド `ndf progress wait`・`ndf progress next` が、欠けの一覧（`gaps`）の無い結果を組んだ。結果 JSON の決まりは `incomplete` のときに欠けの一覧を必須としているので、コマンドは結果 JSON を返さずに「結果の形の誤り」を出して終わった。この形は 11.2.1 で直った。

直った後も要求が残るのは、直った振る舞いを、利用者が打つコマンドを通して確かめたテストが無いためである。今回は、次の 3 つを確かめる。

- 工程の進み具合を待つコマンド `ndf progress wait` と、工程を進めるコマンド `ndf progress next` の結果に、足りなかった記録や材料（欠け）が載ること
- 履歴を表示するコマンド `ndf progress show` にも、その欠けが残ること
- 実装の完了条件を確認するステップ（`ndf loop acceptance check`）が止まったときも、確認の記録が無い条件が停止結果に載ること。この経路は、別の不具合報告（ https://github.com/devbasex/ai-plugins/issues/4592 ）のコメントで見つかったもので、同じ原因なのでここで一緒に確かめる

詳しい完了条件は、下にリンクしたまとめ Issue の要求仕様書の受け入れ条件 1〜7 にある。

この Issue の要求と受け入れ条件は、まとめ Issue（ https://github.com/devbasex/ai-plugins/issues/5393 ）の要求仕様書 [issues/issue-5393-requirements.md](issue-5393-requirements.md) に書いた。まとめ Issue は #4336 と #4592（読み手役のステップと、実装のプランの受け入れ条件の確かめのステップが `incomplete` で止まると、`ndf progress wait` が同じ形の誤りで終わった報告）を束ねる。2 つに共通の根本原因は、工程を失敗にする記録（工程のイベント）が欠けを持たず、待ちのコマンドがその記録から欠けの無い結果を組んだことである。

このファイルは、検査を通すためだけに置いている。要求と受け入れ条件を書く工程の出力を調べる検査は、Issue ごとのパス（`issue-<番号>-requirements.md`）にファイルがあることを求め、まとめ Issue の要求仕様書のパスだけでは通らないためである（ https://github.com/devbasex/ai-plugins/issues/5140 ）。
