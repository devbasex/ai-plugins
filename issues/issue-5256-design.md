# ndf self: 導入の錠と記録を状態の保存先の外へ置き、入れた直後の最初の起動が退避しないようにする（#5256）

要求仕様書: [issue-5256-requirements.md](./issue-5256-requirements.md)。親の設計: [issue-5214-design.md](./issue-5214-design.md) の「入出力のコントラクト」の `ndf self install` の排他とシェルの設定の行、詳細設計 [issue-5214-design-detail.md](./issue-5214-design-detail.md) の `Place`・`place_of`（コードでは `self_place`）。

## 今の姿

根拠のコードは #5214 のスプリントブランチのコミット fdb134ca0 のものである。

devbase でない環境で `ndf self install` を打つと、次の順で動く。

1. `ndf` のエントリポイントは、`self` を状態の保存先を用意しないサブコマンドとして呼ぶ（`plugins/ndf/src/ndf/cli.py:42-43` の `UNPREPARED`。理由のコメントは「`self` は保存先を使わず、`--dry-run` と `status` が保存先を作り・退避しないようにする」）
2. `self_place` が、錠を `<XDG_STATE_HOME か ~/.local/state>/ndf/self.lock`、導入の記録を同じディレクトリの `self.json` に決める（`plugins/ndf/src/ndf/domains/entry/place.py:108`・`:112`）
3. `_Work.run` が錠の親ディレクトリを `os.makedirs` で作り、錠を取る（`plugins/ndf/src/ndf/domains/entry/cli.py:311-317`）。導入は記録 `self.json` も書く。`format.json` は書かない

この 2 つのファイルの親は、NDF の状態の保存先（`identity.state_dir`。`<NDF_STATE_HOME か XDG_STATE_HOME か ~/.local/state>/ndf`）と同じパスである。続く最初の起動で、エントリポイントは状態の保存先を用意する（`cli.py:174-183` の `_prepare` → `identity.prepare_state_dir`）。

- `format.json` が無く、`format.json` の一時ファイルのほかに何かあれば、10.x の旧い状態と判定する（`plugins/ndf/src/ndf/identity.py:528-541` の `holds_data`・`_is_old`）。0 バイトの `self.lock` 1 つでも真になる
- 判定が真なら、保存先の名前を `ndf.v10-<UTC の日付>` へ変え、新しい保存先に `format.json` を書く（`identity.py:550-570`）

2026-12-05 に一時の HOME で確かめた。状態の保存先に空の `self.lock` だけを置いて `ndf plan --help` を打つと、`self.lock` が `ndf.v10-20261205` へ移り、新しい保存先には `format.json` だけが残った。同じ日にもう 1 度同じ状態から打つと、退避先が既にあるので終了コード 3 で止まった。

退避の 1 行は 2 回出る。退避は 1 回で、同じ 1 回を 2 か所が書く。

- `identity.py:640-642` の `_log_retired` が `log.warning` で書く。NDF はログの出力先を設定していないので、Python の標準の最後の出力先（`logging.lastResort`）が文を標準エラーへそのまま書く
- `cli.py:157-159` の `_print_retired` が、同じ文の形 `RETIRED_LINE` で書く。テストの枠のサブコマンド（`plugins/ndf/src/ndf/testing/command.py:133-135`）も同じ形で書く

devbase では錠が `<DEVBASE_SHELLRC_DIR>/.ndf-self.lock`、記録は無い（`place.py:107`）ので、状態の保存先へ書かず、この事象は起きない。

## 文脈と制約

- 10.x の状態の退避（#3341・#3394）は、判定の規則を変えずに残す。10.x の利用者の状態を失わないためである
- `ndf self` は、利用者の環境（シェルの起動ファイル・uv のツール）を扱う。NDF の状態の形（`format.json` のバージョン）とは寿命が違う。状態の形を上げて保存先を退避し直しても、導入の記録は残っている必要がある
- #5214 はまだリリースしていない。前の場所の `self.lock`・`self.json` を移す処理は要らない
- 普及の前なので後方互換は求めない

## 解き方

devbase でない環境の `ndf self` の錠と記録を、状態の保存先から、`ndf.sh` を置くディレクトリ `<XDG_CONFIG_HOME か ~/.config>/ndf/` へ移す。`ndf self` が devbase でない環境で書くファイルは、uv のツールを除いてすべてこのディレクトリに集まる。devbase で `ndf.sh` と錠を同じシェルの設定のディレクトリに置く形と同じになる。

| ファイル | 今の場所 | 直した後の場所 |
| --- | --- | --- |
| `ndf.sh` | `<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh` | 変えない |
| 錠 `self.lock` | `<XDG_STATE_HOME か ~/.local/state>/ndf/self.lock` | `<XDG_CONFIG_HOME か ~/.config>/ndf/self.lock` |
| 導入の記録 `self.json` | `<XDG_STATE_HOME か ~/.local/state>/ndf/self.json` | `<XDG_CONFIG_HOME か ~/.config>/ndf/self.json` |

あわせて、退避の 1 行は呼び出し元（エントリポイントとテストの枠）だけが書く。`identity._log_retired` は `log.info` へ下げる。ログの出力先を設定した実行では記録に残り、標準エラーには出ない。

状態の保存先を作るのは今までどおり `identity.prepare_state_dir` だけになる。`ndf self` は状態の保存先に触れず、`UNPREPARED` のコメントのとおりの振る舞いになる。

## 入出力のコントラクト

| 項目 | 変更 |
| --- | --- |
| `ndf self install`・`uninstall`・`status` の引数・結果 JSON | 変えない |
| 錠と記録のパス | 「解き方」の表のとおり。devbase は変えない |
| 退避の 1 行 | 文の形 `RETIRED_LINE` は変えない。退避した保存先 1 つにつき 1 行 |
| 状態の保存先の判定 | 変えない |

## 決定の記録

### 決定 1: 導入の記録が状態の形の寿命に巻き込まれないよう、`ndf self` のファイルを `ndf.sh` と同じディレクトリに置く

- **質問**: `ndf self` の錠と記録が、最初の起動に 10.x の旧い状態と判定されないようにするには、どこを直すか
- **選んだ案**: 錠と記録を `<XDG_CONFIG_HOME か ~/.config>/ndf/` へ移す（下の表の「保存先の外へ移す」）
- 比べた 3 つの案と軸:

  | 軸 | 保存先の外へ移す（選んだ案） | 判定から `ndf self` のファイルを除く | 導入が先に状態の保存先を用意する |
  | --- | --- | --- | --- |
  | 状態の保存先を作るのが 1 か所（`prepare_state_dir`）に保たれるか | 保たれる。`ndf self` は状態の保存先に触れない | 保たれない。`ndf self` が `format.json` の無い保存先を作り続け、判定の側で見逃す | 保たれる |
  | 2 つのモジュールで同じ一覧を持たないか | 持たない。状態の保存先のパスを `place.py` が組み立てることも無くなる | 持つ。`identity.py` が `ndf self` のファイル名の一覧を持つ。`identity` は下の層で `entry` を読めないので、名前を 2 か所に書くか、下の層へ移す | 持たない。ただし `place.py` が状態の保存先のパスを `identity` から得るように直す必要がある（今は `XDG_STATE_HOME` だけで組み立て、`NDF_STATE_HOME` を見ない） |
  | `ndf self` が将来ファイルを足しても再発しないか | しない。足すファイルは `Place` の同じディレクトリに置く。状態の保存先を作らないことはテストで縛る | する。足すたびに一覧への追加が要る | 10.x の退避ではしない。状態の形のバージョンを上げて保存先を退避し直すときは、導入の記録も一緒に移る |
  | 足すものの少なさ | `self_place` の 2 つのパスと、テスト | 判定の一覧と、テスト | エントリポイントの外で用意を呼ぶ経路・止まったときの結果 JSON・退避の 1 行の表示を `entry/cli.py` に足し、`place.py` のパスの出どころを替え、テスト |
  | 10.x の本物の旧い状態の退避を壊さないか | 壊さない。最初の起動が今までどおり退避する | 壊す。10.x の保存先の中へ `self.json` を書くので、最初の起動の退避が記録を退避先へ持ち去る | 壊さない。退避は導入の時点へ早まる。10.x のラッパーが動いていると、導入が「旧いラッパーが動いている」で止まる |

- 採らなかった案: 判定から `ndf self` のファイルを除く。10.x の状態がある環境では導入の記録が退避先へ移り、受け入れ条件 3 を満たせない。ファイル名の一覧が 2 つのモジュールに分かれる
- 採らなかった案: 導入が先に状態の保存先を用意する。10.x の状態がある環境でも記録を守れ、「保存先を作るのは用意の処理だけ」の規則にもそろう。採らなかった理由は 3 つある
  1. 導入の記録が、NDF の状態の形の寿命に結び付く。状態の形を上げて保存先を退避し直すと、記録も退避先へ移る
  2. `self` を用意しないサブコマンドに置いた理由（`--dry-run` と `status` が保存先を作らない）を保つため、`install`・`uninstall` の変える経路だけで用意を呼ぶ分岐が要る。用意が止まったときの結果 JSON と退避の 1 行も、エントリポイントの `_prepare` と同じものを `entry/cli.py` に持つことになる
  3. `uninstall` が状態の保存先を新しく作り、10.x の状態を退避することになる。撤去のコマンドが状態を作るのは、利用者の予想と食い違う
- 採らなかった案: `<XDG_STATE_HOME か ~/.local/state>/ndf-self/` に置く。XDG の区分（状態は state）には合うが、`ndf self` のファイルが `ndf.sh` と別の 2 つのディレクトリに分かれる。`ndf.sh` のディレクトリは既に `ndf self` が作って持つので、そこへ集めるほうが探す場所が 1 つで済む
- **代償**: XDG の区分では、錠と記録は設定のディレクトリ（`~/.config`）より状態のディレクトリに合う。`~/.config` をドットファイルとして別のマシンと同期する利用者では、`self.json`（このマシンの起動ファイルのパス）も同期されうる。`ndf.sh` も同じディレクトリにこのマシンのパスを持つので、今と同じ範囲である。撤去は起動ファイルの行をマーカーで確かめてから除くので、別のマシンの記録で利用者の行は消えない
- 根拠: Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）。状態の保存先を作るのは `prepare_state_dir` だけ、という今の規則（`cli.py` のモジュールの説明）を保つ

### 決定 2: 退避の 1 行は、標準エラーを持つ呼び出し元だけが書く

- **質問**: 同じ退避を 2 か所が書くのを、どちらへ寄せるか
- **選んだ案**: エントリポイントの `_print_retired` とテストの枠の `_print_retired` に寄せる。`identity._log_retired` は `log.info` へ下げる
- 理由: 退避した元と先は、結果 JSON の `items` と標準エラーの 1 行の 2 つの形で利用者へ返す契約で、文の形 `RETIRED_LINE` は呼び出し元の側にある（`identity.py:94-95` のコメント「エントリポイントと test-slot が使う」）。退避の途中で名前を変えられずに止まったときも、`IdentityError` が退避した分を持ち、エントリポイントが書く（`cli.py:166-169`）。`prepare_state_dir` を呼ぶほかの 2 か所（`adapters/run_log.py:400`・`adapters/training_cache.py:214`）は、サブコマンドの中でエントリポイントの用意の後に呼ばれ、そこで退避は起きない
- 採らなかった案: `identity` の `log.warning` に寄せ、呼び出し元の表示をやめる。ログの出力先の設定しだいで表示が消え、結果 JSON と標準エラーの 1 行を同じ所で組む今の契約が 2 か所に割れる
- 採らなかった案: `_log_retired` を消す。ログの出力先を設定した実行（テストなど）で退避の記録が追えなくなる。残しても標準エラーには出ない
- 根拠: Value 11（MVV バージョン 11）

## 影響と危険

- **働く範囲**: devbase でない環境で `ndf self` を使う利用者。devbase は変わらない
- **公開インタフェース**: コマンドと結果 JSON は変えない。錠と記録のパスが変わるが、#5214 は未リリースなので、前の場所のファイルを持つ利用者はいない
- **壊れうる箇所**: 錠の親ディレクトリを作る `os.makedirs(parent, mode=0o700)`（`entry/cli.py:314`）は、`~/.config/ndf` を初めて作るときは `0700` で作る。`ndf.sh` は同じ利用者のシェルが読むので、読めなくなることは無い。`ndf.sh` を置く前の確かめ（置く先のディレクトリの ACL を受け継がないか）は、`0700` で作ったディレクトリには ACL が付かないので変わらない
- **シェルが fish の利用者**: 今は `ndf.sh` を置かないので `~/.config/ndf` を作らない。直した後は錠のために `~/.config/ndf` ができ、`self.lock` が 1 つ残る。シェルは `*.sh` 以外を読まない
- **残る不足**: `ndf self` 以外の、状態の保存先を用意しないサブコマンドが将来状態の保存先へ書くと、同じ事象が起きる。今そうしているのは `self` だけで（`UNPREPARED` の要素は `self` の 1 つ）、追加はレビューで見る
- **同時に動く変更**: 単位「案内と検査」（PR #5255）が `identity.py` の旧い保存先の表と `entry/cli.py` を書き換える。この単位はその後に流す（[issue-5256-plan.units.json](./issue-5256-plan.units.json)）

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 設定に依らない（利用者の環境への導入） | devbase でない環境で入れた直後の起動が何も退避しない | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上 | 同上 | 無し |

## 用語

| 用語 | 意味 |
| --- | --- |
| 状態の保存先 | NDF がコンテナごとの状態を置くディレクトリ。`<NDF_STATE_HOME か XDG_STATE_HOME か ~/.local/state>/ndf`（`identity.state_dir`） |
| 用意 | 最初の起動で状態の保存先を確かめ、10.x の旧い状態なら退避し、`format.json` を置く処理（`identity.prepare_state_dir`） |
| 退避 | 10.x の状態を消さずに、保存先の名前を `ndf.v10-<UTC の日付>` へ変えて残すこと |
| 導入の記録 | `ndf self install` が起動ファイルに 1 行を足したことを書く `self.json`。`ndf self uninstall` が読む |
| 錠 | 同時に打った `ndf self install`・`uninstall` どうしを排他するファイル `self.lock` |

## テスト設計

pytest は uv を起動しない。`run_uv` を差し替える今の `test_self_install.py` の手で導入と撤去を打ち、続けてエントリポイント（`ndf.cli.main`）で用意を通るサブコマンドを呼ぶ。

| 縛る振る舞い | どう確かめるか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 入れた直後の最初の起動が退避しない（受け入れ条件 1） | `DEVBASE_SHELLRC_DIR` の無い一時の HOME で `install` を打ち、`<XDG_STATE_HOME>/ndf` が無いことを確かめる。続けて用意を通るサブコマンドを呼び、標準エラーに退避の 1 行が無く、`ndf.v10-` で始まるディレクトリができない。同じテストで `uninstall`・`install`・サブコマンドをもう 1 度呼び、終了コードが 0 | 錠か記録を状態の保存先へ戻す |
| 撤去も状態の保存先を作らない | 何も入れていない一時の HOME で `uninstall` を打ち、`<XDG_STATE_HOME>/ndf` が無い | 錠を状態の保存先へ戻す |
| 10.x の状態は今までどおり退避する（受け入れ条件 2） | `<XDG_STATE_HOME>/ndf/journal.jsonl` を置いて `install` とサブコマンドを打つ。`ndf.v10-<日付>/journal.jsonl` の中身が元と同じ | 判定から中身のある保存先を外す |
| 10.x の状態があっても導入の記録が残る（受け入れ条件 3） | 上と同じ環境で、`SHELL=/bin/zsh`・`ZDOTDIR=<一時>` で `install` → サブコマンド → `ZDOTDIR` を外して `uninstall`。`<一時>/.zshrc` から 1 行が消える。`status` が `ndf.sh` を `present` で返す | 記録を状態の保存先へ戻す |
| 退避の 1 行は 1 回だけ（受け入れ条件 4） | `tests/cli/test_cli.py` の退避のテストで、標準エラーの行のうち `RETIRED_LINE` の文と同じ行の数が 1 | `_log_retired` を `log.warning` に戻す |
| 保存先の決め方 | `self_place` のテストの、devbase でない環境の錠と記録の期待値を `<XDG_CONFIG_HOME>/ndf/` の下へ直す（`test_self_install.py:127`・`:490`、`test_self_safety.py:321`） | パスの組み立てを誤る |

PR では、#5214 の詳細設計の使い捨ての環境（`env -i`）の手順で入れ、`claude --help` を打って退避の 1 行が出ないことを確かめ、その出力を本文に残す（要求仕様書の検証手段）。

## 詳細設計

新設する関数は無く、2 つのファイルの 3 か所を変えるので、この文書に畳む。

| ファイル | 関数・定数 | 責務と変更 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/domains/entry/place.py` | `self_place` | devbase でない環境の錠と記録を、`rc_file` の親（`<XDG_CONFIG_HOME か ~/.config>/ndf`）の `self.lock`・`self.json` にする。状態の保存先のパスを組み立てる行（`:108`）を消す |
| 同上 | モジュールの説明 | devbase でない環境で `ndf self` のファイルを置くディレクトリと、状態の保存先へ書かない理由（最初の起動の用意が 10.x の状態と判定する）を 1 文で書く |
| `plugins/ndf/src/ndf/identity.py` | `_log_retired` | `log.warning` を `log.info` にする。標準エラーの 1 行は呼び出し元が書く |

`entry/cli.py` の `_Work.run` は変えない。錠の親を作る処理は、親のパスが変わってもそのまま使える。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5256 | 実装する | — | `plugins/ndf/src/ndf/domains/entry/place.py`、`plugins/ndf/src/ndf/identity.py`、`plugins/ndf/tests/domains/entry/test_self_install.py`、`plugins/ndf/tests/domains/entry/test_self_safety.py`、`plugins/ndf/tests/cli/test_cli.py` |

単位は [issue-5256-plan.units.json](./issue-5256-plan.units.json) の単位「導入の記録の保存先」で、#5214 の単位「案内と検査」の後に流す（[issue-5256-plan.md](./issue-5256-plan.md)）。

## 人へ残す判断

- 錠と記録を設定のディレクトリ（`~/.config/ndf`）に置くこと。XDG の区分では状態のディレクトリに合うが、`ndf self` のファイルを `ndf.sh` と 1 か所に集めることを選んだ（決定 1 の代償）。状態のディレクトリを選ぶなら、`<XDG_STATE_HOME か ~/.local/state>/ndf-self/` に置き換える。変わるのは `self_place` の 2 つのパスとテストの期待値だけである
