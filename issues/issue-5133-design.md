# 本番へのマージ: 承認の証跡を工程の PR だけに求め、工程の外の PR は止めない（#5133）

これまで、本番へ自動で届くリポジトリでは、工程の外で作った Pull Request（以下 PR）も直の `gh pr merge` を hook に止められた（要求は [issue-5133-requirements.md](./issue-5133-requirements.md)）。この設計では、PR の番号かブランチ名がこのリポジトリのステートマシンの記録にあるかで工程の PR を見分け、工程の外と決まった PR だけを hook と `ndf ci merge` が止めない。決められないときは今と同じく止める。CI の承認の検査は変えない。外部の調査は省き、採らなかった案は決定の記録にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5133-requirements.md](./issue-5133-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

これまで、マージ先が自動で本番へ届くかを決める部品（`plugins/ndf/src/ndf/core/production_merge.py`）は、マージ先のリポジトリの設定だけを読み、PR が誰にどう作られたかを見ていなかった。hook の `merge-production` と `ndf ci merge` が同じ部品を使うため、工程の外の PR も同じように止まっていた。

```mermaid
graph TD
    A[gh pr merge] --> H[hook merge-production]
    B[ndf ci merge] --> C[ci_cli の承認の判定]
    H --> P[production_merge の判定]
    C --> P
    P -->|automatic| S[止める・承認を求める]
    N[工程の PR か<br/>これまで無かった] -.->|この設計で足す| P
```

- hook（`domains/hooks/strict.py` の `_judge`）は、判定が `automatic` なら、承認の証跡を読まずに止めていた。マージ先の PR を確かめる通信をしないため、PR の番号を持つ呼び出しでも PR の中身を知らなかった
- `ndf ci merge`（`ci_cli.py` の `_approved_by`）は、判定が承認の要る値（`automatic`・`unset`・`unknown`）なら証跡を探し、無ければ `--production-gate` の形で終えていた
- CD の承認の検査（`release-steps approval-check`）は、PR を扱うかを `route_decide.unhandled_reason` で決めていた。2026-12-02 に、このリポジトリの設定（`trunk`）と、同じ設定の `release_strategy` を `merge_base_branch`・`release_branch` に替えた場合で結果を出した。出力は次のとおりである

| 戦略 | head が `fix/typo` | head が `sprint/5133-x` | head が `release/v11.2.2` |
| --- | --- | --- | --- |
| `trunk` | 扱わない（版上げの PR でない） | 扱わない（同上） | 扱う |
| `merge_base_branch` | 扱う | 確かめていない | 扱う |
| `release_branch` | 扱う | 確かめていない | 扱う |

このリポジトリの `main` の必須チェックに `ndf/release-approval` は入っていない（[要求仕様](./issue-5133-requirements.md)の「今の姿」）ので、`trunk` の工程の外の PR は、CD の承認の検査でも止まらない。

これまで、ステートマシンの記録は SQLite のファイル（`progress.sqlite`）に事象を追記し、PR の番号とブランチ名を持つ事象もあった。この設計の根拠として、2026-12-02 にこの環境の記録（事象 11,519 件）で確かめた結果は次のとおりである。

| 確かめたこと | 結果 |
| --- | --- |
| スプリントの PR の番号 | 工程「Pull Request」の事象 `outputs_recorded` の `outputs.pr` に残る（PR 5085・5110 で確認） |
| 工程が PR を入力に持つとき | 事象 `started` の `inputs.pr` に残る（PR 5110 の「デプロイ」で確認） |
| スプリントのブランチ名 | 事象 `started` の `inputs.branch` に残る（651 件） |
| リポジトリで絞れるか | 表 `ndf_progress_machines` の列 `repo` で絞れる |
| 版上げの PR（PR 5115）の番号 | 構造化された出力には残らない。事象の本文に数字として出るだけ |
| 読む時間 | 番号の検索 1 回が 0.005 秒（`json_extract`、この環境） |

## 文脈と制約

- 利用者は 2026-12-02 に、承認の証跡を求めるのは `/ndf:development-workflow` のための機能で、工程の外の PR はそのままマージできるべきだと決めた
- hook は通信しない（[要求仕様](./issue-5133-requirements.md)の前提 2）。`strict` の guard は標準ライブラリだけで書き、依存の import より先に呼ぶ（`ndf-rebuild.md` の決定 91）
- 工程の PR の承認の求め方・証跡の形・コメントのマーカーを止める振る舞いは変えない
- 工程の PR かを決められないときは、止める側へ倒す（受け入れ条件 3）
- ステートマシンの保存先は、環境変数 `NDF_PROGRESS_DB` の URL か、状態の保存先の `progress.sqlite` である。PostgreSQL（Factory）の URL は標準ライブラリの `sqlite3` では読めない
- 普及のフェーズまで後方互換は求めない（Value 4）。どの経路も互換の仕組みを持たない

## 解き方の全体像

```mermaid
graph TD
    A[gh pr merge] --> H[hook]
    B[ndf ci merge] --> C[ci_cli]
    H --> V[production_merge の判定]
    C --> V
    V -->|automatic| W[process_pulls の見分け]
    W -->|工程の PR・決められない| S[止める・承認を求める]
    W -->|工程の外| O[止めない・承認を求めない]
```

- この設計では、標準ライブラリだけの新しい部品 `core/process_pulls.py` が、PR の番号かブランチ名から「工程の PR」「工程の外」「決められない」の 3 値を返す。値の決め方はステートマシンの記録だけを読む
- hook と `ndf ci merge` は、判定が自動で本番へ届く値のときに、この部品を 1 回呼ぶ。「工程の外」のときだけ止めない。「工程の PR」と「決められない」は今のまま止める・承認を求める
- 記録を読めない（PostgreSQL・ファイルが無い・形が違う）ときと、番号で打つ呼び出しで版上げの PR が進行中かもしれないときは、「決められない」にする
- CD の承認の検査と、証跡のマーカーを書くコメントの検査は変えない

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `core/process_pulls.py`（新設） | リポジトリの名前と、PR の番号か head のブランチ名から、工程の PR・工程の外・決められないの 3 値を返す。標準ライブラリだけ。記録は読み取り専用で開き、書かない |
| `core/production_merge.py` | 承認の要否を返す `needs_approval` に、見分けの値を受ける経路を足す |
| `domains/hooks/strict.py` | `gh pr merge` の引数から、番号・URL・ブランチ名を読み、見分けの結果で止めるかを決める。番号の無い呼び出しは作業ディレクトリの現在のブランチを使う |
| `ci_cli.py` | `ndf ci merge` が読んだ PR の番号と head から、見分けを 1 回呼ぶ。工程の外なら承認を求めず、マージへ進む |

## 決定の記録

### 決定 1: 通信せずに見分けるため、工程の PR をステートマシンの記録で決める

- **質問**: hook の中で、PR が工程の PR かを何で決めるか
- **選んだ案**: このリポジトリのステートマシンの記録（SQLite）を読み取り専用で読む。PR の番号が `outputs.pr`・`inputs.pr` のどちらかにある、またはブランチ名が `inputs.branch` にあれば工程の PR とする。記録を読めて、どちらも無ければ工程の外とする
- 採らなかった案: head のブランチ名の形だけで決める（番号で打つ呼び出しでは、hook が PR の head を知らない）
- 採らなかった案: PR の本文のマーカーで決める（本文を読むには hook の中で通信が要り、前提 2 に反する）
- 採らなかった案: hook の中で `gh pr view` を 1 回呼ぶ（前提 2 に反し、通信の失敗と締め切りの扱いが増える）
- 採らなかった案: 工程の PR の台帳を新しく足す（PR を作る `gh pr create` は複数のテンプレートと Skill に分かれていて、書き込みの場所が増える。ステートマシンは番号を既に記録している）
- **代償**: 別のマシンで作った工程の PR は、このマシンの記録に無いので工程の外として通る。ステートマシンが PostgreSQL のときは決められず、今と同じく止まる
- 根拠: Value 3 / Value 4 / Value 8（MVV バージョン 11）。利用者の判断（2026-12-02）

### 決定 2: 番号で打つ呼び出しを取りこぼさないため、版上げの PR が進行中のとき止める側へ倒す

- **質問**: 版上げの PR は番号が記録に残らない（上の表）。番号で打つ `gh pr merge` を、工程の外と誤って通さないか
- **選んだ案**: 番号か URL で打つ呼び出しで、記録に番号が無く、リポジトリにリリースブランチの書式（設定の `release.branch`）のブランチが手元にあるときは、決められないとして止める。ブランチは `.git` の中のブランチ名の一覧（packed-refs と refs）から標準ライブラリだけで読む
- 採らなかった案: 版上げの PR の番号も記録へ足す（版上げの PR は `gh pr create` を使う手順に分かれており、書き込みの経路を足すと範囲が広がる。止める側へ倒す今の方針で足りる）
- **代償**: 版上げの PR が進行中の間は、工程の外の PR を番号で打つ呼び出しも止まる。`ndf ci merge` へ回れば通る
- 根拠: Value 1（MVV バージョン 11）。要求仕様の受け入れ条件 3

### 決定 3: 同じ PR が経路で止まり方を変えないため、`ndf ci merge` にも同じ見分けを使う

- **質問**: hook だけ工程の外を通すか、`ndf ci merge` も通すか
- **選んだ案**: `ndf ci merge` も同じ部品を呼び、工程の外なら承認を求めない（要求の推定 S2）
- 採らなかった案: hook だけ直す（hook が案内する先の `ndf ci merge` で同じ PR が承認待ちになり、行き止まりが残る）
- **代償**: `ndf ci merge` が `ndf` のプランから打たれるときも、工程の外と決まった PR は承認を求めない。工程のプランの PR は記録に番号があるので変わらない
- 根拠: Value 4（MVV バージョン 11）

### 決定 4: 本番へ届けない PR の扱いを変えないため、CD の承認の検査は変えない

- **質問**: CD の承認の検査も、工程の外の PR を扱わないようにするか
- **選んだ案**: 変えない。`trunk` は版上げの PR だけを扱うので、このリポジトリでは工程の外の PR を止めない。`merge_base_branch`・`release_branch` では本番宛ての PR を head によらず扱う
- 採らなかった案: 戦略ごとに head の書式を決めて工程の外を除く（検査はマージの主体の決定（`merger_of`）にも使われ、変えるとマージの主体が動く。工程の外で止まった報告は無く、検査は GitHub 上で記録を持たないので head の書式しか使えない）
- **代償**: 非 `trunk` で、検査を必須のチェックにしたリポジトリでは、工程の外の PR も承認の証跡を求められる
- 根拠: Value 4（MVV バージョン 11）。要求仕様の受け入れ条件 8

## 影響と危険

- **働く範囲**: プラグインを入れた、本番へ自動で届くリポジトリすべて。手動だけの届け先のリポジトリでは、hook は今も止めない
- **プロジェクトごとに違うもの**: リリースブランチの書式は設定 `branch_strategy.release.branch` で受ける。見分けの規則（記録の事象とキー）は NDF の契約の値で、設定では変えない
- **当たるモード**: すべて。hook は工程のモードを見ない
- **壊れうる箇所**: 見分けが「工程の外」を誤って返すと、工程の PR が承認の証跡なしにマージされる。記録を読めない・形が違うときを「決められない」にすることと、版上げの PR が進行中のときに止めることで防ぐ。ステートマシンの表の形を変える変更は、この部品の読み取りを落とすので、表の列名の変更時に確かめる
- **同じファイルを触る別の変更**: #5132 も `plugins/ndf/contracts/hooks/guards.json` を触る。触る項目は別で、重ならない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 本番へ自動で届く設定なら hook が働く | 工程の外の PR は直の `gh pr merge` が通る。工程の PR は今と同じ | 無し |
| モバイルアプリ | 届け先が手動だけなら hook は止めない | 変わらない | 無し |
| 業務文書だけ | 本番チャネルが無い設定は hook が止めない | 変わらない | 無し |

### このリポジトリだけの事情

- 無し（見分けに使う記録の事象とキーは NDF の契約の値で、このリポジトリ固有の値を持たない。ブランチ戦略 `trunk` はこのリポジトリの設定で、部品は設定の値を読むだけである）

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 自動で届く設定で、記録に番号の無い PR への `gh pr merge <番号>` を hook が止めない | 見分けを呼ばず常に止めると落ちる |
| 2 | 記録に番号がある PR と、記録にブランチ名がある現在のブランチへの呼び出しを、hook が今と同じ理由で止める | 記録を無視して通すと落ちる |
| 3 | 記録のファイルが無い・開けない・PostgreSQL の URL・表の形が違うとき、hook が止め、`ndf ci merge` が承認を求める。版上げの書式のブランチが手元にあれば、番号の呼び出しを止める | 読めないときに「工程の外」を返すと落ちる |
| 4 | `ndf ci merge` が、記録に番号の無い PR を承認の証跡なしでマージへ進める | 見分けを呼ばないと落ちる |
| 5 | `ndf ci merge` が、記録に番号のある PR を、証跡が無ければ `--production-gate` の形で終える | 記録の PR を工程の外として通すと落ちる |
| 6 | 届け先が手動だけの設定で、工程の内外を問わず hook が止めない | 手動の設定で見分けの結果により止めると落ちる |
| 7 | コメントを書く `gh` の呼び出しの証跡のマーカー検査が、見分けの結果に依らず止める | マーカーの検査を見分けの後ろへ移すと落ちる |
| 8 | 設計書の「今の姿」の表と決定 4（レビューで読んで確かめる。文言を照合するテストは書かない） | — |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5133 | 実装する | — | `plugins/ndf/src/ndf/core/process_pulls.py`、`plugins/ndf/src/ndf/core/production_merge.py`、`plugins/ndf/src/ndf/domains/hooks/strict.py`、`plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/tests/core/test_process_pulls.py`、`plugins/ndf/tests/core/test_production_merge.py`、`plugins/ndf/tests/domains/hooks/test_strict.py`、`plugins/ndf/tests/adapters/test_ci_cli.py`、`plugins/ndf/skills/development-workflow/references/production-merge.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/README.md`、`docs/specifications/ndf-production-merge-approval.md` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| hook の時間 | 番号の検索 1 回は 0.005 秒だったが、ファイルを開く時間（WAL の共有メモリの用意を含む）は測っていない。実装で `strict` の予算の中に収まるかを測る。収まらなければ決められないとして止める |
| 非 `trunk` の必須チェック | `merge_base_branch`・`release_branch` で `ndf/release-approval` を必須にした代表のリポジトリが実在するかを確かめていない。見つかれば、決定 4 の代償に当たる運用の報告をその時点で受ける |
| `ndf ci merge` を打つ環境の保存先 | CI の workflow や別のマシンから打つと、ステートマシンの保存先を引けず「決められない」になる。引けない環境で承認待ちが増えないかは、実装で `--production-gate` の各値について確かめる |

## 外部の調査

省く: プロジェクトの中の取り決め（ステートマシンの記録と設定の値）だけで形が決まり、外部の標準・製品・ライブラリで置き換える部分が無い
