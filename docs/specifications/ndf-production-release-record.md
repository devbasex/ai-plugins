# 本番のリリースプランが書くリリース記録: リリースの後に本番のリリースの PR へ記録を残し、まとめの close がそれを読んで閉じる条件 1 を判定する

## 目的

- **スクリプトで組む本番のリリースプラン（`release.form: package-plugin`）は、リリースの後に本番のリリースの
  Pull Request（`release/v<版>` → ベースブランチ）へリリース記録（`## リリース記録`）をコメントで 1 件書く。**
- **書けた本番のリリースの PR は、プランの報告の `Pull Request` に載る。** まとめの `close` ステップは
  `{queue_record}`（まとめを流し始める時点に queue がリリース記録を置いた PR を探して埋める）からその PR を `--record-pr` に受け取り、`sprint-close.py` が記録から閉じる条件 1 を判定する
- **記録の書き込みが落ちても、リリースはやり直さない。** やり直せるのは記録を書くステップだけである
- **`pace: normal` のスプリントでも、`new sprint` がリリース承認ゲートと本番のステージ（計画名 `release-prod`）まで目録へ書き出す。**
  リリース承認ゲートの後に conductor が組み立てるコマンドは無く、目録の「本番」のステージの `command`（`--done` を含む。#1426）を打つだけで
  リリースが流れる（#1914。「`pace: normal` のスプリントの本番のステージ」）
- **並列開発計画のレーンでは、本番のステージをリリースの依頼のプランに置き換える。** レーンはリリース承認ゲートを置かず、リリースを
  オーガナイザーへ頼む（#2436。下の「並列開発計画のレーンの本番のステージ」）

例: 版 `10.17.30`（本番のリリースの PR は #1268。記録が無く、課題を手で閉じた版である）を今のプランで出したとき。
直前の正式版は `10.17.29`。スプリントの PR は実際には 13 本あるが、説明のため #1260 と #1262 の 2 本に絞る。

| 順 | 起きること |
| --- | --- |
| 1 | `release` ステップ（`release-steps.py release --channel prod`）が本番チャネルへマージする。タグ `ndf--v10.17.30` と GitHub Release は、`delivery` の行の `publishes_release` が真なら CD（`.github/workflows/release-cd.yml`）が作り、無ければこのステップが同じ公開の処理で作る |
| 2 | `cd-result` ステップが CD の結果を読み、`record` ステップが `release-steps.py record --version 10.17.30 --prs 1260 1262 --cd-result <ファイル>` を打つ。公開物とマージ済みの `release/v10.17.30` の PR を確かめ、その PR へ下の記録をコメントで書く |
| 3 | 結果 JSON の `metrics.release_pr_url` を、プランの `pr_from` がプランの `Pull Request` へ移す |
| 4 | `verify` → `cleanup` を経て、報告に `- Pull Request: <本番のリリースの PR の URL>` が残る |
| 5 | まとめの `close` ステップの `--record-pr` が、その PR の番号で埋まる。`sprint-close.py` が最後の記録の `段階: 本番` を読み、閉じる条件 1 を満たす |

```markdown
## リリース記録

段階: 本番（リリース承認ゲートの承認の後、2026-09-26 19:56 に ndf--v10.17.30 を出した）
版: 10.17.29 → 10.17.30（タグ ndf--v10.17.30。直前はタグ ndf--v10.17.29）
スプリント: PR #1260 / #1262
```

**記録の形・スプリントを閉じる手順・閉じる条件は Skill が正である。** ここに書き写さない。

| 何を | 正本 |
| --- | --- |
| リリース記録の形（見出しと 3 行。CD の結果を読んだときは `CD の結果:` の行が足される）・置く側・置き場所 | [`progress-tracking` の SKILL.md](../../plugins/ndf/skills/progress-tracking/SKILL.md) の「リリース記録」 |
| スプリントを閉じる手順と閉じる条件（条件 1 = `段階:` が `本番` か `デプロイなし`、条件 2 = リリース後テスト） | 同上の「スプリントを閉じる」「閉じる条件」。決定の理由は [ndf-cleanup-and-bundle-closing.md](ndf-cleanup-and-bundle-closing.md) |
| 本番のリリースプランのステップの並び（`release` → `cd-result` → `record` → `verify` → `cleanup`）と `judge-record` | `release` の [`references/form-package-plugin.md`](../../plugins/ndf/skills/release/references/form-package-plugin.md) |
| 手で `/ndf:release` を通す経路の記録の書き方 | [`release` の SKILL.md](../../plugins/ndf/skills/release/SKILL.md) の「リリース記録」 |
| プランのステップの鍵 `pr_from` の書き方 | [`supervise_lib/plan.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/supervise_lib/plan.py) のプランの書き方の説明 |
| `dist_record.py` の位置づけと呼び手 | [`plugins/ndf/scripts/lib/README.md`](../archive/scripts-lib/README.md) |

この文書が扱うのは、Skill に書かない `release-steps.py record` の契約、常に成り立つ条件、`pr_from` の振る舞い、
決定の理由、テスト観点である。

## 用語

定義は [用語集](../glossary.md) が正である（`.ndf/glossary.json` の `document`）。この文書で使う語は
「リリース記録」「リリースプラン」「スプリント課題」である。

## 対象範囲

| 扱う | 扱わない |
| --- | --- |
| `supervise.py new release --channel prod` が `package-plugin` から組む本番のリリースプランと、それを使うスプリントのまとめ（利用先のリポジトリでも、同じ宣言を置けば働く） | 開発版のリリースプラン（`段階: 検証` の記録は書かない。`close` ステップは本番のリリースの PR しか読まない） |
| `release-steps.py record`・`lib/dist_record.py`・`release_lib/record.py`・ステップの鍵 `pr_from` | リリース後テストのブロック（`## リリース後テスト`）の中身。本番のリリースプランはこれを書かない（まとめの `release-verify` が `/ndf:release-verification` に書かせる。#1683・#1870） |
| 本番チャネルへ入れるリリースプランの `record`（`record --promote`。#837・#1870） | 手で届ける経路・`--record-pr 0` / `unknown` の経路（merge・manual・検証の環境だけ）の記録 |
| `pace: normal` の `new sprint` が雛形の経路でリリース承認ゲートと本番のステージを書き出すこと | `pace: fast` / `auto` の本番のステージ（先頭が MVV 判定の本番のプラン。`fast_sprint_plans`・`auto_sprint_plans`）、雛形の無い経路（`route_waves`）・手動反映の本番系 |
| | `sprint-close.py` の引数・結果 JSON・閉じる条件（変えていない） |

プラグイン名・ベースブランチ・本番チャネルは `.ndf/supervise.json` の `release.plugin` と `.ndf/worktree.json` から
読む。この仕様のための設定は無い。`pace` によらず、本番のステージを通るすべてのモードで働く。

## 背景

本番のリリースプランは記録を書かず、報告に Pull Request も残さなかった。そのため `{queue_pr:release-prod}` は `0` に
置き換わり、`sprint-close.py` は `--record-pr 0` のとき閉じる条件を見ない。手で打つ `/ndf:release` は記録を書くが、
スクリプトで組んだプランには書き手が無く、conductor が `gh issue close` を手で打っていた（10.17.29・10.17.30・
10.17.55・10.17.57）。書き手を足すだけでは足りず、まとめが記録の PR を受け取れるところまでがこの仕様に含まれる。

`--with-verification` 付きの `close` ステップは、リリース後テストのブロックが無いため、課題を「本番の版のリリース後
テストの記録が無い」で `kept_open` にする。`kept_open` の理由が「リリース記録が読めない」でなくなることが、この仕様の
働いた印である（課題を閉じるまでは #1683 が扱う）。

その後も、本番まで出たスプリントの課題がまとめの `close` で閉じず、conductor がプランの外で `gh issue close` を打つ手当てが
4 スプリント（m1340・m1649・m815・m1847）続いた。原因は 3 つあった（課題 #1870 にまとめた）。

| 現れ方 | 原因 |
| --- | --- |
| リリースの Pull Request で届く経路（promote）で記録が無い（課題 #837） | 本番チャネルへ入れるリリースプランに `record` が無く、まとめはリリースの Pull Request で届く経路で `--record-pr 0` を打っていた。LLM がデプロイする形でも、承認の前に本文へ置いた `段階: 検証（… 承認待ちのため未実施）` がデプロイの後も更新されなかった（devbasex/devbase PR #212） |
| 版数を上げないリリースで記録を選べない（課題 #1789） | リリース記録の `版: 4.0.0 → 4.0.0（… main の c427284 でリリース）` と、リリース後テストの `対象の版: main c427284（…）` を別の手順が書き、自然な書き方が違う（devbasex/devbase PR #432） |
| リリース後テストの記録が無い（課題 #1683） | まとめのプランはリリース後テストの記録を置かないまま `--with-verification` で閉じていた |

## 仕様

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| [`lib/dist_record.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/dist_record.py) | リリース記録の見出しと行の名前（`DIST`・`STAGE`・`VERSION`・`SPRINT` ほか）を 1 か所に持ち、組む（`format_record`）と読む（`parse_record`）を提供する |
| [`release_lib/record.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/release_lib/record.py) | タグの作成時刻（JST）・PR の本文とコメントの読み取り・同じ記録の有無の判定（`exists`）・コメントの投稿（`post_comment`）・判定と投稿をまとめて結果の値を返す（`write`）・リリースの Pull Request の形の本文（`promote_body_of`）・本番チャネルへ直接マージした形の本文（`merged_body_of`）と直前の版（`parent_of`）。結果を出す（emit）のは呼び手 |
| [`release-steps.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/release-steps.py) の `record` | 前提を確かめ、記録を組んで投稿し、PR の番号と URL を結果に出す |
| [`supervise_lib/release_templates.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/supervise_lib/release_templates.py) | 本番のプランに `cd-result`・`record`（`pr_from: release_pr_url`）と `judge-record` を組む。本番チャネルへ入れるリリースプラン（`supervise_lib/delivery_templates.py` の `plan_promote`）も、マージの後に `cd-result`・`record --promote` と同じ `judge-record` を組む。ベースブランチが本番チャネルの CD の形は、「CD の結果」のステージ（`plan_cd_result`）が `cd-result` → `record --merged` を組む |
| [`supervise_lib/engine.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/supervise_lib/engine.py) の `take_pr` | run のステップの `pr_from` を読み、プランの `Pull Request` を埋める |
| [`sprint-close.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/sprint-close.py) | `parse_record` を `lib/dist_record.py` から同じ名前で import する。読み方は変わらない |

リリース記録の形は、デプロイが書き進捗記録が読む公開された言語で、形の正本は `progress-tracking` の「リリース記録」の表
1 か所である。コードの側の形は `lib/dist_record.py` 1 か所が持ち、書く側と読む側が同じ定数を使う。

### 集約

| 集約 | 持ち主（書き換えてよいもの） | 根 | 値オブジェクト |
| --- | --- | --- | --- |
| 本番のリリース | `release-steps.py release`（リリース）と `release-steps.py record`（記録） | 本番のリリースの PR | 版（直前の正式版・出した版）・タグ・スプリントの PR の並び |
| リリースプランの実行 | supervise の `Engine` | プラン（エンティティはステップ） | 報告の Pull Request |
| スプリントのまとめ | `sprint-close.py` | 記録の PR（エンティティは課題） | 閉じる条件の判定 |

### 常に成り立つ条件

| # | 条件 | 破れそうなときの扱い |
| --- | --- | --- |
| I1 | リリース記録はリリースの後にだけ書く。デプロイの完了は「タグ `<plugin>--v<版>` が origin にある」と「同じタグの GitHub Release がある」の両方で判定する。公開物を CD が作ると宣言した行があり結果のファイルがあるときは、両方の照会を CD の結果に置き換える | `record` は投稿せずに終了コード 3 で止まる |
| I1a | 「成功」と書くのは CD の状態を読んで成功を確かめたときだけで、読めなければ「未確定」と書く。CD の結果が失敗の記録は段階を `反映失敗` にし、スプリントを閉じる条件を満たさない | `record` は `反映失敗` を書いた後に終了コード 5 で止まる。未確定の記録は本番の段階だが、閉じる条件 2 がリリース後テストの記録を別に求める |
| I2 | 書いた記録を `parse_record` で読むと、`found` が真・`stage` が `本番` で始まり・`version` が出した版（`v` なし）・`sprint_prs` が `--prs` の並びになる | 書く側と読む側が同じモジュールの定数を使う。食い違えば契約のテストが落ちる |
| I3 | 同じ版・同じスプリントの PR・同じ CD の結果の本番の記録は、PR に 2 件以上増えない | `record` は投稿の前に PR の最後の記録を読み、同じなら投稿せずに `exists` を返す |
| I4 | 記録を書くステップの失敗から、リリースへ戻る経路は無い | `record` の失敗は `judge-record` へ回り、選べるのは `record` と `stop` だけ。共有の `judge` の `choices` に `record` は無い |
| I5 | 記録を書けた本番のリリースプランの報告は、本番のリリースの PR を `Pull Request` に持つ | `metrics.release_pr_url` が空・終了コードが 0 でないなら `Pull Request` を書き換えない（報告は `無し` のまま、まとめは `0`） |
| I6 | 開発版のリリースプランは `record` と `judge-record` を持たない | 雛形の開発版の分岐で組まない（`release` の `next` は `verify`） |
| I7 | リリースの Pull Request の形の記録は、`head → base` のマージ済みの PR とそのマージのコミットがあるときだけ書く | 書かずに 3 で止まり、`judge-record` へ回る。リリースの Pull Request のマージへは戻らない |
| I8 | 本番の記録に対して使うリリース後テストのブロックは、「リリース後テストの選び方」の表のとおりに 1 つだけ決まる。版数の違うブロックで本番の検証を代用しない | どれにも当たらなければ使わず、`sprint-close.py --with-verification` が全課題を `kept_open` にする |
| I9 | まとめのプランで課題を閉じるのは `close`（`--with-verification`）だけで、記録の PR が `0` に固まらない経路では `close` の前に `release-verify` がある | `release-verify` が記録を置けなければ、その課題は `kept_open` |

### `release-steps.py record`

```text
python3 release-steps.py record --version <版> --prs <PR番号>... [--plugin <名前>] [--root <dir>]
```

ブランチとプラグイン名は `release` と同じく `release_decl` が宣言から読む。

リリースの Pull Request で届く経路は `record --promote --head <ベースブランチ> --base <本番チャネル> --prs <PR番号>...` を打つ。
前提は `head → base` のマージ済みの PR とそのマージのコミットで、無ければ書かずに 3。書く先はその PR、`版:` は
`<本番チャネル> <直前の短い SHA> → <本番チャネル> <マージのコミットの短い SHA>`（直前はマージのコミットの 1 つ目の親。
読めなければ `なし`）。結果 JSON・終了コード・書かないときは下の表と同じである。

| 項目 | 内容 |
| --- | --- |
| 前提（この順に確かめる） | タグ `<plugin>--v<版>` が origin にある（`git ls-remote --exit-code --tags`）。同じタグの GitHub Release がある（`gh release view <タグ>` が 0）。`release/v<版>` → ベースブランチの PR が MERGED で見つかる。無ければ、版数の衝突を解いて取り込んだ `release/v<版>-sync` → ベースブランチの PR を MERGED で探し、その PR へ書く |
| 書くもの | その PR へコメント 1 件（`gh pr comment <番号> --body-file <一時ファイル>`）。`--repo` を渡さず、作業場所のリポジトリへ書く |
| 書かないとき | PR の本文とコメントを投稿の順に並べた最後の記録が、`stage` が `本番` で始まり `version`・`sprint_prs`・`cd_result` が同じとき |
| 結果 JSON | `lib/step_result.py` の形。`items` は `{kind: "comment", name: "#<番号>", result: "posted" / "exists"}`。`metrics` は `release_pr`・`release_pr_url`・`version`・`prev_version`・`sprint_prs` |
| 終了コード | 0 = 書いた・既にある / 1 = 投稿が失敗した（`gh pr comment` が非 0） / 2 = PR を読めない（`gh pr view` の失敗か出力が JSON でない） / 3 = 前提が無い |

記録の本文の値:

| 行 | 値 |
| --- | --- |
| `段階:` | `本番（リリース承認ゲートの承認の後、<タグの作成時刻 JST> に <タグ> を出した）`。時刻は注釈付きタグなら作成時刻、軽量タグならコミットの時刻で、読めなければ時刻を省く。公開物を CD が作るときは `本番（リリース承認ゲートの承認の後、<タグ> の公開は CD が担う）`、CD の結果が失敗なら `反映失敗（<理由>）` |
| `CD の結果:` | CD を読んだときだけ置く。`<成功 / 失敗 / 未確定>（リビジョン <短い SHA>… <実行の URL か理由>）`。`parse_record` は `cd_result` へ値を返す |
| `版:` | `<直前の正式版> → <出した版>（タグ <タグ>。直前はタグ <直前のタグ>）`。直前の正式版は `release_tag_before` が返す前のタグから `<plugin>--v` を外した版で、無ければ `なし`（注記は「直前の正式版のタグは無い」） |
| `スプリント:` | `PR #<番号> / #<番号>`。`--prs` を受けた順に並べる |

括弧の中は `parse_record` が読まない注記である。

### リリース後テストの選び方

`parse_record`（`lib/dist_record.py` の `_pick_verify_block`）が、最後のリリース記録に対して使うブロック:

| 最後のリリース記録の `段階:` | 使うブロック |
| --- | --- |
| `本番` | `対象の版:` の `（` の前が `版:` の右と完全一致する最後のブロック。両側とも、数字の前の先頭の小文字の `v` を落としてから比べる（`v10.26.1` と `10.26.1` は同じ版。大文字の `V` と `main c427284` のような版数でない表記は変えない）。無ければ、最後のリリース記録より後で、`対象の版:` が版数（`v?<数>.<数>.<数>` で始まる）でない最後のブロック。それも無ければ使わない |
| `デプロイなし` | 最後のリリース記録より後の最後のブロック |
| それ以外（`検証` など） | 使わない |

例: devbasex/devbase PR #432 の `版: 4.0.0 → 4.0.0` の記録の後に置いた `対象の版: main c427284` のブロックは 2 段目で選ばれる。
本番 `10.17.68` の記録の後に置いた `対象の版: 10.17.69-dev.1` のブロックは版数なので選ばれない。
本番 `10.26.1` の記録の後に置いた `対象の版: v10.26.1（…）` のブロックは 1 段目で選ばれ、読み取った本番の版は `v` を付けない `10.26.1` になる（課題 #2225）。

### まとめのプランの記録の PR と `release-verify`

まとめのプラン（`supervise_lib/sprint.py` の `close_plan`）は、記録の PR の参照を経路から決め（`supervise_lib/sprint_routes.py` の
`record_pr_ref`）、記録の PR の参照が `0` でない経路では確定仕様化の Pull Request を ready にした後・起動の判定（`deep-due`）の前に work ステップ `release-verify`（`/ndf:release-verification`）を置く。`close` はマージの後に置く。

| 経路 | `close` の `--record-pr` | `release-verify` |
| --- | --- | --- |
| 経路がすべて届けない経路（none） | `0`（本番の記録なし。条件を見ずに閉じる） | 置かない |
| それ以外（雛形・リリースの Pull Request・merge・manual・検証の環境だけ・手動反映の本番系。`pace` によらない） | `{queue_record}`（まとめを流し始める時点に queue が GitHub の参照から記録の PR を探して埋める。#2230。まとめの後ろに置いた最終の検査の開発版・本番はまとめより後に流れ、`{queue_pr:…}` で参照できない。#3126） | 置く |

`{queue_record}` は、まとめの課題を閉じる PR とそれを参照する PR のリリース記録のうち、段階が本番かデプロイなしで `スプリント:` が
その閉じる PR を含む記録を置いた PR の番号で埋まる（`sprint_close_lib/record_find.py`）。見つからない・2 つ以上のスプリントにある・
GitHub を読めなければ、まとめを流さずに止まる（queue の結果は `stopped`、開発ループの 1 回は失敗で締まる）。まとめのプランは
`sprint-close.py --record-pr unknown` を組まず、`unknown` を渡すのは手で打つ入口と #2230 より前に組んだプランだけである。

`release-verify` は、記録の PR にリリース後テストの記録をコメントで置き、課題は閉じない。実行時に番号が `0` になったときは
何もせずに終える。

本番チャネルへ入れるリリースプランは normal が `promote` → `promote-approved` → `cd-result` → `record`、`pace: fast` / `auto` が `verify` → `prepare` → `mvv` → `note` →
`promote` → `cd-result` → `record` の並びで、`record` は `record --promote --head <ベースブランチ> --base <本番チャネル> --prs {queue_prs} --cd-result <ファイル>`・
`pr_from: release_pr_url`・`on_fail: judge-record` を持つ。ブランチは `merged-steps.py promote` へ渡す値と同じものを渡す。

LLM がリリースするほかの形では、`release` の手順がリリースの後に実施後の値で `段階: 本番` の記録をコメントで足す
（[`release` の `references/release-steps.md`](../../plugins/ndf/skills/release/references/release-steps.md) の「デプロイの後にリリース記録を置く」）。
読む側は最後の記録を読むため、承認の前に本文へ置いた `段階: 検証` の記録は書き換えずに残してよい。

### プランのステップの鍵 `pr_from`

run のステップが終了コード 0 で終わり、出力の最後の JSON の `metrics.<鍵>` が空でなければ、プランの
`Pull Request` をその値にする。終了コードが 0 でない・鍵が無いなら書き換えない。値は URL を渡す
（本番のリリースプランでは `release_pr_url`）。プランの `Pull Request` を変えて終了コード 0 で終わったステップは、
その値を `progress.jsonl` のステップの行の `pr` に残し、途中から再開したときに前の実行の Pull Request を戻す処理
（`Engine._restore_pr`・`RunState.recorded_pr`）がそれを読む。`pr` の記録が無い古い状態の置き場だけは前の報告
（`report.md`）から読み、そこでは URL の形（`/pull/<番号>`）だけを読むためである。

### `record` が落ちたとき

```mermaid
stateDiagram-v2
  [*] --> release
  release --> judge: 失敗
  release --> cd_result: 成功
  cd_result --> record
  record --> verify: 成功
  record --> 止まった: CD の結果が失敗（5）
  record --> judge_record: 失敗
  judge_record --> record: やり直す
  judge_record --> 止まった: stop
  verify --> cleanup
  cleanup --> [*]
```

`judge_record` から `release` へ戻る遷移は無い。conductor が後から `run <プラン> --from record` で打ち直しても、
`release` は走らない。MVV 判定つきの本番（`pace: fast` / `auto`）は先頭に `mvv` と `note` が入るだけで、`record` の
位置は同じである。

### `pace: normal` のスプリントの本番のステージ（#1914）

`supervise.py new sprint`（`pace: normal`）は、ブランチ戦略の宣言（`.ndf/project.json` の `branch_strategy`）に雛形のある `release.form` があり（`has_release_template`）、
本番のブランチ（`--production-branch` → ブランチ戦略の宣言の `branches.production`。決め方は `lib/repo.production_branch`。既定ブランチへは倒さない）が決まっているとき（`has_prod_branch`）、
目録（`sprint.json`）の `ステージ` の末尾を次の 3 つにする（`supervise_lib/sprint.py` の `sprint_plans`。番号は前のステージの数で変わる）。

| `name` | 持つキー | 中身 |
| --- | --- | --- |
| `デプロイ` | `plans`（`release`）・`then_of: <設計承認ゲートの後の最初のステージ>` | 開発版のリリースプラン。`note` は持たない。`then_of` は `--design` があれば「設計 PR のマージ」、無ければ「設計の結果」か「スプリントブランチ」 |
| `リリース承認ゲート` | `gate` | リリース承認ゲートの文（`sprint_routes.normal_gate_2_stage`） |
| `本番` | `plans`（`release-prod`）・`command`・`resume` | 本番のリリースプラン。`command` は `python3 <supervise.py> queue <番号>-release-prod.json --max 3 --done <出力先>/done-<番号>.json`、`resume` は同じ done の `queue --resume <done>`。先頭のステップは `approve`（下記） |

本番のプランは開発版と同じ `sprint_waves.plan_sprint_release` に `channel="prod"` と `version=prod_version(--version)`（接尾辞を外した版。
`10.18.0-dev.1` → `10.18.0`）を渡して組む。worktree とブランチは `release/v<正式版>`、出す PR は `{queue_pr:check}` である。
`--version` を省いたときは `version` が空で、worktree・ブランチ・承認資料のパスは版の差し込み（`{release_version}`・`{release_base}`）で書き、
プランの「版」の欄の `系列` に開発版のプランの名前 `release` を入れる。キューが本番のプランを流す直前に、開発版のプランの版の記録（`version.json`）の
`base` で埋める（#2164）。

### 並列開発計画のレーンの本番のステージ

プランを組む時点に、ラッパーの名前（`NDF_RELAY_NAME`）が動いている並列開発計画のレーンに当たれば（`supervise_lib/sprint.py` の `parallel_lane`）、
本番のステージを組む 4 か所（`fast_sprint_plans`・`auto_sprint_plans`・`close_waves`・`sprint_plans`）はどれも `prod_plans` を通り、
計画名 `release-prod` の本番のリリースプランの代わりに計画名 `release-request` のリリースの依頼のプラン（`parallel_release.plan_release_request`）を置く。
`pace: normal` の `sprint_plans` は、レーンのとき `リリース承認ゲート` のステージも置かない。リリース承認ゲートはオーガナイザーがまとめたリリースで出す。
リリースの依頼のプランはステップ `parallel-request`（`parallel.py request`）の 1 つだけを持ち、依頼を送れば承認ゲート（終了コード 10）で終わり、
自分の Pull Request がすでに `main` にあれば送らずに 0 で終わる。1 スプリントのレーンの目録では、依頼のステップの終了コード 10 の行き先を完了（`on_exit`）にし、
プランは答えを待たずに本番の後のまとめのステージへ進む（印 `parallel-lane-end` の前に始めた計画を除く。[ndf-parallel-lane-prod-stage-and-dropped-issues.md](ndf-parallel-lane-prod-stage-and-dropped-issues.md) ）。`close_waves` の本番のステージ（まとめと最終の検査の後ろ）では、リリースの依頼のプランも
開発版のプランと同じ実行条件（最終の検査の `check.py changed`）を持ち、最終の検査が変更なしなら依頼を送らずに飛ぶ。ほかの 3 か所は実行条件を持たない。手順は `development-workflow` の
[references/parallel.md](../../plugins/ndf/skills/development-workflow/references/parallel.md) にある。
ステップのコマンドは課題の番号を持たず、`--issues {plan_issues}` を持つ。`{plan_issues}` は流す時点に、プランの `課題` の番号の空白区切り
（空なら空文字）で埋まる（`supervise_lib/steps.py` の `RunStep`）。設計承認ゲートで課題を外したループの 1 回では、`loop gate` の `drop_issues` が
書き換えた `課題` がそのまま依頼の `issues` になる。

この置き換えは、リリースの雛形（`release.form`）で出す経路だけが対象である。リリースの Pull Request で届く経路など雛形の無い経路の本番のステージは
`prod_plans` を通らず、`sprint_routes.route_waves` が組む。`route_waves` はレーンを判定しないため、レーンでも本番チャネルへ入れるリリースプラン 1 本
（ステージ「本番」）を置き、レーンはそれをそのまま流す。組み上がった本番チャネルへ入れるリリースプランをリリースの依頼のプランへ手で置き換えない。
雛形（`release_templates.plan_release`）が組んだステップを目録の側で書き換えず、`new release --version <正式版> --prs {queue_pr:check} --channel prod`
と同じ出力に `課題` が入る（スプリントの工程は雛形に対して順応者の関係にある）。

リリース承認ゲートの文は、開発版のデプロイが書いた承認資料（元のリポジトリの下の `issues/approval-<プラグイン>-v<正式版>.md` の絶対パス。版を明示しなかったときは
`v<base>` と書き、`<base>` が開発版のプラン `release` の状態ディレクトリの `version.json` の `base` であることを添える）を示して
本番へのリリースの承認を取ることを書く。`--state` を渡さないときは、承認されたら `release-steps.py approve --approval <承認資料> --approved-sha <approval-facts の metrics.approved_sha> --by user`
で承認の記録を書いてから「本番」のステージの `command` を打つこと（差し戻されたら打たない）を書く。`--state` を渡したときは、利用者が答えたら
`sprint-state.py gate <状態> "リリース承認ゲート" --what <要約> --by user --outcome approved|rejected` を打ち、承認されたら「本番」のステージの `command` を打つことと、
助言の MVV 判定の扱いを書く。

本番のプラン（MVV 判定なし）の先頭のステップ `approve` は `release-steps.py approve --approval <承認資料> --facts-from <開発版のプランの状態> [--answer-from <状態>] --by user`
を打つ。提示した SHA は開発版の `facts` の出力の `metrics.approved_sha` から読み、承認資料に一致する承認の記録が既にあれば書かずに通し、
無ければ `--answer-from` のリリース承認ゲートの利用者の承認の記録（`facts` の出力より後）があるときだけ書く。どれも無ければ書かずに承認ゲート（10）で終え、
`bump` へ進まない。開発版のプランの状態は `--dev-state` か、キューの置き場 `{queue_state:release}` で埋める。
本番チャネルへのマージで届く CD の宣言があるリポジトリでは、本番のプランは `approve` を先頭に置かない。版上げから `release`（本番の PR を作って承認ゲートの 10 で止まる）までを先に流し、
承認資料をその PR へ置いた（`approval-post`）後に承認ゲートで止まる。承認の後は `approve-pr`（`approve --pr`）が PR へ承認の証跡を置き、`release` がマージする。レビューが必須の場合（`cd-review`）は `approve-pr` を置かず、PR のレビューの承認の後に `release` から続ける（証跡を書かない）。迂回の宣言がある場合（`cd-admin`）は、MVV 判定のプランでも承認ゲートで終え、利用者の承認の後に `approve-pr` を `--by user` で打ち、`release` が管理者の迂回でマージする。MVV 判定のプランで `cd-no-review` の場合は、`release` の承認待ちの 10 を承認ゲートに数えずに承認資料の組み立てへ進み、後の `mvv` が判定する。
`approve-pr` を `--by user` で置く本番のプランは、`--state` が無ければ組まずに `stopped`（終了コード 1）で止まる（`--answer-from` の承認の記録が無いと、承認の後も毎回 10 で止まるため）。
CD のある場合の pace: normal のスプリントは「`リリース承認ゲート`」のステージを置かず、「本番」をデプロイの後へ `--then` でつなぐ。承認資料は本番の PR の先端で本番のプランが組むため、開発版の承認資料を待たない。リリース承認ゲートは本番のプランの `approval-post` の後に入り、「本番」のステージの `note` が承認の後の続け方（`cd-no-review` と `cd-admin` は `--from approve-pr`、`cd-review` はレビューの承認の後に `--from release`）を持つ。

| # | 常に成り立つ条件 | 破れたときの扱い |
| --- | --- | --- |
| N1 | CD の無い場合、「本番」のステージは `then_of` を持たず、どの queue の `--then` にも入らない（リリース承認ゲートは利用者が答える。連結すると承認を待たずに本番が流れる）。CD のある場合は本番のプランが `approval-post` の後の承認ゲートで止まるため、デプロイの後へ `--then` でつなぐ | テストで落とす |
| N2 | CD の無い場合、並びは「デプロイ」→「`リリース承認ゲート`」→「本番」で、間に他のステージが入らない。CD のある場合は「デプロイ」→「本番」で、リリース承認ゲートは本番のプランの中（`approval-post` → 承認ゲート → `approve-pr` → `release`）で通す | テストで落とす |
| N3 | 本番のプランの版は `--version` から接尾辞を外したもの（`--version` を省けば版の差し込みで、開発版の版の記録の `base` で埋まる）、チャネルは `prod`、出す PR は `{queue_pr:check}` | テストで落とす |
| N4 | `--state` を渡しても、本番のプランは MVV 判定のステップ（`mvv`・`note`・`handoff`）を持たない（`advise` は `channel` が `dev` のときだけ渡す） | テストで落とす |
| N5 | 「`リリース承認ゲート`」を置くとき、リリース承認ゲートの文はその `gate` の 1 か所にだけあり、「デプロイ」の `note` に重ねない。ほかの経路（N6 と `route_waves`）では「デプロイ」か経路のステージの `note` が正本である | テストで落とす |
| N6 | 本番のブランチが決まっていないときは「`リリース承認ゲート`」と「本番」を置かず、「デプロイ」で終える（`--state` なら `note` に `normal_gate_2` の文）。`next` に置かなかった理由を 1 文足す（`no_prod_stage`） | テストで落とす |

本番のステージを承認の後に単独で流すと、`queue.fill_queue_pr` は前のステージに名前の一致する計画が無いため、同じディレクトリの
検査の計画（`check`）の報告から PR を読んで `{queue_pr:check}` を埋める。報告が無い・PR が無いときは `0` に埋まり、開発版のデプロイと
同じ振る舞いになる。計画名は `fast` / `auto` と同じ `release-prod` にしてある。手順は `development-workflow` の [references/waiting.md](../../plugins/ndf/skills/development-workflow/references/waiting.md)
の normal の 1 スプリントの手順 8・9 が正である。

```mermaid
sequenceDiagram
    participant C as conductor
    participant S as new sprint
    participant Q as queue
    C->>S: new sprint（normal・--version 10.18.0-dev.1）
    S-->>C: sprint.json（… 検査 → リリース → リリース承認ゲート→ 本番）
    C->>Q: 設計承認ゲートの後の最初のステージの command（--then … 検査 → デプロイ）
    Q->>Q: 検査がスプリントの PR をマージ（報告に PR）
    Q->>Q: デプロイの {queue_pr:check} を埋めて開発版を流す
    Q-->>C: gate（承認資料）
    C->>C: リリース承認ゲートの gate を読み、承認を求める
    alt 差し戻された
        C->>C: 本番の command を打たない
    else 承認された
        C->>Q: 本番の command（単独。--done を含む）
        Q->>Q: 先頭の approve が承認の記録を書く（無ければ承認ゲートで止まる）
        Q->>Q: 同じディレクトリの検査の報告から {queue_pr:check} を埋める
        Q-->>C: リリース・記録・リリース後テスト・後片付けの結果
    end
```

既に書き出した目録で進行中のスプリントは、単独の `supervise.py new release --channel prod` で本番のプランを作れる（スプリントの外で
リリースする場面でも使うため残す）。

## 既知の限界

| 項目 | 内容 |
| --- | --- |
| merge・manual・検証の環境だけの経路 | 記録を置く PR をプランが知らず、`close` は `--record-pr unknown` で打って課題を開いたまま残す。記録の PR を知っている呼び手は、`supervise.py new close --record-pr <番号>` で組めば `close` へ渡せる |
| `release-verify` の所要 | まとめのプランの上限とステップの `timeout`（3600 秒）に収まるかは、流したスプリントで測る |
| 課題を閉じた後の本文 | 工程表のチェックボックスは更新しない（受け入れ条件の印は `--with-verification` の経路で閉じる前に付ける。[ndf-sprint-close-acceptance-criteria.md](ndf-sprint-close-acceptance-criteria.md)）。コミットの件名の closing keywords（`Closes #N` など、GitHub が課題を自動で閉じるキーワード）で GitHub が先に閉じる経路も塞がない |
| `pace: normal` の承認の前の本番 | スクリプトはリリース承認ゲートの答えを確かめずに「本番」のステージの `command` を流せる。止めるのは本番のプランの `release --approval` が承認の記録を確かめる時点である（[ndf-release-approved-commit.md](ndf-release-approved-commit.md) の I10） |
| `pace: normal` の本番を単独で流す初回 | 本番のプランを目録から単独で流すのは、`pace: normal` のスプリントのリリース承認ゲートの後が最初になる。検査では本番へ配らず、置き換えの処理を単独で当てて確かめた。実機はリリース後テストで見る |
| 手で閉じていないことの確かめ | リリースの Pull Request の形か版数を上げないリリースで本番まで出たスプリントで、まとめの `close` が課題を `closed` にしたかを、キューの記録と課題を閉じた主体で確かめる（リリース後テスト） |

## 決定の理由

| 決定 | 理由 |
| --- | --- |
| 記録は `release` の続きでなく別のステップにし、失敗は専用の `judge-record`（`record` か `stop`）へ回す | `release` の続きに書くと、記録だけが落ちたときのやり直しが `release` 全体になり、タグの重複で止まる。共有の `judge` は `fix` を選べ、`fix` の後は `release` へ戻る。記録の失敗は GitHub の揺れか権限で、直すコードが無い |
| `record` を `verify` の前（`release` の直後）に置く | `verify` の後に置くと、導入の確かめが落ちて止まったときに、デプロイは済んだのに記録が無く閉じる条件 1 を満たせない |
| 前提にタグだけでなく GitHub Release も確かめる | `release` はタグを送った後に `gh release create` を打ち、そこで落ち得る。タグだけを見ると、Release の無いまま `--from record` で打ったときに `段階: 本番` を書き、閉じる条件 1 を通してしまう |
| まとめへ PR を渡すのに、run のステップの汎用の鍵 `pr_from` を使う | queue とまとめの側を変えずに済み、ほかの run のステップも同じ形で使える。`sprint.py` が `gh pr list --head release/v<版>` で引く案は PR を決める規則が 2 か所になり、`queue.py` が `release_pr` を探す案は queue にデプロイの知識が入る |
| 記録の組み方と読み方を `lib/dist_record.py` へ置き、`sprint-close.py` は同じ名前で import する | 書く側が見出しと行の名前を別に持つと、片方を変えたときに `parse_record` が `found` を偽にしても気づけない。`sprint-close.py` がタグと queue の done から値を組む案は、契約の正本が 2 つになるため採らない |
| `段階:` の括弧には承認の時点でなくリリースの事実（タグの作成時刻とタグ）を書く | `record` は承認の時刻を持たない。プランはリリース承認ゲートの後にしか走らないため「リリース承認ゲートの承認の後」と書き、読み手が承認とリリースの順を読める。括弧は注記で、形は変えていない |
| 直前の正式版は bump の前の `plugin.json` でなく前のタグから取る | マージ後の作業場所には bump の前の値が残らない。前のタグは `approval-facts` と `changed-plugins` が使う規則（`release_tag_before`）と同じである |
| 承認の前には記録を書かない | リリースが止まったときに `段階: 本番` が事実と食い違う（#837 と同じ形の食い違いを作らない） |
| 版数を上げないリリースの版の食い違いは、読む側が「最後のリリース記録より後の、版数でないブロック」へ落ちて受ける | 直す箇所が 1 関数で済み、記録を書く 2 つの手順（`release`・`release-verification`）と記録の形を変えない。版の一致を先に見るため、今読めている記録の結果は変わらない。版数のブロックを落ち先から外すのは、次の開発版のテスト（`10.17.69-dev.1`）で本番の検証を代用しないためである（スプリント PR のレビューで足した）。デプロイの識別子の規則と、`対象の版:` をリリース記録から写す新しい CLI を足す案は、スクリプト・用語・2 つの Skill の変更が要るため採らない（利用者の指摘「もっと素直にできそう」） |
| 本番チャネルへのマージの後の記録は、既存の `record` に `--promote` を足し、`plan_promote` のマージの後の別のステップにする | package-plugin と同じステップ・同じ `judge-record`・同じ `pr_from` を使える。`merged-steps.py promote` の中で書くと、書き込みの失敗がマージのステップの失敗になり、やり直すと開いたリリースの Pull Request が無いため「入れる変更が無い」で ok に終わり、記録を書かずに進む。`--promote` を `--version` と排他のフラグにしたのは、片方の形の引数だけを渡す誤りを引数の解析で止めるためである |
| リリースの Pull Request の `版:` は `<本番チャネル> <直前の短い SHA> → <本番チャネル> <マージのコミットの短い SHA>` にする | package-plugin の形（直前の版 → 出した版）と同じ並びになる。`parse_record` が読む `version` は矢印の右である |
| LLM がデプロイする形は、`release` の手順に「デプロイの後に記録をコメントで置く」段を足すだけにする | 読む側は最後の記録を読むため、承認の前の `段階: 検証` を書き換えずに済む。承認の前に記録を置かない案は、Draft の時点で本文を用意する運用を変えるため採らない |
| `pace: normal` でもリリース承認ゲートと本番のステージを目録へ書き出す | 本番のプランを手で作る手当てが 5 スプリント（m1693・m1385・m744・m653・m1683）で繰り返され、m1385 ではプランを作る前にキューを打って空振りした。`fast` / `auto` は同じ雛形の経路で既に本番のステージを持つ |
| リリース承認ゲートの文を `リリース承認ゲート` の `gate` へ移し、リリースの `note` から外す | 2 か所に置くと片方だけが直され、conductor が古い方を読む。`設計承認ゲート` が `gate` に答えを状態へ書くコマンドを持つ形とも揃う。雛形の無い経路はリリース承認ゲートのステージを持たないため `note` のまま残す |
| 本番のプランは `plan_sprint_release` にチャネルと版を渡して作り、`plan_mvv_release` を使わない | リリースプランの組み立てが 1 つになる。試作を conductor が打っていた `new release --channel prod` の出力と比べると、出す PR と `課題` の欄を除いて 13 ステップが一致した。`plan_mvv_release` は `--state` を渡した normal で本番の先頭に MVV 判定の承認ゲートを入れ、利用者の承認の後にもう一度判定で止まる（N4） |
| 本番のブランチが無ければ本番を置かず、`new sprint` は止めない（#1914） | 雛形の本番のプランは本番のブランチが無いと `DeclError` で組めない。止めると、今まで開発版まで流せたリポジトリの `new sprint` が流せなくなる |
| 課題を閉じる場所はまとめのプランの `close` の 1 つに保ち、その前に `release-verify` を 1 つ置く | 欠けていたのはリリース後テストの記録だけである。確かめは判断を伴うため work にする。番号が `0` のときはステップの指示で何もせず終え、飛ばすための run ステップを足さない。本番のプランに `close` を置く案は閉じる場所が 2 つになり、プランを止めて記録を待つ案は待つ間に手で閉じる経路が残る |

## テスト観点

偽の `gh` を使う単体テストで担保する。`record` と `sprint-close.py` の契約は
[`test_release_record.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/tests/test_release_record.py)、プランの並びは
[`test_supervise_new.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/tests/test_supervise_new.py)、`pr_from` は
[`test_supervise.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/tests/test_supervise.py)、本番チャネルへ入れるリリースプランとまとめの `release-verify` は
[`test_supervise_pace_verify.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/tests/test_supervise_pace_verify.py) にある。実際の本番の PR へのコメントと
まとめの結果は、本番のリリースプランを通すスプリントのリリース後テストで確かめる。

| 観点 | 満たすこと |
| --- | --- |
| プランの並び（I6・I4） | 本番の `new release` のプランが `release` → `cd-result` → `record` → `verify` の順で、`record` が `pr_from: release_pr_url` と `on_fail: judge-record` を持つこと。`judge-record` の `choices` が `record` と `stop` だけで、共有の `judge` が `record` を選べないこと。開発版のプランに `record` と `judge-record` が無いこと |
| 書く側と読む側の契約（I2） | `format_record` の出力を `parse_record` に通すと、`found`・`stage`・`version`（`v` なし）・`sprint_prs` が期待どおりになること |
| リリースの後にだけ書く（I1） | タグと GitHub Release があるとき本番のリリースの PR へコメントが 1 件投稿されること。タグが無い、またはタグはあり GitHub Release が無いとき、投稿せず 3 で終わること |
| 重ねて書かない（I3） | 同じ PR に 2 度打っても投稿は 1 件で、2 度目は `exists` になること |
| 投稿の失敗（I4） | `gh pr comment` が非 0 なら 1・`stopped` で終わること |
| 報告の Pull Request（I5） | `pr_from` の run のステップが 0 で終わると報告の `Pull Request` が `metrics` の URL になり、落ちたとき・鍵が無いときは `無し` のままであること |
| まとめが閉じる（条件 1） | `record` が書いた記録を持つ PR を `--record-pr` に渡し、`--with-verification` なしの `sprint-close.py --dry-run` で `--issues` の OPEN の課題が `would_close` になること |
| 版の食い違い（I8） | PR #432 の形の組で `verify_block` が後のブロックになること。リリース記録より前にだけブロックがある PR・版数の違うブロックだけが後にある PR では None。版の一致するブロックとその後ろの別の版のブロックがある PR では一致する方を選び、`版: 10.17.67 → 10.17.68` の組で結果が直す前と同じであること。先頭の `v` の有無だけが違う組（`版:` と `対象の版:` のどちらに付いても）ではそのブロックを選び、`version` が `v` なしになること。`V10.26.1` と `main c427284` は読み替えないこと |
| リリースの Pull Request の記録（I7） | `record --promote` がマージ済みの PR があればその PR へ書き、無ければ書かずに 3 で終わること。書いた記録を `parse_record` が `本番` で読むこと。本文に `段階: 検証（… 承認待ちのため未実施）` を置いた PR に記録をコメントで足すと `本番` として読むこと |
| 本番チャネルへ入れるリリースプラン | normal と fast / auto の両方で、マージの後に `cd-result` と `record`（`pr_from: release_pr_url`・`on_fail: judge-record`）があり、`judge-record` の `choices` が `record` と `stop` だけであること |
| まとめのプラン（I9） | 雛形とリリースの Pull Request で届く経路で、マージ → `release-verify` → `close`（`--with-verification`）がこの順で並び、どの経路でも `close` が `--record-pr {queue_record}` であること。none だけの経路は `0` で、`release-verify` が無いこと |
| normal の本番のステージ（N1〜N3） | 雛形・本番のブランチありの `new sprint` の `ステージ` が「… 検査・リリース・`リリース承認ゲート`・本番」の順で、「本番」が `then_of` を持たず `command` を持ち、プランの名前が `release-prod`、`release` のステップが `--channel prod` と `--version 10.18.0`（`10.18.0-dev.1` を渡す）、`changelog` の `--prs` が `{queue_pr:check}` であること（`test_supervise.py` の `test_normal_sprint_puts_gate_2_and_prod_after_the_dev_release`） |
| 本番を単独で流す | 一時ディレクトリに検査のプランとその報告（PR 番号つき）と本番のプランだけを置き、前のステージの結果を渡さずに `fill_queue_pr` を当てると、`{queue_pr:check}` がすべてその番号になること（`test_prod_plan_queued_alone_takes_the_check_pr`） |
| リリース承認ゲートの文（N4・N5） | `--state` ありで「`リリース承認ゲート`」の `gate` が `sprint-state.py` の `gate` のコマンド（`"リリース承認ゲート"`・`--by user`）を含み、「デプロイ」が `note` を持たず、本番のプランが `mvv`・`note`・`handoff` を持たないこと。`--state` なしで `gate` が `sprint-state.py` を含まないこと（`test_project_mvv_normal.py`） |
| 本番のブランチが無いとき（N6） | 本番のブランチの無い宣言の normal の `new sprint` が成功し、最後のステージが「デプロイ」で、`--state` ありでは「デプロイ」が `normal_gate_2` の文の `note` を持つこと（`test_supervise_new.py` の `test_normal_sprint_without_a_production_branch_keeps_gate_2_on_the_release`）。雛形の無い経路と `fast` / `auto` の目録は変わらないこと |
| 退行しない | `test_sprint_close_issues.py`・`test_sprint_close_merge_green.py`・`test_legacy_names.py` と、リリースプランの既存のテストが通ること |
| 手動 | 本番のリリースプランを通したスプリントで、本番のリリースの PR に `## リリース記録` のコメントが付き、まとめの `close` ステップの `kept_open` の理由が「リリース記録が読めない」でないこと |

## 関連リンク

- [`progress-tracking` の SKILL.md](../../plugins/ndf/skills/progress-tracking/SKILL.md)（「スプリントを閉じる」「リリース記録」）
- [`release` の `references/form-package-plugin.md`](../../plugins/ndf/skills/release/references/form-package-plugin.md)
- [後片付けを止めずに通し、スプリント課題を最終工程で閉じる](ndf-cleanup-and-bundle-closing.md)
- [受け入れ条件の番号ごとの合格で閉じて本文に印を付ける](ndf-sprint-close-acceptance-criteria.md)（閉じる条件 2 と表の読み方）
- [`lib/dist_record.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/dist_record.py) / [`release_lib/record.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/release_lib/record.py) / [`release-steps.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/release-steps.py)
- `development-workflow` の [references/waiting.md](../../plugins/ndf/skills/development-workflow/references/waiting.md)（normal の 1 スプリントの手順 8・9）・[`supervise_lib/sprint.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/supervise_lib/sprint.py)・[`supervise_lib/sprint_waves.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/supervise_lib/sprint_waves.py)・[`supervise_lib/sprint_routes.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/supervise_lib/sprint_routes.py)
- 課題 [#1273](https://github.com/devbasex/ai-plugins/issues/1273)・`pace: normal` の本番のステージは [#1914](https://github.com/devbasex/ai-plugins/issues/1914)（依存 #1915）・リリース後テストの書き手は [#1683](https://github.com/devbasex/ai-plugins/issues/1683)・リリースの Pull Request の記録と版の食い違いの読み方は [#1870](https://github.com/devbasex/ai-plugins/issues/1870)
