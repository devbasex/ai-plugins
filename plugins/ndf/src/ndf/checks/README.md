# 検査（`ndf check`）

`plugins/ndf/` だけを見る検査である。CI（`.github/workflows/script-structure.yml` の `script-structure-check`）が Pull Request ごとに打つ。

```bash
plugins/ndf/bin/ndf check
```

- 見るファイルを 1 回集め、`.py` の構文木を 1 ファイルにつき 1 回だけ作る。すべての規則が同じ木を読む
- 兆候は初日から 0 件で、基準のファイルもラチェットも持たない。見つけた兆候はすべて違反になる。ラチェットは規則 `copy-dup` だけが持つ（下の「コピーで生まれた重複の規則」）
- 規則のしきい値と名前の一覧は `rules.json` にあり、規則の関数は値を写さずにそこから読む
- 結果 JSON を標準出力の最後の 1 行に出す。形は結果のコントラクト（`ndf.contracts.result`）で、出す前に確かめる。違反は 1 件につき 1 行を標準エラーへ出す
- 止まったときの停止理由（`cause`）と終了コード:

| 場合 | `status` | `cause.kind` | 終了コード |
| --- | --- | --- | ---: |
| 違反が無い | `ok` | 無し | 0 |
| 違反がある | `stopped` | `check_failed` | 1 |
| 構文の誤りで読めない `.py` がある | `stopped` | `invalid` | 2 |
| 規則のデータ・子の表・ラチェットの基準・用語集・git・PR のイベントの JSON が読めない。コントラクトのファイルがプラグインの外を指す・コントラクトの下にディレクトリのリンクがある | `stopped` | `config_broken` | 2 |
| `--write-spec` がラチェットの基準を書けない | `stopped` | `unknown` | 1 |

`cause.detail` は `summary` と同じ文である。違反の一覧は `items`、規則ごとの件数は `metrics.findings` にある。途中の規則が止まった（`config_broken`）ときも、その前に当てた規則の違反は `items` に残る。

## 見る範囲

| 範囲 | 当てる規則 |
| --- | --- |
| `src/` の下の `.py` | 兆候・構造・輪・事実の重複・コピーで生まれた重複・内部データの名前・子の表・保存先・I1・I3・禁止語・環境変数の読み（spec-io） |
| `tests/` の下の `.py` | 行数の上限・I3・禁止語 |
| `bin/`・`hooks/` のスクリプト | 行数の上限・I1・禁止語 |
| そのほかの文字のファイル（`.md`・`.json` など。`uv.lock` を除く） | 禁止語。`skills/`・`agents/` の `.md` は書かれた呼び出し（spec-skill） |
| コントラクトの表・スキーマ・生成物・`bin/` | 規約の規則（spec-docs・spec-decl・spec-io・spec-skill・spec-public）・内部データの名前（種類のスキーマ） |
| 設計レビューの項目の表（リポジトリの根からのパスは `rules.json` の `spec.review_items_source`）と 11.x の対応表 | review-items |
| 分ける表の一覧（`contracts/domains/split-tables.json`）が挙げる表のディレクトリ `contracts/<表>/` と項目のスキーマ `contracts/schemas/<表>.schema.json`、分ける前の 1 ファイル `contracts/<表>.json` | `contracts-split`（表が 1 項目 1 ファイルのままで、分ける前の 1 ファイルが残っていないか。一覧を持たないプラグインでは何も見ない） |
| リポジトリの設定（`.ndf/project.json` の `toolchain`）が挙げるワークフロー・`pyproject.toml`・ランチャー（プラグインの外も見る） | `toolchain`（Python と uv の指定が配る構成の設定 `contracts/data/toolchain.json` と合うか。設定に `toolchain` が無ければ何も見ない） |
| テストのファイル・製品のコード・リポジトリの設定（`.ndf/project.json` の `toolchain`）が挙げるワークフローと `pyproject.toml`（プラグインの外も見る） | `budget`（テストの関数・CI のジョブ・使われない依存・置き換えの規則 `contracts/replaceable/` に当たる箇所を数え、設定の `budget` の上限と比べる。件数は違反の有無にかかわらず `metrics.budget` に出す。上限のキーが無い項目は比べない）。`--only budget-ci-jobs` は、プラグインのファイルを読まずに CI のジョブの上限だけを比べる |

## 兆候の規則

兆候とは、AI が書きがちで、読みにくさや障害の隠れにつながる作りである。次の表の 1 行に当たる箇所を 1 件と数える。

| 規則 | 兆候と数えるもの | 数える行 | 抑制コメント |
| --- | --- | --- | --- |
| `NDF201` | ループ（`for`・`while`・内包表記）の本体の中の外部呼び出し。外部呼び出しは、名前が `calls` にある関数か、根の名前が `modules` にある属性の呼び出し | 呼び出しを直に含む最も内側のループの行。1 つのループで 1 件 | 境界の種類か `上限` |
| `NDF301` | `elif` が 4 本以上続く連鎖 | 連鎖の先頭の `if` | 受けない |
| `PLR0912` | 分岐が 9 を超える関数（ruff の数え方） | `def` の行 | 受けない |
| `PLR1702` | ブロックの入れ子が 3 を超える関数（ruff の数え方） | 入れ子の外側のブロックの行 | 受けない |
| `S110` | 本体が `pass` だけの `except`（型を指定した `except` も数える） | `except` の行 | 境界の種類 |
| `S112` | 本体が `continue` だけの `except`（同上） | `except` の行 | 境界の種類 |
| `BLE001` | `Exception`・`BaseException` を受け、本体で送出し直さない | `except` の行 | 境界の種類 |
| `E722` | 素の `except`（型を書かない `except:`） | `except` の行 | 境界の種類 |
| `NDF401` | 本体が定数の `return` を含み、`pass`・`continue`・定数の `return` だけでできた `except` | `except` の行 | 境界の種類 |
| `NDF402` | `contextlib.suppress(...)` の呼び出し | 呼び出しの行 | 境界の種類 |
| `NDF501` | 右端が空の値（`{}`・`[]`・`()`・`""`・`0`・`None`）の `or` と、同じ値を真偽で見て空の値へ落とす条件式（`x if x else {}`） | 式の行 | 境界の種類 |
| `NDF502` | 位置引数がちょうど 2 つの `.get(k, 既定)`。受け手が `boundary_receivers`（`os.environ`）のものは環境変数という境界そのものなので数えない | 呼び出しの行 | 境界の種類 |
| `NDF701` | `def` の行から最後の行までが 60 行を超える関数 | `def` の行 | 受けない |
| `PLR0913` | 引数が 6 を超える関数（ruff の数え方。メソッドの `self`・`cls` は数えない） | `def` の行 | 受けない |

入れ子の関数・クラス・`lambda` は、外の関数の長さ以外では外の関数に数えず、それぞれ 1 つの関数として数える。

**`S110`・`S112`・`BLE001`・`E722`・`PLR0912`・`PLR1702`・`PLR0913` は ruff が数える**（docs/specifications/ndf-rebuild-data-and-smells.md の決定 36。既存の規則で見られるものは自作しない）。`rules.json` で `by` が `ruff` の規則で、しきい値は `ruff.config` にある。見るファイルすべてへ ruff を 1 回だけ起動する（`lint.py`）。ruff には `# noqa` を読ませず（`--ignore-noqa`）、下の抑制コメントは NDF の規則として `suppressions` が当てる。ruff が `except` の兆候を型の式の行へ置いても（複数行の `except (` など）、`lint` が構文木の `except` の行へ揃えてから抑制コメントを当てる。

### 抑制コメント

兆候が境界（外から来る失敗や値を受ける所）にあって直せないときは、行末に抑制コメントを付けて外す。

```python
data = os.environ.get("X", "")  # noqa: NDF502 利用者の入力: 未設定は空として扱う
```

- 形は `# noqa: <規則>[,<規則>] <境界の種類>: <理由>`。境界の種類は `外部コマンド`・`ネットワーク`・`利用者の入力`・`ファイル`
- `NDF201` だけは `# noqa: NDF201 上限: <件数と根拠>` も使える
- 「受けない」の規則には抑制コメントが効かない。直す
- `except` の規則は、受ける型がすべて内部の型（`TypeError`・`KeyError` など）なら抑制コメントが効かない。握りつぶさずに送出する
- 兆候の無い行の抑制コメントは `suppression-unused` の違反になる

## 構造の規則

| 規則 | 違反と数えるもの |
| --- | --- |
| `lines` | 1,000 行を超えるコードのファイル（`.py` と `bin/`・`hooks/` のスクリプト）。ファイルは責務で分け、この上限は分け忘れを拾う安全網として使う。上限に合わせて切らない |
| `layer` | 下の層が上の層を読む import。層は下から `ndf.contracts`・`ndf.adapters`・`ndf.core`・`ndf.progress`・`ndf.domains` |
| `durable-boundary` | `ndf.core.durable` の外で `dbos` を読む import |
| `decide-pure` | 名前が `_decide.py` で終わる判断のモジュールが、副作用のある部品（`os`・`subprocess`・`time`・`ndf.adapters` など）を読む import と、ファイルを触る呼び出し（`open`・`read_text`・`exists` など） |
| `cycle` | import の輪。`src/` の下のモジュールを点、import を辺とする有向グラフの、2 つ以上のモジュールからなる強連結成分を 1 つの輪と数える。関数の中の import（遅延の import）も辺に入れる。輪ごとに 1 件で、辞書順の先頭のファイルに付ける |

## 事実の重複の規則

| 規則 | 違反と数えるもの |
| --- | --- |
| `const-fact` | 2 つ以上のファイルの最上位の大文字の定数が同じ事実を持つ組。種類は `same-str`（4 字以上の同じ文字列）・`same-set`（同じ文字列の集まり）・`same-num`（同じ名前で同じ数）・`subset`（集まりが別のファイルの集まりに含まれる）・`member`（文字列が別のファイルの集まりの要素）・`table-set`（事実の表の `id` を 2 つ以上含む集まり）・`table-str`（事実の表の `id` に等しい 4 字以上の文字列）。`shared_names` が真の表（`id` が他の名前空間と共有する名前）は `table-set`・`table-str` の検証をしない。辞書の定数は、キーの集まりのほかに値の集まりも `<名前>.values` として読む。ほかに、手書きのスキーマの `enum` と同じ集まり（`enum-set`）とその一部（`enum-subset`）、名前が上限・回数・待ちを表し上限の設定と同じ数を持つ定数（`limit-num`。名前の語と値のキーの対応は `rules.json` の `facts.limit_kinds`、定数のまま置く値と理由は `facts.limit_constants`）、当たらなくなった `facts.limit_constants` の行（`stale`）を、1 つのファイルの定数だけでも数える |
| `fact-table` | 事実の表（`contracts/facts/*.json` と `contracts/domains/*.json`。`*.schema.json` を除く）が、`contracts/facts/fact.schema.json`（表の共通の形）に合わない・読めない・行の並び `rows` が無い・行に文字列の `id` が無い・`id` が重なる・表の名前が 2 つの保存先で重なる |
| `env-key` | 環境変数の表（`contracts/domains/env.json`）の `key` を 2 つ以上の行が持つ。`key` を持つ行の `key` か `id` が空でない文字列でない。コードの `identity.env_name` の呼び出しの引数が 1 つの文字列リテラルでないか、そのキーを持つ行が無い。呼び出しがあるのに表が無い・JSON として読めない・`rows` が配列でない（呼び出しの行を指す） |

重複は片方をもう片方から読む形へ直す（定数を import する・事実の表から読む・スキーマの `enum` を `ndf.contracts.schema_enum` で読む・上限の設定から引く）。

## コピーで生まれた重複の規則

| 規則 | 違反と数えるもの |
| --- | --- |
| `banned-word-migrating` | 用語集の設定の `check.banned.migrating` に書いた廃止した語（移行中の語）の出現（1 回につき 1 件）。除き方は `banned-word` と同じ（下の「禁止語の規則」） |
| `copy-dup` | 2 つ以上のファイルの最上位に同じ名前の関数がある組（名前ごとに 1 件。`_` で始まる名前も数える）と、4 つ以上のファイルに出る 8〜80 字の文字列（文字列ごとに 1 件。docstring を除き、f 文字列の文字の部分を含む）。どちらも辞書順の先頭のファイルの行に付ける。ファイルの数・文字列の長さ・同名を認める関数の名前は `rules.json` の `copy_dup` にある |
| `copy-dup-body` | 本体が同じで名前の違う最上位の関数（名前を変えて残したコピー）。関数の名前・docstring・型注釈・デコレータを除き、引数と局所の名前の違いを同じとみなして比べ、2 つ以上のファイルにある組の、先頭（ファイルと行の順）以外の関数ごとに 1 件。本体のノードの数が `rules.json` の `copy_dup.min_body_nodes` に満たない関数は比べない |

### 直し方

`copy-dup` の関数の指摘（`同じ名前の関数 …` で始まる指摘）と、`copy-dup-body` の指摘は、次の手順で直す。

1. 組になった関数の本体を比べる。`copy-dup-body` の指摘の組は、本体が同じ組である
2. 本体が同じなら、呼び出しの約束（引数・戻り値・例外）と副作用を比べたうえで、共有できる処理を共通の関数にまとめ、コピーを消す。名前を変えて通さない。名前を変えると `copy-dup` の件数は減るが、本体が同じなので `copy-dup-body` の件数が増える
3. 本体が違うときだけ、名前を変えて分ける。ただし、外から呼ばれている名前（ほかのモジュールが import している・公開の API である・設定や文書が名前で参照する）は変えない
4. 共通にするために、共通の関数を持つ子を `children.json` の `needs` へ足すのは、実装の Pull Request の中でよい（条件は「子の表の規則」）
5. 呼び出しの約束か副作用の違いを保てず共通にしないときは、関数を残し、`rules.json` の `copy_dup.kept` に関数の組と理由を載せる。項目は `{"functions": [{"path": "<src/ndf/ からのパス>", "name": "<名前>"}, ...], "reason": "<理由>"}` で、`body` を省くと `same`（本体が同じ）になる。この項目に載せた組は、`copy-dup` と `copy-dup-body` のどちらの件数にも数えない
6. 共通にした後も、外から呼ばれる名前を残すために同名の関数（共通の関数を呼ぶラッパーなど）を残すときは、同じ `kept` に載せる。正規化した本体が違えば `body` を `differs` に、一致すれば `same` にする。`differs` の項目は同じ名前の関数だけを並べ、`copy-dup` の件数からだけ外し、`copy-dup-body` には当てない。載せた関数どうしの本体が同じになると（`differs` の項目）、または違うようになると（`same` の項目）、検査が止まる（`config_broken`）
7. `kept` に載せた関数を後から別の場所へコピーした重複は、今までどおり数える

この手順は関数の指摘だけに当てる。`copy-dup` の文字列の指摘（`同じ文字列 …` で始まる指摘）は、今までどおり文字列を 1 か所の定数へまとめて直す。

### ラチェット

`copy-dup`・`copy-dup-body` と `banned-word-migrating` は初日から 0 件にできないので、件数をラチェットの基準（`ratchet.json` の `rules.<規則>.max`）と比べる。件数が基準と同じなら違反に数えない。件数が 0 で `ratchet.json` に行が無い規則は比べない（移行中の語を持たないリポジトリに行を求めない）。件数が 1 件以上で行が無ければ検査を止める（`config_broken`）。

| 場合 | 結果 |
| --- | --- |
| 件数が基準と同じ | 通る |
| 件数が基準より多い（重複や移行中の語を増やした） | 落ちる。理由と件数を `ratchet.json` の行に出す。あわせて、変更したファイルにある指摘を出す（下の箇条書き）。出た指摘から自分が足した箇所を探して直す。移行中の語なら、用語集が示す語に書き換える |
| 件数が基準より少ない（重複や移行中の語を減らして基準を据え置いた） | 落ちる。`ndf check --write-spec` が基準を今の件数へ下げるので、`ratchet.json` を同じ Pull Request に含める |
| 基準が、変更の前の基準より大きい（`--ratchet-base <commit>` を渡したとき） | 落ちる。基準を上げる経路は無い |

- 件数が基準より多いときに出す指摘は、`--ratchet-base` の commit（渡さなければ `HEAD`）から変えたファイルと、Git に追加していないファイルにあるものである。CI では Pull Request で変えたファイルになる。手元でコミットした後に確かめるときは `--ratchet-base origin/main` のようにマージ先を渡す。指摘の全件は `--only <規則>` を渡したときに出る
- CI は `--ratchet-base HEAD^1`（Pull Request・merge queue・push のどれも、変更の前の先頭）を渡す。その commit に `ratchet.json` が無ければ引き上げを見ない。commit を読めなければ検査を止める（`config_broken`）
- `measured` と `commit` は、基準を書いた日と、その時の `HEAD` である
- 構文の誤りで読めないファイルがあれば、件数が足りないので比べず、基準も下げない
- `--only` がラチェットを当てる規則を選んでいなければ、基準を読まず、比べず、`--write-spec` でも下げない
- ラチェットを当てる規則を足すときは、`run.py` の `RATCHETED` と `ratchet.json` の両方に書く。件数が 1 件以上で基準の行が無い規則は検査を止める（`config_broken`）。`ratchet.json` に `RATCHETED` に無い規則の行があるとテストが落ちる

## 上限の設定の読み手の規則

| 規則 | 違反と数えるもの |
| --- | --- |
| `limit-readers` | 上限の設定（`contracts/limits/`）の方針の読み手の指定（`read_by`）と、`src/` のコードが実際に方針を引くモジュールの食い違い。種類は `unread`（指定した読み手がその方針を引いていない。指摘は方針のファイルの `read_by` の行）・`undeclared`（方針の `read_by` に無いモジュールが引いている。指摘は呼び出しの行）・`unresolved`（方針の名前を解けない読み口。指摘は呼び出しの行） |

方針を足すときは、引くモジュールの名前を `read_by` に書く。どのコードからも引かれない方針は置けない。

方針を引く関数（読み口）の指定は `rules.json` の `limits` が持つ。

| キー | 中身 |
| --- | --- |
| `readers` | 読み口の完全な名前 → 方針の名前の引数の名前（`arg`）と位置（`index`。メソッドは `self` を数えない）。名前を引数で受けて読み口へ渡す関数・メソッド、名前を欄に持つクラス、引数で受けた読み口（`<関数>.<引数>`）も並べ、呼び手を読み手に数える。引数の既定値の方針は、既定値を書いたモジュールが引く。`template` があれば、引数の値を `{}` に入れた名前を引く |
| `tables` | 方針の表を丸ごと返す名前。参照したモジュールは `whole` に要る（引くモジュールは 1 行ずつ読む読み口を使う） |
| `whole` | 表を受け取るだけで方針を引かないモジュールと、その理由 |
| `dynamic` | 名前を実行時に組み立てる読み手。`at` は組み立てる関数の完全な名前、`expr` は読み口の引数の式の綴り（引数が関数の中の名前なら、その名前に入る式。`for` の変数なら並びの式）。式の綴りか、`template` の形が実際のコードと違えば `unresolved` になる。`vocabulary`（コントラクトのファイルと JSON Pointer。`*` は辞書か並びのすべて）の文字列の値を `template` の `{}` に、`*` が当たったキー（左から数える）を `{1}`・`{2}` … に入れた名前を引く。組み立てた名前のうち上限の設定に無いものは数えない |

名前は、文字列・モジュールの最上位の定数（import の先は 1 階層）・関数の中の代入・並びと辞書の定数・条件式から解く。条件式は枝ごとに見て、引数をそのまま渡す枝だけを呼び手からの受け渡しと扱う。import は関数の囲みごとに解く。

メソッドの読み口は、受け手のクラスを、引数と `self` の欄の注釈・クラスの呼び出し・関数の戻り値の注釈から解けた呼び出しだけを数える。

## 内部データの名前の規則

| 規則 | 違反と数えるもの |
| --- | --- |
| `internal-names` | 内部データの種類のスキーマ（`contracts/schemas/internal/<種類>.schema.json`）の欄か、その種類を書く関数の中の辞書のキーが、名前の対応表（`contracts/data/internal-names.json`）でその種類に使えない名前 |

名前の対応表は、意味ごとに、使う 1 つの名前（`key`）・消した別名（`aliases_removed`）・使ってよい種類（`where`）を持つ。確かめるのは、表が持つ名前（使う名前か消した別名）と、時刻の欄（共通の欄の `time` を引くか `format` が `date-time`）で、`where` にその種類があれば違反にしない。意味の違う値が同じ名前を使うときは、表に別の行を足す。

種類を書く関数は、`rules.json` の `internal_names.writers` の関数（値は種類の引数の位置。`null` ならキーワード `kind` だけ）を、種類の文字列で呼ぶ関数である。ほかの所で組んだ行の名前は、核（`ndf.contracts.internal`）が書く前に閉じたスキーマで確かめる。

## 保存先の規則

保存先のパスは `ndf.core.places` だけが求める。規則 `places` は `src/ndf/` の呼び出し・パスの連結・文字列リテラルを構文木で見て、変数の値は追わない。保存先の表（`contracts/domains/locations.json`）を持たないプラグインでは何も見ない。

| 規則 | 違反と数えるもの |
| --- | --- |
| `places` | 保存先の表の行全体か列 `root`・`path` を読む呼び出し。`common_dir()` の呼び出し（`places` の関数は除く）と、git ディレクトリを求める引数の文字列リテラル。`.ndf`・`.worktrees`・`.cross_refactoring`・`.ndf-evidence` で始まるパスを直に書き、保存先の表と `ndf-files.json` のどの行にも当たらないもの。追跡しない行（`tracked` が偽）のパスを、変数や関数の返り値の後ろに文字列で足すもの（追跡する設定を読む形は違反にしない）。表の行どうしの決まり（追跡しない行の `class`、`ignored_by` の親、`class` を持つ行の起点）に合わない行 |

形ごとの例外のモジュールと git ディレクトリを求める引数は `rules.json` の `places` にある。例外の名前のモジュールが無ければ違反にする。

## 子の表の規則

`child-deps` は、作り直しの子の表 `children.json` と、コードの import・子の順番とレーンを照らす（docs/specifications/ndf-rebuild.md の決定 97・IG1・IG2）。表は子ごとに持つサブパッケージ `packages`・先に要る子 `needs`・流す順番 `order`・レーン `lane`・閉じたか `closed` を持ち、共有の表の書き手を `tables` に持つ。

**子の表の SSOT は `children.json` である。** docs/specifications/ndf-rebuild.md の「子の記号」は、読み手のために記号・Issue・中身だけを持ち、先に要る子・順番・レーン・サブパッケージ・書き込み元を写さない。規則 `child-deps` は入れ替え（S2）の後も使う。表は次の順で変える。

1. 設計 PR が、その変更の設計書 `issues/<番号>/design.md` の「子の表の変更」のセクションに、変える行を書く。列は「記号か表・項目・変更の前・変更の後」で、足す子と消す子は全項目を書く。`children.json` はまだ変えない
2. 設計の承認の後、実装の PR が `children.json` をその行のとおりに直し、PR の本文からそのセクションへリンクする。記号・Issue・中身が変わるときだけ、「子の記号」の表も同じ PR で直す
3. レビューが、`children.json` の `children` と `tables` の差分をセクションの行と 1 行ずつ突き合わせる。行に無い差分があれば変更を求める。`review_items` は設計レビューの項目の表から `ndf check --write-spec` が生成するので、セクションと突き合わせず、生成し直した中身との一致を確かめる（規則 `review-items` が違いを落とす）

**例外として、`needs` の追加だけは、設計の承認を取り直さずに実装の Pull Request の中で行ってよい。** 共通の関数を読むために `needs` を 1 つ足すだけの変更で承認を待つと、実装する側が共通にせずにコピーを残す直し方を選ぶためである（#5233）。次の 4 つの条件をすべて満たす変更だけが当たる。

1. 既にある子の `needs` へ、既にある子の記号を足す。消さない・差し替えない
2. 足した後に `ndf check` の `child-deps` が違反を出さず、途中で止まらない。見るのは、読む先が `needs` の閉包にあること（IG1）、順番とレーン（IG2）、`needs` の輪（表のすべての子について見る）である
3. 足したことと理由（どの関数を共通にするためか）を Pull Request の本文に書く
4. レビューが `children.json` の差分を、本文に書いた行と 1 行ずつ突き合わせる。行に無い差分があれば変更を求める

子を足す・消す変更と、`packages`・`tables`・`closed`・`order`・`lane` の変更、`needs` から消す・差し替える変更は、今までどおり上の手順 1〜3（設計書の「子の表の変更」）を経る。

`closed` は子ごとに持ち、Issue の開閉からは決めない。同じ Issue を持つ子（#3604 の X9 と M3b+）も別々に変える。`closed` を真にするのは、その子の中身（「子の記号」の中身の列）を入れ終える実装 PR で、上の手順どおり設計書の「子の表の変更」に `closed` の行を書き、同じ PR で直す。真にした子は偽へ戻さず、閉じた子へ作業を足すときは追補の子（`A+`）を足す。Issue が閉じても、まだ閉じていない子が同じ Issue に残るなら、その子の `closed` は偽のまま残す。

| 違反と数えるもの | 指摘の保存先 |
| --- | --- |
| `src/` のモジュールにオーナーの子が無い（`packages` が最も長く一致する子がオーナー。パッケージの `__init__` を除く） | そのファイルの 1 行目 |
| 子 A のモジュールが、A の `needs` の推移の閉包に無い子のモジュールを読む（IG1）。A の追補 `A+` があれば、`A+` の閉包も A のモジュールが読んでよい | import の行 |
| 閉じていない子が、同じレーン・同じ順番に 3 本以上ある（IG2。上限は `rules.json` の `child_deps.max_per_slot`） | `children.json` の先頭の子の行 |
| 閉じていない子の順番が、閉じていない先に要る子の順番より大きくない（IG2。閉じた子は流し終えたので、その子の順番も、その子を先に要る子の順番も問わない） | `children.json` のその子の行 |
| 同じ表（`tables`）へ書く閉じていない 2 つの子が、どちらも他方の閉包に無い（並行で書く。#3378）。順序を付け、後に流れる子が先の子のマージをマージしてから衝突を解く | `children.json` の後の子の行 |

`children.json` が無い・形が違う・知らない子を指す・`needs` に輪があるときは、検査を止める（`config_broken`）。

## 規約の規則

設定（`.ndf/`）と入出力（サブコマンド・環境変数・受け渡しのファイル・hook・Skill・起動スクリプト）の規約を、コードと SSOT の表から生成し、食い違いを落とす（#3518・#3519）。生成物はコントラクトのページ（`docs/contracts/*.md`）とサブコマンドごとの引数のスキーマ（`contracts/schemas/io/*.args.schema.json`）で、保存先は `rules.json` の `spec.generated` が持つ。コントラクトの保存先（`contracts/`）を持たないプラグインには当てない。

```bash
plugins/ndf/bin/ndf check --write-spec   # 生成物を書き直し、減った件数へラチェットの基準を下げてから検査する
plugins/ndf/bin/ndf check                     # 書かずに検査する（CI と同じ）
```

| 規則 | 違反と数えるもの |
| --- | --- |
| `spec-docs` | コミットされた生成物が、生成し直した中身と違う・無い・読めない。生成物の保存先に生成されないファイルが残る |
| `spec-decl` | 保存先の表（`contracts/domains/ndf-files.json`）の設定の行が、スキーマ（`contracts/schemas/ndf-settings/<id>.schema.json`）かセクションの表（`<id>.sections.json`）を持たない。スキーマの最上位の非推奨でないキーが表の `keys` と食い違う。`main_keys` が `keys` に無い。キーが型か説明を持たない。注釈 `x-ndf-location`・`x-ndf-read-by`・例が無い。検査を打つリポジトリの `.ndf/` の実物がスキーマに通らない（ファイルと JSON Pointer） |
| `spec-io` | サブコマンドが結果のスキーマ（`contracts/schemas/io/<サブコマンド>.result.schema.json`）を持たない。引数の出所が argparse の取り出しと手書きの引数の表（`contracts/domains/manual-args.json`）の両方か、どちらでもない。`src/` のコードが名前の文字列で読む環境変数が環境変数の表に無い。`bin/` のファイルが起動スクリプトの表（`contracts/domains/launchers.json`）に無い |
| `spec-skill` | 実体のある配る Skill が Skill の入出力の表（`contracts/domains/skill-io.json`）に行を持たない。公開する Skill の行が `args`・`env` を持つ。`skills/`・`agents/` の `.md` に書かれた `ndf <サブコマンド>` の呼び出しが、サブコマンド・下位の命令・引数の名前で規約に当たらない（値の型は見ない） |
| `spec-public` | 公開する面の表（`contracts/domains/entrypoints.json`）の行が規約の項目に当たらない（順番が `caller-first` の行と種類 `spec` の行を除く）。規約の保存先 3 つ（`docs/contracts`・`contracts/schemas/ndf-settings`・`contracts/schemas/io`）を指す種類 `spec` の行がちょうど 1 行ずつでないか、ディレクトリが無い |
| `review-items` | 設計レビューの項目の表に、ルートの空の項目がある。11.x へ回した項目が、ルートの指す対応表に無いか、対応表のルートが `spec.correspondence_routes` の形に当たらない（空・仮の `—` を含む）。子の表 `children.json` の `review_items` が、表から生成し直した中身と違う（`text_sha` の原文は表の要旨）。表が無い・列が足りない・数の列が読めない・表か `children.json` がリポジトリの外かシンボリックリンクを通るときは検査を止める（`config_broken`）。見出しは `rules.json` の `spec.review_items_columns`・`spec.correspondence_columns` が持つ。`ndf check --only review-items` はこの規則の入力だけを読む |

サブコマンドの引数は、サブコマンドの `main` を argparse が引数を読む呼び出しで止めて取り出す（`spec_args`）。結果の形は、テストの間に出たすべての結果 JSON を `tests/conftest.py` が結果のコントラクトと結果のスキーマで確かめる。

## 禁止語の規則

`banned-word` は、用語集が廃止した語（各語の `deprecated`）と禁止語（用語集の設定 `.ndf/glossary.json` の `check.banned.words`）を、プラグインの下の文字のファイルの行から拾う。用語集の保存先は用語集の設定の `source` から求める。ASCII の語とカタカナだけの語は、同じ字種の語の内側に当てない。避ける語の例として廃止した語を挙げる文書は、`rules.json` の `words.examples` にファイル（プラグインの根からのパス）・外す語・理由を書き、そのファイルのその語だけを外す。

移行中の廃止した語は、行ごとには落とさず、出現の件数が増えたときに落とす。移行中の語は、既存の用例が多くてすぐには書き換えられない廃止した語で、用語集の設定の `check.banned.migrating` に書く。

- `banned-word` は、移行中の語を行ごとには落とさない。代わりに規則 `banned-word-migrating` が出現を数え、上の「ラチェット」が基準と比べる
- 数える範囲は `banned-word` と同じで、作業場所にある、プラグインの下の文字のファイルである。Git に追加していないファイルも数える
- 手元の `ndf check` と CI（`script-structure-check`）の件数が一致するのは、両方が同じファイルを数えるときである。手元では Pull Request に含めない下書きのファイルも数えるので、基準を `ndf check --write-spec` で下げるときは、Pull Request に含めるファイルだけがある作業場所で実行する。下書きに移行中の語が残ったまま下げると、CI では件数が基準より少なくなって落ちる
- 既存の出現は、基準の件数の中にあるので落ちない。コマンドの入出力や設定で定めた値（Factory の結果の値、設計書の「設計の結果」の表の列名など）を含む行を編集しても、値を残せば件数は変わらない。同じ行に説明の文として移行中の語を足すと件数が増えて落ちる
- 説明の文を書き換えて件数が減ったら、`ndf check --write-spec` で基準を下げ、`ratchet.json` を同じ変更に含める
- 対象は書いた語と同じ語だけである。その語を含む別の廃止した語は、`banned-word` が行ごとに落とし続ける

移行を終えるときは、次の順に進める。

1. 説明の文の出現を、用語集が示す語へ書き換える
2. 定めた値が残るファイルは、`rules.json` の `words.examples` にファイル・語・理由を書いて外す。値は書き換えない
3. 件数が 0 になったら、その語を `migrating` から外し、`banned-word` が行ごとに落とすようにする
4. すべての語を外したら、`ratchet.json` の `banned-word-migrating` の行を消す。`run.py` の `RATCHETED` の規則は残してよい（件数が 0 の規則は行が無くても比べない）。最後に `ndf check` とテスト（`tests/checks/test_ratchet.py`・`tests/checks/test_words.py`）が通ることを確かめる

## 不変条件

| 規則 | 違反と数えるもの |
| --- | --- |
| `I1` | `src/` の `.py` の文字列の定数（docstring を除く）と、`bin/`・`hooks/` のスクリプトのコメントでない行が、自分の名前を持つ箇所（下の「I1 の名前の集合」） |
| `I3` | 自分のパッケージ・標準ライブラリ・`pyproject.toml` が定義した依存の外のモジュールを読む import |

旧いプラグイン（10 系）と並べて作った間の規則 `I2`（子の PR が旧いプラグインを変えない）・`port`（旧いプラグインの直しを移す）と、`I3` の旧いプラグインのパスの文字は、入れ替え（#3304）で旧いプラグインが無くなったため外した。

### I1 の名前の集合

I1 は `plugin.json` の `name` とディレクトリ名から名前を求め、`identity.FINAL_NAME`（`ndf`）と合わせて当てる。入れ替え（#3304）の後はどれも `ndf` だが、名前を変えても同じ箇所を当てる。

| 検証 | 名前 |
| --- | --- |
| 文字列そのもの（完全一致） | `plugin.json` の `name`・`identity.FINAL_NAME`・`identity.FIXED_WORDS` の語 |
| パスの一部（`/<名前>`・`<名前>/`）と前置き（`<名前>:`） | `plugin.json` の `name`・`identity.FINAL_NAME`・ディレクトリ名 |

- Python のパッケージの形（`src/ndf`・`ndf.` で始まるモジュール名）は検証しない。パッケージ名はプラグイン名から切り離した固定の名前である
- 設定の保存先 `.ndf`・エントリポイントの名前 `ndf`（`bin/ndf`）・工程の定義の名前空間 `ndf` は、プラグイン名から求めない固定の語で、`identity.FIXED_WORDS` に置く。コードはこの表から引き、I1 は `identity.py` の `FIXED_WORDS` と `FINAL_NAME` の定義の行だけを通す

### I1 と Skill 本文の前置き

I1 は Skill 本文（`skills/`）とエージェント定義（`agents/`）を見ない。Skill 本文は前置き（`<プラグイン名>:`）を `identity` から求められず、文字で書くほかないためである。コードが前置きを要るときは `identity.load().prefix` から求め、I1 がその文字を落とす。

