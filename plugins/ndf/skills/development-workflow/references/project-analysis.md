# プロジェクトの設定を解析する

**NDF は、使い始めたリポジトリを解析し、そのプロジェクトの形を `.ndf/project.json` に書き出す。**
各 Skill とスクリプトは、NDF のリポジトリの形（pytest を uv で・本番チャネルと別のベースブランチ宛て・版数を持つプラグインのデプロイ）を既定にせず、
この設定を読む。設定に無い項目は、リポジトリから決まる値（origin の HEAD など）か「不明」として扱う。

## 例: carmo-system-console を解析する

1. `ndf project check` が 3 で終わる（`.ndf/project.json` が無い）
2. AI が `ndf project measure --out "$TMP/measure.json"` を打つ。必須のチェックを「測った値」として、
   テストの走らせ方（候補に compose の `mysql` などのサービス名が載る）と棚卸しで調べる素材（`materials`）を「質問」として、
   候補と根拠を付けて返す
3. AI が質問に回答する。`AGENTS.md` の `docker compose exec app ./vendor/bin/phpunit` の行を根拠にテストを
   「PHPUnit・`app` のコンテナ越し」と決め、回答のファイルを書く
4. `ndf project write` が `.ndf/project.json` を作る。書いた差分と、項目ごとの出所（測った / 判断した / 不明 / 手の値を保った）が出る
5. 利用者へ、書き出したファイルと、不明のまま残った項目を報告する
6. ブランチ戦略の設定（セクション `branch_strategy`）は `ndf project branch-strategy measure` で測り、質問に回答して書く（下の「ブランチ戦略の設定」）
   書いた後に `ndf project protect` を打ち、NDF が前提にする GitHub の保護（ruleset）を作る（下の「GitHub の保護を作る」）
7. measure の結果の `release_candidates` は環境（`deploy_environments`）と配る対象（`release.deliveries`。種類 `type` は web・worker・daemon・batch・migration・iac）の候補である。
   配る対象はワークフローのほかに compose のサービスからも拾う。compose から拾った行は配り方（`trigger`）を持たないので、回答で決める。
   クラウド検証環境（role `verify`）へのマージは承認に数えない。採る候補はブランチ戦略の設定へ書く

## 解析を始めるとき

NDF を使い始めるときと、構成を変えた後に `ndf project check` を打つ。終了コードで次を決める。

| 終了コード | 次に行うこと |
| --- | --- |
| 0 | 設定は新しい。何もしない |
| 3 | 下の 3 手（measure → 回答 → write）を通し、書いたファイル・変わった入力・不明のまま残った項目を報告する |
| 2 | **先へ進まない。** `check` の出力を示して利用者に直してもらう |
| 1 | 判定できない。理由を報告し、今の設定のまま進める |

**取り出したばかりのリポジトリでも打てる。** 解析の記録（下の「`.ndf/` の追跡」）は Git に載らないので、無ければ、設定の今の値が
コミットされた時点からの入力の変化と、設定が名指しするものが今あるかで決める。

| 解析の記録が無いとき | 終了コード |
| --- | --- |
| 入力が変わっていないか、変わっても設定に響かない（依存のバージョンだけの更新など） | 0 |
| 設定に合わない所がある。理由に `合わない項目:` と項目の名前が出る（CI のジョブ・テストの場所・compose のファイル・ブランチが無い、テストの実行器が増減した、設定に書いた素材のライブラリが依存から消えたなど） | 3 |
| 決められない。理由が出る（履歴の浅い clone・設定がコミットされていない・解析が書いた設定ではない・入力は変わったが合わない所を示せない） | 1 |

この判定は、解析器のバージョンと GitHub の必須のチェックの変化を見ない（設定にも Git の履歴にも残らないため）。
履歴の浅い clone は `git fetch --unshallow` の後にもう一度実行すると決められる。

承認は求めない。書き出した設定は、コミットしない限りチームに届かないためである。
ただし、書き出しが取り除く 5 項目と旧いキー（`test_duration` など。下の「`.ndf/` の追跡」）に手で加えてコミットしていない編集は、
書き出すと取り消せない。設定を git で追跡していなければ、取り除いた値はどれも戻せない。

## 3 手

```bash
TMP="$(mktemp -d)"
ndf project measure --out "$TMP/measure.json"; echo "exit=$?"
# 測定の結果の status: question の項目に回答、"$TMP/answers.json" を書く（下の「回答方」）
ndf project write --measure "$TMP/measure.json" --answers "$TMP/answers.json"; echo "exit=$?"
```

| 手 | 終了コード | 次に行うこと |
| --- | --- | --- |
| measure | 0 | 回答を書く。項目が不明でも 0 で終わる（`gh` が使えない・時間切れの項目は `status: unknown`） |
| measure | 1 | 理由を報告し、今の設定のまま進める |
| write | 0 | 出力の差分・出所・食い違い・案内を、利用者への報告に載せる |
| write | 1 | 書けない理由を報告し、今の設定のまま進める |
| write | 2 | 既存の設定が壊れている。作り直さずに止まり、出力の箇所を利用者に直してもらう |

`measure` の締め切りは 120 秒（`--budget`）で、`gh` の 1 回の呼び出しは残りと 30 秒の小さい方で打ち切る。
`measure` が書くのは `--out` だけで、リポジトリの中へは置けない。`gh` へは読む要求（`gh api --method GET`）だけを渡す。

**解析が測って書く項目は、`test`・`ci`・`materials` の 3 つである。** 読む仕組みの無い値は測らない。
CI について測るのは、既定ブランチの必須のチェック（`ci.required_checks`）だけで、`gh` で呼ぶ API は
必須のチェック（`rules/branches`）の 1 つだけである。
棚卸しで調べる素材（`materials`）は質問（`status: question`）になる。
テストの走らせ方（`test`）は、手がかりがあれば質問（`status: question`）になり、無ければ回答の要らない値になる。
質問のときは、suite を次の順で決めて回答する。
指示書・README にテストの走らせ方が書かれていれば、その記述に従う。
書かれていなければ、測定が候補に挙げたテストの実行器とコマンド（`candidates` の `runners`・`commands`）から決め、使った設定ファイルやコマンドの行を `evidence` に挙げる。
コンテナ越しなら、`container.compose_files` は候補の `compose_files`（開発用と推したファイル）から選ぶ。根拠は `compose` の各行の点数（`score`）と理由（`reasons`）にある。
候補の `compose_files` が空なら、測定は開発用と本番のビルド用を見分けられていない。`compose` の行と指示書を読んで決め、決められなければ利用者に問う。
`needs` には、選んだファイルの `services` にあるサービスだけを書く。`services` の `kind` は DB・キャッシュの実体（Valkey など）・検索エンジン・メール・オブジェクトストレージと、キューワーカーなどの種類を示す。
どちらからも走らせ方を確かめられなければ、`{"unknown": "<理由>"}` と回答する。`ci_jobs` は、どの場合もワークフローのファイルで確かめる。
テストの実行器・テストを走らせるコマンド・指示書や README のテストの記述がどれも無いリポジトリでは、`test` は測った値（`status: measured`）の空の suite の一覧になるので、回答しない。

## 回答方

**回答するのは、測定の結果で `status: question` の項目だけである。** 測った値（`status: measured`）は回答で変えられない。
ほかのキーを書くと `write` は無視し、`無視した回答` の行を出す。

- 値は候補（`candidates`）から選ぶ。候補に無い値を書くときは、根拠（`evidence`）の行を 1 つ以上挙げる
- 根拠が無い・決められない項目は `{"unknown": "<理由>"}` と書く。NDF のリポジトリの値（`uv run ... pytest` など）や特定のブランチ名で埋めない
- 秘密の値（`.env` の中身・トークン・接続文字列）を書かない。書いても `write` が捨てて `{"unknown": "秘密の形"}` にする
- `reason` は出力にだけ載り、設定には書かれない

| 項目 | 回答の `value` の形 | 決め方 |
| --- | --- | --- |
| `test`（P2） | `{"strategy"?, "ci"?: {"check"?, "junit_artifacts"?}, "suites": [{"name", "runner", "command", "scope_command"?, "junit"?, "container"?: {"service", "compose_files"}, "needs", "paths"?, "kind"?, "ci_jobs"?}]}` | 指示書・README の走らせ方の行を正とする。コンテナ越しなら `container` を書き、`scope_command` の `{paths}`（引用の外の、空白で区切った 1 語）にシェルの引用で守った範囲のパスの並びが入る。入るパスの種類は場所で違い、cross-refactoring の改修の範囲テストではテストのファイルのパス（計画の `test_targets` の `::` より前）、全体テストを CI に任せる戦略の着手前のテストでは `--scope` のテストの置く場所（ディレクトリかファイル）、静的解析の suite では変更したファイルのパスが入る。テストの `scope_command` はテストのファイルのパスを受けるコマンドで書く。ディレクトリしか受けないランナーは、範囲テストをファイルで受ける形と全体テストをディレクトリで走らせる形に分ける（unittest なら `scope_command` を `python3 -m unittest {paths}`、`command` を `python3 -m unittest discover -s <テストのディレクトリ>` にする。`python3 -m unittest tests/test_x.py tests/test_y.py` と `discover -s tests` はどちらも終了コード 0、`discover -s tests/test_x.py` は 1、テストの無いディレクトリを渡した `discover -s scripts/storylib` は 5 で終わる）。ファイルを受けない `scope_command` は、cross-refactoring の `init` がテストのファイルを入れた試走で見分けて改修の前に止める。`command` と `scope_command` はシェルで走らせる。`kind` は suite の種別で、`test`（既定）か `lint`（静的解析。整形の検査を含む）。静的解析の suite は変更したファイルのうち `paths` に当たるものにかかり、`paths` の要素には接頭辞のほかに glob（`*.sh` など）を書ける。テストの suite の `paths` には、テストのファイルがある場所に加えて、そのテストが確かめるコードの場所も書く。手元で全体テストを走らせる設定（`local-full` など）では、`ndf run` の検査の工程が、`paths` が変えたファイルを 1 つも含まない suite を飛ばすためである。テストのファイルがある場所だけを書くと、コードだけを変えたときにテストが流れない。コードの場所を決められなければ `paths` を書かない（いつも流れる）。`junit` はコマンドが JUnit XML を書く相対パス（pytest は `-o junit_family=xunit1 --junitxml=<パス>` をコマンドに書く。無ければ落ちたテストの見分けが全体の走らせ直しへ落ちる）。`strategy` は `local-full`（全体テストを手元で走らせる）/ `local-scoped-ci-whole`（範囲は手元、全体は CI に任せる。`ci.check` に待つチェック、`ci.junit_artifacts` に JUnit の成果物の名前の glob）/ `round-only`（パスでテストを選べない。suite の `command` をそのまま走らせる）。解析はテストの所要時間を測らないので、`strategy` は指示書・README に書かれたテストの方針から選ぶ。既定は、`scope_command` が無ければ `round-only`、あれば `local-full` である。`local-scoped-ci-whole` を選ぶのは、全体テストを CI に任せる方針が指示書・README に書かれているときだけで、その行を回答の `evidence` に挙げる。CI のテストに時間がかかると分かっただけでは選ばない。方針が所要時間を理由にしているときは、所要時間を確かめた出所（指示書の記述や CI の実行の画面）も `evidence` に挙げる。方針を確かめられないときは、既定のままにする。`ci_jobs` は suite と同じ検査を走らせる CI のジョブ（`<ワークフローのファイル>#<job id>` か `<ワークフローのファイル>`）で、ワークフローのファイルから回答する。CI テストの設定（`ci.only`）は回答しない。書き出しが、テストの suite の `ci_jobs` のファイルがリポジトリにあれば `true` を書き、条件を満たさなくなれば解析が書いた値を消す（人が書いた値は変えない）。設定が `true` なら、`strategy` が `local-scoped-ci-whole` でも手元では範囲テストも走らせず、合否を PR の CI の結果で決める。そのため、`ci_jobs` を書くと、手元で範囲テストを走らせる方針のリポジトリでも手元のテストが止まる。その方針を守るときは、書き出しの後に人が `.ndf/project.json` の `test.ci.only` に `false` を書く。書き出しは `false` を書き換えない。ただし、書き出しは `test` を `ci.only` も含めた 1 つの値として、解析が書いた値かどうかを見分ける。そのため `false` を書いた後は `test` 全体が人の書いた値になり、解析をやり直しても suite やコマンドは更新されない（食い違いは出力に `設定 <値> / 解析 <値>` の行で出る）。テストの走らせ方を変えたときは、`test` を人が書き直す |
| `materials` | `{"product"?: {"kind", "users"?}, "needs"?: {"usage", "market"}, "seeds"?: {"libraries", "environment"}, "deferred_milestones", "cause_types"?, "code_measures"?, "failures"?}` | 棚卸しの見直しと大整理が読む材料の設定（`backlog-refinement` の `references/research.md`）。`code_measures` と `failures` は課題発見（`ndf discover`）も読む。候補は README の冒頭と直接の依存から出る。調べる依存（`seeds.libraries`）は候補から人が残すものだけにする。利用の記録（`needs.usage`）の読むコマンドと範囲（`scope.aggregate_only`・`days`・`mask`）・市場と競合・周辺環境・後回しのマイルストーンは人が書く。決められなければ `{"unknown": "<理由>"}` と書き、見直しはすべての側面を飛ばす |

回答のファイルの例:

```json
{"test": {"value": {"strategy": "local-scoped-ci-whole",
                    "ci": {"check": "test-results", "junit_artifacts": "junit-*"},
                    "suites": [{"name": "phpunit", "runner": "phpunit",
                                "command": "docker compose exec -T app ./vendor/bin/phpunit --log-junit build/ndf/junit.xml",
                                "scope_command": "docker compose exec -T app ./vendor/bin/phpunit --log-junit build/ndf/junit.xml {paths}",
                                "junit": "build/ndf/junit.xml",
                                "container": {"service": "app", "compose_files": ["docker-compose.yml"]},
                                "needs": ["mysql"], "paths": ["app", "tests"]}]},
          "evidence": [{"path": "AGENTS.md", "line": 34, "text": "docker compose exec app ./vendor/bin/phpunit"},
                       {"path": "AGENTS.md", "line": 41, "text": "全体テストは約 64 分かかるので CI に任せ、手元では変えたテストだけを走らせる"}],
          "reason": "走らせ方は AGENTS.md の手順に従い、全体テストを CI に任せる方針があるので local-scoped-ci-whole にした"}}
```

`value` が項目の形に合わなければ、`write` はその項目を `{"unknown": "回答が形に合わない: <箇所>"}` にして続ける。

## 書き出しの規則

- 手で書いた値は変えない。変えるのは、キーが無い項目と、前の `write` が書いた値のまま（`analysis.written` の指紋が一致する）の項目だけ。
  解析の値と食い違えば、出力に `設定 <値> / 解析 <値>` の行が出る
- 新しい解析で不明になった項目は、前の値を残す
- 秘密の形の値は、手で書いた値でも捨てて `{"unknown": "秘密の形"}` にする。値は設定・差分・出力のどれにも出ない
- ブランチ名とブランチ戦略（`branch_strategy`）は書かない。書くのは `ndf project branch-strategy` だけである
- 解析の結果が前と同じなら、ファイルを書かない
- 設定はメインディレクトリの `.ndf/` に書く。コミットするかは下の「`.ndf/` の追跡」に従う。`.gitignore` の対象なら、そのことが出力に出る
- `write` は、設定と記録を読む前に、`ndf project branch-strategy` が設定を書くときと同じロック（メインディレクトリの
  `.ndf/var/locks/branch-strategy.lock`）を取り、最後のファイルを書くまで持つ。ロックはメインディレクトリと worktree で共通なので、
  別の worktree から同時に打っても、設定と記録は 1 回の `write` が書いた組み合わせになる。
  30 秒（上限の設定 `branch-strategy.write-lock`）待っても取れなければ、何も読まず書かずに 1 で終わり、
  `別の実行が設定を書いています。終わってから打ち直してください` を出す。`--dry-run` はロックを取らない
- 設定の `analysis` には、項目ごとの書いた値の指紋（`analysis.written`）だけが残る。
  この指紋は、次の `write` が項目を前の `write` の値のままか、人が書き換えたかを見分けるためにある。設定と一緒にコミットする
- `ndf project check` が読む解析の記録は、設定とは別のファイル（メインディレクトリの `.ndf/analysis/project.json`）に書く。
  中身は、解析器のバージョン（測定の結果の `analyzer`。書き出すときの値ではなく、測ったときの値）・
  入力のファイルのハッシュ・ブランチの構成・記録に対応する設定の指紋である。
  このファイルはコミットしない（下の「`.ndf/` の追跡」）
- 出力に差分が出るのは、`.ndf/project.json` を変えたときだけである。解析の記録とその `.gitignore` は、差分を出さず、書き込みごとに
  `書いた: <パス>（<要約>）` の 1 行を出す。前の記録を書き換えるときは、書き出しの途中のマーカーを付ける書き込みと最後の記録の書き込みで、同じパスの行が 2 回出る

設定の形は [../schemas/project.schema.json](../schemas/project.schema.json) にある（`ndf project schema` の生成物）。

## `.ndf/` の追跡

**`.ndf/` は追跡する（コミットしてチームで共有する）のが標準である。** 設定（`project.json`・`worktree.json`・`mvv.md`・`mvv.json`・`glossary.json` など）は
clone した全員と CI で同じ値のまま効き、変える Pull Request を承認ゲートで人が見る。追跡から外すのは次の 3 種類だけである。

| 外すもの | 外し方 |
| --- | --- |
| 個人の値（`.ndf/worktree.local.json`） | リポジトリの `.git/info/exclude` で無視する。`worktree` Skill の `ndf worktree init` が作る |
| 解析の記録（`.ndf/analysis/project.json`） | `ndf project write` が、`.ndf/analysis/.gitignore`（中身は `*`）を無いときだけ作って外す。すでにある `.gitignore` は書き換えない |
| 実行時の出力（`.ndf/handoff/` など） | コミットしない。`handoff/` は `.gitignore` にも書かない（[handoff.md](handoff.md)） |

**旧い形の設定は、最初の `ndf project write` で新しい形へ移り、その差分を確かめてコミットする。**
旧い形とは、解析の記録か、読む仕組みの無い項目を設定の中に持つ形である。`.ndf/project.json` に次のキーのどれかが残っていると、
`ndf project check` は `旧い形の値が設定にある` を理由に 3 で終わる。
ただし、これらのキーを取り除いた残りの設定がスキーマに合わなければ、2（設定が壊れている）で終わる。

| 残っているキー | 中身 |
| --- | --- |
| `analysis` の `written` 以外のキー・`test_duration`・`ci.workflows`・`ci.provider` | 解析の記録と、読む仕組みの無い計測値 |
| `languages`・`services`・`checks`・`ndf_policies`・`instructions` の 5 項目 | 読む仕組みの無い項目 |

課題の保存先（`issues`）は、解析は書かないが取り除かない。cross-review は、残した指摘を GitHub に起票するかを `issues.primary` で決める（値が `github` のときだけ起票する）。そのため、人が書いた値を `write` の後も残す。

3 手を通すと、`write` は次のように移す。

1. 設定から旧い形のキーを取り除く。各項目を人が書いたか解析が書いたかの見分けは、移す前と変わらない
2. `analysis.written` の指紋を、取り除いた後の値で書き直す
3. 解析の記録を `.ndf/analysis/project.json` へ書き、`.ndf/analysis/.gitignore` が無ければ作る

**`write` は、5 項目とその指紋を、人が直した値も含めて取り除く。取り除く前の値のバックアップは自動で作らない。**

- `write` が出す差分は、取り除く 5 項目の値と、取り除く指紋（旧版の解析が書いた `issues` の指紋を含む）を `（伏せた）` にする。
  取り除くキーの名前は差分に出る。ほかの旧いキー（`test_duration` など）と残す `issues` の値は、秘密の形に当たる値を伏せるだけで、差分に出る
- Git の差分（`git diff`・`git diff --cached`・`git diff HEAD`）には、値がそのまま表示される
- コミットしていない手の編集は、取り除いた後に戻せない
- 設定を git で追跡していなければ（`.gitignore` が `.ndf/` を外しているなど）、取り除いたどの値も戻せない。
  残したい値があれば、書き出す前にファイルをコピーする
- 旧い値には認証情報が入っていることがある。値の入った Git の差分を見るのは、利用者本人が自分だけが見る端末で打つ場合に限り、
  AI には打たせない。書き写した値やファイルのコピーは、リポジトリの外の、本人だけが読める場所に置く。
  コミット済みの値は、git の履歴と移行の Pull Request の差分に残る
- 古い NDF で書き出すと、5 項目が書き戻ったり `issues` が取り除かれたりするので、チームで NDF のバージョンをそろえる

書き換える前に、移行の対象と差分を確かめられる。順 1〜4 が確かめで、順 5 が書き換えである。

| 順 | コマンド | 分かること・起きること |
| --- | --- | --- |
| 1 | `ndf project check` | 対象。終了コード 3 の理由に、残っている旧いキーが出る |
| 2 | `git diff --cached -- .ndf/project.json` と `git diff -- .ndf/project.json`（どちらもメインディレクトリ） | コミットしていない手の編集の有無。前者はステージした変更、後者はステージしていない変更を出す。どちらも値を表示するので、利用者本人が自分だけが見る端末で打つ。残したい値はここで、リポジトリの外の本人だけが読める場所に書き写す |
| 3 | `ndf project measure --out <ファイル>` | リポジトリと CI を測る。設定は変わらない |
| 4 | `ndf project write --measure <ファイル> --dry-run` | 差分。取り除くキーが出る（5 項目の値は伏せる）。何も書かない |
| 5 | `ndf project write --measure <ファイル>` | 移行する。リンクされた worktree から打っても、設定はメインディレクトリへ書く |

- 順 2 で 2 つのコマンドを打つのは、`git diff HEAD` が作業ファイルと最後のコミットしか比べないためである。
  手の編集をステージした後に作業ファイルだけを元に戻すと、差分は空になる
- 設定を git で追跡していないリポジトリでは、順 2 の差分が出ない。残したい値があれば、順 5 の前に、
  リポジトリの外の本人だけが読める場所へファイルをコピーする
- 移行だけなら回答（`--answers`）は要らない。回答が無くても、質問の項目に今の値があれば残る。
  回答するときは、順 4 と 5 に同じ `--answers` を渡す
- 移行の後の解析では、`check`・`measure`・`write` の順に打ち、順 2 と 4 は挟まない。`write` の後の差分をコミットの前に確かめる

**移行の後は、書き出しの結果をメインディレクトリで確かめ、コミットは移行用のブランチをチェックアウトした作業ディレクトリで行う。**
移行用のブランチとは、設定の変更を Pull Request にするために作る、既定ブランチ以外のブランチである。
`write` は、リンクされた worktree から打っても、設定と記録をメインディレクトリへ書く。
メインディレクトリが既定ブランチをチェックアウトしているときにそこでコミットすると、Pull Request を経ずに既定ブランチへコミットしてしまう。
メインディレクトリが移行用のブランチをチェックアウトしているなら、2 つの場所は同じである。

解析の記録（`.ndf/analysis/project.json`）は、設定をステージする前に、移行用のブランチで git の追跡と追加の対象から外す。
先に `.ndf/` をまとめてステージすると、追跡済みの記録や除外されていない記録が、設定と一緒にコミットされるためである。
追跡と除外は `git status` の表示では判定しない。未追跡のファイルがディレクトリ名にまとめて出る場合や、追跡済みのファイルに差分が無い場合を見落とすためである。

1. 値を表示せずに、書き出しの結果を確かめる
   - 今回の書き出しで設定が変わったかと、変わった内容は、`write` が出す `.ndf/project.json` の差分で確かめる。
     `write` が成功して差分が出なければ、設定は変わっていない
   - 旧いキーが残っていないことは `ndf project check` で確かめる。設定が無い・壊れている・判定できないと示された場合は、
     確認を中断する。設定を検査できた結果の理由に旧いキーが出なければ、削除を確認できたとする
   - `git diff --stat HEAD -- .ndf/project.json` は、追跡している設定と最後のコミットとの差の規模（行数）を確かめるときに使う。
     今回の書き出しで変わったかの判断には使わない
2. メインディレクトリの `.ndf/project.json` を、移行用のブランチの作業ディレクトリへコピーする。解析の記録はコピーしない。
   ここから後の git コマンドは、すべて移行用のブランチの作業ディレクトリのルートで打つ
3. `git ls-files -- .ndf/analysis/project.json` が何か出力したら、記録はこのブランチで追跡されている。`git rm --cached -- .ndf/analysis/project.json` で、
   そのファイルだけを追跡から外す
4. `git ls-files -- .ndf/analysis/.gitignore` が何か出力したら、記録の保存先の `.gitignore` をチームで共有している。
   このときは `git check-ignore -- .ndf/analysis/project.json` を打ち、何も出力しなければ、その `.gitignore` に `/project.json` の行を足す。
   `*` は足さない。同じディレクトリに利用者が置いた未追跡のファイルまで、`git status` と `git add` の対象から外れるためである。
   この確かめは必ず 3 の後に行う。`git check-ignore` は、追跡しているファイルを除外の対象として報告しないためである。
   共有していなければ、何もしない。各 clone では `write` が `*` の `.gitignore` を作り、その `.gitignore` は自分自身も除外するのでコミットされない
5. 設定をステージする。4 で `.ndf/analysis/.gitignore` を直したときと、下の「止まったときの直し方」の表で `.gitignore` を作ったときは、
   その `.gitignore` もステージする。
   `git diff --cached --name-status` で、ステージした変更が設定・その `.gitignore`・3 の削除だけで、
   `.ndf/analysis/project.json` の追加や変更が無いことを確かめてからコミットする

**`write` は、`.ndf/analysis/` の下のファイルを 1 つでも書く前に、解析の記録が git に無視されることを確かめる。**
無視されない、または確かめられないときは、設定も記録も `.gitignore` も書かずに 1 で終わり、理由を出す。
まず、記録のパスを git が判定できるかを見る。`.ndf/analysis` が別の場所へのシンボリックリンクのときなど、git が判定できなければ、
`.gitignore` の有無によらず止まる。判定できるときの確かめ方は、メインディレクトリに `.ndf/analysis/.gitignore` があるかどうかで次のように分かれる。

| `.ndf/analysis/.gitignore` | 確かめ方 |
| --- | --- |
| ある | 設定が除外されているかを調べる `git check-ignore` で、記録のパスも一緒に調べる。無視の出所（`.ndf/analysis/.gitignore`・ルートの `.gitignore`・`.git/info/exclude`・`core.excludesFile`）は問わない。記録を追跡しているときと、否定の行（`!` で始まるパターン）に当たったときは、無視されないとみなす |
| 無い | `git ls-files` で、`.ndf/analysis/` の下に追跡しているファイルが無いことを確かめてから、`*` の `.gitignore` を作る。同じディレクトリの `.gitignore` はほかのどの除外の設定よりも優先されるので、これで記録は無視される。ルートの `.gitignore` に `!.ndf/analysis/` のような否定の行があっても同じである |

書くものが無い `write` は、この確かめでは止まらずに 0 で終わる。

**止まったときに直すコマンドは、メインディレクトリのルートで打つ。** `write` が調べるのは、メインディレクトリの索引と `.gitignore` だからである。
リンクされた worktree の作業ディレクトリで直しても、メインディレクトリの索引では記録の追跡が続き、打ち直した `write` がまた止まる。
追跡を外した変更や共有の `.gitignore` を直した変更のコミットは、上の移行の手順のとおり、移行用のブランチの作業ディレクトリで行う。
理由に複数のパスが出たときは、パスごとに当てはまる行の直し方を行う。ただし、追跡している `.ndf/analysis/.gitignore` が出たときは、
ほかのパスより先にそれを戻す。記録とは別の追跡ファイルのために `.gitignore` を作るのは、戻した後も `.gitignore` が無いときに限る。
戻した `.gitignore` を作り直すと、チームが共有している除外の行が失われるためである。

| 出た理由 | 当てはまる状態 | 直し方 |
| --- | --- | --- |
| `.ndf/analysis/ の下のファイルが git に追跡されている: <パス>` で、パスが `.ndf/analysis/project.json` | 記録を追跡している | `git rm --cached -- .ndf/analysis/project.json` で記録だけを追跡から外してから打ち直す |
| 同じ理由で、パスが `.ndf/analysis/.gitignore` | 追跡している `.gitignore` を手元で消した | `git restore -- .ndf/analysis/.gitignore` で戻し、移行の手順の 4 のとおり記録を外す行があるかを確かめてから打ち直す |
| 同じ理由で、パスが上の 2 つ以外 | `.ndf/analysis/` に記録とは別のファイルを追跡している | 表示されたファイルの追跡はそのまま残す。`.ndf/analysis/.gitignore` を作って `/project.json` の行を書いてから打ち直す。この `.gitignore` はチームで共有する。移行の手順の 5 のとおり、移行用のブランチの作業ディレクトリにも同じ `.gitignore` を置き、設定と一緒にステージしてコミットする。共有しないと、別の clone の最初の `write` が同じ追跡ファイルで止まる |
| `.ndf/analysis/project.json が git に無視されない。…` | 前からある `.ndf/analysis/.gitignore` が記録を外していない | その `.gitignore` に `/project.json` の行を足してから打ち直す。`.gitignore` を追跡しているかどうかによらず同じである。`*` は足さない。同じディレクトリに置いた別の未追跡のファイルまで、`git status` と `git add` の対象から外れるためである |
| 同じ理由 | 記録を追跡している（`git ls-files -- .ndf/analysis/project.json` が何か出力する） | 1 行目と同じく、記録だけを追跡から外してから打ち直す |
| `git が .ndf/analysis/ の追跡と無視を確かめられない: <git の出力>` | 索引が壊れている、`.ndf/analysis` が別の場所へのシンボリックリンクであるなど、git が判定できない | git の出力に従って直してから打ち直す |

ルートの `.gitignore` が `.ndf/` を丸ごと外しているときは、利用者が `.gitignore` を直す（NDF は `.gitignore` を書き換えない）。
設定を書くコマンド（`ndf project write`）は、設定が `.gitignore` の対象なら
`status: ok` のまま、除外している行（`<ファイル>:<行>` とパターン）と対象のファイルを `items`（`kind: note`・`key: gitignore`・`result: ignored`）と
要約に出す。

## 指示書の案内

`write` の出力の `案内:` の行に、指示書の状態が出る。解析は指示書を書き換えない。

| 状態 | 案内 |
| --- | --- |
| 指示書（`AGENTS.md`・`CLAUDE.md`・`.claude/CLAUDE.md`・`KIRO.md`・`GEMINI.md`）が 1 つも無い | 指示書が無いこと |
| 先頭に `NDF_PLUGIN_GUIDE_START` のマーカーを持つファイルを、指示書が `@` で読み込んでいる | 古い NDF の案内の読み込みを外すか消すこと |

## 守りに関わる設定は人が選ぶ

**人が決めるキーの値は、AI が決めて書かない。** 承認・確かめ・外への公開・受ける Issue の範囲を緩められる設定なので、人が選んだ値だけを書く。
どのキーかは `ndf settings decisions <キー>` の `decider`（`human`）が返す。`phase` と `branch_strategy` は下の手順で、ほかのキーは
[会話で人が値を指定したとき](#会話で人が値を指定したとき) の手順で聞く。
例外は、新しいかほとんど空と決まった処理で確かめたリポジトリに、NDF が書く `phase` の `initial` だけである（`ndf project phase --setup`）。
緩める変更にも、厳しくする変更にも、消すときにも当たる。AI の中から打った書き込みは、人が選んだ記録（`--choice <質問の ID>`）が無いか、
値が違うか、使用済みなら、設定を変えずに断る。人が自分の端末で打つ書き込みと、差分を示すだけの実行には、記録は必要ない。
人の端末でも `--choice` を付けたときは同じように照らし、合わなければ書かずに断る。

1. 書く値の候補を出す。`phase` の値の意味は `ndf settings schema project.phase` が、推す値と質問の下書きは `ndf project phase` が返す。`branch_strategy` は、下の「ブランチ戦略の設定」の
   `init --dry-run`・`write`・`remove` を `--digest` 無しで打ち、差分とハッシュ（`digest`）を得る
2. 質問を `ndf ask open --language <言語> --file <JSON>` で出す。形は `decision-request` の Skill のとおりで、加えて次を書く
   - `source` は `ndf-ask:setting`、`asks_for` は `choice`
   - `recommendation` に推す値と理由、`options` の `changes` に、選ぶと変わる動きを書く。`branch_strategy` は差分を `materials` で見せる
   - `setting` に、設定のキーと、選択肢ごとに書く値を書く。今のまま変えない選択肢は `writes` に載せない
3. 結果の要約の案内のとおりに聞く。AI は人の代わりに回答を記録できず、会話の文での返事も記録にならない
   - 端末の Claude Code の会話（結果に `metrics.ask_user_question` がある）: `metrics.material_text` を応答の本文に書き、`metrics.ask_user_question` を
     **一字も変えずに** `AskUserQuestion` へ渡す。人が選ぶと、hook が回答を記録したことを伝える。文を変えた質問の回答は記録しない
   - ほかの会話（Codex など）と、記録したと伝わらなかったとき: 人に質問の中身と回答の仕方を伝える。人が自分の端末で
     `ndf ask answer <質問の ID> --option <選択肢の名前>` を打つ
4. 回答が来たら、選ばれた値を `--choice <質問の ID>` を付けて書く。1 つの記録で書けるのは 1 回だけである
   - `phase` は、`ndf settings set`・`unset` が値と決定を一度に残す
   - `branch_strategy` は、`ndf project branch-strategy` が値だけを書くので、書いた後に `ndf settings decide project.branch_strategy` へ同じ質問の ID を渡して、
     決定を残す。打たないと、だれが・なぜ決めたかが残らない

```json
{"setting": {"key": "project.phase", "writes": [{"option": "立ち上げにする", "value": "early"}, {"option": "段階を消す", "unset": true}]}}
{"setting": {"key": "project.branch_strategy", "writes": [{"option": "この差分で書く", "digest": "<ハッシュ>"}]}}
```

```bash
ndf settings set project.phase early --scope repo --choice <質問の ID>
ndf project branch-strategy write --answers "$TMP/strategy-answers.json" --digest <ハッシュ> --choice <質問の ID>
ndf settings decide project.branch_strategy --choice <同じ質問の ID>
```

### 会話で人が値を指定したとき

人が会話で「このパスだけ守って」のように値を頼んだときと、AI が値の案を示すときは、その値を選択肢に持つ質問を 1 件出す。
会話の文だけでは記録にならないが、人が端末でコマンドを打つ必要は無い。

当たるのは、`phase` と `branch_strategy` を除く人が決めるキーと、AI が決めるキーのうち、人が決めた値・決めた者の分からない値を変えるか消すときである。
AI が決めたほかの値は、質問なしで `--reason <理由>` を付けて決め直せる。

1. 上の手順の 2 と同じ形で質問を出し、`setting` には次の形で、選択肢ごとにキー・スコープ・値を書く
   - 選択肢は「この値にする」と「今のままにする」の 2 つを基本とし、値の候補が複数あるときだけ増やす
   - 消すときは `value` の代わりに `"unset": true` を書く。「今のままにする」にも今の値（書いていなければ `"unset": true`）を書くと、
     選ばれたときに、その値に決めたことを残せる
   - 一緒に決めるキーは、`writes` に並べて 1 件にまとめる
2. 上の手順の 3 と同じに聞く
3. 選ばれた値を、キーごとに 1 回だけ書く。値と、人が決めたという決定が一度に残る。値かスコープが違えば断られる

```json
{"setting": {"question": "given", "choices": [
  {"option": "この値にする", "writes": [{"key": "pace.boundary_paths", "scope": "repo", "value": ["auth/**"]}]},
  {"option": "今のままにする", "writes": [{"key": "pace.boundary_paths", "scope": "repo", "unset": true}]}
]}}
```

```bash
ndf settings set pace.boundary_paths '["auth/**"]' --scope repo --choice <質問の ID>
ndf settings unset pace.boundary_paths --scope repo --choice <質問の ID>
# 値を変えずに、今の値に決めたことだけを残す（「今のままにする」が選ばれた・人がファイルを直した）
ndf settings decide pace.boundary_paths --choice <質問の ID>
```

`ndf settings set` が書かないキー（コマンドになるキー。`worktree.testenv` など）は、同じ質問で選ばれた値を `.ndf/` のファイルに書いて
Pull Request に入れ、`ndf settings decide <キー> --choice <質問の ID>` で決定を残す。

### 移す先の設定を、設計の承認で決める

機能を別のリポジトリへ移すときは、範囲の設計書に書いた値を設計の承認で人が見るので、移す先でもう一度質問しない。

1. 設計書（`issues/<番号>/design*.md`）に、次の章を 1 つ書く。書く項目を省かず、すべて行にする

   ```markdown
   ## 移す先の設定

   | リポジトリ | キー | 項目 | 値 |
   | --- | --- | --- | --- |
   | `example/tool` | `project.phase` | — | `"early"` |
   | `example/tool` | `project.branch_strategy` | `/kind` | `"web-trunk"` |
   | `example/tool` | `project.branch_strategy` | `/channels` | `[{"name": "stable", "ref": "main"}]` |
   ```

   - 項目はブランチ戦略の中の位置（JSON Pointer）で、`phase` は `—` と書く。値は JSON 1 つで、オブジェクトは項目ごとの行に分け、配列は 1 つの値で書く。
     値の中の縦棒は `\|` と書く
   - 形の違う行・重なる行・必須の項目の漏れ・移す元のリポジトリの行が 1 つでもあれば、表の全体を使わない
2. 設計の承認の質問の「分かったこと」に、書ける値が出る。人が「承認する」と回答したら、その質問の ID を `ndf ask list --all` で調べる
3. 移す先のリポジトリで、`ndf ask show <ID>` の `decide.settings` の値を、同じ ID を `--choice` に渡して書く

```bash
ndf settings set project.phase early --scope repo --choice <設計の承認の質問の ID>
# values.json は {"values": <decide.settings のブランチ戦略の value>}
ndf project branch-strategy write --result "$TMP/values.json"
ndf project branch-strategy write --result "$TMP/values.json" --digest <ハッシュ> --choice <設計の承認の質問の ID>
ndf settings decide project.branch_strategy --choice <設計の承認の質問の ID>
```

書けるのは、表にあるリポジトリ（リモートの `owner/name`）へ、設定ごとに 1 回だけである。AI が記録した承認・値の違い・承認の後の変更要求・
今の設計書の値の違いのどれかで断られたら、上の質問で選んでもらう。

## ブランチ戦略の設定

ブランチ戦略・リリース・マージの方法論は、`.ndf/project.json` のセクション `branch_strategy` に 1 か所で書く。
**このセクションを作る・更新する・移す・消すのは `ndf project branch-strategy` だけで、人もエージェントも手で書かない。**
`measure`・`write` の 3 手はこのセクションを測らず、書かない。
結果は 1 行の JSON（`status`・`kind`・`values`・`evidence`・`questions`・`diff`・`digest`・`failed`。形は
`contracts/schemas/io/branch-strategy.result.schema.json`）で、終了コードは `ok` が 0・`ask`（質問があり書いていない）が 3・
`stopped`（検査に落ちた・書けない）が 1・読めないが 2 である。

```bash
# 新しいリポジトリ（既定ブランチのコミットが 1 本以下・マージ済みの PR・タグ・Release・ruleset・ワークフローが無い）
ndf project branch-strategy init --kind plugin --dry-run
ndf project branch-strategy init --kind plugin --choice <質問の ID>
# 既存のリポジトリ: 事例と文書を測り、値ごとの根拠と質問を出す（書かない）
ndf project branch-strategy measure > "$TMP/strategy.json"
# 質問に回答して差分とハッシュを見る → ハッシュを渡して書く
ndf project branch-strategy write --result "$TMP/strategy.json" --answers "$TMP/strategy-answers.json"
ndf project branch-strategy write --result "$TMP/strategy.json" --answers "$TMP/strategy-answers.json" --digest <ハッシュ> --choice <質問の ID>
# NDF を外すとき
ndf project branch-strategy remove
ndf project branch-strategy remove --digest <ハッシュ> --choice <質問の ID>
```

- `--choice` は、人が差分を選んだ質問の ID である。AI の中から書くときに必要（上の「守りに関わる設定は人が選ぶ」）
- `--kind` は代表のリポジトリの種類（既定の表 `contracts/data/branch-strategy-presets.json` の `kinds` の名前）。`init` で省くと、種類を問う結果
  （`why: no_kind`）を返して書かない。既存のリポジトリで `init` を打つと、書かずに `measure` を案内する
- `measure` は、履歴から推すキー（リリース方式・ベースブランチ・起点・タグの形・Release の有無・マージコミットの作り方）を
  直近の事例が 3 件以上・9 割以上で合うときだけ値にし、既定ブランチ・版数のファイル・`plugin.json`・ワークフロー・
  本番ブランチの ruleset はその 1 件で決める。足りない・食い違う（README・CONTRIBUTING・AGENTS.md の `--base` の行と
  事例が違うときも）ときは書かずに質問を返す
- 質問（`questions`）は `decision-request` の手順で人へ回す。回答のファイルは `{"<キーの位置>": <値>}` で、回答で
  種類の既定から値を変えると `kind` は `custom` になる。`--result` を省いた `write` は今のセクションを基盤にし、回答したキーだけを変える
- 届け先（`/release/deliveries`。本番ブランチ・ベースブランチへのマージで動く行は `channel` で指し、ブランチ名を写さない）は
  リリースの設定ファイル・ワークフローの `deploy` の行・版数の保存先とタグを見て、回答のファイルで渡す
- 書く前に組み合わせの規則（R1〜R10。スキーマ `contracts/schemas/ndf-settings/project.schema.json` の `$defs/BranchStrategy`）を通し、
  落ちれば 1 バイトも書かない

設定と実際の使い方のずれは、`measure` の `values` と今のセクションを比べて見る。設定を変える・外すときは、
ほかの変更と同じく実装の中でコミットし、Pull Request で人が見る。

## GitHub の保護を作る

**NDF が前提にする GitHub の保護は、ブランチ戦略の設定から `ndf project protect` が作り、ずれていれば直す。** 人もエージェントも
`gh api` で ruleset を手で組まない。初回の導入のとき（ブランチ戦略の設定を書いた後）と、設定を変えた後や任意の時に打つ。

```bash
# GitHub を読み、差分とハッシュを示す（何も変えない）
ndf project protect
# 差分を利用者に示して承認を取ってから、ハッシュを渡して変える
ndf project protect --digest <ハッシュ>
```

| ruleset の名前 | 作る条件 | 中身 |
| --- | --- | --- |
| `protect <本番ブランチ>` | いつも | 削除と強制 push の禁止・PR 必須（承認の数は `approval.via`、マージの方式は `merge.commit`）・必須のチェック・`merge.method` が `merge-queue` なら merge queue、`strict` なら最新の要求、`direct` ならどちらも求めない。迂回は管理者の PR の形だけ |
| `protect release tags` | `release.tag` があるとき | その形のタグの更新と削除の禁止（作るのは CD） |

- 必須のチェックは `ci.required_checks` を使い、無ければ Pull Request で動く workflow のジョブの名前から決める
- 既にある ruleset は名前で見分け、足りない規則・対象・迂回と、設定と食い違う値だけを直す。人が足した規則と ruleset は消さない。
  二度目に打つと「設定との差が無い」と出て、何も変えない
- 組み立てた文書の `docs` ブランチは扱わない。main から CI が作り直す生成物の保存先で、SSOT の断片は本番ブランチの保護で守られている

## 再解析

**構成の変化を設定へ映す経路は、入力の指紋で気付くものと、手で始めるものの 2 つである。** どちらも同じ 3 手と同じ書き出しの規則を通る。

### 指紋で気付く再解析

`check` は、解析が読んだ入力の指紋（下の表のファイルの HEAD の blob・ブランチの構成・解析器のバージョン）が記録と違えば 3 を返し、
`変わった入力: <パス>` を出す。3 を受けたら 3 手を通す。ほかのコマンドは `check` を打たず、設定をそのまま読む。

| 分類 | 入力のパス（根と 1 階層下） |
| --- | --- |
| CI | `.github/workflows/*` |
| 依存の定義 | `composer.json`・`package.json`・`pyproject.toml`・`requirements*.txt`・`Gemfile`・`go.mod`・`Cargo.toml` |
| テストの設定 | `phpunit.xml*`・`pytest.ini`・`tox.ini`・`vitest.config.*`・`jest.config.*` |
| コンテナ | `compose*.y*ml`・`docker-compose*.y*ml` |
| デプロイ | `amplify.yml`・`samconfig.toml`・`buildspec.yml`・`appspec.yml` |
| 指示書 | `AGENTS.md`・`CLAUDE.md`・`.claude/CLAUDE.md`・`KIRO.md`・`GEMINI.md` |

コミットしていない編集・ロックファイルの変更では古くならない。

### 手動の再解析

指紋に出ない変化（CI の結果だけの変化・CI を分けた・JUnit を出し始めた・表の外のファイルでテストの走らせ方やデプロイを変えた）の後は、
次の 1 つのコマンドで始める。

```bash
ndf project check --force
```

`--force` は設定が新しくても 3 を返し、`変わった入力: 強制（--force）` を出す。解析の記録が無くて判定できない（1）ときも、
`--force` を付けると 3 になる。壊れた設定（2）と、git の外か git の失敗で判定できない（1）ときは変わらない。
ファイルは書かない。3 を受けた後は、上の 3 手を通す。回答を書くのは AI で、利用者が `check --force` だけを打っても設定は変わらない。

## 新しいバージョンの NDF に設定を合わせる

NDF のバージョンを上げた後、会話の始めに「新しいバージョンに合わせていない設定が N 件ある」と出たら、次の順に進める。

```bash
ndf settings upgrades                                   # 残る項目の手順（steps）と、まとめて書けるものを示す
ndf settings upgrades --apply <ハッシュ>                  # 旧いキーを書き換え、済みと当てはまらない項目を記録する
ndf settings upgrades --done <項目>                      # 手順で対応した項目を記録する
ndf settings upgrades --decline <項目> --reason <理由>    # 使わない項目を、理由とともに記録する
```

- 設定は worktree で書き、Pull Request で入れる。記録（`.ndf/upgrades.json`）も同じ Pull Request に含める
- `approval` が真の項目は、値の案と根拠を利用者に示し、承認を受けてから書く。`phase` と `branch_strategy` は「守りに関わる設定は人が選ぶ」の順に進める
- 旧いキーの差分が `phase` か `branch_strategy` の中を変えるとき、`--apply` は AI の中から打つと断られる。人が差分を見て、自分の端末で打つ
- 差分に `branch_strategy.sprint` の `doc_prs` か `integrate` の削除があれば、そのリポジトリを使う人の NDF がみな新しくなるまで `--apply` を打たない（`doc_prs` は 13.0.6 以降、`integrate` は 13.0.7 以降）。前のバージョンは、このキーが無いと止まる
- 利用者が書いてある値は変えない。変えた方がよければ、今の値と案を示して聞く
- 途中で止まったら、もう一度 1 行目を打つ。記録した項目を飛ばして、残りだけが出る
