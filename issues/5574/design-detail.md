# Redmine: 利用者の側に一度置いた API キーで工程を進めるための詳細設計（#5574）

元の設計書は [design.md](./design.md) である。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。決定の中身は設計書の「決定の記録」を番号で指し、ここで新たに決めたことにだけ理由を書く。

## モジュールマップ

この設計では、キーのファイル・計画の接続先の記録・起動の値のファイルの 3 つを、新設する 1 つのモジュール（`adapters/redmine_key.py`）にまとめる。3 つとも「ホームの下の、本人だけが読めるファイルを、開いた実体で確かめて読み書きする」同じ規則で守るため、確かめの部品（階層を 1 つずつ開く処理と ACL の確かめ）を共有する。接続先の形をそろえる処理は、最も下の層の `values.py` へ移す。

```text
plugins/ndf/src/ndf/
├── values.py                         # endpoint_key を移し、形の確かめと表示用の形を足す
├── core/tracker.py                   # URL の確かめと parse_ref のエラーの文を変える
├── adapters/
│   ├── redmine_key.py *              # キーのファイル・計画の接続先の記録・起動の値のファイル・ACL の確かめ
│   ├── redmine.py                    # held_key の判定を変え、Client が自分でキーを得ないようにする
│   └── agents.py                     # Codex のシェルのコマンドへマーカー NDF_AI_CHILD を届ける
├── domains/
│   ├── tickets/{cli,context,read}.py # ndf tickets key、context_of の確かめ、停止の分岐
│   ├── records/{close_release,issues_entry}.py
│   ├── release/acceptance_record.py
│   └── relay/{hub,cli}.py            # 起動の値のファイルの要求と ndf relay run の取り出し
└── progress/plan/cli.py              # ndf lanes start の接続先の決定と _cmd_run の読み直し
plugins/ndf/contracts/domains/{env,runtimes}.json
```

依存の向き: `values.py`（標準ライブラリだけ）← `core/tracker.py`・`adapters/redmine_key.py` ← `adapters/redmine.py` ← `domains/*`・`progress/plan/cli.py` の一方向である。`redmine_key.py` は `values.py` と標準ライブラリ（`os`・`pwd`・`fcntl`・`ctypes`・`json`）だけを読み、`core/` と `domains/` を読まない。`domains/relay/cli.py` は計画の保存キーを作るために `progress/plan` の `plan_id` を読む（`domains` から `progress` を読む向きは既にある。例: `domains/relay/wrapper_notice.py`）。循環は無い。

分け方の理由: 接続先をそろえる処理を `values.py` へ移すのは決定 8 のとおり、下の層の `redmine_key.py` からも呼ぶためである。3 種類のファイルを 1 モジュールにまとめるのは、詳細設計で決めた。確かめの規則（「接続先を残すファイルの確かめ」）が 1 つであり、ファイルごとにモジュールを分けると、確かめの部品を別のモジュールへ公開する境界が増えるためである。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/values.py` | 変更 | 接続先の形を確かめ、そろえ、表示用の形にする | 標準ライブラリ | モジュール | `endpoint_problem`（新設）・`endpoint_key`（`core/tracker.py` から移す・変更）・`endpoint_shown`（新設） |
| `plugins/ndf/src/ndf/core/tracker.py` | 変更 | 設定と `REDMINE_URL` を確かめ、参照を読む | `values` | モジュール | `_https`（変更）・`parse_ref`（変更）・`endpoint_key`（削除。`values` へ移す）・`_url_origin`（削除） |
| `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | 本人だけが読めるファイルを開いた実体で確かめて読み書きする | `values` | モジュール | `home_dir`・`open_private`・`has_acl`・`read_key`・`set_key`・`remove_key`・`key_status`・`plan_store_key`・`plan_lock`・`read_plan_endpoint`・`write_plan_endpoint`・`drop_plan_endpoint`・`write_launch_values`・`peek_launch_values`・`take_launch_values`・`drop_launch_values`・`sweep_launch_values` |
| `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | キーを持つかを答え、REST API を呼ぶ | `redmine_key`・`values`・`http`・`run_log` | モジュール・`Client` | `held_key`（変更）・`key_refusal`（新設）・`no_key_reason`（変更）・`keyed_start_hint`（削除）・`Client.__init__`（変更）・`Client._call`（変更） |
| `plugins/ndf/src/ndf/adapters/agents.py` | 変更 | AI の起動の引数にマーカーの届け方を足す | `contracts.facts` | モジュール | `marker_args`（新設） |
| `plugins/ndf/src/ndf/domains/tickets/context.py` | 変更 | 管理先を確かめて文脈を作る | `tracker`・`redmine_key` | モジュール | `context_of`（変更）・`user_config_dirs`（変更） |
| `plugins/ndf/src/ndf/domains/tickets/read.py` | 変更 | 送り先を確かめて `Client` を作り、チケットを読む | `redmine`・`values` | モジュール | `client_of`（変更）・`ticket`（変更）・`read_copy`（変更） |
| `plugins/ndf/src/ndf/domains/tickets/cli.py` | 変更 | `ndf tickets key` を文脈を開く前に振り分ける | `redmine_key`・`values` | モジュール | `main`（変更）・`key_main`（新設） |
| `plugins/ndf/src/ndf/domains/records/close_release.py` | 変更 | 停止理由の文を差し替える | `redmine` | モジュール | `_closing_context` の停止の文（変更） |
| `plugins/ndf/src/ndf/domains/records/issues_entry.py` | 変更 | 停止理由の文を差し替える | `redmine` | モジュール | 停止の文を作る所（変更） |
| `plugins/ndf/src/ndf/domains/release/acceptance_record.py` | 変更 | 停止理由の文を差し替える | `redmine` | モジュール | 停止の文を作る所（変更） |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 変更 | 新しい種別の要求を照合して起動し、起動の値のファイルを片付ける | `redmine_key`・`registry` | モジュール | `handle`（変更）・`spawn`（変更）・`restart`（変更）・`spawn_env`（変更）・`_launch`（変更）・`_launch_matches`（新設）・`drain`（変更） |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | 要求元で接続先を決め、`ndf relay run` で取り出す | `redmine_key`・`tracker`・`progress.plan` | モジュール | `_hub`（変更）・`_launch_endpoint`（新設）・`_run`（変更）・`_adopt_launch_values`（新設） |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | 計画の接続先を決め、耐久ワークフローの入口で読み直す | `redmine_key`・`tracker` | モジュール | `_fix_plan_endpoint`（新設）・`_dispatch`（変更）・`_cmd_run`（変更） |
| `plugins/ndf/contracts/domains/env.json` | 変更 | `REDMINE_URL` を tmux の引数に載せない | — | 表 `env` | `REDMINE_URL` の行の `tmux_arg: false` と説明 |
| 表 `runtimes`（`plugins/ndf/contracts/domains/runtimes.json`） | 変更 | ランタイムごとのマーカーの届け方 | — | 表 `runtimes` | 列 `child_marker_args` |
| `plugins/ndf/docs/contracts/env.md` | 変更 | 環境変数の表の文書を作り直す | — | — | — |
| `plugins/ndf/skills/development-workflow/references/issue-trackers.md` | 変更 | キーの置き方と Factory との取り決め | — | — | — |

型の関係は設計書に「構造」のセクションが無いため、関数の仕様の表と「内部のデータと定数」で示す。

## 接続先をそろえる処理

満たす決定: 決定 8、受け入れ条件 7・8

分け方の理由: 決定 8 のとおり、形の確かめ・そろえる処理・表示用の形を 1 か所に置く。3 つを別の関数にするのは、呼ぶ所ごとに要るものが違うためである（`ndf tickets key status` は表示用の形だけ、`client_of` はそろえた形の比較だけを使う）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `endpoint_problem` | `plugins/ndf/src/ndf/values.py` | 新設 | `(url: str) -> Optional[str]` | 受け入れる形でなければ、満たさない条件の名前を返す。形に合えば `None` |
| `endpoint_key` | `plugins/ndf/src/ndf/values.py` | 変更（`core/tracker.py` から移す） | `(url: str) -> str` | スキームとホストを小文字にし、既定のポートと末尾の `/` を除き、IPv6 のホストの角括弧を残した形を返す |
| `endpoint_shown` | `plugins/ndf/src/ndf/values.py` | 新設 | `(url: str) -> str` | スキーム・ホスト・ポートと、ベースパスがあれば「ベースパスあり（識別子 <8 文字>）」を返す |
| `_https` | `plugins/ndf/src/ndf/core/tracker.py` | 変更 | `(value: Any, field: str) -> str`（変えない） | `endpoint_problem` で確かめ、外れれば値を含めずに入力元と条件の名前を `ConfigError` に入れる |

- `endpoint_key`
  - 事前条件: `endpoint_problem(url)` が `None` である。呼ぶ所（`_https`・`set_key` など）が先に確かめる
  - 事後条件: `endpoint_key(endpoint_key(u)) == endpoint_key(u)` が成り立ち、結果が `urlsplit` で読み直せる `https` の URL である
- `endpoint_shown`
  - 事前条件: `endpoint_problem(url)` が `None` である
  - 事後条件: 結果にベースパスの文字列が含まれない。識別子は `values.text_digest(endpoint_key(url))[:8]`

これまで `endpoint_key` は URL として読めない値を元のまま返していた。この設計では、呼ぶ前に必ず `endpoint_problem` を通すため、読めない値を受け取る経路が無くなる。移した後の `endpoint_key` は、読めない値を受け取ったら `ValueError` を出す（呼ぶ側の確かめ漏れを隠さないため）。`core/tracker.py` の `endpoint_key` と `_url_origin` は消し、呼ぶ所（`domains/tickets/context.py`・`domains/tickets/read.py`・`parse_ref`）を `values.endpoint_key` へ向ける。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `endpoint_problem` | 条件に外れる | 利用者名・パスワード・クエリ・フラグメントがある、`https` でない、ホストが無い、ポートが範囲外か数でない、解析できない | `urlsplit` と `.port` の `ValueError` を含む | 条件の名前を返す | 無し（呼ぶ側が出す） | 再実行できる |
| `_https` | `ConfigError` | `endpoint_problem` が条件の名前を返した | 関数の中 | 止める | 「`REDMINE_URL` が受け入れる形でない（利用者名・パスワードがある）」のように入力元と条件の名前。値は出さない。`stopped` | 値を直して打ち直す |
| `endpoint_key` | `ValueError` | 確かめを通していない値を渡した | 関数の中 | 呼び出し元へ返す | 実装の誤りとして例外のまま | 呼ぶ側を直す |

### 分岐の条件と結果

`endpoint_problem` は次の順に確かめ、最初に外れた条件の名前を返す。順序は、利用者が直す順（まず読めるか、次にスキーム、次に秘密）に合わせた。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `endpoint_problem` | `urlsplit` が `ValueError` | 「URL として読めない」 |
| `endpoint_problem` | スキームが `https` でない | 「`https` でない」 |
| `endpoint_problem` | `hostname` が無い | 「ホストが無い」 |
| `endpoint_problem` | `.port` が `ValueError` か 1〜65535 の外 | 「ポートが正しくない」 |
| `endpoint_problem` | `username` か `password` がある | 「利用者名・パスワードがある」 |
| `endpoint_problem` | `query` がある | 「クエリがある」 |
| `endpoint_problem` | `fragment` がある | 「フラグメントがある」 |
| `endpoint_problem` | どれにも当たらない | `None` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `endpoint_problem` | `values.URL_USERINFO`、`core/tracker.py` の `_https` | `grep -rn "URL_USERINFO\|def _https" plugins/ndf/src/ndf` | 使えない。`URL_USERINFO` は文中の userinfo を伏せる正規表現で、クエリ・ポートを確かめない。`_https` は `https://` とホストしか見ない。`_https` は `endpoint_problem` を呼ぶ側に変える |
| `endpoint_shown` | `tracker.endpoint_of`（SHA-256 の先頭 16 文字） | `grep -rn "def endpoint_of" plugins/ndf/src/ndf` | 使わない。`endpoint_of` は `core/` にあり、下の層の `values.py` から読めない。同じ計算を `values.text_digest` で行い、先頭 8 文字を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `endpoint_problem` | `https://redmine.example.test/redmine` で `None` | ポート 1 と 65535 は通り、0 と 65536 は「ポートが正しくない」 | 表の 7 つの条件ごとに 1 件。`https://u:p@h`・`https://h/?token=x`・`https://h/#x`・`http://h`・`https://h:abc` |
| `endpoint_key` | 大文字のホスト・`:443`・末尾の `/` がそろう | `https://[2001:db8::1]:8443/redmine` が角括弧を保ち、2 回通しても同じ | 確かめていない値で `ValueError` |
| `endpoint_shown` | ベースパスの無い接続先はスキーム・ホスト・ポートだけ | ベースパスに架空のトークンを入れた接続先で、出力にトークンが無い | — |
| `_https` | 形に合う値を返す | — | 各条件で、理由に入力元の名前と条件の名前があり、入力値が無い |

## キーのファイルの部品

満たす決定: 決定 1・2・6、受け入れ条件 5・7・9・10

分け方の理由: 読み取り（`read_key`）と書き換え（`set_key`・`remove_key`）と一覧（`key_status`）を分ける。決定 6 のとおり、書き換えだけがロックを取り、読み取りはロックを取らないためである。ファイルの中身の確かめ（`_parse_entries`）は 3 つが共有する。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `home_dir` | `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | `() -> Path` | `pwd.getpwuid(os.getuid()).pw_dir` を返す。テストはこの関数を差し替える |
| `read_key` | 同上 | 新設 | `(endpoint: str) -> str` | 開いた実体を確かめてキーのファイルを読み、そろえた接続先のキーを返す |
| `set_key` | 同上 | 新設 | `(endpoint: str, key: str) -> None` | ロックの下で、接続先のキーを置くか置き換え、ファイル全体を入れ替える |
| `remove_key` | 同上 | 新設 | `(endpoint: str) -> bool` | ロックの下で、接続先の項目だけを消す。項目が無ければファイルを変えずに偽を返す |
| `key_status` | 同上 | 新設 | `() -> KeyStatus` | 接続先ごとの状態と、形の違う項目名の件数を返す。キーの値を返さない |
| `_parse_entries` | 同上 | 新設 | `(raw: bytes) -> Entries` | UTF-8 の JSON を、重複した項目名を検出しながら読み、項目を「使える」「形が違う」「項目名が違う」に分ける |
| `_rewrite_keys` | 同上 | 新設 | `(change: Callable[[dict[str, str]], Optional[dict[str, str]]]) -> bool` | ロックを取ってから読み、`change` の結果を一時ファイル経由で入れ替える。`change` が `None` を返せば書かない |

- `read_key`
  - 事前条件: 呼ぶ側（`held_key`）が `issues.primary` が `redmine` だと確かめ済みで、`endpoint` は `endpoint_problem` を通っている
  - 事後条件: 返した値は空でなく、空白と制御文字を含まない
  - 副作用: ファイルを読む。書かない
- `set_key`・`remove_key`
  - 事前条件: `NDF_AI_CHILD` が無い（`key_main` が確かめる）。`endpoint` は確かめ済み
  - 事後条件: `redmine.json` は `0600` の通常のファイルで、ほかの接続先の項目は前と同じ値を持つ
  - 副作用: `.config`・`.config/ndf` を `0700` で作りうる。`redmine.lock`・一時ファイル・`redmine.json` を書く

### 異常系の処理

失敗はすべて `KeyFileError`（中身は「内部のデータと定数」の `Refusal`）で呼び出し元へ返す。`held_key` はこれを覚えて「持たない」と答え、`key_main` は `stopped` で出す。

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_key` | 原因「無い」 | `.config`・`.config/ndf`・`redmine.json` が無いか、接続先の項目が無い | `open_private` の `FileNotFoundError`、項目の検索 | 呼び出し元へ返す | 「Redmine の API キーが無い。`REDMINE_URL=<接続先> ndf tickets key set` で置く」。`stopped` | `set` の後に打ち直せる |
| `read_key` | 原因「権限が広い」 | 階層・ファイルの持ち主か権限か ACL が表に外れる | `open_private` | 呼び出し元へ返す | 外れたパス・条件・直すコマンド（ACL のときは外すコマンドを出さず、ACL の用途を確かめてから外すよう案内する）。`stopped` | 直して打ち直せる |
| `read_key` | 原因「読めない」 | JSON でない、トップレベルがオブジェクトでない、項目名の重複、今の接続先の値の型が違う、ACL を確かめられない | `_parse_entries`、`has_acl` | 呼び出し元へ返す | 「キーのファイルを読めない（項目名の重複）」など。キーの値は出さない。`stopped` | ファイルを直すか `set` で置き直す |
| `read_key` | 原因「空」 | 今の接続先の値が空文字 | `_parse_entries` | 呼び出し元へ返す | 「キーが空」と `set` の案内。`stopped` | 置き直せる |
| `set_key`・`remove_key` | 書かずに止まる | 階層の確かめに外れる、ほかの項目の形が違う、項目名の重複、一時ファイルが ACL を受け継いだ | `open_private`・`_parse_entries`・`has_acl` | 止める | 原因と直し方。`stopped` | 一時ファイルは消してから止まる。直して打ち直せる |
| `set_key`・`remove_key` | 入れ替えの失敗 | `os.replace` の `OSError` | `_rewrite_keys` | 止める | 「キーのファイルを入れ替えられない」と `OSError` の種類。`stopped` | 一時ファイルを消す。`redmine.json` は前の中身のまま。打ち直せる |
| `key_status` | 階層の確かめに外れる | 読み取りと同じ | `open_private` | 状態として返す | 外れたパスと条件を一覧に出す。`ok` | — |

「ACL を確かめられない」を原因「読めない」に含めるのは、詳細設計で決めた。設計書は原因を 4 つ（無い・権限が広い・読めない・空）に限っており、確かめられないことは「権限が広い」と断定できないためである。理由の文には「ACL を確かめられない」と書き、原因を取り違えないようにする。

### 分岐の条件と結果

キーのファイルの形と、読み取り・書き換え・一覧の扱いは、設計書の「キーのファイルの形」の表が持つ。`_parse_entries` はその表の 5 行を次の値に分ける。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_parse_entries` | UTF-8 でない・JSON でない・トップレベルがオブジェクトでない | `KeyFileError(unreadable)` |
| `_parse_entries` | `object_pairs_hook` が同じ項目名を 2 回受けた | `KeyFileError(unreadable, "項目名の重複")` |
| `_parse_entries` | 項目名が `endpoint_problem` を通らないか、`endpoint_key(項目名) != 項目名` | `Entries.bad_names` の件数に数える |
| `_parse_entries` | 項目名は正しく、値が文字列でない・空・空白か制御文字を含む | `Entries.bad_values` に項目名を入れる |
| `_parse_entries` | どれにも当たらない | `Entries.keys` に入れる |

`read_key` は、`Entries.keys` に今の接続先があればそれを使い、`bad_values` にあれば「空」か「読めない」で止まる。`set_key`・`remove_key` は、`bad_names` か `bad_values` が 1 つでもあれば書かない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `KEY_DIR` | 定数 | `plugins/ndf/src/ndf/adapters/redmine_key.py` | `(".config", "ndf")` |
| `KEY_FILE`・`KEY_LOCK` | 定数 | 同上 | `"redmine.json"`・`"redmine.lock"` |
| `Cause` | 型（`StrEnum`） | 同上 | `missing`・`too_open`・`unreadable`・`empty` |
| `Refusal` | 型（`NamedTuple`） | 同上 | `cause: Cause`、`path: Optional[Path]`、`condition: str`、`fix: Optional[str]`（直すコマンド） |
| `KeyFileError` | 型（例外） | 同上 | `refusal: Refusal` を持つ |
| `Entries` | 型（`NamedTuple`） | 同上 | `keys: dict[str, str]`、`bad_values: tuple[str, ...]`、`bad_names: int` |
| `KeyStatus` | 型（`NamedTuple`） | 同上 | `rows: tuple[StatusRow, ...]`、`bad_names: int`、`refusal: Optional[Refusal]` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別々の接続先への `set`・`remove` | `redmine.json` | `redmine.lock` に `fcntl.flock(LOCK_EX)`。ロックを取った後に読み、`os.replace` の後に放す | `set` は同じ値で何度打っても同じ結果。中断しても `os.replace` の前なら前の中身が残る。一時ファイルは `try/finally` で消す |
| `set` と読み取り（`read_key`） | `redmine.json` | 読み取りはロックを取らない。`os.replace` は 1 回の操作なので、読み手は前か後の片方を読む | 読み取りは書かないので再実行できる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `key_main`（`set`・`remove`・`status`） | 接続先の表示用の形、原因、外れたパス | 結果 JSON | キーの値、ベースパス、形の違う項目名 |
| `read_key` | 無し（`Refusal` を返すだけ） | — | キーの値 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `home_dir` | `pathlib.Path.home`、`domains/tickets/context.py` の `user_config_dirs` | `grep -rn "Path.home\|getpwuid" plugins/ndf/src/ndf` | 使えない。どちらも `HOME` を読む（決定 2） |
| `read_key`・`set_key`・`remove_key` | `domains/tickets/read.py` の `owner_only_dir`・`write_owner_only` | `grep -rn "def owner_only_dir\|def write_owner_only" plugins/ndf/src/ndf` | 使えない。パスで開き、`O_NOFOLLOW` と階層の確かめと ACL の確かめを持たない。下の層から `domains/` は読めない |
| `_rewrite_keys` | `domains/relay/signals.py` の `replace_json` | `grep -rn "def replace_json" plugins/ndf/src/ndf` | 使えない。一時ファイルの ACL を確かめず、`dir_fd` で開かない |
| `key_status` | 無し | `grep -rn "def .*status" plugins/ndf/src/ndf/adapters` | 該当なし |
| `_parse_entries` | `json.loads` の `object_pairs_hook` | Python の標準ライブラリの資料 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `read_key` | 2 つの接続先を持つファイルから今の接続先のキーを返す | 末尾の `/` や大文字のホストの違う `REDMINE_URL` でも同じ項目を読む | 無い・権限が広い（`.config` が `0775`）・リンク・ACL・壊れた JSON・オブジェクトでない・重複・空の各場合に `Cause` と理由が合い、理由にキーの値が無い |
| `set_key` | 新しい接続先を足し、ほかの項目を残す。作ったディレクトリが `0700`、ファイルが `0600` | 同じ接続先へもう一度打つと置き換わる | ほかの項目の形が違う・重複・一時ファイルの ACL で書かずに止まり、一時ファイルが残らない |
| `remove_key` | 指定の項目だけが消える | 項目が無ければファイルを変えずに偽 | 書かずに止まる場合は `set_key` と同じ |
| `key_status` | 接続先ごとに表示用の形で並ぶ | 形の違う項目名は件数だけ | 権限の外れを一覧に出す |
| `_rewrite_keys` | ロックを取った後に読む | A がロックを持つ間に始めた B は、A の入れ替えの後の中身を読む | `os.replace` の失敗で一時ファイルが消える |

## ACL の確かめ

満たす決定: 決定 1・2・5、受け入れ条件 5・7

分け方の理由: 設計書の「キーのファイルを開くときの確かめ」と「接続先を残すファイルの確かめ」は、確かめる階層と許すビットが違うだけで、開き方は同じである。そのため、階層ごとの規則をデータ（`DirRule`）にし、開く処理（`open_private`）を 1 つにした。ACL の確かめ（`has_acl`）は OS ごとの分岐を持つので、開く処理から分けた。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `open_private` | `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | `(rules: Sequence[DirRule], create: bool) -> int` | `/` からホームの親までを確かめ、ホームから `rules` の順に `O_NOFOLLOW \| O_DIRECTORY` と `dir_fd` で 1 階層ずつ開いて確かめ、最後のディレクトリの記述子を返す |
| `has_acl` | 同上 | 新設 | `(fd: int, default: bool) -> bool` | 開いた記述子にアクセスの ACL（`default` なら継承の指定の ACL も）があるかを返す |
| `_check_file` | 同上 | 新設 | `(fd: int, shown: Path) -> None` | 開いたファイルが通常のファイルで、持ち主が自分で、`0o077` のビットが無く、ACL が無いことを確かめる |
| `_check_ancestors` | 同上 | 新設 | `(home: Path) -> None` | `/` からホームの親までの各階層が、持ち主が自分か root で、グループかほかの利用者が書き込めるなら sticky ビットを持つことを確かめる |

- `open_private`
  - 事前条件: `rules` は設計書の表の並び（キーのファイルなら `.config`・`.config/ndf`、記録なら `.local`・`.local/state`・`.local/state/ndf`・`redmine`・`plans` か `launch`）
  - 事後条件: 返した記述子のディレクトリと、そこまでの各階層が表の条件を満たす。呼び出し元が記述子を閉じる
  - 副作用: `create` が真なら、無い階層を `os.mkdir(名前, 0o700, dir_fd=親)` で作り、作った後に開いて確かめる
- `has_acl`
  - 副作用: macOS では `ctypes` で libc を読み込む。外部のコマンドを起動しない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `open_private` | 原因「無い」 | 階層が無く `create` が偽 | `os.open` の `FileNotFoundError` | 呼び出し元へ返す | 呼び出し元の文 | 開いた記述子を閉じる。再実行できる |
| `open_private` | 原因「権限が広い」 | シンボリックリンク（`ELOOP`）、持ち主が違う、ビットが広い、ACL がある | `os.open` の `OSError(ELOOP)`、`os.fstat`、`has_acl` | 呼び出し元へ返す | パス・条件・直すコマンド（例: `chmod g-w /home/<利用者>/.config`） | 開いた記述子を閉じる。直して打ち直せる |
| `_check_ancestors` | 原因「権限が広い」 | 上の階層の持ち主が他人か、sticky ビット無しで書き込める | `os.stat` | 呼び出し元へ返す | パスと条件。直すコマンドは出さない（root の管理する階層のため） | 再実行できる |
| `has_acl` | 確かめられない | macOS で関数を読み込めない、`errno` が `ENOENT` 以外 | `ctypes` の呼び出し | 呼び出し元へ返す（原因「読めない」） | 「ACL を確かめられない（<パス>）」 | 再実行できる |
| `has_acl` | Linux で拡張属性を読めない | `os.listxattr` の `ENOTSUP` | `os.listxattr` | ACL 無しとして続ける | 無し | — |

Linux で `ENOTSUP` を「ACL 無し」と扱うのは、詳細設計で決めた。拡張属性を持たないファイルシステム（一部の tmpfs・overlay）は POSIX ACL も持てないため、ACL が付いていることは無い。`ENOTSUP` 以外の `OSError` は「確かめられない」とする。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `has_acl` | `sys.platform` が `linux` | `os.listxattr(fd)` に `system.posix_acl_access`（`default` なら `system.posix_acl_default` も）があれば真 |
| `has_acl` | `sys.platform` が `darwin` | `acl_get_fd_np(fd, ACL_TYPE_EXTENDED)` が `NULL` で `errno == ENOENT` なら偽、`NULL` でなければ `acl_free` して真、ほかは確かめられない |
| `has_acl` | ほかの OS | 確かめられない |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `DirRule` | 型（`NamedTuple`） | `plugins/ndf/src/ndf/adapters/redmine_key.py` | `name: str`、`forbid: int`（`0o022` か `0o077`）、`root_ok: bool`、`default_acl: bool` |
| `KEY_RULES` | 定数 | 同上 | `.config`（`0o022`）・`ndf`（`0o077`、継承の ACL も見る） |
| `STATE_RULES` | 定数 | 同上 | `.local`・`state`・`ndf`（`0o022`）・`redmine`（`0o077`、継承の ACL も見る） |
| `ACL_TYPE_EXTENDED` | 定数 | 同上 | `0x00000100`（macOS の `sys/acl.h`） |

ホームディレクトリの規則（持ち主が自分か root、`0o022`）は、`open_private` が `rules` の前に必ず当てる。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `has_acl` | `domains/entry/place.py` の `/bin/ls -lde` | `grep -rn "ls\", \"-lde\|-lde" plugins/ndf/src/ndf` | 使わない（設計書の方式の比較の表） |
| `open_private`・`_check_file` | `core/places.py` の `read_checkout_id`（`O_NOFOLLOW` で開く） | `grep -rn "O_NOFOLLOW" plugins/ndf/src/ndf` | 使えない。最後のファイルだけを `O_NOFOLLOW` で開き、途中の階層を確かめない |
| `_check_ancestors` | 無し | `grep -rn "S_ISVTX" plugins/ndf/src/ndf` | 該当なし |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `open_private` | 一時ディレクトリのホームで、作って開いた記述子を返す | `umask 002` で作っても `0700` になる。共用の `.local/state/ndf` が `0755` でも通る | 途中がリンク・持ち主が違う・グループから書ける各場合に、パスと直すコマンドが理由にある |
| `has_acl` | 差し替えた `os.listxattr` が ACL の名前を返せば真 | `ENOTSUP` で偽 | 差し替えた libc の読み込みの失敗と `EINVAL` で確かめられない。外部のコマンドを起動しない |
| `_check_ancestors` | `/tmp` の sticky ビットを許す | — | sticky の無いグループ書き込みの階層で止まる |

## キーを持つかを答える処理

満たす決定: 決定 3・4、受け入れ条件 1・9・10・11・12

分け方の理由: 判定（`held_key`）と、持たない理由の文（`no_key_reason`・`key_refusal`）を分ける。判定の結果を覚えるのは決定 3（1 プロセスで 1 度だけ）のとおりで、理由は停止を出す 4 か所が同じ文を使うためにここに置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `held_key` | `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | `() -> Optional[str]`（変えない） | `NDF_AI_CHILD` があれば `None`。無ければ環境変数のキー、無ければ `REDMINE_URL` の接続先でキーのファイルを 1 度だけ読み、得た値を、記録に出すときに伏せる値の一覧（`run_log.add_secret`）に加えて返す |
| `key_refusal` | 同上 | 新設 | `() -> Optional[Refusal]` | 直前の `held_key` で得られなかった原因を返す |
| `no_key_reason` | 同上 | 変更 | `() -> str`（変えない） | 原因ごとの文と `ndf tickets key set` の案内を返す。「`command claude`」の案内を出さない |
| `keyed_start_hint` | 同上 | 削除 | — | 呼ぶ所を `no_key_reason` へ向ける |

- `held_key`
  - 事前条件: 呼ぶ側が `issues.primary` が `redmine` だと確かめ済み（設計書の「今の姿」の表と `context_of`）
  - 事後条件: 1 プロセスで 2 回目以降は、ファイルを開かずに覚えた結果を返す
  - 副作用: キーのファイルを読む（最初の 1 回だけ）。`run_log.add_secret` に値を加える

`take_key` は変えない。`NDF_AI_CHILD` があっても起動の直後に環境から取り出し、伏せる値に加える（設計書の「キーを持つかの判定」）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `held_key` | キーを得られない | `REDMINE_URL` が無いか形に合わない、`read_key` が `KeyFileError` | 関数の中 | 既定値（`None`）で続け、原因を覚える | 無し（呼ぶ側が `no_key_reason` を出す） | 次のプロセスで読み直す |
| `held_key` | `NDF_AI_CHILD` がある | NDF が起動した AI | 関数の先頭 | `None` を返す。ファイルを開かない | 無し（`ticket()` はコピーを読む） | — |

### 分岐の条件と結果

判定の順序は設計書の「キーを持つかの判定」の図が持つ。覚える値は次のとおりである。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `held_key` | `NDF_AI_CHILD` あり | `None`、原因は「NDF が起動した AI」 |
| `held_key` | マーカー無し・環境変数のキーあり | 環境変数のキー |
| `held_key` | マーカー無し・環境変数のキー無し・`REDMINE_URL` 無し | `None`、原因「接続先が無い」 |
| `held_key` | マーカー無し・環境変数のキー無し・`REDMINE_URL` あり | `read_key` の結果か、その `Refusal` |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_held` | モジュールの変数 | `plugins/ndf/src/ndf/adapters/redmine.py` | `None`（`take_key` が入れる。今のまま） |
| `_looked` | モジュールの変数 | 同上 | `None`。判定の結果（`str` か `Refusal`）を覚える |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `held_key` | ファイルのキーを返し、伏せる値に加わる | 2 回呼んでもファイルを 1 回しか開かない（差し替えた `read_key` の呼び出しの数） | マーカーがあると、環境変数のキーとファイルの両方があっても `None` で、ファイルを開かない |
| `no_key_reason` | 原因ごとに `ndf tickets key set` の案内がある | — | 文に「`command claude`」とキーの値が無い |

## Redmine の REST API の部品

満たす決定: 決定 3・8、受け入れ条件 8・12

分け方の理由: 決定 3 のとおり、`Client` が自分でキーを得る経路を消す。キーは作るときの引数だけで受ける。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Client.__init__` | `plugins/ndf/src/ndf/adapters/redmine.py` | 変更 | `(url: str, key: str, transport: Optional[httpx.BaseTransport] = None) -> None` | キーを必須の引数にする（これまでは `Optional` で、省けば `held_key()` を使った） |
| `Client._call` | 同上 | 変更 | `(req: _Request, hooks: http.SendHooks = http.SendHooks()) -> tuple[int, dict[str, Any] \| None, bool]`（変えない） | `held_key()` を呼ばない。接続の失敗（`Kind.connect`）の理由に `endpoint_shown(self._base)` だけを入れる |

`key` を必須にすると、`Client(...)` を作るすべての所が影響を受ける。作る所は `client_of` だけにする（`grep -rn "Client(" plugins/ndf/src/ndf` で、テスト以外に `domains/tickets/read.py` の 1 か所だと確かめた）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Client._call` | `RedmineError(Kind.no_key)` | 空のキーを渡された | 関数の先頭 | 止める | `no_key_reason()` の文。`stopped` | 再実行できる |
| `Client._call` | `RedmineError(Kind.connect)` | 接続できない | `http.request_json` の状態 0 | 止める | 「<表示用の形> へ接続できなかった」。ベースパスは出さない | 再実行できる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Client._call` | 渡したキーを見出しに載せる | — | `held_key` を差し替えて値を返させても使わない。ベースパスに架空のトークンを持つ接続先の接続の失敗で、理由と `run.log` にトークンが無い |

## チケットの文脈

満たす決定: 決定 3・9、受け入れ条件 8・12

分け方の理由: 決定 3 のとおり、`context_of` が自分で管理先を確かめる。決定 9 のとおり、利用者の設定とみなす場所を OS の利用者の情報から求める。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `context_of` | `plugins/ndf/src/ndf/domains/tickets/context.py` | 変更 | シグネチャは変えない | `tracker.kind_of(main) != tracker.REDMINE` なら `ConfigError` で止まる |
| `user_config_dirs` | 同上 | 変更 | `(env: Mapping[str, str], scan_roots: Sequence[Path]) -> tuple[Path, ...]` | `redmine_key.home_dir()` の `.claude`・`.codex` と、`CLAUDE_CONFIG_DIR`・`CODEX_HOME` が指す場所のうち、リンクを解決した後に `scan_roots` の下に無いものだけを返す |

`user_config_dirs` に引数 `scan_roots` を足すのは、決定 9 の「検査の範囲の下に無いと確かめる」を関数の中で行うためである。`context_of` は `scan_roots_of` の結果を渡す。`TicketsContext.endpoint_id` は `values.endpoint_key` を呼ぶよう向け直すだけで、シグネチャを変えない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `context_of` | `ConfigError` | 管理先が Redmine でない | 関数の先頭 | 止める | 「`issues.primary` が `redmine` でない」。`stopped` | — |
| `user_config_dirs` | 候補が検査の範囲の下にある | `HOME` などをリポジトリの中へ向けた、リンク | `os.path.realpath` と `scan_roots` の比較 | 候補から外す（検査の対象に戻す） | 無し。接続を変える変数があれば `client_of` が止まる | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `context_of` | Redmine のリポジトリで文脈を作る | — | `github` と未設定で `ConfigError` |
| `user_config_dirs` | 差し替えた `home_dir` の `.claude`・`.codex` を返す | `HOME` を書き換えても結果が変わらない | `CLAUDE_CONFIG_DIR` をリポジトリの中へ向けると外れる。`~/.claude` がリポジトリの中へのリンクだと外れる |

## キーの登録のコマンド

満たす決定: 決定 6・7、受け入れ条件 4・5・11

分け方の理由: 決定 6 のとおり、`open_context()` より前に振り分ける。`key` の処理を `key_main` に分け、`main` は先頭で振り分けるだけにする。今の `_parser` は文脈を前提にした引数を持つので、`key` を同じパーサーに混ぜない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `main` | `plugins/ndf/src/ndf/domains/tickets/cli.py` | 変更 | `(argv: list[str]) -> int`（変えない） | `argv[0] == "key"` なら `key_main(argv[1:])` を返し、ほかは今のとおり |
| `key_main` | 同上 | 新設 | `(argv: list[str]) -> int` | `set`・`remove`・`status` を受け、`NDF_AI_CHILD` のあるプロセスでは `set`・`remove` を断る。接続先は `REDMINE_URL` だけから、キーは標準入力だけから受ける |
| `_read_key_input` | 同上 | 新設 | `(stdin: TextIO) -> str` | 端末なら `getpass.getpass` で表示せずに問い、ほかは 1 行を読む。前後の改行を除く |

- `key_main`
  - 事前条件: 無し（リポジトリの外でも打てる）
  - 副作用: `set_key`・`remove_key` を通してキーのファイルを書く
- 引数のパーサーは `--url` も `--key` も持たない。受け付けない引数は argparse の誤り（終了コード 2）になる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `key_main` | AI からの `set`・`remove` | `NDF_AI_CHILD` がある | 関数の先頭 | 止める | 「キーの登録と削除は利用者が打つ」。`stopped` | ファイルを変えない |
| `key_main` | 接続先が無いか形に合わない | `REDMINE_URL` が無い、`endpoint_problem` が条件の名前を返す | 関数の中 | 止める | 入力元と条件の名前。値は出さない。`stopped` | ファイルを変えない |
| `_read_key_input` | 空のキー・空白か制御文字を含む | 入力の誤り | 関数の中 | 止める | 「キーが空か、空白・制御文字を含む」。`stopped` | ファイルを変えない |
| `key_main` | `KeyFileError` | `set_key`・`remove_key` の失敗 | 呼んだ所 | 止める | `Refusal` の文。`stopped` | 直して打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `key_main` | リポジトリの外の作業ディレクトリで、`NDF_FACTORY_RUN` があっても `set` が通る | `status` は `NDF_AI_CHILD` があっても通る。`remove` で項目が無ければ「無い」 | `NDF_AI_CHILD` で `set`・`remove` を断る。`--url` で argparse の誤り。出力にキーの値が無い |
| `main` | `key` 以外は今のとおり `open_context()` を通る | — | `key` で `open_context()` を呼ばない（差し替えて確かめる） |

## AI の起動

満たす決定: 決定 4、受け入れ条件 11

分け方の理由: 決定 4 のとおり、ランタイムごとの届け方を表 `runtimes` の列に置き、起動の引数を組む所はその列を読むだけにする（分岐をデータにする）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `marker_args` | `plugins/ndf/src/ndf/adapters/agents.py` | 新設 | `(runtime: str) -> tuple[str, ...]` | 表 `runtimes` の列 `child_marker_args` を返す。列の無い行は `ValueError` で止める |

`marker_args` の値は、`ai_child_env()` を子の環境に足して Codex を起動する所の起動の引数に足す。今のコードで当たるのは次の 2 か所である。

- `agents.py` の `_start`（相手役と修正担当）
- 委譲の `domains/settings/delegate_run_cli.py`（`NDF_AI_CHILD=1` を足して CLI へ置き換える）

後者は設計書の「設計の結果」の触るファイルに無いので、実装の前に設計書へ足す必要がある。Claude Code を起動する `claude.py` は、列の値が空なので変えない。Claude Code の行は空の配列、Codex の行は `["-c", "shell_environment_policy.set.NDF_AI_CHILD=\"1\""]` にする。agy と kiro は、シェルのコマンドの環境を絞る設定があるかを確かめていない。そのため、本体の環境に入れるだけの空の配列にする。設計書の「未確認のまま残ること」の Codex の行と同じく、実装のときに確かめる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `marker_args` | 列が無い | ランタイムを足したときの入れ忘れ | 関数の中と、表の規約の検査 | 止める（起動しない） | 「<ランタイム> にマーカーの届け方が無い」。`stopped` | 表を直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `marker_args` | Codex の起動の引数に `shell_environment_policy.set.NDF_AI_CHILD` がある | Claude Code は空 | 列の無い行で止まる。表のどの行も列を持つ |

## 計画の接続先の記録

満たす決定: 決定 5・8、受け入れ条件 3・5

分け方の理由: 記録の読み書き（`read_plan_endpoint`・`write_plan_endpoint`・`drop_plan_endpoint`）とロック（`plan_lock`）を分ける。呼び出し元（`ndf lanes start`・計画の終わり・片付け）が、ロックの区間の中で計画の状態の変更と記録の変更をまとめて行うためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `plan_store_key` | `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | `(checkout_id: str, plan_id: str) -> str` | 2 つを `\0` でつないだ文字列の SHA-256 の 16 進を返す |
| `plan_lock` | 同上 | 新設 | `(store_key: str) -> ContextManager[None]` | `plans/<保存キー>.lock` に `fcntl.flock(LOCK_EX)` を取り、区間を出るときに放す |
| `read_plan_endpoint` | 同上 | 新設 | `(store_key: str) -> Optional[PlanEndpoint]` | 記録を確かめて読み、接続先と状態（仮・確定）を返す。無ければ `None` |
| `write_plan_endpoint` | 同上 | 新設 | `(store_key: str, endpoint: str, settled: bool) -> None` | 一時ファイル経由で記録を書く |
| `drop_plan_endpoint` | 同上 | 新設 | `(store_key: str) -> None` | 記録とロックのファイルを消す |

- `write_plan_endpoint`・`drop_plan_endpoint`
  - 事前条件: 呼び出し元が `plan_lock` の区間の中にいる
  - 副作用: `.local/state/ndf/redmine/plans` を `0700` で作りうる

`\0` でつなぐのは、詳細設計で決めた。区切りの `\0` は、チェックアウト ID（32 桁の 16 進）にも計画 ID にも現れない字であるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read_plan_endpoint` | `KeyFileError` | 階層かファイルが確かめに外れる、JSON が壊れている、接続先が `endpoint_problem` に外れる | `open_private`・`_check_file`・読み取り | 呼び出し元へ返す | 外れたパスと条件と直すコマンド | 直して打ち直せる |
| `write_plan_endpoint` | `KeyFileError`・`OSError` | 確かめに外れる、一時ファイルの ACL、`os.replace` の失敗 | 同上 | 呼び出し元へ返す | 同上 | 一時ファイルを消す |
| `plan_lock` | `KeyFileError` | ロックのファイルが確かめに外れる | `_check_file` | 呼び出し元へ返す | 同上 | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PlanEndpoint` | 型（`NamedTuple`） | `plugins/ndf/src/ndf/adapters/redmine_key.py` | `endpoint: str`、`settled: bool` |
| 記録の本文 | JSON | `.local/state/ndf/redmine/plans/<保存キー>.json` | `{"endpoint": "<そろえた形>", "settled": true}` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じ計画への 2 つの `ndf lanes start` | 計画の接続先の記録と計画の状態 | `plan_lock` の区間の中で、記録の確定と計画の状態の変更を行う | 強制終了で「仮」が残ると、次の `start` が無いものとして決め直す |
| 片付けと再開 | 記録 | 片付けも `plan_lock` を取る | どちらかが先に終わる。片付けが先なら再開は決め直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `plan_lock` | `progress/plan/keep.py` の `hold_lock`、`identity.lock_held` | `grep -rn "def hold_lock\|flock" plugins/ndf/src/ndf/progress/plan` | 使えない。ロックのファイルをリポジトリの中の記録のディレクトリに置き、本人だけの確かめを持たない |
| `plan_store_key` | `values.text_digest` | `grep -rn "def text_digest" plugins/ndf/src/ndf` | 使う |
| `read_plan_endpoint`・`write_plan_endpoint`・`drop_plan_endpoint` | `progress/plan/keep.py` の `save_start`・`read_start` | `grep -rn "def save_start\|def read_start" plugins/ndf/src/ndf` | 使えない。リポジトリの中の `start.json` を書く（決定 5 の採らなかった案） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `plan_store_key` | 同じ組で同じ値 | 同じ計画 ID と違うチェックアウト ID で違う値 | — |
| `read_plan_endpoint`・`write_plan_endpoint` | 書いた値を読む。ファイルが `0600` | 「仮」と「確定」を読み分ける | グループに読める・持ち主が違う・ACL・階層がリンクの各場合に値を使わない |
| `plan_lock` | 2 つ目の取得が 1 つ目を放すまで待つ | — | ロックのファイルが確かめに外れると止まる |

## 計画の開始と再開と耐久ワークフローの起動

満たす決定: 決定 5・8、受け入れ条件 2・3・12

分け方の理由: 開始の前処理（`_fix_plan_endpoint`）を `_dispatch` から呼ぶ。接続先は、計画の状態を変えるトランザクション（`COMMANDS[a.action]`）の前に決め、トランザクションの後に確定させる。この 2 つを 1 つのロックの区間に入れるためである。`_cmd_run` は入口で記録を読むだけにし、`run.advance` には触れない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_fix_plan_endpoint` | `plugins/ndf/src/ndf/progress/plan/cli.py` | 新設 | `(a: argparse.Namespace, where: run.Where) -> ContextManager[None]` | Redmine のリポジトリなら、`plan_lock` を取り、設計書の決定 5 の表のとおり接続先を決めて「仮」で書き、区間の正常な終わりで「確定」にし、例外で終われば自分が作った記録を消す。ほかの管理先では何もしない |
| `_dispatch` | 同上 | 変更 | シグネチャは変えない | `start` のとき、トランザクションを `_fix_plan_endpoint` の区間の中で行う |
| `_cmd_run` | 同上 | 変更 | シグネチャは変えない | Redmine の計画なら、最初に記録を読み、「確定」の接続先で `os.environ["REDMINE_URL"]` を置き換え、記録が無いか「仮」なら `REDMINE_URL` を消す |
| 計画の終わりの処理 | `progress/plan/run.py` の完了・中止を確定する所（設計書の「設計の結果」に無い。実装の前に設計書へ足す） | 変更 | シグネチャは変えない | 完了か中止を確定した後、`plan_lock` の下で `drop_plan_endpoint` を呼ぶ |

- `_fix_plan_endpoint`
  - 事前条件: `start` の引数の確かめ（`_check_start`）を通っている
  - 事後条件: 区間を正常に出たとき、記録は「確定」で、計画の状態の変更も確定している
  - 副作用: 記録とロックのファイルを書く

計画の保存キーは、`places.read_checkout_id(where.cwd)` と `plan_id(where.repo, 計画の名前)` から作る。計画の名前は、`--resume` なら引数、計画のファイルなら `read_inputs` で読んだ `name` である。`_check_start` の後に読み、`a` に置いて `_cmd_create` と共有する。

計画の記録を片付けるコマンドは、設計書の「設計の結果」で「計画の片付け」とだけ書かれている。今のコードでは場所を確かめられなかった（`grep -rn "record_dir(" plugins/ndf/src/ndf` で、`.ndf/parallel/<計画>/` を消す処理は見つからない）。そのため、片付けで `drop_plan_endpoint` を呼ぶ場所は実装のときに決める。無ければ、計画の終わりの処理だけで消える。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fix_plan_endpoint` | 記録が無く、`REDMINE_URL` が無い・形に合わない・設定の `url` と違う | 利用者の環境 | 関数の中 | 止める（`model.Refused`） | 入力元と条件の名前、表示用の形。`stopped` | 記録も計画の状態も変えない。直して打ち直せる |
| `_fix_plan_endpoint` | 記録があり、`REDMINE_URL` が記録と違う | 別の接続先のシェル | 関数の中 | 止める | 両方の表示用の形と「別の計画として始める」案内 | 同上 |
| `_fix_plan_endpoint` | `KeyFileError` | 保存先の階層が確かめに外れる | `open_private` | 止める | パスと `chmod g-w` の案内 | 計画の状態を変える前に止まる |
| `_fix_plan_endpoint` | 区間の中のトランザクションが例外 | 計画の状態の変更の失敗 | 区間の `except` | 自分が作った記録を消し、例外をそのまま返す | 元の例外の文 | 前からの記録は残す |
| `_cmd_run` | 記録が無いか「仮」 | この変更より前に始めた計画、強制終了 | 関数の先頭 | `REDMINE_URL` を消して続ける | Redmine を読み書きする所で「この計画は接続先を記録していない。`REDMINE_URL` を設定して `ndf lanes start --resume <計画>` を打つ」 | `--resume` の後に続けられる |
| `_cmd_run` | `KeyFileError` | 記録が確かめに外れる | 関数の先頭 | `REDMINE_URL` を消して続ける | 同上に、外れたパスと条件を添える | 直して続けられる |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_fix_plan_endpoint` | 管理先が Redmine でない | 何もしない。`REDMINE_URL` を記録しない |
| `_fix_plan_endpoint` | 記録が無いか「仮」・`REDMINE_URL` が確かめを通る | シェルの値を「仮」で書き、区間の終わりで「確定」 |
| `_fix_plan_endpoint` | 記録が「確定」・`REDMINE_URL` 無し | 記録の値で進む |
| `_fix_plan_endpoint` | 記録が「確定」・`REDMINE_URL` が同じ形 | 記録の値で進む |
| `_fix_plan_endpoint` | 記録が「確定」・`REDMINE_URL` が違う形 | 止まる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `ndf lanes start` と見守りプロセスが起動した `_cmd_run` | 記録 | `_cmd_run` はロックを取らずに読み、「仮」を使わない | `_cmd_run` は「確定」の後にしか起動されない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_fix_plan_endpoint` | 新しい計画で記録が「確定」になる | 「仮」だけが残った状態から決め直す。同じ計画のファイルを渡した `start` も、記録があれば再開として扱う | 並べた 2 つの `start` の後の側が違う接続先で止まる。状態の変更の失敗で、作った記録が残らない。GitHub Issues のリポジトリで記録しない |
| `_cmd_run` | 別の `REDMINE_URL` のシェルから打っても記録の値を使う | — | 記録が無いと `REDMINE_URL` が消える |

## レーンの起動の値

満たす決定: 決定 5・8、受け入れ条件 2・3・6・12

分け方の理由: 次の 4 つを分ける。

| 処理 | 置く所 |
| --- | --- |
| 起動の値のファイルの読み書き | `redmine_key.py` |
| 要求元の接続先の決定 | `relay/cli.py` の `_launch_endpoint` |
| ハブの照合 | `hub.py` の `_launch_matches` |
| 取り出し | `relay/cli.py` の `_adopt_launch_values` |

決定 5 のとおり、値を書く側・照合する側・使う側が別のプロセスであり、それぞれの側の関数が自分の確かめだけを持つためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `write_launch_values` | `plugins/ndf/src/ndf/adapters/redmine_key.py` | 新設 | `(values: LaunchValues) -> LaunchHandle` | 時刻と乱数から識別子を作り、`launch/<識別子>.json` を `0600` で書き、そのファイルに `LOCK_SH` を取った記述子を持つ `LaunchHandle` を返す |
| `peek_launch_values` | 同上 | 新設 | `(ident: str) -> LaunchValues` | 確かめて読む。消さない（ハブの照合が使う） |
| `take_launch_values` | 同上 | 新設 | `(ident: str) -> LaunchValues` | 同じディレクトリの別の名前へ `os.rename` で移してから読み、読んだ後に消す |
| `drop_launch_values` | 同上 | 新設 | `(ident: str) -> None` | ファイルを消す。無ければ何もしない |
| `sweep_launch_values` | 同上 | 新設 | `(referenced: Callable[[str], bool]) -> int` | `launch/` のファイルのうち、`LOCK_EX` を待たずに取れて（要求元が終わっている）、`referenced(識別子)` が偽のものを消し、消した数を返す |
| `_launch_endpoint` | `plugins/ndf/src/ndf/domains/relay/cli.py` | 新設 | `(action: str, name: str, cwd: Path, plan: Optional[str], entry: Optional[Mapping[str, Any]]) -> Optional[LaunchValues]` | 起動先が Redmine のリポジトリなら、設計書の決定 5 の表のとおり接続先を決め、確かめた `LaunchValues` を返す。Redmine でなければ `None` |
| `_hub` | 同上 | 変更 | シグネチャは変えない | `_launch_endpoint` が値を返せば `write_launch_values` で書き、新しい種別の要求に識別子だけを載せる。`submit` が答えずに終わり、要求のファイルを消せたら `drop_launch_values` を呼ぶ |
| `_adopt_launch_values` | 同上 | 新設 | `(ident: Optional[str], name: str, cwd: Path) -> Optional[str]` | `ident` があれば取り出して対象を照合し、`os.environ["REDMINE_URL"]` を置き換える。`ident` が無く `NDF_RELAY_SPAWNED` があれば `REDMINE_URL` を消す。失敗なら理由を返す |
| `_run` | 同上 | 変更 | シグネチャは変えない | ラッパーの状態を書く前に `_adopt_launch_values` を呼び、理由が返れば起動の失敗として終わる |
| `_launch_matches` | `plugins/ndf/src/ndf/domains/relay/hub.py` | 新設 | `(req: Mapping[str, Any], entries: Mapping[str, Mapping[str, Any]]) -> Optional[str]` | 新しい種別の要求なら、`peek_launch_values` で読んだ対象を要求の対象と登録簿の項目に照らし、食い違えば理由を返す |
| `handle` | 同上 | 変更 | シグネチャは変えない | 新しい 3 つの種別を受け、`spawn`・`restart` へ渡す |
| `spawn`・`restart` | 同上 | 変更 | シグネチャは変えない | 対象を止める前に `_launch_matches` を呼び、断れば `drop_launch_values` を呼ぶ。登録簿の項目に世代（`launch_gen`）を書く |
| `_launch` | 同上 | 変更 | シグネチャは変えない | 識別子があれば `ndf relay run` の引数に `--launch-values <識別子>` を足す。tmux の起動か `_confirm` が失敗すれば `drop_launch_values` を呼ぶ |
| `spawn_env` | 同上 | 変更 | シグネチャは変えない | 返す環境から `REDMINE_URL` を外す |
| `drain` | 同上 | 変更 | シグネチャは変えない | 要求を処理し終えた後、ハブの排他の下で `sweep_launch_values` を呼ぶ |

- `write_launch_values`
  - 事後条件: 返した `LaunchHandle` を閉じるまで、`sweep_launch_values` はそのファイルを消さない
  - 副作用: `.local/state/ndf/redmine/launch` を `0700` で作りうる
- `take_launch_values`
  - 事後条件: 同じ識別子で 2 つのプロセスが取り出しても、1 つだけが値を得る
- `_launch_endpoint` の計画の保存キーは、`places.read_checkout_id(cwd)` と `progress.plan.plan_id(command.repo_id(cwd), plan)` から作る

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_launch_endpoint` | 接続先が決まらない | 計画の記録が無いか「仮」、要求元の `REDMINE_URL` が無い・形に合わない・設定の `url` と違う | 関数の中 | 止める（要求を書かない） | 入力元と条件の名前、表示用の形。`stopped` | 何も書かない。直して打ち直せる |
| `_hub` | 起動の値のファイルを書けない | `KeyFileError`・`OSError` | `write_launch_values` | 止める | パスと条件。`stopped` | 書きかけの一時ファイルを消す |
| `_launch_matches` | 対象が食い違う | ハブの要求の保存先の書き換え、置き換えと起動し直しの重なり | 関数の中 | 断る（対象を止めない） | 「起動の値のファイルの対象が要求と違う」。`invalid` | ハブが `drop_launch_values` |
| `_launch_matches` | ファイルが無い・確かめに外れる | 取り残しの片付けの誤り、権限 | `peek_launch_values` | 断る | 理由とパス。`precondition` | ハブが `drop_launch_values` |
| `_launch` | tmux の起動か `_confirm` の失敗 | 既存の起動の失敗 | 今の判定 | 今のまま断る | 今の文 | ハブが `drop_launch_values` |
| `_adopt_launch_values` | 取り出せない | 先に取り出された、無い、読めない、確かめに外れる、対象が自分と違う | 関数の中 | 起動の失敗として終わる | 値を出さずに理由。`stopped` | ファイルは `take_launch_values` の中で消える。ハブは成功を返さない |
| `sweep_launch_values` | 1 件を消せない | `OSError` | 関数の中 | 次のファイルへ進む | 無し | 次の `drain` で消す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `LaunchValues` | 型（`NamedTuple`） | `plugins/ndf/src/ndf/adapters/redmine_key.py` | `endpoint`・`kind`・`name`・`cwd`・`plan: Optional[str]`・`gen: Optional[str]`（起動し直しの登録の世代） |
| `LaunchHandle` | 型 | 同上 | `ident: str` と、`LOCK_SH` を持つ記述子。`close()` で放す |
| `SPAWN_LAUNCH`・`REPLACE_LAUNCH`・`RESTART_LAUNCH` | 定数 | `plugins/ndf/src/ndf/domains/relay/hub.py` | `"spawn-launch"`・`"replace-launch"`・`"restart-launch"`。`RESENT_KINDS` に加える |
| 要求の項目 `launch_values` | 要求の JSON の項目 | ハブの要求 | 起動の値のファイルの識別子 |
| 登録簿の項目 `launch_gen` | 登録簿の項目 | `registry` の項目 | 登録を書くたびに `uuid4().hex` |

取り残しの判定は、設計書の「書かれた要求の識別子の要求のファイルが無いもの」を、詳細設計で次の 2 つの条件に置き換える。どちらも満たすファイルだけを消す。

- 要求の保存先（`requests-v2/*.json`）のどの要求も、項目 `launch_values` にその識別子を持たない。要求 ID ではなく起動の値のファイルの識別子で照らすのは、旧版のハブが断ったときに要求元が新しい要求 ID で書き直す（`submit`）ため、ファイルに書いた要求 ID が古くなるためである
- 要求元がファイルに持つ `LOCK_SH` を、`LOCK_EX | LOCK_NB` で取れる。要求元がファイルを書いてから要求を書くまでの間に `drain` が走っても消さないためである。要求元が強制終了すれば、OS がロックを放すので取り残しとして消える

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 要求元の書き込みと `drain` の片付け | `launch/<識別子>.json` | 要求元の `LOCK_SH` と、片付けの `LOCK_EX \| LOCK_NB` | 要求元が終われば次の `drain` で片付く |
| 同じ識別子を取り出す 2 つの `ndf relay run` | 同上 | `os.rename` の成否で 1 つに決める | 負けた側は起動の失敗で終わる |
| 置き換えと起動し直しの重なり | 登録簿の項目 | ハブの排他（今のまま）と `launch_gen` の照合 | 世代が違えば断る |
| 要求元の時間切れとハブの処理 | 要求のファイル | 要求元は `unlink` が成功したとき（ハブがまだ消していない）だけ起動の値のファイルを消す | ハブが処理の途中なら、起動の値のファイルが無いので照合か取り出しで断る。レーンは起動しないので安全側に倒れる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_launch_endpoint`・`_launch_matches`・`_adopt_launch_values` | 表示用の形・識別子・断った理由 | 結果 JSON・`hub-log.jsonl` | 接続に使う URL（ベースパス） |
| `_launch` | `--launch-values <識別子>` | tmux の起動の引数 | 接続先そのもの |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_launch_values`・`peek_launch_values`・`take_launch_values`・`drop_launch_values` | `domains/relay/signals.py` の `replace_json`、ハブの要求のファイル | `grep -rn "def replace_json\|REQUESTS_DIR" plugins/ndf/src/ndf/domains/relay` | 使えない。ハブの状態ディレクトリに置き、本人だけの確かめを持たない（決定 5） |
| `sweep_launch_values` | 無し | `grep -rn "def .*sweep\|def .*prune" plugins/ndf/src/ndf/domains/relay` | 該当なし |
| `_launch_endpoint` | `tracker.redmine_main`・`tracker.redmine_config` | `grep -rn "def redmine_main\|def redmine_config" plugins/ndf/src/ndf` | 使う（起動先の判定と設定の `url`） |
| `_adopt_launch_values` | `again.NAME` を読んで消す `_run` の処理 | `grep -rn "again.NAME" plugins/ndf/src/ndf` | 形を倣う（読んだら消す） |
| `_launch_matches` | `hub._seated_ok`（登録簿と要求の照合） | `grep -rn "def _seated_ok" plugins/ndf/src/ndf` | 使えない。席の照合で、対象の名前・`cwd`・計画を見ない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_launch_endpoint` | 計画のレーンは記録の値、`spawn --cwd` は要求元の値、`restart` は登録簿の計画の記録の値 | Redmine でない作業場所から `--cwd <Redmine>` で起動先を Redmine と判定 | 要求元の値が無い・形に合わない・`url` と違うときに要求を書かない |
| `_adopt_launch_values` | 別の `REDMINE_URL` を持つ tmux のサーバーでも、ファイルの値で置き換わる | `--launch-values` の無いハブの起動で `REDMINE_URL` が消える | 無い・2 回目の取り出し・対象違いで起動の失敗 |
| `_launch_matches` | 対象が一致すれば通る | 世代だけが違えば断る | ファイルが無ければ断る |
| `sweep_launch_values` | 要求の無いファイルを消す | 要求元が `LOCK_SH` を持つ間は消さない。書き直しで要求 ID が変わっても消さない | 1 件の `OSError` で止まらない |
| `spawn_env` | 返す環境に `REDMINE_URL` が無い | — | — |
| `handle` | 新しい種別を受ける | — | 旧版のハブを差し替えて断らせると、要求元が書き直す |

## チケットの参照

満たす決定: 決定 8、受け入れ条件 8

分け方の理由: 決定 8 のとおり、エラーに入力値を入れない。シグネチャは変えない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `parse_ref` | `plugins/ndf/src/ndf/core/tracker.py` | 変更 | `(text: str, cfg: RedmineConfig) -> int`（変えない） | 読めない参照の `RefError` に、受け付ける形と満たさなかった点（番号が無い・接続先が違う）だけを入れる。接続先の比較は `values.endpoint_key` で行う |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `parse_ref` | `RefError` | 番号が無い、接続先が違う、URL として読めない | 関数の中 | 止める | 「チケットを指す参照として読めない（接続先が違う）。`redmine#<番号>`・`<接続先>/issues/<番号>`・`#<番号>`・`<番号>` で書く」。入力値は出さない | 直して打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parse_ref` | 4 つの形を読む | IPv6 のホストの URL を読む | ベースパスに架空のトークンを持つ読めない URL で、エラーにトークンが無い |

## 接続の失敗の理由

満たす決定: 決定 8、受け入れ条件 8

分け方の理由: `Client._call` の変更は「Redmine の REST API の部品」の小見出しに書いた。接続の失敗の理由は表示用の形だけを入れ、テストの観点も同じ小見出しにある。

## 停止理由を出す所

満たす決定: 決定 4、受け入れ条件 9・11

分け方の理由: 4 か所とも、今の `keyed_start_hint()` を埋め込んだ文を `no_key_reason()` に置き換えるだけで、シグネチャを変えない。`ticket()` だけは分岐を変える。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ticket` | `plugins/ndf/src/ndf/domains/tickets/read.py` | 変更 | `(ctx: TicketsContext, number: int) -> Ticket`（変えない） | キーを持たないとき、`NDF_AI_CHILD` があればコピーを読み、無ければ `RedmineError(Kind.no_key, no_key_reason())` で止まる |
| `read_copy` | 同上 | 変更 | シグネチャは変えない | コピーが無いときの文から「`command claude`」の案内を消し、「呼び出し元に読ませる」とだけ書く |
| `client_of` | 同上 | 変更 | シグネチャは変えない | 食い違いの理由に `endpoint_shown` の形だけを入れる。`Client(endpoint, held_key(), transport)` でキーを渡す |
| 停止の文 | `plugins/ndf/src/ndf/domains/records/close_release.py`・`plugins/ndf/src/ndf/domains/records/issues_entry.py`・`plugins/ndf/src/ndf/domains/release/acceptance_record.py` | 変更 | シグネチャは変えない | 「環境変数を入れた会話で打つ」の文を `no_key_reason()` に置き換える |
| `progress/tickets_stage.py` の停止の文 | — | 変えない | — | 既に `no_key_reason()` を使うので、文が新しくなるだけ |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `ticket` | キーが無い（マーカー無し） | キーのファイルの原因 | `held_key` | 止める。コピーがあっても返さない | 原因と `ndf tickets key set` の案内。`stopped` | `set` の後に打ち直せる |
| `ticket` | コピーが無い（マーカーあり） | 呼び出し元がコピーを置いていない | `read_copy` | 止める（`CopyUnavailable`） | 「チケット <番号> のコピーが無い。呼び出し元に読ませる」 | 呼び出し元が読んだ後に続けられる |
| `client_of` | `endpoint_mismatch` | `REDMINE_URL` と設定の `url` が違う | 関数の中 | 止める | 両方の表示用の形。`stopped` | 直して打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `ticket` | キーのファイルのキーで読み、コピーを置き換える | マーカーありでコピーを読む | マーカー無しでキーが無ければ、コピーがあっても止まる |
| `client_of` | 確かめを通れば `Client` にキーを渡す | — | 食い違いの理由に URL のベースパスが無い |
| 停止の文（3 か所） | — | — | 文に「`command claude`」が無く `ndf tickets key set` がある |

## 課題管理ツールごとの事情

満たす決定: 決定 7、受け入れ条件 14

分け方の理由: 文書の変更で、関数を持たない。`plugins/ndf/skills/development-workflow/references/issue-trackers.md` のセクション 1「課題管理ツールの決め方と接続」に、次の 3 つを書く。

- キーの置き方: `REDMINE_URL=<接続先> ndf tickets key set` に標準入力で渡す。確かめは `ndf tickets key status`、消すのは `remove`
- 工程を進められる会話と実行: キーのファイルを置けば、ラッパーの会話・レーン・耐久ワークフロー・人のいない実行で進められる。NDF が起動した AI は接続しない
- Factory との取り決め: 設計書の決定 7 の 3 つの箇条

環境変数の表（`plugins/ndf/contracts/domains/env.json`）は、`REDMINE_URL` の行に `tmux_arg: false` を足し、説明に「tmux の引数と tmux の環境に載せず、レーンへは起動の値のファイルで渡す」を足す。`REDMINE_API_KEY` の行の説明の「無ければチケットを書かず、コピーを読むだけ」を「無ければキーのファイルを読む」に改める。表を変えたら `plugins/ndf/docs/contracts/env.md` を作り直す。表 `runtimes`（`plugins/ndf/contracts/domains/runtimes.json`）は、列 `child_marker_args` を足し、4 行に値を入れる（「AI の起動」の小見出し）。
