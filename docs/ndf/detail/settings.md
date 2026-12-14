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
| 設定を作る・直す | `domains/project/`・`domains/settings/` | `ndf project` がリポジトリを測って設定を書き、`ndf settings migrate` が消した項目を外す |
| 検査 | `src/ndf/checks/` | `ndf check`。兆候、層の向き、値の重複、禁止語、規約の生成物 |
| 見本の照合 | `domains/samples/` | テストの見本が、相手の公開した記述と合うかを確かめる |
| 小さな部品 | `safe_read.py`・`safe_write.py`・`values.py`・`canonical_digest.py`・`json_pointer.py`・`store_relocate.py` | リンクをたどらない読み取り、書き終えてから名前を付ける書き込み、値の形、正規化した JSON のハッシュ、`<git の共通ディレクトリ>/<名前>/` に置いた記録の `.ndf/var/` への移し替え |
| 表の組み立て | `core/mdtable.py` | 製品が書く Markdown の表。tabulate を呼ぶのはここだけで、列の幅をそろえない |
| 方針の知識 | `skills/ndf-policies/` | ブランチの運用の原則。AI が判断に迷ったときに読む |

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

停止理由の種類は表だけが持ち、コードは文字列で引く。終了コードの値は終了コードの表だけが持ち、`0` は成功、`1`〜`6` は止まった区分、`10`〜`29` は人の承認か判断の待ち、`69` は依存の欠け、`75` は一時的な失敗・基盤待ち、`76` はバージョンを探し直して起動し直す合図（`ndf run`・`ndf queue` の `--detach` の繰り返しが読む。[会話と分離して動かす](run.md#会話と分離して動かす)）である。

### 設定を読む

1. 保存先の表（`contracts/domains/ndf-files.json`）が、設定ファイルの名前とスキーマを結ぶ
2. 読む部品はスキーマで確かめ、合わなければ既定値へ倒さずに止まる
3. 消した項目の表（`contracts/data/ndf-settings-renames.json`）にある項目が残れば、場所と `ndf settings migrate` を示して止まる。ブランチ戦略は `.ndf/project.json` の `branch_strategy` だけから読み、ほかのファイルに残ったキーは探さない
4. `ndf settings migrate` は、差分とハッシュを示す実行と、そのハッシュを渡して書く実行に分ける

ブランチ戦略の `branches` は、本番（`production`）・開発（`base`）に加えて、本番の前に確かめる検証ブランチの一覧（`verify`。ブランチと、あればデプロイの workflow）を持てる。使い方は [自動開発](run.md#工程) にある。承認を取る PR（`approval.target`）・承認の取り方（`approval.via`）・マージする主体（`merge.actor`）は、`ndf run`・`ndf queue` が従う（[GitHub の上の承認とマージに従う](approval.md#github-の上の承認とマージに従う)）。テストのコマンドは `.ndf/project.json` の `test` だけが持つ。`.ndf/pace.json` が持つのは、MVV 判定で照らすレッドラインのパス（`boundary_paths`）だけである。

`.ndf/project.json` の `workflow.commit_tools` は、リポジトリの commit の hook（`core.hooksPath`）が使うコマンドの名前を挙げる。hook の中身はリポジトリごとに違い NDF からは読み取れないので、必要なコマンドはリポジトリ側が宣言する。使い方は [自動開発](run.md#異常系) にある。

`.ndf/project.json` の `workflow.regenerate` は、マージで作り直すファイルを、パスのパターン（`paths`）と生成のコマンド（`command`）の組で挙げる。どのファイルが生成物で何で作り直せるかはリポジトリごとに違うので、リポジトリ側が宣言する。無ければ、衝突はすべて AI が解く。コードと同じファイルに生成した値を書くと、ファイルごと作り直せないので、値は別のファイルに分ける。使い方は [自動開発](run.md#生成物の衝突) にある。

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
- あるブランチへのマージを承認に数えるかは、そのブランチに当たる環境の `approval`、無ければ役割で決め、本番だけを真にする。検証環境は確かめるための場所で、そこへのマージを承認に数えると本番の承認を経ずにリリースしたことになるためである。当たる環境が無いブランチと、環境を書かないリポジトリは、これまでの判定のまま動く
- `ndf run` と `ndf queue` が本番の前に承認を待つかは、上の役割からは決めず、明示の設定（`Strategy.production_approval`）と、無ければフェーズで決める。役割は環境の種類を表すだけで、承認を求める意思を表さないためである。同じブランチに複数の環境が当たることがあるので、本番ブランチに当たる環境の `approval` をすべて見る。決め方は [本番へのマージの承認](approval.md#本番へのマージの承認) にある
- 環境の名前が重複しないこと、`deliveries[].environment` が定義した環境を指すことは、JSON Schema で書けないので `validate` が確かめる

### リポジトリを測る

`ndf project measure` は設定を書かず、候補と根拠だけを返す。名前や中身からの推測は外れうるので、採るかは解析の回答で決める。回答の仕方は [解析の手順](../../../plugins/ndf/skills/development-workflow/references/project-analysis.md) にある。

- **環境と配る対象（`release_candidates`）。** 環境はブランチ戦略（無ければリモートのブランチの構成）から推す。配る対象は `.github/workflows` のワークフローと、compose のサービスのうち自分のコードを動かすもの（Web・ワーカー・定期バッチなど）から推す。ワークフローだけでは、1 回のデプロイでまとめて配るワーカーや定期バッチが見えないためである。compose からは配り方が分からないので、その行は配り方（`trigger`）を持たない
- **テストを走らせる compose のファイル（`compose_files`）。** 開発用らしさをファイルごとに点数にし、最も高い 1 組を選ぶ。本番のビルド用のファイルを選ぶと、テストの使う DB がそこに無いためである。テストのコマンドが実際に使うファイルを、ファイル名やサービスの構成からの推測より重く見る。一緒に重ねて使うファイル（`compose.override.yml` など）は 1 組として扱う。同点か負の点数なら選ばずに空で返す。点数と理由は `compose` に出し、回答する側が選び方を確かめられるようにする
- **サービスの種類（`kind`）。** イメージを名前より先に見る。`queue` という名前の Valkey は、ワーカーでなくキャッシュだからである

### フェーズ

`.ndf/project.json` の `phase` は `initial`（初期開発）・`early`（立ち上げ）・`production`（運用中）のどれかで、`branch_strategy.project_phase`（読み込み済みの中身を受け取る）が読む。無いか知らない値なら未設定とし、`ndf run` と `ndf queue` は運用中と同じに扱う。本番へのマージの承認では、フェーズより明示の設定を先に見る（[本番へのマージの承認](approval.md#本番へのマージの承認)）。どちらも中身を宛て先のブランチから読んで渡す（[宛て先のブランチの設定](run.md#宛て先のブランチの設定)）。フェーズごとの態度は [開発指針](../../development-guideline.md) にある。人へ聞く操作を、検証用の環境の外に残る戻せない操作だけに絞る原則は、`contracts/data/ndf-common-principles.md` にある。

### 検査

`ndf check` は `plugins/ndf/` を見る。規則のしきい値は `checks/rules.json` にある。0 件にできない規則（コピーで生まれた重複）だけはラチェットで基準と比べ、増えたら落とす。`docs/` は見ない。

コピーで生まれた重複は、同じ名前の関数（`copy-dup`）に加えて、名前を変えて残したコピーも本体で数える（`copy-dup-body`）。関数の名前・docstring・型注釈を除き、引数と局所の名前の違いを同じとみなして比べる。名前を変えるだけで `copy-dup` の指摘を通せないようにするためである。指摘の直し方（共通の関数にまとめてコピーを消し、名前を変えて通さない）は `checks/README.md` の 1 か所にあり、修正担当と worker はそれを読む。同じ名前の関数と同じ文字列の数え方は、`ndf run` の [負債の測定](run-refactoring.md#負債を測る) も使う。ラチェットの基準はこのリポジトリのものなので、測定では当てない。

量の上限（`.ndf/project.json` の `budget`）は、使っていない依存と、ライブラリで置き換えられる自作の箇所をどちらも 0 に保つ。置き換えの規則は `contracts/replaceable/` にあり、排他は filelock、表は tabulate、再試行は tenacity へ寄せる。置き換えられないファイルは、規則の `exempt` にパスと理由の組で書く。

禁止語の規則は、用語集の設定の禁止語と、用語集の項目が持つ廃止した語（単独でマッチする廃止した語を含む）を当てる。廃止した語の指摘には替える語を添える。同じ廃止した語を複数の項目が持つときは、その項目の語を全部挙げる。

このリポジトリでは、`ndf check` と、CI の軽い検査（用語集の文書と元データの一致、プラグインの参照、文書の行数など）を、`.ndf/project.json` の `test.suites` に静的解析（`kind: lint`）として載せる。`ndf run` の検査と手元の確かめが、CI と同じ規則で push の前に変更を落とすためである（流し方は [自動開発](run.md#工程)）。CI のワークフローへ検査を足したときの載せ忘れは、`scripts/tests/test_light_checks_declared.py` が両方のコマンドを照らして落とす。PR の差分の範囲・宛て先・GitHub の読み取りが必要な検査は、push の前に流せないので CI だけに置く。`ndf check` のエントリポイントは自分の隣の `src` を起動するので、worktree で打てば導入済みの版でなくその worktree のコードを検査する（[導入と起動](install.md#決めたことと理由)）。

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| 設定が無い・スキーマに合わない | 既定値へ倒さず `stopped` で止まり、ファイルと位置を示す |
| 消した項目が残る | 止まり、外すコマンドを示す。消した項目を読み飛ばさない |
| 表の値がスキーマに合わない | 読み手が初めて読む時点で止まる |
| 定義を変えたのに版を上げていない | `ndf contracts check` が落とす。指紋の行を足すまで通らない |
| 保存先を求められない | 推測のパスを返さず止まる |
| 生成物が定義と違う | `ndf check` が落とす。`ndf check --write-spec` で作り直す |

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
