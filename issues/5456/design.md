# worktree のテスト環境: DB とキャッシュを 1 組だけ動かし、worktree ごとの接頭辞で分ける（#5456）

これまでのテスト環境は worktree ごとに DB とキャッシュを 1 組ずつ立てるため、並列の開発でメモリが足りずにテストが落ちていた。この設計では、設定の `testenv.shared_store` で選んだリポジトリに限り、DB とキャッシュを 1 つの compose プロジェクト（共用のストア）で動かす。この設計では、NDF が worktree ごとに固定長のデータの接頭辞を決めてテストへ渡し、`down`・worktree を外すとき・回収のときに、ボリュームを消す条件ならその接頭辞の DB とキーだけを設定のコマンドで消す。採らなかった案は「決定の記録」に、調べた製品と仕様は末尾の「外部の調査」にある。

省いた文書: スプリント実行計画（課題のまとまり 1）

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[requirements.md](./requirements.md)）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

これまでのテスト環境は、worktree 1 つに compose のプロジェクトを 1 つ立てる。プロジェクトの名前は割り当ての環境名（`<リポジトリ>-wt-<ブランチ>-<要約値 6 桁>`）で、DB とキャッシュもそのプロジェクトの中で動く。変える位置は、図の太字の 4 か所である。

```mermaid
graph TD
  subgraph WT[worktree ごと]
    A[ndf worktree testenv env / up / test] --> B[割り当て表の 1 行<br/>環境名・スロット・ポート]
    A --> C[compose プロジェクト = 環境名<br/>app・<b>mysql・valkey</b>]
  end
  D[<b>テストのコマンドへ渡す値</b><br/>skip_reset・URL・証跡の保存先] --> E[テストのコマンド]
  F[<b>worktree を外す</b><br/>close_for_removal → down] --> C
  G[<b>回収 reclaim</b><br/>コンテナがあれば compose -p 環境名 down] --> C
```

設計に要る今の構造は次のとおりである。

| 対象 | 今の振る舞い | 保存先 |
| --- | --- | --- |
| 対象（`Target` 型） | アクションはどれも、worktree のパス・メインディレクトリ・設定の `testenv` セクション・compose の定義・コンテナの実行系（`container.Shell`）・割り当て表を束ねた `Target` を受け取る。設定に `testenv` が無ければ `target` が `None` を返し、どのアクションも打たない | `testenv.Target`・`testenv.target` |
| 割り当て | `assign` が環境名・スロット・ポートを割り当て表（`worktree-registry.json`）の 1 行に記録する。同じ worktree には同じ行が返る。行がある worktree でも、呼ぶたびにポートを計算し直して行へ書く。環境名はリポジトリ名とブランチ名だけから決まる（detached HEAD のときは worktree のパスも使う） | `plugins/ndf/src/ndf/domains/worktree/testenv.py`・`allocations.py`・`testenv_decide.testenv_name` |
| 停止 | `stop` は今の割り当ての環境へ `docker compose -p <環境名> stop` を打つ。データは残し、スロットも解放しない | `testenv.stop` |
| 見回り | `reap` は、最後に使った時刻から設定の秒数を過ぎた未解放の行の環境を `compose -p <環境名> stop` で止める。テストの実行中（目印のロックを握っている）の環境は止めない | `testenv_sweep.reap`・`_stop_idle` |
| コンテナへ渡す値 | `compose-env` は、割り当て済みの行から compose へ渡す値に `COMPOSE_PROJECT_NAME`・`COMPOSE_FILE` を足して返す。割り当てを新しく取らない（行が無ければ空） | `testenv.compose_env` |
| 到達の確認 | `reach` は、テストの種類に `service` があるとき、そのコンテナが worktree のファイルを読めるかを `docker compose exec` で確かめる。`compose-env` の値を使う。`run_test` が走る前に呼ぶ | `testenv.reach` |
| 公開 | `expose` は設定の `testenv.expose.open_command` で 1 つの環境を外部へ公開し、公開の状態を行の `expose` に記録する。`unexpose` は `close_command` で閉じてから記録を閉じる。公開が開いている行は回収しない | `testenv_sweep.expose`・`unexpose` |
| compose へ渡す値 | `NDF_ENVIRONMENT`・`NDF_SLOT`・`NDF_WORKTREE`・`NDF_SHARED_NETWORK`・`NDF_PORT_<役割>` | `testenv_decide.compose_values` |
| テストのコマンドへ渡す値 | `skip_reset` の値・`base_url_env` の URL・`out_env` の証跡の保存先だけ。環境名は渡らない | `testenv.test_values` |
| 破棄 | `down` は、compose の定義があれば `docker compose -p <環境名> down` を打ち、`discard_volumes` を書いていないか `true` のとき、または `--volumes` を付けたときはボリュームも消す。定義が無ければ compose を打たず、環境のコンテナ（停止済みを含む）が 1 つも残っていないと `docker ps` で確かめられたときだけ解放する。どちらの場合も、失敗したらスロットを解放しない | `testenv.down`・`_down_args`・`_workdirs` |
| worktree を外す | `merged` と `cleanup` は `removal.remove_evacuating` から `testenv_sweep.close_for_removal` を呼び、公開を閉じて `down` を打つ。`down` が失敗したら worktree を外さない | `removal.py`・`testenv_sweep.py` |
| 回収 | worktree の消えた未解放の行を、環境のコンテナ（停止済みを含む）の持ち主で分けて片付ける。コンテナが 1 つも無い（NONE）なら、compose を打たずに解放する。どのコンテナも行の worktree から起動されている（OWN）なら、`compose_row` がメインディレクトリの定義を渡して `compose -p <環境名> down` を打ち、通れば解放する。別の位置から起動されたコンテナがある（FOREIGN）なら、`kept` にして残す。保存先を確かめられない行・公開が開いている行・`docker ps` が失敗した行も `kept` にする。`merged` のたびと、スロットが尽きたときに走る | `testenv.reclaim`・`_reclaim_one`・`compose_row`・`placement.owner_of`（`ndf.testing.testenv`） |
| 個人設定 | `.ndf/worktree.local.json` の `testenv` を共有設定へディープマージする。手順書は「`expose` を除く」と書くが、コードは除いていない | `ndf_settings._local_overrides` |

## 文脈と制約

- 共用のモードは設定したリポジトリでだけ働く。設定しないリポジトリの振る舞い（worktree ごとに一式を立て、`down` と回収で破棄する）は変えない（受け入れ条件 8）
- NDF は利用先の DB の種類（MySQL・PostgreSQL など）とテストのコードを知らない。DB の中を直接操作する処理を NDF に持たない
- 共用のストアは 1 台のマシンの上の compose プロジェクト 1 つで動く（要求の前提 2）。複数のマシンの間の共用は扱わない
- この設計は、共用のモードを設定するリポジトリのテストが、渡されたデータの接頭辞を DB の名前とキャッシュのキーに付けるよう、利用先で改修済みであることを前提にする（要求の前提 1）
- 既存の契約（`ndf worktree testenv` の既存のアクションと引数、割り当て表の既存の項目、compose へ渡す既存の値）は変えない
- テストは、コンテナの実行系（`container.Shell`）を差し替えた単体テストで書く。本物の Docker での確かめは、マージ前の手動確認で行う

## 解き方の全体像

```mermaid
graph TD
  S[共用のストア<br/>compose プロジェクト shared_store.project<br/>mysql・valkey が 1 組] 
  subgraph W1[worktree A]
    T1[テストのコマンド<br/>prefix_env=wt3fa9…] --> S
  end
  subgraph W2[worktree B]
    T2[テストのコマンド<br/>prefix_env=wt81c0…] --> S
  end
  U[ndf worktree testenv store-up] -->|起動| S
  R[外す・回収・down] -->|drop_command<br/>NDF_STORE_PREFIX| S
```

- この設計が働くのは、`.ndf/worktree.json` に `testenv.shared_store` を書いたリポジトリである。そこでは DB とキャッシュを、worktree のテスト環境とは別の compose プロジェクト 1 つで動かす。worktree のプロジェクトには app などだけが残り、DB とキャッシュのコンテナは worktree の数によらず 1 組になる
- この設計では、NDF が割り当ての環境名から固定長のデータの接頭辞（例: `wt3fa9c01b2e44`）を決めて割り当て表に記録し、テストのコマンドへ設定の環境変数名で渡す。テストは DB の名前とキャッシュのキーにこの接頭辞を付けるので、共用しても worktree どうしのデータが重ならない
- この設計では、`test` と `up` が走る前に共用のストアが動いているかを確かめ、止まっていればプロジェクト・サービス・起動のコマンドを示して止まる
- この設計では、worktree を外すとき・回収のとき・`down` のときに、ボリュームを消す条件（`discard_volumes` を書いていないか `true`、または `--volumes`。決定 7）であれば、設定の `drop_command` でその接頭辞の DB とキーだけを消す。NDF が compose を打つ相手は worktree の環境名のプロジェクトだけで、共用のストアのプロジェクトへは起動（`store-up`）のときしか打たない。生死の確認は compose でなく、ラベルで絞った `docker ps`（読むだけの照会）で行う（決定 11）。そのため `down --volumes` は、その worktree の接頭辞の DB とキーを消しても、共用のストアのコンテナとボリュームには届かない

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| worktree の運用（`ndf-worktree`） | テスト環境・割り当て・回収・共用のストア・データの接頭辞 |

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| テスト環境の割り当て | `testenv`（`assign`・`down`・`_reclaim_one`） | 割り当て表の 1 行 | — | 環境名・スロット・ポート・データの接頭辞（`store_prefix`） |
| 共用のストアの設定 | 共有設定の `testenv.shared_store`（人が書く。NDF は読むだけ） | `shared_store` | — | プロジェクト名・定義のファイル・サービス・接頭辞の環境変数名・消すコマンド |

共用のストアそのもの（コンテナと中のデータ）は NDF の集約ではない。NDF は起動・生死の確認・設定のコマンドの起動だけを行い、中のデータはテストと `drop_command` が書き換える。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 共用のストアの設定 | 設定の `services` のコンテナは共用のストアのプロジェクトでだけ動き、worktree の環境名のプロジェクトでは動いていない | `test`・`up` を止め、worktree のプロジェクトで動いているサービスの名前と、`--no-deps` で起動するか定義から外す案内を示す |
| I2 | テスト環境の割り当て | データの接頭辞は環境名から決まる固定長（14 文字）の文字列で、別の環境名の接頭辞とは一致しない。長さが同じなので、ある接頭辞が別の接頭辞で始まることも無い | 該当なし（関数の性質としてテストで縛る） |
| I3 | テスト環境の割り当て | 未解放の別の行が同じデータの接頭辞を持つ間は、その接頭辞の DB とキーを消さない | その接頭辞は消さず、コンテナの破棄と解放は今のまま行う |
| I4 | 共用のストアの設定 | NDF が共用のストアのプロジェクトへ打つ compose は `store-up` の起動だけで、`down`・`stop`・`reap`・回収は worktree の環境名のプロジェクトだけを対象にする。共用のストアのプロジェクトに対して NDF が打つほかのコマンドは、生死の確認の `docker ps`（ラベルで絞る、読むだけの照会）だけで、コンテナとボリュームを変えない（決定 11）。`drop_command` は利用先のコマンドで、NDF の打つ compose に含めない | 該当なし（コマンドの組み立ての性質としてテストで縛る） |
| I5 | テスト環境の割り当て | データの接頭辞の DB とキーを消せなかった行は解放しない | `down` は失敗を返し、回収は `kept` にして理由を載せる。次の回収でやり直す |
| I6 | 共用のストアの設定 | 共用のストアのプロジェクト名は、テスト環境の環境名（`<リポジトリ>-wt-` で始まる）と重ならない | 共用のモードの操作をすべて止め、設定の値と理由を示す |

I3 が当たる場面: データの接頭辞は環境名から決まり、環境名はリポジトリ名とブランチ名だけから決まる（`testenv_decide.testenv_name`。worktree のパスは使わない）。そのため、同じブランチの worktree を別のパスに作り直すと、未解放の 2 つの行が同じ接頭辞を持つ。たとえば、`git worktree remove` や `rm -rf` で NDF を通さずに worktree を消すと、行は未解放で残る。その後、同じブランチを別のパスへ checkout し直して `test` を打つと、新しい行は古い行と同じ環境名・同じ接頭辞になる。次の回収で古い行を消すと、作り直した worktree が使っている DB とキーまで消える。I3 はこの場面で消すのを止める。今の回収も、同じ環境名の別の行の worktree を見てコンテナの持ち主を決めている（`testenv._reclaim_one` の `placement.owner_of`）。同じパスに作り直したときは、`acquire` がそのパスの未解放の行をそのまま返すので、行は 2 つにならない。detached HEAD の環境名は worktree のパスから作るので、この場面は起きない。

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 共用の DB とキャッシュを起動した | `ndf worktree testenv store-up` | 開発者と NDF の工程（自動で進める開発の流れ。続けて `test` を打つ） |
| E2 | worktree にデータの接頭辞を割り当てた | `assign`（`env`・`up`・`test` が呼ぶ） | 割り当て表（行の `store_prefix`） |
| E3 | 共用の DB が動いていることを確かめた | `test`・`up` | テストのコマンドの起動 |
| E4 | worktree のテストを、割り当てたデータの接頭辞で走らせた | `run_test` | テストのコマンド（設定の `prefix_env`） |
| E5 | worktree を外し、その接頭辞の DB とキーを消した | `close_for_removal` → `down` | `drop_command` |
| E6 | 消えた worktree の割り当てを回収し、その接頭辞の DB とキーを消した | `reclaim` → `_reclaim_one` | `drop_command` |
| E7 | `down --volumes` を打ったが、共用の DB とキャッシュは残った | `down` | 開発者（共用のストアは引き続き使える） |

## 機能一覧

| # | 機能 | 誰が使うか |
| --- | --- | --- |
| F1 | 共用のストアを起動する（`ndf worktree testenv store-up`） | 開発者・工程 |
| F2 | テストのコマンドへ worktree のデータの接頭辞を渡す | `ndf worktree testenv test`（設定に書いたテストのコマンドを起動する） |
| F3 | テストと起動の前に、共用のストアが動いているかを確かめる | `test`・`up` |
| F4 | worktree を外す・回収・破棄のときに、その接頭辞の DB とキーを消す | `merged`・`cleanup`・`reclaim`・`down` |
| F5 | 破棄（`down --volumes` を含む）から共用のストアを守る | `down`・回収 |
| F6 | 共用のストアの設定を個人設定から変えさせない | 設定の読み込み |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `testenv_store`（新設） | 共用のストアの設定を読んで検査する（I6）。起動（F1）・生死の確認と I1 の検査（F3。新設の `container.Shell.services` の `docker ps` で、プロジェクトごとに 1 回読む。決定 11）・`drop_command` の起動（F4）を持つ。`Target` に依存せず、設定・メインディレクトリ・`container.Shell` だけを受け取る。`testenv` から `testenv_store` への一方向の依存にして、循環依存を作らないためである |
| `container`（変更） | `Shell` に、プロジェクトの動いているサービスの名前を 1 回の `docker ps` で返す `services` を足す（決定 11） |
| `testenv_decide`（変更） | 環境名からデータの接頭辞を作る純粋な関数を足す（決定 2） |
| `testenv`（変更） | `assign` が共用のモードで行に `store_prefix` を書く（設定の前に取った未解放の行にも書き足す。決定 10）。`up`・`run_test` が走る前に生死を確かめる。`test_values` が `prefix_env` で、`compose_values` が `NDF_STORE_PREFIX` で接頭辞を渡す。`down`・`_reclaim_one` が、ボリュームを消す条件のときに接頭辞の DB とキーを消す。`_reclaim_one` はコンテナの無い（NONE）行でも消す（決定 7・I3・I5） |
| `cli_env`（変更） | アクション `store-up` を足す |
| `merged`（変更） | マージの後の片付けで、回収が設定の誤りで止まっても片付けの記録を返し、回収しなかったことを `kept` の 1 件にする |
| `ndf_settings`（変更） | 個人設定の `testenv` から `expose` と `shared_store` を除いて重ねる（決定 8） |
| 設定のスキーマ `worktree.schema.json`（変更） | `testenv.shared_store` の項目を足す |
| 割り当て表のスキーマ `registry.schema.json`（変更） | 行の `store_prefix` を足す |
| 手順書 `test-execution.md`・`ndf-settings.md`・`merged/SKILL.md`（変更） | 分離の範囲を決める図への共用のモードの追加、利用先が直すこと（接頭辞の受け取り・`--no-deps`・テンプレートの DB の名前・`drop_command` の見本）、個人設定の除外。あわせて、`test-execution.md` の「クリーンアップ」の回収の結果の表と、`merged/SKILL.md` の回収の結果（`swept` が `true` の行）の説明に、回収しなかった 2 つの場合を足す。設定の誤りで回収しなかった場合と、接頭辞のデータを消せなかった場合で、どちらも `result` は `kept` で、`reason` に理由が載る |
| 生成する契約の文書（`plugins/ndf/docs/contracts/`） | `ndf check --write-spec` で作り直す（手で直さない） |

```mermaid
graph LR
  CLI[cli_env<br/>store-up / env / up / test / down / reclaim] --> TE[testenv]
  SW[testenv_sweep<br/>close_for_removal] --> TE
  TE --> TD[testenv_decide<br/>store_prefix]
  TE --> TS[testenv_store<br/>設定の検査・起動・生死・消す]
  CLI --> TS
  TS --> SH[container.Shell<br/>docker・sh -c]
  TE --> AL[allocations<br/>割り当て表]
  TE --> NS[ndf_settings<br/>個人設定の除外]
```

## 入出力のコントラクト

### 設定（`.ndf/worktree.json` の `testenv.shared_store`）

```json
{
  "version": 1,
  "testenv": {
    "shared_network": "example-test-net",
    "shared_store": {
      "project": "example-store",
      "compose_files": ["docker/compose.store.yml"],
      "services": ["mysql", "valkey"],
      "prefix_env": "TEST_DB_PREFIX",
      "drop_command": "sh scripts/drop-test-data.sh"
    }
  }
}
```

| 項目 | 型 | 必須 | 意味 |
| --- | --- | --- | --- |
| `project` | 文字列 | 必須 | 共用のストアの compose プロジェクトの名前。compose のプロジェクト名に使える文字（小文字英数・`-`・`_`）だけで、`<リポジトリ>-wt-` で始まらない（I6） |
| `compose_files` | 文字列の配列 | 必須 | 共用のストアの定義。メインディレクトリからの相対パスで、メインディレクトリの外・symlink を指さない |
| `services` | 文字列の配列（1 件以上） | 必須 | 動いていなければテストを止めるサービス。共用のストアのプロジェクトの中のサービス名で、`shared_network` の上ではこの名前がホスト名になる |
| `prefix_env` | 文字列 | 必須 | テストのコマンドへデータの接頭辞を渡す環境変数の名前 |
| `drop_command` | 文字列 | 必須 | 1 つの接頭辞の DB とキャッシュのキーを消すコマンド。メインディレクトリで `sh -c` で打つ |

`shared_store` が無いときは、どの振る舞いも今のまま変わらない。

`shared_store` があって必須の項目が欠けているか、`project` が I6 に反するときは、共用のモードの操作が `precondition` で止まる。止まる操作は `store-up`・`env`・`up`・`test`・`down`・回収である。どの項目がどう違うかは `summary` に示す。ただし、マージの後の片付け（`ndf worktree merged`）が最後に呼ぶ回収では、片付け全体を止めない。worktree とブランチの片付けは回収の前に済んでいるので、回収しなかったことを理由とともに `kept` の 1 件として結果に載せる。

個人設定（`.ndf/worktree.local.json`）の `testenv.shared_store` と `testenv.expose` は重ねない（決定 8）。

### コマンド

| コマンド | 入力 | 出力（結果 JSON） | 失敗 |
| --- | --- | --- | --- |
| `ndf worktree testenv store-up` | 無し（メインディレクトリの設定を読む） | `ok`。`summary` に共用のストアのプロジェクトとサービス | 設定が無い: `ok` と「適用外」（今のアクションと同じ）。起動の失敗: `stopped`（`precondition`）で、プロジェクト・終了コード |
| `ndf worktree testenv env` | 今と同じ | 今の項目に、共用のモードでは `store_prefix` を足す | 今と同じ |
| `ndf worktree testenv test` | 今と同じ | 今と同じ | 共用のストアが止まっている: テストを走らせずに `stopped`（`precondition`）。`summary` にプロジェクト・止まっているサービス・`shared_network`・`ndf worktree testenv store-up` を示す（受け入れ条件 7）。I1 に反する: 同じく `precondition` |
| `ndf worktree testenv up` | 今と同じ | 今と同じ | `test` と同じ生死の確認で止まる |
| `ndf worktree testenv down [--volumes]` | 今と同じ | 今と同じ | 接頭辞の DB とキーを消せない: `stopped`（`precondition`）。スロットは解放しない（I5） |
| `ndf worktree testenv reclaim` | 今と同じ | 1 件ごとの `items[]`。消せなかった行は `kept` で、`reason` にプロジェクトと終了コード | 今と同じ（全体の終了コードは 0） |

`store-up` は次のコマンドを、メインディレクトリを作業ディレクトリにして打つ。compose へは `NDF_SHARED_NETWORK` を渡す。

```text
docker compose -p <project> -f <compose_files…> up -d --wait <services…>
```

### 渡す値

| 渡す先 | 変数 | 値 | いつ |
| --- | --- | --- | --- |
| テストのコマンド | 設定の `prefix_env` | データの接頭辞 | 共用のモードの `test` |
| worktree の compose の定義 | `NDF_STORE_PREFIX` | データの接頭辞 | 共用のモードの `up`・`compose-env`・`reach`。定義の `environment` でコンテナへ渡せる |
| `drop_command` | `NDF_STORE_PREFIX` | 消す接頭辞 | 消すとき |
| `drop_command` | `NDF_STORE_PROJECT` | 共用のストアのプロジェクト | 消すとき |
| `drop_command` | 設定の `prefix_env` | 消す接頭辞 | 消すとき |

### 割り当て表の行

共用のモードで割り当てた行は、今の項目に `store_prefix`（文字列）を持つ。共用のモードを設定する前に取った未解放の行には、共用のモードで次に `assign` が呼ばれたとき（`env`・`up`・`test`）に `store_prefix` を書き足す。`assign` は今も呼ぶたびにポートを行へ書いており、同じ書き込みに含める（決定 10）。書き足した後は、その行のテストにも接頭辞が渡り、外す・回収・`down` で消す対象になる。

`store_prefix` を持たないまま残る行は、共用のモードを設定する前に解放した行と、設定の後に `assign` を一度も通らずに worktree が消えた行だけである。これらの行の worktree のテストは接頭辞を受け取っておらず、共用のストアに接頭辞のデータを書いていない。そのため、その行では接頭辞の DB とキーを消さず、コンテナの破棄と解放だけを今のまま行う。`assign` を通らない `compose-env` は、行に `store_prefix` が無ければ `NDF_STORE_PREFIX` を渡さない（行の値だけを使い、作り直さない。決定 2）。

### データの接頭辞の形

`wt` と、環境名の SHA-1 の 16 進の先頭 12 桁をつないだ 14 文字（`[a-z0-9]`、英字で始まる）。テストは DB の名前を `<接頭辞>` か `<接頭辞>_<任意>` に、キャッシュのキーを `<接頭辞>:<任意>` にする。利用先が書く `drop_command` は、`<接頭辞>` と一致する名前と、`<接頭辞>_` で始まる名前の DB、`<接頭辞>:` で始まるキーを消すように書く。

## 処理の流れ

次の 2 つの図は実行の順序だけを描く。構成要素の表のうち、`cli_env`（エントリポイント）・`ndf_settings`（設定を読む時点で働く）・2 つのスキーマ・手順書・生成する文書は実行の順序を持たないので、図に含めない。

テストの実行（共用のモード）:

```mermaid
sequenceDiagram
  participant C as 開発者・工程
  participant T as testenv.run_test
  participant S as testenv_store
  participant D as docker
  participant X as テストのコマンド
  C->>T: ndf worktree testenv test --kind stateful
  T->>T: assign（行に store_prefix を記録。2 回目からは同じ行）
  T->>S: 生死の確認
  S->>D: docker ps（ラベルで共用のプロジェクトの各サービス。読むだけ）
  S->>D: docker ps（ラベルで worktree のプロジェクトの各サービス。読むだけ）
  alt 止まっている・I1 に反する
    S-->>T: TestenvError（プロジェクト・サービス・store-up）
    T-->>C: stopped（テストは走らない）
  else 動いている
    T->>X: sh -c run（prefix_env=接頭辞）
    X-->>T: 終了コード
    T-->>C: 終了コードをそのまま返す
  end
```

破棄・外す・回収（共用のモード）:

この設計では、ボリュームを消す条件のときは、環境のコンテナがあるかどうかによらず、接頭辞の DB とキーを消してから解放する。共用のモードでは DB とキャッシュが共用のストアにある。そのため、`up` を打たずに `test` だけを走らせた worktree などでは、worktree のプロジェクトにコンテナが 1 つも無いことが多い。`drop_command` を回収の OWN の分岐（compose down の後）にだけ置くと、こうした行は接頭辞の DB とキーを消されないまま解放される。その結果、共用の DB にデータが溜まり続け、受け入れ条件 5 を満たさない。

図の前半は今の分岐をそのまま描く。`down` は compose の定義の有無で、回収はコンテナの持ち主（`placement.owner_of`）で分かれる。回収の FOREIGN（別の位置から起動されたコンテナがある）は今のまま `kept` にし、接頭辞も消さない。回収と `close_for_removal` は `--volumes` を渡さないので、ボリュームを消す条件は `discard_volumes` だけで決まる。回収が最初の検査で `kept` にする行（保存先を確かめられない・公開が開いている・`docker ps` が失敗した）は今のままで、図では省く。

```mermaid
flowchart TD
  A[down / close_for_removal] --> D{compose の定義があるか}
  D -->|ある| B[compose -p 環境名 down<br/>今と同じ]
  D -->|無い| W{環境のコンテナが 1 つも残っていないか<br/>_workdirs。今と同じ}
  W -->|残っている・調べられない| K[解放しない・今と同じ]
  W -->|残っていない| C
  RC[_reclaim_one] --> O{環境のコンテナの持ち主<br/>placement.owner_of}
  O -->|FOREIGN| KF[kept・今と同じ<br/>接頭辞も消さない]
  O -->|OWN| B2[compose_row で compose -p 環境名 down<br/>メインディレクトリの定義・今と同じ]
  O -->|NONE コンテナが無い| C
  B -->|失敗| K
  B2 -->|失敗| K
  B -->|通った| C{ボリュームを消す条件か<br/>discard_volumes か --volumes}
  B2 -->|通った| C
  C -->|いいえ| R[解放する]
  C -->|はい| E{行に store_prefix があり<br/>同じ接頭辞の未解放の別の行が無いか}
  E -->|いいえ| R
  E -->|はい| F[生死の確認]
  F -->|止まっている| K2[解放しない<br/>プロジェクトとサービスを示す]
  F -->|動いている| G[drop_command<br/>NDF_STORE_PREFIX]
  G -->|0 以外| K2
  G -->|0| R
```

## 非機能の実現方式

| 大項目 | 条件 | 実現の仕方 |
| --- | --- | --- |
| 性能・拡張性 | DB とキャッシュのコンテナの数が worktree の数によらず 1 組 | 共用のストアを別の compose プロジェクトで 1 つだけ起動する（決定 1）。worktree のプロジェクトで同じサービスが動いていればテストを止める（I1・決定 9） |
| 運用・保守性 | 共用の DB が止まっているときと、接頭辞の DB を消せなかったときに、どの接続先で何が失敗したかを示す | 止めるときの `summary` に、共用のストアのプロジェクト・サービス・`shared_network`・起動のコマンドを載せる。消せなかったときは、プロジェクト・接頭辞・`drop_command` の終了コードを載せる |

## 決定の記録

### 決定 1: worktree の数によらず DB とキャッシュを 1 組にするため、共用のストアを別の compose プロジェクトとして NDF が起動する

- 質問: 共用の DB とキャッシュを、どこで・誰が起動するか
- 選んだ案: 共用のストアの定義を `shared_store.compose_files` に置く。`ndf worktree testenv store-up` が `docker compose -p <project> up -d --wait <services>` で起動する。worktree のテスト環境は今のまま環境名のプロジェクトで動き、`shared_network` で共用のストアへつなぐ
- 理由: 別のプロジェクトにすれば、worktree のプロジェクトへ打つ `down --volumes` が共用のストアのコンテナとボリュームに構造上届かない（I4）。compose の起動と待ち（`--wait`）を使えば、起動の判断を NDF が持たずに済む
- 採らなかった案: 共用のストアを worktree の compose の定義の一部にして、最初の worktree が起動する（最初の worktree の `down` が共用のストアを消す。受け入れ条件 6 が構造で守れない）
- 採らなかった案: 起動は利用者に任せ、NDF は生死の確認だけを行う（止まっていたときの案内に出す起動の手順がリポジトリごとに違い、工程から同じ形で起こせない）
- 採らなかった案: Testcontainers の再利用（実験的な機能で、CI での利用を想定せず、片付けの仕組みが止まる。言語ごとに振る舞いが違い、DB の名前で分ける仕組みを持たない）
- 代償: `store-up` という新しいアクションと、共用のストアの定義のファイルを利用先が 1 つ持つ
- 作り方: 自前で作る・ライブラリやサービスを使う
- 比べた候補: STD1 / LIB1
- 根拠: Value 2 / Value 4（MVV バージョン 11）。STD1・LIB1

### 決定 2: 同じ worktree に同じ値を、別の worktree に重ならない値を渡すため、データの接頭辞を環境名から作る固定長の文字列にする

- 質問: worktree ごとのデータの接頭辞を、何から・どんな形で作るか
- 選んだ案: `wt` と環境名の SHA-1 の先頭 12 桁をつないだ 14 文字にし、割り当て表の行の `store_prefix` に記録する。消すときは行の値を使い、作り直さない
- 理由: 環境名は同じ worktree なら変わらないので、2 回目のテストにも同じ値が渡る（受け入れ条件 3）。長さを揃えると、ある接頭辞が別の接頭辞で始まることが無く、`<接頭辞>_` で始まる名前を消しても別の worktree の DB に当たらない（I2）。14 文字なら MySQL の DB の名前の上限 64 文字に、テストが付ける語尾（`_gw0`・`_template_<リビジョン>` など）の余地が 50 文字残る
- 採らなかった案: 環境名の `-` を `_` に変えてそのまま使う（長さが揃わない。`r_wt_foo_abc123` が `r_wt_foo_abc123_def456_gw0` の頭と一致し、別の worktree の DB を消しうる。最長 40 文字で語尾の余地も減る）
- 採らなかった案: スロット番号から作る（解放したスロットを別の worktree が使うと、消し損ねた DB を次の worktree が読む）
- 採らなかった案: 割り当ての ID から作る（`down` の後に `up` すると値が変わり、ボリュームを残す設定で残した DB を次の割り当てが使えない）
- 代償: DB の一覧からはどの worktree の DB かが読めない。対応は `env` の出力と割り当て表の行で引く
- 根拠: Value 3 / Value 8（MVV バージョン 11）。STD2・PRD1・PRD2・PRD3

### 決定 3: DB の種類によらず同じ設定で使えるよう、接頭辞の DB とキーを消す手段を設定のコマンドにする

- 質問: worktree の接頭辞の DB とキーを、NDF がどう消すか
- 選んだ案: 設定の `drop_command` を、メインディレクトリで `sh -c` で打ち、`NDF_STORE_PREFIX`・`NDF_STORE_PROJECT`・設定の `prefix_env` を渡す。終了コードが 0 以外なら消せなかったとみなす。手順書に MySQL と Valkey の見本を載せる
- 理由: NDF は利用先の DB の種類と資格情報を知らない。設定のコマンドにすれば、公開を開く・閉じる手段（`expose.open_command`・`close_command`）と同じ形で、どの DB でも同じ工程が使える
- 採らなかった案: NDF が MySQL の `DROP DATABASE` を直接打つ（DB の種類ごとに処理と資格情報の扱いを NDF が持つことになる。PostgreSQL などを使う利用先で使えない）
- 採らなかった案: 消さずに残す（worktree を外すたびに DB が増え続け、受け入れ条件 4 と 5 を満たさない）
- 代償: 消すコマンドの正しさは利用先が持つ。誤った条件のコマンドは別のデータを消しうるため、人へ残す判断に挙げる
- 作り方: 自前で作る
- 比べた候補: PRD1 / PRD2 / PRD3
- 根拠: Value 4 / Value 6（MVV バージョン 11）。PRD1

### 決定 4: 消し残しを見失わないよう、接頭辞の DB を消せなかった割り当ては解放しない

- 質問: worktree を外すとき・回収のときに接頭辞の DB を消せなかった場合（共用の DB が止まっているなど）、割り当ての解放を止めるか、解放して消し残しを別に記録するか（要求の未決 1）
- 選んだ案: 解放しない。`down` は失敗を返し（worktree を外す処理は今の破棄の失敗と同じく worktree を残す）、回収は `kept` にして理由を載せる。次の回収と、共用のストアを起こした後のクリーンアップでやり直す
- 理由: 今の破棄の失敗（コンテナを消せない）と同じ扱いにすると、やり直しの経路が既存の回収 1 つで済み、消し残しの記録の形を新しく作らなくてよい
- 採らなかった案: 解放して消し残しを別の一覧に記録する（記録の形と、その一覧を見てやり直す新しい経路が要る。一覧を見る人がいなければ消し残しが溜まる）
- 代償: 共用のストアが止まっている間は、worktree を外せずスロットも空かない。スロット 64 本が尽きる前に、止まっていることが利用者に見える
- 根拠: Value 3 / Value 6（MVV バージョン 11）

### 決定 5: どの構成のキャッシュでも分けられるよう、キャッシュはキーの接頭辞で分け、worktree を外すときに消す

- 質問: キャッシュ（Valkey）を worktree ごとにどう分けるか（キーの接頭辞か DB 番号か）と、worktree を外すときにキャッシュの中身を消すか（要求の未決 2）
- 選んだ案: DB と同じデータの接頭辞をキーの頭に付けて分ける（`<接頭辞>:<キー>`）。worktree を外すとき・回収・`down` で、`drop_command` がその接頭辞のキーも消す。手順書の見本は `SCAN` と `UNLINK` で消す
- 理由: DB 番号は既定で 16 個しかなく、スロットの上限 64 に足りない。クラスタの構成では既定で DB 0 しか使えない。キーの接頭辞なら数と構成によらず分けられ、DB と同じ接頭辞で 1 回のコマンドで消せる
- 採らなかった案: DB 番号で分ける（16 個を超える worktree を割り当てられない。クラスタでは設定を変えないと使えない）
- 採らなかった案: キャッシュは消さない（worktree が増えるたびにキーが残り、共用のストアのメモリが増え続ける）
- 代償: テストがキーに接頭辞を付ける改修を利用先が行う
- 根拠: Value 4 / Value 6（MVV バージョン 11）。STD3

### 決定 6: マイグレーションの違うブランチが互いのテンプレートの DB を壊さないよう、テンプレートの DB も worktree の接頭辞の下に置く

- 質問: テストの DB のコピー元（マイグレーションを流したテンプレートの DB。要求仕様の「写しの元」）の名前を、worktree ごとに分けるか、マイグレーションの内容ごとに分けて共有するか（要求の未決 3）
- 選んだ案: worktree ごとに分ける。手順書で、テンプレートの DB を `<接頭辞>_template_<マイグレーションの要約値>` のように接頭辞の下に置くよう利用先に求める
- 理由: 接頭辞の下に置けば、テンプレートの DB も worktree を外すときに一緒に消え、別の worktree が同時に作り直すこともない。マイグレーションの違うブランチどうしが互いのテンプレートの DB を作り直し合う問題（要求の「なぜ困るか」の (2)）が起きない
- 採らなかった案: マイグレーションの内容ごとに分けて worktree の間で共有する（同じ内容を 2 つの worktree が同時に作ると競合する。どの worktree のものでもないため、外すときに消せず、別の片付けの仕組みが要る）
- 代償: worktree ごとにテンプレートの DB を 1 回作る時間（マイグレーションを流す時間）がかかる
- 根拠: Value 6 / Value 7（MVV バージョン 11）。PRD1・PRD3

### 決定 7: 破棄でデータを消すかの規則を 1 か所にするため、`down` が接頭辞の DB を消す条件をボリュームを消す条件と同じにする

- 質問: `down` のとき、その worktree の接頭辞の DB とキーを消すか
- 選んだ案: ボリュームを消すのと同じ条件（`discard_volumes` が無し・`true`、または `--volumes`）で消す。worktree を外すとき（`close_for_removal` → `down`）と回収も同じ条件に従う。共用のストアのコンテナとボリュームと、ほかの接頭辞のデータには、どの条件でも触れない
- 理由: 共用のモードでの「その worktree のデータ」は接頭辞の DB とキーで、今のボリュームに当たる。条件を `discard_volumes` 1 つにすれば、作り直せないデータを持つリポジトリが `false` を書いたとき、worktree のボリュームと接頭辞の DB・キーの両方が残る
- 採らなかった案: 設定によらず常に消す（`discard_volumes: false` で残したいデータの意図と食い違う）
- 採らなかった案: `down` では消さず、worktree を外すときだけ消す（`down` で解放した後に同じ worktree が使わなければ、消す機会が無くなる）
- 代償: `discard_volumes: false` のリポジトリでは、外した worktree の接頭辞の DB が残り、手で消す
- 根拠: Value 11（MVV バージョン 11）

### 決定 8: 追跡されない設定からデータを消すコマンドを差し込ませないため、個人設定の `testenv` から `shared_store` と `expose` を除く

- 質問: 個人設定（`.ndf/worktree.local.json`）の `testenv.shared_store` を共有設定へ重ねるか
- 選んだ案: 重ねない。`_local_overrides` で `testenv` の `expose` と `shared_store` を落とし、落として空になった `testenv` はセクションごと反映しない。手順書が既に約束している `expose` の除外も、この同じ処理で実装する
- 理由: `drop_command` は worktree を外すたびに人の操作なしで動く。レビューを通らないファイルから差し込めると、共用の DB の別のデータを消すコマンドが黙って動きうる。手順書は `expose` を除くと書くがコードは除いておらず、同じ理由と同じ処理なので一緒に直す
- 採らなかった案: `shared_store` だけを除き、`expose` は今のまま重ねる（手順書と食い違ったまま、同じ理由の除外が 2 通りの扱いになる）
- 代償: 個人設定で `expose` を書いていた利用者は、その値が効かなくなる（手順書どおりの振る舞いになる）
- 根拠: Value 7（MVV バージョン 11）

### 決定 9: 共用しても DB のコンテナを 1 つに保つため、worktree のプロジェクトで共用のサービスが動いていればテストを止める

- 質問: テストのコマンドが worktree のプロジェクトで DB を起こしてしまう構成（`docker compose run` が依存のサービスを起こすなど）を、NDF がどう扱うか
- 選んだ案: `test`・`up` の生死の確認で、worktree の環境名のプロジェクトに `services` のコンテナが動いていれば止める。止めるときは、サービスの名前と、`--no-deps` で起動するか定義から外す案内を示す（I1）
- 理由: テストのコマンドは利用先が書き、NDF は中身を変えられない。走る前に確かめれば、2 回目のテストで必ず気づける
- 採らなかった案: NDF がテストのコマンドに `--no-deps` を足す（コマンドは任意のシェルで、compose の呼び方を NDF が書き換えられない）
- 採らなかった案: 確かめない（worktree ごとに DB が立つ状態に黙って戻り、受け入れ条件 1 を満たさない）
- 代償: 初回のテストの間に worktree のプロジェクトで立った DB は、次の `test`・`up` まで見つからない
- 根拠: Value 2 / Value 13（MVV バージョン 11）

### 決定 10: 設定の前から使っている worktree でも接頭辞が渡り、外すときに消えるよう、未解放の行に `store_prefix` を書き足す

- 質問: 共用のモードを設定する前に取った未解放の行（`store_prefix` を持たない行）で `test` を打ったとき、接頭辞をどう渡すか
- 選んだ案: `assign` が、共用のモードで `store_prefix` の無い未解放の行を返すとき、環境名から接頭辞を作って行に書き足す。書き込みは、`assign` が呼ぶたびにポートを行へ書く今の更新（`testenv.py:112`）に含める。解放済みの行と、`assign` を通らずに worktree が消えた行には書き足さず、その行では接頭辞の DB とキーを消さない
- 理由: 書き足せば、設定の前から開いている worktree も、割り当てを取り直さずに次の `test` から共用のストアを使える。書き足す前のテストは接頭辞を受け取っていないので、共用のストアにその接頭辞のデータは無い。書き足した行だけを消す対象にすれば、消すのは接頭辞を渡した行に限られる
- 採らなかった案: 書き足さず、`store_prefix` の無い行では `test` を止めて `down` を案内する（設定のたびに開いている worktree をすべて作り直す手間が要る。止める理由が利用者の誤りでない）
- 採らなかった案: 書き足さず、渡すときと消すときに環境名から毎回作る（消すときは行の値を使い作り直さないという決定 2 と食い違う。設定の前に解放した行まで消す対象になり、データを書いていない接頭辞へ `drop_command` を打つ）
- 代償: 設定の前の行の worktree のプロジェクトで DB がまだ動いていれば、次の `test` は I1 で止まる。利用者はそのサービスを止めるか `down` を打つ
- 根拠: Value 3 / Value 6（MVV バージョン 11）

### 決定 11: 共用のストアのコンテナを変える経路を起動 1 つに保つため、生死の確認を compose でなくラベルで絞った `docker ps` で行う

- 質問: `test`・`up` と消す前の生死の確認で、共用のストアのプロジェクトと worktree のプロジェクトのサービスを何で調べるか。I4（共用のストアのプロジェクトへ打つ compose は起動だけ）とどう両立させるか
- 選んだ案: `container.Shell` に、プロジェクトの動いているサービスの名前を返す `services` を足す。`docker ps --filter label=com.docker.compose.project=<プロジェクト> --format '{{.Label "com.docker.compose.service"}}'` を打ち、サービスのラベルの値を読む。照会はプロジェクトごとに 1 回で、サービスの数によらない。`test`・`up` の前の確認では共用のストアと worktree のプロジェクトで合わせて 2 回、消す前の確認では共用のストアの 1 回になる。読むだけの照会で、コンテナとボリュームを変えないため、I4 の「compose」に含めない。読めなかったときは空（止まっている）として扱い、テストを止める側へ倒す
- 理由: compose を打たなければ、共用のストアのプロジェクトの定義・作業ディレクトリ・渡す値を揃えずに調べられる。今の回収もコンテナを `docker ps` のラベルで調べており（`testenv._workdirs`、`testenv.py:408-418`）、同じ手段に揃う
- 採らなかった案: 今の `container.Shell.containers`（`container.py:83-89`）でサービスごとに `docker ps` を打つ（サービスのラベルでも絞るので、1 回の確認でサービスの数の 2 倍、mysql・valkey の構成で 4 回打つ。`test`・`up` のたびに CLI の起動が増える）
- 採らなかった案: `docker compose -p <project> ps` で調べる（共用のストアの定義を毎回渡す必要がある。I4 の例外として、compose の読むだけのサブコマンドを数え分ける規則も増える）
- 採らなかった案: I4 を「compose を打たない」から「コンテナを変える操作をしない」に書き換えて `compose ps` を許す（テストで縛る対象がサブコマンドの一覧になる。`up`・`down` 以外の変える操作を漏らしても、テストが落ちない）
- 代償: compose の定義に無いサービス名を設定に書いても、`docker ps` は誤りと言わず「止まっている」と返す。`summary` に設定のサービス名を示し、利用者が気づけるようにする
- 根拠: Value 9 / Value 11（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリで働く。`.ndf/worktree.json` に `testenv.shared_store` を書いたリポジトリでだけ振る舞いが変わる。このリポジトリ（ai-plugins）は `testenv` を設定していないので変わらない
- **プロジェクトごとに違うもの**: 共用のストアのプロジェクト・定義・サービス・接頭辞の環境変数名・消すコマンドを、共有設定で受ける。個人設定では受けない（決定 8）
- **当たるモード**: 開発の進め方のモード（`development-workflow` の振り分け）を問わない。`ndf worktree testenv` と、worktree を外す工程（`merged`・`cleanup`）が呼ばれたときに働く

壊れうる箇所とその扱い:

| 箇所 | 起きうること | 扱い |
| --- | --- | --- |
| 個人設定の `testenv.expose` | 今は重なって効いている値が、手順書どおり効かなくなる | 決定 8 の代償として受ける。手順書は既にこの振る舞いを書いている |
| `drop_command` の誤り | 条件の誤ったコマンドが、ほかの worktree の DB を消す | 固定長の接頭辞で、正しく書けば前方一致が別の worktree に当たらない（I2）。手順書の見本は `LIKE` で `_` をエスケープする。人へ残す判断に挙げる |
| 共用のストアの停止 | worktree を外せず、スロットが空かない | 決定 4 の代償。`summary` に起動のコマンドを示す |
| 生成する契約の文書 | 設定とコマンドの文書が古いまま残る | `ndf check --write-spec` で作り直す |
| `testenv.py` の責務 | 今の 454 行のモジュールは割り当て・compose・基準・起動と破棄・テストの実行・回収を持つ。共用のストアの設定の検査・起動・生死の確認・消すコマンドまで足すと、別の集約（共用のストアの設定）の責務が混ざる | 共用のストアの処理を `testenv_store` に分ける。ファイルは責務で分ける規約に従う（`docs/specifications/ndf-rebuild-libraries.md` の決定 18）。行数の上限は `ndf check` の `lines` が見る 1,000 行（`plugins/ndf/src/ndf/checks/rules.json` の `structure.max_lines`）で、分け忘れを拾う安全網であり、分ける理由にしない |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（DB とキャッシュを持つ。carul など） | `testenv` を持ち、`shared_store` を書くかを選べる | 書けば DB とキャッシュが 1 組になり、接頭辞が渡る。書かなければ今のまま | 無し |
| モバイルアプリ | `testenv` を持たないか、DB を持たない | 何も変わらない | 無し |
| 業務文書だけ | `testenv` を持たない | 何も変わらない | 無し |

### このリポジトリだけの事情

- 無し（ai-plugins は `.ndf/worktree.json` に `testenv` を持たず、この変更の振る舞いを使わない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 共用のストア | 全部の worktree のテスト環境が共用する DB とキャッシュ。テスト環境とは別の compose プロジェクト 1 つで動き、設定の `testenv.shared_store` が定める | 追加（`ndf-worktree`） |
| データの接頭辞 | 共用のストアの中で worktree のテストのデータを分ける、割り当ての環境名から決まる固定長の文字列。テストは DB の名前とキャッシュのキーの頭に付ける | 追加（`ndf-worktree`） |
| テスト環境 | 1 つの worktree に対応して立ち上げる、テスト実行に必要なサービスの一式。番号で識別され、他の worktree とポートとネットワークを共有しない。データ保存先も共有しないが、共用のストアを設定したリポジトリでは DB とキャッシュを共用し、データの接頭辞で分ける | 意味の変更（`ndf-worktree`） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 共用のモードで 3 つの worktree が `test` を打つ間、共用のストアのプロジェクトへ打つ compose は `store-up` の起動だけで（生死の確認の `docker ps` は compose でなく、数えない）、worktree のプロジェクトで共用のサービスが動いていれば I1 で止まる | `test` が worktree ごとに共用のストアを起動するか、I1 の検査を飛ばすように壊すと落ちる |
| 2 | 2 つの worktree の `test` に、`prefix_env` で違う値が渡る | 接頭辞を環境名でなく定数やリポジトリ名から作るように壊すと落ちる |
| 3 | 同じ worktree で `test` を 2 回打つと、2 回とも同じ接頭辞が渡る | 接頭辞に時刻や割り当ての ID を混ぜるように壊すと落ちる |
| 4 | 共用のモードで worktree を外すと、`drop_command` がその worktree の接頭辞でだけ 1 回打たれ、ほかの worktree の接頭辞では打たれない | `close_for_removal` の `down` が接頭辞を消さないか、すべての行の接頭辞を消すように壊すと落ちる |
| 5 | worktree のディレクトリを消した後に回収を打つと、消えた worktree の接頭辞でだけ `drop_command` が打たれる。その worktree のプロジェクトにコンテナが 1 つも無い（NONE）場合も、compose を打たずに `drop_command` が打たれてから解放される | `_reclaim_one` が接頭辞を消さないか、生きた行の接頭辞を消すか、`drop_command` を OWN の分岐の compose down の後にだけ置くように壊すと落ちる |
| 6 | `down --volumes` を打っても、docker へ渡る引数に共用のストアのプロジェクト名が現れず、共用のストアのボリュームを消す呼び出しも無い | `down` が共用のプロジェクトへも `compose down -v` を打つように壊すと落ちる |
| 7 | 共用のストアのサービスが動いていないとき、`test` はテストのコマンドを起動せずに `precondition` で止まり、`summary` にプロジェクト・サービス・`store-up` が載る | 生死の確認を飛ばすか、止まっていても走らせるように壊すと落ちる |
| 8 | `shared_store` を書かない設定では、`env`・`up`・`test`・`down`・回収の出力と docker への呼び出しが今と同じ | 共用のモードの分岐を設定の有無によらず通すように壊すと、今の `plugins/ndf/tests/domains/worktree` のテストが落ちる |
| I1 | worktree のプロジェクトで `services` のコンテナが動いていると、`test` と `up` が止まり、そのサービスの名前を示す | worktree のプロジェクトを調べないように壊すと落ちる |
| I2 | データの接頭辞はどの環境名でも 14 文字で、違う環境名からは違う値になる | 長さを環境名に合わせて変えるか、要約値を短くして衝突させると落ちる |
| I3 | 同じ接頭辞を持つ未解放の別の行があると、回収はその接頭辞を消さずに解放する | 別の行を見ずに消すように壊すと落ちる |
| I4 | `down`・`stop`・`reap`・回収のどれも、共用のストアのプロジェクトへ compose を打たない。生死の確認が共用のストアのプロジェクトへ打つ docker のコマンドは `ps` だけである | どれかが共用のプロジェクトを対象にするか、生死の確認が `ps` 以外（`compose ps`・`start` など）を打つように壊すと落ちる |
| 決定 10 | 共用のモードを設定する前に取った未解放の行で `test` を打つと、行に `store_prefix` が書き足され、`prefix_env` で渡る。`store_prefix` の無い解放済みの行と消えた worktree の行では、回収が `drop_command` を打たない | 書き足さないか、`store_prefix` の無い行で環境名から作り直して消すように壊すと落ちる |
| I5 | `drop_command` が 0 以外で終わると、`down` は失敗を返して行を解放せず、回収は `kept` を返して行を残す | 失敗しても解放するように壊すと落ちる |
| I6 | `project` が `<リポジトリ>-wt-` で始まるか、compose のプロジェクト名に使えない文字を含むと、共用のモードの操作が `precondition` で止まる | 検査を飛ばすと落ちる |
| 決定 8 | 個人設定に `testenv.shared_store` と `testenv.expose` を書いても、重ねた後の設定に現れない。両方を落として空になった `testenv` は反映しない | 除外を外すと落ちる |

詳細設計（新設する関数が 2 つ以上あるため別ファイル）: [design-detail.md](./design-detail.md)

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5456 | 実装する | — | `plugins/ndf/src/ndf/domains/worktree/testenv_store.py`（新設）、`plugins/ndf/src/ndf/domains/worktree/testenv.py`、`plugins/ndf/src/ndf/domains/worktree/testenv_decide.py`、`plugins/ndf/src/ndf/domains/worktree/cli_env.py`、`plugins/ndf/src/ndf/domains/worktree/merged.py`、`plugins/ndf/src/ndf/domains/worktree/ndf_settings.py`、`plugins/ndf/contracts/schemas/ndf-settings/worktree.schema.json`、`plugins/ndf/skills/worktree/schemas/registry.schema.json`、`plugins/ndf/skills/worktree/references/test-execution.md`、`plugins/ndf/skills/worktree/references/ndf-settings.md`、`plugins/ndf/skills/merged/SKILL.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/tests/domains/worktree/test_worktree_store.py`（新設）、`plugins/ndf/tests/domains/worktree/test_worktree_envs.py`、`plugins/ndf/tests/domains/worktree/test_worktree_env_decide.py`、`plugins/ndf/tests/domains/worktree/test_worktree_cli.py`、`plugins/ndf/tests/domains/worktree/test_worktree_merged.py` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| worktree を外すとき・回収・`down` で、設定の `drop_command` により共用の DB からその worktree の接頭辞の DB とキャッシュのキーを、人の操作なしで消す | C4 | 消したデータは戻せず、コマンドの条件を誤れば、同じ共用の DB にあるほかの worktree のデータも消える |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 本物の Docker での受け入れ条件 1 と 4 | 単体テストはコンテナの実行系を差し替えて確かめる。動いているコンテナの数と DB の一覧は、マージ前の手動確認で、見本の compose と worktree 3 つを使って確かめる |
| 手順書の `drop_command` の見本 | MySQL の `information_schema` から接頭辞の DB を選んで消すコマンドと、Valkey の `SCAN`・`UNLINK` のコマンドが、実際の MySQL と Valkey で通るか。手順書に書く前に、実装の工程で走らせて確かめる |
| 共用のストアのメモリ | worktree の数だけ DB が増えたときの共用の MySQL のメモリの増え方。リリース後に carul で並列のレーンを回した日に `docker stats` で測る |
| 利用先の改修 | carul がデータの接頭辞を受けて DB の名前とキーに付ける改修（利用先の課題。非公開）を終えるまで、利用先での振る舞いは確かめられない。リリース後の確認で見る |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | compose の破棄がどの資源を消すか、DB の名前の長さの上限、キャッシュの DB 番号の制約が、名前と守りの形を決める |
| 主要な製品 | 調べる | テストの枠組みが並列のテストの DB の名前をどう分けているかに倣う |
| ライブラリとサービス | 調べる | テスト用のコンテナを使い回す既存の仕組みで代えられるかを確かめる |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | Docker Compose の `down` の参照 | `--volumes` は定義の `volumes` にある名前付きボリュームと匿名ボリュームを消す。`external` のネットワークとボリュームは消さない | 共用のストアを別のプロジェクトに置けば、worktree のプロジェクトの `down --volumes` が届かない（決定 1・I4） | https://docs.docker.com/reference/cli/docker/compose/down/ 、 https://docs.docker.com/v17.12/compose/reference/down/ （2026-12-09） |
| STD2 | MySQL リファレンスマニュアルの識別子の長さの上限 | DB の名前とテーブルの名前は 64 文字まで | 接頭辞を 14 文字にし、テストが付ける語尾の余地を残す（決定 2） | https://dev.mysql.com/doc/refman/8.4/en/identifier-length.html （2026-12-09） |
| STD3 | Valkey の `SELECT` と番号付きのデータベース | DB は 0 から数える番号で選ぶ。クラスタでの複数の DB は 9.0 からで、`cluster-databases` の既定は 1 | キャッシュは DB 番号でなくキーの接頭辞で分ける（決定 5） | https://valkey.io/commands/select 、 https://valkey.io/blog/numbered-databases/ （2026-12-09） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Django のテストランナー（`--parallel`） | 1 つの DB サーバの中で、テストの DB を `<名前>_1`・`<名前>_2` のように語尾で分けてコピーする。コピー元とコピーは枠組みが作って消す | 1 つのサーバの中で名前で分け、元の名前を頭に置く形に倣う（決定 2・決定 6）。消す処理は枠組みが DB を知っているから持てるもので、DB を知らない NDF はコマンドで受ける（決定 3） | https://code.djangoproject.com/ticket/36946 、 https://code.djangoproject.com/ticket/32582 （2026-12-09） |
| PRD2 | Rails の並列テスト（`parallelize`） | ワーカーごとに `test-database-0`・`test-database-1` のように番号の語尾で DB を分ける | 名前で分ける形に倣う。番号は使い回されるため、NDF ではスロット番号を名前に使わない（決定 2） | https://api.rubyonrails.org/v7.0.8/classes/ActiveSupport/TestCase.html （2026-12-09） |
| PRD3 | pytest-django と pytest-xdist | ワーカーごとに `test_<名前>_gw0` のように語尾を付けて DB を分ける | 利用先のテストが付ける語尾の例として、接頭辞の後ろに語尾を付ける形を手順書に載せる（決定 2・決定 6） | https://pytest-django.readthedocs.io/en/latest/database.html （2026-12-09） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | Testcontainers の再利用（`testcontainers.reuse.enable`） | 確かめていない | MIT | 確かめていない | 無し（機能は実験的と明記） | 満たさない。コンテナを使い回すだけで DB の名前で分ける仕組みを持たず、CI での利用を想定しない。言語ごとに振る舞いが違う | https://java.testcontainers.org/features/reuse （2026-12-09） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| LIB1 のバージョンと最後のリリースの日付 | 試していない | 要件を満たさないと分かった時点で調べるのを止めた |
| 今の Docker Compose の `down` の参照に「`external` は消さない」の文が残っているか | 検索 `docker compose down --volumes external volumes are never removed reference` | 今の版のページの抜粋にこの文が無く、古い版（v17.12 など）の参照で確かめた。I4 は `external` に頼らず、別のプロジェクトへ打たないことで守る |

調べた量: 候補 7 件・取得の試み 7 回。
