# NDF が起動する会話と処理: Redmine の API キーを取り除く 3 か所を外す（#5591）

変える前の NDF は、Redmine の API キーを 3 か所（`__main__.py` の `redmine.take_key`・`session_env.child_env`・`hub.spawn_env`）で取り除いていた。そのため、ラッパーの会話・作業を任せた AI・起動し直した耐久ワークフローでは Redmine の工程を進められなかった。この設計では、キーを取り除く処理のほうを消す。3 か所を外し、キーを使う時に `ndf` のプロセスの環境から読むようにして、キーをほかの環境変数と同じ経路で子へ渡すようにする。レーンへ環境を確実に届ける仕組みは作らず、届くかは tmux のサーバーの環境に任せる（2026-12-11 の利用者の判断。要求仕様書の「何が起きたか」）。採らなかった案は「決定の記録」に、扱わないことは「範囲外」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[requirements.md](./requirements.md)）にある。

| 語 | この文書での意味 |
| --- | --- |
| ラッパーの会話 | 利用者が `ndf relay run`（`claude` の alias）で始めた claude の会話。ラッパーが会話を起動し、区切りで起動し直す |
| 作業を任せた AI | `ndf` が工程の中で起動する claude・codex などの子のプロセス（環境変数 `NDF_AI_CHILD` が `1`） |
| 見守りプロセスと耐久ワークフロー | 耐久ワークフローは、並列開発計画のレーンの起動と監視を中断しても続きから再開できる処理（`ndf lanes run`）。見守りプロセス（`ndf lanes keep`）は、それを子として起動し、止まったら起動し直す |
| リレーハブ | 並列開発計画のレーンの起動の依頼を受け、tmux のセッションの中にレーンのラッパーを起動するプロセス。ラッパーへ渡す環境は、依頼のキューを処理した `ndf` のプロセス（`hub.drain` を実行したプロセス）の環境 `ctx.environ` から `hub.spawn_env` が作る。依頼を出したプロセスの環境ではない |
| リリースの設定の手順 | リポジトリ固有のリリース手順（`.ndf/release.json` の `steps`）。`ndf release-steps assemble` は、リリース PR を作る前にこの手順を実行する（`trusted_steps.run_steps` → `ndf_settings.run_step`）。これまでは起動の直後にキーを取り除いていたので、手順にキーは渡らなかった。この変更で取り除く処理を外すと、親の環境にキーがある場合、リリースの承認より前の手順にもキーが渡る |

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

- レーンへ環境変数を確実に届けること。リレーハブがレーンを起動するとき、tmux のサーバーがすでに動いていれば、レーンはそのサーバーのグローバル環境を受け継ぐ。そのため、サーバーを起動した後に別のシェル（キーを持つシェル）からレーンの起動を依頼しても、そのシェルのキーはレーンに入らない。レーンで Redmine を使うことは、[#5574](https://github.com/devbasex/ai-plugins/issues/5574) で redmine-cli の設定ファイル（`~/.redmine-cli.yaml`）に任せる
- リリースの設定の手順とテストの設定へ渡す環境を絞ること。資格情報すべての危険は [#5610](https://github.com/devbasex/ai-plugins/issues/5610) で扱う

## 解き方の全体像

この設計では、キーを取り除く 3 か所を消し、キーを使う時に `os.environ` から読むように変える。変えた後は、キーはほかの環境変数と同じく、`ndf` のプロセスから子へそのまま渡る。

| 子 | 環境を作る処理 | この変更の後 |
| --- | --- | --- |
| ラッパーが起動する claude の会話 | `session_env.child_env` | 親の環境のキーが同じ値で入る（受け入れ条件 1） |
| レーンのラッパー | `hub.drain` → `hub.spawn_env` → tmux のクライアントの環境 | キーを空文字で上書きしない（受け入れ条件 2）。tmux のサーバーを新しく起動するときは、キューを処理したプロセスの値がグローバル環境に入る。動いているサーバーでは今のグローバル環境のまま |
| 作業を任せた AI | `run_log.child_process_env`（親の環境に `NDF_AI_CHILD=1` を足す） | `ndf` のプロセスの環境にキーが残るので入る（受け入れ条件 3） |
| 見守りプロセスが起動し直す耐久ワークフロー | `progress/plan/keep.py` の `restart_env` | `restart_env` は表の列 `child`・`keeper` を持つ行だけを外し、Redmine の行は持たないので、見守りプロセスの環境のキーが入る（受け入れ条件 4） |

## 決定の記録

### 決定 1: キーを特別に扱わないため、取り除く 3 か所を消し、使う時に環境から読む

- **決めたこと**: `__main__.py` の `take_key` の呼び出し、`child_env` と `spawn_env` のキーの行を消す。`held_key()` は `os.environ` の `REDMINE_API_KEY`（空文字は無いとみなす）を返す。呼び手の無くなる `take_key`・`_held`・`run_log.add_secret`・`_extra_secrets` も消す
- **理由**: 取り除く処理があるかぎり、キーはどの子にも届かない。環境に残せば、伏せる処理（`secret_values`）は表の `secret: true` で今と同じく値を伏せるので、`add_secret` は要らない
- **採らなかった案**: `take_key` を残し、子を起動する所ごとにキーを戻す。キーを特別に扱う箇所が増え、利用者の決定 1・2（要求仕様書の「何が起きたか」）に反する
- **採らなかった案**: tmux のサーバーの環境に左右されずにレーンへ環境を届ける（Unix ソケットでペインへ渡す・リレーハブの依頼を依頼元だけが処理する）。前の版の設計で検討したが、環境の切り分けを NDF に求めることになり、2026-12-11 に利用者が要求から外した

### 決定 2: 事実と食い違う案内を残さないため、ラッパーの会話向けの案内を消す

- **決めたこと**: `keyed_start_hint` を消し、停止理由を組む 4 か所と `no_key_reason` から、その呼び出しを外す。手順書 `issue-trackers.md` の「`command claude` で始める」回避と「次のプロセスは API キーを持たない」の表を、キーを入れたシェルから始めればラッパーの会話と作業を任せた AI にも届き、レーンは tmux のサーバーの環境しだいである、という説明に書き直す
- **理由**: キーを渡すようにすると、「ラッパーが起動した会話にはキーを渡さない」は事実と食い違う
- **採らなかった案**: `keyed_start_hint` を残して空文字を返す。呼び手の無意味な連結が残る

### 決定 3: 子のコマンドの出力を NDF が結果や AI への入力に入れる所で、キーの値を伏せる

- **決めたこと**: 子へ渡す環境は変えない。子のコマンドの出力を NDF が受け取り、結果の JSON・例外の文・AI のプロンプトに入れる所で、`run_log.redact` を掛けて伏せる。対象は次の 6 か所である
- **伏せる値の求め方**: 伏せる値の一覧は、子を 1 回起動するごとに `run_log.secret_values()` で 1 回だけ求め、`redact(text, secrets)` へ渡して使い回す。子の環境は起動の時に決まるので、途中で求め直す必要は無い
- **伏せる順番**: 末尾だけを出す所では、**出力の全文を伏せてから末尾を切る**。末尾を先に切ると、境目で切れたキーは `secret_values` の値と完全には一致せず、キーの後ろの部分が伏せられずに残るためである

| 出す所 | これまで | この設計では |
| --- | --- | --- |
| リリースの設定の手順の失敗（`ndf_settings.run_step`） | `done.stderr.strip()[-500:]` を `StepFailed` に入れ、`release-steps` の CLI が `result.emit` でそのまま出す | 標準エラーの全文を伏せてから、末尾の 500 文字を切って `StepFailed` に入れる |
| git の失敗（`adapters/git.py` の `_failed`）。通常のリリースの組み立てでは、`assemble._commit` が hook を有効にした作業場所で `git commit` を呼び、hook の標準エラーがここに入る | 標準エラーの全文を `GitError` に入れ（URL の資格情報だけを `mask_urls` で伏せる）、`release.cli._stopped_of` が結果へ出す | 標準エラーの全文を伏せてから `GitError` に入れる。`git` のすべての失敗に効く |
| cross-refactoring のテストの収集の失敗（`domains/crossrefactor/collect.py` の `_collect`） | `proc.stderr.strip()[-400:]` を `CollectError` に入れ、CLI が結果へ出す | 標準エラーの全文を伏せてから、末尾の 400 文字を切る。検証（`verify._passes`）は成否だけを返し、出力を出さないので変えない |
| cross-review のテストの失敗の出力（`domains/crossreview/round_tests.py` の `_output_tail`） | 標準出力と標準エラーの末尾の行を、修正担当の AI のプロンプトに入れる（`drive_tests._fix_tests` が組み、`fixer._fixer_launch` が Claude CLI の引数で渡す） | 標準出力と標準エラーをつないだ全文を伏せてから、末尾の行を切る |
| 作業場所の依存の用意（`ndf worktree deps`。`domains/worktree/deps.py` の `_run_step`） | 設定の `deps.run` のコマンドの標準出力と標準エラーを記録に足し、失敗すると `cli_env.run_deps` が末尾の行を結果の `items` に載せる | コマンドごとに、標準出力と標準エラーの全文を伏せてから記録に足す |
| 手元の環境の検証（`ndf worktree localenv verify`・`healthcheck`。`domains/worktree/localenv.py` の `verify`） | 設定の `branch_probe` の標準出力を、食い違ったときの結果の文に入れる | 標準出力を伏せてから判定に渡す |

- **端末へそのまま流す 2 か所は変えない**: `ndf route test`（`testing/command.py` の `_run_child`）と `ndf worktree testenv test`（`container.run_attached`）は、子の標準出力と標準エラーを呼び手の端末へ直接つなぐ。NDF はこの出力を受け取らず、結果・ログ・記録・コミットにも書かない。子が自分の端末へキーを表示するのは、利用者が同じコマンドを自分のシェルで打ったときと同じである。そのため、この 2 か所は伏せずに、キーが届くことを「人へ残す判断」の C1 に載せる
- **理由**: この変更の前は、`take_key` が起動の直後にキーを環境から外していたので、これらの子にキーは渡らなかった。この変更の後は子にキーが渡るので、子がキーを表示すると、その出力が結果・CI のログ・モデルへの入力へ出る。`result.emit` もこの 6 か所も、値を伏せない。修正担当の AI のプロセスが同じキーを環境に持つことと、モデルへの入力にキーを書き出すことは別の経路で、後者は Value 12（秘密をログ・結果・記録・コミットに書き出さない）に反する。この変更で開く経路なので、この変更の中で塞ぐ。静的解析（`ndf route lint`）は、ログと結果へ書く前に今も `redact_output` を掛けているので変えない
- **費用（Value 2）**: 伏せる処理は、子の 1 回の起動につき、伏せる値の一覧を求める 1 回と、出力の全文への 1 回の照合で済む。出力の行の数によって回数は増えない。テストやリリースの手順の実行時間に比べて小さい
- **採らなかった案**: 子へ渡す環境からキーを外す。手順やテストへ渡す環境を絞ることは [#5610](https://github.com/devbasex/ai-plugins/issues/5610) で、資格情報すべてについて扱う。この設計は書き出しだけを塞ぐ
- **採らなかった案**: CLI が結果を出す所（`result.emit`）で、結果の全体を 1 回伏せる。上の 6 か所のうち 4 か所は結果へ渡す前に末尾を切るので、境目で切れたキーの断片が残る。修正担当の AI のプロンプトも塞げない
- **採らなかった案**: `ndf route test` と `ndf worktree testenv test` で、子の出力を管で受け、1 行ずつ伏せてから端末へ書く。子から見た出力が端末でなくなり、色や対話の動きが変わる。テストがバックグラウンドの子孫（開発用のサーバー・docker compose・ファイルの監視など）を残すと、子孫が管の書き込み側を持ち続ける。読み手のスレッドを最後まで待つと `ndf route test` が戻らなくなり、待たないと出力の末尾を落とす。行ごとに伏せると、行の数だけ照合の費用が増える。NDF が出力を受け取らない経路に、これらの危険を持ち込まない
- **採らなかった案**: 末尾を切ってから伏せる。境目で切れたキーの断片が残る

### 決定 4: リリースの手順が書いたファイルに秘密の値があれば、push の前に止める

- **決めたこと**: `ndf release-steps assemble` は、リリースのコミットを作った後、push の前に、手順が `writes` に申告して変えたファイルの中身を `run_log.secret_spans` で調べる。秘密の値（環境にある秘密の変数の値と、トークンの形）が見つかれば、`AssembleError` で止め、push も PR の作成もしない。止まったときの文には、ファイルのパスだけを書き、値は書かない。`--prs` で PR を取り込む組み立てと通常の組み立ての両方に効く
- **理由**: 組み立ての順番は、手順の実行 → リリースのコミット（`assemble._commit`）→ push（`assemble._build` の `repo_git.run("push", ...)`）→ リリース PR の作成 → リリースの承認、である。手順がファイルへキーを書くと、承認より前の push でリモートのリポジトリへ送られ、公開のリポジトリなら誰でも読める。これは P4（公開のリポジトリへ公開していない情報を置く）に当たり、承認の前に起きるので、承認では防げない。この変更で手順にキーが渡るようになるので、この変更の中で塞ぐ
- **残る危険**: 値をそのままの形で書いた場合しか見つけられない。手順がキーを符号化（base64 など）して書けば通る。この危険は「人へ残す判断」の C1 に載せる
- **採らなかった案**: 承認の後に push する。リリース PR は承認の対象として先に開く必要があり、組み立ての順番を変えることはこの変更の範囲を超える

## 影響と危険

- **働く範囲**: NDF のプラグインを使うすべてのリポジトリ。Redmine を使わないリポジトリでは、キーが無いので動きは変わらない
- **プロジェクトごとに違うもの**: 無し。設定のキーも引数も足さない
- **当たるモード**: すべて

| 壊れうる箇所 | 扱い |
| --- | --- |
| 作業を任せた AI の環境にキーが入り、AI がチケットへ直接書ける | GitHub Issues で `gh` を使える今の状態と同じ扱いにする。書き込んでよいのは既存の書き込みの規則（共通原則 C8）を満たすときだけである。接続先をリポジトリの設定ファイルで変えられないようにする今の検査（`tickets/read.py` の `client_of`）は残す |
| `ndf` の起動の直後にキーを取り除かなくなるので、NDF が打つリポジトリ側のコマンドにキーが渡る。経路と条件は、この表の下の「キーが届くリポジトリ側のコマンド」にある | 受け渡しを絞ることはしない。資格情報すべての受け渡しは [#5610](https://github.com/devbasex/ai-plugins/issues/5610) で扱う。渡る範囲は「人へ残す判断」の C1 に載せ、設計承認ゲートで人が判断する |
| 子のコマンドがキーを表示すると、その出力が `release-steps` の結果・cross-refactoring の収集の結果・`ndf worktree` の結果・cross-review の修正担当の AI のプロンプトへそのまま出る | 決定 3 で、出す前に全文を伏せる。末尾だけを出す所では、伏せてから切る |
| リリースの手順が `writes` のファイルへキーを書くと、承認より前の push でリモートへ送られる | 決定 4 で、push の前に調べて止める |
| 実行ログで、8 文字以上のキーが伏せられなくなる | 伏せる値は `secret_values` が環境から読むので、キーが環境に残れば今と同じく伏せる。`test_redact_output.py` が縛る |
| 開発者のシェルに実物の `REDMINE_API_KEY` があると、テストがそのキーを読む | テストの共通の準備（`plugins/ndf/tests/conftest.py`）でこの変数を外す |
| レーンにキーが届かない（tmux のサーバーがキーの無い環境で起動済み） | 保証しない（範囲外）。サーバーを起動し直せば、キューを処理したプロセスの環境で起動する |
| 既に動いている tmux のサーバー（ソケット `ndf-lanes`。リポジトリをまたいで共有する）が以前のキーを持ったまま、別の Redmine 向けのレーンを起動すると、以前のキーと今回の `REDMINE_URL` が組み合わさる。`new_session_args` は、秘密でない `REDMINE_URL` を `-e` で今回の値にするが、秘密の `REDMINE_API_KEY` は渡さないため、キーだけがサーバーの古い値のまま残る。`issues.redmine.url` は任意の設定で、設定していても今回の URL と一致すれば `client_of` の検査を通る。そのため、以前の Redmine のキーが今回の Redmine へ送られる。同じ番号の別のチケットを読み書きすることもある | この設計では照らし合わせない（要求仕様書の「含まない」の最後の項目）。この変更の前は、リレーハブがキーを空文字にしていたので、この組は起きなかった。この変更で新しく開く経路なので、残る危険として「人へ残す判断」の C1 に載せ、設計承認ゲートで人が判断する。避けるには、別の Redmine 向けのレーンを起動する前に tmux のサーバーを止める（`tmux -L ndf-lanes kill-server`）。承認者が受け入れない場合の対処の案は、レーンへ渡すキーと URL を、キューを処理したプロセスの環境の組として `-e` で渡すことである |
| 作業を任せた AI がキーを受け取るので、`ndf loop acceptance record` の書き込み先が変わる。`show`・`check` も、読む前に `acceptance.ticket_bodies` が保留した記録を本文へ書く。この変更の前は、キーの無い子は確認の記録を手元に保留した（`save_pending`）。この変更の後は、キーを持つ子が `flush_pending` と `issue_body.rewrite` で、過去に保留した分とともに Redmine のチケットの本文へ書く | 既存の分岐をそのまま使い、コードは変えない。利用者のデータ（チケットの本文）を子が書き換えるようになるので、「人へ残す判断」の C3 に載せ、設計承認ゲートで人が判断する |
| [#5574](https://github.com/devbasex/ai-plugins/issues/5574) が同じ Redmine のアダプターを消す予定である | 先に入れた方に後の方が合わせる。この設計の変更は削るものが中心で、競合は小さい |

### キーが届くリポジトリ側のコマンド

この変更の後、親の環境にキーがあれば、次のコマンドにキーが渡る。「常に渡る」経路は親の環境をそのまま渡すので、テストの設定の許可とは関係がない。

| 経路 | 環境を作る所 | キーが渡る条件 | 失敗の出力の行き先 |
| --- | --- | --- | --- |
| `ndf route test`（`test-slot` が打つテストのコマンド） | `testing/command.py` の `_run_child`（`{**os.environ, ...}`） | 常に渡る | 子の出力は呼び手の端末へ直接流れ、NDF は受け取らない。伏せない（決定 3） |
| cross-refactoring のテストの一覧の収集 | `slots.run_command` に `env` を渡さない（`domains/crossrefactor/collect.py` の `_collect`）ので `os.environ` | 常に渡る | 失敗すると標準エラーの末尾が `CollectError` から結果へ出る。決定 3 で全文を伏せてから切る |
| cross-refactoring の検証 | `slots.run_command` に `env` を渡さない（`domains/crossrefactor/verify.py` の `_passes`）ので `os.environ` | 常に渡る | 成否だけを返し、出力は出さない |
| cross-review が選んで打つテスト | `domains/crossreview/round_tests.py` が `slots.allowed_env` で作る | `test.env_allow` でキーの名前を許可したときだけ | 出力の末尾が修正担当の AI のプロンプトへ入る。決定 3 で全文を伏せてから切る |
| 静的解析（`ndf route lint` の suite） | `core/route/lint.py` の `_lint` が `slots.allowed_env` で作る（許可する名前は、リモートの既定ブランチの `test.env_allow` だけから読む） | 既定ブランチの設定の `test.env_allow` にキーの名前を書いたときだけ | 検査の結果とログ。今も `redact_output` で伏せてから書く |
| リリースの設定の手順 | `ndf_settings.step_env`（GitHub の認証の値と `GIT_CONFIG_*` だけを外す） | 常に渡る。リリースの承認より前に、`ndf release-steps assemble` が実行する。実行するコードの出所は下の段落にある | 標準エラーの末尾が `StepFailed` から結果へ出る。決定 3 で全文を伏せてから切る |
| 配布結果の確認のコマンド | `domains/release/delivery_confirm.py` | 設定の `result.env` にキーの名前を書いたときだけ | 確認の結果 |
| 作業場所の依存の用意（`ndf worktree deps` の `deps.run`） | `domains/worktree/container.py` の起動処理が親の環境を引き継ぐ | 常に渡る | 失敗すると出力の末尾の行が結果の `items` へ出る。決定 3 で伏せる |
| 手元の環境の検証（`ndf worktree localenv verify`・`healthcheck` の `branch_probe`・`healthcheck`） | 同上 | 常に渡る | `branch_probe` の標準出力が、食い違ったときの結果の文へ出る。決定 3 で伏せる |
| テスト環境のテスト（`ndf worktree testenv test` の `test_kinds.<kind>.run`） | `container.run_attached`（`{**os.environ, ...}`） | 常に渡る | 子の出力は呼び手の端末へ直接流れ、NDF は受け取らない。伏せない（決定 3） |
| リリースの組み立てで動く git の hook | `adapters/git.py` の起動処理が親の環境を渡す | 常に渡る | hook が失敗すると標準エラーが `GitError` から結果へ出る。決定 3 で伏せる |

リリースの設定の手順で、キーを受け取るコードの出所は、`ndf release-steps assemble` に `--prs` を付けるかで変わる。

| 組み立て方 | 手順を実行するコード | キーを受け取るもの |
| --- | --- | --- |
| `--prs` で PR を取り込む | 固定した本番ブランチの先頭のコミット（`trusted_steps._pulled_steps` が一時の作業場所に取り出す） | 本番に入っているスクリプト |
| 通常の組み立て | `assemble._build` が、組み立て対象の作業ツリーから設定を読み（`decl_mod.load(work.path)`）、そこで手順を実行する | リリースの承認の前の、組み立て対象のコミットに入っているスクリプト |

どちらの場合も、決定 3 で伏せられるのは失敗の出力だけで、手順のスクリプトがキーを読むことは防げない。手順が `writes` に申告したファイルへキーをそのまま書いた場合は、決定 4 が push の前に止める。符号化して書いた場合は止められない。この受け渡しは「人へ残す判断」の C1 で人が判断する。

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
| 2 | `drain` を実行したプロセスの環境（`ctx.environ`）にキーがあるとき、`drain` が偽の起動処理へ渡した環境に同じ値で入る。キーが無ければ `REDMINE_API_KEY` の項目が無い | キーを空文字で入れると落ちる。`drain` が `ctx.environ` 以外の環境を `spawn_env` へ渡すと落ちる |
| 3 | 通常の入口を通った後に `run_log.child_process_env` で作った環境に、同じ値のキーがある | 起動の直後にキーを外すと落ちる |
| 4 | 見守りプロセスの環境にキーがあるとき、`restart_env` の返りに同じ値で入る | `restart_env` か起動の直後でキーを外すと落ちる |
| 5 | `NDF_RELAY_DIR` がある環境でキーが無いとき、停止理由を組む箇所の文に「`command claude`」も「`ndf relay run` が起動した会話」も無い | 案内を残すと落ちる |
| 前提 2（退行） | 環境にある 8 文字以上の `REDMINE_API_KEY` の値が、実行ログで伏せられる | `secret_values` が表の `secret` を読まなくなると落ちる |
| 決定 3（リリースの手順） | `run_step` を同じプロセスで呼び、`ndf_settings` の `subprocess.run` を、非ゼロの終了コードとダミーの標準エラーを返す偽物に差し替える（子のプロセスは起動しない）。環境にダミーの `REDMINE_API_KEY` を置く。(a) キー全体が末尾 500 文字の中にある標準エラー、(b) キーが末尾 500 文字の境目にまたがる標準エラーの 2 通りで、`StepFailed` の文にキーのどの部分（境目の後ろの断片を含む）も無い | 末尾を伏せずに入れると (a) で落ちる。末尾を切ってから伏せると (b) で落ちる |
| 決定 3（git の失敗） | `git._failed` に、ダミーのキーを含む標準エラーを渡すと、返る `GitError` の文にキーが無い（子のプロセスは起動しない） | 標準エラーを伏せずに入れると落ちる |
| 決定 3（作業場所の依存の用意・手元の環境の検証） | `container.Shell` を、ダミーのキーを含む出力と非ゼロの終了コードを返す偽物に差し替えて `deps._run_step` と `localenv.verify` を呼ぶと、記録と判定の文にキーが無い | 出力を伏せずに記録や判定へ渡すと落ちる |
| 決定 4 | 手順の `writes` のファイルにダミーのキーをそのまま書いた作業場所で、push の前の検査を呼ぶと `AssembleError` で止まり、文にファイルのパスがあってキーが無い。キーを含まないファイルでは止まらない（作業場所は一時のディレクトリに作り、push は偽物に差し替える） | 検査を外すか、push の後に検査すると落ちる |
| 決定 3（収集の失敗） | `collect._collect` で `slots.run_command` を、収集の失敗の終了コードと、キーが末尾 400 文字の境目にまたがる標準エラーを返す偽物に差し替えると、`CollectError` の文にキーのどの部分も無い | 末尾を切ってから伏せると落ちる |
| 決定 3（cross-review） | `round_tests._output_tail` に、末尾から落ちる行と、末尾に必ず残る行を持つ `CompletedProcess` を渡す。末尾に残る行には、ダミーのキーと、秘密でない目印の文字列を並べて置く。返りの文にキーが無く、同じ行の目印は残る | 伏せずに切ると落ちる（キーを末尾から落ちる行に置くと、伏せなくても通ってしまうので、末尾に残る行に置く） |

## どこを変えるか

詳細設計はこのセクションに畳む。新設する関数 1（`domains/release/assemble.py` の `_require_no_secrets`。変えたファイルの中身を調べて止めるだけの関数）・シグネチャを変える関数 0 のため（消す関数は `take_key`・`keyed_start_hint`・`add_secret` の 3 つ。`run_step`・`git._failed`・`_collect`・`_output_tail`・`deps._run_step`・`localenv.verify`・`assemble._build` は中身だけを変える）。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/__main__.py` | `redmine.take_key(os.environ)` の行とその説明の注記を消す。ほかに使う所の無い `import os` と、`from ndf.adapters import ...` の `redmine` を消す | 1 |
| `plugins/ndf/src/ndf/adapters/redmine.py` | `take_key`・`_held`・`keyed_start_hint` を消す。`held_key()` は、前は `_held` を返したが、後は `os.environ.get(KEY_ENV)` を返し、空文字なら `None` を返す。`no_key_reason()` は、前は `keyed_start_hint()` を末尾に足したが、後は「API キーが無い（環境変数 `REDMINE_API_KEY` を入れた会話で打つ）」だけを返す。モジュールの説明の `take_key` の行を直す | 1・2 |
| `plugins/ndf/src/ndf/adapters/run_log.py` | `add_secret` と `_extra_secrets` を消し、`secret_values` は環境から読んだ値だけを返す（伏せる値は変わらない） | 1 |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | `child_env` の `out.pop(redmine.KEY_ENV, None)` の行と、ほかに使う所の無い `from ndf.adapters import redmine` を消す | 1 |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | `spawn_env` の `env[redmine.KEY_ENV] = ""` の行と、ほかに使う所の無い `from ndf.adapters import redmine` を消す | 1 |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py`・`domains/records/issues_entry.py`・`domains/records/close_release.py`・`domains/tickets/read.py` | 停止理由の文から `redmine.keyed_start_hint()` の連結を外す。`read.py` の `read_copy` は「キーを持つ会話で `ndf tickets show <番号>` を打つ」だけにする | 2 |
| `plugins/ndf/src/ndf/domains/release/ndf_settings.py` | `run_step` は、標準エラーの全文を `run_log.redact` で伏せてから、末尾の 500 文字を切って `StepFailed` に入れる | 3 |
| `plugins/ndf/src/ndf/adapters/git.py` | `_failed` は、標準エラーの全文を `run_log.redact` で伏せてから `GitError` に入れる | 3 |
| `plugins/ndf/src/ndf/domains/worktree/deps.py`・`domains/worktree/localenv.py` | `_run_step` はコマンドごとに出力の全文を伏せてから記録に足す。`verify` は `branch_probe` の標準出力を伏せてから判定に渡す | 3 |
| `plugins/ndf/src/ndf/domains/release/assemble.py` | `_build` は、リリースのコミットの後、push の前に `_require_no_secrets` を呼ぶ。`_require_no_secrets` は手順の `writes` に当たる変えたファイルを `run_log.secret_spans` で調べ、見つかればパスだけを書いた `AssembleError` を送る | 4 |
| `plugins/ndf/src/ndf/domains/crossrefactor/collect.py` | `_collect` は、標準エラーの全文を伏せてから、末尾の 400 文字を切って `CollectError` に入れる | 3 |
| `plugins/ndf/src/ndf/domains/crossreview/round_tests.py` | `_output_tail` は、標準出力と標準エラーをつないだ全文を伏せてから、末尾の行を切る | 3 |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | セクション 1 の「工程を進められる会話」の行、「ラッパーを通さずに会話を始める」の段落と `command claude` の例、「次のプロセスは API キーを持たない」の表を、決定 2 の説明に書き直す | 2 |
| テスト | `plugins/ndf/tests/conftest.py` で `REDMINE_API_KEY` を外す。`redmine._held` を差し替えるテストは `monkeypatch.setenv`・`delenv` に、`run_log._extra_secrets` を差し替えるテストはその行を消す形に直す。`take_key` のテストと「`command claude` が出る」を確かめるテストは、受け入れ条件 1〜5 のテストへ置き換える。決定 3・4 のテストを `plugins/ndf/tests/` の下の `domains/release/test_release_files.py`・`adapters/test_git.py`・`domains/crossrefactor/test_added_tests_collected.py`・`domains/crossreview/test_crossreview_round_tests.py`・`domains/worktree/test_worktree_envs.py`・`domains/release/test_release_assemble_notes.py` に足す。どれも子のプロセスを起動せず、起動処理を偽物に差し替えるか、メモリ上の値を渡す | 1・2・3・4 |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5591 | 実装する | — | `plugins/ndf/src/ndf/__main__.py`、`plugins/ndf/src/ndf/adapters/redmine.py`、`plugins/ndf/src/ndf/adapters/run_log.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py`、`plugins/ndf/src/ndf/domains/records/issues_entry.py`、`plugins/ndf/src/ndf/domains/records/close_release.py`、`plugins/ndf/src/ndf/domains/tickets/read.py`、`plugins/ndf/src/ndf/domains/release/ndf_settings.py`、`plugins/ndf/src/ndf/adapters/git.py`、`plugins/ndf/src/ndf/domains/worktree/deps.py`、`plugins/ndf/src/ndf/domains/worktree/localenv.py`、`plugins/ndf/src/ndf/domains/release/assemble.py`、`plugins/ndf/src/ndf/domains/crossrefactor/collect.py`、`plugins/ndf/src/ndf/domains/crossreview/round_tests.py`、`plugins/ndf/skills/development-workflow/references/issue-trackers.md`、`plugins/ndf/tests/conftest.py`、`plugins/ndf/tests/adapters/test_redmine.py`、`plugins/ndf/tests/adapters/test_redact_output.py`、`plugins/ndf/tests/domains/relay/test_relay_redmine_key.py`、`plugins/ndf/tests/progress/test_plan_keep.py`、`plugins/ndf/tests/progress/test_run_tickets.py`、`plugins/ndf/tests/core/test_issue_body.py`、`plugins/ndf/tests/domains/backlog/conftest.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_report_redmine.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_leftover_issues.py`、`plugins/ndf/tests/domains/records/test_issues_ticket_states.py`、`plugins/ndf/tests/domains/records/test_close_release_tickets.py`、`plugins/ndf/tests/domains/release/test_acceptance_ensure.py`、`plugins/ndf/tests/domains/release/test_release_files.py`、`plugins/ndf/tests/adapters/test_git.py`、`plugins/ndf/tests/domains/worktree/test_worktree_envs.py`、`plugins/ndf/tests/domains/release/test_release_assemble_notes.py`、`plugins/ndf/tests/domains/crossrefactor/test_added_tests_collected.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_round_tests.py`、`plugins/ndf/tests/domains/tickets/test_read.py`、`plugins/ndf/tests/domains/tickets/test_cli.py`、`plugins/ndf/tests/domains/tickets/test_write.py`、`plugins/ndf/tests/support/tickets_world.py` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| Redmine のキーを取り除く 3 か所を外し、作業を任せた AI を含む子へキーを渡す（決定 1） | C1（秘密に触れる） | Redmine の API キーが、作業を任せた AI に届くようになる。リポジトリ側のコマンドにも届く。`ndf route test`（`test-slot`）、cross-refactoring のテストの収集と検証、リリースの設定の手順（承認より前に実行する）とリリースの組み立てで動く git の hook、`ndf worktree` の依存の用意・手元の環境の検証・テスト環境のテストには、許可の設定によらず常に届く。cross-review のテストと静的解析（`ndf route lint`）には `test.env_allow` で、配布結果の確認には `result.env` で名前を書いたときだけ届く（「影響と危険」の「キーが届くリポジトリ側のコマンド」）。子が表示したキーは、決定 3 で結果・例外の文・修正担当の AI のプロンプトへ入れる前に伏せる。`ndf route test` と `ndf worktree testenv test` は子の出力を端末へ直接流すので伏せず、子がキーを表示すれば端末と、その端末の出力を読む AI に見える（利用者が同じコマンドを自分のシェルで打ったときと同じ）。伏せられるのは出力だけで、子のコードがキーを読むことは防げない |
| リリースの設定の手順へキーを渡す。`--prs` を付けない通常の組み立てでは、リリースの承認の前の、組み立て対象のコミットにあるスクリプトが実行され、キーを受け取る | C1（秘密に触れる）・P4（公開のリポジトリへ公開していない情報を置く） | `--prs` で PR を取り込むときは固定した本番のコミットの手順を、通常の組み立てでは `assemble._build` が組み立て対象の作業ツリーから読んだ手順を実行する。後者では、まだ誰も承認していないスクリプトが実行者の Redmine の API キーを読める。組み立ての順番は、手順の実行 → リリースのコミット → push → リリース PR の作成 → リリースの承認である。手順が `writes` のファイルへキーを書くと、承認より前の push でリモートへ送られ、公開のリポジトリなら誰でも読める。決定 4 は、値をそのまま書いた場合に push の前に止める。符号化して書いた場合は止められず、承認より前に公開される |
| 既に動いているレーンの tmux のサーバーが持つ以前のキーと、今回の `REDMINE_URL` を組み合わせたまま送る（照らし合わせない） | C1（秘密に触れる） | `new_session_args` が `REDMINE_URL` だけを `-e` で今回の値にするので、以前の Redmine のキーが今回の Redmine へ送られうる。`issues.redmine.url` が未設定か、今回の URL と一致すれば `client_of` は止めない。この変更の前はキーを空文字にしていたので起きなかった。避ける操作は、別の Redmine 向けのレーンの前にサーバーを止めることである（「影響と危険」） |
| キーを受け取った作業を任せた AI が、受け入れ条件の確認の記録を Redmine のチケットの本文へ書く。記録するとき（`ndf loop acceptance record`）だけでなく、表示や検査（`ndf loop acceptance show`・`check`）のときも書く | C3（利用者のデータを変える） | この変更の前は、キーの無い子の記録は手元に保留した（`save_pending`）。この変更の後は、子が `flush_pending` と `issue_body.rewrite` で、過去に保留した分とともにチケットの本文を書き換える。`acceptance.ticket_bodies` は、キーがあれば本文を読む前に `flush_pending` を呼ぶので、`show` と `check` で読むだけでも保留した記録が本文へ反映される。子が送るのは、保留した確認の記録を当てた本文の全体である。書く間に人が本文を編集していれば、その編集を上書きすることがある（`acceptance_port.note_overwrites` が結果に載せる）。この設計の推奨は、既存の分岐をそのまま使い、読み出しでの反映も承認することである（キーを持つ人の会話で同じ操作をしたときと同じ振る舞いになる）。承認しない場合の対処の案は、`ticket_bodies` で `flush_pending` を呼ばず、読み出しでは手元の記録を重ねて見せるだけにすることである |
| キーを持った AI が Redmine へ書き込んでよい範囲を、キーの有無ではなく既存の書き込みの規則で決める | C8（GitHub Issues と `issues.primary` を除く課題管理への書き込み） | `issues.primary` に設定していない Redmine のチケットへの書き込みを、人の承認に残す必要がある |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 実際のラッパーの会話にキーが届くこと | 要求仕様書の「リリース後の確認の計画」の条件 1 の手順で、値を出さずに比べる。リリースの後に確かめ、結果を #5591 の本文の「リリース後の確認」に書く |
| 相手役の CLI（codex・kiro）が、受け取った環境をシェルのコマンドへ渡すか | 各 CLI の設定で決まる。NDF が渡すのは CLI のプロセスの環境までである。受け入れ条件 3 は CLI のプロセスの環境で値の一致だけを確かめ、シェルのコマンドへの継承は別の確認結果として、#5591 の本文の「リリース後の確認」に書く（要求仕様書の「リリース後の確認の計画」） |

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
