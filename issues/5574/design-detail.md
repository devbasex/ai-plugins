# Redmine: 環境変数の API キーを工程を進めるプロセスへ引き継ぐための詳細設計（#5574）

元の設計書は [design.md](./design.md) である。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。決定の中身は設計書の「決定の記録」を番号で指し、ここで新たに決めたことにだけ理由を書く。前提は設計書の冒頭の「前提: 同じ利用者の権限で動くプロセスからキーを守らない（決定 9）」で、この前提に当たる抜け道はこの文書でも扱わない。

この文書で使う NDF の呼び名は次のとおりである。どれも今ある仕組みの呼び名である。

| 呼び名 | 意味 |
| --- | --- |
| 2 つの環境変数 | `REDMINE_URL`（Redmine の接続先）と `REDMINE_API_KEY`（Redmine の API キー） |
| ラッパー | 利用者の `claude` を起動し、会話の区切りで自動的に次の会話を始める NDF の仕組み（`ndf relay run`） |
| 並列開発計画（計画） | 複数の作業の流れ（レーン）をまとめて同時に進める単位。`ndf lanes start` で始める |
| レーン | 並列開発計画の中で、作業の流れ 1 つを受け持つ会話。ラッパーが tmux の中で動かす |
| 耐久ワークフロー | 計画を進める処理（`ndf lanes run`）。途中で落ちても、記録した所から続けられる |
| 見守りプロセス | 耐久ワークフローを監視し、落ちたら起動し直すプロセス（`ndf lanes keep`） |
| ハブ | 同じマシンで最初に起動したラッパーが兼ねるプロセス。レーンの起動の要求をファイルで受け取り、tmux でレーンを起動する |
| 要求元 | ハブへレーンの起動の要求を書くプロセス（`ndf relay spawn`・`restart`・耐久ワークフローなど） |
| マーカー（`NDF_AI_CHILD`） | NDF が作業を任せて起動した AI のプロセスであることを示す環境変数 |
| Factory | NDF を Web から使うサービス。人の操作なしに NDF の工程を進める実行（人のいない実行）を起動する。その実行ジョブは環境変数 `NDF_FACTORY_RUN` を持つ |

## モジュールマップ

この設計では新しいモジュールを作らない。今のコードは 2 つの環境変数を外す処理を足しているので、その処理を消し、AI の起動だけで外すように移す。

```text
plugins/ndf/src/ndf/
├── adapters/
│   ├── redmine.py        # take_key が環境から取り除かない。held_key がマーカーを見る。停止理由の文
│   ├── agents.py         # ai_child_env が渡す環境から 2 つを外してマーカーを足す
│   └── claude.py         # _launch_once が ai_child_env の新しい形を使う
├── domains/
│   ├── relay/
│   │   ├── session_env.py  # child_env が REDMINE_API_KEY を外さない
│   │   ├── hub.py          # spawn_env が空文字にしない。要求に redmine_env を載せ、違えば処理しない
│   │   └── tmux.py         # new_session_args が update-environment を足す
│   ├── settings/delegate_run_cli.py  # ai_child_env の新しい形を使う
│   ├── tickets/read.py     # read_copy の案内の文
│   ├── records/{close_release,issues_entry}.py
│   └── release/acceptance_record.py
└── progress/plan/keep.py   # ensure が、2 つの無い環境から Redmine の計画を起動し直さない
plugins/ndf/contracts/domains/env.json  # 列 ai_child・tmux_update を足し、2 つの行に付ける
```

依存の向きは変えない。`adapters/agents.py` と `domains/relay/tmux.py` は、表の列を `contracts.facts` で引く（今の `tmux_arg` と同じ）。`domains/relay/hub.py` は接続先の識別子を作るために `core/tracker.py` の `endpoint_key`・`endpoint_of` を読む（今も `tickets/context.py` が同じ関数を読む）。`progress/plan/keep.py` は管理先を確かめるために `core/tracker.py` の `kind_of` を読む。循環は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/domains/env.json` | 変更 | 2 つの環境変数の渡し方を表で持つ | — | 表 | 列 `ai_child`・`tmux_update`（新設）。`REDMINE_URL` の行に `tmux_arg: false` |
| `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | キーを持つかを答え、停止理由を作る | `run_log`・`identity` | モジュール | `take_key`（変更）・`held_key`（変更）・`no_key_reason`（変更）・`keyed_start_hint`（削除） |
| `plugins/ndf/src/ndf/adapters/agents.py` | 変更 | AI の子の環境を作る | `contracts.facts`・`identity` | モジュール | `ai_child_env`（変更）・`_start`（変更） |
| `plugins/ndf/src/ndf/adapters/claude.py` | 変更 | worker などの子の環境に AI の子の形を当てる | `agents` | モジュール | `_launch_once`（変更） |
| `plugins/ndf/src/ndf/domains/settings/delegate_run_cli.py` | 変更 | 委譲の子の環境に AI の子の形を当てる | `agents` | モジュール | `main` の起動の行（変更） |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | 変更 | ラッパーの会話の環境に 2 つを残す | — | モジュール | `child_env`（変更） |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 変更 | レーンの環境に 2 つを残し、要求元と違う環境では処理しない | `tracker` | モジュール | `spawn_env`（変更）・`submit`（変更）・`_handle_file`（変更）・`redmine_env`（新設） |
| `plugins/ndf/src/ndf/domains/relay/tmux.py` | 変更 | 2 つの値を引数に載せずにセッションへ写す | `contracts.facts` | モジュール | `new_session_args`（変更） |
| `plugins/ndf/src/ndf/progress/plan/keep.py` | 変更 | 2 つの無い環境から Redmine の計画の見守りプロセスを起動し直さない | `tracker` | モジュール | `ensure`（変更） |
| `plugins/ndf/src/ndf/domains/tickets/read.py` | 変更 | コピーが無いときの案内の文 | `redmine` | モジュール | `read_copy`（変更） |
| `plugins/ndf/src/ndf/domains/records/close_release.py`・`issues_entry.py`、`plugins/ndf/src/ndf/domains/release/acceptance_record.py` | 変更 | キーが無いときの案内の文 | `redmine` | モジュール | 停止理由の文を作る行（変更） |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | 変更 | 2 つの環境変数の入れ方と、工程を進められる会話と実行を書く | — | 文書 | — |

## 環境変数の表

### 変える行と列

列を 2 つ足す。どちらも任意の列で、無ければ今の振る舞いになる。

| 列 | 型 | 意味 |
| --- | --- | --- |
| `ai_child` | 文字列 | `drop` なら、NDF が作業を任せて起動する AI とその子の環境から外す（設計書の決定 2） |
| `tmux_update` | 真偽 | 真なら、レーンの tmux の `update-environment` に名前を足し、値をクライアントのプロセスの環境から新しいセッションへ写す（決定 3） |

2 つの行は次のようにする。

| 行 | 足す列 | 説明の文（`meaning`）の改め方 |
| --- | --- | --- |
| `REDMINE_API_KEY` | `ai_child: "drop"`・`tmux_update: true` | 「Redmine の API キー。`issues.primary` が `redmine` のときにチケットの読み書きへ使い、`REDMINE_URL` の接続先にだけ送る。ラッパーの会話・レーン・耐久ワークフロー・見守りプロセスへはそのまま引き継ぎ、NDF が作業を任せた AI とその子へは渡さない。値は引数・ログ・結果・記録に出さない。無ければチケットを書かず、コピーを読むだけ（#5418・#5574）」 |
| `REDMINE_URL` | `ai_child: "drop"`・`tmux_update: true`・`tmux_arg: false` | 今の文に「`REDMINE_API_KEY` と同じく引き継ぎ、AI の子へは渡さない（#5574）」を足す |

2 つの行には列 `keeper` と `child` を足さない。`keeper` が無いので、`save_start` は `start.json` に残さず、`counted_secrets` は数えず、`restart_env` は呼び出し元の値をそのまま渡す（決定 5）。`child` が無いので、`child_env` の表の処理は 2 つを外さない。

`plugins/ndf/docs/contracts/env.md` は表から作り直す。

## キーを持つかを答える処理（`adapters/redmine.py`）

### 関数の仕様

| 関数 | 入力 | 出力 | 前提 | 後の状態 |
| --- | --- | --- | --- | --- |
| `take_key(environ)` | 起動の直後の環境 | 無し | `__main__.py` が引数を読む前に 1 度呼ぶ | 環境の `REDMINE_API_KEY` が空でなければ、プロセスの変数に持ち、`run_log.add_secret` に加える。環境からは取り除かない（今は `pop` で取り除く） |
| `held_key()` | 無し | キーか `None` | — | `NDF_AI_CHILD` が `os.environ` にあれば `None`。無ければ持っているキー |
| `no_key_reason()` | 無し | 停止理由の文 | — | 「API キーが無い（環境変数 `REDMINE_URL` と `REDMINE_API_KEY` を入れたシェルから、会話か並列開発計画を始め直す）」 |

`keyed_start_hint` を消す。呼ぶ 4 か所（`tickets/read.py` の `read_copy`、`records/close_release.py`、`records/issues_entry.py`、`release/acceptance_record.py`）は、それぞれの文から「`{redmine.keyed_start_hint()}`」と「環境変数 `REDMINE_API_KEY` を入れて起動した会話で打つ」を外し、`no_key_reason()` と同じ案内（2 つの環境変数を入れたシェルから始め直す）に向け直す。`read_copy` の「キーを持つ会話で `ndf tickets show <番号>` を打つ」は残す。

### 異常系の処理

| 異常 | 扱い |
| --- | --- |
| `REDMINE_API_KEY` が空文字 | 持たない（今のまま） |
| `NDF_AI_CHILD` があり、環境にキーもある | `held_key` は `None`。キーは伏せる値に加えたまま |

### 単体テストの観点

- `take_key` の後も `os.environ` に `REDMINE_API_KEY` が残り、`held_key` がその値を返す
- `NDF_AI_CHILD` がある環境では、キーがあっても `held_key` が `None`
- `no_key_reason` に 2 つの変数の名前があり、「`command claude`」が無い。`keyed_start_hint` を呼ぶ所が残っていない

## AI の起動（`adapters/agents.py`・`adapters/claude.py`・`delegate_run_cli.py`）

### 関数の仕様

| 関数 | 入力 | 出力 | 前提 | 後の状態 |
| --- | --- | --- | --- | --- |
| `ai_child_env(base)` | AI の子へ渡す前の環境 | 新しい環境 | — | `base` から、表の列 `ai_child` が `drop` の変数を外し、`NDF_AI_CHILD=1` を足した写し。`base` は変えない |

今の `ai_child_env()` は、足すマーカーだけの辞書を返し、使う 3 か所が自分で重ねている。この設計では、渡す前の環境を受け取り、外す処理とマーカーを足す処理を 1 つにまとめる。3 か所は次のように変える。

| 使う所 | 今 | この設計の後 |
| --- | --- | --- |
| `agents._start` | `child_process_env({**spec.env, **ai_child_env()})` | `ai_child_env(child_process_env(spec.env))`（`spec.env` が `None` なら `child_process_env()`）。`child_process_env` が記録の `child_env` を重ねた後で外すので、記録が 2 つを戻すことは無い |
| `claude._launch_once` | `{**run.env, **slot_env, **ai_child_env()}` | `ai_child_env({**run.env, **slot_env})` |
| `delegate_run_cli` | `{**os.environ, **agents.ai_child_env()}` | `agents.ai_child_env(os.environ)` |

### 単体テストの観点

- 3 か所のそれぞれで、親の環境に 2 つがあっても、子へ渡す環境に 2 つが無く `NDF_AI_CHILD` がある
- 表の列 `ai_child` の無い変数は外さない

## 子の環境とレーンの環境（`session_env.py`・`hub.py`・`tmux.py`）

### 関数の仕様

| 関数 | 変える所 | 後の状態 |
| --- | --- | --- |
| `session_env.child_env` | `out.pop(redmine.KEY_ENV, None)` の行と、`redmine` の読み込みを消す | ラッパーの会話と supervise の子の環境に 2 つが残る。supervise の子の `claude -p` は、`claude._launch_once` を通るので、そこで外れる |
| `hub.spawn_env` | `env[redmine.KEY_ENV] = ""` の行を消す | レーンの環境に、処理する側の 2 つの値が残る。無ければ入らない |
| `tmux.new_session_args` | `new-session` の前に、表の列 `tmux_update` が真の名前ごとに `set-option -g 'update-environment[<添字>]' <名前>` と `;` を足す | 値は引数に載らない。`REDMINE_URL` は `tmux_arg: false` なので `-e` にも載らない |

`update-environment` の添字は、名前ごとに固定する。表の行の順に `90` から振る（`REDMINE_API_KEY` が `90`、`REDMINE_URL` が `91`）。tmux の既定の一覧は小さい添字（`0` から）を使うので重ならず、何度打っても同じ添字を上書きするだけで一覧は増えない。`90` という値は、既定の一覧と離すためだけの詳細設計の決めで、`tmux.py` の定数に置く。

### 異常系の処理

| 異常 | 扱い |
| --- | --- |
| tmux が添字の指定を受け付けない（古い版） | `new-session` と同じ呼び出しなので、起動の失敗として今の `started.ok` が偽の経路で理由を返す。設計書の「未確認のまま残ること」で、実装のときに確かめる |

### 単体テストの観点

- `child_env` と `spawn_env` の出力に 2 つがあり、空文字にしない
- `new_session_args` の結果に、2 つの名前の `update-environment` の設定が `new-session` より前にあり、2 つの値が引数のどこにも無い
- 差し替えた tmux の呼び出しで、クライアントのプロセスの環境に 2 つが渡る

## ハブの要求（`hub.py`）

### 関数の仕様

| 関数 | 入力 | 出力 | 後の状態 |
| --- | --- | --- | --- |
| `redmine_env(environ)`（新設） | 環境 | `{"endpoint": 識別子か None, "key": 真偽}` | 識別子は、`REDMINE_URL` が空でなければ `tracker.endpoint_of(tracker.endpoint_key(値))`（SHA-256 の先頭 16 文字）。`key` は `REDMINE_API_KEY` が空でないか |
| `submit(ctx, request)` | — | — | 書く要求に `"redmine_env": redmine_env(ctx.environ)` を足す |
| `_handle_file(ctx, path)` | — | 結果か `None` | 要求を読んだ後、要求に `redmine_env` があり、`redmine_env(ctx.environ)` と違えば `None` を返す（要求のファイルは消さない）。無いか同じなら今のとおり処理する |

今の `drain` は、`_handle_file` が `None` を返した要求を、結果を書かずに残して次へ進む。要求元の `submit` は結果を待つ間に `drain(ctx)` を打ち続けるので、残った要求は要求元が排他を取ったときに処理する。要求元の待ちの上限は今のまま（ハブの起動の待ち時間）で、上限を過ぎれば今のとおり要求を消して失敗を返す。

### 異常系の処理

| 異常 | 扱い |
| --- | --- |
| `redmine_env` の形が違う（辞書でない・項目が無い） | 違うものとして処理しない。要求元が自分で処理する |
| 要求元が前の版で `redmine_env` を載せない | 今のとおり誰でも処理する |
| 前の版のハブが処理する | 項目を無視して自分の環境で起動する。前の版の `spawn_env` はキーを空文字にするので、レーンはキーを持たずに止まる |

### 単体テストの観点

- 書いた要求のファイルに `redmine_env` があり、URL とキーの値が無い
- 処理する側の識別子かキーの有無が違う要求は、`_handle_file` が `None` を返し、ファイルが残る。同じなら処理する
- 要求元の `drain` が、ハブの残した要求を処理する（差し替えた `Context` を 2 つ使い、実際の待ちと子のプロセスを使わない）

## 見守りプロセスの起動し直し（`progress/plan/keep.py`）

### 関数の仕様

| 関数 | 変える所 | 後の状態 |
| --- | --- | --- |
| `ensure(where, plan, view, environ)` | `restartable` の判定の後、`detach` の前に、作業場所のメインディレクトリが `tracker.kind_of(...) == tracker.REDMINE` で、`environ` の `REDMINE_URL` か `REDMINE_API_KEY` が空なら、起動せずに `"down"` と警告を返す | 警告は「計画 <計画> の見守りプロセスが居ない。この環境には REDMINE_URL か REDMINE_API_KEY が無いので起動し直さない。2 つを入れたシェルから ndf lanes start --resume <計画> を打ち直す」。値は出さない |

`save_start`・`restart_env`・`counted_secrets`・`keep_decide.restartable` は変えない。表の 2 つの行が列 `keeper` を持たないので、2 つは `start.json` に残らず、秘密の変数に数えられず、起動し直しでは呼び出し元の値がそのまま渡る。この扱いはテストで縛る。

管理先の判定に使うメインディレクトリは、`where` が今持つ作業場所から求める（`ensure` が既に使う `plan_run.record_dir(where.cwd, plan)` と同じ作業場所）。`.ndf/project.json` を読めないときは、Redmine でないものとして今のとおり起動し直す（読めない設定で起動し直しを止めない）。

### 単体テストの観点

- Redmine のリポジトリの計画で、2 つの片方が無い `environ` では `detach` を呼ばず、警告に `--resume` があり値が無い
- 2 つがそろえば `detach` を呼び、渡す環境に 2 つがある
- GitHub Issues のリポジトリでは、2 つの有無によらず今のとおり起動する
- `counted_secrets` が 2 つを数えず、`save_start` が書く `start.json` に 2 つが無い

## 停止理由を出す所

| 所 | 今の文 | この設計の後 |
| --- | --- | --- |
| `adapters/redmine.py` の `no_key_reason` | 「API キーが無い（環境変数 REDMINE_API_KEY を入れた会話で打つ＋ヒント）」 | 「API キーが無い（環境変数 REDMINE_URL と REDMINE_API_KEY を入れたシェルから、会話か並列開発計画を始め直す）」 |
| `tickets/read.py` の `read_copy` | 「キーを持つ会話で `ndf tickets show <番号>` を打つ＋ヒント」 | ヒントを外す |
| `records/close_release.py` | 「チケットを閉じるには API キーが必要（環境変数 REDMINE_API_KEY を入れて起動した会話で打つ＋ヒント）」 | 「チケットを閉じるには API キーが必要（」＋ `no_key_reason` と同じ案内＋「）」 |
| `records/issues_entry.py` | 「環境変数 REDMINE_API_KEY を入れた会話で次のコマンドを打つ＋ヒント: <コマンド>」 | 「環境変数 REDMINE_URL と REDMINE_API_KEY を入れた会話で次のコマンドを打つ: <コマンド>」 |
| `release/acceptance_record.py` | 「対応の記録を足すには API キーが必要（…＋ヒント）」 | `close_release.py` と同じ形 |

## 課題管理ツールごとの事情（`issue-trackers.md`）

Redmine のセクションに、この設計の後の動きで次を書く。

- キーと接続先は、会話か計画を始めるシェルの環境変数 `REDMINE_URL` と `REDMINE_API_KEY` に入れる。シェルの設定ファイルに書いておけば入れ直さなくてよい。リポジトリの設定には書かない
- 2 つを入れたシェルから始めたラッパーの会話・並列開発計画のレーン・耐久ワークフロー・見守りプロセスで工程を進められる。NDF が作業を任せた AI には渡さず、AI はチケットのコピーを読み、書き込みは呼び出し元が行う
- マシンを再起動した後と、見守りプロセスが止まった後にキーの無いシェルから `ndf lanes` のコマンドを打ったときは、2 つを入れたシェルから `ndf lanes start --resume <計画>` を打ち直す
- キーを入れ替えたら、新しいシェルから会話か計画を始め直す。動いている計画は `ndf lanes start --resume` で替わるまで前のキーを使う
- Factory との取り決め（設計書の決定 7）: 実行ジョブの環境に 2 つを与える。1 つの OS の利用者は、同時には 1 人の Redmine の利用者のジョブだけを動かす

書く前に、2 つを入れたシェルと入れないシェルで `ndf tickets show` を打ち、結果を確かめる。
