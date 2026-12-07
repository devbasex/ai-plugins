# #4592 の要求仕様書: まとめ Issue #5393 の要求仕様書を指す

元の Issue: https://github.com/devbasex/ai-plugins/issues/4592

Issue の題: 「読み手役が incomplete で止まると ndf progress wait が gaps の無い結果を返し、形の誤りになる」。題は、起票した時点（11.0.43）の不具合を書いたもので、今の振る舞いではない。

題の意味: 11.2.0 までは、工程「設計」の読み手役のステップ（AI が想定の読み手になって文書を読み、通じるかを確かめるステップ）が停止理由 `incomplete`（確かめの記録や材料に欠けがある）で止まると、待ちのコマンド `ndf progress wait` が、欠けの一覧（`gaps`）の無い結果を組んだ。結果 JSON の決まりは `incomplete` のときに欠けの一覧を必須としているので、コマンドは結果 JSON を返さずに「結果の形の誤り」を出して終わった。原因は 11.2.1 で直した。

#4592 のコメントには、もう 1 つの止まりがある。実装のプランの受け入れ条件の確かめのステップ（`ndf loop acceptance check`）が、受け入れ条件の確認の記録が無いときに、欠けを持つ `incomplete` で返らず、「結果 JSON の形が違う（'gaps' is a required property）」で止まった。この止まりが今も起きないかは、まだ確かめていない。確かめたことになるのは、まとめ Issue の受け入れ条件 6 のテスト（確かめのコマンドの本物の停止結果をプランのステップに読ませ、プランの停止結果と `ndf progress wait` の結果がコントラクトの検査を通り、欠けに条件が 1 件ずつ載ることを見る）が通ったときである。

この Issue の要求と受け入れ条件は、根本原因が同じ #4336・#4592 を束ねたまとめ Issue（ https://github.com/devbasex/ai-plugins/issues/5393 ）の要求仕様書 [issues/issue-5393-requirements.md](issue-5393-requirements.md) に書いた。

このファイルは、検査を通すためだけに置いている。要求と受け入れ条件を書く工程の出力を調べる検査は、Issue ごとのパス（`issue-<番号>-requirements.md`）にファイルがあることを求め、まとめ Issue の要求仕様書のパスだけでは通らないためである（ https://github.com/devbasex/ai-plugins/issues/5140 ）。
