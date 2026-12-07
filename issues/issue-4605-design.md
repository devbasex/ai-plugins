# プランの CI の待ち: 分割した pytest のジョブの落ちをテストの落ちとして読み、CI の修正へ進む（#4605）

これまで、プランの CI の待ちには、テストを走らせるチェックの名前（差し込み `tests`）を埋める所が無く、`--test` が 1 つも渡らなかった。そのため、分割した pytest のジョブの落ちをテスト以外の落ち（`check_failed`）と読み、CI の修正へ進まずに止まっていた。この設計では、`ndf progress` がプランを組むときに、設定のテストの suite の `ci_jobs` が指すワークフローのジョブの名前と、必須のチェックの並びを突き合わせて、`tests` を埋める。採らなかった案は「決定の記録」に、調べた GitHub Actions の仕様は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-4605-requirements.md](./issue-4605-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

プランのテンプレートの CI の待ちは `--test={{tests}}` を持つ。しかし、`ndf progress` が差し込みを埋める出所の表に `tests` の行が無く、既定の空の並びが入る。

```mermaid
graph TD
    A["ndf progress: プランを組む"] --> B["出所の表 FILL_SOURCES<br/>tests の行が無い<br/>★ 変える所"]
    B --> C["既定の空の並び → --test が渡らない"]
    C --> D["ndf ci watch: pytest (1/6) の落ちを<br/>check_failed と読む"]
    D --> E["CI の修正（repeat-check → ci-fix）へ進まない"]
```

`ndf ci watch` の側は、落ちたチェックの名前から分割の番号 `(k/n)` を外し、`--test` の名前と照らす（`plugins/ndf/src/ndf/adapters/ci.py` の `is_test_check`。#3730 で直した）。名前さえ渡れば、分割したジョブの落ちは `test_failed` になる。

`--test={{tests}}` を持つ所は 2 つある（`git grep -n "{{tests}}" plugins/ndf/contracts/templates`）。`steps.json` の `ci`（設計・実装などのプランの `ci`・`ci-before-review` が使う）と、`docs-ci.json`（設計 PR の CI の待ち）である。ほかに、テンプレートを通らずに `ndf ci watch` を打つ所がある。ドキュメント再構成の `_ci_watch`（`plugins/ndf/src/ndf/domains/docrebuild/cli.py`）で、ここも `--test` を渡していない。

**根本原因**: `tests` の値を埋める所が無い。どのチェックがテストを走らせるかを設定から決める処理が、NDF のどこにも無い。

このリポジトリの設定では、テストの suite `pytest-ndf` と `pytest` の `ci_jobs` は、どちらも `.github/workflows/pytest.yml` である。そのワークフローの集約のジョブ（ジョブ ID `pytest`、`name` なし）が、必須のチェック `pytest` を作る。分割のジョブの `name` は `pytest (${{ matrix.shard }}/6)` である。

```bash
# 2026-12-07 に確かめたコマンド
grep -nE "^  [a-zA-Z0-9_-]+:$|^    name:" .github/workflows/pytest.yml
```

## 文脈と制約

- テストの suite を持たないリポジトリでもプランを組め、今と同じく `--test` の無い CI の待ちになる（受け入れ条件 4）
- テスト以外のチェック（`lint` など）の落ちは、今と同じく `check_failed` になる（受け入れ条件 5）
- プランのテンプレートの差し込みの名前（`tests`）と `ndf ci watch` の引数は変えない
- `ndf route render` が値を補わない件（#4589）は扱わない
- テストの suite の `ci_jobs` の形（`<ワークフローのファイル>` か `<ワークフローのファイル>#<ジョブ ID>`）は今の設定の形のまま読む

## 解き方の全体像

この設計では、差し込み `tests` に出所（設定）を与え、プランを組むときに次の手順で埋める。

```mermaid
graph TD
    A["設定のテストの suite<br/>（kind が test か kind なし）"] --> B["ci_jobs のワークフローを読み<br/>ジョブのチェックの名前を集める"]
    B --> C["必須のチェックの並びと突き合わせる"]
    C --> D["一致した必須のチェックの名前<br/>= tests（例: pytest）"]
    D --> E["プランの CI の待ちに --test=pytest"]
```

この設計では、次のように決める。

- ジョブのチェックの名前は、ジョブの `name`（無ければジョブ ID）である。`name` が `${{ … }}` の式を含むときは、式の部分を任意の文字列として、必須のチェックの名前と照らす
- 突き合わせる必須のチェックの並びは、設定の `ci.required_checks` と `workflow.unit_required_checks` の両方である。ユニットのプランがどちらを待っても、テストのチェックを見分けられる
- 決められないとき（テストの suite が無い、ワークフローを読めない、一致する必須のチェックが無い）は、今と同じ空の並びになる
- ドキュメント再構成の `_ci_watch` も、同じ処理で決めた名前を `--test` で渡す

## 決定の記録

### 決定 1: 渡し忘れで経路が変わらないため、テストのチェックの名前をワークフローのジョブと必須のチェックの突き合わせで決める

- 質問: テストを走らせるチェックの名前を、設定のどの値から決めるか
- 選んだ案: テストの suite の `ci_jobs` が指すワークフローを読み、そのジョブのチェックの名前（`name`、無ければジョブ ID）と一致する必須のチェックの名前を `tests` にする
- 理由: `ci_jobs` は「その suite を走らせる CI のジョブ」を設定が名指しする値で、必須のチェックは CI の待ちが実際に待つ名前である。両方を突き合わせれば、suite の名前と CI のチェックの名前が違うリポジトリでも、待つチェックのうちテストを走らせるものだけが決まる（要求の前提 1）
- 採らなかった案: テストの suite の名前（`pytest-ndf`・`pytest`）をそのまま `tests` にする（suite の名前は設定の中の呼び名である。CI のチェックの名前と一致するとは限らない。このリポジトリで合うのは名前が偶然そろっているためである）
- 採らなかった案: 設定に「テストのチェックの名前」のキーを足し、人が書く（設定の値が 1 つ増え、書かれていないリポジトリでは今と同じく渡らない）
- 採らなかった案: 落ちたチェックがテストかを `ndf ci watch` が決める。落ちたチェックのワークフローを GitHub から読み、`ci_jobs` と照らす（受け入れ条件 1 はプランの引数に `--test=pytest` が入ることを求める。落ちるたびに API の呼び出しも増える）
- 代償: プランを組むたびに、テストの suite の `ci_jobs` が指すワークフローのファイルを読む。ジョブの名前が、必須のチェックの名前と別の形（ワークフローの名前を前に付けるなど）で作られるリポジトリでは一致せず、今と同じ空の並びになる
- 作り方: 自前で作る・ライブラリやサービスを使う・標準に倣う
- 比べた候補: STD1 / LIB1
- 根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 4（MVV バージョン 11）。STD1

### 決定 2: プランが CI の待ちに着いた時点の名前と食い違わないよう、名前を決める処理を出所の表の 1 行として置く

- 質問: `tests` を埋める処理を、`ndf progress` の出所の表（`FILL_SOURCES`）に置くか、テンプレートごとに置くか
- 選んだ案: 出所の表に `tests` を設定（`FROM_PROJECT`）の行として足し、値は決定 1 の処理で求める。`required` などほかの設定の値と同じ時点（プランを組む時点）で埋める
- 理由: CI の待ちを持つすべてのテンプレート（`steps.json` の `ci` と `docs-ci.json`）が同じ差し込みを使うので、出所の表の 1 行で全部に効く。テストの suite の command をつなぐ `test_command` も、同じ表で設定の suite から求めている
- 採らなかった案: テンプレートごとに `tests` の既定値を書く（リポジトリごとに違う値をテンプレートに置けない）
- 代償: ドキュメント再構成の `_ci_watch` はテンプレートを通らないので、同じ処理を呼ぶ 1 行を別に足す
- 根拠: Value 11「重複と冗長が無い」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。テストの suite に `ci_jobs` を持つリポジトリで、テストのチェックの落ちが `check_failed` から `test_failed` に変わり、プランの進む先が CI の修正の経路に変わる
- **プロジェクトごとに違うもの**: 設定で受ける（テストの suite の `ci_jobs`、`ci.required_checks`、`workflow.unit_required_checks`。キーは足さない）
- **当たるモード**: CI の待ちを持つすべてのモード（`standard`・`light`・`legacy-refactor` など）と、ドキュメントレビュー・ドキュメント再構成の CI の待ち
- **壊れうる箇所**: `ci-before-review` で `test_failed` が返ると、実装のプランは `repeat-check-before-review` へ進む（受け入れ条件 3）。今は通らない経路である。この経路は落ちたテストを手元で通してから push する
- **同じファイルを触る別の変更**: #5041 は `invoke.py`・`params.json`・`steps.json`・`docrebuild/cli.py` を変える。このうち `invoke.py`・`params.json`・`docrebuild/cli.py` が、この設計の触るファイルと重なる。そのため、実装プランは 1 本ずつ流れる

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（GitHub Actions でテストを分割して走らせる） | テストの suite に `ci_jobs`、必須のチェックに集約のジョブ | 分割したジョブの落ちが `test_failed` になり、プランが CI の修正へ進む | 無し |
| モバイルアプリ（外部の CI か、`ci_jobs` を持たない） | テストの suite に `ci_jobs` が無いことがある | `tests` は今と同じ空の並びになり、振る舞いは変わらない | 無し |
| 業務文書だけ（テストの suite を持たない） | テストの suite が無い | 今と同じく `--test` の無い CI の待ちになる | 無し |

### このリポジトリだけの事情

- 無し（ai-plugins の `pytest.yml` の集約のジョブ名 `pytest` は、受け入れ条件 1 を確かめる入力であって、設計は値に依らない）

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | ai-plugins の設定と `pytest.yml` の形の入力で `ndf progress` が実装のプランを組むと、`ci-before-review` と `ci` の引数に `--test=pytest` が入る | 出所の表から `tests` の行を消すと `--test` が無くなり落ちる |
| 2 | `--test=pytest` を渡した CI の待ちが `pytest (1/6)` の落ちを読むと、停止理由が `test_failed`、結果の項目の `test` が真になる | `is_test_check` の分割の番号を外す処理を消すと落ちる（#3730 の振る舞いを保つ） |
| 3 | 実装のプランのテンプレートで、`ci` の `test_failed` が `repeat-check` → `ci-fix` へ、`ci-before-review` の `test_failed` が `repeat-check-before-review` へ送られる | `on_cause` から `test_failed` を外すと落ちる |
| 4 | テストの suite を持たない設定でプランを組めて、CI の待ちに `--test` が無い | suite が無いときに例外で止めると落ちる |
| 5 | `lint` のチェックの落ちは、`--test=pytest` を渡しても `check_failed` になる | 必須のチェックをすべて `tests` に入れると落ちる |
| 決定 1（式を含む名前） | ジョブの `name` が `${{ … }}` を含むとき、式の部分を任意の文字列として必須のチェックの名前と照らす | 式を文字どおりに比べると、`name` が `test (${{ matrix.os }})` のジョブと必須のチェック `test (ubuntu)` が一致せず落ちる |
| 決定 1（ジョブの指定） | `ci_jobs` が `<ファイル>#<ジョブ ID>` のとき、そのジョブだけを読む | ファイルの全ジョブを読むと、同じワークフローのテストでないジョブの名前まで `tests` に入り落ちる |
| 決定 1（読めないワークフロー） | `ci_jobs` のファイルが無いか YAML を読めないとき、そのファイルを飛ばし、プランは組める | 読めないファイルで例外を上げると落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4605 | 実装する | — | `plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/testing/declared.py`、`plugins/ndf/src/ndf/domains/docrebuild/cli.py`、`plugins/ndf/contracts/templates/params.json`、`plugins/ndf/tests/progress/test_invoke_tests_fill.py`（新設）、`plugins/ndf/tests/testing/test_declared_test_checks.py`（新設） |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | チェックの名前がワークフローのどの値から作られるかを、GitHub Actions の仕様で確かめる |
| 主要な製品 | 調べない | テストのジョブを設定から見分けるのは NDF の設定の読み方の問題で、比べる対象になる製品の機能が無い（同じ役割の機能を持つ製品を挙げられなかった。検索はしていない） |
| ライブラリとサービス | 調べる | ワークフローの YAML を読むライブラリを、NDF がすでに依存するものから選ぶ |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | GitHub Actions のワークフローの構文（`jobs.<job_id>.name`） | ジョブの `name` は GitHub の画面に出るジョブの名前である。このリポジトリの `pytest.yml` では、`name: pytest (${{ matrix.shard }}/6)` のジョブが `pytest (1/6)` の名前のチェックを作っている（要求仕様書の「事象」） | チェックの名前をジョブの `name`（無ければジョブ ID）から作り、式の部分を任意の文字列として照らす | https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax （2026-12-07 取得） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | ruamel.yaml | 0.19.1 | MIT | 2026-01-02 | 無し | 満たす。NDF がすでに依存している（`plugins/ndf/pyproject.toml`）。`YAML(typ="safe")` で読めば任意のオブジェクトを作らない | https://pypi.org/pypi/ruamel.yaml/json （2026-12-07 取得） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| ジョブの `name` を省いたときのチェックの名前がジョブ ID になること | GitHub Actions のワークフローの構文の文書を読んだ | 文書に明記された箇所を見つけられなかった。このリポジトリの `pytest.yml` の集約のジョブ（ジョブ ID `pytest`、`name` なし）が必須のチェック `pytest` を作っていることを、設定の `ci.required_checks` から確かめた |

調べた量: 候補 2 件・取得の試み 4 回。
