# 本番へのマージ: 承認の証跡を工程の PR だけに求め、工程の外の PR は止めない（#5133）

これまで、本番へ自動で届くリポジトリでは、工程の外で作った Pull Request（以下 PR）も hook に止められた。止まっていたのは、PR を直にマージする `gh pr merge` だった（要求は [issue-5133-requirements.md](./issue-5133-requirements.md) ）。この設計では、PR の head のブランチ名が NDF の工程の命名の決まりに合うかで工程の PR を見分ける。見分けはどの端末・どの保存先でも同じ結果になる。hook と `ndf ci merge` は、工程の外と決まった PR だけを止めない。head を知らない呼び出しと決められないときは、これまでと同じく止める。hook は番号か URL で打つ呼び出しの head を知らないので、その呼び出しは止めて `ndf ci merge` へ回す。`ndf ci merge` は head を読み、工程の外なら承認を求めずにマージへ進む。CI の承認の検査は変えない。外部の調査は省き、採らなかった案は決定の記録にある。

## 用語

この文書では、次の呼び方を使う。

| 用語 | 意味 |
| --- | --- |
| 工程 | `/ndf:development-workflow` が進める開発の流れ。要求仕様書の用語「工程」（工程表の 1 行）を束ねた全体を指す |
| 工程の PR | 工程が作り、承認ゲートで利用者の承認を求める PR。スプリントの PR、設計 PR・確定仕様化の PR、版上げの PR がある |
| 版上げの PR | 要求仕様書の「バージョンを上げる PR」。head がリリースブランチ（設定 `branch_strategy.release.branch` の書式。無ければ `release/v{version}`）の PR |
| 工程の外の PR | 工程を使わずに人や AI が作った PR。この設計では、head のブランチ名が「工程の head の決まり」に合わない PR を指す |
| 工程の head の決まり | 工程の PR の head が必ず従うブランチ名の決まり。決定 1 の表で定める |

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5133-requirements.md](./issue-5133-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

これまで、マージ先が自動で本番へ届くかを決める部品（`plugins/ndf/src/ndf/core/production_merge.py` ）は、マージ先のリポジトリの設定だけを読んでいた。PR が誰にどう作られたかは見ていなかった。hook の `merge-production` と `ndf ci merge` が同じ部品を使うため、工程の外の PR も同じように止まっていた。

```mermaid
graph TD
    A[gh pr merge] --> H[hook merge-production]
    B[ndf ci merge] --> C[ci_cli の承認の判定]
    H --> P[production_merge の判定]
    C --> P
    P -->|automatic| S[止める・承認を求める]
    N[工程の PR か<br/>これまで無かった] -.->|この設計で足す| P
```

- hook（`domains/hooks/strict.py` の `_judge`）は、作業ディレクトリの clone の設定を読み、判定が `automatic` なら承認の証跡を読まずに止めていた。`unknown`（設定を読めない）も止め、`manual`・`unset` は止めなかった。マージする PR の中身を確かめる通信をしないため、PR の番号を持つ呼び出しでも PR の head もマージ先も知らなかった
- `ndf ci merge`（`ci_cli.py` の `_approved_by`）は、GitHub から PR を読み、マージ先のブランチの設定で判定していた。判定が承認の要る値なら証跡を探し、無ければ `--production-gate` の形で終えていた。承認の要る値は `automatic`・`unset`・`unknown` である
- `ndf ci merge` は、マージを待つ間に設定が変わることに備えて、マージの直前にも判定し直していた（`ci_cli.py` の `_Rejudge`）。そこでも `needs_approval` で承認の要否を決めていた
- CD の承認の検査（`release-steps approval-check`）は、PR を扱うかを `route_decide.unhandled_reason` で決めていた。規則は「マージ先が本番ブランチでなければ扱わない。`trunk` では head がリリースブランチの書式でなければ扱わない」である。2026-12-02 に、このリポジトリの設定（`trunk`）と、`release_strategy` を `merge_base_branch`・`release_branch` に替えた設定で結果を出した。出力は次のとおりである

| 戦略 | head が `fix/typo` | head が `sprint/5133-x` | head が `release/v11.2.2` |
| --- | --- | --- | --- |
| `trunk` | 扱わない（版上げの PR でない） | 扱わない（同上） | 扱う |
| `merge_base_branch` | 扱う | 扱う（コードの規則から。実行では確かめていない） | 扱う |
| `release_branch` | 扱う | 扱う（同上） | 扱う |

このリポジトリの `main` の必須チェックに、`ndf/release-approval` は入っていない（[要求仕様](./issue-5133-requirements.md) の「今の姿」）。そのため `trunk` の工程の外の PR は、CD の承認の検査でも止まらない。

ステートマシンは、SQLite のファイル（`progress.sqlite` ）か、環境変数 `NDF_PROGRESS_DB` の PostgreSQL（Factory、複数の端末で共有する保存先）にイベントを記録している。決定 1 で採らなかった「記録で見分ける案」の根拠として、2026-12-02 にこの環境の SQLite の記録（イベント 11,519 件）で確かめた結果は次のとおりである。記録は端末ごとの保存先にあり、別の端末で作った PR は載らない。

| 確かめたこと | 結果 |
| --- | --- |
| スプリントの PR の番号 | 工程「Pull Request」のイベント `outputs_recorded` の `outputs.pr` に残る（PR 5085・5110 で確認） |
| スプリントのブランチ名 | イベント `started` の `inputs.branch` に残る（651 件） |
| 版上げの PR（PR 5115）の番号 | 構造化された出力には残らない。イベントの本文に数字として出るだけ |

## 文脈と制約

- 利用者は 2026-12-02 に、承認の証跡を求めるのは `/ndf:development-workflow` のための機能で、工程の外の PR はそのままマージできるべきだと決めた
- hook は通信しない（[要求仕様](./issue-5133-requirements.md)の前提 2）。`strict` の guard は標準ライブラリだけで書き、依存の import より先に呼ぶ（`ndf-rebuild.md` の決定 91）。Claude Code の hook の制限時間は 3 秒（`plugins/ndf/hooks/claude.json` の `timeout`）
- 工程の PR の承認の求め方と証跡の形は変えない。証跡のマーカーを含むコメントを書く呼び出しを止める振る舞いも変えない
- 工程の PR かを決められないときは、止める側へ倒す（受け入れ条件 3）
- 同じ PR に同じ手順を打てば、端末と保存先（SQLite か PostgreSQL か）によらず同じ結果にする（Value 3・Value 15）
- 普及のフェーズまで後方互換は求めない（Value 4）。どの経路も互換の仕組みを持たない

## 解き方の全体像

この設計では、PR の head のブランチ名だけで工程の PR を見分ける。head のブランチ名は PR に結び付いた値で、端末の記録や保存先の種類によらない。

```mermaid
graph TD
    A[gh pr merge] --> H[hook]
    B[ndf ci merge] --> C[ci_cli]
    H --> V[production_merge の判定]
    C --> V
    V -->|分類する値| T{head を知っているか}
    T -->|hook の番号・URL の呼び出し| S[止める・ndf ci merge へ回す]
    T -->|知っている| W[process_pulls の見分け]
    W -->|工程の PR・決められない| G[止める・承認を求める]
    W -->|工程の外| O[止めない・承認を求めない]
```

この設計では、次のようにする。

- 標準ライブラリだけの新しい部品 `core/process_pulls.py` が、head のブランチ名とマージ先の設定から、「工程の PR」「工程の外」「決められない」の 3 値を返す。ステートマシンの記録は読まない
- hook と `ndf ci merge` は、判定の値ごとに下の表のとおり見分けを呼ぶ。「工程の外」のときだけ止めない・承認を求めない
- hook は、番号か URL で打つ呼び出しでは head を知らないので、見分けを呼ばずに止め、`ndf ci merge` へ回す。`ndf ci merge` は GitHub から head を読んで見分ける
- `ndf ci merge` は、初めの判定とマージの直前の判定し直しの両方で見分けを呼ぶ
- CD の承認の検査と、証跡のマーカーを書くコメントの検査は変えない

### 判定の値ごとの扱い

| 判定の値 | hook | `ndf ci merge` |
| --- | --- | --- |
| `automatic` | 見分けを呼ぶ。工程の外なら止めない。工程の PR・決められない・head を知らない呼び出しは止める | 見分けを呼ぶ。工程の外なら承認を求めない。工程の PR・決められないは証跡を求める |
| `unset` | これまでどおり止めない（見分けを呼ばない） | 見分けを呼ぶ。工程の外なら承認を求めない。工程の PR・決められないは証跡を求める |
| `unknown` | これまでどおり止める（設定を読めないので見分けも決められない） | 設定を読めないので見分けは「決められない」を返す。これまでどおり証跡を求める |
| `manual` | これまでどおり止めない | これまでどおり承認を求めない |
| `not_production` | hook はマージ先を知らないのでこの値を出さない | これまでどおり承認を求めない |

`unknown` で工程の外の PR も承認待ちになるのは、設定を読めないとリリースブランチの書式が分からず、版上げの PR を見分けられないためである（受け入れ条件 3）。受け入れ条件 4 は、設定を読める（`automatic`・`unset`）ときに満たす。

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `core/process_pulls.py`（新設） | head のブランチ名と、マージ先の設定の `branch_strategy` のセクションから、工程の PR・工程の外・決められないの 3 値を返す。標準ライブラリだけで書き、ファイルも通信も使わない |
| リリースブランチの書式の一致の規則 | 書式から名前の正規表現を作る規則を、標準ライブラリだけの core の部品へ移す。`domains/release/names_decide.py` もそれを使い、版の妥当性（semver）の確かめだけを自分で足す |
| `core/production_merge.py` | 承認の要否を返す `needs_approval` に、見分けの値を受ける経路を足す。上の表の `unset`・`automatic` で、工程の外なら承認が要らないと返す |
| `domains/hooks/strict.py` | `gh pr merge` の対象を読む。番号か URL なら head を知らないとして止め、`ndf ci merge` を案内する。ブランチ名を明示した呼び出しはその名前を、対象を省いた呼び出しだけ作業ディレクトリの現在のブランチを head とする。現在のブランチは `.git`（linked worktree では `.git` のファイルが指す先）の `HEAD` から標準ライブラリで読み、ブランチでない（detached）なら決められないとする |
| `ci_cli.py` | `ndf ci merge` が GitHub から読んだ PR の head（`head_ref`）と、マージ先のブランチの設定で見分けを呼ぶ。初めの判定（`_approved_by`）とマージの直前の判定し直し（`_Rejudge`）の両方で呼ぶ |

## 決定の記録

### 決定 1: 端末と保存先によらず同じ結果にするため、head のブランチ名と工程の命名の決まりで見分ける

- **質問**: PR が工程の PR かを何で決めるか
- **選んだ案**: PR の head のブランチ名が、次の表の「工程の head の決まり」のどれかに合えば工程の PR とする。合わなければ工程の外とする。設定を読めない・形が違うときは決められないとする

| 工程の PR | head の決まり | 決まりの出所 |
| --- | --- | --- |
| スプリントの PR、設計 PR・確定仕様化の PR | 接頭辞 `sprint/` で始まる | NDF の契約の値（`merged_decide.SPRINT_PREFIX` と同じ値を 1 か所に置く） |
| 版上げの PR | リリースブランチの書式に合う。`{version}` には空でない任意の文字列が当たるとし、版の妥当性は見ない | 設定 `branch_strategy.release.branch`（無ければ `release/v{version}`） |
| ベースブランチから本番へ出す PR（`merge_base_branch`） | `branches.base` と同じ名前（`branches.production` と違うとき） | 設定 `branch_strategy.branches.base` |

- 版の妥当性を見ないのは、書式に形だけ合う名前も工程の PR として止める側へ倒すためである
- 工程の外の PR の head がたまたま決まりに合うと、工程の PR として止まる。安全側の誤りなので許す
- 採らなかった案: ステートマシンの記録に PR の番号かブランチ名があるかで決める。記録は端末ごとの保存先にあり、別の端末で作った工程の PR は記録に無いので工程の外として通る。同じ PR でも端末と保存先（SQLite か PostgreSQL か）で結果が変わり、Value 3・Value 15 に反する。版上げの PR の番号も記録に残らない
- 採らなかった案: PR の本文のマーカーで決める（本文を読むには hook の中で通信が要り、前提 2 に反する。本文は誰でも書き換えられる）
- 採らなかった案: hook の中で `gh pr view` を 1 回呼び、番号の呼び出しでも head を読む（受け入れ条件 1 を番号の呼び出しまで満たせるが、前提 2 に反し、通信の失敗と締め切りの扱いが増える。前提 2 を外すかは利用者が決める）
- **代償**: hook は番号か URL で打つ呼び出しの head を知らないので、工程の外の PR でも止め、`ndf ci merge` へ回す。受け入れ条件 1 は、ブランチ名を明示した呼び出しと、対象を省いた呼び出しで満たす（要求仕様書の受け入れ条件 1 の変更の案）
- 根拠: Value 3 / Value 15 / Value 4（MVV バージョン 11）。利用者の判断（2026-12-02）。要求仕様の前提 2・受け入れ条件 3

### 決定 2: hook が head を知らない呼び出しは止める側へ倒す

- **質問**: hook は、番号か URL で打つ `gh pr merge` で、PR の head をどう扱うか
- **選んだ案**: head を知らないので、見分けを呼ばずに止める。止める理由には `ndf ci merge --pr <番号>` を案内する。ブランチ名を明示した呼び出し（`gh pr merge release/v11.2.2` など）はその名前を、対象を省いた呼び出しは現在のブランチを head として見分ける。どちらも版上げの PR のブランチ名なら工程の PR として止まる
- 採らなかった案: 手元の Git にリリースブランチの書式のブランチがあれば版上げが進行中とみなし、その間だけ番号の呼び出しを止める（手元のブランチの有無は clone ごとに違い、完了した版上げのブランチが残ると止まり続け、別の clone にしか無い版上げの PR は取りこぼす）
- **代償**: 工程の外の PR も、番号か URL で打つと hook で 1 回止まり、`ndf ci merge` を打ち直す手間が 1 回増える
- 根拠: Value 1（MVV バージョン 11）。要求仕様の受け入れ条件 3

### 決定 3: 同じ PR が経路で止まり方を変えないため、`ndf ci merge` にも同じ見分けを使う

- **質問**: hook だけ工程の外を通すか、`ndf ci merge` も通すか
- **選んだ案**: `ndf ci merge` も同じ部品を呼び、工程の外なら承認を求めない（要求の推定 S2）。初めの判定とマージの直前の判定し直しの両方で、そのときに読んだマージ先の設定で見分けを呼ぶ。head のブランチ名は PR の間に変わらないので、見分けが変わるのは待つ間に設定（リリースブランチの書式・ベースブランチ）が変わったときだけである。判定し直しで工程の PR に変われば、これまでの判定し直しと同じく証跡を求め、無ければ止まる
- 採らなかった案: hook だけ直す（hook が案内する先の `ndf ci merge` で同じ PR が承認待ちになり、行き止まりが残る）
- 採らなかった案: 初めの判定だけで見分ける（待つ間に設定が変わり工程の PR に当たるようになっても、承認なしでマージへ進む）
- **代償**: 工程の手順（プラン）の外から利用者や AI が `ndf ci merge` を打つときも、head が決まりに合わない PR は承認を求めない。工程の PR は head が決まりに合うので、どこから打っても変わらない
- 根拠: Value 4（MVV バージョン 11）

### 決定 4: 本番へ届けない PR の扱いを変えないため、CD の承認の検査は変えない

- **質問**: CD の承認の検査も、工程の外の PR を扱わないようにするか
- **選んだ案**: 変えない。`trunk` は版上げの PR だけを扱うので、このリポジトリでは工程の外の PR を止めない。`merge_base_branch`・`release_branch` では本番宛ての PR を head によらず扱う（`fix/typo` と `release/v11.2.2` は実行で、`sprint/` はコードの規則で確かめた）
- 採らなかった案: 戦略ごとに head の書式を決めて工程の外を除く。理由は 2 つある。検査の規則はマージの主体の決定（`route_decide.merger_of`）にも使われ、変えると工程の外の PR をマージする主体が、CD の workflow から `ndf ci merge` へ変わる。工程の外で止まった報告は無い
- **代償**: 非 `trunk` で、検査を必須のチェックにしたリポジトリでは、工程の外の PR も承認の証跡を求められる
- 根拠: Value 4（MVV バージョン 11）。要求仕様の受け入れ条件 8

## 影響と危険

- **働く範囲**: プラグインを入れた、本番へ自動で届くリポジトリすべて。手動だけの届け先のリポジトリでは、hook は今も止めない
- **プロジェクトごとに違うもの**: リリースブランチの書式は設定 `branch_strategy.release.branch`、ベースブランチは `branch_strategy.branches.base` で受ける。スプリントの接頭辞は NDF の契約の値で、設定では変えない
- **当たるモード**: すべて。hook は工程のモードを見ない
- **防げること**: 工程の PR は、作った端末・マージする端末・ステートマシンの保存先によらず、head が決まりに合うので止まる。PR を作った直後で記録がまだ無くても同じである。版上げの PR は、ブランチ名で打っても現在のブランチで打っても、リリースブランチの書式に合うので止まる
- **防げないこと**: head が決まりに合わない名前の工程の PR は、工程の外として通る。これを防ぐ条件は、工程が PR を作るすべての経路で head が決まりに合うことである。実装で、PR を作る経路（スプリント・設計 PR・確定仕様化の PR・版上げの PR）の head を一覧にし、決まりに合わない経路があれば決まりの表へ足す（未確認の表の 1 行目）
- **壊れうる箇所**: 決まりの表と、工程が実際に付けるブランチ名がずれると、工程の PR が承認なしに本番へマージされる。スプリントの接頭辞は 1 か所に置き、ブランチ名を作る側と見分ける側が同じ値を読む
- **同じファイルを触る別の変更**: #5132 も `plugins/ndf/contracts/hooks/guards.json` を触る。触る項目は別で、重ならない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 本番へ自動で届く設定なら hook が働く | 工程の外の PR は、ブランチ名か現在のブランチで打つ `gh pr merge` が通る。番号で打つと `ndf ci merge` へ回り、承認なしでマージへ進む。工程の PR は今と同じ | 無し |
| モバイルアプリ | 届け先が手動だけなら hook は止めない | 変わらない | 無し |
| 業務文書だけ | 本番チャネルが無い設定は hook が止めない | 変わらない | 無し |

### このリポジトリだけの事情

- 無し（見分けに使うスプリントの接頭辞は NDF の契約の値で、リリースブランチの書式とベースブランチは設定の値を読むだけである。ブランチ戦略 `trunk` はこのリポジトリの設定である）

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 自動で届く設定で、`gh pr merge fix/typo` と、現在のブランチが `fix/typo` のときの対象を省いた `gh pr merge` を hook が止めない。番号で打つ `gh pr merge 5085` は止め、理由に `ndf ci merge` を案内する | 見分けを呼ばず常に止めると落ちる。番号の呼び出しを通すと落ちる |
| 2 | `gh pr merge sprint/5133-x`、`gh pr merge release/v11.2.2`、現在のブランチが `sprint/` か版上げのブランチのときの対象を省いた呼び出しを、hook が止める。ベースブランチの名前も止める | 決まりの表のどれかを見ないと落ちる |
| 3 | 設定を読めない・形が違う・現在のブランチが detached のとき、hook が止め、`ndf ci merge` が承認を求める | 決められないときに「工程の外」を返すと落ちる |
| 4 | `ndf ci merge` が、head が `fix/typo` の PR を、`automatic` と `unset` の設定で承認の証跡なしにマージへ進める | 見分けを呼ばないと落ちる |
| 5 | `ndf ci merge` が、head が `sprint/` か版上げのブランチの PR を、証跡が無ければ `--production-gate` の形で終える。待つ間に設定のリリースブランチの書式が変わり head が合うようになったとき、マージの直前の判定し直しで止まる | 工程の PR を工程の外として通すと落ちる。判定し直しで見分けを呼ばないと落ちる |
| 6 | 届け先が手動だけの設定で、head によらず hook が止めない | 手動の設定で見分けの結果により止めると落ちる |
| 7 | コメントを書く `gh` の呼び出しの証跡のマーカー検査が、見分けの結果に依らず止める | マーカーの検査を見分けの後ろへ移すと落ちる |
| 8 | 設計書の「今の姿」の表と決定 4（レビューで読んで確かめる。文言を照合するテストは書かない） | — |

見分けは head のブランチ名と設定だけで決まるので、別の端末で作った PR と、作った直後の PR は、上の表の同じ head の場合で縛れる。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5133 | 実装する | — | `plugins/ndf/src/ndf/core/process_pulls.py`、`plugins/ndf/src/ndf/core/production_merge.py`、`plugins/ndf/src/ndf/domains/release/names_decide.py`、`plugins/ndf/src/ndf/domains/worktree/merged_decide.py`、`plugins/ndf/src/ndf/domains/hooks/strict.py`、`plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/tests/core/test_process_pulls.py`、`plugins/ndf/tests/core/test_production_merge.py`、`plugins/ndf/tests/domains/hooks/test_strict.py`、`plugins/ndf/tests/adapters/test_ci_cli.py`、`plugins/ndf/skills/development-workflow/references/production-merge.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/README.md`、`docs/specifications/ndf-production-merge-approval.md` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 工程が付ける head の一覧 | 工程が PR を作るすべての経路の head が、決定 1 の表に合うかを確かめていない。実装で、PR を作る Skill とスクリプトの head を一覧にし、合わない経路があれば表へ足してから見分けを入れる |
| ベースブランチから本番へ出す PR の head | `merge_base_branch` で版上げの PR の head が `branches.base` かリリースブランチかを確かめていない。実装で確かめ、表の 3 行目を合わせる |
| 非 `trunk` の必須チェック | `merge_base_branch`・`release_branch` で `ndf/release-approval` を必須にした代表のリポジトリが実在するかを確かめていない。見つかれば、決定 4 の代償に当たる運用の報告をその時点で受ける |

## 外部の調査

省く: プロジェクトの中の取り決め（ブランチの命名の決まりと設定の値）だけで形が決まり、外部の標準・製品・ライブラリで置き換える部分が無い
