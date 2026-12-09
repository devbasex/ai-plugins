# テスト環境の共用のストア: DB とキャッシュを 1 組だけ動かし、worktree ごとの接頭辞で分ける

設定の `testenv.shared_store` を書いたリポジトリでは、テスト環境の DB とキャッシュを全部の worktree で 1 組だけ動かし、worktree ごとのデータを NDF が決める接頭辞で分ける。この文書は、その仕組みの決定と理由、常に成り立つ条件、入出力の契約を残す。

**利用先が直すこと（接頭辞の受け取り・`--no-deps`・テンプレートの DB の名前・`drop_command` の見本）と、外すとき・回収・`down` で消える条件の手順は [`worktree` の references/test-execution.md](../../plugins/ndf/skills/worktree/references/test-execution.md) の「共用のストアを使うテスト」が正である。** 個人設定から除く項目は [references/ndf-settings.md](../../plugins/ndf/skills/worktree/references/ndf-settings.md) が正である。ここに書き写さない。消えた worktree の割り当てを回収する仕組みそのものは [ndf-testenv-reclaim.md](ndf-testenv-reclaim.md) が持つ。

## 概要

**共用のストアは、テスト環境とは別の compose プロジェクト 1 つで動く。** worktree のテスト環境のプロジェクト（環境名のプロジェクト）には app などだけが残り、DB とキャッシュのコンテナは worktree の数によらず 1 組になる。worktree のテスト環境は、設定の `shared_network` で共用のストアへつなぐ。

**NDF は worktree ごとにデータの接頭辞を決め、テストへ渡す。** 接頭辞は割り当ての環境名から作る 14 文字の文字列で、割り当て表の行に記録する。テストは DB の名前とキャッシュのキーにこの接頭辞を付ける。

**NDF が消すのは、その worktree の接頭辞のデータだけである。** worktree を外すとき・回収・`down` で、ボリュームを消す条件のときに、設定の `drop_command` でその接頭辞の DB とキーを消す。共用のストアのコンテナとボリュームには、起動（`store-up`）のほかは触れない。

`shared_store` を書かないリポジトリの振る舞いは変わらない（worktree ごとに一式を立て、`down` と回収で破棄する）。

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

## 用語

この文書で使う語（共用のストア・データの接頭辞・テスト環境・テスト環境の割り当て・テスト環境の回収）の定義は、用語集 [docs/glossary/ndf-worktree.md](../glossary/ndf-worktree.md) が正である。この文書の「テストのコマンド」は、`ndf worktree testenv test` が起動する、利用先が設定に書いたテストのコマンドを指す。

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/worktree/testenv_store.py` | 共用のストアの設定を読んで検査する（`parse`）。起動（`start_store`）・生死の確認（`stopped_services`・`strays`・`ensure_running`）・接頭辞のデータを消すコマンドの起動（`drop_prefix`）を持つ。`Target` に依存せず、設定・メインディレクトリ・`container.Shell` だけを受け取る |
| `plugins/ndf/src/ndf/domains/worktree/container.py` | `Shell.services` が、プロジェクトの動いているサービスの名前を 1 回の `docker ps` で返す |
| `plugins/ndf/src/ndf/domains/worktree/testenv_decide.py` | `store_prefix` が環境名からデータの接頭辞を作る |
| `plugins/ndf/src/ndf/domains/worktree/testenv.py` | `assign` が行に `store_prefix` を書く。`up`・`run_test` が走る前に生死を確かめる（`_check_store`）。`test_values`・`compose_values` が接頭辞を渡す。`down`・`_reclaim_one` が消す条件のときに接頭辞のデータを消す（`_discarding`・`_prefix_to_drop`・`_drop_data`）。`StoreError` を `TestenvError` へ包み直す（`_store_errors`） |
| `plugins/ndf/src/ndf/domains/worktree/cli_env.py` | アクション `store-up`（`_te_store_up`）。`env` の出力に `store_prefix` を載せる |
| `plugins/ndf/src/ndf/domains/worktree/merged.py` | マージの後の回収が設定の誤りで止まっても、片付けの記録を返す |
| `plugins/ndf/src/ndf/domains/worktree/ndf_settings.py` | 個人設定の `testenv` から `expose` と `shared_store` を除いて重ねる（`LOCAL_TESTENV_EXCLUDED`） |

依存の向きは `cli_env`・`merged` → `testenv` → `testenv_store` → `testenv_decide`・`container`・`deps` の一方向で、`testenv_store` は `testenv` を参照しない。`cli_env` は `store-up` のときだけ `testenv_store` を直接呼ぶ。

## 背景

これまでのテスト環境は、worktree ごとに DB とキャッシュを 1 組ずつ立てていた。ある利用先のリポジトリでは、並列の開発で 1 日に 26 組が残り、MySQL だけで 1 組あたり 0.5〜1.5GB のメモリを使い、テストがメモリ不足で落ちていた（2026-12-09）。DB を共用する改修を利用先ごとに作ると、同じ DB の名前を使うテストどうしが互いのデータを壊す、マイグレーションの違うブランチがテンプレートの DB を作り直し合う、といった同じ失敗を各リポジトリで踏む。そこで NDF の設定 1 つで共用を選べるようにした。

| 決定 | 理由 |
| --- | --- |
| 共用のストアを別の compose プロジェクトにし、NDF の `store-up` が `docker compose up -d --wait` で起動する | 別のプロジェクトにすれば、worktree のプロジェクトへ打つ `down --volumes` が共用のストアに構造上届かない（Docker Compose の `down` はそのプロジェクトのボリュームだけを消す）。起動を利用者に任せると、止まっていたときの案内に出す手順がリポジトリごとに違う。Testcontainers の再利用は実験的な機能で、DB の名前で分ける仕組みを持たないので使わない |
| データの接頭辞を、環境名の SHA-1 から作る固定長の 14 文字にし、行に記録する | 環境名は同じ worktree なら変わらないので、2 回目のテストにも同じ値が渡る。長さを揃えると、ある接頭辞が別の接頭辞で始まることが無く、前方一致で消しても別の worktree の DB に当たらない。MySQL の DB の名前の上限 64 文字に、テストが付ける語尾の余地が 50 文字残る。スロット番号は使い回され、割り当ての ID は `down` の後に変わるので使わない |
| 接頭辞のデータを消す手段を、設定のコマンド（`drop_command`）にする | NDF は利用先の DB の種類と資格情報を知らない。公開の `expose.open_command` と同じ形にすれば、どの DB でも同じ工程が使える |
| 接頭辞のデータを消せなかった割り当ては解放しない | 今の破棄の失敗（コンテナを消せない）と同じ扱いにすれば、やり直しの経路が既存の回収 1 つで済み、消し残しの記録の形を新しく作らなくてよい |
| キャッシュは DB 番号でなくキーの接頭辞（`<接頭辞>:<キー>`）で分ける | Valkey の DB 番号は既定で 16 個しかなく、スロットの上限 64 に足りない。クラスタの構成では既定で DB 0 しか使えない |
| テンプレートの DB も接頭辞の下（`<接頭辞>_template_<マイグレーションの要約値>` など）に置くよう利用先に求める | worktree を外すときに一緒に消え、マイグレーションの違うブランチどうしが互いのテンプレートの DB を作り直さない |
| 接頭辞のデータを消す条件を、ボリュームを消す条件と同じにする | 共用のモードでの「その worktree のデータ」は接頭辞の DB とキーで、ボリュームに当たる。条件を `discard_volumes` 1 つにすれば、`false` を書いたリポジトリではボリュームと接頭辞のデータの両方が残る |
| 個人設定の `testenv` から `shared_store` と `expose` を除く | `drop_command` は worktree を外すたびに人の操作なしで動く。レビューを通らないファイルからデータを消すコマンドを差し込ませない。`expose` も同じ理由で除く |
| worktree のプロジェクトで共用のサービスが動いていれば、テストを止める | テストのコマンドは利用先が書き、NDF は `--no-deps` を足せない。走る前に確かめれば、worktree ごとに DB が立つ状態へ黙って戻らない |
| 設定の前に取った未解放の行には、次の `assign` で `store_prefix` を書き足す | 開いている worktree を作り直さずに次のテストから共用できる。書き足した行だけを消す対象にすれば、接頭辞を渡していない行のデータへ `drop_command` を打たない |
| 生死の確認を compose でなく、ラベルで絞った `docker ps` で行う | 共用のストアの定義と作業ディレクトリを揃えずに調べられ、共用のストアへ打つ compose を起動 1 つに保てる。照会はプロジェクトごとに 1 回で、サービスの数によらない |

## 仕様

### 集約

| 集約 | 書き換えてよいもの | 値 |
| --- | --- | --- |
| テスト環境の割り当て | `testenv`（`assign`・`down`・`_reclaim_one`） | 環境名・スロット・ポート・データの接頭辞（`store_prefix`） |
| 共用のストアの設定 | 人が共有設定の `testenv.shared_store` に書く。NDF は読むだけ | プロジェクト名・定義のファイル・サービス・接頭辞の環境変数名・消すコマンド |

共用のストアそのもの（コンテナと中のデータ）は NDF の集約ではない。NDF は起動・生死の確認・設定のコマンドの起動だけを行い、中のデータはテストと `drop_command` が書き換える。

### 常に成り立つ条件

| # | 条件 | 破れそうなときの扱い |
| --- | --- | --- |
| I1 | 設定の `services` のコンテナは、共用のストアのプロジェクトでだけ動き、worktree の環境名のプロジェクトでは動いていない | `test`・`up` を止め、動いているサービスの名前と、`--no-deps` で起動するか定義から外す案内を示す |
| I2 | データの接頭辞は環境名から決まる 14 文字で、別の環境名の接頭辞とは一致しない | — |
| I3 | 未解放の別の行（`worktree` が違う行）が同じ接頭辞を持つ間は、その接頭辞のデータを消さない | 接頭辞は消さず、コンテナの破棄と解放は行う |
| I4 | NDF が共用のストアのプロジェクトへ打つ compose は `store-up` の起動だけである。`down`・`stop`・`reap`・回収は worktree の環境名のプロジェクトだけを対象にする。生死の確認は `docker ps` の読むだけの照会である | — |
| I5 | 接頭辞のデータを消せなかった行は解放しない | `down` は失敗を返し、回収は `kept` にして理由を載せる。次の回収でやり直す |
| I6 | 共用のストアのプロジェクト名は、テスト環境の環境名（`<リポジトリ>-wt-` で始まる）と重ならない | 共用のモードの操作をすべて止め、設定の値と理由を示す |

I3 が当たるのは、NDF を通さずに worktree を消した後、同じブランチを別のパスへ作り直した場合である。環境名はリポジトリ名とブランチ名だけから決まるので、古い行と新しい行が同じ接頭辞を持つ。I3 が無いと、古い行の回収が作り直した worktree のデータを消す。同じパスに作り直したときは、`acquire` がそのパスの未解放の行を返すので行は 2 つにならない。detached HEAD の環境名は worktree のパスから作るので、この場面は起きない。

### データの接頭辞

`wt` と、環境名の SHA-1 の 16 進の先頭 12 桁をつないだ 14 文字（`^wt[0-9a-f]{12}$`）。頭を英字にするのは、数字で始まる DB の名前を引用符で囲まないと受けない DB があるためである。

- テストは DB の名前を `<接頭辞>` か `<接頭辞>_<任意>` に、キャッシュのキーを `<接頭辞>:<任意>` にする
- `drop_command` は、`<接頭辞>` と一致する名前と `<接頭辞>_` で始まる名前の DB、`<接頭辞>:` で始まるキーを消すように書く。消す対象が無くても 0 で終わるように書く（2 つの回収が同じ接頭辞を消しても結果が同じになるように）
- 消すときは行の `store_prefix` を使い、環境名から作り直さない。`drop_prefix` は、値がこの形でなければ何も打たずに止める（空や短い接頭辞の前方一致は全部の worktree のデータを消しうるため）

### 割り当てと値の受け渡し

`assign`（`env`・`up`・`test` が呼ぶ）は、共用のモードでは行に `store_prefix` を書く。行に既にあればその値を、無ければ環境名から作った値を書き、ポートの書き込みと同じ 1 回の更新に含める。設定が誤っていれば、スロットを取る前に止まる。

`store_prefix` を持たないまま残る行は、共用のモードを設定する前に解放した行と、設定の後に `assign` を一度も通らずに worktree が消えた行だけである。これらの行のテストは接頭辞を受け取っていないので、接頭辞のデータを消さず、コンテナの破棄と解放だけを行う。

### テストと起動の前の生死の確認

```mermaid
sequenceDiagram
  participant C as 開発者・工程
  participant T as testenv.run_test
  participant S as testenv_store
  participant D as docker
  participant X as テストのコマンド
  C->>T: ndf worktree testenv test --kind stateful
  T->>T: assign（行に store_prefix を記録）
  T->>S: ensure_running
  S->>D: docker ps（共用のストアのプロジェクト。読むだけ）
  S->>D: docker ps（worktree のプロジェクト。読むだけ）
  alt 止まっている・I1 に反する
    S-->>T: StoreError → TestenvError
    T-->>C: stopped（テストは走らない）
  else 動いている
    T->>X: sh -c run（prefix_env=接頭辞）
    X-->>T: 終了コード
    T-->>C: 終了コードをそのまま返す
  end
```

`up` も compose を打つ前に同じ確認を行う。`docker ps` が失敗したときは結果を空として扱うので、共用のストアは「全部止まっている」と読まれ、テストを止める側へ倒れる。消す前の確認（`drop_prefix`）は共用のストアのプロジェクトだけを 1 回照会する。

### 破棄・外す・回収

ボリュームを消す条件（`--volumes` か、`discard_volumes` が無い・`true`）のときは、環境のコンテナがあるかどうかによらず、接頭辞のデータを消してから解放する。共用のモードでは DB とキャッシュが共用のストアにあるので、`up` を打たずに `test` だけを走らせた worktree では、worktree のプロジェクトにコンテナが 1 つも無いことが多い。回収と worktree を外す処理（`close_for_removal`）は `--volumes` を渡さないので、条件は `discard_volumes` だけで決まる。

```mermaid
flowchart TD
  A[down / close_for_removal] --> D{compose の定義があるか}
  D -->|ある| B[compose -p 環境名 down]
  D -->|無い| W{環境のコンテナが<br/>残っていないか}
  W -->|残っている・調べられない| K[解放しない]
  W -->|残っていない| C
  RC[_reclaim_one] --> O{環境のコンテナの持ち主}
  O -->|FOREIGN| KF[kept<br/>接頭辞も消さない]
  O -->|OWN| B2[compose -p 環境名 down]
  O -->|NONE| C
  B -->|失敗| K
  B2 -->|失敗| K
  B -->|通った| C{ボリュームを消す条件か}
  B2 -->|通った| C
  C -->|いいえ| R[解放する]
  C -->|はい| E{行に store_prefix があり<br/>同じ接頭辞の未解放の別の行が無いか}
  E -->|いいえ| R
  E -->|はい| F[生死の確認]
  F -->|止まっている| K2[解放しない]
  F -->|動いている| G[drop_command]
  G -->|0 以外| K2
  G -->|0| R
```

`_drop_data` は、I3 の判定の直前に割り当て表を読み直す。同じ接頭辞を持つ未解放の行が 2 つ残っていた場合、先の行では接頭辞を消さずに解放し、後の行の判定では先の行が解放済みに見えるので、後の行で消す。回収がループの前に読んだ一覧を使うと、2 行とも消さずに解放され、データが残る。

`drop_command` を打つ間は割り当て表のロックを握らない。`drop_command` には時間の上限が無く、握るとその間すべての worktree の `assign` が待たされるためである。そのため、回収が判定してから `drop_command` を打つまでに、同じブランチの worktree を作り直してテストを始めると、そのデータが消えうる。次の `test` が DB を作り直すので、失うのはその回のテストのデータだけである。

## データ・設定

### 共有設定（`.ndf/worktree.json` の `testenv.shared_store`）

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
| `project` | 文字列 | 必須 | 共用のストアの compose プロジェクトの名前。小文字英数・`-`・`_` で英数で始まり、`<リポジトリ>-wt-` で始まらない（I6） |
| `compose_files` | 文字列の配列（1 件以上） | 必須 | 共用のストアの定義。メインディレクトリからの相対パスで、メインディレクトリの外・symlink・無いファイルを指さない |
| `services` | 文字列の配列（1 件以上） | 必須 | 動いていなければテストを止めるサービス。`shared_network` の上ではこの名前がホスト名になる |
| `prefix_env` | 文字列 | 必須 | テストのコマンドへ接頭辞を渡す環境変数の名前（`[A-Za-z_][A-Za-z0-9_]*`） |
| `drop_command` | 文字列 | 必須 | 1 つの接頭辞の DB とキーを消すコマンド。メインディレクトリで `sh -c` で打つ |

形の検査は `testenv_store.parse` が持ち、誤りをすべて 1 つの `StoreError` に並べる（1 回の打ち直しで直せるように）。スキーマ（`plugins/ndf/contracts/schemas/ndf-settings/worktree.schema.json`）は同じ形を定めるが、I6 はリポジトリ名に依存するので `parse` だけが判定する。`drop_command` の値は資格情報を含みうるので、誤りの文に載せない。

個人設定（`.ndf/worktree.local.json`）の `testenv.shared_store` と `testenv.expose` は重ねず、反映しなかった項目（`local_ignored`）に `testenv.shared_store` のように載せる。除いて空になった `testenv` はセクションごと重ねない。

### 割り当て表の行

共用のモードで割り当てた行は `store_prefix`（`^wt[0-9a-f]{12}$`）を持つ。形は `plugins/ndf/skills/worktree/schemas/registry.schema.json` が定める。

### 渡す値

| 渡す先 | 変数 | 値 | いつ |
| --- | --- | --- | --- |
| テストのコマンド | 設定の `prefix_env` | データの接頭辞 | 共用のモードで行に `store_prefix` があるときの `test` |
| worktree の compose の定義 | `NDF_STORE_PREFIX` | データの接頭辞 | 行に `store_prefix` があるときの `up`・`compose-env`・`reach`。設定は読まず、行の値だけを使う |
| `drop_command` | `NDF_STORE_PREFIX`・設定の `prefix_env` | 消す接頭辞 | 消すとき |
| `drop_command` | `NDF_STORE_PROJECT` | 共用のストアのプロジェクト | 消すとき |
| 共用のストアの compose | `NDF_SHARED_NETWORK` | `shared_network` の値（無ければ空文字） | `store-up` |

## 外部連携

| コマンド | 入力 | 出力（結果 JSON） | 失敗 |
| --- | --- | --- | --- |
| `ndf worktree testenv store-up` | 無し（メインディレクトリの設定を読む） | `ok`。`summary` は「共用のストアを起動した: <project>（<services>）」、`metrics` は `project`・`services` | 設定が無ければ `ok` と「適用外」。実行系が無い・起動が 0 以外で終わると `stopped`（`precondition`）で、プロジェクトと終了コード |
| `ndf worktree testenv env` | 既存のまま | 共用のモードでは `items` と `metrics` に `store_prefix` を載せる | 既存のまま |
| `ndf worktree testenv test` | 既存のまま | 既存のまま | 共用のストアが止まっている・I1 に反すると、テストを走らせずに `stopped`（`precondition`） |
| `ndf worktree testenv up` | 既存のまま | 既存のまま | `test` と同じ確認で、compose を打たずに止まる |
| `ndf worktree testenv down [--volumes]` | 既存のまま | 既存のまま | 接頭辞のデータを消せないと `stopped`（`precondition`）。スロットは解放しない |
| `ndf worktree testenv reclaim` | 既存のまま | 1 件ごとの `items[]`。消せなかった行は `kept` で、`reason` にプロジェクト・接頭辞・終了コード | 設定の誤りでは 1 件も回収せずに `stopped`（`precondition`） |
| `ndf worktree merged` | 既存のまま | 回収が設定の誤りで止まったら、`kind` が `testenv`・`swept` が `true`・`result` が `kept` の 1 件を足し、`reason` は「回収しなかった: <設定の誤りの文>」 | 片付け全体は止めない（worktree とブランチの片付けは回収の前に済んでいる） |

`store-up` が打つコマンドは次のとおりで、作業ディレクトリはメインディレクトリである。`-f` には定義のファイルの実体の絶対パスを渡す。

```text
docker compose -p <project> -f <compose_files…> up -d --wait <services…>
```

生死の確認が打つコマンドは次のとおりで、プロジェクトごとに 1 回である。

```text
docker ps --filter label=com.docker.compose.project=<project> --format '{{.Label "com.docker.compose.service"}}'
```

## エラー処理

`testenv_store` の失敗は `StoreError` で返り、`testenv` の境界（`_store_errors`）で `TestenvError` へ包み直す。`cli_env.run_testenv` は両方を受けて `stopped`（`precondition`）にする。`store-up` だけは `testenv` を通らずに `StoreError` を受ける。

| 失敗 | 利用者に見える出力 | 直し方 |
| --- | --- | --- |
| 設定の誤り（項目の欠け・型・I6） | `summary` に `testenv.shared_store.<項目>` と期待する形 | 設定を直して打ち直す |
| 共用のストアが止まっている | `summary` にプロジェクト・止まっているサービス・`shared_network`・`ndf worktree testenv store-up` | `store-up` を打ってから打ち直す |
| worktree のプロジェクトで共用のサービスが動いている（I1） | `summary` にサービスの名前と、`--no-deps` で起動するか依存から外す案内 | そのサービスを止めるか `down` を打ってから打ち直す |
| `drop_command` が 0 以外で終わる | プロジェクト・接頭辞・終了コード。`down` では「スロットは解放していない」を添える | コマンドを直して打ち直す。`down` を打ち直すと compose の `down` は冪等で、消す処理だけがやり直される。回収では次の回収が NONE の経路で消す処理だけをやり直す |

worktree を外す処理（`testenv_sweep.close_for_removal`）は `TestenvError` を受けて理由を返すので、`down` が失敗すると worktree は残る。共用のストアが止まっている間は worktree を外せずスロットも空かないが、スロットの 64 本が尽きる前に止まっていることが利用者に見える。

## セキュリティ

- `drop_command` は人の操作なしで共用の DB のデータを消すため、レビューを通る共有設定からだけ受け、個人設定からは受けない
- `drop_command` の失敗の文には、コマンドの文字列・標準出力・標準エラーを載せない。資格情報（`mysql -p<パスワード>` など）が含まれうるためである
- 消す接頭辞は `^wt[0-9a-f]{12}$` の形だけを受ける。空や短い値で前方一致の削除を打たない
- 消すコマンドの条件の正しさは利用先が持つ。条件を誤ると、同じ共用の DB にあるほかの worktree のデータも消える。手順書の見本は `LIKE` で `_` をエスケープする

## 運用

- 共用のモードを使うリポジトリは、テストが渡された接頭辞を DB の名前とキャッシュのキーに付けるよう、利用先で改修してから設定を書く
- 共用のストアは 1 台のマシンの上の compose プロジェクト 1 つで動く。複数のマシンの間の共用は扱わない
- `discard_volumes: false` のリポジトリでは、外した worktree の接頭辞のデータが残るので手で消す
- `services` に compose の定義に無いサービス名を書いても、`docker ps` は誤りと言わず「止まっている」と返す。`summary` に設定のサービス名が載るので、そこで気づく
- 初回のテストの間に worktree のプロジェクトで DB が立った場合は、次の `test`・`up` で I1 として見つかる

## テスト観点

単体テストはコンテナの実行系（`container.Shell`）を差し替えて書く。テストは `plugins/ndf/tests/domains/worktree/` の `test_worktree_store.py`・`test_worktree_store_errors.py`・`test_worktree_shared_store.py`・`test_worktree_reclaim_kept.py`・`test_worktree_envs.py`・`test_worktree_env_decide.py`・`test_worktree_cli.py`・`test_worktree_merged.py`・`test_worktree_compose_file_paths.py` にある。

| 観点 | 確かめる振る舞い |
| --- | --- |
| コンテナは 1 組 | 3 つの worktree が `test` を打つ間、共用のストアのプロジェクトへ渡る docker の引数は `ps` だけで、worktree のプロジェクトで共用のサービスが動いていれば I1 で止まる |
| 接頭辞の分離と安定 | 2 つの worktree の `test` に違う接頭辞が渡り、同じ worktree の 2 回の `test` には同じ接頭辞が渡る。接頭辞はどの環境名でも 14 文字で `[a-z0-9]` だけからなる |
| 外すときに消す | worktree を外すと、`drop_command` がその worktree の接頭辞でだけ 1 回打たれる |
| 回収で消す | 消えた worktree の接頭辞でだけ `drop_command` が打たれる。コンテナが 1 つも無い（NONE）行でも打たれてから解放される。同じ接頭辞の未解放の 2 行は 1 回の回収で 2 行とも解放され、`drop_command` は 1 回だけ打たれる |
| 共用のストアを守る | `down --volumes` でも docker へ渡る引数に共用のストアのプロジェクト名が現れない |
| 止まっているときの案内 | 共用のストアが動いていないと、`test` はテストのコマンドを起動せずに `precondition` で止まり、`summary` にプロジェクト・サービス・`store-up` が載る |
| 設定しないときは変わらない | `shared_store` が無い設定では、`env`・`up`・`test`・`down`・回収の出力と docker への呼び出しが変わらない |
| 消せないときは解放しない | `drop_command` が 0 以外で終わると、`down` は失敗して行を残し、回収は `kept` を返す |
| 設定の検査 | `project` が `<リポジトリ>-wt-` で始まる・使えない文字を含む・`prefix_env` が環境変数の名前の形でない・定義のファイルが外や symlink を指すと、共用のモードの操作が `precondition` で止まる |
| 設定の前の行 | 共用のモードを設定する前に取った未解放の行で `test` を打つと、行に `store_prefix` が書き足されて渡る。`store_prefix` の無い行では回収が `drop_command` を打たない |
| 個人設定の除外 | 個人設定の `testenv.shared_store` と `testenv.expose` が重ねた後の設定に現れない |
| マージの後の回収 | 回収が設定の誤りで止まっても、`merged` は片付けの記録と `kept` の 1 件を返す |

本物の Docker では、見本の compose と worktree 3 つで次の 2 つを確かめた（2026-12-09、Pull Request [#5496](https://github.com/devbasex/ai-plugins/pull/5496) のマージ前）。3 つの worktree の `test` の後、DB とキャッシュのコンテナは共用のストアのプロジェクトの 2 つ（mysql 1・valkey 1）だけで、worktree のプロジェクトのコンテナは 0 だった。worktree を 1 つ外すと、その接頭辞の DB 2 つとキー 1 つだけが消え、ほかの 2 つの worktree のデータと共用のストアのコンテナ・ボリューム・ネットワークは残った。

未確認のまま残ること: worktree の数だけ DB が増えたときの共用の MySQL のメモリの増え方と、利用先がデータの接頭辞を DB の名前とキーに付ける改修を終えた後の振る舞いは、リリース後に利用先で確かめる。

## 関連リンク

- 元の Issue: [テスト環境の DB とキャッシュを worktree の間で共用し、DB の名前で分けられるようにする（#5456）](https://github.com/devbasex/ai-plugins/issues/5456)
- 実装の Pull Request: [#5496](https://github.com/devbasex/ai-plugins/pull/5496)
- 手順: [references/test-execution.md](../../plugins/ndf/skills/worktree/references/test-execution.md) の「共用のストアを使うテスト」、[references/ndf-settings.md](../../plugins/ndf/skills/worktree/references/ndf-settings.md)
- 回収の仕組み: [ndf-testenv-reclaim.md](ndf-testenv-reclaim.md)
- Docker Compose の `down`: https://docs.docker.com/reference/cli/docker/compose/down/
- MySQL の識別子の長さの上限: https://dev.mysql.com/doc/refman/8.4/en/identifier-length.html
- Valkey の番号付きのデータベース: https://valkey.io/blog/numbered-databases/
