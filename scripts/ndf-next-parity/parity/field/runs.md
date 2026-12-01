# 手順で実行した結果（#3692 の実地の記録の根拠）

実地の記録（`records/p9-run.json`）のうち、根拠を `field/runs.md#run-<連番>` とした記録の出所である。過去の記録（`local-logs.md` とコメント・Pull Request）で結果の分からなかった行を、設計書の決定 5 の戻せる手順で 1 回ずつ実行した。作業場所のパス・アカウントの名前・認証情報は書かない。

どの実行も、導入先の NDF 11.1.1 の `ndf` と hook の入口を直に指して打った（PATH の `ndf` は別の作業場所の開発中の版を指していたため）。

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

## 未実行のまま残した行の扱い（2026-12-01、レーン le2e の進行を受け持つ AI とオーガナイザーが決めた）

単位 3 の作業が「判断が要る」として残した 4 点の扱いである。

| 残したもの | 扱い | 決めた者と理由 |
| --- | --- | --- |
| p9 で使われなかった Skill 22 個とエージェント 7 個 | 未実行の理由のまま残す。この単位では実行しない | 進行を受け持つ AI。受け入れ条件 1 の読み方で、未実行の行は理由があれば足りる |
| 後継の見当たらない旧いエントリポイント 20 行と data 1 行 | 調べて理由を書き直した（後継あり 18・外した 2・欠けていて #5063 を起票 1） | 進行を受け持つ AI |
| documentation モード・operation モード・Codex をホストにした実行・人のいない実行 | 未実行の理由のまま残す。Codex の導入先の更新（11.0.14 のまま）と `non-regression:4` の確認は、V の公開の後のリリース後テストで行う | 進行を受け持つ AI。人の承認・利用者の設定の書き換え・別の会話の起動が要り、この単位の作業で行えない |
| hook の守りの欠け（#5059） | 設計書の (a)「guard を足す」で進める。メインディレクトリの案内と秘密の拒否を hook へつなぐ変更を、この単位とは別の Pull Request で出す | オーガナイザー（計画 p9 の request-317 の回答）。AGENTS.md の方針が前提にしている守りのため |

この単位の作業で残す欠けは無い。
