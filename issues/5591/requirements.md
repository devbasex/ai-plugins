# NDF が起動する会話と処理: Redmine の API キーを取り除く 3 か所を外す（#5591）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5591

## 何が起きたか

2026-12-10 に、Redmine をチケット管理に使うリポジトリで、並列開発計画（複数の作業を同時に進める計画）を組もうとした。このとき、Redmine の API キーが、同時に進める作業ごとの会話（レーン）に届かず、レーンでは工程を進められないと分かった（[#5574](https://github.com/devbasex/ai-plugins/issues/5574)）。

変える前の NDF（11.4.x）は、Redmine の API キーだけを、3 か所でわざわざ取り除いていた。利用者は 2026-12-10 に、これからの NDF について次の 3 つを決めた（下の「リクエスト（原文）」の「決定」）。

1. NDF はマシンの秘密に原則として関与しない。秘密を置く場所と読み方は、`gh`・`gws`・`aws` などの各 CLI の管理方法に従う
2. NDF はファイルや環境変数を検査せず、原則として親プロセスの環境をすべて子へ受け継がせる。止めたほうがよいことが自明なものだけは止めてよい
3. NDF は外部サービスの API の操作を自前で実装しない（Redmine は [#5574](https://github.com/devbasex/ai-plugins/issues/5574) で扱う）

### 2026-12-11 の判断（利用者、オーガナイザー経由）

前の版のこの要求仕様書は、シェルごと・同時の依頼ごとにレーンの環境を分けることを NDF に求めていた（前の版の受け入れ条件 14・15）。これは決定 1「NDF は秘密に関与しない」に反し、環境をソケットで受け渡す仕組み・起動の排他・停止の通知などを設計に呼び込んで、設計 PR（[#5627](https://github.com/devbasex/ai-plugins/pull/5627)）のレビューの指摘が止まらない原因になった。利用者は 2026-12-11 に、この要求を次のとおり縮めると決めた。

- 主張は「Redmine のキーを取り除く 3 か所（`take_key`・`session_env`・`hub.spawn_env`）を外す」だけにする
- レーンに環境変数でキーが届くことは保証しない。届くかは、レーンを動かす tmux のサーバーの環境で決まる
- レーンで Redmine を使うことは、[#5574](https://github.com/devbasex/ai-plugins/issues/5574) で redmine-cli の設定ファイル（`~/.redmine-cli.yaml`）に任せる
- 止める変数（環境変数の表 `plugins/ndf/contracts/domains/env.json` の扱い）は変えない
- 「止めるのが自明なものだけ止める」「全部受け継がせる」を規則として作り込むことにはこだわらない

## 種類

機能追加（子へ渡す環境から Redmine の API キーを外す、という今の約束をやめるため。今の約束に戻す直しではない）

## 今の姿

NDF は、利用者が直接起動しない会話や処理を、利用者に代わって起動する。ラッパー（`ndf relay run`）の会話、並列開発計画のレーン、耐久ワークフロー（中断しても続きから再開できる処理）、それを見守って起動し直す見守りプロセス、NDF が作業を任せた AI（codex・kiro などの相手役や worker）である。

これらの子は、親の環境変数をおおむねそのまま受け継ぐ。例外の 1 つが Redmine の API キー（`REDMINE_API_KEY`）で、NDF が次の 3 か所で取り除いている（[#5418](https://github.com/devbasex/ai-plugins/issues/5418) の[決定 8](https://github.com/devbasex/ai-plugins/blob/main/issues/5418/design-decisions.md) による）。

| 取り除く所 | コード（origin/main の f05576d2c8 で確かめた） | 結果 |
| --- | --- | --- |
| `ndf` の起動の直後 | `plugins/ndf/src/ndf/__main__.py` の 37 行目が `redmine.take_key(os.environ)` を呼ぶ | キーが `ndf` のプロセスの環境から消え、そのプロセスが起動するどの子にも渡らない |
| 子の会話の環境を作る処理 | `plugins/ndf/src/ndf/domains/relay/session_env.py` の `child_env`（117 行目） | ラッパーが起動する claude の会話に渡らない |
| レーンのラッパーへ渡す環境を作る処理 | `plugins/ndf/src/ndf/domains/relay/hub.py` の `spawn_env`（561 行目） | キーを空文字で上書きする |

あわせて、キーが無くて NDF が止まるとき、ラッパーの会話では「`ndf relay run` が起動した会話にはキーを渡さない。キーを入れたシェルから `command claude` で起動した会話で打つ」と案内している（`plugins/ndf/src/ndf/adapters/redmine.py` の `keyed_start_hint`）。手順書（`plugins/ndf/skills/development-workflow/references/issue-trackers.md`）も同じ回避を勧めている。

## 何を足すか・変えるか

| | これまで | この変更の後 |
| --- | --- | --- |
| ラッパーの会話・作業を任せた AI・起動し直した耐久ワークフロー | Redmine の API キーが届かない | 親の環境にあれば、同じ値で届く |
| 並列開発計画のレーン | リレーハブが空文字で上書きするので届かない | リレーハブは上書きしない。届くかは、レーンを動かす tmux のサーバーの環境で決まり、NDF は保証しない |
| キーが無いときの案内 | 「`ndf relay run` が起動した会話にはキーを渡さない」と案内する | この案内を出さない |
| 並列開発計画のレーンで受け継いだ Redmine の接続先とキー | 接続先（`REDMINE_URL`）は依頼元の値が入る。キーは空文字で上書きされるので、使われない | 受け継いだ接続先とキーの組が、レーンの起動を依頼した環境の組と一致するときだけ使う。一致しなければ、キーが無いときと同じく Redmine へ接続せずに止まる。キーが別の Redmine へ送られることも、別の Redmine の同じ番号のチケットを読み書きすることも無い |
| プロジェクトが決めるテスト・静的解析・リリースの設定の手順 | `ndf` の起動の直後にキーを取り除くので、キーが渡らない | これまでどおりキーを渡さない。テストの設定の許可（`test.env_allow`）が `*` や `REDMINE_*` でも渡さない |
| 子へ渡さない、ほかの変数 | 環境変数の表の列 `child` などが決める | 変えない |

## 今の利用者への影響と互換

コマンド・引数・結果の JSON の項目は変わらない。変わるのは次の 2 つである。

- Redmine の API キーが、ラッパーの会話・作業を任せた AI・起動し直した耐久ワークフローに届くようになる。作業を任せた AI の環境にもキーが入り、`gh` の資格情報をファイルから読めるのと同じ扱いになる
- キーを入れたシェルから `ndf relay run` で会話を始めれば、その会話で Redmine の工程を進められる。これまで勧めていた「`command claude` で始める」回避は要らなくなる

## なぜ困るか

- Redmine をチケット管理に使うリポジトリでは、ラッパーの会話で工程を進められず、利用者がラッパーを避けて会話を始め直す必要がある
- NDF が Redmine のキーだけを特別に取り除くので、決定 1・2 と食い違い、Redmine をレーンで扱う設計（#5574）が NDF の側の仕組みに引きずられる

## 目的

- この変更により、NDF は Redmine の API キーを特別に扱わなくなり、親の環境にあるキーはほかの環境変数と同じ経路で子へ渡る（決定 1・2 に合わせるため）

## 対象範囲

含む:
- Redmine の API キーを取り除く 3 か所（`ndf` の起動の直後の `take_key`・`session_env.child_env`・`hub.spawn_env`）を外すこと
- キーが無いときの案内のうち、「`ndf relay run` が起動した会話にはキーを渡さない」の部分と、手順書の同じ回避の説明を外すこと
- 3 か所を外すことで新しく開く次の 2 つの漏れ口を閉じること。レーンで、依頼元と違うキーと接続先の組を使うこと（受け入れ条件 6）。プロジェクトが決めるテスト・静的解析・リリースの設定の手順へキーが渡り、失敗の出力から書き出されること（受け入れ条件 7）

含まない:
- レーンで Redmine を使うこと。[#5574](https://github.com/devbasex/ai-plugins/issues/5574) で redmine-cli の設定ファイル（`~/.redmine-cli.yaml`）に任せる
- レーンへ環境変数を確実に届けること（tmux のサーバーの環境に左右されない受け渡し）
- 子へ渡さない変数の扱いを変えること（環境変数の表の今の扱いのまま）
- Redmine の自前の client を外すこと（[#5574](https://github.com/devbasex/ai-plugins/issues/5574) で扱う）
- Redmine のキー以外の資格情報（`NPM_TOKEN` など）について、リリースの設定の手順へ渡す環境を許可リストで絞ること（[#5610](https://github.com/devbasex/ai-plugins/issues/5610) で扱う）

## 前提

- 前提 1: この変更の後も、NDF が秘密を守るのは、ログ・結果の JSON・計画の記録・コミットへの書き出しだけとし、同じ利用者の権限で動くプロセスからは守らない（`gh` の資格情報と同じ扱い。決定 1・2 から推した）
- 前提 2: 実行ログは、今も環境変数の表で `secret: true` の変数（`REDMINE_API_KEY` を含む）の 8 文字以上の値を、環境から読んで伏せる（`plugins/ndf/src/ndf/adapters/run_log.py` の `secret_values`）。キーを環境に残しても伏せ方は変わらない
- 前提 3: 子へ渡さない変数・見守りプロセスが起動し直さない計画・計画の記録に書かない値の扱いは変えず、今の自動テストが縛る

## 受け入れ条件

- [ ] 1. 前提: シェルに `REDMINE_API_KEY` と `REDMINE_URL` がある
      操作: そのシェルから `ndf relay run` でラッパーの会話を始める
      結果: 会話の claude のプロセスの環境に、2 つの変数がシェルと同じ値である
- [ ] 2. リレーハブ（レーンの起動の依頼を受け、tmux のセッションの中にレーンのラッパーを起動するプロセス）がラッパーへ渡す環境（`hub.spawn_env` が作る）で、`REDMINE_API_KEY` を空文字にしない。起動を依頼した `ndf` のプロセスの環境にキーがあれば同じ値で入り、無ければ入れない（空文字で入れると、tmux のサーバーのグローバル環境にあるキーを打ち消す）
- [ ] 3. `REDMINE_API_KEY` を持つ環境で `ndf` が作業を任せた AI（環境変数 `NDF_AI_CHILD` が `1` の子）を起動すると、その子の環境に同じ値の `REDMINE_API_KEY` がある
- [ ] 4. 見守りプロセスの環境に `REDMINE_API_KEY` があるとき、見守りプロセスが起動し直した耐久ワークフローの環境に、同じ値の `REDMINE_API_KEY` がある
- [ ] 5. ラッパーが起動した会話で Redmine のキーが無いとき、NDF が止まって出す説明に「`ndf relay run` が起動した会話にはキーを渡さない」の案内が出ない
- [ ] 6. レーンの中で NDF が Redmine へ接続するのは、レーンが受け継いだ `REDMINE_URL` と `REDMINE_API_KEY` の組が、レーンの起動を依頼した `ndf` のプロセスの組と一致するときだけである。一致しないとき（キーだけ違う・接続先だけ違う・両方違う）と、依頼元にどちらかが無かったときは、接続せずに止まり、受け継いだ組が依頼元と違うことを理由に出す。組が tmux のサーバーのグローバル環境・tmux の設定 `update-environment` で取り込んだ値・セッションを作る引数のどこから来ても同じである
- [ ] 7. `ndf` のプロセスの環境に `REDMINE_API_KEY` があっても、プロジェクトが決めるテスト・静的解析のコマンド（cross-review のテスト、cross-refactoring のテストの一覧の収集と検証、`ndf route test` のテストを含む）と、リリースの設定の手順（`.ndf/release.json` の `steps`。`ndf release-steps assemble` が承認を求めるリリース PR を組み立てるときに実行する）と、配布結果の確認のコマンド（`.ndf/project.json` の `result.command`）の環境には入らない。テストの設定の許可（`test.env_allow`）が `*` や `REDMINE_*` でも、確認のコマンドへ渡す名前の設定（`result.env`）が `REDMINE_API_KEY` を名指ししても入らない

### 判断待ちの受け入れ条件

条件 2 と 6 は、レーンへのキーの扱い（設計書の「保留中の判断: レーンへのキーの扱い」）を設計承認ゲートで決めるまで保留する。保留の間は、条件 2 も 6 も実装しない。条件 1・3・4 を満たすためにキーを取り除く処理（`take_key` と `session_env`）を外すことも、選んだ案のレーンの境界が入り、そのテストが通るまで行わない。先に外すと、レーンの中でもキーを取り除く処理が無くなり、共有する tmux のサーバーに残ったキーがレーンで使われるためである。利用者が案 A（レーンにはキーを渡さない）を選んだときは、条件 2 と 6 を次の 2 つに差し替え、差し替えた事実をこの文書に残す。

- 案 A-1: NDF がレーンを作成・確認・停止したり、レーンに入力を送ったりするとき、その操作に使う tmux へ API キーを渡さない。過去の操作で tmux のサーバーやログに残ったキーを消すことは、この変更の対象外とする
- 案 A-2: tmux のサーバーにすでにキーが残っていても、また利用者のシェルの起動ファイル（zsh の `.zshenv` など）がキーを設定していても、新しく起動したレーンのラッパーと、ラッパーが起動する会話・作業を任せた AI の環境には `REDMINE_API_KEY` が無い。作業を任せた AI が打つシェルのコマンドが、利用者の起動ファイルからキーを入れることは、利用者の設定によるもので、この条件の外である

利用者が案 B を選んだときは、依頼元のキーをどこからレーンへ渡すかと、その経路で tmux のクライアントとペインの環境にキーを入れないことを、先に決める。今の条件 2 は、リレーハブが tmux へ渡す環境に依頼元の生のキーが入ることを求めているので、この境界と両立しない。決めた境界に合わせて条件 2 と 6 を差し替え、差し替えた事実をこの文書に残す。

条件 6・7 は、2026-12-11 の設計レビュー（[#5627](https://github.com/devbasex/ai-plugins/pull/5627)）の指摘を受けて足した。3 か所を外すだけでは、レーンでキーが別の Redmine へ送られることと、テストやリリースの手順の失敗の出力にキーが書き出されることが新しく起きるためである。条件 1〜5 の文は変えていない。

同じ日の 2 回目のレビュー（[#5627](https://github.com/devbasex/ai-plugins/pull/5627)）の指摘を受けて、条件 6・7 の文を次のとおり変えた。

- 条件 6: ~~レーンのラッパーは、`REDMINE_URL` を、`REDMINE_API_KEY` と同じ tmux のサーバーの環境から受け取る。依頼した `ndf` のプロセスの `REDMINE_URL` を、tmux のセッションを作る引数で渡さない~~ → 上の文へ変更（2026-12-11）。tmux は利用者の設定 `update-environment` に挙げた変数を今回の依頼元から取り込むので、引数で渡さないだけでは接続先だけが入れ替わる。さらに、同じ環境から来た組でも、別の Redmine のために起動した tmux のサーバーのものかもしれない。そのため、経路ではなく、使う時に組を依頼元と比べる条件にした
- 条件 7: 対象に、cross-refactoring のテストの一覧の収集と検証、`ndf route test` のテストを足した（2026-12-11）。これらはテストの設定の許可を通らず、親の環境をそのまま渡していたため

同じ日の 4 回目のレビュー（[#5627](https://github.com/devbasex/ai-plugins/pull/5627)）の指摘を受けて、条件 7 の対象に、配布結果の確認のコマンド（`result.command`）を足した（2026-12-11）。このコマンドは `result.env` に挙げた名前を利用者の環境から読んで渡すので、キーを名指しすれば渡っていた。足す前の条件 7 の文は「〜と、リリースの設定の手順（…）の環境には入らない。テストの設定の許可（`test.env_allow`）が `*` や `REDMINE_*` でも入らない」である

## 非機能の条件

| 大項目 | 条件 |
| --- | --- |
| セキュリティ（書き出し） | 秘密の値をログ・結果の JSON・計画の記録・コミットに書かない今の扱いを変えない（前提 2・3。今の自動テストが縛る） |
| セキュリティ（守る相手） | 同じ利用者の権限で動くプロセス（作業を任せた AI を含む）からは守らない（前提 1） |

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる（互換あり）。コマンド・引数・結果の JSON は変わらない。NDF が起動する子が受け取る環境変数に Redmine の API キーが加わり、キーが無いときの停止の理由の文から、ラッパーの会話向けの案内が消える |
| データ | 変わらない |
| 既存の振る舞い | Redmine を使うリポジトリで、ラッパーの会話・作業を任せた AI・起動し直した耐久ワークフローがキーを受け取る。レーンは、tmux のサーバーの環境にキーがあれば受け取る |
| 既存の振る舞い（テストとリリースの手順） | 変わらない。`ndf` の起動の直後にキーを取り除かなくなるが、テスト・静的解析のコマンドとリリースの設定の手順には、これまでどおりキーを渡さない（受け入れ条件 7）。ほかの資格情報の扱いは [#5610](https://github.com/devbasex/ai-plugins/issues/5610) で扱う |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/adapters/test_redmine.py plugins/ndf/tests/adapters/test_redact_output.py plugins/ndf/tests/domains/relay/test_relay_redmine_key.py plugins/ndf/tests/progress/test_plan_keep.py plugins/ndf/tests/progress/test_run_tickets.py plugins/ndf/tests/domains/tickets plugins/ndf/tests/domains/records plugins/ndf/tests/domains/release/test_acceptance_ensure.py plugins/ndf/tests/core/test_issue_body.py plugins/ndf/tests/domains/backlog plugins/ndf/tests/domains/crossreview/test_crossreview_report_redmine.py plugins/ndf/tests/domains/crossreview/test_crossreview_leftover_issues.py plugins/ndf/tests/domains/relay/test_relay_hub.py plugins/ndf/tests/testing/test_slots.py plugins/ndf/tests/testing/test_command.py plugins/ndf/tests/domains/release/test_release_files.py plugins/ndf/tests/domains/release/test_release_delivery.py -q -n 4` |
| 手動確認 | 下の「リリース後の確認の計画」のとおり |

受け入れ条件ごとのテスト:

| 受け入れ条件 | テストのファイル（`plugins/ndf/tests/` の下） |
| --- | --- |
| 1・2・3 | `domains/relay/test_relay_redmine_key.py` |
| 4 | `progress/test_plan_keep.py` |
| 5 | `domains/tickets/`、`domains/records/`、`domains/release/test_acceptance_ensure.py`、`progress/test_run_tickets.py` |
| 6（保留） | 選んだ案に合わせて決める。案 A なら `domains/relay/test_relay_hub.py` |
| 7 | `testing/test_slots.py`、`testing/test_command.py`、`domains/release/test_release_files.py`、`domains/release/test_release_delivery.py` |

## リリース後の確認の計画

配ったバージョンで確かめ、結果をこの Issue（ https://github.com/devbasex/ai-plugins/issues/5591 ）の本文の「リリース後の確認」に書く。Issue に書くのは、条件ごとの一致・不一致、確かめた日付、バージョン、確かめた手段だけである。下のコマンドの出力（ハッシュの値）は、手元で比べるためだけに使い、Issue にもほかの記録にも転記しない。キーと接続先から作った固定の値なので、公開すると同じキーを使っているかを第三者が見分けられる。確かめていない条件は、済んだと記録しない。値そのものは表示しない。比べるときは、変数ごとに「未設定」「空文字」「値のハッシュの先頭 12 文字」のどれかを出す次のコマンドを使う。zsh など bash 以外のシェルでもそのまま貼れるように、`bash -c` で bash に実行させる（bash は呼んだシェルの環境変数を受け継ぐので、比べる値は変わらない）: `bash -c 'for v in REDMINE_API_KEY REDMINE_URL; do if [ -z "${!v+x}" ]; then echo "$v 未設定"; elif [ -z "${!v}" ]; then echo "$v 空文字"; else printf "%s " "$v"; printf "%s" "${!v}" | sha256sum | cut -c1-12; fi; done'`

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 1. 利用者が Redmine の 2 つの変数を入れたシェルから `ndf relay run` で会話を始め、シェルと会話の中で上のコマンドの出力が一致する | 配ったバージョン | このリリースの後 |
| 3. Redmine を使うリポジトリで cross-review を動かし、相手役の CLI（codex など）が動いている間に、そのプロセスの環境の 2 つの変数を、上と同じ形で手元のシェルの値と比べて一致する。チケットを読めるかでは確かめない（キーが無くても、保存済みのコピーが表示されるため）。Linux では、プロセスの番号を `pgrep -n codex` で求め、`bash -c 'p=<番号>; for v in REDMINE_API_KEY REDMINE_URL; do x=$(tr "\0" "\n" < /proc/$p/environ \| grep "^$v="); if [ -z "$x" ]; then echo "$v 未設定"; elif [ -z "${x#*=}" ]; then echo "$v 空文字"; else printf "%s " "$v"; printf "%s" "${x#*=}" \| sha256sum \| cut -c1-12; fi; done'` を打つ。相手役の CLI がその環境をシェルのコマンドへ渡すかは CLI の設定で決まり、この確認の外である（設計書の「未確認のまま残ること」） | 配ったバージョン | このリリースの後、Redmine を使うリポジトリで初めて cross-review を動かした時 |
| 4. Redmine の接続先とキーを持つ見守りプロセスが中断した計画を起動し直した時に、起動し直した耐久ワークフローで Redmine の工程が進む | 配ったバージョン | このリリースの後、初めて起動し直しが起きた時 |
| 案 A を選んだとき: A-2. tmux のサーバー `ndf-lanes` にキーが残った状態か、起動ファイルでキーを設定したシェルの状態で、新しいレーンを起動する。ラッパーのプロセスの環境を、条件 3 と同じコマンドで調べ、`REDMINE_API_KEY 未設定` が出る | 配ったバージョン | このリリースの後、初めてレーンを起動した時 |
| 2・5・6・7・A-1. リリースの前の自動テストで確かめる。配ったバージョンでは、条件 1 の確認の中で会話が普段どおり始まることを合わせて見る | 配ったバージョン | このリリースの後 |

## 境界

| 区分 | 内容 |
| --- | --- |
| 確認してから行う | 子へ渡す環境から秘密を取り除く処理を外すこと。プロジェクトの MVV（`.ndf/mvv.md`）が人の承認を必ず求める操作のうち、「秘密に触れる」に当たるため、設計承認ゲートで利用者が確かめる |
| 行わない | 秘密の値をファイルへ保存する・別の保管場所へ写す処理を足すこと（決定 1）。子へ渡さない変数の扱いを変えること（2026-12-11 の判断） |

## リクエスト（原文）

Issue の本文（書き手: 起票者。「決定」のセクションは、利用者の決定として起票者が記録した文。日付: 2026-12-11 05:27 JST に作成）

<details>
<summary>本文</summary>

```text
## 決定（2026-12-10、利用者）

1. **NDF はマシンの秘密に原則として関与しない。** 秘密の置き場所と読み方は、`gh`・`gws`・`aws` など、それぞれの CLI の管理方法に従う
2. **NDF はファイルや環境変数を検査せず、原則として親プロセスのものをすべて子へ受け継がせる。** 止めたほうがよいことが自明なものだけは止めてよい
3. **NDF は外部サービスの API の操作を自前で実装しない。** Redmine は、保守されている CLI があれば操作をそれに任せる。無ければ NDF とは別に作る（ai-plugins の 1 つのプラグインとして、CLI か MCP の一方か両方で）

下の「決めること」の 5 項目と、コメントで足した論点（AI へ届ける範囲・資格情報を持つのは誰か）は、この決定で決着した。決めることとして残るのは、2 の「止めるのが自明なもの」の一覧と、今の NDF の中で秘密ごとに分けている扱い（`keep.py` の `counted_secrets`・`session_env.py` の Redmine のキーの除去など）をどこまで外すかである。

### Redmine の CLI

[aarondpn/redmine-cli](https://github.com/aarondpn/redmine-cli)（Go・MIT）は保守されている（2026-12-10 時点で最新 v2.20.3 が 2026-11-30、2026-09-01 以降のコミット 78、コントリビューター 7）。チケットの作成・更新・注記・クローズ・再オープンのコマンドと、MCP のサーバー（`redmine mcp serve`。既定は読み取りだけで、ツールごとの許可と拒否を設定できる）と Agent Skill を持つ。資格情報は `redmine auth login` で `~/.redmine-cli.yaml` に置くか、環境変数 `REDMINE_SERVER`・`REDMINE_API_KEY` で渡す。NDF の Redmine の操作をこれに任せられるかは #5574 で確かめる。

## 起きていること

NDF には「並列開発計画のレーンなど、利用者が直接起動しない会話や実行に、秘密をどう届けるか」を定めた決まりが 1 か所に無い。秘密の種類ごとに、別々の場所で別々に扱いを決めている。

#5574（Redmine の API キーがレーンに届かない）の設計は、この決まりが無いまま Redmine のキーだけを解こうとした。その結果、キーのファイル・接続先の記録・起動の値のファイルなどの仕組みが積み重なり、設計 PR #5576 は文書だけで +2,346 行になった。設計承認ゲートで変更を求め、書き直しを止めている（2026-12-10）。

## 今の扱い（ndf 11.4.1 のコードから）

| 秘密 | ありか | レーンへの届き方 | 見守りプロセスが起動し直した後 |
| --- | --- | --- | --- |
| GitHub（`gh`） | ファイル（`GH_CONFIG_DIR` の下） | 場所だけを渡し、`gh` が自分で読む | 届く。場所は `start.json` に残る |
| Claude（サブスクリプション） | ファイル（`CLAUDE_CONFIG_DIR` の下） | 同上 | 届く |
| AWS（プロファイル） | ファイル（`~/.aws`）と `AWS_PROFILE` | 同上 | 届く |
| GCP | `GOOGLE_APPLICATION_CREDENTIALS` が指すファイル | 同上 | 届く |
| Claude の API キー・AWS のアクセスキー・LLM ゲートウェイの認証 | 環境変数だけ | 受け継げば届く | 保存できないので、始めた環境にあった計画は起動し直さない（`progress/plan/keep.py` の `counted_secrets`、`keep_decide.restartable`） |
| Redmine の API キー | 環境変数だけ | 外して渡さない（`domains/relay/session_env.py`・`hub.py`。#5418 の決定 8） | 届かない。`counted` にも数えない（`contracts/domains/env.json` の行に `keeper` が無い） |

`start.json` に残す変数は `env.json` の列（`keeper: keep` かつ `secret: false`）と `metered_checked()` から決まる（`keep.py` の `_saved_names`）。`REDMINE_URL` は秘密ではないが `keeper` を持たないので残らない。

**ファイルにある秘密は、場所を渡せばどこでも届くので問題になっていない。** 問題になるのは環境変数にしか無い秘密で、その扱いが秘密ごとにばらばらである。

- Claude の API キーは、起動し直しを止める
- Redmine の API キーは、最初から渡さない
- 新しい秘密は、`env.json` に行を足す人がその場で列の値を決める

## 決めること

1. **届けてよい範囲。** ラッパーの会話・並列開発計画のレーン・耐久ワークフロー・見守りプロセス・人のいない実行（Factory）には届け、NDF が作業を任せた AI（`NDF_AI_CHILD`）には届けない、でよいか
2. **届け方。** ファイルにある秘密は場所だけを渡す。環境変数にしか無い秘密は、許可リストに載ったものだけを受け継がせる、でよいか
3. **起動し直しの後。** 環境変数にしか無い秘密は保存しない。見守りプロセス自身が持っていれば受け継がせ、持っていなければ止まって再開の手順を出す。Claude の API キーと Redmine の API キーを同じ規則で扱えるか（今の「計画ごと起動し直さない」を改めるか）
4. **守る相手。** 同じ利用者の権限で動くプロセスからは守らない（`gh` の資格情報と同じ扱い）。守るのは、ログ・結果の JSON・計画の記録・コミットへの書き出しだけ、でよいか
5. **新しい秘密を足すときの手順。** `env.json` の行で、上の 1〜3 のどれに当たるかを宣言し、コードに秘密ごとの分岐を書かない

## 終わったと言える条件

- 上の 5 つを決めた設計の文書がある
- 表のすべての秘密が、その規則のどれかに当てはめられている
- #5574 を、この規則を Redmine に当てはめる変更として書き直せる

## 関連

- #5574 Redmine の API キーがレーンに届かない（この Issue の規則を当てはめる 1 件にする）
- #5418 Redmine 対応（決定 8 で、レーンへキーを渡さないと決めた）
- #2594 コンテナの再起動で /home の下のトークンと設定が消える
- #4492 実行ログで、秘密と宣言した 8 文字未満の値が伏せられない
```

</details>

コメント 1（書き手: 起票者、日付: 2026-12-11 05:32 JST、 https://github.com/devbasex/ai-plugins/issues/5591#issuecomment-7599562202 ）

<details>
<summary>コメント 1</summary>

```text
決めること 1（届けてよい範囲）の補足。

今の cross-review では、相手役（codex・kiro）と、空いた席・判定役の claude は読むだけで起動し、GitHub へは書かない。PR のスレッドへの投稿と resolve は `ndf cross-review run`、単位の PR への push は実装のプランの手順（`push`・`push-reviewed`・`push-fixed`）が打つ。GitHub へ書く主体は、すでに NDF のプロセスに寄っている。

ただし、`gh` の資格情報はホームの下のファイルにあるので、NDF が作業を任せた AI も読める。今それを止めているのは、読むだけの起動と手順書であって、秘密が届かないことではない。そのため、決めること 1 は次のどちらかにする必要がある。

- AI に渡さないのは環境変数の秘密だけとし、ファイルにある秘密は起動の制限（読むだけの起動・許可するツール）と手順書で守る
- ファイルにある秘密も AI から隠す（決めること 4「同じ利用者の権限で動くプロセスからは守らない」とぶつかる）
```

</details>

コメント 2（書き手: 起票者、日付: 2026-12-11 05:58 JST、 https://github.com/devbasex/ai-plugins/issues/5591#issuecomment-7600253597 ）

<details>
<summary>コメント 2</summary>

```text
論点の追加: 資格情報を持つのは誰か。

GitHub・AWS・GCP の秘密は、それぞれの公式の CLI（`gh`・`aws`・`gcloud`）が置き場所と読み方を持ち、NDF は場所を渡すだけで済んでいる。Redmine には公式の CLI が無く、NDF が REST の client（`adapters/redmine.py`）を自分で持つので、キーの置き場所・読み方・子への渡し方まで NDF が決めることになった。#5574 の設計（#5576 の初版）が膨らんだのは、NDF が資格情報の管理まで作ろうとしたためである。

第三者の CLI（zh/rdm・aarondpn/redmine-cli・muxx/redmine-cli・redminecli など）はあるが、保守されているかは確かめていない。どれを使っても、打ち直しで二重に書かない仕組み（`ndf-id`）と本文のセクションの書き換えは NDF に残る。

候補:

1. 第三者の CLI を資格情報の持ち主にし、NDF がそれを呼ぶ
2. NDF は client を持ち続け、キーは外のコマンドから受け取る（git の credential helper と同じ形）。キーを返すコマンドは利用者の設定でだけ指定でき、リポジトリの設定では指定できないようにする
3. 環境変数だけにし、置き場所の管理は利用者に任せる。受け継がせる規則はこの Issue の決めること 2・3 で定める

推奨は 3。2 は、環境変数で困る利用者が出たときに足す。
```

</details>
