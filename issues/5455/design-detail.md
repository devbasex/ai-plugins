# tdd-cycle: CI のテストのテンプレートと実測秒のシャード分けの詳細設計（#5455）

元の設計書: [design.md](./design.md)。決定の番号・受け入れ条件の番号・用語（シャード・集約ジョブ・実測秒の表・件数の突き合わせ・サービスコンテナ・移行済みイメージ）は設計書と要求仕様（[requirements.md](./requirements.md)）のものを使う。

この詳細設計は、設計書の構成要素をファイルと関数・ジョブの粒度へ下ろす。新設する関数が 2 つ以上（`shard.py` に 13 個）あるので、設計書の「どこを変えるか」に畳まずに別ファイルにした。既存の関数のシグネチャは変えない。コードを持つのは `shard.py` だけで、ほかは文書とワークフローの定義なので、その 2 つはジョブ・手順・節の粒度で書く。

## モジュールマップ

```text
plugins/ndf/
├── skills/tdd-cycle/
│   ├── SKILL.md                              （変更: 読む条件とリンクを足す）
│   ├── assets/                               *
│   │   ├── ci/shard.py                       *
│   │   └── workflows/
│   │       ├── ndf-ci-test-services.yml      *
│   │       └── ndf-ci-test-compose.yml       *
│   └── references/
│       ├── ci-testing.md                     *
│       ├── ci-sharding.md                    *
│       ├── ci-migrated-db.md                 *
│       └── external-dependencies.md          （変更: CI のサービスの条件を広げる）
└── tests/skills/
    ├── test_ci_shard.py                      *
    └── test_ci_test_workflows.py             *
```

依存の向き: テスト 2 本 → `shard.py`・ワークフロー 2 本。ワークフロー 2 本 → `shard.py`（利用先へコピーした後に `python3` で打つ）。参照文書 3 本 → ワークフロー 2 本・`shard.py`・`external-dependencies.md`（リンクと使い方の説明だけで、コードは import しない）。`SKILL.md` → 参照文書。`shard.py` は標準ライブラリだけに依存し、リポジトリのほかのコードを import しない。一方向で循環は無い。

分け方の理由: 決定 1 と決定 2 である。

- 決定 1: Skill の中に文書・テンプレート・スクリプトを置く
- 決定 2: `shard.py` は利用先がコピーして使う。そのため、リポジトリの `scripts/pytest_shard.py` とは import で共有せず別に持つ

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/skills/tdd-cycle/assets/ci/shard.py` | 新設 | 割り当て・実測秒の表・件数の突き合わせを標準ライブラリだけで行う | 標準ライブラリ | モジュール `shard`・クラス `InputError` | `main`・`build_parser`・`read_collected`・`read_seconds`・`assign_files`・`read_junit`・`case_file`・`file_of_classname`・`seconds_by_file`・`count_by_file`・`cmd_assign`・`cmd_seconds`・`cmd_check` |
| `plugins/ndf/skills/tdd-cycle/assets/workflows/ndf-ci-test-services.yml` | 新設 | サービスコンテナの形のテンプレート（plan・test・ci-test） | `shard.py` | ワークフロー | ジョブ `plan`・`test`・`ci-test` |
| `plugins/ndf/skills/tdd-cycle/assets/workflows/ndf-ci-test-compose.yml` | 新設 | compose の形のテンプレート（同じ 3 ジョブ） | `shard.py` | ワークフロー | ジョブ `plan`・`test`・`ci-test` |
| `plugins/ndf/skills/tdd-cycle/references/ci-testing.md` | 新設 | エントリポイント（形の選び方・設定との関係・時間の目標と見直し） | 下の 2 本・`external-dependencies.md` | 文書 | 節 |
| `plugins/ndf/skills/tdd-cycle/references/ci-sharding.md` | 新設 | シャード分けの型 | `shard.py` | 文書 | 節 |
| `plugins/ndf/skills/tdd-cycle/references/ci-migrated-db.md` | 新設 | 移行済みイメージの作り方と落とし穴 | なし | 文書 | 節 |
| `plugins/ndf/skills/tdd-cycle/references/external-dependencies.md` | 変更 | 「CI のサービス」の条件を compose に広げる | なし | 文書 | 「CI のサービスと認める条件」の節と表の行 |
| `plugins/ndf/skills/tdd-cycle/SKILL.md` | 変更 | CI のテストを作る・直すときの読む条件とリンクを足す | 参照文書 | 文書 | 参照を読む条件の文・関連の一覧・`description` の括弧 |
| `plugins/ndf/tests/skills/test_ci_shard.py` | 新設 | `shard.py` の入力と出力の対を確かめる | `shard.py` | テストモジュール | 単体テストの観点の表の行ごとに 1 件以上 |
| `plugins/ndf/tests/skills/test_ci_test_workflows.py` | 新設 | テンプレートの構造を YAML として読んで確かめる（動かさない） | ワークフロー 2 本 | テストモジュール | 同上 |

利用先での置き場は次のパスにする。テンプレートと参照文書の例は、このパスを前提に同じ値を使う。

| 利用先のファイル | 中身 |
| --- | --- |
| `.github/workflows/ci-test.yml` | テンプレートのコピー（名前は利用先が決めてよい。ジョブ名 `ci-test` は変えない） |
| `.github/ci-test-shard.py` | `shard.py` のコピー |
| `.github/ci-test-seconds.json` | 実測秒の表（開発者が作り直してコミットする） |
| `.github/ci-test-target.json` | 時間の目標 |

## shard.py

満たす決定: 決定 2・3・4・7、受け入れ条件 5・6・7・8・9・10

分け方の理由:

- **読む関数・計算する関数・サブコマンドの関数の 3 層に分ける。** 計算（`assign_files`・`seconds_by_file`・`count_by_file`）は、ファイルを読まず標準出力にも出さない関数にする。単体テストが XML や一覧を作らずに、値を渡して確かめられるようにするためである。サブコマンドの関数（`cmd_*`）は読む関数と計算する関数をつなぎ、終了コードを返すだけにする（決定 2 の「入力のファイルだけを読む」を保つ）
- **入力の誤りは例外 `InputError` で集め、終了コード 2 への変換は `main` の 1 か所にする。** 関数ごとに `sys.exit(2)` を散らすと、単体テストが `SystemExit` を捕まえることになり、検査の失敗（1）と入力の誤り（2）の区別も追いにくくなる
- **`file_of_classname` を別の関数にする。** JUnit XML の `classname` からファイルを割り出す処理は、`seconds` と `check` の両方が使う。この処理はファイルシステムを何度も引くので、同じ `classname` は 1 回だけ引く（`functools.lru_cache`）。これを `case_file` の中に置くと、キャッシュの鍵に `testcase` 要素が混ざる
- **`scripts/pytest_shard.py` の `assign_files` と割り当ての規則は同じで、コードは別に持つ。** `scripts/` は利用先へ配られず、`shard.py` は利用先がコピーして使うので、import でそろえる手段が無い（決定 2 の代償）。違いは「重さの決め方」の 2 点だけである（理由は下の「設計書に無く、詳細設計で新たに決めた扱い」に書く）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `InputError` | `shard.py` | 新設 | `class InputError(Exception)` | 引数か入力の誤りを表し、`main` が標準エラーへ出して終了コード 2 に変える |
| `main` | `shard.py` | 新設 | `(argv: list[str] \| None = None) -> int` | 引数を解釈して `cmd_*` を呼び、`InputError` を標準エラーへ出して 2 を返す |
| `build_parser` | `shard.py` | 新設 | `() -> argparse.ArgumentParser` | `assign`・`seconds`・`check` の引数を定める |
| `read_collected` | `shard.py` | 新設 | `(path: Path) -> Counter[str]` | 収集した一覧から、`<ファイル>::<項目>` の行をファイルごとの項目数に数える |
| `read_seconds` | `shard.py` | 新設 | `(path: Path \| None) -> dict[str, float]` | 実測秒の表を読み、重さに使える（正の有限の）秒だけを返す |
| `assign_files` | `shard.py` | 新設 | `(files: Iterable[str], total: int, seconds: Mapping[str, float]) -> dict[str, int]` | ファイルを重い順に、合計がいちばん小さいシャードへ割り当てる |
| `read_junit` | `shard.py` | 新設 | `(junit: Path) -> tuple[list[ET.Element], list[str]]` | ディレクトリの下の JUnit XML から `testcase` 要素を集め、読めなかった XML のメッセージも返す |
| `case_file` | `shard.py` | 新設 | `(case: ET.Element, root: Path) -> str \| None` | `testcase` が属するファイルを `root` から見たパスで返す |
| `file_of_classname` | `shard.py` | 新設 | `(classname: str, root: Path) -> str \| None` | `classname` を `root` の下に実在するファイルへ戻す（同じ引数は 1 回だけ引く） |
| `seconds_by_file` | `shard.py` | 新設 | `(cases: Sequence[ET.Element], root: Path) -> tuple[dict[str, float], int]` | ファイルごとの秒を合計し、ファイルを割り出せなかった `testcase` の数も返す |
| `count_by_file` | `shard.py` | 新設 | `(cases: Sequence[ET.Element], root: Path) -> Counter[str]` | ファイルごとの `testcase` の数を数える。割り出せないものは `(ファイル不明)` に数える |
| `cmd_assign` | `shard.py` | 新設 | `(args: argparse.Namespace) -> int` | 持ち分のファイルを辞書順に標準出力へ出す |
| `cmd_seconds` | `shard.py` | 新設 | `(args: argparse.Namespace) -> int` | 実測秒の表を `--out` へ書く |
| `cmd_check` | `shard.py` | 新設 | `(args: argparse.Namespace) -> int` | 収集した総件数と走らせた件数を比べ、一致なら 0、違えば 1 を返す |

事前条件・事後条件・副作用を持つ関数は次のとおりである。

- `read_collected`
  - 事前条件: `path` は読めるテキストファイル
  - 事後条件: 戻り値の合計はファイルの中の `::` を含む行の数に等しい（`::` の無い行は数えない）。項目が 0 件なら `InputError`
  - 副作用: ファイルを読む
- `read_seconds`
  - 事前条件: 無し（`path` が `None` か存在しないパスなら、空の表を返す）
  - 事後条件: 戻り値の値はすべて正の有限の実数。JSON の最上位がオブジェクトで、`seconds` が無いか空なら空の表。`seconds` がオブジェクトでない・値が数値（真偽値を除く）でないときは `InputError`
  - 副作用: ファイルを読む
- `assign_files`
  - 事前条件: `total >= 1`（`cmd_assign` が確かめてから呼ぶ）
  - 事後条件: 戻り値のキーは `files` の重複を除いた集合に等しく、値はすべて `range(total)` の中。`files` の順序と、同じ引数での呼び出し回数によらず戻り値が同じ
  - 副作用: 無し
- `read_junit`
  - 事前条件: `junit` が存在するディレクトリ（無ければ `InputError`）
  - 事後条件: 戻り値の 1 つ目はすべての XML の `testcase` を、ファイルの辞書順・文書の順に並べたもの。2 つ目は読めなかった XML ごとの「`<パス>`: `<原因>`」
  - 副作用: ディレクトリの下の `*.xml` を再帰して読む
- `cmd_seconds`
  - 事前条件: 無し
  - 事後条件: 終了コード 0 のとき、`--out` は `{"summary": "<固定の 1 文>", "seconds": {"<ファイル>": <秒>}}`（キーの辞書順）。それ以外のとき、`--out` は変更前のまま
  - 副作用: `--out` の親ディレクトリが無ければ作る。`--out` を同じディレクトリの一時ファイルへ書いてから `os.replace` で置き換える

設計書に無く、詳細設計で新たに決めた扱いは次の 3 つである。

- **秒が 0 以下か有限でないファイルは、表に無いものとして扱う（`read_seconds`）。** 速いテストのファイルは秒が 0 に丸まる。0 のまま重さに使うと、合計が増えないので、いちばん小さいシャードは番号 0 のまま動かず、全ファイルがシャード 0 へ入る。表へ書く秒は小数 3 桁で丸め、丸めても 0 のものは書かない
- **中央値は、今回収集したファイルのうち表に有効な秒があるものの秒の中央値とする（偶数個のときは上側の値。`statistics.median_high`）。** 消えたファイルの秒に引きずられず、`scripts/pytest_shard.py` の `assign_files` と同じ結果になる。重さが 1 つも決まらないときは、どのファイルも 1 とする（受け入れ条件 7）
- **`seconds` は、読めない XML が 1 つでもあれば表を書き換えない。** 1 つでも欠けると、そのシャードのファイルが表から抜けて、次の割り当てが偏る。設計書は、XML が 1 つも読めないときに表を書き換えないと決めている。この扱いは、それを「読めない XML が 1 つでもあるとき」へ広げたものである

あわせて、`check` は読めない XML を入力の誤り（2）とする。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cmd_assign` | 引数の誤り | `--total` が 1 未満・`--index` が範囲外・整数でない | `cmd_assign` の先頭・`argparse` | `InputError` を投げ、`main` が返す | 標準エラーに 1 行（`--total は 1 以上、--index は 0 以上 total 未満`）・2 | 後始末は無い。直して再実行できる |
| `read_collected` | 一覧が読めない・項目が 0 件 | ファイルが無い・権限・plan ジョブが空の一覧を出した | `read_collected` | `InputError` | 標準エラーに 1 行（原因とパス）・2 | 同上。plan ジョブから直す |
| `read_seconds` | 表が読めない | ファイルがあるのに JSON として読めない・形が違う | `read_seconds` | `InputError`。ファイルが無いか `seconds` が空のときは失敗にせず空の表で続ける（設計書の入出力のコントラクト） | 標準エラーに 1 行・2 | 同上。表をコミットし直す |
| `cmd_assign` | 持ち分が空 | シャードの数がファイルの数より多い | `cmd_assign` | 失敗にしない。何も出さず 0 で終える（決定 7） | 出力なし・0 | 再実行しても同じ |
| `read_junit` | ディレクトリが無い | 成果物のダウンロードに失敗した | `read_junit` | `InputError` | 標準エラーに 1 行・2 | 再実行できる |
| `read_junit` | XML が読めない | 途中で切れた成果物・壊れた XML | `read_junit` | 例外にせずメッセージを返す。`cmd_seconds` は 1、`cmd_check` は `InputError`（2）にする | 標準エラーに XML ごとに 1 行 | 表は書き換わっていない。成果物を取り直して再実行できる |
| `cmd_seconds` | `testcase` が 0 件・ファイルを 1 つも割り出せない | 空の成果物・`--root` の指定違い | `cmd_seconds` | 表を書き換えずに 1 | 標準エラーに 1 行（原因と `--root` を見直す案内）・1 | 表は変更前のまま。`--root` を直して再実行できる |
| `cmd_seconds` | 一部の `testcase` のファイルを割り出せない | `classname` が実在するファイルへ戻らない | `seconds_by_file` | 続ける。割り出せた分だけを表に書く | 標準エラーに 1 行の警告（割り出せなかった数）・0 | 再実行しても同じ |
| `cmd_seconds` | 書き込みに失敗 | `--out` の置き場所が読み取り専用 | `cmd_seconds` | 例外を `InputError` に直す。一時ファイルは消す | 標準エラーに 1 行・2 | `--out` は変更前のまま。再実行できる |
| `cmd_check` | 一覧と走らせた件数が違う | シャードが持ち分を走らせなかった・一覧の外のテストを走らせた | `cmd_check` | 止める（呼び出し元へ 1 を返す） | 標準出力に `collected=<N> ran=<M> diff=<N-M>`・標準エラーにずれたファイル（最大 20 行）・1 | 後始末は無い。直して全シャードを再実行する |
| `cmd_check` | 入力が読めない | 一覧か XML が読めない・成果物のディレクトリが無い | `read_collected`・`read_junit` | `InputError` | 標準エラーに 1 行・2 | 再実行できる |

`check` を入力の誤り（2）と検査の失敗（1）で分けるのは、ci-test ジョブの利用者が「テストの取りこぼし」と「CI の仕組みの故障」を終了コードで見分けられるようにするためである。XML が 1 つも無い成果物（全シャードが空）は、一覧が 1 件以上なので `ran=0` で検査の失敗（1）になる。

### 分岐の条件と結果

`assign_files` が重さを決めるときの分岐は次のとおりである。

| 今回収集したファイルのうち表に有効な秒があるもの | 結果 |
| --- | --- |
| 無い（表が空か無い・全ファイルの秒が 0 以下） | どのファイルも重さ 1（ファイルの数で均等に分ける） |
| 一部のファイルにある | ある分はその秒。無いファイルは、ある分の秒の中央値（`median_high`） |
| すべてのファイルにある | すべてその秒 |

割り当ての手順は次のとおりである。

1. 重さの降順・同じ重さならファイル名の辞書順に並べる
2. 先頭から、合計がいちばん小さいシャードへ入れる。合計が同じなら番号の小さい方
3. 入れたシャードの合計へ、そのファイルの重さを足す

- 繰り返しの終わる条件: ファイルをすべて入れ終えたとき
- 計算量の注意: ファイル数を F・シャードの数を S として `O(F log F + F·S)`。F が数万でも S は数十なので、割り当ては 1 秒を超えない見込みである。各シャードのジョブが同じ関数を独立に呼ぶので、1 回の呼び出しを速く保つ

`cmd_check` の出力は次のとおりである。

| 総件数と合計 | 標準出力 | 標準エラー | 終了コード |
| --- | --- | --- | --- |
| 一致（`diff=0`） | `collected=<N> ran=<M> diff=0` | 無し | 0 |
| 違う | 同じ形で `diff` に差（負にもなる） | ファイルごとに `<ファイル>: collected=<a> ran=<b>` を辞書順に最大 20 行。超えるときは最後に `... ほか <k> ファイル` | 1 |

ファイルごとの数が違っても総件数と合計が同じなら、一致として 0 を返す（設計書のコントラクトは総件数と合計の比較である）。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `EXIT_OK`・`EXIT_CHECK_FAILED`・`EXIT_INPUT_ERROR` | 定数 | `shard.py` の先頭 | 0・1・2 |
| `MAX_DIFF_LINES` | 定数 | `shard.py` の先頭 | 20 |
| `DEFAULT_WEIGHT` | 定数 | `shard.py` の先頭 | 1.0（表が使えないときの重さ） |
| `SECONDS_DIGITS` | 定数 | `shard.py` の先頭 | 3（表に書く秒の小数の桁） |
| `UNKNOWN_FILE` | 定数 | `shard.py` の先頭 | `(ファイル不明)` |
| `TABLE_SUMMARY` | 定数 | `shard.py` の先頭 | 表の `summary` に書く固定の 1 文（読む側は使わない） |

**同じ事実を 2 か所に持たない。** 終了コードと上限の数は、`shard.py` の先頭の定数だけが持つ。参照文書は定数の値を写さず、「失敗の形」の表を実行して得た出力で示す。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 各シャードの `assign` | 一覧 `collected.txt`・実測秒の表（どちらも読むだけ） | 取らない（読み取りだけで、各ジョブが別のランナーで動く） | 同じ入力なら同じ出力（受け入れ条件 6）。中断しても再実行できる |
| 開発者が打つ `seconds` | `--out` の表 | 同じディレクトリの一時ファイルへ書いてから `os.replace` する。同時に 2 つ打つことは想定しない | 同じ成果物からは同じ表ができる。中断した場合は表が変更前のまま残る |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `cmd_assign` | 持ち分のファイル名（1 行に 1 つ） | 標準出力 | 秒の表の中身 |
| `cmd_seconds` | `files=<N> seconds=<合計の秒（小数 1 桁）>` | 標準出力。警告と失敗は標準エラー | 無し |
| `cmd_check` | 上の「`cmd_check` の出力」 | 標準出力・標準エラー | テストの項目名（ファイル名までにする。項目名には引数の値が入りうる） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `assign_files` | `scripts/pytest_shard.py` の `assign_files` | `grep -rn "def assign_files" scripts plugins` | 規則は同じ。ただし `scripts/` は利用先へ配られず import できないので、同じ規則を写して書く。重さの決め方の 2 点（0 以下を除く・中央値の元になるファイル）を詳細設計で決めた |
| `read_junit`・`case_file`・`file_of_classname`・`seconds_by_file` | `scripts/pytest_shard.py` の `_junit_seconds`・`_file_of` | `grep -rn 'iter("testcase")' scripts plugins` | `classname` を実在するファイルへ戻す考え方を写す。成果物の名前でルートを切り替える処理は使わず、`--root` の 1 つにする。`file` 属性を先に見る処理と件数を数える処理は新規 |
| `read_junit`・`seconds_by_file`・`count_by_file` | `scripts/ci_test_durations.py` の JUnit の読み | 同じ検索 | 項目ごとの秒を集める関数で、今回はファイルごとの合計と件数が必要で、用途が違う。使わない |
| `assign_files`・`seconds_by_file` | pytest-split・pytest-shard | 設計書の「外部の調査」（LIB1・LIB2） | 使わない。理由は決定 2 |
| 中央値・一時ファイル | 標準ライブラリ `statistics.median_high`・`os.replace` | 実行して確かめた（`median_high([1,2,3,4])` は `3`、`median_high([1,2,3])` は `2`） | 使う |
| `main`・`build_parser`・`read_collected`・`read_seconds`・`count_by_file`・`cmd_*` | 同じ役割の既存の関数 | 上の検索で見つからなかった | 新規に書く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `assign_files` | 同じ入力で 2 回呼んで同じ割り当て。全ファイルがちょうど 1 つのシャードに入る（受け入れ条件 6）。表に無いファイルは中央値の重さで入る（7） | ファイルの数がシャードの数より少ない。全ファイルの重さが同じ（同点は番号の小さい方）。表が空 | 秒が 0 のファイルばかりの表で、全ファイルがシャード 0 へ集まらない |
| `cmd_assign` | 持ち分が辞書順に 1 行ずつ出る。`--seconds` を省いても割り当てが成り立つ | 持ち分が空のシャードは出力なしで 0（10）。`--seconds` のファイルが無い・`seconds` が空 | `--total 0`・`--index` が範囲外・一覧が空・`--seconds` が壊れた JSON は 2 |
| `read_collected` | ファイルごとの項目数。`::` の無い行（要約行）は数えない | 項目が 1 件だけ | ファイルが無い・項目が 0 件 |
| `read_seconds` | 秒の表を読む | `seconds` のキーが無い・空・値が 0 や負 | JSON が壊れている・`seconds` が配列・値が文字列 |
| `read_junit`・`case_file`・`file_of_classname` | `file` 属性があればそれを使う。無ければ `classname` を実在するファイルへ戻す | `testsuites` の下に `testsuite` が並ぶ形。クラスの入れ子（`a.b.test_x.TestY.TestZ`） | 読めない XML はメッセージで返る。実在しないファイルは `None` |
| `cmd_seconds` | 実際に走らせた JUnit XML から表ができ、`files=`・`seconds=` が出る（5） | ファイルを割り出せない `testcase` が混ざる（警告つきで 0） | 読めない XML が 1 つ・`testcase` が 0 件は 1 で、既存の表が変わらない。`--out` へ書けないときは 2 |
| `cmd_check` | 一致で 0 と `diff=0`（8）。表に無い新しいファイルを足しても一致する（9a） | 空のシャード（XML が無い）が混ざっても一致する（10） | シャードが持ち分を走らせないと 1 で、`collected`・`ran`・`diff` とずれたファイルが出る（9b・8）。XML が壊れている・ディレクトリが無いは 2 |
| `main` | 3 つのサブコマンドを呼び分ける | 引数なしは 2 | 未知のサブコマンドは 2 |

## ワークフローのテンプレート 2 本

満たす決定: 決定 4・5・6・7・8・9・10、受け入れ条件 1・2・4・8・9・10・11・12・13

分け方の理由:

- **2 本のテンプレートで、plan・test・ci-test の 3 ジョブの定義を同じにする。** コピーして使う 1 本だけで完結させ、再利用できるワークフローへは切り出さない（設計書の「構成要素」の下の段落）。2 本で違うのは、test ジョブが DB とキャッシュを立てる手順だけである（services の形は `services:`、compose の形は手順の `docker compose up --wait`）
- **`services:` の `image` には `env` を使えない。** GitHub Actions の文脈の使える範囲の表で確かめた。`jobs.<job_id>.services` で使えるのは `github, needs, strategy, matrix, vars, inputs` で、`env` を含まない。そのため services の形の DB とキャッシュのイメージは `services:` の中に直接書き、「書き換える所」のコメントを付ける。設計書の非機能の表の「イメージの名前は `env` の 1 つ」は、次の 2 つに当たる。compose の形（利用先の定義ファイルの 1 か所）と、移行済みイメージの例の `env` である。services の形のイメージは `services:` の 1 か所である
- **test ジョブは `fail-fast: false`。** 1 つのシャードが落ちても残りを最後まで走らせ、全シャードの JUnit XML を成果物に残す（落ちたテストを `ndf ci watch` が成果物から読める）。ci-test ジョブは、どれかが失敗なら件数の突き合わせまで進まずに落ちる

テンプレートの先頭の `env` と、書き換える所のコメントの付け方は次のとおりである。

| 項目 | 置き方 |
| --- | --- |
| `name` | `test`（ワークフローの名前。必須のチェックの名前にはならない） |
| `on` | `pull_request`（書き換える所のコメントを付ける） |
| `permissions` | `contents: read`（ワークフロー全体）。ジョブごとに足さない |
| `env.SHARD_TOTAL` | `"6"`。シャードの数の唯一の保存先 |
| `env.PYTEST_ADDOPTS` | 選択条件（`-m "not slow"` など）。pytest が空白と引用符を解釈して読む環境変数なので、収集と実行の両方に同じ値が渡る（受け入れ条件 9 の「選択条件は plan と test で同じ」）。pytest 以外を使う利用先は、収集と実行のコマンドへ同じ条件を渡すように書き換える |
| 書き換える所 | 依存のインストールの手順・テストの収集と実行のコマンド・DB とキャッシュのイメージとポート・接続の設定。各所に `# 書き換える所:` で始まるコメントを付ける |

### ジョブの仕様

| ジョブ | needs・if | 手順（上から順） | 出力と成果物 |
| --- | --- | --- | --- |
| `plan` | なし | 1. チェックアウト 2. 依存のインストール（書き換える所）3. テストの収集 `python -m pytest --collect-only -q > collected.txt` 4. `collected` を成果物にする 5. シャードの番号の一覧を作る `jq -nc --argjson n "$SHARD_TOTAL" '[range($n)]'` を `shards` へ出す | 出力 `shards`（JSON の配列。`[0,1,2]` の形）。成果物 `collected` |
| `test`（表示名 `test (<番号>)`） | `needs: plan`。`strategy.fail-fast: false`・`matrix.shard: ${{ fromJSON(needs.plan.outputs.shards) }}` | 1. チェックアウト 2. 依存のインストール（書き換える所）3. DB とキャッシュを立てる（services の形はジョブの `services:`、compose の形は手順 `docker compose up -d --wait`）4. `collected` を取得 5. `python3 .github/ci-test-shard.py assign --collected collected.txt --total "$SHARD_TOTAL" --index "$SHARD" --seconds .github/ci-test-seconds.json > shard-files.txt`（`id: assign`）6. 持ち分が空でなければ、`mapfile -t files < shard-files.txt` で配列に読み、`python -m pytest "${files[@]}" --junitxml="junit-$SHARD/junit.xml"` を走らせる（空なら手順 6 と 7 を `if` で飛ばす）7. `junit-$SHARD` を成果物にする（`if: always() && steps.assign.outputs.run == 'true'`・`if-no-files-found: ignore`。テストが失敗しても、持ち分があれば XML を残す） | 成果物 `junit-<番号>`（持ち分が空のシャードは作らない） |
| `ci-test` | `needs: [plan, test]`・`if: always()` | 1. 結果を確かめる（下の注）2. チェックアウト 3. `collected` を取得 4. `junit-*` を `pattern: junit-*` で `junit/` の下へ取得 5. `python3 .github/ci-test-shard.py check --collected collected.txt --junit junit` | 必須のチェックの結果 |

- 手順 1（結果を確かめる）: `PLAN_RESULT: ${{ needs.plan.result }}`・`TEST_RESULT: ${{ needs.test.result }}` を `env` で受ける。どちらかが `success` でなければ、エラーメッセージを出して終了コード 1 で終える。`${{ }}` をスクリプトの本文へ埋め込まない
- 持ち分が空かの判定: `[ -s shard-files.txt ]` の結果を、`$GITHUB_OUTPUT` の `run=true` か `run=false` へ書く。後の手順は `if: steps.assign.outputs.run == 'true'` で受ける
- シャードの番号は `env: SHARD: ${{ matrix.shard }}` で受け、スクリプトの本文へ `${{ }}` を埋め込まない
- DB の接続設定: ユーザー名・パスワード・DB 名はテンプレートの中の作り物の値にし、`DB_HOST`・`DB_PORT` は `env` に書く。テストは、実際の接続先を期待値（サービス名・ポート）と比べて、CI のサービスであることを確かめる（`external-dependencies.md` の条件 (b)）。期待値は接続の設定とは別に取る。services の形ではテストのコードの定数で、compose の形では compose の定義から読むか同じく定数で取る

### 2 つの形の違い

| 項目 | services の形（`ndf-ci-test-services.yml`） | compose の形（`ndf-ci-test-compose.yml`） |
| --- | --- | --- |
| DB とキャッシュを立てる所 | test ジョブの `services:`（`postgres`・`redis`）。ポートは `5432:5432`・`6379:6379` のように固定し、`options` に `--health-cmd` を書く | test ジョブの手順 `docker compose -f <利用先の compose のファイル> up -d --wait <サービス名>`。ポートは利用先の compose の定義で固定する |
| 利用先が書き換える所 | イメージ名・ヘルスチェック・ポート | compose のファイル名・サービス名（イメージは利用先の定義が持つ） |
| 後始末 | ジョブの終了とともにコンテナが消える | ジョブの終了とともにランナーごと消えるので `down` は書かない |

分岐の理由: 決定 8 の軸の表。待ち方が違うのは、`services:` は GitHub が `--health-cmd` で待ち、compose は `--wait` で待つためである。`up --wait` の動作は、実装のステップでローカルの `docker compose` に打って確かめてから書く（設計書の「未確認のまま残ること」）。

### 異常系の処理（テンプレート）

| ジョブ | 失敗 | 扱い | 利用者に見える結果 |
| --- | --- | --- | --- |
| `plan` | 収集が失敗か 0 件（pytest は終了コード 5） | ジョブが落ちる | `plan` が `failure`。`test` は `skipped`。`ci-test` が落ちる |
| `test` | `assign` が 2 | ジョブが落ちる | そのシャードが `failure`。`ci-test` が落ちる |
| `test` | 持ち分が空 | テストを呼ばずに成功で終える（決定 7） | そのシャードは `success`・成果物なし |
| `test` | テストが失敗 | `junit-<番号>` を成果物に残してから失敗で終える | `ci-test` が落ちる |
| `ci-test` | `plan` か `test` が `success` でない（`failure`・`cancelled`・`skipped`） | 件数の突き合わせへ進まず落ちる（決定 5） | 必須のチェックが失敗 |
| `ci-test` | `check` が 1 | 落ちる | 標準出力の `collected=N ran=M diff=D` と、ずれたファイル |

## 参照文書 3 本と SKILL.md

満たす決定: 決定 1・8・10・11・12、受け入れ条件 3・4・5・9・11・14〜20

分け方の理由: 決定 1。設計書の「構成要素」の表の責務どおりに、エントリポイント（形の選び方・設定との関係・時間の目標）、シャード分けの型、移行済みイメージの 3 本に分ける。1 本あたり 500 行以下にする（`check-doc-line-limit`）。コマンドと出力は、書く前に実際に走らせて得る（AGENTS.md の DO）。

| 文書 | 節の並び（見出しの語は実装で決めてよい） | 書くこと |
| --- | --- | --- |
| `ci-testing.md` | 1. この文書の使い方 2. 形の選び方 3. 接続先の確かめとの対応 4. 必須のチェックと設定 5. 時間の目標と見直し | 軸 2 つの表と、起動の待ち方・ポートの書き方の行（決定 8）。形ごとに `external-dependencies.md` の表のどの行に当たるか（受け入れ条件 4）。`ci.required_checks`・`test.ci.only`・`test.ci.check`・`test.ci.junit_artifacts` の読み方の表と、設定の JSON の例（決定 12）。目標のファイルの 3 つのキー・測るコマンド・見直しの 6 つの手順（決定 11） |
| `ci-sharding.md` | 1. 全体の流れ 2. 実測秒の表の作り方 3. 割り当ての規則 4. 件数の突き合わせ 5. 取りこぼしの例 6. 変更の種類で CI を省く利用先の足し方 | 3 つのサブコマンドの実行例と出力（実行して得たもの）。受け入れ条件 9 の (a)(b) の 2 つの例。決定 5 のスキップを許す足し方の 1 例 |
| `ci-migrated-db.md` | 1. 作らない形（毎回移行を流す）2. 作り込みの流れ 3. タグの決め方 4. イメージが無いときと権限が無い実行 5. 事前に作る仕組みの例 6. 落とし穴 | 決定 10 の内容。例のワークフロー `ndf-ci-test-warm-db.yml` は文書の中の例で、テンプレートのファイルにしない。落とし穴は、起きる状況と避け方の組で並べる（受け入れ条件 17） |
| `SKILL.md` | 「外部依存」の文の隣に、CI のテストを作る・直すときは `ci-testing.md` を読む、の 1 文。関連の一覧に 3 本のリンク。`description` の括弧にキーワード「CI のテスト」 | 文言の検査はしない。`python3 scripts/check-skill-frontmatter.py` が通る |

異常系の処理: 参照文書に載せるコマンドは、書く前に実行して出力を確かめる。実行できなかったコマンドは載せず、確かめられなかったことを該当の節へ書く。

## external-dependencies.md

満たす決定: 決定 9、受け入れ条件 4

分け方の理由: 決定 9。新しい行を足さず、既存の「CI のサービス」の行と (b) の文を直す。同じ条件を 2 か所に持たないためである。

変える箇所は 4 つである。

| 箇所 | 今の文 | 変えた後 |
| --- | --- | --- |
| 表の「CI のサービス」の行（74 行目） | 条件 (a)(b) を両方満たすときだけ認める | 同じ。行の語を「ワークフローが起動するサービス」に合わせる |
| 条件 (b) の指す範囲（80 行目） | 「ワークフローで定義したサービス」 | 「ワークフローが起動するサービス（`services:` か、手順が `docker compose up` で起動する compose の定義のサービス）」 |
| 期待値の取り方（82 行目） | テストのコードの定数か、ワークフローの定義ファイルから読む | compose の定義から読む（`docker compose config --format json`）ことを足す |
| 手元で同じ compose を起動する場合 | 無い | 「CI の実行ではないので『CI のサービス』を満たさない。表の『それ以外』の行の条件を求める」を足す |

- 事前条件: 実装のステップで、`docs/specifications/` に `external-dependencies.md` の条件のコピーがあるかを見る。あれば、同じ変更の中で同じ言い方にそろえる（設計書の「影響と危険」）
- 異常系: 文を直した後、同じ節を読み直す。条件 (a)(b) に触れているほかの記述が、直した後の条件と食い違っていないかを確かめる（条件 (a)(b) は #5454 が置いた）

## テスト

満たす決定: 決定 2・3・4・5・6・7・8、受け入れ条件 1・2・5〜13・21・22

分け方の理由: `shard.py` の振る舞いと、テンプレートの構造は、どちらも文言ではなく値と構造で確かめる（AGENTS.md の DON'T「`.md` の文言を照合するテストを書かない」）。テンプレートは動かさず、YAML として読むだけにする。実機の確かめは決定 13 の使い捨てのワークフローで行い、テストには含めない。

### ファイルと関数の仕様

| ファイル | 読み込み方 | 役割 |
| --- | --- | --- |
| `test_ci_shard.py` | `importlib.util.spec_from_file_location` で `shard.py` をファイルのパスから読む（`assets/` はパッケージではないため） | 入力のファイルは `tmp_path` に作る。JUnit XML は、実際に走らせたテストの出力から取った小さな固定のサンプルをテストの中の文字列で持つ |
| `test_ci_test_workflows.py` | `ruamel.yaml.YAML(typ="safe")`（`test_release_workflows.py` と同じ。`on` のキーは文字列の `"on"` になる） | 2 つのテンプレートを読む |

### 単体テストの観点（テンプレート）

| 観点 | 正常 | 壊したときに落ちるべきこと |
| --- | --- | --- |
| ジョブの形 | 2 本とも `plan`・`test`・`ci-test` の 3 ジョブ。`test` は `needs: plan` を持ち、`matrix.shard` を `fromJSON` で受ける | ジョブを足す・消す・`fromJSON` を外す |
| 必須のチェック | 必須のチェックになる `ci-test` ジョブの `name` が `ci-test`、`test` の表示名が `ci-test` でない（受け入れ条件 11・12） | `test` の `name` を `ci-test` にする |
| シャードの数 | `env.SHARD_TOTAL` の 1 か所にあり、ワークフローの本文のほかの場所（matrix の並びなど）にシャードの数の 6 を値として書いていない | matrix の並びに数を直接書く |
| 集約ジョブ | `ci-test` が `if: always()` で、`needs.plan.result`・`needs.test.result` が `success` でなければ落ちる手順を持つ（13） | `if: always()` を外す・`skipped` を成功にする |
| DB とキャッシュ | services の形は `services` に DB とキャッシュを持ち、ポートが `5432:5432` のように固定の対。compose の形は `docker compose` で `--wait` を付けて立てる手順を持つ（1・2） | ポートを `5432/tcp` に変える・サービスを消す・compose の手順を消す |
| 2 本の同じ部分 | `plan` と `ci-test` の定義が 2 本で同じ | 片方の `plan` だけを直す |
| 権限 | `permissions` が `contents: read` | 書き込みの権限を足す |
| 配っている 2 つのワークフロー | `ndf-release.yml`・`ndf-release-queue-check.yml` が変更の前と同じ（22）。実装の最後に `git diff main -- <2 本のパス>` が空であることで確かめ、テストには足さない | 2 本のどちらかを直すと差分が出る |
