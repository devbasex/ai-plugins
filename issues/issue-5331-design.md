# relay: macOS でも子を止めて切り替え、Keychain のロックと消えた作業ディレクトリを正しく案内する（#5331）

macOS の実機で、relay の子を止められずにラッパーが止まり（#5329）、Keychain のロックを「claude を更新して」と案内し（#5326）、消えた作業ディレクトリを「ネットワークを確かめる」かトレースバックで出した（#5330）。この設計では、子を止める待ちの間に擬似端末のマスター側を読み捨てる共通の手順を 1 つ置いて 2 か所から呼ぶ。また、項目が無いときに Keychain のロックを確かめて解除を案内し、`bin/ndf` とランチャーが最初に作業ディレクトリを確かめてパスを出して止まるようにする。比べた案は「決定の記録」の各決定に、ptyprocess・`security`・`getcwd` の調べは末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5331-requirements.md](./issue-5331-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

3 件の根本原因は別々である。それでも 1 本にまとめたのは、次の 3 つのためである。要求仕様書が 1 本（まとめ用の #5331）である。3 件とも、#5138 の macOS 対応が Linux の CI と模擬だけで確かめた OS の境（擬似端末の閉じ方・Keychain のロック・消えた作業ディレクトリでの起動）にある。同じ Mac の確かめとリリース後テストを共有する。どのセクションでも、3 件を「A 子の停止（#5329）」「B Keychain のロック（#5326）」「C 消えた作業ディレクトリ（#5330）」に分けて書く。

```mermaid
flowchart LR
  subgraph A["A 子の停止（#5329）"]
    WS["wrapper_stop._stop_child"] -->|terminate 後 isalive だけ待つ| PTY["擬似端末の子"]
    LT["launch_target._reaped"] -->|同じ| PTY
  end
  subgraph B["B Keychain（#5326）"]
    AL["account_login._read_pending_item"] -->|項目が無い| KF["account_register.keychain_failure"]
  end
  subgraph C["C 作業ディレクトリ（#5330）"]
    LA["ランチャー main"] -->|Path.cwd で例外| X1["トレースバック"]
    BN["bin/ndf"] -->|uv sync が失敗| X2["deps_missing（ネットワーク）"]
    BN -.届かない.-> RC["relay cli._cwd（#3842）"]
  end
```

| 部分 | 今の構造 | 根本原因と同じ形の箇所 |
| --- | --- | --- |
| A | 子（ラッパーが擬似端末の下で起動した claude のプロセス）を止めるとき、`wrapper_stop._stop_child` が `_terminate_by`（`PtyProcess.terminate(force=True)`。シグナル 4 つの後に `delayafterterminate` の秒を眠る）を打ち、偽なら `isalive()` を `time.sleep(tick)` で待つ。待つ間、マスター側を読まない | `launch_target._reaped` も同じ形である。これは起動の関所（登録したアカウントで子を起動するとき、子が claude になれたかを確かめてから使用の届けを開ける手順）で、子が claude になれなかったときに子を止める。ここも `terminate(force=True)` の後に `time.sleep(0.05)` で `isalive()` だけを待つ。擬似端末の子を止める箇所は、`grep -rn "terminate(force=True)" plugins/ndf/src/ndf` でこの 2 か所だけである（`progress/plan/keep.py` の `terminate()` は `subprocess.Popen` の子で、擬似端末を持たない） |
| B | `account_login._read_pending_item` が途中の項目を読み、失敗なら `keychain_failure(got, name, fallback=<予備のファイルがあるか>)` で文を作る。`keychain_failure` は `security` の結果の種類で文を選ぶ純粋な関数で、`locked` の分岐を持つが、項目が無い（`not_found`）ときはロックを確かめない | `account_register` の 303 行目の `keychain_failure(got, name)` は予備のファイルを渡さない経路で、#5138 で落ちていない |
| C | `bin/ndf` は `uv sync` の失敗をすべて「依存を用意できない（ネットワークを確かめる）」にまとめる。ランチャーの `main` は最初に `survey(environ, Path.cwd())` を打つ | relay の中の `_cwd`（`domains/relay/cli.py`）と `Wrapper._cwd_missing` は、消えた作業ディレクトリを `作業ディレクトリ {cwd} が無い` で止める（#3842）。それより先に動くエントリポイントの 2 つ（`bin/ndf` とランチャー）だけが、これを確かめない |

## 文脈と制約

- CI は Linux だけで動く。macOS の擬似端末と Keychain の振る舞いは、Mac の手元で確かめるほかに無い
- Linux での子の止め方の結果（止めたか・止まらなかったときの停止理由 `CHILD_ALIVE`）と、`relay.child-exit` の秒（5 秒）は変えない
- テストに実時間の `sleep` と時間で区切った負荷試験を置かない。待ちは期限か回数で書く
- ndf が `security unlock-keychain` を打たない（利用者のパスワードが要る。共通原則 C1）
- ランチャー（`plugins/ndf/cli/`）は別のパッケージとして入るので、プラグインの `src/ndf` を import できない
- `bin/ndf` は依存の環境を用意する前に動くので、標準ライブラリだけで動く `bin/start.py` の関数で結果 JSON を組む
- 同じ時期に別の担当が relay を直す見込みがある（再起動ループの案内 #5265、中継のテストと周辺 #2588 ほか）。どちらも `domains/relay/` を触る。実装の前と PR の前に `main` を取り込む

## 解き方の全体像

```mermaid
flowchart LR
  WS["wrapper_stop._stop_child"] --> RP["child_reap.reap_child（新設）<br/>terminate → 待つ間マスター側を読み捨てる"]
  LT["launch_target._reaped"] --> RP
  AL["account_login._read_pending_item"] -->|項目が無く予備のファイルがある| LK["account_files.keychain_locked（新設）<br/>security show-keychain-info"]
  LK -->|ロック| KF["keychain_failure（locked の文で解除を案内）"]
  BN["bin/ndf の最初"] -->|pwd -P が失敗| EM["start.emit_cwd_missing（新設）<br/>precondition・終了コード 3"]
  LA["ランチャー main の最初"] -->|Path.cwd が失敗| L1["1 行を出して終了コード 3"]
```

- A: この設計では、子を強制終了して終わりを待つ手順を `domains/relay/child_reap.py` の 1 つの関数に寄せ、待つ間はマスター側を `select` で待って読み捨てる。macOS で終わりかけの子が出力の排出を待って残る形が解け、ラッパーの停止と起動の関所の停止の 2 か所が同じ手順になる（決定 1・2）
- B: この設計では、項目が無く予備のファイルがあるときだけ、既定の Keychain がロックされているかを `security show-keychain-info` で確かめ、ロックなら `security unlock-keychain` での解除を案内する。登録の成否と、ロックでないときの文は変えない（決定 3・4）
- C: この設計では、`bin/ndf` は依存を用意する前に、ランチャーは導入を探す前に、作業ディレクトリが読めるかを確かめる。読めなければ消えたパス（`PWD`、無ければ「（不明）」）を出して止まり、ネットワークもトレースバックも出さない（決定 5・6）
- この設計では、常設のテストを、Linux の CI でも直す前に落ちる契約のテスト（偽の子・差し替え）だけにする。本物の擬似端末の子での再現は Mac の手元で一度だけ打ち、コマンドと結果を実装の PR に残す（決定 7）

## 処理の流れ

A の子を止める手順（`child_reap.reap_child`）:

```mermaid
flowchart TD
  S["reap_child(child, deadline, clock, tick)"] --> A0{"isalive()?"}
  A0 -->|偽| OK["真"]
  A0 -->|真| T["terminate(force=True)<br/>delayafterterminate を残りの 4 等分以下に"]
  T -->|真| OK
  T -->|偽| W{"isalive()?"}
  W -->|偽| OK
  W -->|真| D["マスター側を select で待ち（最大 max(0, min(tick, 残り))）<br/>読めた分を捨てる。EOF・EIO なら以後は読まずに眠る"]
  D --> L{"残りの秒 > 0?"}
  L -->|はい| W
  L -->|いいえ| F["最後の確かめ（猶予 2 × tick 秒）: 同じ読み捨てと isalive() を<br/>猶予の期限まで続ける。偽なら真、猶予が尽きても真なら偽"]
```

## 決定の記録

### 決定 1: macOS でも子の終わりを確かめるため、強制終了の後の待ちの間マスター側を読み捨てる

- 質問: 終わりかけの子が擬似端末の出力の排出を待って残る macOS で、どうやって `relay.child-exit` の秒のうちに終わりを確かめるか
- 選んだ案: `terminate(force=True)` の後、`isalive()` が偽になるまでの待ちを `time.sleep` から「マスター側の fd を `select` で `max(0, min(tick, 残り))` 秒待ち、読めた分を読み捨てる」に替える。`max(0, …)` で、期限を過ぎて残りが負になっても `select` に負の秒を渡さない（負の秒では `select.select` が `ValueError` を投げる）。EOF か `EIO`（子の側が閉じた）を受けたら、以後は fd を `select` に渡さず、`tick` の秒ずつ眠って `isalive()` を見る（EOF の後の fd は `select` がすぐ返すため）。`terminate` の中のシグナルの間の待ち（`delayafterterminate`）は、今の `_terminate_by` と同じく `min(元の値, max(0, 残り) / 4)` に縮める（今と変えない）。`max(0, …)` が無いと、期限を過ぎてから呼ばれたとき負の秒が `PtyProcess.terminate()` の中の `time.sleep` に渡り、`ValueError` で子を回収できない
- 期限を過ぎた後の最後の確かめ: 偽を返す前に `2 × tick` 秒の猶予を置き、その間は期限の前と同じく「`select` で待って読めた分を捨て、`isalive()` を見る」を続ける。猶予の期限は、期限を過ぎたと分かった時刻に `2 × tick` を足した時刻である。猶予の間に偽になれば真を返し、猶予が尽きた後も真なら偽を返す。回数ではなく時刻で区切るのは、読めるデータか EOF があると `select` が待たずに返り、回数では子が終わったと観測できる前に確かめを使い切りうるためである。期限を過ぎてから呼ばれた場合も同じ手順を通るので、子を一度も読まずに偽を返すことは無い。期限を過ぎてから呼ばれる場合とは、ラッパーが定期の見回り（`_stop_revoked`）で古い子を止めるとき、止めると決めた時刻に `relay.child-exit` の秒を足した期限（`stop_by`）を既に過ぎている場合である。EOF・`EIO` の後なら、`select` の代わりに眠って待つ。手順の詳細とテストは詳細設計書の「異常系の処理」の後にある
- 理由: #5329 の再現で、止めた後にマスター側を読むと 0.00 秒で子が終わった。fd は閉じないので、`Section.child.fd` が閉じた fd を指したまま残る状態を作らない。読み捨てる fd は今も `_pump` が読んでいる同じ fd で、Linux では読むものが無ければ `select` が待つだけなので、止めた結果は今と変わらない
- 採らなかった案: SIGKILL の後にマスター側の fd を閉じる（#5329 の再現では 0.21 秒で終わった。ただ、閉じた後も `Section.child.fd` は閉じた fd を指したまま残る。止めた後に同じ fd を `select` に渡す経路が 1 つでもあれば `ValueError` になりうるので、`Section.child.fd` を使う全経路を確かめ直す必要がある。その費用が、読み捨てより大きい）
- 採らなかった案: `PtyProcess.close(force=True)` を使う（fd を先に閉じてからシグナルを送る ptyprocess の手順で、終わらなければ `PtyProcessError` を投げ、`delayafterclose` の秒を眠る。止める期限を `terminate` の待ちと同じ形で縮められず、例外の経路も足す）
- 採らなかった案: `ptyprocess` を替える・改造する（擬似端末の子を動かす他の候補 LIB2 も同じ `ptyprocess` の上にあり、止め方は LIB1 と同じである。ライブラリを替えても直らない）
- 代償: 止めると決めた後の子の出力は捨てる（決定 2）。読み捨ての待ちの間、1 回の `select` は `tick` の秒を超えない。最後の確かめのため、`reap_child` は、期限を過ぎたと分かった時刻から最大 `2 × tick` 秒（起動の関所では 0.1 秒）後に返る
- 作り方: 自前で作る・ライブラリやサービスを使う
- 比べた候補: LIB1 / LIB2
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」・Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」（MVV バージョン 11）

### 決定 2: 同じ原因を 2 か所で直すため、子を止める手順を `child_reap.reap_child` の 1 つに寄せる

- 質問: マスター側を読まない待ちは `wrapper_stop._stop_child` と `launch_target._reaped` の 2 か所にある。どこに直すか
- 選んだ案: 新しいモジュール `domains/relay/child_reap.py` に `reap_child(child, deadline, clock, tick) -> bool` を置く。`_stop_child` と `_reaped` の両方から呼ぶ。`_stop_child` の `_terminate_by` は `reap_child` の中へ移して消す。`_reaped` は `time.monotonic` を `clock` に、`0.05` を `tick` に渡す。読み捨てた出力は端末へ写さず、画面の記録（`Section.screen`）にも足さない
- 理由: 起動の関所の子が claude になれなかったときも、同じ macOS の振る舞いで `ChildLeft`（「強制終了しても 5 秒のうちに終わらない」）で止まりうる。1 つの手順にすれば、テストも 1 か所で済む。止めると決めた後の子の出力は、今の Linux でも端末へ写らない（止めた後の `Section` は `_pump` で読まれない）ので、捨てても見え方は変わらない
- 採らなかった案: `wrapper_stop` だけを直す（#5329 の受け入れ条件が名指すのは `_stop_child` だけだが、`_reaped` が同じ形で残り、別の場面で同じ不具合が戻る）
- 採らなかった案: 読み捨てた出力を端末へ写す（止めると決めた後の画面が流れ、次のセッションの最初の画面と混ざる。今の Linux の見え方とも変わる）
- 代償: `wrapper_stop.py` と `launch_target.py` の両方の差分が要り、並行するレーンと衝突しうる（「影響と危険」）
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない。直す場所が現象の場所と違うときは、共通の層へ寄せてから設計される」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）

### 決定 3: ロックを原因どおりに案内するため、項目が無く予備のファイルがあるときだけ既定の Keychain のロックを確かめる

- 質問: claude が Keychain に書けなかった原因がロックかどうかを、ndf はいつ・何で確かめるか
- 選んだ案: `_read_pending_item` で、結果が「項目が無い」かつ予備のファイル（`.credentials.json`）があるときだけ、`account_files.keychain_locked()`（引数なし。`security` の 2 つのコマンドはどちらも環境変数を使わない）を呼ぶ。中で `keychain.default_keychain_path` で既定の Keychain のパスを引き、`security show-keychain-info <パス>` を打つ。2 つの `security` の待ちは合わせて、利用者の操作を待たない経路の上限 `relay.keychain`（10 秒）までとし、パスを引いた後の残りの秒を `show-keychain-info` の期限にする。登録を続けられないと分かった後の診断なので、Keychain の許可の画面へ応答する時間を残す `relay.keychain-prompt`（`prompt_seconds()`。120 秒）は使わない。引き直しの間隔は `account_dir.look_up_keychain_path` と同じ設定 `relay.keychain-recheck` を使う。`account_files` は `account_dir` を import できないので、設定の名前を文字列で書き、設定の契約（`contracts/limits/relay.keychain-recheck.json`）の読み手に `account_files` を足す。`show-keychain-info` を打つ関数 `keychain_info` は、`security` を呼ぶほかの関数と同じ `adapters/keychain.py` に足す。終了コード 36（`locked`）ならロックとし、`keychain_failure` に `Result("locked")` とロックを確かめた Keychain のパスを渡す（決定 4）。ほかの結果（0・パスを引けない・起動できない・時間切れ・ほかの終了コード）は、今の「claude が Keychain に書けなかった」の文のまま出す
- 理由: claude が Keychain に書けずに予備のファイルへ逃がすのは、ロックが代表の原因である（#5326。解除の後は 5 件とも 1 回で登録できた）。確かめを失敗の経路だけに置けば、成功の経路に `security` の起動を足さない。終了コード 36 を `locked` と読む表は `adapters/keychain.py` の `_KINDS` に既にあり、新しい読み方を足さない
- 採らなかった案: `show-keychain-info` をパスなしで打ち、パスを引く起動を省く（この Mac で 2026-12-07 にパスなしで打つと、`Keychain "<NULL>"` と出て終了コード 0 だった。既定の Keychain のロックを見たとは読めない）
- 採らなかった案: ログインの前に毎回ロックを確かめて止める（成功する登録にも `security` の起動が 1 回増える。GUI のセッションでは、ロックされていても claude が解除の画面を出して書ける場合がある）
- 採らなかった案: SSH のセッションか（`SSH_CONNECTION` など）で推す（SSH でも解除済みなら書けるし、GUI でもロックされうる。原因はセッションの種類でなくロックである）
- 代償: 項目が無く予備のファイルがある失敗の経路で、`security` の起動が増える。増える回数は、そのプロセスで既定の Keychain のパスを引けていなければ 2 回（パスを引く `default-keychain` と `show-keychain-info`）、引けていれば 1 回である。`account add` は 1 回の登録で終わるプロセスなので、ふつうは 2 回になる。2 回の待ちは合わせて `relay.keychain` の 10 秒までで、案内が遅れるのはその秒までである。既定の Keychain が login.keychain でない利用者では、既定の方のロックを見る
- 作り方: 標準に倣う
- 比べた候補: STD1
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」・Value 7「原因が特定でき、既存の契約を壊さず、既存の方針の範囲に収まり、revert 1 つで戻せる不具合は、見つけたその場で直される」（MVV バージョン 11）

### 決定 4: 解除の手段を案内するため、ロックの文を `security unlock-keychain` を名指す文に直し、解除する Keychain はロックを確かめたものだけを名指す

- 質問: ロックと分かったとき、今の `locked` の分岐の文（「Keychain がロックされている。ロックを解除してから…」）をどう直すか。どの Keychain を解除するよう案内するか
- 選んだ案: `locked` の分岐を 1 か所（`keychain_failure`）に置いたまま、解除する Keychain が分かるかで文を 2 つに分ける。どちらも「Keychain がロックされている（SSH のセッションでは自動で解除されない）」で始め、`security unlock-keychain` での解除を案内し、`ndf relay account add <名前>` のやり直しで終える（削除の失敗では、今の組み立てのまま `add` が `remove` になる）
  - 予備のファイルの経路（決定 3）でロックを確かめたとき: 確かめた Keychain のパスを文に入れ、`security unlock-keychain <パス>` を案内する
  - 項目の読み取り・書き込み・削除が直接ロックを返したとき: 今の `security` の呼び出しは Keychain のパスを指定せず、検索の対象の Keychain のどれかがロックを返している。どれかは分からないので、既定の Keychain を解除の対象と断定しない。資格情報を置く Keychain を `security unlock-keychain <Keychain のファイル>` で解除するよう案内し、対象の Keychain を `security list-keychains` で一覧できることを添える
  - 2 つの文は詳細設計書の「Keychain のロック」の表にある。relay の参照（`references/relay.md`）の子の止め方の行とロックの案内の記述も、決定 1 とこの文に合わせて直す
- 理由: 「解除してから」だけでは、SSH で入った利用者が解除の手段を知らない。ただ、`security unlock-keychain` は引数を省くと既定の Keychain を解除する（STD1）。資格情報が既定以外の Keychain にある利用者が引数なしで打つと、別の Keychain を解除し、目的の登録や削除は失敗したままになる。そのため、ロックを確かめた Keychain があるときだけそのパスを名指し、確かめていない経路では対象を断定しない
- 採らなかった案: どの経路も引数なしの `security unlock-keychain` を案内する 1 つの文にする（直接ロックを返す経路では、ロックされた Keychain が既定のものとは限らない）
- 採らなかった案: 直接ロックを返す経路でも、ロックされた Keychain を探すために `security` を打ち足す（検索の対象の Keychain ごとに `show-keychain-info` を打つことになり、起動の回数が Keychain の数だけ増える。今回落ちたのは予備のファイルの経路だけである）
- 代償: `locked` の分岐の文が変わり、「ロックを解除」を含まなくなる。この文字列を含むかを確かめている今のテストは新しい文で落ちるので、確かめる文字列を `security unlock-keychain` に直す。該当するのは `test_account_register_mac.py`（76・161・248・361 行目）と `test_account_cleanup_mac.py`（103・191 行目）である。`test_account_register_require_ok.py` は「Keychain がロックされている」を確かめるので新しい文でも通るが、ロックの確かめ（決定 3）のテストを足すので触る
- 根拠: Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」・Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」（MVV バージョン 11）

### 決定 5: 作業ディレクトリの欠けをネットワークの問題と取り違えないため、`bin/ndf` が依存の用意の前に作業ディレクトリを確かめて止まる

- 質問: 消えた作業ディレクトリで `bin/ndf` が `uv sync` に失敗するとき、どこで何を出すか
- 選んだ案: `bin/ndf` の最初（プラグインの根を求めた直後、uv を探す前）に `pwd -P` を打つ。失敗したら、`start.py` の新しい `emit_cwd_missing(environ)` で結果 JSON（`status: stopped`・`cause.kind: precondition`・終了コード 3）を出して止まる。表示は `PWD` が絶対パスならその値、そうでなければ「（不明）」で、この判断と文は、ランチャーのパッケージの標準ライブラリだけのモジュール `cli/src/ndf_cli/cwd_missing.py`（`label`・`message`）が 1 か所で持ち、`start.py` はそのファイルを直に読む（シェルは `PWD` を読み分けない）。判断を Python 側に置くので、表示の 3 通り（絶対・相対・無い）は `start.py` を同じプロセスで呼ぶテストで確かめられ、`bin/ndf` を子のプロセスで打つテストを要らなくできる。`summary` は「作業ディレクトリ <表示> が無い。在るディレクトリへ移ってから実行し直す」。サブコマンドによらず同じに止まる
- 理由: どのサブコマンドも作業ディレクトリが読めなければ今も `uv sync` で止まっており、止まることは変わらず、理由だけが正しくなる。`pwd -P` は OS の `getcwd` を打つので、消えたディレクトリで失敗し、同じ名前で作り直したディレクトリでは通る（2026-12-07 にこの Mac で確かめた。STD2）。`start.py` は `python3 -I` で標準ライブラリだけを読むので、消えた作業ディレクトリでも結果 JSON を出せる（同日に確かめた）
- 採らなかった案: 作業ディレクトリが読めないときプラグインの根へ `cd` してから uv を打ち、欠けを環境変数で relay へ渡す（relay の `作業ディレクトリ {cwd} が無い` を 1 か所で使える。ただ、`relay run` 以外のサブコマンドがプラグインの根で黙って動き、`git` などが別のリポジトリを読む。環境変数の約束も 1 つ増える）
- 採らなかった案: `uv sync` の出力の `No such file or directory` を見て理由を分ける（uv の版で文が変わる。依存のファイルが無い場合とも区別できない）
- 採らなかった案: `relay run` のときだけ止める（シェルで引数を読み分ける分岐が増え、ほかのサブコマンドは今の「ネットワークを確かめる」のまま残る）
- 代償: 停止の文が relay の `NO_CWD`（`作業ディレクトリ {cwd} が無い`）とエントリポイントで 2 か所になる。`bin/ndf` は `src/ndf` を読めないため、文の頭をそろえ、テストで両方が消えたパスを出すことを確かめる。シェルの `pwd -P` の分岐（消えた作業ディレクトリで止まり、在れば素通りする）は常設のテストで縛らず、Mac の手元で打ったコマンドと結果を実装の PR に残す
- 作り方: 標準に倣う
- 比べた候補: STD2
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」・Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」（MVV バージョン 11）

### 決定 6: ランチャーをトレースバックで止めないため、導入を探す前に作業ディレクトリを確かめて 1 行で止まる

- 質問: ランチャーの `main` で `Path.cwd()` が失敗したとき、導入を探して `bin/ndf` へ渡すか、自分で止まるか
- 選んだ案: `main` の最初で `Path.cwd()` の `OSError` を受け、標準エラーに「ndf: 作業ディレクトリ <表示> が無い。在るディレクトリへ移ってから実行し直す」の 1 行を出し、終了コード 3（`PRECONDITION`）で止まる。表示の求め方は決定 5 と同じ。導入は探さない
- 理由: 導入を探す範囲は作業ディレクトリで決まる（プロジェクトのスコープの導入・`.claude/settings.local.json`・Codex の信頼）。作業ディレクトリが無いまま探すと、ふだんと違う導入を選びうる。選んだ `bin/ndf` も決定 5 で止まるので、探す意味が無い。ランチャーのほかの停止（導入が見つからない）も、標準エラーの 1 行と終了コード 3 で出している
- 採らなかった案: 作業ディレクトリを使わずに（プロジェクトのスコープを外して）探し、見つけた `bin/ndf` へ渡して決定 5 の結果 JSON を出させる（結果 JSON の形は 1 つになる。ただ、`survey`・`claude_survey`・`codex_survey` に作業ディレクトリの無い経路を足すことになり、見つからないときの文も要る）
- 代償: ランチャーはプラグインを import できないので、表示と文はランチャーのパッケージの `cwd_missing` に置き、`start.py`（プラグインに同梱の `cli/src` を直に読める）がそこを読む。テストで、文が消えたパスを含むことを確かめる
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」・Value 9「まだ要らない仕組みは先回りして作らず、後から足せる土台に留める」（MVV バージョン 11）

### 決定 7: macOS で落ちる形を CI でも縛るため、常設は OS に依らない契約のテストだけにし、本物の子の再現は Mac の手元で一度だけ確かめる

- 質問: CI が Linux だけのとき、macOS の振る舞いの直しをどう縛るか
- 選んだ案: 常設のテストは、子のプロセスを起動せず、本物の時間を待たないものだけにする。A は、読まれるまで生き続ける偽の子（`os.pipe` の読み口を `fd` に持ち、書き口のデータが読み切られるまで `isalive()` が真）で `reap_child` を縛る契約のテストを置く。これは直す前は Linux でも落ちる。最後まで終わらない子（条件 4）と期限を過ぎた後の最後の確かめは、`reap_child` に渡す `clock` を差し替えて期限を進め、本物の `relay.child-exit` の秒を待たずに確かめる（`_reaped` を通すと `time.monotonic` で本物の 5 秒を待つので、終わらない子は、ラッパーの `clock` を差し替えた `_stop_child` か、`reap_child` を直接呼んで確かめる）。B・C は `security` の結果と作業ディレクトリの欠けを差し替えるテストで、どの OS でも直す前に落ちる。本物の擬似端末の子（出力を続ける子を `PtyProcess.spawn` で起動）を止める再現は、テストのファイルに入れない。再現は `_stop_child`（受け入れ条件 1）と `launch_target._reaped`（受け入れ条件 2）の両方で打つ。Mac の手元で直す前（偽になる）と後（真になる）に一度ずつ打ち、コマンドと結果を実装の PR に残す
- 理由: 偽の子なら、macOS の「読まれるまで終わらない」形を OS に依らずに作れ、CI で戻りを止められる。本物の子の再現は、偽の子の形が実物と同じであることを Mac で一度確かめるために要る（#5331 の「Mac で直す」）が、Linux の CI では直す前も通るので、常設しても戻りを止められない。子のプロセスを起動して本物の時間を待つテストを置かない（`tdd-cycle` の「テストに書かないもの」）
- 採らなかった案: 本物の擬似端末の子のテストも常設する（CI の実行ごとに子のプロセスが 1 つ起動し、直しが戻ると Mac では最大で `relay.child-exit` の 5 秒を待つ。しかも Linux の CI では戻りを検出しない）
- 採らなかった案: macOS でだけ動くテストにする（CI で一度も走らない）
- 代償: 本物の子での確かめは実装の PR の時点の 1 回だけで、後の戻りは偽の子の契約のテストに頼る
- 根拠: Value 12「テストが先に書かれ、変更のたびに自動のテスト・静的解析・型の検査が通り」・Value 13「確かめたことだけが済んだとされる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。relay（`ndf relay run`・`ndf relay account add`）と、すべてのサブコマンドの入り口の `bin/ndf`・ランチャー
- **プロジェクトごとに違うもの**: 無い。設定と引数を足さない
- **当たるモード**: どのモードでも同じ（relay とエントリポイントはモードに依らない）
- **同じ時期に relay を触る別の作業**: 再起動ループの案内（#5265）と中継のテストと周辺（#2588・#5241・#5160・#4006）が `domains/relay/` と `tests/domains/relay/` を触る見込みがある。この設計が触る relay のファイルは `wrapper_stop.py`・`launch_target.py`・`account_login.py`・`account_register.py`・`account_files.py` と新設の `child_reap.py` である。実装の前と PR の前に `main` を取り込み、衝突は後からマージする側で直す
- **#5138 の記録**: #5138 の進行の記録（#5138 のスプリントのステートマシン（`ndf progress` の記録）と PR #5314 の本文の受け入れ条件の記入）を、この課題の作業から書き換えない。#5138 の条件 10・11・13・15 の確かめ直しはこの課題のリリース後テストで行い、結果を #5138 の PR（#5314）にコメントで残す。#5138 の記録へ反映するのはその担当である
- **壊れうる箇所**: A の読み捨てが、止める前の子の画面を判断に使う経路から読むことは無い（止めると決めた後だけ読む）。`_stop_if_clear` が質問の hook と共有する排他のロックを持ったまま待つ時間の上限は、`relay.child-exit` に最後の確かめの最大 `2 × tick` 秒（決定 1）を足した長さになる。C の `pwd -P` の確かめは、作業ディレクトリが読めるふだんの起動で `pwd` の組み込みを 1 回打つだけである
- **公開インタフェース**: C で、作業ディレクトリが消えているときの終了コードが 69（`deps_missing`）か 1（トレースバック）から 3（`precondition`）に変わる。B で `locked` の文が変わる

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 読まれるまで生き続ける偽の子を `_stop_child` が期限のうちに止め、真を返す。期限を既に過ぎた `deadline` で `_stop_child` を呼んでも、偽の子を読み捨てて真を返す（`clock` を差し替える）。`delayafterterminate` を持つ偽の子を期限を過ぎて止めると、`terminate` の間の `delayafterterminate` が 0 になる。最後の確かめの猶予の間に読めるデータか EOF が続いても、猶予の期限まで終わりを確かめ続ける（詳細設計書の最後の確かめのテストの表）。本物の擬似端末の子（出力を続ける）での再現は常設せず、Mac の手元で直す前に偽・直した後に真になることを打って PR に残す | 待ちの間にマスター側を読まない（今の形）。期限を過ぎたとき 1 回も読まずに偽を返す。残りが負のとき `select` か `delayafterterminate` に負の秒を渡す。`select` がすぐ返る間に猶予を回数で使い切る |
| 2 | 同じ偽の子を `launch_target._reaped` が止め、真を返す（`ChildLeft` にならない）。本物の擬似端末の子（出力を続ける）を `_reaped` で止める再現は常設せず、条件 1 と同じ使い捨てのスクリプトで、Mac の手元で直す前に偽・直した後に真になることを打って PR に残す | `_reaped` が `reap_child` を呼ばずに `isalive()` だけを待つ |
| 3 | 手動: Mac の実機で `ndf-next` のブロックの後、手の `/exit` なしに次のセッションが起動する（リリース後テスト） | — |
| 4 | 偽の子が `terminate` で終わる・最後まで終わらない（読んでも `isalive()` が真のまま）ときの結果が今と同じ（真・偽）。終わらない子は、`clock` を差し替えた `_stop_child` か `reap_child` を直接呼び、期限を進めて確かめる（本物の秒を待たない。`_reaped` では確かめない）。既存の relay のテストが通る | 終わらない子で真を返す。読み捨てた出力を端末へ写す |
| 5 | 項目が無く、予備のファイルがあり、`security show-keychain-info` が 36 のとき、文が `security unlock-keychain <ロックを確かめた Keychain のパス>` を含み「claude を更新して」を含まない | ロックを確かめない。ロックでも更新を案内する。確かめた Keychain と違う Keychain（引数なし）の解除を案内する |
| 6 | 同じ条件で `show-keychain-info` が 0 のとき、文が今と同じ。項目が無く予備のファイルも無いとき、文が今と同じで、ロックを確かめない（`security` を打たない）。項目の読み取りが直接ロックを返したときは、文が `security unlock-keychain <Keychain のファイル>` と `security list-keychains` を含み、既定の Keychain を解除の対象と断定しない（決定 4） | 0 でもロックの文を出す。予備のファイルが無いのに `security` を打つ。直接ロックを返した経路で引数なしの解除を案内する |
| 7 | `show-keychain-info` を起動できない・時間切れ・36 でも 0 でもない・既定の Keychain のパスを引けない・パスを引くのに `relay.keychain` の秒を使い切ったとき、文が今と同じ。`show-keychain-info` に渡す期限が、パスを引いた後の残りの秒である | 確かめられないときにロックの文を出す。2 つの `security` にそれぞれ `relay.keychain` の秒を渡す。待ちに `prompt_seconds()` を使う |
| 8 | `start.emit_cwd_missing` を同じプロセスで呼ぶと、終了コード 3・`cause.kind` が `precondition`・`summary` に `PWD` の値を含み、「ネットワーク」を含まない。`PWD` が無いか相対なら「（不明）」（3 通りを 1 つのテストのパラメータで確かめる）。`bin/ndf` の `pwd -P` の分岐は、Mac の手元で消えた作業ディレクトリから `bin/ndf relay run` を打ち、直す前は `deps_missing`・69、直した後は `precondition`・3 になることを PR に残す | 表示を `PWD` から決めない。`deps_missing` の形で出す |
| 9 | 消えた作業ディレクトリでランチャーの `main` を呼ぶと、例外を出さずに 3 を返し、標準エラーの 1 行に `PWD` の値を含む | `Path.cwd()` の例外が外へ出る。導入を探す |
| 10 | 作業ディレクトリが在るとき、`bin/ndf` は今と同じに依存を用意し、`uv sync` の失敗は今と同じ「ネットワークを確かめる」の `deps_missing` で止まる。ランチャーは今と同じに導入を探す | 在る作業ディレクトリで止まる。`uv sync` の失敗の文が変わる |

## 設計の結果

詳細設計は [issue-5331-design-detail.md](./issue-5331-design-detail.md) にある。

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5331 | 実装する | — | `plugins/ndf/src/ndf/domains/relay/child_reap.py`（新設）、`plugins/ndf/src/ndf/domains/relay/wrapper_stop.py`、`plugins/ndf/src/ndf/domains/relay/launch_target.py`、`plugins/ndf/src/ndf/domains/relay/account_login.py`、`plugins/ndf/src/ndf/domains/relay/account_register.py`、`plugins/ndf/src/ndf/domains/relay/account_files.py`、`plugins/ndf/src/ndf/adapters/keychain.py`、`plugins/ndf/contracts/limits/relay.keychain-recheck.json`、`plugins/ndf/bin/ndf`、`plugins/ndf/bin/start.py`、`plugins/ndf/cli/src/ndf_cli/launch.py`、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/tests/domains/relay/test_relay_child_reap.py`（新設）、`plugins/ndf/tests/domains/relay/test_account_register_mac.py`、`plugins/ndf/tests/domains/relay/test_account_register_require_ok.py`、`plugins/ndf/tests/domains/relay/test_account_cleanup_mac.py`、`plugins/ndf/tests/bin/test_start.py`、`plugins/ndf/tests/domains/entry/test_launcher.py` |

この設計では、実装の PR で 4 件の課題を閉じない。実装の PR の本文には `Refs #5331`・`Refs #5326`・`Refs #5329`・`Refs #5330` を書き、`Closes` は書かない。`Closes` を書くと既定のブランチへのマージで 4 件が閉じ、macOS の利用者が直しを含む版で合格を確かめる前に完了の扱いになるためである（要求仕様書の引用の「この Issue を閉じる条件」）。

4 件は、直しを含む版のリリース後テストの結果を確かめてから閉じる。

| 課題 | 閉じる条件 |
| --- | --- |
| #5329 | 受け入れ条件 3（Mac の実機で `ndf-next` のブロックで手の `/exit` なしに切り替わる）が合格した |
| #5326 | 受け入れ条件 5（ロックされた Keychain の下の `account add` が解除を案内する）が合格した |
| #5330 | 受け入れ条件 8・9（消えた作業ディレクトリで `bin/ndf` とランチャーが止まってパスを出す）が合格した |
| #5331 | 上の 3 件が閉じ、#5138 の条件 11・13・15（確かめられれば 10）が合格した |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| GUI のセッションでの `show-keychain-info` | ロックされた Keychain に GUI のセッションで `show-keychain-info` を打ったとき、解除の画面を出すかは確かめていない。確かめは失敗の経路だけで、期限（`relay.keychain` の 10 秒）の内に返らなければ今の文のまま出す。リリース後テストで、GUI の端末の利用者がいれば確かめる |
| 本物の claude での切り替え | 偽の子と出力を続ける子での確かめが、ネイティブの claude の終わり方と同じかは、Mac の実機のリリース後テスト（受け入れ条件 3）で分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | Keychain の `security` コマンドと、消えた作業ディレクトリでの `getcwd` の振る舞いが、案内と判定の土台になる |
| 主要な製品 | 調べない | 擬似端末の子を止める手順は、使っているライブラリ（LIB1）の手順そのものが比べる相手で、製品ごとの解き方を調べても判断が変わらない |
| ライブラリとサービス | 調べる | 子を動かす `ptyprocess` を替えるか・その止め方を使うかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | macOS の `security(1)` | `show-keychain-info [keychain]` は Keychain の設定を出す。`unlock-keychain [-hu] [-p password] [keychain]` は Keychain を解除し、引数を省くと既定の Keychain を解除する | 決定 3 のロックの判定、決定 4 の案内の文（引数なしでは既定の Keychain しか解除しないので、ロックを確かめた Keychain があればそのパスを入れる） | `man security`（この Mac、2026-12-07）、[Apple の解除コマンドの実装](https://github.com/apple-oss-distributions/Security/blob/main/SecurityTool/macOS/keychain_unlock.c) |
| STD2 | `getcwd(3)` | 作業ディレクトリのパスの要素が無くなっていると `ENOENT` で失敗する | 決定 5 の `pwd -P` での判定。uv・Python の失敗も同じ原因と読む | `man 3 getcwd`（この Mac、2026-12-07）。`pwd -P`・`/bin/pwd`・`os.getcwd()`・`uv sync` を消えたディレクトリで打って確かめた |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | ptyprocess | 0.7.0 | ISC（PyPI の license の欄は空） | 2020-12-28 | 無し | 子を動かすのに使い続ける。`terminate(force=True)` はシグナルの間に `delayafterterminate` の秒を眠るだけでマスター側を読まず、`close(force=True)` は fd を閉じてからシグナルを送り、終わらなければ `PtyProcessError` を投げる。どちらも macOS で期限のうちに終わりを確かめる手順にはならない | https://pypi.org/pypi/ptyprocess/json（2026-12-07）、`~/.cache/ndf/venv/11.2.2/lib/python3.13/site-packages/ptyprocess/ptyprocess.py` の `close`・`terminate` |
| LIB2 | pexpect | 4.9.0 | ISC license | 2023-11-25 | 無し | 満たさない。擬似端末の子は LIB1 の上で動かし、止め方も LIB1 の `close` と同じなので、替えても直らない | https://pypi.org/pypi/pexpect/json（2026-12-07） |

調べた量: 候補 4 件・取得の試み 6 回。
