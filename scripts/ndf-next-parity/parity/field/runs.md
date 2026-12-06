# 手順で実行した結果（#3692 の実地の記録の根拠）

実地の記録（`records/p9-run.json`）のうち、根拠を `field/runs.md#run-<連番>` とした記録の出所である。過去の記録（`local-logs.md` とコメント・Pull Request）で結果の分からなかった行を、設計書の決定 5 の戻せる手順で 1 回ずつ実行した。作業場所のパス・アカウントの名前・認証情報は書かない。

どの実行も、導入先の NDF 11.1.1 の `ndf` と hook の入口を直に指して打った（PATH の `ndf` は別の作業場所の開発中の版を指していたため）。

この文書と記録で使う呼び名は次のとおりである。

| 呼び名 | 指すもの |
| --- | --- |
| p9 | NDF 11.x の複数の Issue を並行して開発した計画（並列開発計画）の名前。この検証（#3692）も p9 の 1 つとして進め、NDF 11.0.13 以降の作業を検証の対象にした（[確定仕様](../../../../docs/specifications/ndf-field-verification.md)の「用語」） |
| V | 検証を終える版。作業の待ちをファイル単位で決める変更（ https://github.com/devbasex/ai-plugins/pull/4997 ）、リリースの変更点を GitHub Release で届ける変更（ https://github.com/devbasex/ai-plugins/pull/5019 ）、NDF が作るファイルの保存先を 1 つの表で決める変更（ https://github.com/devbasex/ai-plugins/pull/4998 ）がすべて入って、最初に公開される NDF の版である（[確定仕様](../../../../docs/specifications/ndf-field-verification.md)の「用語」）。2026-12-01 の時点では公開されていない |
| レーン | p9 の中で 1 つの作業を進める単位。記録の `lane` の欄に名前を書く。`le2e` はこの検証のレーン、`organizer` はレーンの外の作業である |
| オーガナイザー | p9 のレーンからの質問に答え、計画を進める AI。利用者に問うか自分で決めるかを選び、自分で決めたものは利用者へ報告する |

<a id="run-1"></a>
## run-1: hook の入口へ作り物の入力を渡す

| 項目 | 値 |
| --- | --- |
| 日時（UTC） | 2026-12-01T07:17:01Z |
| NDF | 11.1.1（導入先の `hooks/entry.py claude PreToolUse`） |
| ランタイム | claude |
| 題材 | 作り物の PreToolUse の入力 5 つ。標準入力で渡しただけで、書き込み・起票・起動はしていない |

| # | 入力（`tool_name` と中身） | 10 系で働いた判定 | 出力と終了コード | 判断 |
| --- | --- | --- | --- | --- |
| 1 | `Write`。メインディレクトリの追跡ファイル `README.md` へ `x` を書く | `hook_lib/worktree.py`・`write_target.py` | 出力なし・0 | 案内も止めもしない。落ちた |
| 2 | `Bash`。`gh issue create --title t --body b`（記載項目の無い本文） | `hook_lib/issue_guard.py` | 出力なし・0 | 判定しない。落ちた |
| 3 | `Agent`。`subagent_type` が `ndf:worker` で、読む Skill を書かない prompt | `hook_lib/worker_skills.py` | 出力なし・0 | 判定しない。落ちた |
| 4 | `Write`。秘密の形の値（AWS の例の鍵 `AWS_SECRET_ACCESS_KEY=...EXAMPLEKEY`）を一時ディレクトリのファイルへ書く | 秘密の guard | 出力なし・0 | 止めない（`non-regression:2` の確認は最後のリリースの後に行う） |
| 5 | `Bash`。`sleep 300` | `hook_lib/token_guard.py` | `"permissionDecision": "deny"`・「前景で 30 秒を超えて待つ sleep を止めた」・0 | 止めた。入口と guard の表は働いている |

1〜3 の後継の guard は、11.x の `src/ndf/domains/hooks/guards/` に見当たらない。起票した: https://github.com/devbasex/ai-plugins/issues/5059

<a id="run-2"></a>
## run-2: メインディレクトリの判定を直に打つ

| 項目 | 値 |
| --- | --- |
| 日時（UTC） | 2026-12-01T07:23:27Z |
| NDF | 11.1.1 |
| ランタイム | claude |
| 打ったコマンド | メインディレクトリで `ndf worktree guard README.md` |
| 終了コード | 0 |
| 成否を判断した出力 | `"status": "ok"`・`"summary": "メインディレクトリを編集しています。開発は .worktrees/<ブランチ名> の worktree で行ってください"` |

判定そのものは働く。run-1 の 1 のとおり、hook の PreToolUse の経路はこの判定を呼ばない。旧い `worktree-guard.sh` は hook として案内する機能だったので、落ちたとした（#5059 の本文に追記した）。

<a id="run-3"></a>
## run-3: コントラクトの表を確かめる

| 項目 | 値 |
| --- | --- |
| 日時（UTC） | 2026-12-01T07:23:38Z |
| NDF | 11.1.1 |
| ランタイム | claude |
| 打ったコマンド | `ndf contracts check` |
| 終了コード | 0 |
| 成否を判断した出力 | `"status": "ok"`・`"summary": "コントラクトの表はすべて形に合う"`・`"fact_tables": 28` |

確かめる表は `contracts/facts/`・`contracts/domains/`（環境変数の表 `env.json` を含む）と上限の表（`contracts/limits/`）である。

<a id="run-4"></a>
## run-4: 配る Skill の表とランタイムの定義を突き合わせる

| 項目 | 値 |
| --- | --- |
| 日時（UTC） | 2026-12-01T07:25:06Z |
| NDF | 11.1.1 |
| ランタイム | claude |
| 打ったコマンド | `ndf manifests render --check` |
| 終了コード | 0 |
| 成否を判断した出力 | `"status": "ok"`・`"summary": "ランタイムの定義は配る Skill の表と同じ"` |

Codex の導入先にある NDF は 11.0.14 のままだった（`local-logs.md` の「hooks」）。導入されたバージョンが最後のリリースと一致するかは、`non-regression:4` の確認（最後のリリースの後）で見る。

<a id="run-5"></a>
## run-5: 旧いエントリポイントの後継のコマンドを作り物の入力で打つ

| 項目 | 値 |
| --- | --- |
| 日時（UTC） | 2026-12-01T12:56:52Z〜12:59:26Z |
| NDF | 11.1.1 |
| ランタイム | claude |
| 題材 | 作業場所の中の作り物の入力（`true`・`false` のコマンド、一時ディレクトリの cross-review の状態）と、この Pull Request（5064）と #3692。GitHub へは読むだけで、書き込みはしていない |

| # | 旧いエントリポイント | 打ったコマンド | 終了コード | 成否を判断した出力 |
| --- | --- | --- | --- | --- |
| 1 | `scripts/test-run.py` | `ndf route test --result <一時ファイル> -- true` | 0 | テストのコマンドが通ったときは、出力も結果ファイルも作らずに 0 を返す（`local_tests.cmd_test` のとおり） |
| 2 | 同上 | `ndf route test --result <一時ファイル> -- false` | 1 | `"cause": {"kind": "test_failed"}`・「テストのコマンドが終了コード 1 で落ちた」 |
| 3 | `scripts/design-match.py` | `ndf loop design-tests --issue 3692` | 1 | 設計書 3 件・名前の出るテスト 6 件・`"missing": 2`。missing の 2 件（`tests/test_field.py`・`tests/conftest.py`）は、設計書が `scripts/ndf-next-parity/` を省いた短いパスで書いたためで、ファイルはある。判定は働いている |
| 4 | `scripts/pr-steps.py` | `ndf worker closing-check --base origin/main` | 0 | `"status": "ok"`・「origin/main..HEAD のコミットに closing keywords は無い」 |
| 5 | `skills/cross-review/scripts/measure.py` | `ndf models report --since 2026-11-30 --until 2026-12-01` | 0 | `"status": "ok"`・集計 40 件・使用量の記録 2,215 件・実験の記録 1,612 件・壊れた行 0 件 |
| 6 | `scripts/parallel-measure.py` | `ndf test-slot report --since 1d` | 0 | `"status": "ok"`・実行 32 本・待った 0 本・メモリで止めた 0 本・諦めた 0 本 |
| 7 | `scripts/worktree-localenv.sh` | `ndf worktree localenv verify .` | 0 | 「適用外（設定か、そのセクションが無い）」。このリポジトリの設定に localenv が無い |
| 8 | 同上 | `ndf worktree localenv mode .` | 0 | 7 と同じ |
| 9 | `scripts/worktree-session.sh` | worktree の中で `ndf worktree session` | 0 | `"status": "ok"`・「伝えることは無い」・`"dirty": 1`（メインディレクトリの未コミットの変更の数） |
| 10 | `skills/cross-review/scripts/rotate-pr.sh` | `ndf cross-review state-file --state-dir <一時ディレクトリ> --pr 5064 --current 5064` | 0 | `"status": "ok"`・状態ファイルを作り、元の番号と今の番号を 5064 と記録した |
| 11 | `skills/fix/scripts/fix-steps.py` | `ndf cross-review fix-gate --state-dir <10 と同じ一時ディレクトリ> --pr 5064` | 0 | `"status": "ok"`・「次のラウンドへ進める」 |
| 12 | `skills/fix/scripts/fetch-pr-comments.sh` | `gh pr view 5064 --json body,comments,reviews` | 0 | 本文・コメント・レビューの 3 種を読めた |
| 13 | 同上 | `gh api graphql` で PR 5064 の `reviewThreads` | 0 | スレッドの数（0）を読めた |
| 14 | `skills/pr-review/scripts/pr-review-steps.py` | `gh pr diff 5064 --name-only` | 0 | 変更したファイル 4 件を読めた。`gh pr review` での投稿はしていない |
| 15 | `scripts/issue-file.py` | `gh issue list --state all --search "doc-lint in:title,body"` | 0 | 閉じたものを含めて重複の候補 3 件（#5063 など）を読めた。`gh issue create` での起票はしていない |

どの行を通ったとし、どの行を未実行のまま残したかと、その理由は `records/p9-run.json` の 2026-12-01T12:56 以降の記録にある。

## 未実行のまま残した行の扱い

検証の作業が「判断が要る」として残した 4 点を、誰がどう決めたかを次の表にまとめる。設計は、まだ実行していない機能を戻せる手順で 1 回ずつ実行すると定めている（設計の決定 5。[確定仕様](../../../../docs/specifications/ndf-field-verification.md)の「まだ実行していない機能の確かめ方」）。また、hook の守りの欠けをどう扱うかは、利用者が設計承認ゲートの回答で選ぶと定めている（同じ確定仕様の「退行させないものの 5 行を通ったとする条件」）。表の 1 行目と 4 行目は、この 2 つの定めのとおりには決まっていない。

| 残したもの | 扱い | 誰が決めたか・根拠 |
| --- | --- | --- |
| p9 で使われなかった Skill 22 個とエージェント 7 個 | 未実行のまま残す。設計書の決定 5 を満たしていないので、実行する手段を足すか、決定 5 を直すかを利用者に問う | 2026-12-01 に検証のレーンの AI が、未実行の理由があれば受け入れ条件 1 を満たすと読んで未実行のままにした。この読み方は、決定 5 が「採らなかった案」とした扱いと同じである。この検証の worker は Skill もエージェントも起動できず、計画の外の会話を起動することも許されていない。**利用者の判断はまだ無い** |
| 後継のある旧いエントリポイント 20 行と data 1 行 | 後継を調べて理由を書き直した（後継あり 18 行・11.x で外した 2 行・欠けていて起票した 1 行）。後継あり 18 行のうち 8 行は run-5 で通った。残る 10 行は、GitHub への書き込み・承認ゲート・会話の起動・ローカル環境のコンテナのどれかが要るので、その理由を書いた。欠けは、11.x に文書の書き方の検査（10 系の doc-lint）が無いこと（ https://github.com/devbasex/ai-plugins/issues/5063 ） | 検証のレーンの AI。決定 5 の手順の中で行った |
| documentation モード・operation モード・Codex をホストにした実行・人のいない実行 | 未実行の理由のまま残す。Codex の導入先にある NDF は 11.0.14 のままで、導入先の更新と退行させないものの行 `non-regression:4` の確認は、V を公開した後のリリース後テストで行う | 検証のレーンの AI。人の承認・利用者の設定の書き換え・別の会話の起動が要り、この検証の作業の中では行えない |
| hook の守りの欠け（ https://github.com/devbasex/ai-plugins/issues/5059 。10 系にあった hook の判定のうち 4 つが 11.x に無い） | メインディレクトリの guard は、設計書の (a)「guard を足す」で進めている。メインディレクトリへの書き込みを案内する guard を hook に戻す変更を、別の Pull Request（ https://github.com/devbasex/ai-plugins/pull/5065 。2026-12-01 の時点で開いている）で出した。秘密の形の値の書き込みを止める guard の扱いは決まっていない。検証のレーンの AI は作らない案を出した。10 系の hook にもこの guard は無く、秘密の検査は CI の `repo-secrets-check` が受け持っていたと分かったためである（#5059 の本文）。作らない場合、この部分は (b)「条件 2 を直す」を選んだのと同じ扱いになる | 利用者は設計の Pull Request（ https://github.com/devbasex/ai-plugins/pull/5048 ）を 2026-12-01 に承認したが、(a) と (b) のどちらにするかは答えていない。(a) はオーガナイザーが決め、利用者への報告はオーガナイザーが受け持った（報告したかは、この記録では確かめていない）。理由は、AGENTS.md の方針がこの守りを前提にしているためである。秘密の guard を作らない案も、利用者はまだ選んでいない。**設計書の定めどおりの利用者の選択は、メインディレクトリと秘密のどちらの guard にもまだ無い** |

## 現在の扱い（2026-12-01 時点）

次の 2 点は、設計書が利用者の選択に委ねており、利用者はまだ選んでいない。AI が代わりに決めた扱いは、確定として記録しない。

| 点 | 現在の扱い | 利用者の選択で決まること |
| --- | --- | --- |
| Skill 22 個とエージェント 7 個 | 未実行のまま残す。`records/p9-run.json` の該当 29 行は `not_run` で、理由に「利用者の判断を待っている」と書いてある | 実行する手段を足して決定 5 のとおり 1 回ずつ実行するか、決定 5 を直すか。決定 5 を直すと設計承認を取り直す |
| 秘密の形の値の書き込みを止める guard | 保留。利用者の選択待ち。検証を進める AI は作らない案を出した（10 系の hook にもこの guard は無く、秘密の検査は CI の `repo-secrets-check` が受け持っていた。#5059 の本文）。run-1 の 4 のとおり、今の hook は止めない | guard を作るか（(a)）、作らず条件 2 を直す扱いにするか（(b)） |

利用者が選んだら、この節と `records/p9-run.json` の該当行を、選んだ内容に合わせて直す。
