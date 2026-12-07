# ndf progress: 工程が incomplete で止まると wait・next が gaps の無い結果で「結果の形の誤り」になり、結果 JSON を返さない（#4336）

元の Issue: https://github.com/devbasex/ai-plugins/issues/4336

題の意味: 11.2.0 までは、工程「Pull Request」など、プランを持たない工程が停止理由 `incomplete`（確かめの記録や材料に欠けがある）で止まると、待ちのコマンド `ndf progress wait`・`ndf progress next` が、欠けの一覧（`gaps`）の無い結果を組んだ。結果 JSON の決まりは `incomplete` のときに欠けの一覧を必須としているので、コマンドは結果 JSON を返さずに「結果の形の誤り」を出して終わった。この形は 11.2.1 で直った。

この Issue の要求と受け入れ条件は、根本原因が同じ #4336・#4592 を束ねたまとめ Issue（ https://github.com/devbasex/ai-plugins/issues/5393 ）の要求仕様書 [issues/issue-5393-requirements.md](issue-5393-requirements.md) に書いた。

このファイルは、検査を通すためだけに置いている。要求と受け入れ条件を書く工程の出力を調べる検査は、Issue ごとのパス（`issue-<番号>-requirements.md`）にファイルがあることを求め、まとめ Issue の要求仕様書のパスだけでは通らないためである（ https://github.com/devbasex/ai-plugins/issues/5140 ）。
