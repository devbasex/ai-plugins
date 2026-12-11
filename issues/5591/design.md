# NDF が起動する会話と処理: Redmine の API キーを取り除く 3 か所を外す（#5591）

変える前の NDF は、Redmine の API キーを 3 か所（`__main__.py` の `redmine.take_key`・`session_env.child_env`・`hub.spawn_env`）で取り除いていた。そのため、ラッパーの会話・作業を任せた AI・起動し直した耐久ワークフローでは Redmine の工程を進められなかった。この設計では、キーを取り除く処理のほうを消す。3 か所を外し、キーを使う時に `ndf` のプロセスの環境から読むようにして、キーをほかの環境変数と同じ経路で子へ渡すようにする。レーンへ環境を確実に届ける仕組みは作らず、届くかは tmux のサーバーの環境に任せる（2026-12-11 の利用者の判断。要求仕様書の「何が起きたか」）。ただし、キーを外したことで新しく開く漏れ口は、この設計で合わせて閉じる。プロジェクトが決めるコマンド（テスト・静的解析・リリースの設定の手順・配布結果の確認のコマンド）には、これまでどおりキーを渡さない（決定 4）。レーンへのキーの扱いは、設計承認ゲートで案 A（レーンにはキーを渡さない。推奨）か案 B（渡して使う時に照合する）を選ぶまで保留する（「保留中の判断: レーンへのキーの扱い」）。採らなかった案は「決定の記録」に、扱わないことは「範囲外」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[requirements.md](./requirements.md)）にある。

| 語 | この文書での意味 |
| --- | --- |
| ラッパーの会話 | 利用者が `ndf relay run`（`claude` の alias）で始めた claude の会話。ラッパーが会話を起動し、区切りで起動し直す |
| 作業を任せた AI | `ndf` が工程の中で起動する claude・codex などの子のプロセス（環境変数 `NDF_AI_CHILD` が `1`） |
| 見守りプロセスと耐久ワークフロー | 耐久ワークフローは、並列開発計画のレーンの起動と監視を中断しても続きから再開できる処理（`ndf lanes run`）。見守りプロセス（`ndf lanes keep`）は、それを子として起動し、止まったら起動し直す |
| リレーハブ | 並列開発計画のレーンの起動の依頼を受け、tmux のセッションの中にレーンのラッパーを起動するプロセス。ラッパーへ渡す環境は、依頼した `ndf` のプロセスの環境から `hub.spawn_env` が作る |
| リリースの設定の手順 | `.ndf/release.json` の `steps` に書く、リポジトリ固有のコマンドの並び。`ndf release-steps assemble` が、承認を求めるリリース PR を組み立てるときに実行する（`domains/release/trusted_steps.py` の `run_steps` → `ndf_settings.run_step`）。つまり、リリースの承認より前に実行される |
| プロジェクトが決めるコマンド | 中身をリポジトリの設定が決め、NDF が実行するコマンド。テストと検査のコマンド（`testing/slots.py` の `run_command` か `testing/command.py` の `_run_child` が起動する）、リリースの設定の手順（環境は `ndf_settings.step_env` が作る）、配布結果の確認のコマンド（`.ndf/project.json` の `result.command`。環境は `domains/release/delivery_confirm.py` の `_limited_env` が作る） |

利用者のシェルにある Redmine の API キーは、次の図の ✕ の所で落ちる。

```mermaid
graph TD
    S["利用者のシェル<br/>REDMINE_API_KEY"] --> N["ndf のコマンド<br/>✕ 起動の直後に環境から取り除く（take_key）"]
    N --> A["作業を任せた AI"]
    N --> K["見守りプロセスと<br/>耐久ワークフロー"]
    N --> H["リレーハブ<br/>✕ キーを空文字で上書きする（spawn_env）"]
    H --> T["レーンの tmux サーバー"]
    T --> W["ラッパー"]
    W --> C["claude の会話<br/>✕ キーを外す（child_env）"]
```

| 落ちる所 | コード（origin/main の f05576d2c8 で grep して確かめた） |
| --- | --- |
| `ndf` の起動の直後 | `plugins/ndf/src/ndf/__main__.py` の 37 行目が `redmine.take_key(os.environ)` を呼ぶ。`take_key`（`plugins/ndf/src/ndf/adapters/redmine.py` の 40 行目）は、キーを `os.environ` から取り除いてモジュールの変数 `_held` に移し、`run_log.add_secret` で伏せる値に足す |
| 子の claude の環境を作る処理 | `plugins/ndf/src/ndf/domains/relay/session_env.py` の `child_env` の 117 行目が `out.pop(redmine.KEY_ENV, None)` でキーを外す |
| レーンのラッパーへ渡す環境を作る処理 | `plugins/ndf/src/ndf/domains/relay/hub.py` の `spawn_env` の 561 行目が `env[redmine.KEY_ENV] = ""` を入れる。この環境は tmux のクライアントのプロセスの環境になり（`domains/relay/tmux.py` の `Tmux.start`）、サーバーを新しく起動するときはそのグローバル環境になる |

キーを使う側は `redmine.held_key()` で `_held` を読む。キーが無くて止まるときの文は `redmine.no_key_reason()` と、`redmine.keyed_start_hint()` を足す 4 か所（`domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` の `read_copy`）が組む。`keyed_start_hint` は、ラッパーの会話（`NDF_RELAY_DIR` がある）なら「`ndf relay run` が起動した会話にはキーを渡さない。キーを入れたシェルから `command claude` で起動した会話で打つ」を返す。

実行ログは、環境変数の表で `secret: true` の変数と、名前が秘密の形の変数の 8 文字以上の値を、環境から読んで伏せる（`plugins/ndf/src/ndf/adapters/run_log.py` の `secret_values`）。`REDMINE_API_KEY` は表で `secret: true` で、名前も `API_KEY` を含むので、環境に残せばこの処理が伏せる。`add_secret` で足す値は、環境から取り除いたキーのためだけにある。

キーと一緒に使う接続先の URL（`REDMINE_URL`）は、これまでレーンへ別の経路で届いていた。リレーハブが tmux のセッションを作る引数（`domains/relay/tmux.py` の `new_session_args`）は、環境変数の表で `secret` が偽で列 `tmux_arg` が偽でない変数を `-e 名前=値` で載せる。`REDMINE_URL` はこれに当たるので、依頼した `ndf` のプロセスの値がセッションへ入る。`REDMINE_API_KEY` は秘密なので `-e` に載らず、届くとすれば tmux のサーバーのグローバル環境からである。これまではキーを空文字で上書きしていたので、2 つが混ざることは無かった。

NDF の tmux のサーバー（ソケット `ndf-lanes`）は起動の設定ファイルを指定しないので、利用者の `~/.tmux.conf` を読む。tmux は新しいセッションの環境を、グローバル環境に、`update-environment` に挙げた名前を今回のクライアントの環境から重ね、最後に `-e` の値を重ねて作る（[tmux のセッション作成処理](https://github.com/tmux/tmux/blob/3.4/cmd-new-session.c#L255-L263)、[tmux の環境の合成処理](https://github.com/tmux/tmux/blob/3.4/environ.c#L232-L244)）。そのため、`-e` に載せない変数でも、利用者が `update-environment` に挙げていれば今回の依頼元の値が入る。サーバーのソケットは `ndf-lanes` の 1 つなので、別のリポジトリ（別の Redmine）のために起動したサーバーを、後のレーンがそのまま使うこともある。

プロジェクトが決めるコマンドへ渡す環境は、これまで次のとおりだった。どれも、キーを `ndf` の起動の直後に取り除いていたので、キーは渡らなかった。

| コマンド | 環境を作る処理 | これまでの扱い |
| --- | --- | --- |
| cross-review のテストと静的解析 | `testing/slots.py` の `allowed_env` で絞り（呼び手は `domains/crossreview/round_tests.py` と `core/route/lint.py`）、`slots.run_command` が起動する | 表で `test_command` が真の名前と、設定 `test.env_allow` の名前（末尾の `*` は前方一致）だけを渡す。`*` や `REDMINE_*` を許可していても、キーは環境に無かった |
| cross-refactoring のテストの一覧の収集と検証 | `domains/crossrefactor/collect.py`・`verify.py` が、環境を渡さずに `slots.run_command` を呼ぶ | 親の環境（`os.environ`）をそのまま渡す |
| `ndf route test` のテスト | `test-slot run` が `testing/command.py` の `_run_child` で起動する | 親の環境（`os.environ`）をそのまま渡す |
| リリースの設定の手順 | `domains/release/ndf_settings.py` の `step_env` | GitHub のトークンと `GIT_CONFIG_*` だけを外す。失敗すると、`run_step` が標準エラーの末尾 500 文字を加工せずに `StepFailed` へ入れ、`release-steps` の結果に出る |
| 配布結果の確認のコマンド | `domains/release/delivery_confirm.py` の `_limited_env` | 表で `result_command` が真の名前と、設定 `result.env` に挙げた名前を `os.environ` から読んで渡す。`result.env` に `REDMINE_API_KEY` を挙げても、キーは環境に無かった |

テストが落ちると、cross-review は出力の末尾を、加工せずに修正担当の AI への入力に入れる（`domains/crossreview/drive_tests.py` の `_fix_tests`）。

### 用語

| 用語 | 意味 |
| --- | --- |
| 停止理由を組む箇所 | Redmine のキーが無くて NDF が処理を止めるときに、止まった理由と次の操作を文にする関数。上の 4 か所と `no_key_reason` |
| tmux のグローバル環境 | レーン専用の tmux サーバー（ソケット `ndf-lanes`）が持つ環境。サーバーを起動したクライアントの環境から作られ、サーバーが動いている間の新しいセッションは、これを受け継ぐ |

## 文脈と制約

- プロジェクト MVV の Value 12 と Issue の決定 1・2 は、NDF がマシンの秘密に関与せず、子には親の環境を受け継がせると定める。Redmine のキーだけを取り除く今の処理は、これに反する
- 子へ渡さない変数（環境変数の表 `plugins/ndf/contracts/domains/env.json` の列 `child` など）と、見守りプロセスが起動し直さない計画の扱いは変えない（2026-12-11 の判断）
- 秘密の値は、今と同じく、ログ・結果の JSON・計画の記録・コミットに書かない
- Redmine の自前の client を外す作業は [#5574](https://github.com/devbasex/ai-plugins/issues/5574) が持つ。この設計は client を残し、キーの読み方だけを変える

## 範囲外

- レーンへ環境変数を確実に届けること。リレーハブがレーンを起動するとき、tmux のサーバーがすでに動いていれば、レーンはそのサーバーのグローバル環境を受け継ぐ。そのため、サーバーを起動した後に別のシェル（キーを持つシェル）からレーンの起動を依頼しても、そのシェルのキーはレーンに入らない。レーンで Redmine を使うことは、[#5574](https://github.com/devbasex/ai-plugins/issues/5574) で redmine-cli の設定ファイル（`~/.redmine-cli.yaml`）に任せる。届いたキーをレーンで使うかどうかは、「保留中の判断: レーンへのキーの扱い」で決める
- Redmine のキー以外の資格情報（`NPM_TOKEN` など）について、プロジェクトが決めるコマンドへ渡す環境を許可リストで絞ること。[#5610](https://github.com/devbasex/ai-plugins/issues/5610) で扱う。Redmine のキーについては、この設計の決定 4 で、これまでどおり渡さない

## 解き方の全体像

この設計では、キーを取り除く 3 か所を消し、キーを使う時に `os.environ` から読むように変える。変えた後は、キーはほかの環境変数と同じく、`ndf` のプロセスから子へそのまま渡る。ただし、プロジェクトが決めるコマンドには渡さない（決定 4）。レーンへのキーの扱いは保留し、設計承認ゲートで案 A か案 B を選ぶ。

| 子 | 環境を作る処理 | この変更の後 |
| --- | --- | --- |
| ラッパーが起動する claude の会話 | `session_env.child_env` | 親の環境のキーが同じ値で入る（受け入れ条件 1） |
| レーンのラッパー | `hub.spawn_env` → `Tmux.start` → tmux のクライアントの環境とセッションの環境 → 起動用のシェル → ラッパー | 保留（「保留中の判断: レーンへのキーの扱い」）。案 A なら、NDF が tmux へキーを渡さず、ラッパーとその子の環境にもキーが無い（判断待ちの受け入れ条件 A-1・A-2）。案 B なら、キーを渡し、使う時に依頼元の組と照合する（受け入れ条件 2・6。案 B の成り立つ条件を満たすように差し替える） |
| 作業を任せた AI | `run_log.child_process_env`（親の環境に `NDF_AI_CHILD=1` を足す） | `ndf` のプロセスの環境にキーが残るので入る（受け入れ条件 3） |
| 見守りプロセスが起動し直す耐久ワークフロー | `progress/plan/keep.py` の `restart_env` | `restart_env` は表の列 `child`・`keeper` を持つ行だけを外し、Redmine の行は持たないので、見守りプロセスの環境のキーが入る（受け入れ条件 4） |
| プロジェクトが決めるコマンド（テスト・静的解析・cross-refactoring のテスト・`ndf route test`・リリースの設定の手順・配布結果の確認のコマンド） | `slots.run_command`・`command._run_child`・`ndf_settings.step_env`・`delivery_confirm._limited_env` | これまでどおりキーを入れない。`test.env_allow` が `*` や `REDMINE_*` でも、`result.env` がキーを名指ししても渡さない（受け入れ条件 7） |

## 決定の記録

### 決定 1: キーを特別に扱わないため、取り除く 3 か所を消し、使う時に環境から読む

- **決めたこと**: `__main__.py` の `take_key` の呼び出しと、`child_env` のキーの行を消す。`spawn_env` のキーの行をどうするかは保留する（決定 3 の「未決」）。`take_key` と `child_env` の行は、選んだ案のレーンの境界のテストが通った後に消す（「保留の間に進めてよい作業」）。`held_key()` は `os.environ` の `REDMINE_API_KEY`（空文字は無いとみなす）を返す。呼び手の無くなる `take_key`・`_held`・`run_log.add_secret`・`_extra_secrets` も消す
- **理由**: 取り除く処理があるかぎり、キーはどの子にも届かない。環境に残せば、伏せる処理（`secret_values`）は表の `secret: true` で今と同じく値を伏せるので、`add_secret` は要らない
- **採らなかった案**: `take_key` を残し、子を起動する所ごとにキーを戻す。キーを特別に扱う箇所が増え、利用者の決定 1・2（要求仕様書の「何が起きたか」）に反する
- **採らなかった案**: tmux のサーバーの環境に左右されずにレーンへ環境を届ける（Unix ソケットでペインへ渡す・リレーハブの依頼を依頼元だけが処理する）。前の版の設計で検討したが、環境の切り分けを NDF に求めることになり、2026-12-11 に利用者が要求から外した

### 決定 2: 事実と食い違う案内を残さないため、ラッパーの会話向けの案内を消す

- **決めたこと**: `keyed_start_hint` を消し、停止理由を組む 4 か所と `no_key_reason` から、その呼び出しを外す。手順書 `issue-trackers.md` の「`command claude` で始める」回避と「次のプロセスは API キーを持たない」の表を、キーを入れたシェルから始めればラッパーの会話と作業を任せた AI にも届き、レーンは tmux のサーバーの環境しだいである、という説明に書き直す
- **理由**: キーを渡すようにすると、「ラッパーが起動した会話にはキーを渡さない」は事実と食い違う
- **採らなかった案**: `keyed_start_hint` を残して空文字を返す。呼び手の無意味な連結が残る

### 決定 3（案 B を選んだときだけ）: キーを別の Redmine へ送らないため、レーンでは依頼元と同じキーと URL の組のときだけ接続する

> **未決（人の判断待ち）**: レーンへのキーの扱いは、設計承認ゲートで案 A か案 B（下の「保留中の判断: レーンへのキーの扱い」）を選ぶまで決めない。保留する範囲は、決定 3 の全体、決定 1 のうち `hub.spawn_env` のキーの行を消すこと、受け入れ条件 2・6 と、それらに基づく「解き方の全体像」のレーンの行、「影響と危険」のレーンの行、「テスト設計」の条件 2・6 と案 A の行、「どこを変えるか」の案ごとの行である。決定 1 のほかの部分（`take_key` と `child_env` のキーの行を消すこと）も、選んだ案のレーンの境界のテストが通るまで入れない（「保留の間に進めてよい作業」）。2026-12-11 の 3 回目の設計レビュー（[#5627](https://github.com/devbasex/ai-plugins/pull/5627)）で、決定 3 には次の問題があると分かった。
> - プロジェクト MVV の Value 12「NDF は秘密の保存・検査・除去をしない」に反する。キーから指紋を作って比べることは、秘密の検査に当たる
> - 指紋を `-e` に載せるので、キーから作った値がプロセスの一覧（`ps`）に出る
> - 照合しても、まだ穴が残る。指紋を作るのは、依頼をキューから処理したプロセスの環境であり、起動を依頼したプロセスの環境とは限らない（`hub.drain` はほかの依頼も処理する）。耐久ワークフローを起動し直すと指紋が落ちうる。組が一致しなくても、キーはラッパーと作業を任せた AI の環境に入る。保存済みのチケットのコピー（`read_copy`）は照合の前に表示される。tmux のデバッグのログに、クライアントとペインの環境が平文で残る

- **決めたこと**:
  - `hub.spawn_env` は、依頼した `ndf` のプロセスの `REDMINE_URL` と `REDMINE_API_KEY` の組の指紋を、環境変数 `NDF_REDMINE_PAIR` に入れる。指紋は `redmine.pair_digest(url, key)`（`url` と `key` を改行でつないだ SHA-256 の先頭 16 文字）で作る。依頼元にどちらかが無ければ空文字を入れる
  - `NDF_REDMINE_PAIR` は秘密ではないので `-e` に載る。`-e` は tmux がセッションの環境を作るときに最後に重なるので、グローバル環境と `update-environment` の値に負けない
  - `redmine.held_key()` は、環境に `NDF_REDMINE_PAIR` があり（空文字を含む）、今の環境の `REDMINE_URL` と `REDMINE_API_KEY` の指紋と違えば、キーが無いとみなして `None` を返す。キーを使う処理はすべて `held_key()` を通るので（`tickets/read.py` の `client_of` と `redmine.Client`）、組が違えばどこからも送らない
  - `redmine.no_key_reason()` は、この場合に「レーンが受け継いだ Redmine の接続先とキーが、起動を依頼した環境のものと違う。キーは送らない（tmux のサーバー `ndf-lanes` を、キーを入れたシェルから起動し直すと揃う）」を返す
  - 環境変数の表に `NDF_REDMINE_PAIR` の行（`secret: false`。`child`・`keeper` は持たない）を足す。ラッパーの会話・作業を任せた AI・起動し直した耐久ワークフローへもそのまま渡り、レーンの中のどのプロセスでも同じ判定になる。リレーハブを通らない起動（利用者のシェルからの `ndf relay run` など）では変数が無く、判定しない
- **理由**: キーの空文字での上書きを外すと、レーンのキーと URL は、グローバル環境・`update-environment` で取り込んだ今回のクライアントの値・`-e` の値から別々に来うる。さらに、ソケットが 1 つなので、同じ環境から来た組でも、別の Redmine のために起動したサーバーのものかもしれない。`client_of` は設定に `issues.redmine.url` が無ければ URL を比べないので、キーが別の Redmine へ送られるか、同じ番号の別のチケットを読み書きする。経路を 1 つずつ塞ぐのではなく、使う時に組を依頼元と比べれば、どの経路から来ても止められる。届くことは保証しない方針（範囲外）のまま、届いた組が今回の依頼のものであることだけを確かめる
- **指紋を `-e` に載せてよい理由**: `-e` の値はプロセスの引数として `ps` で読める。SHA-256 の先頭 16 文字からキーを戻すことはできず、Redmine の API キーは 40 文字の乱数なので総当たりでも求まらない
- **採らなかった案**: `REDMINE_URL` を `-e` から外し、キーと同じグローバル環境から受け取らせる（この PR の前の版）。`update-environment` で URL だけが今回のクライアントから入る経路と、別の Redmine のために起動したサーバーの組をそのまま使う経路が残る
- **採らなかった案**: キーも `-e` で渡す。プロセスの引数は `ps` で読めるので、秘密を載せられない（列 `tmux_arg` の説明。#4304）
- **採らなかった案**: `client_of` で、設定の `issues.redmine.url` を必須にする。Redmine を使う既存のリポジトリの設定を変えさせることになり、URL が同じで別の利用者のキーを持つサーバーの組は止められない

### 決定 4: プロジェクトが決めるコマンドには、これまでどおりキーを渡さない

- **決めたこと**: プロジェクトが決めるコマンドを起動する直前の 4 か所で、`REDMINE_API_KEY` を外す。4 か所とも、新しい関数 `redmine.without_key(base)`（`base` から `KEY_ENV` を除いた新しい辞書を返す）を通す。外す名前と外し方を 1 か所にまとめ、案 A を選んだときの `Tmux._run` も同じ関数を使う
  - `slots.run_command`: 呼び手が渡した環境（`allowed_env` の返り）か、渡さなければ `os.environ` を、`without_key` に通す。cross-review のテスト・静的解析・cross-refactoring のテストの一覧の収集と検証が、これを通る
  - `testing/command.py` の `_run_child`: `os.environ` を `without_key` に通す。`ndf route test` が呼ぶ `test-slot run` が、これを通る
  - `ndf_settings.step_env`: GitHub のトークンと `GIT_CONFIG_*` を外した後の辞書を `without_key` に通す
  - `delivery_confirm._limited_env`: 組み立てた辞書を `without_key` に通す。`result.env` に `REDMINE_API_KEY` を挙げても渡さない
  - `allowed_env` は変えない。許可の設定で残った名前も、起動の直前に `without_key` が外す
- **理由**: これまで起動の直後に取り除いていたので、`test.env_allow` が `*` や `REDMINE_*` でも、リリースの設定の手順でも、キーは渡っていなかった。3 か所を外すだけだと、利用者が選んでいないのに、PR のテストのコードとリリースの設定の手順にキーが渡る。テストが落ちると出力の末尾が修正担当の AI へ、手順が落ちると標準エラーの末尾が `release-steps` の結果へ加工されずに出るので、キーが書き出される（Value 12）。配布結果の確認のコマンドは、配布先の設定に書いたシェルのコマンドである。どのコマンドも Redmine を使わないので、外すのは決定 2 の「止めるのが自明なもの」に当たる。渡さなければ、コマンドはキーを出力できない
- **採らなかった案**: 結果へ載せる前に、出力から秘密の値を伏せる。値を加工して出力する（base64 にするなど）と伏せられず、短い値は誤って別の文字列を伏せる。渡さないほうが、漏れ口を確実に閉じる
- **採らなかった案**: `test.env_allow` に `REDMINE_API_KEY` と名前どおりに書いたときだけ渡す。テストで Redmine を使う求めが無く、失敗の出力が修正担当の AI へ渡る経路の扱いを、別に決める必要が生じる
- **採らなかった案**: Redmine のキー以外の資格情報も、ここで一緒に絞る。この変更が新しく開く経路ではないので、[#5610](https://github.com/devbasex/ai-plugins/issues/5610) に残す

### 保留中の判断: レーンへのキーの扱い

レーンのラッパーは、全レーンで共有する tmux のサーバー（ソケット `ndf-lanes`）の中で動く。そのため、NDF がキーを検査せずに、レーンが受け継いだキーを今回の依頼のものと確かめる方法は無い。設計承認ゲートで、次の 2 案のどちらかを選ぶ。推奨は案 A である。

| | 案 A: レーンにはキーを渡さない（推奨） | 案 B: キーを渡し、使う時に照合する |
| --- | --- | --- |
| すること | NDF がレーンのために打つ tmux のコマンドにキーを渡さず、ラッパーの起動の直前でもキーを外す。レーンで Redmine を使うことは [#5574](https://github.com/devbasex/ai-plugins/issues/5574) の redmine-cli の設定ファイル（`~/.redmine-cli.yaml`）に任せる | 決定 3 の照合を残し、上の「未決」に挙げた穴を塞ぐ |
| 成り立つ条件 | 次の 2 つを両方満たす。(1) NDF がレーンを作成・確認・停止したり、レーンに入力を送ったりするとき（`Tmux.start`・`has`・`kill`・`send`。共通の入口は `Tmux._run`）、その操作に使う tmux へ API キーを渡さない。`Tmux._run` は、渡された環境か、無ければ `os.environ` を、`redmine.without_key` に通してから tmux を起動する。(2) サーバーにすでに残るキーは、新しいレーンへ引き継がない。tmux はセッションの環境をグローバル環境・`update-environment`・`-e` から作り、さらに起動コマンドを利用者の既定のシェルの `-c` で動かす。そのシェルの起動ファイル（zsh の `.zshenv` など）がキーを入れることもある。そこで `new_session_args` は、起動コマンドの先頭に `env -u REDMINE_API_KEY` を付ける。`env` は起動用のシェルの後に動くので、どこから入ったキーも、ラッパーとその子の環境には入らない。過去の tmux のログやサーバーに残ったキーを消すことは、この変更の対象外とする | 次の 2 つを示す必要がある。(1) 依頼元のキーをどこからレーンへ渡すか。(2) その経路で、tmux のクライアントとペインの環境（デバッグのログに残る）にキーを入れないこと。今の受け入れ条件 2 とそのテストは、`spawn_env` の返りに依頼元の生のキーが入ることを求める。その環境は `hub._launch` から `Tmux.start` に渡り、tmux のクライアントの環境になるので、(2) と両立しない。案 B を選ぶときは、受け渡し先と tmux へ渡す環境を決め、その境界に合わせて条件 2 とテストを差し替える。両方が決まるまで、案 B は採れない |
| 残ること | 作業を任せた AI がシェルのコマンドを打つと、そのシェルが利用者の起動ファイルを読み、キーを入れることがある。利用者自身の設定によるもので、NDF の外である | 照合のために、NDF がキーを読み、キーから作った指紋を tmux へ渡す |
| 受け入れ条件 | 条件 2 と 6 を、要求仕様書の「判断待ちの受け入れ条件」の案 A-1・A-2 に差し替える | 条件 2 と 6 を、上の境界に合わせて差し替え、経路の条件を足す |
| MVV と利用者の判断との関係 | 2026-12-11 の利用者の判断「3 か所を外す」のうち、リレーハブの 1 か所を、tmux へ渡す所とラッパーの起動の直前に移して残す。キーを外すだけで、値を読んで比べることはしない | Value 12「NDF は秘密の保存・検査・除去をしない」に反する。キーから作った指紋が、プロセスの一覧（`ps`）に出る |

#### 保留の間に進めてよい作業

`take_key` と `child_env` のキーの行を消すと、レーンの中の `ndf` と会話からも、キーを取り除く処理が無くなる。今のリレーハブの空文字の上書きは tmux のクライアントの環境にしか効かず、キーは秘密なので `-e` にも載らない。そのため、既存のサーバーに残ったキーが新しいレーンへ届き、照合も外す処理も無いまま使われる。また、`has`・`kill`・`send` は呼び手の環境をそのまま tmux へ渡すので、キーが tmux のログに入りうる。

そこで、レーンの境界（選んだ案の変更とそのテスト）が入るまで、`take_key` と `child_env` のキーの行は消さない。保留の間に進めてよいのは、決定 2（古い案内を消す）と決定 4（プロジェクトが決めるコマンドからキーを外す）だけである。決定 1 は、選んだ案のレーンの境界と同じ単位で、境界のテストが通った後に入れる。

## 影響と危険

- **働く範囲**: NDF のプラグインを使うすべてのリポジトリ。Redmine を使わないリポジトリでは、キーが無いので動きは変わらない
- **プロジェクトごとに違うもの**: 無し。設定のキーも引数も足さない
- **当たるモード**: すべて

| 壊れうる箇所 | 扱い |
| --- | --- |
| 作業を任せた AI の環境にキーが入り、AI がチケットへ直接書ける | GitHub Issues で `gh` を使える今の状態と同じ扱いにする。書き込んでよいのは既存の書き込みの規則（共通原則 C8）を満たすときだけである。接続先をリポジトリの設定ファイルで変えられないようにする今の検査（`tickets/read.py` の `client_of`）は残す |
| `ndf` の起動の直後にキーを取り除かなくなるので、テスト・静的解析・cross-refactoring のテスト・`ndf route test` のテスト・リリースの設定の手順・配布結果の確認のコマンドにキーが渡る。失敗の出力から修正担当の AI と `release-steps` の結果へ書き出される | 決定 4 で、`run_command`・`_run_child`・`step_env`・`_limited_env` が `without_key` でキーを外す。受け入れ条件 7 のテストが縛る |
| レーンで、動いている tmux のサーバーのキーと、今回の依頼元の `REDMINE_URL`（`-e` か `update-environment` から入る）が組み合わさり、キーが別の Redmine へ送られる。別の Redmine のために起動したサーバーの組をそのまま使い、同じ番号の別のチケットを読み書きする | 保留（「保留中の判断」）。案 A ならレーンにキーが入らないので起きない（A-2 のテストが縛る）。案 B なら決定 3 の照合で止める |
| NDF がレーンを操作するとき、キーが tmux のクライアントの環境に入り、デバッグのログに残る | 保留（「保留中の判断」）。案 A なら `Tmux._run` が外す（A-1 のテストが縛る）。案 B なら成り立つ条件の (2) で決める |
| 実行ログで、8 文字以上のキーが伏せられなくなる | 伏せる値は `secret_values` が環境から読むので、キーが環境に残れば今と同じく伏せる。`test_redact_output.py` が縛る |
| 開発者のシェルに実物の `REDMINE_API_KEY` があると、テストがそのキーを読む | テストの共通の準備（`plugins/ndf/tests/conftest.py`）でこの変数を外す |
| レーンにキーが届かない | 保証しない（範囲外）。案 A では、レーンには常に届かない。レーンの Redmine は [#5574](https://github.com/devbasex/ai-plugins/issues/5574) で扱う |
| [#5574](https://github.com/devbasex/ai-plugins/issues/5574) が同じ Redmine のアダプターを消す予定である | 先に入れた方に後の方が合わせる。この設計の変更は削るものが中心で、競合は小さい |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | Redmine をチケット管理に使う | キーを入れたシェルから `ndf relay run` で始めた会話で、Redmine の工程を進められる | 無し |
| モバイルアプリ | GitHub Issues。秘密は環境変数かファイル | 動きは変わらない | 無し |
| 業務文書だけ | GitHub Issues。秘密は `gh` や `gws` のファイル | 動きは変わらない | 無し |

### このリポジトリだけの事情

- 無し（このリポジトリの運用で決めた値を、作るものの既定にも設定にも入れない）

## テスト設計

自動のテストは子のプロセスを起動せず、環境を作る関数の返り値と、偽の起動処理が受けた環境を見る。

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 通常の入口（`ndf.__main__` の起動処理）を通った後も `os.environ` に `REDMINE_API_KEY` と `REDMINE_URL` が残り、`child_env` の返りに同じ値で入る | 起動の直後か `child_env` でキーを外すと落ちる |
| 2（保留。案 B のときは境界に合わせて差し替える） | `spawn_env` の返りに、親の環境のキーが同じ値で入り、親に無ければ `REDMINE_API_KEY` の項目が無い | キーを空文字で入れると落ちる |
| A-1（保留。案 A のとき） | 作り物のキーを `os.environ` に置き、偽の `runner` を渡した `Tmux` で `start`・`has`・`kill`・`send` を呼ぶ。`runner` が受けた `env` のどれにも `REDMINE_API_KEY` が無い。`start` に渡す環境（`spawn_env` の返り）にキーがあっても無い | `Tmux._run` で `without_key` を通さない経路を作ると落ちる |
| A-2（保留。案 A のとき） | `new_session_args` の返りの起動コマンドの文字列が `env -u REDMINE_API_KEY ` で始まる。グローバル環境・`update-environment`・起動用のシェルの起動ファイルから入るキーは、tmux とシェルの振る舞いなので自動のテストでは再現せず、この文字列で縛る。実際のサーバーでの確認は、リリース後の確認の計画に置く | 起動コマンドの先頭の `env -u` を消すと落ちる |
| 3 | 通常の入口を通った後に `run_log.child_process_env` で作った環境に、同じ値のキーがある | 起動の直後にキーを外すと落ちる |
| 4 | 見守りプロセスの環境にキーがあるとき、`restart_env` の返りに同じ値で入る | `restart_env` か起動の直後でキーを外すと落ちる |
| 5 | `NDF_RELAY_DIR` がある環境でキーが無いとき、停止理由を組む箇所の文に「`command claude`」も「`ndf relay run` が起動した会話」も無い | 案内を残すと落ちる |
| 6（保留。案 B のとき。案 A なら A-1・A-2 に差し替える） | (a) `spawn_env` の返りの `NDF_REDMINE_PAIR` が、依頼元の組の `pair_digest` と等しく、依頼元にどちらかが無ければ空文字である。(b) `new_session_args` の返りに `NDF_REDMINE_PAIR=` が載る。(c) `NDF_REDMINE_PAIR` がある環境で、キーだけ違う・URL だけ違う（`update-environment` で URL だけ今回の値になった場合）・両方違う（別の Redmine のサーバーの組）・指紋が空文字、の 4 つでは `held_key()` が `None` を返し、`client_of` が接続せずに止まって理由に組が違うことを出す。組が一致すればキーを返す。(d) `NDF_REDMINE_PAIR` が無い環境では、今までどおりキーを返す | `held_key()` の比べを消すか、`spawn_env` で指紋を入れないと落ちる |
| 7 | 作り物の短いキー（`rk1`）を `os.environ` に置き、起動の関数を差し替えて、子へ最終的に渡す `env` にキーが無いことを見る。(a) `slots.run_command` を `env` 無しで呼ぶ（cross-refactoring の経路）と、`allow=("*",)` の `allowed_env` の返りを渡して呼ぶ（cross-review と静的解析の経路）の 2 つで、偽の `subprocess.Popen` が受けた `env`。(b) `command._run_child`（`ndf route test` の経路）で、偽の `subprocess.Popen` が受けた `env`。(c) 偽の `subprocess.run` で `run_step` を呼んだときに受けた `env`。(d) `result.env` に `REDMINE_API_KEY` を挙げた設定で `_limited_env` を呼んだ返り | `without_key` を通さない起動の経路を作るか、4 か所のどれかで `without_key` を外すと落ちる |
| 前提 2（退行・Redmine） | 環境にある 8 文字以上の `REDMINE_API_KEY` の作り物の値を書いた行が、実行ログの出力に残らない | 3 か所を外した後に、キーが伏せる値から漏れると落ちる。`REDMINE_API_KEY` は名前の正規表現（`run_log.SECRET_NAME` の `API_KEY`）にも当たるので、このテストでは表を読むことは確かめられない |
| 前提 2（退行・表の参照） | 表で `secret: true` だが名前が `SECRET_NAME` に当たらない変数（`AWS_ACCESS_KEY_ID`）の 8 文字以上の作り物の値が、実行ログの出力に残らない | `secret_values` が表の `secret` を読まなくなると落ちる |

## どこを変えるか

詳細設計はこのセクションに畳む。新設する関数 1（`redmine.without_key`。数行の純粋な関数。案 B を選べば `redmine.pair_digest` が加わる）・シグネチャを変える関数 0 のため（消す関数は `take_key`・`keyed_start_hint`・`add_secret` の 3 つ）。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/__main__.py` | 選んだ案のレーンの境界と同じ単位で、境界のテストが通った後に、`redmine.take_key(os.environ)` の行とその説明の注記を消す。ほかに使う所の無い `import os` と、`from ndf.adapters import ...` の `redmine` を消す | 1 |
| `plugins/ndf/src/ndf/adapters/redmine.py` | `take_key`・`_held`・`keyed_start_hint` を消す。`held_key()` は、前は `_held` を返したが、後は `os.environ.get(KEY_ENV)` を返し、空文字なら `None` を返す。`no_key_reason()` は、前は `keyed_start_hint()` を末尾に足したが、後は「API キーが無い（環境変数 `REDMINE_API_KEY` を入れた会話で打つ）」だけを返す。モジュールの説明の `take_key` の行を直す | 1・2 |
| `plugins/ndf/src/ndf/adapters/run_log.py` | `add_secret` と `_extra_secrets` を消し、`secret_values` は環境から読んだ値だけを返す（伏せる値は変わらない） | 1 |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | `__main__.py` と同じ順で、`child_env` の `out.pop(redmine.KEY_ENV, None)` の行と、ほかに使う所の無い `from ndf.adapters import redmine` を消す | 1 |
| `plugins/ndf/src/ndf/domains/relay/hub.py`（案 A のとき） | `spawn_env` の `env[redmine.KEY_ENV] = ""` の行と、ほかに使う所の無い `from ndf.adapters import redmine` を消す。キーは `Tmux._run` が外す | 案 A |
| `plugins/ndf/src/ndf/domains/relay/tmux.py`（案 A のとき） | `Tmux._run` が、渡された環境か `os.environ` を `redmine.without_key` に通して tmux へ渡す（`has`・`kill`・`send` にも環境を渡すようになる）。`new_session_args` が、起動コマンドの文字列の先頭に `env -u REDMINE_API_KEY` を付ける | 案 A |
| `plugins/ndf/src/ndf/domains/relay/hub.py`（案 B のとき） | `spawn_env` の `env[redmine.KEY_ENV] = ""` の行を消し、`NDF_REDMINE_PAIR` を入れる。キーの受け渡し先と tmux へ渡す環境は、案 B の成り立つ条件を決めてから書く | 3 |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 停止理由の文から `redmine.keyed_start_hint()` の連結を外す。`read.py` の `read_copy` は「キーを持つ会話で `ndf tickets show <番号>` を打つ」だけにする | 2 |
| `plugins/ndf/contracts/domains/env.json`（案 B のとき） | `NDF_REDMINE_PAIR` の行（`set_by: ndf`・`secret: false`）を足す | 3 |
| `plugins/ndf/src/ndf/adapters/redmine.py`（決定 4 の分） | `without_key` を足す | 4 |
| `plugins/ndf/src/ndf/adapters/redmine.py`（案 B のとき） | `pair_digest` を足す。`held_key()` は `NDF_REDMINE_PAIR` があって今の組の指紋と違えば `None` を返す。`no_key_reason()` はその場合に組が違うことと起動し直す手順を返す | 3 |
| `plugins/ndf/src/ndf/testing/slots.py` | `run_command` が子へ渡す環境を `redmine.without_key` に通す | 4 |
| `plugins/ndf/src/ndf/testing/command.py` | `_run_child` が子へ渡す環境を `redmine.without_key(os.environ)` にする | 4 |
| `plugins/ndf/src/ndf/domains/release/ndf_settings.py` | `step_env` が、GitHub のトークンと `GIT_CONFIG_*` を外した後の辞書を `redmine.without_key` に通す | 4 |
| `plugins/ndf/src/ndf/domains/release/delivery_confirm.py` | `_limited_env` が組み立てた辞書を `redmine.without_key` に通す | 4 |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | セクション 1 の「工程を進められる会話」の行、「ラッパーを通さずに会話を始める」の段落と `command claude` の例、「次のプロセスは API キーを持たない」の表を、決定 2 の説明に書き直す | 2 |
| テスト | `plugins/ndf/tests/conftest.py` で `REDMINE_API_KEY` を外す。`redmine._held` を差し替えるテストは `monkeypatch.setenv`・`delenv` に、`run_log._extra_secrets` を差し替えるテストはその行を消す形に直す。`take_key` のテストと「`command claude` が出る」を確かめるテストは、受け入れ条件 1〜5 のテストへ置き換える。選んだ案のレーンのテスト（案 A なら A-1・A-2、案 B なら差し替えた条件 2・6）を `domains/relay/test_relay_hub.py`（案 B なら `adapters/test_redmine.py` も）に足す。7 のテストを `testing/test_slots.py`・`testing/test_command.py`・`domains/release/test_release_files.py`・`domains/release/test_release_delivery.py` に足す。`test_redact_output.py` に、前提 2 の 2 つの退行テストを足す | 1・2・3・4・案 A |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5591 | 実装する | — | `plugins/ndf/src/ndf/__main__.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/adapters/run_log.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/records/issues_entry.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/contracts/domains/env.json`（案 B のとき）、`plugins/ndf/src/ndf/testing/slots.py`、`plugins/ndf/src/ndf/testing/command.py`、`plugins/ndf/src/ndf/domains/release/ndf_settings.py`、`plugins/ndf/src/ndf/domains/release/delivery_confirm.py`、`plugins/ndf/src/ndf/domains/relay/tmux.py`（案 A のとき）、`plugins/ndf/skills/development-workflow/references/issue-trackers.md`、`plugins/ndf/tests/conftest.py`、`plugins/ndf/tests/adapters/test_redmine.py`、`plugins/ndf/tests/adapters/test_redact_output.py`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`、`plugins/ndf/tests/progress/test_plan_keep.py`、`plugins/ndf/tests/progress/test_run_tickets.py`、`plugins/ndf/tests/core/test_issue_body.py`、`plugins/ndf/tests/domains/backlog/conftest.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_report_redmine.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_leftover_issues.py`、`plugins/ndf/tests/domains/records/test_issues_ticket_states.py`、`plugins/ndf/tests/domains/records/test_close_release_tickets.py`、`plugins/ndf/tests/domains/release/test_acceptance_ensure.py`、`plugins/ndf/tests/domains/tickets/test_read.py`、`plugins/ndf/tests/domains/tickets/test_cli.py`、`plugins/ndf/tests/domains/tickets/test_write.py`、`plugins/ndf/tests/support/tickets_world.py`、`plugins/ndf/tests/domains/relay/test_relay_hub.py`、`plugins/ndf/tests/testing/test_slots.py`、`plugins/ndf/tests/testing/test_command.py`、`plugins/ndf/tests/domains/release/test_release_files.py`、`plugins/ndf/tests/domains/release/test_release_delivery.py` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| Redmine のキーを取り除く処理を外し、作業を任せた AI を含む子へキーを渡す（決定 1）。プロジェクトが決めるコマンドには渡さない（決定 4） | C1（秘密に触れる） | Redmine の API キーが、作業を任せた AI に届くようになる。テストと検査のコマンド・リリースの設定の手順・配布結果の確認のコマンドには、これまでどおり届かない |
| レーンへの Redmine のキーの扱いを、案 A（レーンにはキーを渡さない。推奨）と案 B（キーを渡し、使う時に照合する）から選ぶ。内容と成り立つ条件は「保留中の判断: レーンへのキーの扱い」にある | C1（秘密に触れる）。案 B は MVV の Value 12（秘密の検査をしない）にも反する | 共有する tmux のサーバーでは、レーンが受け継いだキーが今回の依頼のものかを、NDF がキーを検査せずに見分けられない。案 A は 2026-12-11 の利用者の判断「3 か所を外す」を一部取り消す。案 B は、キーから作った指紋がプロセスの一覧（`ps`）に出て、レーンを起動・照合するたびに NDF がキーを読む。どちらも人が決める必要がある |
| キーを持った AI が Redmine へ書き込んでよい範囲を、キーの有無ではなく既存の書き込みの規則で決める | C8（GitHub Issues と `issues.primary` を除く課題管理への書き込み） | `issues.primary` に設定していない Redmine のチケットへの書き込みを、人の承認に残す必要がある |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 実際のラッパーの会話にキーが届くこと | 要求仕様書の「リリース後の確認の計画」の条件 1 の手順で、値を出さずに比べる。リリースの後に確かめ、結果を #5591 の本文の「リリース後の確認」に書く |
| 相手役の CLI（codex・kiro）が、受け取った環境をシェルのコマンドへ渡すか | 各 CLI の設定で決まる。NDF が渡すのは CLI のプロセスの環境までである。リリースの後に、Redmine を使うリポジトリで cross-review を動かして確かめ、結果を #5591 の本文の「リリース後の確認」に書く |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べない | 子のプロセスが親の環境を受け継ぐのは OS の既定の動きで、選ぶ標準が無い |
| 主要な製品 | 調べる | 秘密を持つ環境を子へ渡す扱いを、ほかの AI の CLI と、秘密を読む側の CLI で確かめる |
| ライブラリとサービス | 調べない | 取り除く処理を消すだけで、新しい部品を足さない |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Codex CLI | シェルのコマンドへ渡す環境で、名前に `KEY`・`SECRET`・`TOKEN` を含む変数を既定では外さない（`ignore_default_excludes` の既定は `true`）。外すのは利用者が設定したとき | 名前を見て外さず、利用者の環境をそのまま渡す側に合わせる（決定 1） | https://learn.chatgpt.com/docs/config-file/config-reference （2026-12-10。取得の Tool が要約した文を読んだ） |
| PRD2 | GitHub CLI | 環境変数 `GH_TOKEN` があれば、保存した資格情報より先に使う | 秘密の読み方は CLI に任せ、NDF は環境を渡すだけにする（決定 1） | https://cli.github.com/manual/gh_help_environment （2026-12-10） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| Codex CLI の `inherit` の既定値 | https://learn.chatgpt.com/docs/config-file/config-reference と config-advanced の取得 | 読めた範囲に既定値の記述が無かった。設計の判断には使わない |
