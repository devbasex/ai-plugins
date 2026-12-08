# #4061 #4062 #4064 の詳細設計: 子の会話の見分け・中継の変数の契約・締め切りでの確定した拒否

設計文書 [issue-4061-4062-4064-design.md](design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。パスは `plugins/ndf/` からの相対で書く。#4049 の実装（`relay/signals.py` の `relay_session`・`SESSION_ENV`・`launch_env(directory, launch, session_id)`、`hooks/guards/relay_busy.py`）がマージされた後の形を前提にする。

## 地図

2026-11-29 に #4064 は取りやめた（設計書の決定 8）。この文書で「#4064」と付けた箇所は当時の設計の履歴で、#4061・#4062 の PR では実装しない。当たるのは、次の箇所である。

- 地図の `contracts/hooks/guards.json`・`docs/contracts/hooks.md`・`hooks/main.py`・`hooks/dispatch.py` と、`ask.py`・`relay_busy.py` の先の拒否（`denied`）の受け取りと、`on_deadline` への第 3 引数 `denied` の追加。`ask.on_deadline` と `relay_busy.on_deadline` の本体の子の会話の見分け（引数は 2 つのまま）は #4061 の変更で、実装する
- 節「確定した拒否の受け渡し（`dispatch.run`・`main`）」と「先の拒否を見る guard（`ask-forward`・`relay-busy`）」の全体
- 節「手順書と表の説明」の `guards.json` と docstring の箇条

パッケージ・モジュール構成（触るファイルだけ。新設のファイルは無い）:

```text
plugins/ndf/
├── contracts/
│   ├── domains/env.json                  # 中継の 3 行（#4062）
│   └── hooks/guards.json                 # summary の fail_closed と締め切りの説明（#4064）
├── docs/contracts/{env.md,hooks.md}      # 生成文書（ndf check --write-spec）
├── skills/development-workflow/references/relay.md   # 質問の hook の節と hook の一覧
└── src/ndf/domains/
    ├── relay/signals.py                  # relay_role（#4061）
    └── hooks/
        ├── main.py                       # _Run.decided・_deadline_out（#4064）
        ├── dispatch.py                   # GuardServices.denied・run の decided（#4064）
        └── guards/
            ├── ask.py                    # relay_role・denied（#4061・#4064）
            ├── ask_clear.py              # relay_role（#4061）
            ├── relay_mark.py             # relay_role（#4061）
            ├── relay_busy.py             # relay_role・denied（#4061・#4064。#4049 が新設）
            └── context_limit.py          # relay_role（#4061）
```

依存の向き: guard → `relay.signals`（標準ライブラリだけ）、`hooks.main` → `hooks.dispatch` → guard の一方向で、今と変わらない。`signals` は hook の経路から呼ぶので `ndf.contracts` を import しない（決定 111）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/domains/relay/signals.py` | 変更 | 中継の会話の役割を決める | 標準ライブラリ | モジュール | `relay_role`（新設） |
| `src/ndf/domains/hooks/guards/ask.py` | 変更 | 中継へ質問を転送するのは子の会話だけとする。中継への記録に成功した子の会話（`CHILD`）と、中継の外の会話（`OUTSIDE`）では、設定に従ってオーガナイザーと通知先へ今のとおり転送する（先の拒否を見るのは #4064 の履歴） | `signals` | モジュール | `check`（変更。#4061）・`on_deadline`（#4061 は 2 引数のまま本体で子の会話を見分ける。第 3 引数 `denied` の追加は #4064 の履歴） |
| `src/ndf/domains/hooks/guards/ask_clear.py` | 変更 | 子の会話だけが閉じた質問を消す | `signals` | モジュール | `check`（変更） |
| `src/ndf/domains/hooks/guards/relay_mark.py` | 変更 | 子の会話だけが次のセグメントのマーカーを書く | `signals` | モジュール | `check`（変更。`relay_role` を一度だけ呼び、`CHILD` のときだけ書き込みへ進む）・`_counts`（変更。Stop で件数を書くかの判定。`relay_busy.is_child` の呼び出しを消し、`relay_role` を呼び直さない。`check` で判定済みの会話の役割を使い、ほかは今の入力の区別のまま確かめる。`relay-busy` が有効で、Stop の入力 `background_tasks` がリストなら件数を書く。空のリストなら 0 件を書き、値が欠けているかリストでなければ件数を書かない。#4061） |
| `src/ndf/domains/hooks/guards/relay_busy.py` | 変更 | 子の会話だけが開始を記録する（先の拒否を見るのは #4064 の履歴） | `signals` | モジュール | `check`（変更。#4061）・`is_child`（削除。#4061。#4049 の設計での名前は `_target`）・`on_deadline`（#4061 は引数を 2 つ（`env`・`payload`）のまま、`is_child` の呼び出しを `relay_role` に置き換える。第 3 引数 `denied` の追加は #4064 の履歴） |
| `src/ndf/domains/hooks/guards/context_limit.py` | 変更 | 子の会話だけに中継の案内を出す | `signals` | モジュール | `check`（変更） |
| `src/ndf/domains/hooks/dispatch.py` | 変更 | 確定した拒否を積み、後の guard へ渡す | `tables`・`verdict` | `GuardServices`・モジュール | `run`（変更） |
| `src/ndf/domains/hooks/main.py` | 変更 | 締め切りで確定した拒否を出す | `dispatch`・`tables` | `_Run`・モジュール | `_guards`・`_deadline_out`（変更） |
| `contracts/domains/env.json` | 変更 | 中継の 3 行 | — | — | — |

## 子の会話の見分け（`signals.relay_role`）

満たす決定: 決定 1・2・3・7、受け入れ条件 1〜5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `relay_role` | `src/ndf/domains/relay/signals.py` | 新設 | `relay_role(env: Mapping[str, str], session_id: object) -> str` | 中継の中での会話の役割（`OUTSIDE`・`CHILD`・`NESTED`）を返す |

- `relay_role`
  - 事前条件: 無い（どんな値でも例外を上げない）
  - 事後条件: `env.get("NDF_RELAY_DIR")` が空か無ければ `OUTSIDE`。そうでなく、`relay_session(env)` が None でなく、`session_id` が `str` でそれと等しければ `CHILD`。ほかは `NESTED`。保存先がディレクトリかは見ない
  - 副作用: 無い（環境変数と入力の比べだけ。ファイルに触れない）

各 guard の頭の判定（どれも `relay_role(ctx.env, ctx.session_id)` を 1 回だけ呼ぶ）:

| guard | `OUTSIDE` | `NESTED` | `CHILD` |
| --- | --- | --- | --- |
| `ask-forward`（`check`） | 中継へ書かない。オーガナイザー・知らせは今のとおり | 中継・オーガナイザー・知らせのどれにも書かずに通す（質問は入れ子の claude の画面に出るだけ） | `relay_dir` で開き、起動の ID をロックの中で照らして書く。書けたら、設定に従ってオーガナイザーと知らせへ今のとおり転送する。開けなければ拒否し、オーガナイザーと知らせにも書かない（今は中継の外として通す） |
| `ask-forward`（`on_deadline`） | None | None | 保存先が開けなければ拒否。開ければ今のとおり（記録し終えた payload なら None、そうでなければ同じ `tool_use_id` の質問を消して拒否。消すのは起動の ID があるときだけ） |
| `ask-answered`・`ask-closed` | 通す（消さない） | 通す（消さない） | 今のとおり |
| `relay-marker` | 何もしない | 何もしない | 今のとおり（#4049 の Stop の件数の書き込みを含む） |
| `relay-busy` | 何もしない | 何もしない | #4049 のとおり（`is_child` の代わり） |
| `context-limit` | 中継の外の案内 | 中継の外の案内 | 中継の案内 |

`ask-forward` の `NESTED` で知らせ（`outbox` の送信待ち）にも書かないのは、入れ子の質問は中継にもオーガナイザーにも回らず答える経路が無いので、「質問を待つ」と利用者へ送ると届かない質問を待たせるためである（設計文書の決定 1 の代償。`CHILD` で保存先が開けないときに知らせへ書かないのと同じ扱い）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `relay_role` | `session_id` が無い・文字列でない | 入力の形の違い | `relay_role` | `NESTED` を返す（中継へ書かない側へ倒す） | 無し | 無し |
| `ask.check`（`CHILD`） | 保存先が開けない | 保存先が消えた | `relay_dir` が None | 拒否（`QUESTION_NOT_RECORDED`）。今の `relay_dir` が None の「中継の外」とは区別する | 拒否の理由 | モデルが呼び直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `OUTSIDE`・`CHILD`・`NESTED` | 定数（文字列） | `src/ndf/domains/relay/signals.py` | `"outside"`・`"child"`・`"nested"` |
| `DIR_ENV` | 定数 | 同上 | `"NDF_RELAY_DIR"`（`relay_dir`・`launch_env` が使う文字列を 1 か所に寄せる） |

### 既存の部品の再利用

| 使う部品 | 場所 | 使い方 |
| --- | --- | --- |
| `relay_session` | `relay/signals.py`（#4049） | `NDF_RELAY_SESSION` を読む |
| 起動の ID の照らし | `signals.write_question`・`drop_question`・`record_start` | 変えない（ロックの中で `launch.json` と照らす） |

### 単体テストの観点

| 対象 | 正常 | 境界 | 異常 |
| --- | --- | --- | --- |
| `relay_role` | DIR・SESSION・同じ `session_id` で `CHILD` | SESSION が空文字で `NESTED`。DIR が空文字で `OUTSIDE` | `session_id` が None・数で `NESTED` |
| 6 つの guard | `CHILD` の入力で今のとおり書く・消す | `agent_id` つきの `CHILD` も書く | テスト用の通知先（`SLACK_BOT_TOKEN`・`SLACK_CHANNEL_ID`）を入れ、送信プロセスの起動を差し替えた環境で、`NESTED` の入力で中継の保存先・オーガナイザーの保存先・知らせの送信待ち（`outbox`）のファイルが変わらない（中身とファイルの一覧を前後で比べる）・送信プロセスの起動が 0 回。同じ設定の `OUTSIDE` の `ask-forward` では送信待ちに 1 件積まれる。`NESTED` の Stop で先に置いた子の質問が残る |

## 中継の変数の契約（`env.json`）

満たす決定: 決定 4、受け入れ条件 6〜8

`contracts/domains/env.json` の `NDF_RELAY_DIR` の行を設計文書の「データ構造」の形に直し、その直後に `NDF_RELAY_LAUNCH`・`NDF_RELAY_SESSION`（#4049 が足した行）を同じ形で並べる。3 行とも `"child": "drop"`。`docs/contracts/env.md` は `ndf check --write-spec` で作り直す。

`session_env` は変えない（`tool_env` の `facts.ids("env", child="drop")` が 3 つを含むようになり、`tool_env` を通る起動（ラッパーの子・リレーハブが起動するラッパー・中継が打つ `claude plugin` のコマンド）で受け継いだ値が外れる）。ラッパーの `_start` は今のとおり `child_env` の後に `launch_env` を重ねるので、子には自分の値だけが入る。

### 単体テストの観点

| 対象 | 正常 | 異常 |
| --- | --- | --- |
| 契約と `launch_env` | `set(signals.launch_env(d, "a"*32, "s"))` が、`env.json` の行のうち `area == "relay"`・`set_by == "ndf"`・`child == "drop"` の `id` の集まりと等しい | 行を消す・`child` を外すと落ちる |
| `child_env` | 3 つを入れた環境から作った返りに 3 つが無い | — |
| ラッパーの `_start` | 親の環境に 3 つの別の値を入れて起動し、差し替えた `spawn` が受けた環境の 3 つが、その起動の保存先・`launch.json` の起動の ID・起動引数の会話の ID と等しい | 親の値が残る・重ねる順が逆だと落ちる |

## 確定した拒否の受け渡し（`dispatch.run`・`main`）

満たす決定: 決定 5・6・7、受け入れ条件 9〜11・14

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `GuardServices` | `src/ndf/domains/hooks/dispatch.py` | 変更 | `GuardServices(state_dir, counter, params, denied: tuple[str, ...] = ())` | guard へ、それまでに拒否を確定した guard の名前を渡す |
| `run` | 同上 | 変更 | `run(ctx, specs, budget, counter, state_dir, clock=time.monotonic, *, decided: Optional[list[tuple[str, str]]] = None) -> Outcome`（`decided` はキーワード専用。今のテストが 6 番目の位置で時計を渡すのを崩さない。None なら関数の中で空のリストを作る） | guard を順に呼び、案内へ下げない `deny` を `decided` へ積む |
| `_Run` | `src/ndf/domains/hooks/main.py` | 変更 | `decided: list = field(default_factory=list)` を足す | 1 回の実行の確定した拒否を持つ |
| `_guards` | 同上 | 変更 | 変えない | `dispatch.run` に `run.decided` を渡す |
| `_deadline_out` | 同上 | 変更 | 変えない | 確定した拒否と、まだ拒否していない `fail_closed` の guard の `on_deadline` で出力を作る |

- `run`
  - 事前条件: エントリポイントは `decided=run.decided`（空のリスト）を渡す
  - 事後条件: 各 guard を呼ぶとき `GuardServices.denied` は `tuple(name for name, _ in decided)`。guard の判定が `deny` で、(a) `fail_closed` か、(b) `counter.allow_deny` が真（案内へ下げない）なら、判定を確定した直後に `decided.append((spec.name, got.reason))` を打つ。案内へ下げた拒否・変更要求・案内・通すは積まない。`Outcome` の作り方と `combine` は変えない
  - 副作用: 引数の `decided` へ追加する（ほかは今のとおり）
- `_deadline_out`
  - 事前条件: `run.payload` が None なら今のとおり空を返す
  - 事後条件: `reasons` は `run.decided` の理由を積んだ順に並べたものから始まる。続けて `fail_closed` の guard のうち、名前が `run.decided` に無く、今の選び方（事象・Tool・`NDF_HOOK_OFF`・ランタイムで外した行）に当たるものの `on_deadline(os.environ, run.payload, denied)` を順に呼び、返った理由を足す。`denied` は `run.decided` の名前のタプルから始め、`on_deadline` が理由を返すたび、または例外を `GUARD_FAILED` の拒否に変えるたびに、その guard の名前を後ろへ足してから次の `on_deadline` を呼ぶ（通常の dispatch で `_call` が `fail_closed` の例外を `GUARD_FAILED` の `deny` に変えて積み、次の guard へ名前を渡すのと同じ範囲。出力が拒否に決まった後の `on_deadline` を副作用へ進ませない。None を返した guard だけ足さない）。`reasons` が 1 つ以上なら `record["verdict"] = "deny"`・`record["carried"] = [名前…]`（`run.decided` の名前。空なら書かない）を書き、理由を空行でつないだ拒否を出す
  - 副作用: 計測の 1 行に `carried` が増える

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_deadline_out` | `on_deadline` が例外 | guard の誤り・引数の数の食い違い（`TypeError`） | `_deadline_out` の `except Exception` | 今のとおり `GUARD_FAILED` の拒否にし、その guard の名前を `denied` の後ろへ足してから次の `on_deadline` を呼ぶ | 拒否の理由・終了コード 0 | 呼び直せる |
| `run` | 割り込みが guard の返りと `append` の間に来た | `SIGALRM` | 検出しない | その 1 件は積まれない。`fail_closed` なら `on_deadline` が拾い、ほかは通す（今のとおり） | 無し | 無し |
| `run` | `counter.allow_deny` の中で割り込み | 同上 | 検出しない | 積まれない（数えを終えていない拒否は確定していない） | 無し | 無し |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_deadline_out` | `decided` 空・`on_deadline` の拒否無し | 空（今と同じ） |
| 同上 | `decided` 空・`on_deadline` の拒否あり | `on_deadline` の理由だけの拒否（今と同じ） |
| 同上 | `decided` あり・`on_deadline` の拒否無し | `decided` の理由の拒否 |
| 同上 | `decided` あり・`on_deadline` の拒否あり | 両方の理由を 1 つの拒否に |
| 同上 | `decided` に `fail_closed` の guard の名前がある | その guard の `on_deadline` は呼ばない（理由を 2 度出さない） |
| 同上 | 先に呼んだ `on_deadline` が拒否を返した | 後の `on_deadline` の `denied` の末尾にその名前が入る（`decided` の名前の後ろ） |
| 同上 | 先に呼んだ `on_deadline` が例外を出した | その理由は `GUARD_FAILED` の拒否。後の `on_deadline` の `denied` の末尾にその名前が入る（拒否を返したときと同じ） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `dispatch.run` と `SIGALRM` の割り込み | `_Run.decided` | 取らない（同じスレッドの割り込み。`list.append` は 1 回の操作で、割り込みは操作の間にしか入らない） | 割り込みの後は `_deadline_out` だけが読む |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_deadline_out` | `carried`（引き継いだ guard の名前の列） | 計測の 1 行（`hooks/metrics`） | 理由の文（`guards` の列と同じく名前だけ） |

### 単体テストの観点

| 対象 | 正常 | 境界 | 異常 |
| --- | --- | --- | --- |
| `run` | `deny` を返す guard の後の guard の `svc.denied` がその名前。`decided` に `(名前, 理由)` | 2 回目まで（`allow_deny` が真）は積み、案内へ下げた 3 回目は積まない（`deny_key` が `none` の行は下げずに積む） | `pushback`・`advise` は積まない |
| `run_entry`（エントリポイント） | `full-test` の拒否の後の guard で `_Deadline` を上げる差し替え → 出力が `full-test` の理由の拒否・計測の `carried` が `["full-test"]` | 拒否の前に割り込む → 今と同じ出力。同じ事象に当たる `fail_closed` の差し替えの guard を 2 つ足し、先の `on_deadline` が拒否を返す → 後の `on_deadline` の第 3 引数が `("full-test", 先の名前)`。先が None を返す → `("full-test",)` | `on_deadline` が 2 引数のままの差し替え → `GUARD_FAILED` の拒否。先の `on_deadline` が例外を出す差し替え → 出力に先の名前の `GUARD_FAILED` の理由が入り、後の `on_deadline` の第 3 引数が `("full-test", 先の名前)` |

## 先の拒否を見る guard（`ask-forward`・`relay-busy`）

満たす決定: 決定 6・7、受け入れ条件 12・13

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check` | `src/ndf/domains/hooks/guards/ask.py` | 変更 | 変えない | `svc.denied` が空でなければ何も書かずに通す |
| `on_deadline` | 同上 | 変更 | `on_deadline(env, payload, denied: tuple[str, ...]) -> Optional[str]` | `denied` が空でないか `CHILD` でなければ None |
| `check` | `src/ndf/domains/hooks/guards/relay_busy.py` | 変更 | 変えない | `svc.denied` が空でなければ記録を書かずに None |
| `on_deadline` | 同上 | 変更 | `on_deadline(env, payload, denied: tuple[str, ...]) -> Optional[str]` | `denied` が空でなければ None。ほかは #4049 のとおり |

- `ask.check`
  - 事後条件: 判定の順は (1) `svc.denied` が空でなければ `passing(forwarded=[])`（中継・オーガナイザー・知らせのどれにも書かない）、(2) `relay_role` で上の表のとおり。`_recorded` は (2) で中継へ書けたときだけ置く（今のとおり）
- `ask.on_deadline`
  - 事後条件: 次の順で照らし、保存先のパスにも質問のファイルにも触れる前に返す。(1) `denied` が空でなければ None（先の拒否が出力に出るので、この guard は理由を足さない。`check` は書いていない）。(2) `relay_role(env, payload.get("session_id"))` が `CHILD` でなければ None。(3) 保存先が開けなければ拒否。(4) 記録し終えた payload なら None。(5) `relay_launch(env)` が None なら消さずに拒否、あれば同じ `tool_use_id` の質問をその起動の ID で消して拒否（`drop_question` を `launch=None` で呼ばない）
- `relay_busy.check`・`relay_busy.on_deadline`
  - 事後条件: `denied` が空でなければ、#4049 の先に行う判定より前に None（ファイルに触れず、guard の表の読み込みと構文解析もしない）。#4049 の `is_child(env, session_id)`（#4049 の設計での名前は `_target`）は `relay_role(env, session_id) == CHILD` に置き換える

### 単体テストの観点

| 対象 | 正常 | 境界 | 異常 |
| --- | --- | --- | --- |
| `ask.check` | `denied` 空の `CHILD` で `question.json` を書く | `denied` が `("context-limit",)` で `question.json`・`questions/<レーン>.json`・送信待ちが増えない | — |
| `ask.on_deadline` | `denied` 空・記録前の `CHILD` で拒否 | `denied` ありで None・質問のファイルに触れない | `NESTED` で None |
| `relay_busy` | `denied` 空の背景の Bash で「1 件以上」 | `denied` が `("heredoc",)` で `busy-<起動>.json` が変わらない | `denied` ありの `on_deadline` で None（#4049 の `BUSY_START_FAILED` を返さない） |

## 手順書と表の説明

満たす決定: 決定 1（決定 5 は #4064 の履歴）

- `skills/development-workflow/references/relay.md` の「質問の hook とラッパーは、同じロックで順番をそろえる」の節に、hook が書く・消すのは子の会話（入力の `session_id` が `NDF_RELAY_SESSION`）だけで、入れ子の claude は中継の外として扱うことを 1 段落足す
- （#4064 の履歴。#4061・#4062 の PR では変えない）`contracts/hooks/guards.json` の `summary` の `fail_closed` の文に、「締め切りで打ち切られた実行は、それまでに確定した拒否（案内へ下げないもの）を出し、`on_deadline` は先に拒否した guard の名前（確定した拒否の guard と、先に呼ばれて拒否を返した `on_deadline` の guard と、先に呼ばれて例外を出し `GUARD_FAILED` の拒否に変えた `on_deadline` の guard を拒否した順に）を第 3 引数で受ける」を足す。`docs/contracts/hooks.md` は `ndf check --write-spec` で作り直す
- （#4064 の履歴。#4061・#4062 の PR では変えない）`hooks/main.py` と `hooks/dispatch.py` の冒頭の docstring の締め切りの記述を同じ約束に直す
