# 用語集: NDF の作り直し（`ndf-rebuild`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

#1142 の作り直し（ndf-next）と、旧いプラグインからの入れ替えの語。子の表・振り分け表・11.x の子

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| 一時コピーの検査 | — | 新しいプラグインを、名前とディレクトリを入れ替えの後の形（`ndf`）にした一時ディレクトリへコピーし、検査とテストを打つこと | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
| プラグインの入れ替え | — | 作り直した `plugins/ndf-next/` を 1 本の PR で `plugins/ndf/` へ `git mv` し、名前とバージョンを替えること。取得元とプラグイン名は変えない。「入れ替え」と略す | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild-libraries.md` |
| 旧いプラグイン | — | #1142 の作り直しの前から配っている NDF のプラグイン（`plugins/ndf/`）。作り直した `plugins/ndf-next/` と区別して呼ぶ | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-closed-children-subcommands.md` |
| 機能の対応表 | — | 旧いプラグインの機能 1 つを 1 行に持ち、ルートの子・作らない理由・試走の結果を持つ表。保存先は NDF 自身の開発の `scripts/ndf-next-parity/parity/features.json` で、ndf-next のリリース対象に置かない | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-repo-neutral-defaults.md` |
| 実地の結果 | — | NDF を導入した環境で実際の Issue の作業か検証の手順に使ったときに、機能が通った・落ちた・未実行（実行して確かめていない）のどれだったか。CI のテストと入れ替えの前の試走の結果は含まない | — | — | — |
| 実地の記録 | — | 実地の結果を、対象・バージョン・レーン・根拠とともに 1 件ずつ足していく記録。保存先は NDF 自身の開発の `scripts/ndf-next-parity/parity/field/records/` | — | — | — |
| 子の表 | — | #1142 の作り直しの子の Issue を、記号ごとに番号・サブパッケージ・先に必要な子・順番・レーン・閉じたかで持ち、共有の表の書き込み元も持つ表（`plugins/ndf/src/ndf/checks/children.json`）。この表が SSOT である | — | — | `docs/ndf/detail/settings.md` |
| 入れ替えの前の試走 | — | プラグインの入れ替え（S2 #3304）の前に、`plugins/ndf-next/` だけを読む起動でスプリントを流し、機能の対応表の行ごとに機能が届くかを確かめること（T2 #3411） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-closed-children-subcommands.md` |
| 移す | — | 旧いプラグインの関数の振る舞い（入力・判定・書くファイルの保存先と形）を変えずに、新しいプラグインのモジュールへ書き直すこと。旧いプラグインのファイルは変えない | — | — | `docs/ndf/detail/relay.md` |
| 旧い保存先 | — | 10 系の NDF（今の `plugins/ndf/`）が状態を書く保存先（14 種）。プラグイン名を含む保存先（`~/.local/state/ndf`・`.git/ndf/state`・`~/.claude/ndf/relay.py` など）が新しい NDF の保存先と同じパスになるのは、入れ替えでプラグイン名が `ndf` になった後である。リポジトリの `.ndf/` のように名前を含まない保存先は、入れ替えの前から新しい NDF と同じパスを使う。同じパスになることと退避することは別で、新しい NDF が最初の起動で退避するのは状態のホーム（`~/.local/state/ndf`）とチェックアウトの保存先の 2 つだけである。チェックアウトの保存先は、この退避の時点では `.git/ndf/state` で、後に `.ndf/var/state` へ移した。ほかの重なる保存先（共有の設定ディレクトリの `relay.py`・statusline、リポジトリの `.ndf/`）は退避せずに扱いの規則に従う | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-closed-children-subcommands.md` |
| 新しいプラグイン | — | 入れ替えまでの間、`plugins/ndf-next/` に作る作り直しの側のプラグイン。開発の間の名前は `ndf-next` | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
| 文書のルート | — | プラグインの入れ替えで中身や参照が古くなる文書ごとに決めた、扱い（そのまま移す・書き直す・固定の URL へ向ける・archive へ移す）とオーナーの子と時期 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/ndf-swap-doc-destinations.md` |
| 入れ替えの起点のコミット | — | 入れ替えの PR が分かれた main のコミット（git merge-base origin/main HEAD）。今のプラグインがそのまま残り、入れ替えで切れるリンクの書き換え先の固定の URL に使う | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
| 非公開の参照 | — | 公開のリポジトリや公開の Issue に入っている、非公開リポジトリへの完全な参照・手元のアカウント名・個人のメール。一覧には場所と分類だけを書き、値を写さない | — | — | `plugins/ndf/skills/release/references/release-steps.md` |
| プラグインの定義 | — | プラグインの `plugin.json` が持つプラグイン名とバージョン | — | — | `docs/ndf/detail/install.md` |
| 初期構成 | — | 新しいディレクトリに最初に置く `plugin.json`・依存の lock・エントリポイント・CI のジョブ・テストの保存先（#1142 の子 X0）。スケルトン（SKILL.md の bash）とは別 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
| レビューの項目 | — | 設計レビューの Issue の本文（進行のセクションより前）にある、取り消し線の無いチェックボックスの行 1 つ（#1142 の作り直し） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
| ルートの表 | — | レビューの項目ごとに、ルートの子・順番・新設か追補か・要求の行を持つ 1 つの表（#1142 の作り直し） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
| 追加の子 Issue | — | 閉じた子へ足す作業を、元の子の名前に + を付けて別の子にしたもの（例: X1+） | 追補の単位 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild-review-scope.md` |
| 要求の行 | — | #1142 の要求仕様の行番号か受け入れ条件の番号。レビューの項目の根拠になる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild-review-scope.md` |
| 目的の物差し | — | 作り直しの目的（AI の判断をスクリプトへ移す・使用量を減らす）を測るスクリプトと規則 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild-review-scope.md` |
| 選択の記録 | — | ルートを選ぶたびに 1 行残す事象。選んだ主体（スクリプト・conductor・人）・規則の番号・ルートを持ち、目的の物差しが数える（#1142 の作り直し） | — | — | `docs/ndf/detail/ai-launch.md` |
| 閉じる証拠 | — | 解消する Issue を閉じるときに添える 1 つの証拠。改善の証拠・消えたコードのパス・再現しない記録のどれか（#1142 の作り直し） | — | — | `docs/ndf/detail/backlog.md` |
| 振り分け表 | — | #1142 の設計レビューの全項目と要求の行について、ルートの子とバージョン（11.0.0 か 11.x）を持つ表。ルートの表と要求の受け入れ条件のオーナーの表から成る。ルートは各子の Issue の本文へ写した（docs/specifications/ndf-rebuild-review-scope.md の決定 109） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild-review-scope.md` |
| 11.x の行 | — | 振り分け表でバージョンの列が 11.x の行。11.0.0 を出した後に解く（#1142 の作り直し） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild-review-scope.md` |
| 閉じた子 | — | ルートの子のうち、設計を書く時点で GitHub の Issue の状態が CLOSED のもの。子の表のコピーの closed では判定しない（#3388） | — | — | `docs/ndf/detail/settings.md` |
| 多観点レビュー | — | 観点ごとに独立したレビュー役を並列に立て、設計の抜けを探すレビュー。ラウンドを重ねて磨く cross-review とは別の場（#3388） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
| 起票の前に人へ見せる場 | — | 多観点レビューの範囲の外の指摘を分類し、分類ごとの目指す姿と受け入れ条件の案を、設計承認ゲートの承認資料のセクション「多観点レビューの分類」に載せる場。人が回答した承認ゲートの後にだけ起票する（#3388） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
| 11.x の対応表 | — | 振り分け表の 11.x の行ごとに、11.x でのルート（11.x の子の記号・開いている Issue・作らない理由のどれか 1 つ）を持つ #3388 の表。11.x の行のルートの SSOT（#3388） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild-review-scope.md` |
| 11.x の子 | — | 11.0.0 を出した後に着手する子の Issue。記号は Z<数> で、ラベル rebuild-1142 を付けない（#3388） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild-review-scope.md` |
| 外からの参照 | — | `plugins/ndf/` の外にあって、`plugins/ndf/` の中のパスを名指しするもの（workflow・`.ndf/*.json`・根の検査のスクリプト・指示書・ISSUE_TEMPLATE・`docs/`）。実行する参照・作り直す生成物・根の検査のテスト・文書の 4 種類に分ける。実行する参照は、書き換えの表と検査をプラグインの入れ替えより前に main へ入れ、書き換えそのものは入れ替えの PR で行う | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
