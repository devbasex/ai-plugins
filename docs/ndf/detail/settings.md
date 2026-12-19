---
covers:
  - "plugins/ndf/contracts/version.json"
  - "plugins/ndf/contracts/causes/**"
  - "plugins/ndf/contracts/data/**"
  - "plugins/ndf/contracts/domains/**"
  - "plugins/ndf/contracts/facts/**"
  - "plugins/ndf/contracts/limits/**"
  - "plugins/ndf/contracts/live-samples/**"
  - "plugins/ndf/contracts/replaceable/**"
  - "plugins/ndf/contracts/schemas/**"
  - "plugins/ndf/src/ndf/contracts/**"
  - "plugins/ndf/src/ndf/checks/**"
  - "plugins/ndf/src/ndf/domains/places/**"
  - "plugins/ndf/src/ndf/domains/project/**"
  - "plugins/ndf/src/ndf/domains/samples/**"
  - "plugins/ndf/src/ndf/domains/settings/**"
  - "plugins/ndf/src/ndf/core/branch_strategy*.py"
  - "plugins/ndf/src/ndf/core/canonical_digest.py"
  - "plugins/ndf/src/ndf/core/json_pointer.py"
  - "plugins/ndf/src/ndf/core/store_relocate.py"
  - "plugins/ndf/src/ndf/core/mdtable.py"
  - "plugins/ndf/src/ndf/core/places.py"
  - "plugins/ndf/src/ndf/core/settings.py"
  - "plugins/ndf/src/ndf/place_paths.py"
  - "plugins/ndf/src/ndf/safe_read.py"
  - "plugins/ndf/src/ndf/safe_write.py"
  - "plugins/ndf/src/ndf/values.py"
  - "plugins/ndf/skills/ndf-policies/**"
  - "plugins/ndf/tests/domains/settings/**"
  - "plugins/ndf/tests/domains/test_branch_flows.py"
  - "plugins/ndf/tests/domains/test_entrypoints.py"
  - "plugins/ndf/tests/contracts/**"
  - "plugins/ndf/tests/checks/**"
  - "plugins/ndf/tests/core/test_places.py"
  - "plugins/ndf/tests/core/test_settings.py"
  - "plugins/ndf/tests/core/test_markdown_tables.py"
  - "plugins/ndf/tests/core/test_descriptor_locks.py"
  - "plugins/ndf/tests/core/test_retry_loops.py"
  - "plugins/ndf/tests/core/test_branch_strategy*.py"
  - "plugins/ndf/tests/core/test_store_relocate.py"
  - "plugins/ndf/tests/domains/project/**"
  - "plugins/ndf/tests/fixtures/branch_strategy/**"
  - "scripts/check-legacy-branch-decl.py"
  - "scripts/legacy-branch-decl.json"
  - "scripts/check-pr-base.sh"
  - "scripts/tests/test_check_legacy_branch_decl.py"
  - "scripts/tests/test_pr_base_guard.py"
  - "scripts/tests/test_light_checks_declared.py"
  - ".ndf/project.json"
  - ".ndf/pace.json"
  - "plugins/ndf/tests/core/test_fixed_size_reads.py"
  - "plugins/ndf/tests/domains/test_ndf_settings.py"
  - ".ndf/instructions.json"
  - ".github/workflows/script-structure.yml"
  - ".github/workflows/pr-base-guard.yml"
  - "scripts/check-script-structure.py"
  - "scripts/ndf-vulture-keep.txt"
---

# 設定と規約 詳細設計書

リポジトリごとの設定（`.ndf/`）と、NDF の中の定義（`contracts/`）、それを読む部品と確かめる検査（`ndf check`）を書く。要求は [要求定義書の 9](../requirements.md#9-設定と規約中)、外との約束の一覧は [設計書](../design.md#外との約束) にある。

## 何をするか

- **リポジトリごとの違いを `.ndf/*.json` で受ける。** ブランチ戦略、検査とテスト、Issue の管理先、フェーズなど。NDF のコードにリポジトリ固有の名前を書かない
- **時間・回数・停止理由・終了コード・保存先などの値を `contracts/` に 1 か所で持つ。** コードは名前で引き、値を写さない
- **すべてのサブコマンドが同じ形の結果 JSON を返す。** 呼ぶ側は `status` と `cause.kind` で次の手を決める
- **規約の文書（`plugins/ndf/docs/contracts/`）を定義から作り、実物との食い違いを検査で落とす**

## モジュールの構成

| まとまり | 場所 | 責務 |
| --- | --- | --- |
| 上限の値 | `contracts/limits/` | 1 つの方針を 1 ファイルで持つ。秒・回数・間隔・量 |
| 停止理由 | `contracts/causes/` | 1 つの種類を 1 ファイルで持つ。既定の次の手と、終了コードの区分を指す |
| 事実の表 | `contracts/facts/`・`contracts/domains/` | 終了コードの区分、保存先、ランタイム、公開する面など、2 か所以上が読む表 |
| 文書の定義 | `contracts/data/` | 共通原則、消した項目の表、ブランチ戦略の既定、ツールの版など |
| 形 | `contracts/schemas/` | 結果 JSON、`.ndf/` の設定ごとのスキーマ、サブコマンドごとの引数と結果。2 つ以上のサブコマンドが同じ形で出す部分（[承認の材料の項目](approval.md#承認の材料の項目) など）は 1 ファイルに置き、それぞれの結果から参照する |
| 見本 | `contracts/live-samples/`・`contracts/replaceable/` | 相手の API の実際の応答の見本と、ライブラリで置き換えられる自作の形 |
| 版 | `contracts/version.json` | 保存されるデータが写す定義の版。表ごとには持たない |
| 読み手 | `src/ndf/contracts/` | 表を 1 プロセスに 1 回だけ読み、結果 JSON を組んで形を確かめて出す |
| 保存先 | `core/places.py`・`place_paths.py`・`domains/places/` | 保存先の表の名前からパスを求めて用意する |
| ブランチ戦略とフェーズ | `core/branch_strategy*.py` | `.ndf/project.json` の `branch_strategy` と `phase` を読む |
| 設定の値を解く | `core/settings.py` | 設定のキーの定義をスキーマから集め、スコープごとのファイルと環境変数から、キーごとに 1 つの値を決める |
| 設定を作る・直す | `domains/project/`・`domains/settings/` | `ndf project` がリポジトリを測って設定を書き、設定から GitHub の保護を作る。`ndf settings migrate` が消した項目を外し、`ndf settings schema`・`list`・`get` がキーの定義と今効いている値を返し、`set`・`unset`・`receive` が 1 つのスコープのファイルへ値を書く |
| 検査 | `src/ndf/checks/` | `ndf check`。兆候、層の向き、値の重複、禁止語、規約の生成物 |
| 見本の照合 | `domains/samples/` | テストの見本が、相手の公開した記述と合うかを確かめる |
| 小さな部品 | `safe_read.py`・`safe_write.py`・`values.py`・`canonical_digest.py`・`json_pointer.py`・`store_relocate.py` | リンクをたどらない読み取り、書き終えてから名前を付ける書き込み、値の形、正規化した JSON のハッシュ、`<git の共通ディレクトリ>/<名前>/` に置いた記録の `.ndf/var/` への移し替え |
| 表の組み立て | `core/mdtable.py` | 製品が書く Markdown の表。tabulate を呼ぶのはここだけで、列の幅をそろえない |
| 方針の知識 | `skills/ndf-policies/` | ブランチの運用の原則。AI が判断に迷ったときに読む。利用者が明示して頼んだときの環境ブランチへの cherry-pick とデプロイの PR の手順（`references/`）も持つ |

## 主な処理の流れ

### 結果 JSON

```mermaid
flowchart LR
    S["サブコマンド"] -->|"cause('種類')"| C["contracts/causes"]
    C -->|"区分の id"| E["facts/exit-codes.json"]
    S --> R["result<br/>形を確かめる"]
    R -->|"端末"| T["人が読む表"]
    R -->|"それ以外"| J["1 行の JSON"]
    E --> X["終了コード"]
```

停止理由の種類は表だけが持ち、コードは文字列で引く。終了コードの値は終了コードの表だけが持ち、`0` は成功、`1`〜`6` は止まった区分、`10`〜`29` は人の承認か判断の待ち、`69` は依存の欠け、`75` は一時的な失敗・基盤待ち、`76` はバージョンを探し直して起動し直す合図（`ndf run`・`ndf supervisor` の `--detach` の繰り返しが読む。[会話と分離して動かす](run.md#会話と分離して動かす)）である。

### 設定を読む

1. 保存先の表（`contracts/domains/ndf-files.json`）が、設定ファイルの名前とスキーマを結ぶ
2. 読む部品はスキーマで確かめ、合わなければ既定値へ倒さずに止まる
3. 消した項目の表（`contracts/data/ndf-settings-renames.json`）にある項目が残れば、場所と `ndf settings migrate` を示して止まる。ブランチ戦略は `.ndf/project.json` の `branch_strategy` だけから読み、ほかのファイルに残ったキーは探さない
4. `ndf settings migrate` は、差分とハッシュを示す実行と、そのハッシュを渡して書く実行に分ける

ブランチ戦略の `branches` は、本番（`production`）・開発（`base`）に加えて、本番の前に確かめる検証ブランチの一覧（`verify`。ブランチと、あればデプロイの workflow）を持てる。使い方は [自動開発](run.md#工程) にある。承認を取る PR（`approval.target`）・承認の取り方（`approval.via`）・マージする主体（`merge.actor`）は、`ndf run`・`ndf supervisor` が従う（[GitHub の上の承認とマージに従う](approval.md#github-の上の承認とマージに従う)）。テストのコマンドは `.ndf/project.json` の `test` だけが持つ。

`.ndf/project.json` の `workflow.commit_tools` は、リポジトリの commit の hook（`core.hooksPath`）が使うコマンドの名前を挙げる。hook の中身はリポジトリごとに違い NDF からは読み取れないので、必要なコマンドはリポジトリ側が宣言する。使い方は [自動開発](run.md#異常系) にある。

`.ndf/project.json` の `workflow.regenerate` は、マージで作り直すファイルを、パスのパターン（`paths`）と生成のコマンド（`command`）の組で挙げる。どのファイルが生成物で何で作り直せるかはリポジトリごとに違うので、リポジトリ側が宣言する。無ければ、衝突はすべて AI が解く。コードと同じファイルに生成した値を書くと、ファイルごと作り直せないので、値は別のファイルに分ける。使い方は [自動開発](run.md#生成物の衝突) にある。

### 今効いている値を答える

`ndf settings list` と `get` は、キーごとに、効いている値・決めた[設定のスコープ](#スコープと優先順位)・使わなかった値と理由を返す。`schema` は、値の形・既定・置けるスコープを返す。画面や人が、複数のファイルを開いて比べずに済むようにするためである。どれも読むだけで、何も書かない。

- **キーの一覧は別に持たず、設定のスキーマから集める。** 置けるスコープや重ね方は、スキーマのそのキーの注釈 `x-ndf` に書く（[キーの定義](#キーの定義)）
- **コマンドになるキーと守りのキーには、`x-ndf` の `class` を必ず書く。** 書かないキーは普通の区分になり、書き換えてよいキーとして `schema` に出る。区分の意味は [守り](#守り) にある
- **複数のスコープに置けるキーは、読み手がこの部品から値を引く。** `ndf relay`・`ndf supervisor`・`ndf run`・通知・作業場所のディスクの確かめが、ファイルを自分で開かずにここで解いた値を使う。読み手ごとに重ね方を持つと、`list` に出る値と動きに効く値がずれるためである。作業場所から読むときも、リポジトリと個人設定はメインディレクトリのものを使う。`ndf worktree` が `.ndf/worktree.json` に個人設定（`follow_branch`・`localenv`・`testenv`）を重ねる所も、この部品で解く。個人設定が読めないか形が違えば、ほかの設定のファイルと同じく既定へ倒さずに止まり、ファイルとキーを示す。黙って共有設定だけで動くと、手元の値が効いていないことに気づけないまま進むためである。リポジトリだけに置くキー（`.ndf/project.json` など）の読み手は、今もそれぞれがファイルを読む

### 値を書く

`ndf settings set`・`unset` は 1 つのキーを 1 つのスコープのファイルへ書き、`receive` はユーザーか所有PC の設定のコピーの全体を置き換える。どれも、書く前に全部を確かめ、1 つでも外れれば 1 バイトも書かない。画面・ほかのツール・人が同じ決まりで書けるようにし、置けない所に置いた値が黙って使われない状態を作らないためである。断る条件と、同時に書いたときの扱いは [設定のスコープ](#読み書きの入出力) と [守り](#守り)、誰が変えたかを残す記録は [書いた記録](#書いた記録) にある。

`ndf supervisor --concurrency`・`--priority`・`--scope` と `ndf relay cap` が覚える値も、同じ確かめと記録を通して設定へ書く。値を覚える所を設定の 1 か所にし、`ndf settings get` で今効いている値と決めたスコープが分かるようにするためである。前の版が状態の保存先に覚えた値の扱いは [今の値を移す](#今の値を移す) にある。

### 環境と配る対象

ブランチ戦略は、開発・検証・本番の環境の一覧（`branch_strategy.deploy_environments`）を持てる。1 件は名前・役割（`development`・`verify`・`production`）・マージ先（`branch` か、`branches` の値を指す `channel` のどちらか 1 つ）・承認の要否（`approval`）・反映の後に確かめる URL である。

```json
"deploy_environments": [
  {"name": "production", "role": "production", "channel": "production", "url": "https://example.com"},
  {"name": "qa", "role": "verify", "branch": "qa/epsilon"}
],
"release": {"deliveries": [{"target": "web", "type": "web", "app": "shop", "environment": "production"}]}
```

- 配る対象の行（`release.deliveries`）は、種類（`type`。web・worker・daemon・batch・migration・iac）・属するアプリ（`app`）・配る環境（`environment`）・定義が別のリポジトリにあるときの参照（`repo`）を持てる。`ndf run` は、本番へ自動で届き、結果の読み方（`result`）を持つ行の結果を待つ（[本番へのデプロイの見届け](release.md#本番へのデプロイの見届け)）。1 つのアプリでも Web・ワーカー・定期バッチ・DB の移行は配り方と順序が違うので、対象ごとに行を分け、`app` で束ねる
- `ndf run` と `ndf supervisor` が本番の前に承認を待つかは、上の役割からは決めず、明示の設定（`Strategy.production_approval`）と、無ければフェーズで決める。役割は環境の種類を表すだけで、承認を求める意思を表さないためである。同じブランチに複数の環境が当たることがあるので、本番ブランチに当たる環境の `approval` をすべて見る。決め方は [本番へのマージの承認](approval.md#本番へのマージの承認) にある
- 環境の名前が重複しないこと、`deliveries[].environment` が定義した環境を指すことは、JSON Schema で書けないので `validate` が確かめる

### リポジトリを測る

`ndf project measure` は設定を書かず、候補と根拠だけを返す。名前や中身からの推測は外れうるので、採るかは解析の回答で決める。回答の仕方は [解析の手順](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/development-workflow/references/project-analysis.md) にある。

- **環境と配る対象（`release_candidates`）。** 環境はブランチ戦略（無ければリモートのブランチの構成）から推す。配る対象は `.github/workflows` のワークフローと、compose のサービスのうち自分のコードを動かすもの（Web・ワーカー・定期バッチなど）から推す。ワークフローだけでは、1 回のデプロイでまとめて配るワーカーや定期バッチが見えないためである。compose からは配り方が分からないので、その行は配り方（`trigger`）を持たない
- **テストを走らせる compose のファイル（`compose_files`）。** 開発用らしさをファイルごとに点数にし、最も高い 1 組を選ぶ。本番のビルド用のファイルを選ぶと、テストの使う DB がそこに無いためである。テストのコマンドが実際に使うファイルを、ファイル名やサービスの構成からの推測より重く見る。一緒に重ねて使うファイル（`compose.override.yml` など）は 1 組として扱う。同点か負の点数なら選ばずに空で返す。点数と理由は `compose` に出し、回答する側が選び方を確かめられるようにする
- **サービスの種類（`kind`）。** イメージを名前より先に見る。`queue` という名前の Valkey は、ワーカーでなくキャッシュだからである

### GitHub の保護を作る

`ndf project protect` は、ブランチ戦略の設定（`branch_strategy`）と必須のチェック（`ci.required_checks`。無ければ Pull Request で動く workflow のジョブの名前）から、NDF が前提にする GitHub の保護を組み、今の ruleset との差を計画にする。作る ruleset と中身の一覧、打つ時期は [解析の手順の「GitHub の保護を作る」](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/development-workflow/references/project-analysis.md#github-の保護を作る) にある。計画を組む部分（`protect`）は GitHub へつながず、読み書きは `protect_cli` が行う。

- **2 回に分けて変える。** `--digest` が無ければ差分とハッシュを示すだけにし、利用者が差分を承認した後に、そのハッシュを渡した実行が、差分が同じときだけ GitHub を変える。ハッシュは GitHub を変える手だけから作る。`ndf settings migrate` と同じ形である
- **今の ruleset は名前で見分け、足りない所と食い違う値だけを直す。** 値の比べ方は 3 つで、同じ値へ直す（マージの方式・最新の要求）、足りない要素を足す（必須のチェック・許すマージの方式）、下回れば直す（承認の数）である。人が足した規則・迂回・ruleset は消さず、merge queue の調整の値のように設定で決めない値は、既にあれば人の値を残す。二度目に打つと「設定との差が無い」と出て、何も変えない
- **`docs` ブランチは保護しない。** 組み立てた文書は main から作り直す生成物で、変更が利用者へ届く経路（本番ブランチ）とリリースのタグだけを守れば足りる。`docs` を守ると、GitHub Actions の `GITHUB_TOKEN` は ruleset の迂回の対象に指定できないため、CI の push に書き込み権限のデプロイキーと Actions の secret が必要になり、そのキーは保護の無いすべてのブランチへ push できる。守る得より、強い鍵が 1 本増える害が大きい

### フェーズ

`.ndf/project.json` の `phase` は `initial`（初期開発）・`early`（立ち上げ）・`production`（運用中）のどれかで、`branch_strategy.project_phase`（読み込み済みの中身を受け取る）が読む。無いか知らない値なら未設定とし、`ndf run` と `ndf supervisor` は運用中と同じに扱う。本番へのマージの承認では、フェーズより明示の設定を先に見る（[本番へのマージの承認](approval.md#本番へのマージの承認)）。どちらも中身を宛て先のブランチから読んで渡す（[宛て先のブランチの設定](run.md#宛て先のブランチの設定)）。フェーズごとの態度は [開発指針](../../development-guideline.md) にある。人へ聞く操作を、検証用の環境の外に残る戻せない操作だけに絞る原則は、`contracts/data/ndf-common-principles.md` にある。

説明責任のある所（`accountability`）は、外の監査人・認証機関・顧客へ統制を示す責任のあるファイルの glob・統制の名前・オーナーの部門の組の一覧で、人が設定する。解析は書かない。どこに責任があるかはコードから推測できず、外れると統制の外で変更が流れるためである。運用中のフェーズでは、`ndf supervisor` が起票した改善の候補がここに当たると、その部門が決めるまで流さない（[改善の候補](queue.md#改善の候補)）。

### 検査

`ndf check` は `plugins/ndf/` を見る。規則のしきい値は `checks/rules.json` にある。0 件にできない規則（コピーで生まれた重複）だけはラチェットで基準と比べ、増えたら落とす。`docs/` は見ない。

コピーで生まれた重複は、同じ名前の関数（`copy-dup`）に加えて、名前を変えて残したコピーも本体で数える（`copy-dup-body`）。関数の名前・docstring・型注釈を除き、引数と局所の名前の違いを同じとみなして比べる。名前を変えるだけで `copy-dup` の指摘を通せないようにするためである。指摘の直し方（共通の関数にまとめてコピーを消し、名前を変えて通さない）は `checks/README.md` の 1 か所にあり、修正担当と worker はそれを読む。同じ名前の関数と同じ文字列の数え方は、`ndf run` の [負債の測定](run-refactoring.md#負債を測る) も使う。ラチェットの基準はこのリポジトリのものなので、測定では当てない。

量の上限（`.ndf/project.json` の `budget`）は、使っていない依存と、ライブラリで置き換えられる自作の箇所をどちらも 0 に保つ。置き換えの規則は `contracts/replaceable/` にあり、排他は filelock、表は tabulate、再試行は tenacity へ寄せる。置き換えられないファイルは、規則の `exempt` にパスと理由の組で書く。

禁止語の規則は、用語集の設定の禁止語と、用語集の項目が持つ廃止した語（単独でマッチする廃止した語を含む）を当てる。廃止した語の指摘には替える語を添える。同じ廃止した語を複数の項目が持つときは、その項目の語を全部挙げる。

ツールのバージョンの固定は 2 つの規則が落とす。`tool-pins` は、`npx`・`uvx`・`uv tool` でバージョンを書いてツールを一時実行する行を落とす。`toolchain` は、Python の指定が配る構成の設定（`contracts/data/toolchain.json`）の下限と合うかを見るほか、リポジトリの設定が挙げるワークフローの `setup-uv` の `version`（`latest` は通す）とランチャーの `UV_VERSION=`・`UV_INSTALLER_SHA256=` の行を落とす。NDF が使うツールは常に最新を使う（[開発指針](../../development-guideline.md) の指針 14）ので、固定を新しく足したときに気づけるようにするためである。固定の書き方を例として持つのが役目のファイル（規則の実装とそのテスト）は、規則のデータの `tool-pins.exempt` で外す。

このリポジトリでは、`ndf check` と、CI の軽い検査（用語集の文書と元データの一致、文書の断片の組み立て、プラグインの参照、文書の行数など）を、`.ndf/project.json` の `test.suites` に静的解析（`kind: lint`）として載せる。`ndf run` の検査と手元の確かめが、CI と同じ規則で push の前に変更を落とすためである（流し方は [自動開発](run.md#工程)）。CI のワークフローへ検査を足したときの載せ忘れは、`scripts/tests/test_light_checks_declared.py` が両方のコマンドを照らして落とす。PR の差分の範囲・宛て先・GitHub の読み取りが必要な検査は、push の前に流せないので CI だけに置く。`ndf check` のエントリポイントは自分の隣の `src` を起動するので、worktree で打てば導入済みの版でなくその worktree のコードを検査する（[導入と起動](install.md#決めたことと理由)）。

### 設定のスコープ

ユーザー・所有PC・リポジトリごとに NDF の設定を変えられるようにし、今効いている値と決めた所を 1 つのコマンドで答える。同じキーを複数の所に書けるので、どれが効くか（優先順位と重ね方）と、どこに置けるかをキーごとに決めておく。書いていなければ、どのキーも `.ndf/` だけを読んでいたときと同じに動く。

#### スコープの具体例

文脈の運用上限（`relay.context_limit`）の既定は 350,000 token である。ある人が、次の 3 か所に値を書いたとする。

| スコープ | 書いた値 |
| --- | --- |
| ユーザー（nd-factory の画面で決めた） | 300000 |
| 所有PC（メモリの小さいノート PC） | 250000 |
| リポジトリ（長い会話が必要なリポジトリ） | 400000 |

そのリポジトリでも、そのノート PC とそこで動くコンテナでは 250000、ほかの PC では 300000 が効く。このキーは、書いた値のうち小さい方を使うためである（[重ね方](#重ね方)）。リポジトリの 400000 は、ほかのスコープに値が無い PC でだけ効く。どこで決まったかは次のように読める。

```console
$ ndf settings get relay.context_limit
{"tool": "settings", "status": "ok", "items": [{
  "key": "relay.context_limit", "value": 250000, "scope": "pc",
  "path": "~/.config/ndf/settings/pc.json", "applies": "now",
  "unused": [
    {"scope": "repo", "value": 400000, "reason": "larger"},
    {"scope": "user", "value": 300000, "reason": "larger"},
    {"scope": "default", "value": 350000, "reason": "overridden"}]}]}
```

一方、同時に流す数（`queue.concurrency`）は、リポジトリに書いても効かない。動かせる数はマシンで決まるので、所有PC にしか置けないと決めてあるためである。`ndf settings set queue.concurrency 8 --scope repo` は、ファイルを変えずに断る。

#### スコープと優先順位

下の行ほど優先する。ただし、小さい方・大きい方を使うキーは、優先の順ではなく値を比べて決める（[重ね方](#重ね方)）。

| 順 | 名前 | 引数の値 | 効く範囲 | 置き場 | 書く人 |
| --- | --- | --- | --- | --- | --- |
| 1 | 既定 | `default` | 全部 | NDF の `contracts/` | NDF の開発 |
| 2 | ユーザー | `user` | その人のすべての PC とコンテナ | `<設定の置き場>/user.json`（コピーだけ） | 外の管理の場（nd-factory など） |
| 3 | 所有PC | `pc` | その PC と、そこで動くコンテナ | PC の `<設定の置き場>/pc.json`。コンテナの中の同じ場所にはコピー | その PC の利用者、または PC で動く nd-factory |
| 4 | リポジトリ | `repo` | そのリポジトリの作業の全部 | `.ndf/*.json`（git で追跡する） | 開発する人（Pull Request で入れる） |
| 5 | 個人設定 | `local` | そのリポジトリの、その clone（worktree を含む） | メインディレクトリの `.ndf/*.local.json`（git で追跡しない） | その clone の利用者 |
| 6 | 起動ごと | `launch` | その起動だけ | 環境変数と引数 | 起動する人 |

`<設定の置き場>` は `${XDG_CONFIG_HOME:-~/.config}/ndf/settings/` である。

- **コンテナごとのスコープは置かない。** コンテナはセッションに紐づいて短命で、作り直すと値が黙って消え、計画の上限などが既定に戻るためである。コンテナの中では `pc` と `user` の書き込みを断る（例外は [コンテナのスコープの廃止](#コンテナのスコープの廃止) の NDF のコマンドが覚える値）
- **外の管理の場が無ければ、2 が無いだけで、ほかは同じように働く**

コンテナの中かは、`/.dockerenv` か `/run/.containerenv` があるかで決める。どちらも作らない実行環境のために、起動する側が環境変数 `NDF_IN_CONTAINER=1` を渡せるようにする。

#### スコープごとの置き場

どのスコープのファイルも、キーを入れ子にした同じ形で書く。キー `relay.context_limit` は、PC では次のように置く。

```json
{"version": 1, "relay": {"context_limit": 250000}, "worktree": {"disk": {"free_floor_gib": 10}}}
```

- **リポジトリと個人設定では、キーの最初の語がファイルを決める。** 最初の語と同じ名前の `.ndf/<名前>.json` が今あれば、そのファイルである。`worktree.disk.free_floor_gib` は `.ndf/worktree.json` の `disk.free_floor_gib` になる。無い語（`relay`・`run`・`queue`・`notify`）は、新しい `.ndf/settings.json` に置く
- **個人設定は、どのファイルにも `.local.json` を付けた組で広げる。** `.ndf/worktree.local.json` はそのまま読むので、移す作業が無い。`.ndf/settings.local.json` は、初めて書くときに `.ndf/.gitignore` へ足す

#### ユーザーと所有PC のコピー

正本はコンテナの外にあり、コンテナはコピーを読む。bind mount は使わない。

```mermaid
flowchart LR
    F["外の管理の場<br/>ユーザーの設定の正本"] -->|ndf settings receive| C["コンテナのコピー<br/>user.json・pc.json"]
    F -->|ndf settings receive| P["PC のコピー<br/>user.json"]
    H["PC の pc.json<br/>所有PC の設定の正本"] -->|ndf settings receive| C
    C --> R["解く部品<br/>1 つの値にする"]
```

- **渡す側は、コンテナを作った直後と、正本が変わったときに `ndf settings receive` を打つ。** ファイルの全体を標準入力で渡し、NDF が形を確かめてから置き換える。途中まで書いたファイルを読ませず、置き場のパスを渡す側に知らせなくてよい
- nd-factory を使わない人は、PC で次の 1 行を打てば同じことができる

```bash
docker exec -i <コンテナ> ndf settings receive --scope pc < ~/.config/ndf/settings/pc.json
```

- **コンテナから正本へ戻す道を作らない。** コンテナの中でコピーを直に書き換えても、効くのはそのコンテナだけで、次の `receive` で戻る。コンテナの中の AI は利用者と同じ権限で動くので、コピーの書き換えそのものは防げない。防ぐのは、ほかのコンテナと PC へ広がることである
- コピーは、渡した所・正本の版・受け取った時刻を `copied` に持つ。`ndf settings list` がこれを返すので、渡す側は古いコピーを見つけられる
- PC の側に NDF が無いとき（NDF をコンテナの中だけに入れている devbase など）は、`pc.json` を手で書く。形の確かめは、コンテナの `receive` が受け持つ

#### コンテナのスコープの廃止

コンテナのスコープ（`container`）は廃止し、コンテナごとに設定を持たない。このスコープへの書き込みと、前の版がコンテナの `<設定の置き場>/container.json` に残した値は、次のように扱う。

- **`ndf settings set|unset --scope container` は、書かずに断り、移す先を案内する。** マシンで決める値は所有PC（コンテナの外は `--scope pc`、中は PC の `pc.json` に書いて `ndf settings receive --scope pc` で渡す）、リポジトリで決める値は `--scope repo`、その clone だけの値は `--scope local` に書く
- **`ndf supervisor --concurrency` と `ndf relay cap` は、所有PC に書く。** コンテナの中では所有PC のコピーに書き、そのコンテナですぐ効く。次の `receive` で PC の正本の値に戻るので、残したい値は PC の `pc.json` に書く
- **前の版がコンテナのスコープに書いた値のうち、NDF のコマンドが覚えた `queue.concurrency`・`relay.max_named` は、`ndf supervisor` と `ndf relay` が初めて読むときに所有PC へ移し、`container.json` から消す。** 所有PC に値があれば所有PC の値を残す。NDF が自分で書いた値なので、利用者に確かめない（MVV の Value 1）
- **ほかの値は移さず、使わない。** `ndf settings list` が `reason: scope_retired` としてキーの名前と移す先の案内を返す。利用者が書いた値で、所有PC へ移すと PC の正本と食い違うためである

#### キーの定義

1 つのキーの決まりは、設定のスキーマ（`contracts/schemas/ndf-settings/*.schema.json`）の、そのキーの所に置く。型・範囲・既定・日本語の説明はスキーマの標準の項目で持ち、スコープ・重ね方など NDF だけの決まりを注釈 `x-ndf` に書く。

```json
"context_limit": {
  "type": "integer", "minimum": 1,
  "description": "文脈の運用上限。これ以上になると引継ぎへ切り替える",
  "x-ndf": {
    "scopes": ["user", "pc", "repo", "local", "launch"],
    "merge": "min", "applies": "now", "class": "normal",
    "unit": "token", "since": "12.4.0",
    "env": "NDF_CONTEXT_LIMIT", "default_from": "limits/context.limit#count",
    "description_en": "Context size at which the session is handed over"
  }
}
```

| 項目 | 意味 | 書かないとき |
| --- | --- | --- |
| `scopes` | 置けるスコープ。ここに無いスコープの値は使わず、理由を返す | リポジトリだけ |
| `merge` | 重ね方（下の表） | `override` |
| `applies` | 効く時点。`now` は次に読むとき、`step` は次の工程から、`launch` は次の起動から | `step` |
| `class` | 区分。`normal`・`guard`（守り）・`command`（コマンド） | `normal` |
| `writer` | そのキーを書く専用のコマンド（`branch_strategy` の `ndf project branch-strategy` など） | 無し |
| `pending` | 値を使う側を、まだこの設定へ移していないキー。`schema`・`list`・`get` がそのまま返し、`schema` の `settable` は偽になる。読み手を移す Pull Request で消す | 偽 |

**`x-ndf` を書かないキーは、リポジトリだけに置ける上書きのキーになる。** スコープを広げるには書き足しが必要なので、書き忘れて広がることが無い。

既定の値は `contracts/limits/` と工程の定義に残し、スキーマからは場所を指す。固定のままの値と同じ置き場で、値を 1 か所に保つ。

#### 重ね方

| 値 | 働き | 使う所 |
| --- | --- | --- |
| `override` | 優先するスコープの値を使う。配列も丸ごと置き換える | ほとんどのキー |
| `deep` | オブジェクトを下のキーごとに重ねる。下のキーの値は置き換える | `worktree.localenv`・`testenv`（今の個人設定と同じ）・`verify.environments` |
| `min`・`max` | 書かれた値のうち、小さい方・大きい方を使う。優先するスコープでも緩められない | 回数の上限と文脈の上限は `min`、ディスクの空きの下限と工程の時間の上限は `max` |

`min` と `max` は、人が書いた値だけを比べる。既定の値は比べず、どこにも書いていないときだけ使う。比べると、既定より緩い値を誰も選べなくなるためである。

#### 設定にするキー

| キー | 既定 | 置けるスコープ | 重ね方 | 効く時点 |
| --- | --- | --- | --- | --- |
| `relay.context_limit`（token） | 350000 | ユーザー・所有PC・リポジトリ・個人設定・起動ごと | 小さい方 | すぐ |
| `relay.context_decide_from`（token） | 300000 | 上と同じ（起動ごとを除く） | 小さい方 | すぐ |
| `relay.max_named`（本） | 6 | 所有PC | 上書き | すぐ |
| `queue.concurrency`（件） | 5 | 所有PC | 上書き | すぐ |
| `queue.judge_interval_seconds`（秒） | 300 | 所有PC | 上書き | すぐ |
| `queue.stocktake_interval_seconds`（秒） | 604800（7 日） | 所有PC | 上書き | すぐ |
| `queue.priority` | 無し（最後に流す） | 個人設定 | 上書き | すぐ |
| `queue.scope` | 無し（全部の Issue） | 個人設定 | 上書き | すぐ |
| `verify.slots`（件） | 1 | 所有PC | 上書き | すぐ |
| `verify.environments` | 無し | 所有PC・リポジトリ | 下のキーごとに重ねる（`deep`） | すぐ |
| `verify.settled_at` | `release` | リポジトリ | 上書き | すぐ |
| `run.repairs`（回） | 3 | ユーザー・所有PC・リポジトリ | 小さい方 | 次の起動から |
| `run.conflicts`（回） | 5 | 上と同じ | 小さい方 | 次の起動から |
| `run.steps.<工程>.seconds`（秒） | 工程の定義の値 | 所有PC・リポジトリ | 大きい方 | 次の工程から |
| `run.steps.<工程>.model` | 無し（`claude` の既定） | ユーザー・所有PC・リポジトリ・個人設定 | 上書き | 次の工程から |
| `run.steps.<工程>.effort` | 無し（同上） | 上と同じ | 上書き | 次の工程から |
| `notify.slack_channel` | 無し（通知しない） | ユーザー・所有PC・個人設定・起動ごと | 上書き | すぐ |
| `notify.slack_mention` | 無し | 上と同じ | 上書き | すぐ |
| `organizer.commands` | 無し（NDF の目録だけ） | ユーザー・所有PC・リポジトリ | 下のキーごとに重ねる（`deep`） | すぐ |
| `worktree.disk.free_floor_gib`（GiB） | ディスクの 10%（5〜20） | 所有PC・リポジトリ | 大きい方 | すぐ |

- `worktree.disk.free_floor_gib` の既定はディスクの大きさから計算するので、どこにも書いていなければ、`schema`・`list`・`get` は値を `null` で返す
- 通知の宛て先とメンションは、読み手へ環境変数（`SLACK_CHANNEL_ID`・`SLACK_USER_MENTION`）の名前で渡す。環境変数と `.env` にあればその値、無ければほかのスコープの値を使う。hook は設定のファイルが読めなくても止めず、環境変数の値だけで知らせる
- `<工程>` は工程の定義にある AI と検査の工程の名前（`build`・`review`・`fix` など）だけを受ける。知らない名前は断る
- 判断開始の値（`context_decide_from`）が運用上限を上回れば、運用上限まで下げる。それぞれを重ね方で 1 つの値にした後に比べる
- **所有PC の `queue.concurrency` は、PC 全体の合計ではない。** `ndf supervisor` は環境ごとに自分の流す数を数え、ほかのコンテナの数を知らない。コンテナが 2 つあれば、それぞれがこの数まで流す
- **モデルの名前は、先頭が英数字で、英数字と `.`・`_`・`:`・`/`・`[`・`]`・`-` だけを受ける。** 子の `claude` の引数になるので、`-` で始まる値が別の引数として読まれないようにする
- Slack の宛て先は、公開リポジトリに置くと社内の事情が残るので、リポジトリには置けない。token は環境変数のままである。`.env` に書く今の形は、起動ごとの値として読む
- 工程ごとにモデルを替えたときの費用と手戻りの差は、測っていない。既定は替えず、替える人が測る

#### 値を解く

すべての読み手が 1 つの部品（`core/settings.py`）から値を引く。部品は、キー・作業場所・環境変数を受け取り、値・決めたスコープ・使わなかった値を返す。

1. キーの定義を読む。知らないキーなら誤りにする
2. 置けるスコープのファイルを、優先の順に読む
3. 置けないスコープに書いてある値は、使わずに理由を残す
4. 型と範囲を確かめる
5. 重ね方で 1 つの値にする。無ければ既定を使う

- **標準ライブラリだけで書く。** 文脈の上限は hook も読む。hook は `jsonschema` を読まずに短い時間で終わる決まりなので（[操作の見張り](hooks.md)）、型・範囲・選べる値だけをこの部品で確かめる。書くときは、スキーマの全体で確かめる
- **リポジトリの設定をどこから読むかは、今の決まりのままにする。** `main_keys` のキーはメインディレクトリ、ほかは作業場所、`ndf run` は宛て先のブランチから読む（[宛て先のブランチの設定](run.md#宛て先のブランチの設定)）。Pull Request の中身で承認の決まりを動かせないようにするためである

置き場のファイルや値に誤りがあったときの扱いは [異常系の扱い](#異常系の扱い) にある。

#### 読み書きの入出力

画面・ほかのツール・人が、同じコマンドを使う。出力は、今の結果 JSON（`tool`・`status`・`items`・`metrics`）に載せる。終了コードも今の区分を使う。

| コマンド | 働き |
| --- | --- |
| `ndf settings schema` | キーの定義の一覧を返す。この NDF が知る全部のキーで、書けるかどうか（`settable`）を付ける |
| `ndf settings list [--scope <スコープ>]` | 効いている値・決めたスコープ・使わなかった値を返す。`--scope` を付けると、そのファイルに書いてある値だけを返す |
| `ndf settings get <キー>` | 1 つのキーについて `list` と同じものを返す |
| `ndf settings set <キー> <値> --scope <スコープ> [--if-revision <版>]` | 確かめてから書き、前の値と次に効く値を返す |
| `ndf settings unset <キー> --scope <スコープ> [--if-revision <版>]` | そのスコープの値を消し、次に効く値を返す |
| `ndf settings receive --scope user\|pc` | コピーの全体を標準入力から受け取って置き換える。所有PC のコピーはコンテナの中だけで受け取る（コンテナの外では `pc.json` そのものが所有PC の設定で、`set --scope pc` で書く） |
| `ndf settings migrate` | 人が書いた `.ndf/` の旧いキーを、差分を示してから書き換える |

`schema` のほかは `--root <リポジトリ>` を受け、省けば今の場所のリポジトリを使う。リポジトリの外では、リポジトリと個人設定の無い結果を返す。`<値>` は、文字列のキーならそのまま、ほかは JSON として読む。

#### 版の違いを扱う

- **`metrics` に、入出力の形の版（`format`）と NDF の版を入れる。値を返すコマンドは、スコープごとのファイルの版（`revisions`）も入れる。** 項目を足すだけなら `format` を上げず、消すか意味を変えるときに上げる。`ndf run --status` と同じ決まりである
- **画面は、そのマシンの `schema` が返したキーだけを編集させる。** 画面がキーの一覧を自分で持つと、NDF の版ごとに食い違う
- **`set` は知らないキーを断り、`receive` は受け取って `unknown_key` に並べる。** `set` は書き間違いを見つけ、`receive` は新しい版のために書いた設定を古い版のコンテナへ渡せるようにする。知っているキーの形が違うときは、`receive` も全体を断り、前のコピーを残す
- この仕組みの無い古い NDF は、`ndf settings schema` を引数の誤りとして終了コード 2 で断る。画面はこれを見て「この版では編集できない」と出せる

#### 同時に書く

- **書くときは、ファイルごとの排他の中で読み直し、渡したキーだけを替えて、一時ファイルから置き換える。** 違うキーを同時に書いても、互いを消さない
- **`--if-revision` には、`list` が返したファイルの版（中身の SHA-256）を渡す。** 読んだ後にファイルが変わっていれば `refused` で断り、今の版を返す。画面は必ず渡す。渡さなければ後の値が残るが、出力の `previous` に前の値が出るので、消えたことに気づける
- 排他は、ほかの設定の書き込みと同じ filelock を使う。リポジトリのファイルを手で直したエディタとの競合は、`--if-revision` だけが見つける

#### 書いた記録

`set`・`unset`・`receive` がファイルを書いたら、状態の保存先の `settings-changes.jsonl` へ 1 行を足す。持つのは、時刻・書いた人（`--by`。省けば OS の利用者の名前）・コマンド・スコープ・ファイル・NDF の版と、`set`・`unset` ならキーと前後の値、`receive` ならコピーの前後のハッシュである。同じ値を書く・無い値を消すなど、ファイルが変わらなかったときは足さない。ユーザー・所有PC のファイルは git の履歴に残らないので、誰が変えたかをここで追う。リポジトリの値は git の履歴にも残る。コンテナの中の記録はコンテナと一緒に消えるので、外の管理の場は自分の側にも残す。

`ndf supervisor` と `ndf relay cap` が設定へ書いたときと、前のバージョンの値を移したときも、同じ 1 行を足す。移したときの書いた人は、利用者でなく NDF が移したことを示す固定の名前にする。利用者が書いていない値がどこから来たかを追えるようにするためである。

#### 守り

離れた所から設定を書けるようになると、設定の中の 1 行が、その PC で動くコマンドになりうる。守るのは次の 5 つである。

- **広げていないキーは、リポジトリにしか置けない。** ユーザー・所有PC に置けるのは、上の表にあるキーだけである。どれも数・選べる値・形を絞った名前で、コマンドとパスを含まない。`receive` は、守りかコマンドのキーを 1 つでも含む中身を全体で断る
- **コマンドのキーは、`set`・`unset` がどのスコープでも断る。** `test.suites[].command`・`release.json` の `steps`・`worktree.json` の `deps` などが当たる。案内には、直すファイルの場所を出す。人がファイルを直し、Pull Request の差分で見てから入れる。引数やほかのファイルを通して実行の中身が変わる `deps.uv_sync_args`・`compose_files` も、同じ区分にする
- **個人設定のコマンドは、重ねられるもの（`localenv` と、`expose`・`shared_store` を除く `testenv`）だけを読む。** その clone で人がファイルを直したときだけ効く。`ndf settings` からは書けない
- **守りのキーは、メインディレクトリでは `set` を断る。** `phase`・`runtimes.allowed`・`release.queue.authors` などが当たる。NDF はこれらをメインディレクトリから読むので、そこへ書くと Pull Request を通らずに効く。worktree では書け、マージされてから効く。承認・漏れの検査・許可の一覧を緩める道は、リポジトリの Pull Request の 1 つだけになる。`writer` のあるキーは `set` で書かず、そのコマンドを案内する
- **秘密の値は対象にしない。** token と API キーのキーは作らない。文字列の値が、NDF が出力から伏せる秘密の形に当たれば、`set` と `receive` は値を出力に出さずに断る

`NDF_HOOK_OFF`（見張りを止める）は、起動ごとの環境変数のままにし、残る設定にしない。

#### 今の値を移す

- **`.ndf/` は移さない。** そのファイル・キー・読む場所が、そのままリポジトリと個人設定のスコープになる
- **状態の保存先に前の版が覚えた 4 つの値は、`ndf supervisor` と `ndf relay` が初めて読むときに自動で移す。** `queue/concurrency.json`・`relay/hub/cap.json` は所有PC（コンテナの中では所有PC のコピー）へ、`queue/priority.json`・`scope.json` はそれぞれの clone の個人設定へ移し、元のファイルを消す。NDF が自分で書いたファイルなので、利用者に確かめず、止めない（MVV の Value 1）。`ndf settings migrate` が差分を示すのは、人が書いた `.ndf/` だけである
- 移す先に既に値があれば、移す先の値を残す。元と先の両方を読み続ける形にはしない。どちらが効くかを説明する所が増えるためである

#### PC の都合で決めた値を効かせる

リポジトリの設定は、ユーザー・所有PC の設定より優先する。すべてのキーを上書きにすると、メモリの小さい PC で下げた `relay.context_limit` がリポジトリの大きい値に負けるなど、PC の都合で決めた値が効かない。そこで、値を決める理由でキーを分け、重ね方と置けるスコープをキーごとに決める。

##### 値を決める理由でキーを分ける

値を決める理由を、次の 3 つに分ける。1 つのキーは 1 つだけに当てる。

| 理由 | 正しい値を知っている人 | 当たるキー |
| --- | --- | --- |
| マシンの能力（速さ・容量・動かせる数） | その PC とコンテナを使う人 | `relay.context_limit`・`relay.context_decide_from`・`relay.max_named`・`queue.concurrency`・`queue.judge_interval_seconds`・`verify.slots`・`run.steps.<工程>.seconds`・`worktree.disk.free_floor_gib` |
| 個人の好み（流す順・知らせ先・モデル・費用の掛け方） | その人 | `queue.priority`・`queue.scope`・`notify.slack_channel`・`notify.slack_mention`・`run.steps.<工程>.model`・`run.steps.<工程>.effort` |
| チームの決まり（手戻りに掛ける回数） | リポジトリで開発する人 | `run.repairs`・`run.conflicts` |

- `relay.context_limit` と `relay.context_decide_from` をマシンの能力に入れるのは、上限を下げる理由が PC のメモリと、そこで同時に動く会話の数だからである。長い会話が必要なリポジトリは上げたいが、上げてよいかはマシンが決める
- `run.steps.<工程>.seconds` は、工程の時間の上限である。遅いマシンでは長く必要なので、マシンの能力に入れる。リポジトリのテストが重くて長く必要なこともある
- `verify.environments` は、どの環境があるかをリポジトリが決め、届く手段をマシンが決めるので、リポジトリと所有PC に置いて環境の名前ごとに重ねる。`verify.slots` が `queue.concurrency` 以上でも断らず、1 小さい数として使う。上限は `ndf supervisor --concurrency` で後から下がるので、書いた時に比べても次の周の値とずれるためである。中身は [環境の設定](queue-verify.md#環境の設定) にある
- `verify.settled_at` は、確認を検証環境で済ませるか（`staging`）リリースしたバージョンで確かめるか（`release`）である。検証環境と本番がどれだけ同じかはリポジトリの性質で決まるので、リポジトリにだけ置く。中身は [確認を済みとする時点](queue-verify.md#確認を済みとする時点) にある

##### 重ね方を決めた理由

キーごとの重ね方と置けるスコープは [設定にするキー](#設定にするキー) の表にある。そう決めた理由は次のとおりである。

- **文脈の上限の 2 つは、小さい方を使う。** PC で下げた値は、リポジトリに大きい値があっても必ず効く。リポジトリから既定より上げられるのは、ほかのスコープに値が無いときだけである。起動ごとの `NDF_CONTEXT_LIMIT` も一緒に比べるので、下げることはできるが、ほかのスコープに書いた値より上げることはできない
- **工程の時間の上限は、大きい方を使う。** 遅い PC で延ばした値は、リポジトリに短い値があっても効く。重いテストのためにリポジトリで延ばした値も、速い PC で縮められない。上限を超えた工程は失敗として止まる。長すぎれば止まった工程に気づくのが遅れるだけで済むが、短すぎると動いている工程を失敗にする
- **モデルと考える深さは、上書きにする。** マシンの能力に関わらず、決めるのは使う人の好みと費用である。PC よりリポジトリを優先しても、その人は個人設定でリポジトリに勝てるので、PC の都合で決めた値が効かない問題は起きない

##### 個人設定と所有PC の値が違うとき

個人設定も所有PC より優先する。文脈の上限の 2 つは小さい方を使うので、個人設定に大きい値があっても所有PC の小さい値が効く。モデル・考える深さ・知らせ先は個人の好みで、個人設定を書くのはその clone を使う本人なので、本人の値が勝つ。個人設定のための別の決まりは持たない。

##### 効かない値の知らせ方

- **小さい方・大きい方で比べて負けた値は、`unused` に専用の理由で返す。** 小さい方で負けたら `larger`、大きい方で負けたら `smaller` を返し、優先の順で負けた `overridden` と分ける。同じ理由で返すと、優先するスコープの値がなぜ効かないのかが読み取れないためである。効いた値と同じ値は、優先の順で負けたものとして `overridden` で返す。既定の値は比べないので、いつも `overridden` である。`list`・`get` のほか、`set`・`unset` が返す次に効く値にも同じものが付く
- **リポジトリに書いてある値は、効かない PC があっても移さず、書き換えもしない。** その値は「このリポジトリでの上限」として意味を持ち、ほかのスコープに値が無い PC では効く。効かない理由は `ndf settings get` で分かるので、知らせるための別の警告も持たない（MVV の Value 10）

##### nd-factory の画面への影響

画面は `ndf settings list` が返した値と理由を出せばよく、重ね方を自分で計算しなくてよい。nd-factory の画面が効く値を自分で計算していないかと、知らない `reason` をどう出すかは、未確認である。

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| 設定が無い・スキーマに合わない | 既定値へ倒さず `stopped` で止まり、ファイルと位置を示す |
| 消した項目が残る | 止まり、外すコマンドを示す。消した項目を読み飛ばさない |
| 表の値がスキーマに合わない | 読み手が初めて読む時点で止まる |
| 定義を変えたのに版を上げていない | `ndf contracts check` が落とす。指紋の行を足すまで通らない |
| 保存先を求められない | 推測のパスを返さず止まる |
| 生成物が定義と違う | `ndf check` が落とす。`ndf check --write-spec` で作り直す |
| GitHub の保護の差分を示した後に、GitHub か設定が変わった | `--digest` が合わないので変えずに止まり、今のハッシュを示す |
| GitHub の保護を変える途中で API が失敗した | 止まる。もう一度打つと残りの差分を示す |
| 同じ名前の ruleset の対象（ブランチかタグか）が違う | その ruleset に触れず `refused` を返す |
| 設定のスコープのファイルが無い | そのスコープには値が無いとして進む |
| 設定のスコープのファイルが JSON として読めない・`version` を知らない | 既定へ倒さず止まり、ファイルを示す。hook は今の決まりどおり通し、既定で動いたことを計測の記録に残す |
| 知っているキーの値の形が違う | 止まり、キーとファイルを示す。既定へ倒すと、絞ったつもりの上限が外れる |
| ユーザー・所有PC のファイルに知らないキーがある | 使わずに進み、`unknown_key` としてキーの名前だけを返す（中身を知らないので、値は出さない）。NDF の版が違うコンテナへ同じ設定を渡すため |
| 置けないスコープに値がある | 使わずに進み、`scope_not_allowed` として返す |
| 環境変数の値の形が違う | 使わずに進み、`invalid` として返す。`NDF_CONTEXT_LIMIT` の今の読み手が、正の整数でない値を無視するのに合わせる |
| 消した環境変数 `NDF_RELAY_MAX_NAMED` が残っている | 使わず、キーの名前を添えて `removed` として返す |

## 決めたことと理由

- **値を 1 か所に置き、一致をテストで縛らない。** 写しがあると、片方だけ直したときに食い違う。テストで縛ると、直す所が 2 つに増える
- **停止理由は文でなく種類で返す。** 呼ぶ側が文を読んで判断すると、文の言い換えで動きが変わる
- **表を 1 項目 1 ファイルに分ける。** 並行の変更が同じファイルで衝突しない
- **設定の移行は、示す実行と書く実行に分ける。** 利用者が見ていない差分を書かない
- **読み手の無い設定・キー・定義は持たない。** 書いても効かない設定は、利用者に効くと思わせ、保つ手間だけが残る。読む工程が無くなったら、スキーマと保存先の表からも消す。読み手はコードとは限らず、`.ndf/design.json` の `layers`（詳細設計の層の名前）のように、設計する AI だけが読む項目もある。これもスキーマに載せ、書き間違いを形の検査で見つけられるようにする（使い方は [開発の手順と知識](skills-development.md#設計の抜けと責務の混在を見つける)）
- **古い設定の形を読み続けず、前のメジャーバージョンの設定を移すコマンドも持たない。** 理由は [要求定義書のやらないこと](../requirements.md#やらないこと) にある
- **規約の文書は定義から作る。** 手で書いた一覧は、引数を足すたびにずれる
- **排他・再試行・表は自作せずライブラリで書く。** 自作は待ちの秒や上限の扱いが箇所ごとにずれる。排他は記述子のロック（filelock の `lock_descriptor`）に移しても同じ `flock` を取るので、古い版の NDF と同じファイルで締め出し合える
- **置き換えの例外には理由を添える。** 理由の無い例外は、縛りが解けた後も残り続ける
- **複数の項目が持つ廃止した語は、替える語を 1 つに決めない。** 同じ語が文脈で別の意味を持つことがあり、先に出る項目の語だけを示すと、意味の違う語へ書き換えさせてしまう
- **GitHub の保護は設定から作り、手で組ませない。** 人やエージェントが `gh api` で ruleset を組むと、設定と保護が食い違い、承認の数やマージの方式が NDF の前提とずれる。設定を 1 か所の元にし、ずれは打ち直すだけで直るようにする
- **CLI の下限（`contracts/domains/cli-floors.json`）は、NDF のコードと Skill の手順の両方が使う引数から決める。** Skill の手順も gh などを直接打つので、コードの引数だけで下限を決めると、起動の前の確かめは通るのに、Skill の途中で古い CLI が引数を断って止まる。たとえば gh の下限 2.50.0 は、Skill が CI の結果を読む `gh pr checks --json`（`--json` は 2.50.0 から）によって決まる。Skill が頼る引数も `--help` の照らし合わせの見本に置き、最新の CLI がその引数を外したら毎日の照らし合わせで気づけるようにする。`src/ndf` の起動が使う引数がすべて見本にあることは、`scripts/tests/test_plugin_deps.py` が確かめる。比べ方は [AI の起動](ai-launch.md) にある
- **既存の規則で見られる兆候は ruff で数え、無いものだけを自作する（`smells.py` の `NDF` で始まる規則）。** 握りつぶし・分岐・引数の数は ruff の `S110`・`S112`・`BLE001`・`E722`・`PLR1702`・`PLR0912`・`PLR0913` で数える。ruff は同じものを速く数え、版は lock が固定する。`SIM105` と `FURB110` は採らない。握りつぶしを `contextlib.suppress` へ移して `S110` から見えなくするためである。preview の規則は版で数え方が変わりうるので、版を上げる Pull Request で検査が落ちたらその PR で直す
- **事実の表は 1 事実 1 ファイルにし、実行時の読み手を `ndf.contracts.facts` の 1 つにする。** 読み手は読むときに JSON Schema の draft 2020-12 で形を確かめ、合わなければ `FactsError` で止まる。部分集合は列の条件で引き、定数へ写さない。表ごとの読み手を作ると、読み方が表の数だけ増える。hook の経路だけは `jsonschema` を読まず、自分の表を標準ライブラリの `json` で読む
- **プラグインの中では自分の名前を文字列リテラルで持たない（I1）。** ディレクトリは `CLAUDE_PLUGIN_ROOT` か `__file__` から、プラグイン名と Skill の前置きは `plugin.json` の `name` から求める。名前を変えるときに書き換えるのを `plugin.json` と生成物だけにするためである。I1 はプラグイン名とディレクトリ名の両方を照らすので、検査のテストは、どちらも `ndf` と違う名前の合成のプラグインで確かめる。固定の語は `identity.FIXED_WORDS` の定義の行だけが通る
- **作り直しの子の表（`children.json`）の先に要る子は、「import する部品の持ち主」から引き、表に無い import の向きを規則 `child-deps` で落とす（IG1・IG2）。** 子が依存を迷わないためで、推移の閉包に無い向きだけを落とす。直の依存だけを許すと、当たり前の向きまで表に並べることになる。閉じた子への作業は、記号の後ろに印を付けた追補の子にする。閉じた子を開き直すと、閉じた PR と済みの記録が混ざり、何が残りかが読めなくなる
- **リポジトリの設定を、ユーザー・所有PC の設定より優先する。** 並びは git と VS Code の設定に合わせた。git は system → global → local → worktree → コマンドの引数、VS Code は利用者 → 作業場所の順に勝つので、覚えることが少ない。個人を優先すると、チームで決めた値が人ごとに変わり、同じ工程が同じ結果にならない
- **スコープの 3 の名前は「所有PC」にする。** 「マシン」は、NDF の文書では `ndf supervisor` が動く環境（多くはコンテナ）を指している。同じ語を使うと、PC かコンテナかが読み取れない
- **スコープの 5 は用語集の「個人設定」をそのまま使う。** 今の `.ndf/worktree.local.json` と同じもので、呼び名を増やさない
- **コンテナのスコープを廃止する。** コンテナはセッションに紐づいて短命で、作り直すと値が黙って消える。ボリュームに残すと、どのコンテナの値かを見分ける名前が必要になる。残したい値は所有PC に書けば次のコンテナへ渡る
- **コマンドを書くキーは、`ndf settings` からどのスコープにも書けない。** 人がファイルを直し、Pull Request で入れる。マシンの側の許可を付けて書けるようにすると、許可の仕組みと画面が増え、許した後は任意のコマンドが動く
- **`.ndf/` のファイルの分け方は変えない。** 作業の状態と記録は、既に `.ndf/var/`・`.ndf/run/` など追跡しない場所に分かれている。設定のファイルを 1 つにまとめても読みやすくならず、開発中の全部のリポジトリに移す作業が出る
- **設定にする値は、次の 3 つに全部当たるものだけにする。** 環境（マシンの速さ・容量・動かす数）か好み（モデル・費用の掛け方）で正しい値が変わる。実際に変えたくなったことがある（既定の値を変えた履歴・環境変数や引数の上書き・Issue の依頼のどれかで示せる）。変えても、承認・検査・排他・認証の守りが外れない。1 つでも欠ければ固定のままにし、後から当たったら、その値だけをキーにする。選ぶ手間と試す組み合わせは、設定の数だけ増えるためである。今の一覧は `ndf settings schema` が返す
- **上限の設定（`contracts/limits/`）を全部は開けない。** 排他の待ちと hook の予算は組で動き、1 つだけ替えると止まりの判定がずれる。外のサービスの決まりを写した値は、相手が正しい値を決める
- **`relay.max_named` は環境変数で上書きさせない。** 環境変数で読むと、動いているプロセスが引き継いだ古い値が、後から書いた設定に勝つ
- **設定の読み込みのライブラリ（dynaconf・pydantic-settings・OmegaConf など）は使わない。** 層を重ねて読む所は足りるが、キーごとの置けるスコープ・緩められない重ね方・使わなかった値の理由・安全な書き込みは自分で書くことになる。hook では標準ライブラリしか読めないので、読み手も 2 つに分かれる。形の確かめ（`jsonschema`）と排他（filelock）は、今あるライブラリを使う。
- **キーの定義を、設定のスキーマと別の表に置かない。** 型・既定・説明が 2 か所になり、片方だけが直る
- **所有PC の設定を、コンテナへ環境変数で渡さない。** 動いているコンテナへ後から渡せない。子のプロセスへ引き継がれた古い値も残る
- **所有PC の設定を bind mount で見せない。** 使わないことが nd-factory の決定である。コンテナから正本を書き換えられる道にもなる
- **スコープのファイルを SQLite に置かない。** 書き込みの競合は減るが、人がエディタで直せず、リポジトリの設定と形が分かれる
- **PC の都合で決めた値を効かせるために、スコープの並びは変えず、キーの重ね方で決める。** キーやカテゴリごとに並びを変えると、どれが効くかを知るために覚える並びが増える。マシンの能力で決まるキーをすべてリポジトリに置けなくすることもしない。長い会話が必要なリポジトリや重いテストのあるリポジトリが、文脈の上限や工程の時間の上限を決められなくなるためである
