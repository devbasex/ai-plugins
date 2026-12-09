# ndf lanes row add: ハイフンで始まる値を含む複数の引数を、行の引数として欠けずに記録できる（#5055）

これまで、`ndf lanes row add` の `--args` は、ハイフンで始まる値を `--args=<値>` の形で 1 つしか渡せなかった。`--args` を 2 回書くと後の値で上書きされるので、`--disable` と `--carry` の両方を持つ行をコマンドから足せなかった（[要求仕様](requirements.md)）。この設計では、`--args` を値を足し続ける形（argparse の `action="extend"`）にし、ハイフンで始まる値は `--args=<値>` の形で 1 つずつ重ねて渡せるようにする。渡し方はコマンドの説明と引数の表に書く。`--` の後ろで受ける形を採らなかった理由は決定の記録に、Python のバージョンごとの実測は末尾の外部の調査にある。

この文書では、次の語をこの意味で使う。

| 語 | 意味 |
| --- | --- |
| レーン | 並列開発計画の下で、1 つの中継のラッパー（`ndf relay spawn` が起動し、conductor の会話を動かし続けるプロセス）の中の conductor（開発を進める AI）が進める開発の流れ |
| 行（レーンの行） | レーンが順に進める作業の単位。各行はスプリントか開発ループで、レーンのステートマシンに記録する。入力やファイルの 1 行のことではない |
| 行の引数 | 行を始めるときに `ndf progress new` の後ろへ並べる文字列の配列（行の入力の `args`） |
| 耐久ワークフロー | 計画を進め、レーンの conductor を中継のラッパーで起動・起動し直す処理（`ndf lanes run`）。落ちた後も計画の記録から続ける |
| MVV の Value | このリポジトリの判断基準（プロジェクトの MVV。バージョン 11。本文は [.ndf/mvv.md](../../.ndf/mvv.md)）の Value の番号と文。決定の記録の「根拠」で引く |

## 今の姿

要求仕様書（[issue-5055-requirements.md](requirements.md)。要求の正本）が、行 r2 の起動の指示から `--disable` が抜けて起動が落ちた事象を示している。この文書は、`--args` の受け方をどう変えるかだけを書く。

```mermaid
graph TD
    CLI[ndf lanes row add<br/>--args 値...] --> AP{argparse<br/>nargs='*'}
    AP -->|ハイフンで始まらない値| ARGS[args: 文字列の配列]
    AP -->|ハイフンで始まる値| ERR[unrecognized arguments<br/>終了コード 2]
    ARGS --> ADD[lane.add_row<br/>行の引数を記録]
    ADD --> SC[start_commands<br/>progress new の後ろへ並べる]
```

- 引数の定義 `_arg_args`（[plan/cli.py](../../plugins/ndf/src/ndf/progress/plan/cli.py)）は `--args` を `nargs="*"` で受ける。この形は、ハイフンで始まる値を次のオプションの始まりとみなして受け取らない
- 受け取った値は、`_row_add` が行の入力の `args`（文字列の配列）として記録する。行を始めるときは、`start_commands`（[lane/launch.py](../../plugins/ndf/src/ndf/progress/lane/launch.py)）が `ndf progress new` の後ろへそのまま並べる。`--mode` が無ければ既定のモードを足す
- 並列開発計画の JSON は `args` を文字列の配列で書け（[parallel-plan.schema.json](../../plugins/ndf/contracts/workflow/parallel-plan.schema.json)）、ハイフンで始まる値も持てる
- **根本原因**: 並列開発計画の JSON は `args` を文字列の配列として受けるのに、コマンドの受け口の引数の定義だけがそれより狭い値しか受けない
- 今の `--args=--disable` の形は 1 つの値なら渡せるが、`--args` を 2 回書くと後の値で上書きされ、2 つ以上は渡せない

## 文脈と制約

- 行の引数の記録の形（文字列の配列）と、行を始めるときの並べ方は変えない（要求仕様の「データ」）
- `--args a b`（ハイフンで始まらない値だけ）は `["a", "b"]`、`--args` を省いたときは `[]` を記録する（受け入れ条件 4）
- NDF は Python 3.11 以上で動く（[pyproject.toml](../../plugins/ndf/pyproject.toml) の `requires-python = ">=3.11"`）。受け方はどの対応バージョンでも同じに働く必要がある
- 引数の表（[commands.md](../../plugins/ndf/docs/contracts/commands.md)）は引数の定義から `ndf check --write-spec` が作る。説明は引数の定義の `help` に書く
- 行の引数だけで起動が成り立つかは検査しない（`ndf progress new` が起動のときに検査する。要求仕様の「含まない」）

## 解き方の全体像

この設計では、`--args` が書かれるたびに値を足し、ハイフンで始まる値は `=` でつないだ 1 語で渡す。

```mermaid
graph TD
    CLI[ndf lanes row add<br/>--args=--disable --args=要求=r1<br/>--args=--carry --args=sprint:...] --> AP[argparse<br/>action='extend']
    AP --> ARGS[args: 渡した順の配列]
    ARGS --> ADD[lane.add_row]
    ADD --> SC[start_commands<br/>progress new の後ろへ同じ順で]
```

この設計では、次のようにする。

- `--args` は `nargs="*"` のまま `action="extend"` にする。`--args a b` は今と同じ `["a", "b"]`、省けば `[]`、複数回書けば渡した順につながる
- ハイフンで始まる値は `--args=<値>` と書く。例: `--args=--disable --args=要求と受け入れ条件=r1で済んだ --args=--carry --args=sprint:2cea9b46d998:p9-le2e-r1-9dbdb9f74be2`
- `--args` の `help` に渡し方と例を書き、`ndf check --write-spec` で引数の表を作り直す
- 行の引数を記録する形、行を始めるときのコマンドの組み立て、並列開発計画の JSON から作る行は変わらない

## 入出力のコントラクト

| 項目 | 内容 |
| --- | --- |
| 名前 | `ndf lanes row add <計画> <レーン> --issues <番号>... [--index <位置>] [--args <値>...] --reason <理由>` |
| 入力（変える） | `--args`（文字列の配列・任意）。複数回書くと渡した順につながる。ハイフンで始まる値は `--args=<値>` の形で 1 つずつ渡す |
| 出力 | 今と同じ（`ok`・`metrics.row`）。行の入力の `args` に渡した順の配列を記録する |
| 失敗の形 | 今と同じ。`=` を付けずにハイフンで始まる値を並べると、argparse が「unrecognized arguments」（終了コード 2）で断り、行を足さない |
| 互換性 | `--args a b` と省略は同じ値を記録する。`--args` を 2 回書いたとき、後の値で上書きされていたのが、つながるようになる（2 回書く呼び出しは手順書に無い） |

## 決定の記録

### 決定 1: どの対応バージョンの Python でも同じに受けるため、`--args` を値を足し続ける形にし、ハイフンで始まる値は `=` で渡す

- 質問: ハイフンで始まる値を含む複数の値を、`row add` がどの形で受けるか
- 選んだ案: `--args` を `nargs="*"`・`action="extend"` にし、ハイフンで始まる値は `--args=<値>` で 1 つずつ重ねる
- 理由: 標準ライブラリの argparse だけで、Python 3.11〜3.14 のどれでも同じ配列になることを実測で確かめた（外部の調査の LIB1・LIB2）。`--args a b` と省略の値も変わらない
- 採らなかった案: `--` の後ろの値を行の引数として受ける位置引数を足す（Python 3.12 以上では受けられる。3.11 では `--` の後ろが「unrecognized arguments」で断られる。NDF は 3.11 を許しており、利用者の環境で落ちる。LIB2）
- 採らなかった案: 1 つの引用した文字列で受け、空白で分ける。値を 1 つの文字列にまとめると、呼び出す側のシェルの引用の中に、NDF が分けるための引用を入れ子で書くことになる。`=` 自体はシェルの特別な文字ではないが、`=` の右に理由の文を書く値（`要求と受け入れ条件=r1で済んだ`）は空白や引用符を含み得るので、2 段の引用を正しく書かないと値が割れる。`shlex.split` で分ければ分け方は標準ライブラリに任せられるが、入れ子の引用を書く負担は呼び出す側に残る。さらに、行の引数が引数の定義では 1 つの文字列になり、引数の表に配列として現れない
- 採らなかった案: 引数の解析の前に `--` で引数の並びを自前で分ける（引数の定義の外で値を受けるため、`ndf check --write-spec` が作る引数の表に現れない。説明を手書きの表へ別に持つことになる）
- 代償: ハイフンで始まる値は 1 つずつ `--args=` を付けて書くので、コマンドが長くなる
- 作り方: ライブラリやサービスを使う（既に使っている標準ライブラリ argparse の設定を変えるだけで、新しい依存は足さない。比べた候補も argparse の 2 つの受け方と標準の 1 つである）
- 比べた候補: LIB1 / LIB2 / STD1
- 根拠: Value 4・Value 13（MVV バージョン 11）。Value 4「どのプロジェクトでもそのまま使える」に当たる。NDF が許す Python 3.11 の環境のプロジェクトでも同じ受け方で動く形を選んだ（`--` の後ろで受ける形は 3.11 で落ちる）。Value 13「確かめたことだけが済んだとされる」の「手順やコードに書くコマンドは、書く前に実行して確かめられる」に当たる。受け方を各バージョンで実行して確かめてから選んだ（LIB1・LIB2）

## 影響と危険

- **働く範囲**: 並列開発計画を使う、利用先のどのリポジトリでも働く（NDF のコマンドの引数の受け方が変わる）
- **プロジェクトごとに違うもの**: 無い
- **当たるモード**: 並列開発計画のレーンで動く、すべてのモード
- 手順書: 行を足す手順（[sprint-plan.md](../../plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md)・[parallel.md](../../plugins/ndf/skills/development-workflow/references/parallel.md)）は `--args` の渡し方を書いていない。この設計では、渡し方の正本を `--help` と引数の表に置き、手順書には写さない
- 同じファイルを触る別の変更: #4558 の設計が同じ [plan/cli.py](../../plugins/ndf/src/ndf/progress/plan/cli.py) の `row end`・`row resumed` の受け口を変える。同じファイルでも、変える関数は重ならない

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | `--args=--disable --args=<工程>=<理由> --args=--carry --args=<ID>` の `row add` が `ok` を返し、行の `args` がその 4 つの値を渡した順に持つ | `action="extend"` を外す（最後の 1 つだけ残る） |
| 2 | 条件 1 の行を始めるコマンドの並びで、`ndf progress new` の後ろに同じ 4 つの値が同じ順で並ぶ | 行の引数を並べ替える・`--mode` を値の間に挟む |
| 3 | `ndf lanes row add --help` の `--args` の説明と引数の表の `--args` の行に、ハイフンで始まる値の渡し方がある | （エンジニアが表示と表を読んで確かめる。文言を照合するテストは書かない） |
| 4 | `--args a b` が `["a", "b"]`、`--args` を省くと `[]` を記録する | 既定値を `None` にする・値を 1 つの文字列にまとめる |
| 5 | 行の引数に `--mode` が無ければ、起動の指示に既定のモードが足される | 既定のモードを足す処理を外す |

## どこを変えるか

詳細設計はこのセクションに畳む。新設する関数 0・シグネチャを変える関数 0 のため。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_arg_args`: これまでは `--args` を `nargs="*"`・`default=[]` で受け、ハイフンで始まる値を断り、2 回書くと後の値で上書きしていた。この設計では `action="extend"` を足し、書いた回数だけ渡した順につなぐ。`nargs="*"` と `default=[]` は変えない。`help` に、ハイフンで始まる値は `--args=<値>` で 1 つずつ渡すことと例（`--args=--disable --args=<工程>=<理由>`）を書く。`=` を付けずにハイフンで始まる値を並べたときは、今と同じく argparse が終了コード 2 で断り、行を足さない | 1 |
| `plugins/ndf/docs/contracts/commands.md` | `ndf check --write-spec` で作り直し、`ndf lanes row add` の `--args` の行に `help` の説明が載る。手で書き換えない | 1 |
| `plugins/ndf/tests/progress/test_plan_lane_add.py` | テスト設計の 1・2・4・5（4 つの値を渡した順に記録すること、行を始めるコマンドの並びで同じ順に並ぶこと、`--args a b` と省略の値、既定のモードの補い） | — |

`default=[]` のまま `action="extend"` にしても、既定値のリストは書き換わらない。argparse は値をつなぐ前に既定値の写しを作るためである。Python 3.11.18・3.14.4 で、`--args=--disable --args a b` の後に既定値のリストが `[]` のままであることを 2026-12-07 に実測した。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5055 | 実装する | — | `plugins/ndf/src/ndf/progress/plan/cli.py::_arg_args`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/tests/progress/test_plan_lane_add.py` |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | コマンドの引数で、オプションの終わりを示す `--` に事実上の標準がある |
| 主要な製品 | 調べない | 引数の受け方は、NDF が使う解析のライブラリの振る舞いで決まり、ほかの製品の解き方は判断を変えない |
| ライブラリとサービス | 調べる | NDF が既に使う argparse が、対応する Python のバージョンでどう受けるかを確かめる |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | POSIX（IEEE Std 1003.1-2024）のユーティリティの引数の書き方の Guideline 10 | 最初の `--` をオプションの終わりの区切りとして受け、後ろの引数はハイフンで始まってもオペランドとして扱う | `--` の後ろで受ける形を候補にした。Python 3.11 の argparse がこの形を位置引数で受けないため採らなかった（決定 1） | https://pubs.opengroup.org/onlinepubs/9799919799/basedefs/V1_chap12.html （2026-12-07） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | argparse の `action="extend"` と `--args=<値>` | Python 3.11.18・3.14.4 の標準ライブラリ | PSF License | 確かめていない | 無し（標準ライブラリ） | 満たす。`--args=--disable --args=要求=r1 --args=--carry --args=sprint:x` → `['--disable', '要求=r1', '--carry', 'sprint:x']`、`--args a b` → `['a', 'b']`、省略 → `[]` を 3.11 と 3.14 の両方で得た | `uv run --no-project --python 3.11 python -` と `--python 3.14` で同じ引数の定義を解析（2026-12-07） |
| LIB2 | argparse の位置引数（`nargs="*"`）で `--` の後ろを受ける | Python 3.11.18・3.12.16・3.13.18・3.14.4 の標準ライブラリ | PSF License | 確かめていない | 無し（標準ライブラリ） | 3.12 以上は満たす（`-- --mode s --disable a=b` → `['--mode', 's', '--disable', 'a=b']`）。3.11 は満たさない（`unrecognized arguments: -- --mode s --disable a=b`、終了コード 2） | `uv run --no-project --python <バージョン> python -` で同じ引数の定義を解析（2026-12-07） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| argparse の `--` の扱いが 3.12 で変わった変更の記録 | 検索の語「Python argparse "--" nargs positional 3.12 changelog gh issue double dash」 | 変更の記録は見つからなかった。振る舞いの違いは LIB2 の実測で確かめた |

調べた量: 候補 3 件・取得の試み 3 回。
