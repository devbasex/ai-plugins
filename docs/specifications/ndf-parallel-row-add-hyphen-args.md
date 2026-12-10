# ndf lanes row add: ハイフンで始まる値を含む複数の引数を、行の引数として欠けずに記録する

この文書は、`ndf lanes row add` の `--args` の受け方を決める。`--args` は書くたびに値を足し（argparse の `action="extend"`）、ハイフンで始まる値は `--args=<値>` の形で 1 つずつ重ねて渡す。この文書は、その仕様と、そう決めた理由を残す（#5055）。

| 何を読むか | 正本 |
| --- | --- |
| `--args` の渡し方 | `ndf lanes row add --help` と、そこから作る引数の表 `plugins/ndf/docs/contracts/commands.md` |
| 並列開発計画の JSON の `args` | `plugins/ndf/contracts/workflow/parallel-plan.schema.json` |

## 概要

**例: `--disable` と `--carry` の両方を持つ行をコマンドから足す。**

```bash
ndf lanes row add <計画> <レーン> --issues 5055 \
  --args=--disable --args=要求と受け入れ条件=r1で済んだ \
  --args=--carry --args=sprint:2cea9b46d998:p9-le2e-r1-9dbdb9f74be2 \
  --reason <理由>
```

行の入力の `args` は `["--disable", "要求と受け入れ条件=r1で済んだ", "--carry", "sprint:2cea9b46d998:p9-le2e-r1-9dbdb9f74be2"]` になる。行を始めるとき、`start_commands`（[lane/launch.py](../../plugins/ndf/src/ndf/progress/lane/launch.py)）が同じ順で `ndf progress new` の後ろへ並べる。`--mode` が無ければ既定のモードを足す。

## 用語

| 語 | 意味 |
| --- | --- |
| 行（レーンの行） | レーンが順に進める作業の単位。スプリントか開発ループで、レーンのステートマシンに記録する |
| 行の引数 | 行を始めるときに `ndf progress new` の後ろへ並べる文字列の配列（行の入力の `args`） |

## 背景

以前の `--args` は `nargs="*"` だけで受けていた。この形は、ハイフンで始まる値を次のオプションの始まりとみなして受け取らない。`--args=--disable` なら 1 つは渡せたが、`--args` を 2 回書くと後の値で上書きされた。そのため、`--disable` と `--carry` の両方を持つ行を足せず、起動の指示から `--disable` が抜けて起動が落ちた。並列開発計画の JSON は `args` を文字列の配列として受け、ハイフンで始まる値も持てるのに、コマンドの受け口の引数の定義だけがそれより狭い値しか受けなかった。

- **`action="extend"` と `--args=<値>` を選んだ。** 標準ライブラリの argparse だけで、Python 3.11〜3.14 のどれでも同じ配列になることを、2026-12-07 に 3.11.18 と 3.14.4 で実行して確かめた。NDF は Python 3.11 以上で動く（`plugins/ndf/pyproject.toml` の `requires-python`）ので、どの対応バージョンでも同じに働く必要がある（MVV の Value 4）
- **`--` の後ろで受ける形は採らなかった。** POSIX のユーティリティの引数の書き方（Guideline 10）は最初の `--` の後ろをオペランドとして扱う。しかし、argparse の位置引数で `--` の後ろを受ける形は、3.12 以上では受けられるが、3.11 では「unrecognized arguments」（終了コード 2）で断られる（3.11.18・3.12.16・3.13.18・3.14.4 で実測）
- **1 つの文字列で受けて分ける形は採らなかった。** 理由の文を含む値（`要求と受け入れ条件=r1で済んだ`）は空白や引用符を含み得るので、呼ぶ側がシェルの引用の中に入れ子の引用を書くことになる。引数の表にも配列として現れない
- **解析の前に自前で `--` で分ける形は採らなかった。** 引数の定義の外で値を受けるため、`ndf check --write-spec` が作る引数の表に現れない

## 対象範囲

| 含む | 含まない |
| --- | --- |
| `ndf lanes row add` の `--args` の受け方と説明 | 行の引数の記録の形（文字列の配列）と、行を始めるときの並べ方（変わらない） |
| | 行の引数だけで起動が成り立つかの検査（`ndf progress new` が起動のときに検査する） |

## 仕様

| 項目 | 内容 |
| --- | --- |
| 書式 | `ndf lanes row add <計画> <レーン> --issues <番号>... [--index <位置>] [--args <値>...] --reason <理由>` |
| `--args` の定義 | `nargs="*"`・`action="extend"`・`default=[]`（[plan/cli_parser.py](../../plugins/ndf/src/ndf/progress/plan/cli_parser.py) の `arg_args`） |
| 複数回書いたとき | 渡した順につながる |
| ハイフンで始まる値 | `--args=<値>` の形で 1 つずつ渡す |
| `--args a b` | `["a", "b"]` を記録する |
| `--args` を省く | `[]` を記録する |
| 成功 | `ok`・`metrics.row`。行の入力の `args` に渡した順の配列を記録する |
| 失敗 | `=` を付けずにハイフンで始まる値を並べると、argparse が「unrecognized arguments」（終了コード 2）で断り、行を足さない |

`default=[]` のまま `action="extend"` にしても、既定値のリストは書き換わらない。argparse は値をつなぐ前に既定値の写しを作る（3.11.18・3.14.4 で 2026-12-07 に実測）。

渡し方の説明は引数の定義の `help` に書き、`ndf check --write-spec` で引数の表（`commands.md`）を作る。手順書（`sprint-plan.md`・`parallel.md`）には写さない。

## テスト観点

| 観点 | テスト |
| --- | --- |
| `--args=--disable --args=<工程>=<理由> --args=--carry --args=<ID>` の `row add` が `ok` を返し、行の `args` が 4 つの値を渡した順に持つ | `plugins/ndf/tests/progress/test_plan_lane_add.py` |
| その行を始めるコマンドの並びで、`ndf progress new` の後ろに同じ 4 つの値が同じ順で並ぶ | `test_plan_lane_add.py` |
| `--args a b` が `["a", "b"]`、省くと `[]` を記録する | `test_plan_lane_add.py` |
| 行の引数に `--mode` が無ければ、起動の指示に既定のモードが足される | `test_plan_lane_add.py` |
| `--help` と引数の表の `--args` の行に、ハイフンで始まる値の渡し方がある | 表示と表を読んで確かめる（文言を照合するテストは書かない） |

## 関連リンク

- Issue: https://github.com/devbasex/ai-plugins/issues/5055
- Pull Request: https://github.com/devbasex/ai-plugins/pull/5531
- POSIX（IEEE Std 1003.1-2024）のユーティリティの引数の書き方: https://pubs.opengroup.org/onlinepubs/9799919799/basedefs/V1_chap12.html
