# #5119 の詳細設計: まとめたリリースで、main に入っていないスプリントの PR も 1 回の承認で出す

設計書 [issue-5119-design.md](./issue-5119-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、設計書に畳まずに別ファイルにした。読み手は実装する人とコードレビュー担当で、構成要素ごとに引いて読む。

決定・不変条件（I1〜I7）・受け入れ条件の番号は、設計書と要求仕様書（[issue-5119-requirements.md](./issue-5119-requirements.md)）の番号を指す。

この文書で使う語は次のとおりである。

| 語 | 意味 |
| --- | --- |
| レーン | 並列開発計画の中で、1 つの課題のスプリントを最後まで進める作業の列。レーンごとにスプリントの PR を 1 本持つ |
| オーガナイザー | 並列開発で利用者とのやり取りを受け持つ AI |
| 耐久ワークフロー | 並列開発計画の記録を見守り、次に打つ処理を自動で進める仕組み（`progress/plan/` の `run_decide.py`・`release_assemble.py` など）。止まっても記録から続きを打つ |
| 観測 | 耐久ワークフローが計画の記録と GitHub を読み、次に打つ処理を決める 1 回 |
| 世代 | 耐久ワークフローが 1 回の組み立てでまとめたリクエストの組。開始の記録（`release_assembly_started`）を 1 件書くごとに 1 つ増える |
| 進み | `phase` が返す、まとめたリリースの段階（`none`・`assembling`・`ready`・`answered`・`settling`） |
| `release_stuck`・`release_waiting` | 耐久ワークフローが計画の記録に開く知らせ。`release_stuck` は人の判断を求める止まりで、人が閉じると耐久ワークフローが続きを打つ |

各節の「単体テストの観点」の表で「〜すると落ちる」は、実装がそう振る舞えばテストが失敗する（テストがその誤りを捕まえる）ことを表す。

## 地図

パッケージ・モジュール構成（触るファイルだけ。新設のファイルは上限の設定の 1 つだけ）:

```text
.github/workflows/
├── release-cd.yml                     # このリポジトリの CD の workflow
└── ndf-release-reusable.yml           # 利用先が呼ぶ再利用可能なワークフロー
plugins/ndf/
├── contracts/schemas/result.schema.json
├── contracts/limits/github.pull-heads-per-query.json   # 新設。PR の HEAD をまとめて読む照会 1 回の PR 数の上限
├── skills/
│   ├── release/assets/workflows/ndf-release.yml
│   ├── release/references/release-workflow.md
│   └── development-workflow/references/parallel.md
└── src/ndf/
    ├── domains/release/
    │   ├── cli.py                     # release-steps assemble・merge
    │   ├── land.py                    # リリースの PR のマージとリリース記録
    │   ├── route_decide.py            # まとめたリリースの対象の設定とまとめの PR の判定
    │   ├── tagging.py                 # 公開と、2 つのコミットの間の版数の変化
    │   ├── version_store.py           # 版数の保存先。コミットかツリーの時点の単位
    │   ├── assemble.py                # 組み立て
    │   ├── units.py                   # ブランチや PR を入れるマージ
    │   ├── names_decide.py            # ブランチ名の書式
    │   ├── included_decide.py         # 件名から含む PR を読む
    │   └── gather.py                  # 範囲の含む PR を数える
    ├── domains/crossreview/changes.py # マージしたツリーを作る関数を adapters/git.py へ移す
    ├── adapters/git.py                # 2 つのコミットをメモリの上でマージしたツリー
    ├── ci_queue.py                    # merge queue の検査
    └── progress/
        ├── gate/release.py            # レーンのリリースのリクエスト
        └── plan/
            ├── run_acts.py            # 耐久ワークフローが次に打つ処理の種類
            ├── run_decide.py          # 写しから手を選ぶ
            ├── release_assemble.py    # 組み立てと承認の後の判断と記録
            └── release_ports.py       # 組み立ての外部呼び出し
```

依存の向きは次のとおりで、循環は無い。要素の間の関係は設計書の「構成要素」の図にある。

- `progress/plan/release_assemble.py` は、`release_ports.py` が作るポート（`Ports`）だけを通して外を呼ぶ
- `release_ports.py` は、`domains/release`（`names_decide`・`assemble` の公開関数）と GitHub の窓口を呼ぶ
- `domains/release` の中は `cli.py` → `assemble.py` → `units.py`・`gather.py` → `names_decide.py`・`included_decide.py` の一方向である。`domains/release` から `progress` へは向かない
- `gate/release.py` は計画の記録（`progress.plan`）を読み書きするだけで、`release_assemble.py` を呼ばない

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `.github/workflows/release-cd.yml` | 変更 | このリポジトリの CD。入力 `prs`・`dispatch` を受け、実行の名前を PR と起動に結び付ける | `ndf release-steps` | workflow | `workflow_dispatch.inputs`（`prs`・`dispatch` を足す）・`run-name`（変更）・job `assemble`（変更） |
| `.github/workflows/ndf-release-reusable.yml` | 変更 | 利用先の CD が呼ぶ本体。`prs` を `release-steps assemble --prs` へ渡す | `ndf release-steps` | workflow | `workflow_call.inputs`（`prs` を足す）・job `assemble`（変更） |
| `plugins/ndf/skills/release/assets/workflows/ndf-release.yml` | 変更 | 利用先へ写すテンプレート。入力 `prs` を再利用可能なワークフローへ渡す | `ndf-release-reusable.yml` | workflow | `workflow_dispatch.inputs`（`prs` を足す）・`with`（変更） |
| `plugins/ndf/contracts/limits/github.pull-heads-per-query.json` | 新設 | `Ports.pull_heads` が 1 回の照会に並べる PR の数の上限（`count`。既定 50） | — | 上限の設定 | — |
| `plugins/ndf/contracts/schemas/result.schema.json` | 変更 | `release-steps assemble` の結果の `outputs` に `bumped`・`bundled`・`moved` を足す | — | JSON スキーマ | `outputs.properties` |
| `plugins/ndf/src/ndf/domains/release/cli.py` | 変更 | `--prs` を受けて組み立てへ渡し、結果の出力とマージの記録の要否を決める | `assemble.py`・`names_decide.py` | モジュール | `_pin_arg`（新設）・`_target_args`・`_target`・`cmd_assemble`・`assembled`・`cmd_merge`（変更） |
| `plugins/ndf/src/ndf/domains/release/land.py` | 変更 | 対象の設定（`merge-queue`）のまとめの PR を、ブランチ名の検査を通さずにキューへ入れ、`--approval` 付きの経路でもリリース記録を書かない | `route_decide.py`・`names_decide.py` | `Lander` | `land`・`_record_release`（変更） |
| `plugins/ndf/src/ndf/ci_queue.py` | 変更 | merge queue の検査で、まとめの PR のグループのコミットが版数を変えないことを確かめる | `tagging.py`・`route_decide.py` | モジュール | `queue_check`（変更） |
| `plugins/ndf/src/ndf/domains/release/route_decide.py` | 変更 | 設定がまとめたリリースの対象かと、PR をまとめの PR として扱うかを 1 か所で判定する | `names_decide.py` | モジュール | `bundle_unsupported`・`is_bundle_pull`（新設） |
| `plugins/ndf/src/ndf/domains/release/version_store.py` | 変更 | コミットかツリーの時点の単位を、作業場所を取り出さずに返す | `plugins.py` | `VersionStore` と 5 つのアダプター | `units_at`・`reads_files`（新設） |
| `plugins/ndf/src/ndf/adapters/git.py` | 変更 | 2 つのコミットをメモリの上でマージしたツリーを作る関数を、`crossreview` とマージの確かめで共有する | — | モジュール | `merged_tree`（`crossreview/changes.py` から移設） |
| `plugins/ndf/src/ndf/domains/crossreview/changes.py` | 変更 | マージしたツリーを `adapters/git.py` の `merged_tree` で作る | `adapters/git.py` | モジュール | `_merged_tree`（削除。呼び出しを `merged_tree` へ置き換える） |
| `plugins/ndf/src/ndf/domains/release/tagging.py` | 変更 | 2 つのコミットの間で版数が変わった単位を返す関数を、公開とまとめの PR の確かめで共有する | `version_store.py` | モジュール | `versions_changed`・`bundle_drift`（新設）・`_released_by_files`（変更） |
| `plugins/ndf/src/ndf/domains/release/assemble.py` | 変更 | まとめたスプリントの PR を本番ブランチの先頭へ入れてから計画し、版上げの PR かまとめの PR を作る | `units.py`・`gather.py`・`names_decide.py`・`included_decide.py` | モジュール | `PullPin`・`HeadsMoved`・`branch_unit_name`・`_pull_pins`・`_require_contains`（新設）・`Target`・`Built`・`_select_branch_unit`・`_bumps_of`・`_included`・`open_releases`・`assemble`・`_build`（変更） |
| `plugins/ndf/src/ndf/domains/release/units.py` | 変更 | 入れる単位ごとに件名を持てるようにする | `included_decide.py` | モジュール | `Pins`・`_merge_unit`・`build`（変更） |
| `plugins/ndf/src/ndf/domains/release/names_decide.py` | 変更 | まとめの PR のブランチ名を組み、読み分ける | — | モジュール | `bundle_branch`・`bundle_numbers`・`NameFormats.is_assembled_branch`（新設） |
| `plugins/ndf/src/ndf/domains/release/included_decide.py` | 変更 | GitHub のマージコミットの件名とまとめの PR の題を 1 か所に持つ | — | モジュール | `PULL_MERGE_SUBJECT`・`BUNDLE_TITLE`（定数を新設）・`is_assembled_merge`（新設） |
| `plugins/ndf/src/ndf/domains/release/gather.py` | 変更 | first-parent で版上げの PR とまとめの PR のマージに当たったら、中の PR を数える | `included_decide.py`・`names_decide.py` | モジュール | `included_commits`（変更） |
| `plugins/ndf/src/ndf/progress/plan/run_acts.py` | 変更 | 進みが `ready`（承認の質問を出している間）のときも、承認の後の処理（`Settle`）を出すようにする | — | モジュール | `SETTLE_PHASES`（定数を変更） |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | 変更 | `_release_act` の説明を、`ready` でも `Settle` を出す振る舞いに合わせる | `run_acts.py` | モジュール | `_release_act`（説明の文だけ） |
| `plugins/ndf/src/ndf/progress/plan/release_assemble.py` | 変更 | まとめる PR と HEAD を集めて組み立てを起動し、HEAD の照合・マージの打ち直し・リクエストごとの結果を決める | `release_ports.py`（`Ports` 経由）・`run_acts.py` | モジュール | `Bundle`・`bundle_of`・`merge_run_matches`・`dispatch_state`・`landing`・`verdict_of`・`_pulls_of`・`_return_requests`・`_append_generation`・`_restart`・`_reassemble`・`_withdraw`・`_recorded_results`（新設）・`Ports`・`phase`・`next_assembly`・`next_settle`・`_write_started`・`_dispatch`・`_start`・`_assembling_seen`・`advance_assembly`・`_merge_stuck`・`_dispatch_merge`・`_record`・`_settle_seen`・`advance_settle`（変更）・`_recorded_result`（削除。`_recorded_results` へ置き換える） |
| `plugins/ndf/src/ndf/progress/plan/release_ports.py` | 変更 | 起動の入力に `prs`・`dispatch` を載せ、PR・マージキュー・workflow の定義・コミットの祖先の関係を読む | `names_decide.py`・`assemble.py`・GitHub の窓口 | `_Real` | `pull_heads`・`in_queue`・`dequeued_after`・`reaches`・`workflow_inputs`・`bundle_version`・`now`・`new_dispatch`（新設）・`cd_runs`・`open_bump`・`pull`・`real_ports`（変更） |
| `plugins/ndf/src/ndf/progress/gate/release.py` | 変更 | リクエストに HEAD を保存し、`returned` を受けたら新しい HEAD で出し直す | `progress.plan`・`gate.asking` | モジュール | `_live_request`・`_reissue`（新設）・`_request_fields`・`_record_and_send`・`_organizer_reply`・`take_reply`（変更） |
| `plugins/ndf/skills/release/references/release-workflow.md` | 変更 | 写し済みのテンプレートに `prs` を足す移行の手順を書き足す | — | 文書 | — |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 変更 | 「まとめたリリース」に、スプリントの PR を入れて組むことと、まとめの PR を書き足す | — | 文書 | — |

テストは次のファイルに足す。

- `plugins/ndf/tests/domains/release/` の `test_release_assemble.py`・`test_release_materials.py`・`test_release_names.py`・`test_release_approval.py`・`test_release_files.py`
- `plugins/ndf/tests/adapters/` の `test_ci_cli_queue_check.py`
- `plugins/ndf/tests/progress/` の `test_plan_release_assemble.py`・`test_plan_release_settle.py`・`test_plan_release_ports.py`・`test_plan_run_release.py`

## CD の workflow の組み立て

満たす決定: 決定 1、受け入れ条件 1・9

テンプレート `ndf-release.yml` と `release-cd.yml` の `workflow_dispatch` に入力 `prs` を足し、`step` が `assemble` のときだけ組み立てへ渡す。関数は持たないので、入力の形だけを書く。

| 入力 | 型 | 既定 | 形 | 渡す先 |
| --- | --- | --- | --- | --- |
| `prs` | `string`（`required: false`） | 空の文字列 | `<番号>@<40 桁の SHA>` を半角の空白で並べる | テンプレートは再利用可能なワークフローの `with.prs`、`release-cd.yml` は job `assemble` の `release-steps assemble --prs` |

- 空の文字列なら `--prs` を付けない。`--prs` に空の値を渡すと argparse が `nargs` の誤りで止まるためである
- 値はシェルへ展開せず、環境変数（`PRS`）で渡してから `--prs $PRS` と分割させる。1 つの値の中に空白は入らない（番号と SHA の形をスキーマで縛る）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| job `assemble` | `--prs` の値の形が違う | 手で起動した人が形を誤った | `cli._pin_arg` | 止める | argparse の誤りの文。実行は失敗 | 何も作らない。正しい形で起動し直せる |
| `workflow_dispatch` | 起動を GitHub が断る（HTTP 422） | 入力 `prs` を持たない古い写し | GitHub | 止める（起動の前に耐久ワークフローが防ぐ。「組み立ての外部呼び出し」の `workflow_inputs`） | 実行は作られない | 写しを置き換えれば起動し直せる |

## 組み立て（release-steps assemble）

満たす決定: 決定 1・2・3・4、受け入れ条件 1・2・3・4・6、不変条件 I1・I2・I4・I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `PullPin` | `assemble.py` | 新設 | `class PullPin(NamedTuple): number: int; head: str` | 渡されたスプリントの PR の番号と、固定した HEAD の組 |
| `HeadsMoved` | `assemble.py` | 新設 | `class HeadsMoved(AssembleError): def __init__(self, moved: list[dict[str, Any]]) -> None` | 渡した HEAD と照会した HEAD の違う PR の並び（`{pr, expected, actual}`）を持つ失敗 |
| `Target` | `assemble.py` | 変更 | フィールド `prs: tuple[PullPin, ...] = ()` を足す | まとめるスプリントの PR を組み立ての指定に持たせる |
| `Built` | `assemble.py` | 変更 | `version: Optional[str]`・`bumped: bool`・`bundled: tuple[int, ...]` | 上げたかどうかと入れた PR を結果に持たせる。まとめの PR では `version` が None |
| `branch_unit_name` | `assemble.py` | 新設 | `def branch_unit_name(names: Sequence[str], unit_name: Optional[str]) -> str` | 代表の単位を選ぶ規則（`unit_name` があればその単位、無ければ並びの先頭）の唯一の保存先 |
| `_select_branch_unit` | `assemble.py` | 変更 | シグネチャは変えない | 選ぶ規則を `branch_unit_name` に任せ、計画から該当する行を返す |
| `_pull_pins` | `assemble.py` | 新設 | `def _pull_pins(hub: GitHub, repo_git: git_mod.Git, target: Target) -> units.Pins` | `target.prs` の PR を照会して I2・I5 を確かめ、PR の HEAD を取得して、件名付きの入れる単位に固定する |
| `_require_contains` | `assemble.py` | 新設 | `def _require_contains(repo_git: git_mod.Git, head: str, pins: units.Pins) -> None` | 組んだ HEAD が固定した HEAD をすべて祖先に持つことを確かめる（I1） |
| `_bumps_of` | `assemble.py` | 変更 | シグネチャは変えない | まとめたスプリントの PR があって上げる単位が無いとき、`NothingToRelease` を投げずに空の計画を返す。既にある PR がまとめの PR なら計画せずに空を返す |
| `_included` | `assemble.py` | 変更 | シグネチャは変えない | 変更点を単位ごとに組む条件（`composing`）に「計画が空でない」を足す。空の計画では `_select_branch_unit` を呼ばず、範囲の起点のすべてから含む PR を集める |
| `open_releases` | `assemble.py` | 変更 | シグネチャは変えない | 開いているリリースの PR に、まとめの PR のブランチも数える |
| `assemble` | `assemble.py` | 変更 | シグネチャは変えない | `trunk` で `target.prs` があれば、本番ブランチの先頭から作る作業場所でスプリントの PR を入れてから組む |
| `_build` | `assemble.py` | 変更 | シグネチャは変えない | 上げる単位があれば版上げのコミットとリリースブランチの書式の名前、無ければ版上げのコミットを作らずまとめの PR のブランチ名にする（I4） |
| `_pin_arg` | `cli.py` | 新設 | `def _pin_arg(value: str) -> assemble.PullPin` | `--prs` の 1 つの値（`<番号>@<40 桁の SHA>`）を読む argparse の型 |
| `_target_args` | `cli.py` | 変更 | シグネチャは変えない | `--prs`（`nargs="+"`・`type=_pin_arg`・既定は空）を足す |
| `_target` | `cli.py` | 変更 | シグネチャは変えない | `args.prs` を `Target.prs` へ渡す |
| `cmd_assemble` | `cli.py` | 変更 | シグネチャは変えない | `HeadsMoved` を `stopped`（`precondition`）にし、`outputs.moved` を載せる |
| `assembled` | `cli.py` | 変更 | シグネチャは変えない | `outputs` に `bumped`・`bundled` を足し、`product_version` は上げたときだけ載せる |

- `_pull_pins`
  - 事前条件: `target.prs` が空でなく、設定の範囲の種類が `trunk`
  - 事後条件: 返す `Pins.production` は取得した本番ブランチの先頭、`Pins.units` は渡した順の `(f"#{番号}", 固定した HEAD, 件名)`。件名は `included_decide.PULL_MERGE_SUBJECT`（所有者は `hub.repo` の所有者、ブランチは PR の `head_ref`）
  - 先にマージされた PR: 耐久ワークフローが照会してから CD が動くまでの間に、渡した PR がマージされることがある。PR がマージ済み（`Pull.merged` が真）で、マージのコミット（`Pull.merge_sha`）が取得した本番ブランチの先頭から辿れれば、その PR を並びから外し、残りで組み立てを続ける。HEAD の照合（I2）はしない。本番ブランチに入った変更は、範囲の PR として承認資料に載るからである。渡した PR がすべて外れれば、`target.prs` が空のときと同じく本番ブランチの先頭で組む
  - `_build` が使う「入れた PR」（`Built.bundled`）は、並びに残った PR の番号である
  - 副作用: PR ごとに GitHub の照会 1 回（`hub.pull`）。`git fetch <remote> refs/pull/<番号>/head` を、並びに残る PR ごとに 1 回
- `_build`
  - 事後条件: まとめの PR では、PR の head がスプリントの PR を入れた最後のマージコミットで、題は `included_decide.BUNDLE_TITLE`、`Built.version` は None
  - 副作用: 版上げのコミットか、まとめのブランチの push（これまでと同じ 1 回）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_pull_pins` | PR がマージされずに閉じた | レーンの外で PR が閉じられた | `hub.pull` の `state` と `merged` | 止める（`AssembleError`） | `stopped`（`precondition`）。終了コードは結果の `status` に従う | 何も作らない。耐久ワークフローが照会し直して扱う |
| `_pull_pins` | PR がマージ済みだが、マージのコミットが本番ブランチの先頭から辿れない | 本番ブランチ以外へマージされた | `repo_git.is_ancestor(Pull.merge_sha, 本番ブランチの先頭)` | 止める（`AssembleError`） | 同上 | 同上 |
| `_pull_pins` | 宛先が本番ブランチでない（I5） | スプリントの PR の宛先の誤り | `Pull.base_ref` | 止める（`AssembleError`） | 同上 | 同上 |
| `_pull_pins` | head がフォークにある | 外の人のブランチ | `Pull.cross_repository` | 止める（`AssembleError`） | 同上 | 同上 |
| `_pull_pins` | HEAD が渡した SHA でない（I2） | リクエストの後に積まれたコミット | `Pull.head_sha` | 止める（`HeadsMoved`。すべての PR を照らしてから投げる） | `stopped`（`precondition`）・`outputs.moved` | 何も作らない。耐久ワークフローが `returned` を書く |
| `_pull_pins` | `refs/pull/<番号>/head` を取得できない・取得した SHA が照会と違う | 照会と取得の間に HEAD が動いた | `repo_git.fetch` の後の `rev_parse` | 止める（`HeadsMoved`） | 同上 | 同上 |
| `_build`（`units.build` の失敗） | スプリントの PR どうしが衝突する | 同じ行を変えた PR | `units._merge_unit` | 止める（`UnitsError` を `AssembleError` にする） | `stopped`。要約に衝突の出力の末尾 | 作業場所は `_workspace` が消す。レーンが衝突を解いて出し直す |
| `_require_contains` | 組んだ HEAD が固定した HEAD を含まない（I1） | 入れる部品の誤り | `repo_git.is_ancestor` | 止める（`AssembleError`） | `stopped` | push の前なので何も残らない |
| `_bumps_of` | `--prs` の PR がすべて既に入っていて、上げる単位も無い | 二重の起動 | `_plan` の `NothingToRelease` | これまでどおり `not_applicable` | `stopped`（`not_applicable`） | 何も作らない |
| `_pin_arg` | 値の形が違う | 手で渡した値の誤り | 正規表現 `^[1-9][0-9]*@[0-9a-f]{40}$` | 止める（`argparse.ArgumentTypeError`） | argparse の誤りの文。終了コード 2 | 何も作らない |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `assemble` | 範囲の種類が `trunk` でなく（`units` か `merge_base_branch`）、`target.prs` がある | `AssembleError` で止める。未マージの PR を入れて組むのは `trunk` だけである（設計書の「文脈と制約」）。耐久ワークフローは `trunk` でない設定には `prs` を送らないので、ここに当たるのは手で起動したときだけである |
| `assemble` | 範囲の種類が `units`（リリース方式が `release_branch`）で `target.prs` が空 | これまでどおり `units.pin` で固定する |
| `assemble` | 範囲の種類が `trunk` で `target.prs` が空 | これまでどおり本番ブランチの先頭で組む |
| `assemble` | 範囲の種類が `trunk` で `target.prs` がある | `_pull_pins` で固定し、本番ブランチの先頭から作る作業場所で `units.build` を流してから組む |
| `_included` | 計画が空（まとめの PR、またはまとめの PR からの `materials --pr`） | `composing` を偽にし、単位ごとの絞り込みと振り分けをしない。範囲の起点のすべてから含む PR を集め、承認資料の「含む PR」に載せる |
| `_build` | 計画に上げる単位がある | `branch_unit_name` で選んだ単位の次のバージョンでリリースブランチを名付け、版上げのコミットを足す |
| `_build` | 計画が空で、入れた PR がある | `names_decide.bundle_branch(入れた PR の番号)` で名付け、`_write`・`_commit` を流さない |
| `_bumps_of` | `materials --pr` から呼ばれて `pull` があり、`pull.head_ref` がまとめの PR のブランチ | 空の計画 |
| `collect` | `materials --pr` で、`pull.head_ref` がまとめの PR の書式 | 範囲と保存先を選ぶ前に、照会で読んだ本番ブランチの先頭の SHA と設定の blob が、取得した本番ブランチと一致するかを確かめる。一致しなければ `AssembleError` で止める。一致すれば、照会で読んだ設定でまとめの PR かを決める（`assembled_pulls.pinned_bundle_tip`）。まとめの PR なら、手元の設定（`production_pr` などの移行前の値でも）でなく照会で読んだ設定で範囲と保存先を選び、前のリリースを探す履歴と、HEAD が本番ブランチの先頭を含むかの判定にも、照会で固定した先頭の SHA を使う。照会の後に本番ブランチが進んだときに、資料の版数の確かめと範囲が別のコミットの設定で組まれないようにするためである |
| `_bumps_of` | `pull` が無く、`target.prs` があり、`_plan` が `NothingToRelease` を投げ、範囲に入れた PR がある | 空の計画 |

### 承認前の PR を入れる作業場所の Git の起動回数

承認前の PR を入れる一時の作業場所（`workspace.workspace(..., hookless=True)`）では、利用者の Git の設定が指す外部のフィルターとマージの駆動（`filter.<名前>.clean` など）を、どの時点でも起動させない。駆動のスクリプトを PR が置き換えていれば、承認の前に組み立てを実行する人の権限で動くためである。条件付きの設定（`includeIf.gitdir`・`includeIf.onbranch`）は、作業場所の中で読んだときや、リリースブランチを作った後にだけ駆動を足しうる。そこで、駆動の設定のキーを次の 3 つの時点で読み、見つけたキーをすべて空の値で上書きしてから、その後の Git の操作を打つ。

1. 打った作業場所で、作業場所を作る前に読む（#5187 から変えない）
2. 作業場所を `git worktree add --no-checkout` で作り、ファイルを取り出す前に、作業場所の中で読む。その後に `git reset --hard` で取り出す（PR 5197 の r4-1）。作業場所の Git の操作は、呼び手の `GIT_DIR`・`GIT_WORK_TREE`・`GIT_INDEX_FILE`・`GIT_COMMON_DIR`・`GIT_OBJECT_DIRECTORY` を引き継がず、`worktree add` が書いた `.git` の指す先へ固定する。引き継ぐと、作業場所で打っても Git が呼び手のリポジトリと作業ツリーを選び、`reset --hard` が利用者の作業場所を書き換えうるためである（PR 5197 の r6-1）
3. リリースブランチを作った直後（`workspace.create_branch`）に、作業場所の中で読む（PR 5197 の r6-3）

ブランチを作る切り替えは同じコミットの上なので、ファイルを取り出し直さず、駆動も起動しない。3 で読んだキーは、その後の `git add`・`git apply --3way`・`git commit` に効く。

この設計で増える Git の起動は、作業場所 1 件につき次のとおりである。対象は `assemble --prs` と、PR を一時の作業場所に取り出して資料を組む `materials --pr` である。GitHub の API の呼び出しとネットワークへの要求は増えない。

| 時点 | 増える起動 | 起きる経路 |
| --- | --- | --- |
| 取り出しの前（2） | `git config --get-regexp` 1 回と `git reset --hard` 1 回（`worktree add` の取り出しを `reset` へ移す） | `assemble --prs`・一時の作業場所を使う `materials --pr` |
| ブランチを作った後（3） | `git config --get-regexp` 1 回 | 版上げのブランチを作る `assemble --prs` だけ。まとめの PR はブランチを作らずに push するので増えない |

代わりの案として、利用者の設定を読まない別の Git のリポジトリで取り出す方法を比べ、採らなかった。

| 案 | 増える Git の起動（作業場所 1 件） | 採らなかった理由 |
| --- | --- | --- |
| この設計: 駆動のキーを読んで空にする | 2 回（版上げのブランチを作るときは 3 回） | — |
| 設定を隔離する: `GIT_CONFIG_GLOBAL=/dev/null`・`GIT_CONFIG_NOSYSTEM=1` を付け、元のリポジトリのオブジェクトを参照する（`objects/info/alternates`）一時のリポジトリで取り出して組み、できたコミットを元のリポジトリへ取り込んでから push する | `git init` 1 回と取り込み（`git fetch`）1 回で、同じく 2 回 | 起動の回数は変わらない。そのうえ利用者の設定を一切読まないので、必須のフィルター（Git LFS など）を持つリポジトリで、止めるべき取り出しが変換なしで通る。コミットの作者や署名の設定も読めず、組み立ての結果が今の経路と変わる。読む時点を 1 つ足す今の案の方が変更が小さい |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `PullPin`・`_pull_pins` | `units.pin`（ブランチ名を取得して固定する） | `grep -n "def pin" domains/release/units.py` | 使えない。ブランチ名でなく PR の番号と SHA で固定し、件名も PR ごとに違う。固定した後の組み立ては `units.build` を使う |
| `_pull_pins` | `release_config.read_pair`（PR の HEAD とマージ先を 1 回で読む） | `grep -n "def read_pair" core/release_config.py` | 使えない。設定のファイルを読む照会で、PR の状態と宛先だけには重い。`hub.pull` を使う |
| `HeadsMoved` | `AssembleError`・`BodyUnwritten` | `grep -n "class .*Exception\|class .*Error" domains/release/assemble.py` | `AssembleError` を継ぐ。`moved` を持つ必要があるので新設する |
| `branch_unit_name` | `_select_branch_unit` | 同ファイルの読み | 規則を取り出して公開する。`release_ports.bundle_version` が同じ規則を呼ぶため |
| `_require_contains` | `git_mod.Git.is_ancestor` | `grep -n "def is_ancestor" adapters/git.py` | 使う |
| `_pin_arg` | `cli._after_arg` | `grep -n "def _after_arg" domains/release/cli.py` | 形が違うので新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `assemble` | 上げる変化を持つ未マージの PR を渡すと版上げの PR、上げない PR だけならまとめの PR ができる。両方が混ざると両方が入り、上げる PR の単位だけ上がる | 渡した PR の一部が既にマージ済み | 範囲の終点を本番ブランチの先頭に戻すと `not_applicable` で落ちる（受け入れ条件 1） |
| `_pull_pins` | 渡した順に件名付きで固定する。渡した PR の 1 本が HEAD を変えずに先にマージされていれば、その PR を外して残りで固定する | PR が 1 本。渡した PR がすべて先にマージ済み（並びが空になり、本番ブランチの先頭で組む） | マージされずに閉じた・マージのコミットが本番ブランチから辿れない・宛先が違う・フォーク・HEAD が違う（`moved` に番号と両方の SHA）・取得の失敗 |
| `_included` | 計画が空でも、範囲に含む PR（まとめた PR を含む）を返す | — | 空の計画で `_select_branch_unit` を呼ぶと止まって落ちる |
| `materials --pr`（`test_release_materials.py`） | まとめの PR を渡すと、上げる単位の無い資料に、まとめた PR の番号がすべて載る | — | — |
| `_build` | まとめの PR の head は最後のマージコミットで、版上げのコミットが無い | — | 上げる単位が無いのに版上げのコミットを作ると落ちる（I4） |
| `_require_contains` | すべて含めば何もしない | — | 1 つでも含まなければ止まる（I1） |
| `gather.included` を通した資料 | 承認資料の含む PR に、まとめた PR の番号がすべて載る | — | 件名を `Merge <ブランチ> into …` にすると載らずに落ちる（受け入れ条件 2） |
| `_pin_arg` | `12@<40 桁>` を読む | 番号 1 | 番号 0・SHA が 39 桁・大文字・`@` 無し |
| `assembled` | まとめの PR で `bumped` が偽、`product_version` が無い | — | — |

## スプリントを入れる部品（units.py）

満たす決定: 決定 2、受け入れ条件 2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Pins` | `units.py` | 変更 | `units: tuple[tuple[str, str, Optional[str]], ...]`（名前・SHA・件名） | 入れる単位ごとに件名を持てるようにする。件名が None ならこれまでの件名 |
| `_merge_unit` | `units.py` | 変更 | `def _merge_unit(repo_git: git_mod.Git, unit: str, sha: str, subject: str) -> None` | 件名を呼び手から受けて `--no-ff` でマージする |
| `build` | `units.py` | 変更 | シグネチャは変えない | 単位の件名が None なら `merge_subject(unit, branch)`、あればその件名で `_merge_unit` を呼ぶ |
| `pin` | `units.py` | 変更 | シグネチャは変えない | 件名に None を入れて返す（`release_branch` の振る舞いは変えない） |

### 異常系の処理

`_merge_unit` の失敗（衝突・rerere で解けない）の扱いは変えない。件名が変わるだけである。

### 単体テストの観点

| 関数 | 正常 | 異常 |
| --- | --- | --- |
| `build` | 件名を持つ単位は `Merge pull request #<番号> from <所有者>/<ブランチ>` で、持たない単位は `Merge <スプリント> into <リリースブランチ>` で入る | 衝突でこれまでどおり `UnitsError` |

## ブランチ名の書式と含む PR の数え方

満たす決定: 決定 2・4、受け入れ条件 2・3、不変条件 I4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `bundle_branch` | `names_decide.py` | 新設 | `def bundle_branch(numbers: Iterable[int]) -> str` | 番号を小さい順に `-` でつなぎ、`release/bundle-<番号>-<番号>` を返す |
| `bundle_numbers` | `names_decide.py` | 新設 | `def bundle_numbers(name: str) -> Optional[tuple[int, ...]]` | ブランチ名がまとめの PR の書式なら番号の並び、違えば None |
| `NameFormats.is_assembled_branch` | `names_decide.py` | 新設 | `def is_assembled_branch(self, name: str) -> bool` | リリースブランチの書式かまとめの PR の書式なら真 |
| `is_assembled_merge` | `included_decide.py` | 新設 | `def is_assembled_merge(subject: str, is_assembled: Callable[[str], bool]) -> bool` | 件名が、版上げの PR かまとめの PR を本番ブランチへ入れたマージ（`Merge pull request #N from <所有者>/<組み立てのブランチ>`）なら真 |
| `included_commits` | `gather.py` | 変更 | シグネチャは変えない | first-parent で `is_assembled_merge` に当たるマージコミットは、第 1 親..第 2 親の first-parent も数える。番号を読む側の除外には `formats.is_assembled_branch` を渡す |

- `included_commits`
  - 事後条件: まとめの PR か版上げの PR を本番ブランチへ入れたマージは、それ自体の番号を数えず、中のスプリントの PR の番号を数える。スプリントの PR を 1 本ずつ main へ入れたときと同じ番号の集合になる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `bundle_branch` | 番号が空 | 呼び手の誤り | 関数の入口 | 止める（`ValueError`） | 呼び手の結果に載る | 呼び手を直す |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `BUNDLE_BRANCH` | 定数 | `names_decide.py` | `"release/bundle-{numbers}"`（設定では変えない。設計書の決定 4） |
| `PULL_MERGE_SUBJECT` | 定数 | `included_decide.py` | `"Merge pull request #{number} from {owner}/{branch}"`。`_MERGE` の正規表現と同じ所に置き、件名の形を 1 か所に持つ |
| `BUNDLE_TITLE` | 定数 | `included_decide.py` | `"Bundle: {numbers}"`（`numbers` は `#12, #34` の形）。`_NOT_INCLUDED_TITLES` に足し、squash で入った場合も番号を数えない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `bundle_branch`・`bundle_numbers` | `NameFormats.branch_of`・`branch_version` | `grep -n "def " domains/release/names_decide.py` | 使えない。リリースブランチの書式は設定の `{version}`・`{plugin}` を埋める形で、番号の並びを持たない |
| `is_assembled_branch` | `NameFormats.is_release_branch` | 同上 | 中で呼ぶ |
| `is_assembled_merge` | `is_unit_merge`・`merged_branch` | `grep -n "def " domains/release/included_decide.py` | `merged_branch` を中で呼ぶ。`is_unit_merge` は `release_branch` の件名だけを見るので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `bundle_branch`・`bundle_numbers` | 往復で同じ番号の並び。順不同の入力でも小さい順 | 番号 1 つ | 空・`release/v1.2.3`・`release/bundle-`・`release/bundle-a` は None |
| `included_commits` | まとめの PR のマージから中の PR を数える。版上げの PR のマージから、中のスプリントの PR と版上げのコミットの外の PR を数える | 範囲にまとめの PR のマージが無い（これまでと同じ集合） | まとめの PR 自身の番号を数えると落ちる |

## マージ（cli.py の cmd_merge と land.py の Lander）

満たす決定: 決定 4・5、受け入れ条件 3・7

まとめの PR をマージできるようにするには、マージの前の検査と、リリース記録を書く 2 つの経路のすべてで、まとめの PR を扱う必要がある。これまでの `Lander.land` は、版上げを行う設定でブランチ名からバージョンを読み（`version_of_branch(pull.head_ref)`）、`release/bundle-*` をマージの前に拒んでいた。リリース記録は、CLI の出力 `outputs.records` を workflow が読んで書く経路と、`--approval` 付きの実行で `Lander._record_release` が直接書く経路の 2 つがある。

### まとめの PR として扱う条件

マージの側は、ブランチ名だけでまとめの PR と決めない。CD は組み立てが作った PR だけを受け取るとは限らず、ブランチ名だけで決めると、設計書の「影響と危険」で対象外とした設定（`squash`・`rebase` など）でも記録を省く例外が効くためである。そこで、組み立ての側と同じ適用条件を、マージ先の設定（`branch_strategy`）から判定する。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `bundle_unsupported` | `route_decide.py` | 新設 | `def bundle_unsupported(strategy: Strategy) -> Optional[str]` | 設定がまとめたリリース（未マージの PR を入れて組む）の対象でなければ理由の文、対象なら None。対象は、範囲の種類が `trunk` で、`merge.commit` が `merge` で、バージョン番号を持つ設定である |
| `bundle_pull_unsupported` | `route_decide.py` | 新設 | `def bundle_pull_unsupported(strategy: Strategy) -> Optional[str]` | 設定がまとめの PR（上げる単位が無いまとめ）を作って入れる対象でなければ理由の文、対象なら None。対象は `bundle_unsupported` の対象のうち、`merge.method` が `merge-queue` の設定である。まとめの PR が版数を変えないことは、本番へそのまま進むコミットとその第 1 親で確かめないと外れる。両方を固定できるのはキューの検査だけで、`strict`・`direct` のマージの API は本番ブランチの先頭を固定できず、早送りは PR の HEAD を固定できない |
| `is_bundle_pull` | `route_decide.py` | 新設 | `def is_bundle_pull(strategy: Strategy, head_ref: str) -> bool` | `names_decide.bundle_numbers(head_ref)` が None でなく、`bundle_pull_unsupported(strategy)` が None なら真 |

- 組み立ての側（`assemble` の `target.prs` の検査、耐久ワークフローの `_start`・`_reassemble`）も、範囲の種類とマージ方式の確かめに `bundle_unsupported` を呼ぶ。耐久ワークフローは `ports.strategy()` の値を渡す。条件を 2 か所に書かない（Value 11）。`route_decide` は外を呼ばない判断だけの関数なので、`release_assemble.py` が `Ports` を通さずに呼んでよい
- 組み立ては、上げる単位が無く `bundle_pull_unsupported` が理由を返す設定では、まとめの PR を作らずに「上げる単位が無い」で止まる（理由を添える）。上げる単位がある版上げの PR は、これまでどおり `bundle_unsupported` だけで決める
- `Lander.land` は `is_bundle_pull` を呼ぶ。`cmd_merge` の `outputs.records` と `Lander._record_release` は、まとめの書式のブランチ名で記録を省く。入れた後の打ち直しでは、入れた時点の設定が今と違いうるためで、まとめの書式の名前からは版数を読めず、記録はどの設定でも書けない
- ブランチ名がまとめの PR の書式で、設定が対象外のときは、`Lander.land` がマージの前に拒む（`refused`）。理由には `bundle_pull_unsupported` の文を載せる。これまでどおり、版上げの PR のブランチ名の検査でも拒まれる

### 版数を変えないことの確かめ

まとめの PR はバージョンを変えない PR である。ただし、それはブランチ名では保証されない。公開（`tagging.publish`）は、版数をファイルに持つ保存先では PR の名前を見ない。`tagging._released_by_files` が、マージのコミットとその第 1 親で保存先のすべての単位の版数を比べ、変わっていればタグと GitHub Release を作る。そのため、確かめを置かなければ、この設計で足すまとめの PR が版数のファイルを変えたときに、タグと GitHub Release は公開されるのに、リリース記録は作られない（マージの側がブランチ名で記録を省くため）。

これを防ぐため、この設計では、まとめの PR が版数を変えないことを、マージの前に、公開と同じ読み方で確かめる。公開と読み方が違うと、公開がタグを作る変更を確かめが見落とすか、版数を変えていないまとめの PR を拒むためである。

公開は、マージのコミットとその第 1 親（マージの直前の本番ブランチの先頭）を比べる。保存先・単位・設定は、マージの後のチェックアウトから作る。そこで確かめも、本番へ入るコミットとその直前のコミットを、同じ関数 `bundle_drift` で比べる。比べる 2 つは、確かめる時点ごとに次のとおりである。

| 確かめる時点 | 比べる 2 つ | 呼ぶ関数 |
| --- | --- | --- |
| キューの検査（`ndf ci queue-check`） | GitHub が作ったグループのコミット（`merge_group.head_sha`）と、その第 1 親 | `bundle_drift` |
| 組み立て（`assemble` の `_build_bundle`） | スプリントの PR を取り込む前の本番ブランチの先頭と、取り込んだ後の HEAD | `assembled_pulls.require_kept` が `bundle_drift` を呼ぶ |
| 承認資料（`materials --pr`） | 本番ブランチの先頭と、その先頭とまとめの PR の HEAD を `git merge-tree --write-tree` でメモリの上でマージしたツリー | `assembled_pulls.require_bundle_kept` が `bundle_drift` を呼ぶ |

`bundle_drift` は、どの時点でも、比べる両側のコミット（かツリー）を次の 2 つの見方で読み、どちらかで変化があれば版数を変えたとして拒む。2 つの見方では、読む設定が違う。

| 見方 | 読む設定と登録 | 見つける例 |
| --- | --- | --- |
| 版数が保たれたか | 比べる両側それぞれの設定（`.ndf/`）とマーケットプレイスの登録で、両側の単位の版数を読み、単位の名前ごとに比べる。両側で設定と登録が同じなら、差分で版数のパスが変わった単位だけを読む | 版数の保存先を切り替えただけで、利用者に見える版数が変わる |
| タグが作られるか | 公開と同じく、変更後の設定と登録で、両側の版数のファイルを比べる（公開の `versions_changed` と同じ候補）。変更後の設定がタグを作らない場合と、接尾辞の付いた版数（開発版）は数えない | 版数を別のファイルへ移し、移動先の値を元の版数へ上げる。両側の版数は同じでも、公開はタグを作る |

変更後の設定だけで両方を判定すると、保存先を切り替えて版数を変えたものを見落とす。変更前と変更後の設定がそれぞれ指す版数が違っても、変更後の設定では両側を同じ位置で読むためである。

この形にする理由は次のとおりである。

- 設定をマージ先の設定（`land.config_of`）から作ると、まとめの PR が JSON の版数を読む位置を変えて新しい位置の値だけを更新したときに、変更を見落とす。公開はマージの後の設定で新しい位置を読み、タグを作る
- 単位を片側の登録だけから作ると、片方にしか無い登録の単位を見落とす。たとえば、本番ブランチで先にプラグインを登録し、まとめの PR が登録に触れずにそのプラグインの定義の版数を変えると、両方の変更がマージ結果に残る。この登録は PR の HEAD に無いので、PR の HEAD の登録から作ると見落とす
- まとめの PR の HEAD と本番ブランチの先頭を直接比べると、組み立ての後に本番ブランチだけで進んだ版上げも差分に入る。まとめの PR は古い版数を持つので、版数を変えていないのに拒まれる。マージ結果は本番ブランチの版上げを引き継ぐので、第 1 親との差に入らない
- 新しく足したプラグインは、古い側で版数を読めないので、版数が変わった単位として返る
- 公開の `versions_changed` は版数のファイルの削除を数えない。`bundle_drift` は削除も数えるので、組み立てでも `versions_changed` は使わない

承認資料のマージ結果が衝突するとき（`git merge-tree` がツリーと衝突したファイルを返すとき）は、まとめの PR はそのままではマージできないので、版数を読まずに拒む。

検討の経緯: 当初は、`Lander` がマージの前に本番ブランチの先頭とまとめの PR の HEAD を `git merge-tree --write-tree` でマージしたツリーを作り、`versions_changed` で確かめる案だった。下の段落の理由で、確かめを本番へ入るコミットへ結び付けられるキューの検査へ移し、この案は実装しなかった。

確かめの結果は、確かめた本番ブランチの先頭から本番ブランチが動かない間だけ正しい。確かめの後に本番ブランチが進むと、実際のマージ結果は確かめたツリーと違う。たとえば、まとめの PR がまだ登録されていないプラグインの定義の版数を変え、確かめの後に本番ブランチでそのプラグインが登録されると、公開は実際のマージ結果でその版数の差を見つけてタグを作る。そこで、確かめを実際に入るコミットとその第 1 親へ結び付ける。

それができるのは `merge-queue` だけである。キューのグループのコミット（`merge_group.head_sha`）は GitHub が本番ブランチへそのまま進めるコミットで、必須のチェック `ndf-release-config`（`ndf ci queue-check`）がそのコミットとその第 1 親で確かめる。確かめの後に本番ブランチが進めば、GitHub がグループを作り直し、新しいグループのコミットで必須のチェックがもう一度走る。`strict`・`direct` は次の理由で結び付けられないので、まとめの PR を扱わない（`bundle_pull_unsupported`）。

| `merge.method` | 結び付けられない理由 |
| --- | --- |
| `strict`（規則か従来の保護がある） | GitHub のマージの API は PR の HEAD（`sha`）しか固定しない。最新化を求める規則は、確かめの後に本番ブランチが PR の HEAD の祖先へ進んだときにはマージを止めない |
| `strict`（規則も保護も無い）・`direct` | 早送り（`merge_method.fast_forward`）は `beforeOid` で本番ブランチの先頭を固定するが、マージの API が行う PR の HEAD の照合を失う。`direct` で規則があると、参照の更新そのものが拒まれうる |

`ndf ci merge` で入れる構成（CD を宣言しない構成）も、組み立てがまとめの PR を作るのは `merge-queue` だけなので、キューの検査を通る。

キューの検査は、キューのグループの方式が `ALLGREEN` であることを前提にする。GitHub の merge queue は、並んだ複数の PR を 1 つのグループにまとめて入れる。`HEADGREEN`（キューの設定の「Only merge non-failing pull requests」を外した状態）では、グループの末尾の PR のチェックが通れば、先に並ぶ PR もまとめて本番へ入る。このため、まとめの PR が自分の版数の検査に失敗しても、後ろに並ぶ通常の PR のチェックが通れば一緒に入り、公開が正式版のタグを作る。`ALLGREEN` は各 PR に必須のチェックの成功を求めるので、まとめの PR の検査の失敗がそのままマージを止める。末尾の PR だけを検査する構成で、先に並ぶまとめの PR の失敗を見落とさないには `ALLGREEN` が要る。この条件は、まとめの PR が本番へ向かう段階ごとに次のように保証する。

| 段階 | 保証のしかた |
| --- | --- |
| 組み立て（`assemble`） | 上げる単位が無くまとめの PR を作るときは、PR を作って利用者へ示す前に、本番ブランチの規則の `grouping_strategy` が `ALLGREEN` かと、キューのマージ方式（`merge_method`）が設定の `merge.commit` と同じかを確かめる（`assembled_pulls.require_queue_takes_bundle`）。マージ方式は、投入の `Lander._gate`（`land.ruleset_mismatch`）と同じ関数（`route_decide.queue_commit_mismatch`）で照らす。どちらかが違えば、承認の後にキューへ入れられないので、理由を添えて PR を作らずに止まる。承認の手間を無駄にしないためである。読むのはブランチに当たる規則の一覧（`hub.branch_rules`。REST の取得 1 回）だけで、`hub.rule_facts` は使わない。`rule_facts` は ruleset ごとの取得とブランチの取得を足し、従来の保護があれば管理の権限（`Administration: read`）が要る詳細も取得するので、判定に使わない値のために要求が増え、管理の権限の無い実行者では組み立てが止まるためである（PR 5197 の r6-7・r6-8） |
| NDF がキューへ入れるとき | `Lander`（`release-steps merge`）は、まとめの PR をキューへ入れる前に、本番ブランチの規則の `grouping_strategy` が `ALLGREEN` かを確かめ、違えば入れない（`RuleFacts.queue_grouping`。規則はすでに読んでいる値を使う）。`ndf ci merge` は前から `queue_refusal` で確かめている |
| 人が GitHub からキューへ入れた項目 | NDF がキューへ入れるときの確かめを通らないので、キューの検査（`ndf ci queue-check`）が、どの項目でも確かめる。方式が `ALLGREEN` でないのに、その項目か先に並ぶ項目がまとめの PR なら失敗にする（`grouping_refusal`）。まとめの PR かは、ブランチ名に加えて、設定がまとめの PR を扱うか（`route_decide.bundle_pull_unsupported`）で決める。検査対象の項目は、マージ先（`merge_group.base_sha`）か検査対象の PR の HEAD の設定が扱えばまとめの PR とする。先に並ぶまとめの書式の項目は、この 2 つの設定に加えて、その項目自身の PR の HEAD の設定が扱う場合もまとめの PR とする。マージ先でまとめの機能を無効にした後も、先に並ぶ項目の PR の HEAD にまとめの PR を扱う設定が残っていれば、その項目は自身のキューの検査でまとめの PR として扱われ、版数の確かめに落ちうるためである。先に並ぶまとめの書式の項目の設定を読めず分類できなければ、失敗にする。3 つの設定のどれも扱わなければ、`release/bundle-12` のような名前のブランチも通常の PR なので、後ろの項目を止めない。方式が `ALLGREEN` でないときにマージ先か検査対象の PR の HEAD の設定を読めなければ、まとめの PR を扱うか決められないので失敗にする。方式を `ALLGREEN` と確認できず、マージ先か検査対象の PR の HEAD の設定がまとめの PR を扱う場合は、先に並ぶ項目を確定できなければ失敗にする。確定できないのは、キューを読めない・項目の形が違う・1 ページで読み切れない・自分の項目のコミットが検査するグループのコミットと違う（照会の前にキューが組み直された）場合である |

`ALLGREEN` だけでは、キューの検査が実際に動き、まとめの PR の版数を確かめることまでは保証しない。必須のチェックにキューの検査が無い構成や、まとめの PR に対応する前の NDF のタグ（`ndf--v11.2.0` など）に固定した検査では、先に並ぶ PR と合わせて版数が変わっても本番へ入る。そこで、組み立て（`require_queue_takes_bundle`）と NDF がキューへ入れるとき（`Lander._gate`）は、まとめの PR について、同じ関数（`queue_guard.bundle_check_problem`）で次の 3 つも確かめ、満たさなければ PR を作らない・入れない（PR 5319 の r1-1）。追加で読むのは、固定したワークフローの本文と NDF のタグとそのソースで、まとめの PR のときだけ読む。

1. キューの検査を必須チェックとして実行する構成である。`ndf-release-config` の発行元を GitHub Actions に設定し、`workflows` の規則でテンプレートと同じ構成のワークフローをコミット SHA に固定する（`merge_method.queue_checkable`）
2. 固定したワークフローが、`NDF_TAG` を NDF のリリースタグに置き換えた配ったテンプレートと同一である（`merge_method.pinned_tag`。`ndf ci queue-setup` の確かめと同じ関数）。行の正規表現で `repository` と `ref` を拾うだけでは、別の step の `ref`・`continue-on-error` の追加・検査のコマンドの書き換えを見落とす。テンプレートと同一なら、取得するのはジョブの `actions/checkout` が指す NDF のリポジトリとタグに限られ、テンプレートは検査の失敗を握りつぶさないので、検査が失敗すれば必須チェックも失敗する（PR 5319 の r2-4）
3. そのタグを解決したコミットの `ndf ci queue-check` のソースに、まとめの PR の版数を確かめる `bundle_refusal` がある。タグはコミット SHA へ解決し（注釈付きのタグはタグのオブジェクトをたどる。`github_queue.tag_commit`）、ソースはその SHA で読む。タグの名前で読み直すと、確かめた後にタグが付け替えられたとき別のコミットを読むためである（r2-6）

まとめの PR を入れるときの GitHub への要求の回数は次のとおりである（github.com で、規則の一覧が 1 ページに収まる場合）。`Lander._gate` は、規則の一覧（`branch_rules`）を 1 回だけ読み、ruleset の事実（`rule_facts`）とこの 3 つの確かめで共有する。以前はこの確かめのために一覧を読み直していたので、1 回減った（r2-9）。

| 読むもの | 組み立て（`require_queue_takes_bundle`） | NDF がキューへ入れるとき（`Lander._gate`） |
| --- | --- | --- |
| 規則の一覧（`GET /rules/branches/<本番>`） | 1 回 | 1 回（ruleset の事実と共有） |
| ruleset の事実の残り（当たる ruleset ごとの取得・ブランチの取得・従来の保護があればその詳細） | 0 回 | ruleset の数 ＋ 1〜2 回（まとめの PR でなくても読む） |
| 固定したワークフロー（リポジトリ ID の解決と本文） | 2 回 | 2 回 |
| タグのコミット SHA への解決 | 1 回（注釈付きのタグは 2 回） | 1 回（注釈付きのタグは 2 回） |
| 検査のソース | 1 回 | 1 回 |
| 増える回数の計（まとめの PR のときだけ） | 5〜6 回 | 4〜5 回 |

GitHub Enterprise Server では、GitHub Actions のアプリの ID（`GET /apps/github-actions`）を読むので、どちらも 1 回増える。さらに減らす案と、採らなかった理由は次のとおりである。

| 案 | 減る回数 | 採らなかった理由 |
| --- | --- | --- |
| 組み立てで確かめた結果（固定したワークフローの SHA とタグのコミット SHA）を記録し、キューへ入れるときは規則の一覧のワークフローの SHA が同じなら読み直さない | 投入で 3〜4 回 | 組み立てから投入までの間にタグが付け替えられると、キューの検査が実際に動かすコードを確かめないまま入れる。リリースは 1 件ごとに数回の要求で、減る量が小さい |
| リポジトリ ID の解決・ワークフローの本文・タグ・ソースを GraphQL の 1 回の照会にまとめる | 組み立てと投入でそれぞれ 2〜3 回 | タグのコミット SHA を知るまでソースの位置が決まらないので、1 回にまとまるのはワークフローの側だけになる。REST の読み方（`repo_file_text`）を `ndf ci queue-setup` と共有できなくなる |

キューの方式と並びは、検査がすでに打っている照会（`read_queue_group`）に `mergeQueue` の選択を足して、同じ 1 回の要求で読む。並びが判定に要るのは方式が `ALLGREEN` でないときだけだが、方式は応答を読むまで分からない。そのため、並びの取得を省ける方式とは次のように比べ、同じ要求に含める案を選んだ。

| 案 | GraphQL の要求の回数（検査 1 回） | 応答の量 | 選ばなかった理由 |
| --- | --- | --- | --- |
| 同じ要求に方式と並びを含める（採用） | 1 回（従来と同じ） | 項目を最大 100 件（1 ページ）と、各項目の位置・グループのコミット・PR の番号とブランチ名・PR の HEAD の `.ndf/project.json` の本文 | — |
| 方式だけを読み、`ALLGREEN` でなければ並びを別の要求で読む | `ALLGREEN` では 1 回、ほかは 2 回 | `ALLGREEN` では項目を読まない | `HEADGREEN` のキューで要求が 1 回増え、検査の待ち時間も延びる。2 回の要求の間にキューが組み直されると、方式と並びが別の時点の値になる |
| 並びを読まず、方式が `ALLGREEN` でなければ一律に失敗にする | 1 回 | 項目を読まない | まとめの PR を扱う設定で `HEADGREEN` のキューを使うリポジトリでは、まとめの PR が無くても通常の PR がすべて止まる |

項目の 1 ページの件数と、読み切れたかの解釈（`pageInfo`）は、版上げの衝突の確かめ（`merge_queue.heads`）と共有する（`github_queue.entries_selection`・`read_page`）。キューの検査は、1 ページで読み切れなければ並びを確定できないとして失敗にし、ページを読み足さない。読み足すと要求の回数が増えるうえ、失敗に倒しても版数の確かめを省くことは無いためである。

確かめない保存先は、公開が版数をファイルで見ない保存先（`tag`・`none`）だけである。`tag` の公開は版上げの PR のブランチ名で版数を決めるので、まとめの PR のブランチ名ではタグを作らない。`none` は版数を持たない。どの保存先かは、マージ結果のツリーの設定の保存先の種類（`version_store.kind`）で決める（`version_store.reads_files`）。`store.paths()` では決めない。`plugin` の `paths()` は保存先を作った作業場所のマーケットプレイスの登録を読むので、まとめの PR が保存先を `json` から `plugin` へ移して登録のファイルを足すと、マージの前の作業場所に登録が無く、版数を読む前に止まるためである。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `versions_changed` | `tagging.py` | 新設（`_released_by_files` から切り出す） | `def versions_changed(repo_git: git_mod.Git, store: store_mod.VersionStore, found: list[store_mod.Unit], before: str, after: str) -> list[tuple[store_mod.Unit, str]]` | 2 つの版（コミットかツリー）の間で版数が変わった単位と新しい版数を返す。`before`..`after` の差分を 1 回読み、`version_paths` が変わった単位だけを `read` で比べる。版数の変化を判定する規則の唯一の保存先 |
| `_released_by_files` | `tagging.py` | 変更 | シグネチャは変えない | `versions_changed(repo_git, store, found, f"{revision}^1", revision)` を呼ぶだけにする。どのコミットの設定と登録で読むかは「関数の仕様」の節の公開の段落のとおりである |
| `merged_tree` | `adapters/git_merge.py`（`adapters/git.py` の行数の上限のため分けた） | 移設（`crossreview/changes.py` の `_merged_tree` を移す） | `def merged_tree(g: Git, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]` | 2 つのコミットをメモリの上でマージしたツリーと、衝突したファイルを返す。`crossreview` と、承認資料を作る `materials --pr`（`assembled_pulls.require_bundle_kept`）が呼ぶ。`materials --pr` は、本番ブランチの先頭とまとめの PR の HEAD を仮にマージしたツリーで版数を確かめる。PR の HEAD だけでは、分岐の後に本番ブランチで登録した単位の版数の変更が現れないためである。キューの検査は、GitHub が作ったグループのコミットをそのまま使うので呼ばない |
| `VersionStore.units_at` | `version_store.py` | 新設（5 つのアダプターに足す） | `def units_at(self, repo_git: git_mod.Git, ref: str) -> list[Unit]` | `ref`（コミットかツリー）の時点の全単位。`plugin` は `ref` のマーケットプレイスの登録を `git show` で 1 回読み、既存の `plugins.entries` に渡す。`json`・`pubspec`・`tag`・`none` は単位が設定だけで決まるので `units()` を返し、git を起動しない |
| `_build` | `assemble.py` | 変更（「組み立て」の節の変更に足す） | シグネチャは変えない | まとめの PR を作る前に、`assembled_pulls.require_kept` で、本番ブランチの先頭とスプリントの PR を入れた HEAD を `bundle_drift` で比べる。版数が変わった単位が 1 つでも返れば、PR を作らずに止める（`AssembleError`）。保存先が版数をファイルで持つかは、保存先の種類（`version_store.reads_files`）で決める |
| `version_store.reads_files` | `version_store.py` | 新設 | `def reads_files(kind: str) -> bool` | 保存先の種類が版数をファイルから読むか（`plugin`・`json`・`pubspec` で真）。アダプターのクラスの属性から決め、ファイルを読まない |
| `bundle_drift` | `tagging.py` | 新設 | `def bundle_drift(repo_git: git_mod.Git, repo_name: str, before: str, after: str) -> list[tuple[store_mod.Unit, str]]` | 利用者に見える版数を `before` から `after` で変えた単位と新しい版数（無くなったら「版数が無い」）を返す。`before`..`after` の差分を 1 回読み、両側の設定（`.ndf/`）とマーケットプレイスの登録が同じなら、`after` の保存先で版数のパスが変わった単位だけを両側で読む。どちらかが変わっていれば（差分を読めなければも）、両側をそれぞれのコミットの設定と登録で読み、単位の名前ごとに比べる。公開の `versions_changed` と違い、版数のファイルや値を消した単位も数え、設定か登録だけを切り替えて版数を変えたものも数える。設定か登録の切り替えで公開がタグを作る変更を、見落とさないためである。登録から外した単位は数えない。キューの検査・組み立て・承認資料（`materials --pr`）が呼ぶ |
| `Lander._bundle_drift` | `land.py` | 作らない | — | `merge-queue` 以外ではまとめの PR を扱わないので、`Lander` はマージの前に確かめない（版数はキューの検査が確かめる） |
| `Lander`（コンストラクター） | `land.py` | 変えない | — | 確かめの作業場所とリモートを受け取らない |
| `Lander._land_production` | `land.py` | 変えない | — | まとめの PR も、ほかの PR と同じ入れ方（`merge-queue` ではキューへ入れる）で入れる |
| `queue_check` | `ci_queue.py` | 変更 | シグネチャは変えない | 承認との結び付けを読む前に、まとめの書式の項目を検査する。まとめの PR かは、マージ先（`merge_group.base_sha`）と PR の HEAD の設定で決める。どちらの設定もまとめの PR を扱わなければ、まとめの書式の名前のブランチも通常の PR として、何も取得せずに通す（まとめの機能を使わないプロジェクトの通常の PR を、名前だけで拒まない）。2 つの設定の本文は、従来から打っている GraphQL の照会 1 回で読み、要求を増やさない。設定の blob があるのに本文を読めなかった応答は、ファイルが無いのと分け、まとめの PR を扱うかを決められないとして失敗にする（PR 5197 の r6-5）。扱うなら、まとめの書式の項目のグループのコミット（`merge_group.head_sha`）を、一時の空のリポジトリ（`git init`）へ深さ 2 で 1 回取得する。取得元は `--repo` のリポジトリである。認証はワークフローがすでに渡している `GH_TOKEN` を Basic 認証のヘッダーへ変換し、取得のこの 1 回だけに環境変数で渡す。トレースはヘッダーを伏せる設定（`GIT_TRACE_REDACT`）で打ち、伏せ字の効かない Trace2 はこの 1 回では止める（`GIT_TRACE2`・`GIT_TRACE2_EVENT`・`GIT_TRACE2_PERF` を `0`、`GIT_TRACE2_ENV_VARS` を空）。失敗の文からも変換の前後の値を除く。続けて第 1 親の設定を読む。第 1 親の設定でまとめの PR が対象外なら、版数を確かめずに失敗にする（同じグループの先の項目が設定を変えた場合）。対象なら、版数をグループのコミットと第 1 親で比べる（`bundle_drift(repo_git, repo, f"{group_head}^1", group_head)`）。変わっていれば失敗にして、GitHub にグループから外させる。続けて、グループの方式が `ALLGREEN` でないのに自分か先に並ぶ項目がまとめの PR なら失敗にする。先に並ぶまとめの書式の項目は、マージ先と検査対象の PR の HEAD の設定に加えて、その項目自身の PR の HEAD の設定でも分類する。その設定は同じ照会で読み、読めずに分類できなければ失敗にする。方式を `ALLGREEN` と確認できず、マージ先か検査対象の PR の HEAD の設定がまとめの PR を扱う場合は、先に並ぶ項目を確定できなければ失敗にする。方式が `ALLGREEN` なら先に並ぶ項目は使わない（`grouping_refusal`。「キューの検査は、キューのグループの方式が `ALLGREEN` であることを前提にする」の段落の表）。キューへ入れた主体（`ndf ci merge` か `release-steps merge`）によらず確かめる（`Lander` は承認との結び付けを記録しないため）。設定は固定された第 1 親から読み、今のマージ先のブランチを照会し直さない（同じ項目を検査し直しても同じ結果にするため）。一時のリポジトリの Git ディレクトリ・オブジェクト・浅い履歴のファイルは環境変数で固定し、呼び手の `GIT_DIR` などを引き継がない（利用者のリポジトリの浅い履歴の境界を書き換えないため）。一時のリポジトリはこの関数が作った場所だけを消す。配るワークフローのテンプレートは変えない。組み立ての時の分類は別に記録しない。PR の HEAD は組み立てた時の本番ブランチの先頭を含むので、その設定で分類すれば、組み立ての時の分類が PR と HEAD に結び付く。設定の変更が先に本番へ入って GitHub がグループを作り直し、マージ先の設定がまとめの PR を扱わなくなっても、PR の HEAD の設定が扱えば確かめを省かない。その場合は第 1 親の設定で対象外になるので失敗にし、組み立て直させる（PR 5197 の r6-4） |

- 拒んだときの理由は、版数が変わったときは「まとめの PR が版数を変えている（<単位>: <版数>）。版数の変更はスプリントの PR から外し、組み立て直す」、衝突したときは「まとめの PR が本番ブランチと衝突する（<ファイル>）。組み立て直す」とする
- 一時の作業場所（`git worktree`）を作らないので、後片付けも無い。`git worktree prune` のように、利用者が作った worktree の管理情報に触れる操作もしない（Value 6）。キューの検査の一時のリポジトリは、作った場所だけを消す
- マーケットプレイスの登録も設定も git のオブジェクトから読むので、GitHub の API を呼ばない

#### 読み方の比較（費用と代わりの案）

確かめは、まとめの PR のマージのたびに 1 回だけ走る。版上げの PR では走らない。比べた案は次のとおりである。

| 案 | 公開と同じ読み方か | 採否 |
| --- | --- | --- |
| A: 候補のファイルを GitHub の API で 1 つずつ取得する（`version_rows` と `_file_at`） | 違う。`version_rows` は `pubspec` で空を返し、`plugin` では代表のプラグインしか返さない。比べる相手もマージ結果でない | 採らない。`pubspec` と代表以外のプラグインの変更を見落とす |
| B: GitHub の compare API で変わったファイルを読み、版数のパスに当たるものだけ取得する | 版数の読みを API で別に書くことになり、公開の `read` と 2 か所に分かれる。比べる相手もマージ結果でない | 採らない。読み方が 2 つになる（Value 11） |
| C: マージ結果のツリーを一時の作業場所（`git worktree add`）に取り出し、そこで保存先を作って `versions_changed` で読む | 同じ | 採らない。作業ツリー全体の展開が要り、後片付けの失敗で `git worktree prune` を打つ（Value 6） |
| D: マージ結果のツリーを `git merge-tree` で作り、設定と登録を git のオブジェクトから読んで `versions_changed` で読む（選んだ案） | 同じ（同じ関数を呼ぶ） | 採る |

**以下の比較と回数の表は、実装しなかった案の見積もりである。** `merge-queue` 以外ではまとめの PR を扱わないと決めたので、`Lander` が確かめる D の経路は実装していない。案を選んだ経緯として残す。実際に増える処理の回数は、この比較の後の「`merge-queue` の設定では」の段落にある。見積もりの前提は、まとめの PR のマージ 1 回あたりに `merge-queue` 以外の設定で `Lander` が確かめる場合である。ネットワークへの要求は GitHub の REST・GraphQL の呼び出しと `git fetch` を数え、ローカルの Git のプロセスは `git` の起動を数える。`n` は保存先の単位の数、`k` は版数のパスが変わった単位の数である。`json` と `pubspec` の保存先は単位が 1 つなので、`n` も `k` も 1 以下になる。版数の読みは、新しい側で読めなかった単位では古い側を読まないので、C と D の値は上限である。

| 案 | ネットワークへの要求 | ローカルの Git のプロセス（`json`・`pubspec`） | ローカルの Git のプロセス（`plugin`） |
| --- | --- | --- | --- |
| A | REST が `2 × n` 回。`plugin` では登録のファイルの取得が 1 回足される | 0 | 0 |
| B | REST が `1 + 2 × k` 回。`plugin` では登録のファイルの取得が 1 回足される | 0 | 0 |
| C | `git fetch` が 1 回 | `git merge-tree`・`git commit-tree`（取り出すコミットを作る）・`git worktree add`・`git worktree remove` が 1 回ずつ、`git diff` が 1 回、`git show` が `2 × k` 回。合わせて `5 + 2 × k` 回 | 左と同じ 5 回に、`git ls-tree` と `git show` がそれぞれ `2 × k` 回。合わせて `5 + 4 × k` 回 |
| D | `git fetch` が 1 回。REST と GraphQL は 0 回 | `git rev-parse`（取得した SHA の照合）・`git merge-tree`・`git cat-file --batch`（設定）・`git diff` が 1 回ずつ、`git show` が `2 × k` 回。合わせて `4 + 2 × k` 回（6 回以下） | 左と同じ 4 回に、`git show`（登録）が 1 回、`git ls-tree` と `git show` がそれぞれ `2 × k` 回。合わせて `5 + 4 × k` 回 |

`merge-queue` の設定では、`Lander` は確かめず、キューの検査がまとめの PR のグループで 1 回だけ確かめる。そのときの追加は、ネットワークへの要求が `git fetch` 1 回、ローカルの Git のプロセスが `git init`・`git cat-file --batch`・`git diff` が 1 回ずつと版数の読み（`json`・`pubspec` は `3 + 2 × k` 回、`plugin` は登録の `git show` を足して `4 + 4 × k` 回）である。グループのコミットは GitHub が作るので `git merge-tree` は打たない。まとめの PR でない項目では、何も足さない。

この設計に至る前の版の設計（まとめの PR の HEAD を `git worktree add` で取り出し、そこで保存先と単位を作る形）からの増分は、次の表のとおりである。前の版は、`git fetch` 1 回、`git worktree add` と `git worktree remove` が 1 回ずつ、`git diff` 1 回と版数の読みだった。

| 保存先 | 前の版のローカルの Git のプロセス | D のローカルの Git のプロセス | 増分 | 増えた理由 |
| --- | --- | --- | --- | --- |
| `json`・`pubspec` | `3 + 2 × k` 回 | `4 + 2 × k` 回 | 1 回 | `worktree add`・`remove` の 2 回が `merge-tree`・`cat-file` の 2 回に置き換わり、取得した SHA の照合（`rev-parse`）が 1 回足される |
| `plugin` | `3 + 4 × k` 回 | `5 + 4 × k` 回 | 2 回 | 左の 1 回に、マージ結果の登録を読む `git show` が 1 回足される |

ネットワークへの要求は、前の版と同じ `git fetch` 1 回である。前の版は、本番ブランチの側の登録と設定の変更・確かめの後に進んだ本番ブランチを見落とし、取得した SHA も照合しなかった。増分はそれを直す費用である。

D を選んだ理由は、公開と同じ関数を呼ぶので読み方の食い違いが起きず、GitHub の API の呼び出しも増やさないことである。C と比べても、作業ツリーの展開と後片付けが無いぶん、Git の起動が `json`・`pubspec` で 2 回、`plugin` で 1 回少ない。代償として、ローカルの Git のプロセスが上の表の回数だけ増える。また、CD の `merge` のジョブに、git のオブジェクトを読める作業場所（チェックアウト）が要る。`release-steps merge` は、再利用可能なワークフローでこれまでも `--root repo` の作業場所で動いているので、新しい要件にはならない。`git merge-tree --write-tree` は git 2.38 以降が要る。この要件は `crossreview` の `_merged_tree` がすでに持っている。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cmd_merge` | `cli.py` | 変更 | シグネチャは変えない | `outputs.records` を、head がまとめの書式の PR では偽にする（入れた後の打ち直しで設定が変わっていても同じ） |
| `Lander.land` | `land.py` | 変更 | シグネチャは変えない | `is_bundle_pull` が真なら、版上げを行う設定のブランチ名の検査（`version_of_branch`）を呼ばない。版数を変えないことは、キューの検査で確かめる。ブランチ名がまとめの PR の書式で `is_bundle_pull` が偽なら、`bundle_pull_unsupported` の理由で拒む。どちらの書式でもないブランチは、これまでどおり拒む |
| `Lander._record_release` | `land.py` | 変更 | シグネチャは変えない | head がまとめの書式の PR では、記録を書かずに None（書く必要が無い）を返す。注入された `self.record` も呼ばない。入れた後の再開で設定が変わっていても同じ |

承認の検証は変えない。まとめの PR も、版上げの PR と同じ次の確かめを通る。

- 本番ブランチ宛てでは、`_gate` が ruleset とマージ方式を検査する。承認の検証はしない
- 承認が今の HEAD に対するものかは、マージの直前に `_blocker` が `_refusal` を呼んで確かめる。承認の後に HEAD が動いていれば止まる
- token の確かめと、後処理を終えた先の実行があるかの確かめ（`_already_done`）も、これまでどおり行う

`_record_release` が None を返すので、`_finish` はこれまでどおり後処理の完了の記録を書く。まとめの PR ではリリース記録が無いことを、記録の欠けと扱わない。まとめの PR が版数を変えないことは、上の確かめで保証する。

公開（`tagging.publish`）は、この設計で振る舞いを変える。push に含まれる各コミットの設定を使って、タグを作るか・タグの書式・GitHub Release を作るかを決める。これまでは push の先頭の設定を全コミットに当てていた。たとえば、1 回の push に「版数を上げたコミット A（設定はタグを作らない `release.tag: null`）」と「設定をタグを作る形へ切り替えたコミット B」が含まれると、これまでは B の設定で A にもタグを付けた。この設計では A の設定で読み、A にはタグを付けない。各コミットの設定と登録のファイルは git の 1 回の起動でまとめて読み、同じ中身の設定・登録は作り直さない。そのため、push のコミット数が増えても、Git の起動は先頭以外のコミットの分で 1 回だけ増える（設定か登録が変わったコミットの分だけ保存先を作り直す）。保存先が版数をファイルで持つかは、保存先の種類（`version_store.reads_files`）で決め、push の先頭を取り出した作業場所の登録を読まない。後のコミットが登録のファイルを消しても、前のコミットの公開が止まらないためである。

承認の主体の決定（`route_decide.merger_of`）と、CD の workflow の承認の判定（`release-steps approval-check`）は、同じ `unhandled_reason` で扱う PR を決める。`trunk` では、版上げの PR に加えてまとめの PR（`is_bundle_pull`）も扱う。承認のコメントで CD が起動する設定（`merge_on: approval_comment`）では、まとめの PR も CD が承認を判定して入れる。

### 単体テストの観点

| 関数 | 正常 | 異常 |
| --- | --- | --- |
| `bundle_unsupported`・`is_bundle_pull` | `trunk`・`merge`・バージョン番号ありの設定で、まとめの書式のブランチは真 | `squash`・`rebase`・`merge_base_branch`・バージョン番号なしの設定では、まとめの書式でも偽 |
| `cmd_merge` | 版上げの PR では `records` が真、対象の設定のまとめの PR では偽 | 設定を変えた後に打ち直しても、まとめの書式の PR で `records` が真になるとテストが失敗する |
| `Lander.land`（`test_release_bundle_land.py`） | `merge-queue` の設定のまとめの PR は、ブランチ名の検査で拒まれずに入れる手順へ進む。`--approval` 付きでもリリース記録を書かない（設定を変えた後の打ち直しでも） | `strict`・`direct`・`squash` の設定のまとめの書式の PR は、入れずに拒まれる |
| `Lander._record_release`（`test_release_approval.py`） | まとめの PR ではリリース記録を書かず、後処理の完了の記録は書く | 設定を変えた後に再開しても、まとめの書式の PR で記録の処理を呼ぶとテストが失敗する |
| `_build`（`test_release_assemble.py`） | 版数を変えないスプリントの PR だけなら、まとめの PR を作る。`tag` の保存先では確かめない | 版数のファイルを変えたスプリントの PR を入れると、まとめの PR を作らずに止まる（`pubspec`、`plugin` で代表以外のプラグインの版数を変えた場合を含む） |
| `versions_changed`（`test_release_files.py`） | 版数が同じなら空。`_released_by_files` の既存のテストがそのまま通る。代表以外の単位だけ版数が変わっても、その単位を返す。古い側に定義の無い単位（新しく足したプラグイン）は、新しい側の版数で返す。新しい側にツリーの ID を渡しても同じ結果を返す | `pubspec` の版数の変化を返さないと落ちる |
| `VersionStore.units_at`（`test_release_files.py`） | `plugin` で、指定したコミットかツリーの登録のプラグインをすべて返す。`json`・`pubspec` では `units()` と同じ単位を返し、git を起動しない | 作業場所の登録を読むと落ちる（作業場所と `ref` で登録を変えて確かめる） |
| `queue_check`（`tests/adapters/test_ci_cli_queue_check.py`・`test_release_bundle_land.py`） | まとめの PR でない項目では、グループのコミットを取得しない。`queue_check` は、従来から打っている GraphQL の照会 1 回に、キューの方式と並びを含める。版数は、取得したグループのコミットとその第 1 親をローカルで比べ、版数を変えないまとめの PR のグループは通る。`ALLGREEN` でないキューで先にまとめの PR が並ぶ応答を偽の GitHub で返し、後ろの項目が失敗することを確かめる。呼び手の `GIT_DIR` のリポジトリを書き換えない | グループのコミットとその第 1 親で版数が変わるまとめの PR のグループは失敗する（第 1 親でなく `merge_group.base_sha` と比べ、同じグループの先の項目の版上げを数えると落ちる）。承認との結び付けが無い項目でも確かめる。マージ先の設定がまとめの PR を扱わなければ、まとめの書式の名前の項目も何も取得せずに通す。取得に失敗した Git の標準エラーが認証のヘッダーを含んでも、結果の文に `GH_TOKEN` とその変換値が出ない。認証の値は取得以外の Git の起動に渡さない |
| `merged_tree`（既存の `crossreview` のテストを移す） | 衝突の無い 2 つのコミットで、ツリーの ID と空の衝突を返す | 衝突するファイルを返さないと落ちる |

## 耐久ワークフローの組み立てと承認の後（release_assemble.py）

満たす決定: 決定 1・3・4・5・6、受け入れ条件 1・5・7・8・9・10、不変条件 I2・I3・I6・I7

この構成要素は、判断だけの関数（外を呼ばない）と、記録を書く・ポートを呼ぶ関数に分ける。判断だけの関数は単体テストで条件の組み合わせを縛る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SETTLE_PHASES` | `run_acts.py` | 変更 | `(PHASE_READY, PHASE_ANSWERED, PHASE_SETTLING)` | 承認の質問を出している間も `Settle` を出し、I6 の照合を観測のたびに打てるようにする |
| `_release_act` | `run_decide.py` | 変更 | シグネチャは変えない（説明の文だけ） | `ready` でも `Settle` を出すことを説明に書く |
| `Bundle` | `release_assemble.py` | 新設 | `class Bundle(NamedTuple): prs: tuple[str, ...]; returned: dict[str, str]; kept: tuple[str, ...]` | 起動の入力に載せる `<番号>@<SHA>`・出し直させるリクエストと理由・組み立てに残すリクエスト |
| `bundle_of` | `release_assemble.py` | 新設 | `def bundle_of(requests: Mapping[str, lane.Request], batch: Sequence[str], pulls: Mapping[int, Optional[Mapping[str, Any]]]) -> Bundle` | 照会した PR の状態と HEAD から、I2 で外すリクエスト・`prs` から外すマージ済みの PR・`heads` を持たない未マージのリクエストを分ける |
| `merge_run_matches` | `release_assemble.py` | 新設 | `def merge_run_matches(title: str, pr: int, dispatch: str) -> bool` | 実行の表示名（`display_title`。workflow の `run-name` の値）が `ndf merge pr=<pr> approval=<数字か空> dispatch=<dispatch>` に合うか |
| `dispatch_state` | `release_assemble.py` | 新設 | `def dispatch_state(dispatched: Mapping[str, Any], runs: Sequence[Mapping[str, Any]], pr: int, overdue: bool) -> tuple[str, Optional[str], bool]` | 決定 6 の 2 の表で起動の状態（`running`・`done`・`unsent`）と、結び付けた実行の URL を決める。3 つ目の値は後処理が済んだか（`post_done`）で、起動の状態が `done` で、結び付けた実行（`dispatch` の無い記録では `after` より後の実行のすべて）の `conclusion` が `success` のときだけ真 |
| `landing` | `release_assemble.py` | 新設 | `def landing(pull: Optional[Mapping[str, Any]], state: str, queued: Optional[bool], dequeued: Optional[bool]) -> str` | 本番へ入ったかを `landed`・`not_landed`・`unknown` に分ける。`pull` の `landing_commit`（反映のコミット）があれば `landed` |
| `verdict_of` | `release_assemble.py` | 新設 | `def verdict_of(path: str, reach: Mapping[str, Optional[bool]]) -> tuple[str, Optional[str]]` | I7 の「記録の前の判定」の 2 つの表で、リクエストの結果（`released`・`returned`）と `returned` の理由を決める |
| `phase` | `release_assemble.py` | 変更 | シグネチャは変えない | 開始の記録の並びのリクエストがすべて結果を持てば、その世代を組み立て中と見なさない |
| `next_assembly` | `release_assemble.py` | 変更 | シグネチャは変えない | 組み立ての実行が PR を作らずに終わった後、`seen` の `moved` があれば `restart` を返す。`moved` は、動いた PR か、入らなかった古いリクエストがあることを表す |
| `next_settle` | `release_assemble.py` | 変更 | シグネチャは変えない | `seen` に `moved`・`landed`（3 つの語）・`run_state`（起動の状態）・`post_done`・`closed`・`dequeued`・`stale`・`attempts`・`limit` を足し、`withdraw` と打ち直しを決める |
| `Ports` | `release_assemble.py` | 変更 | フィールド `pull_heads`・`in_queue`・`dequeued_after`・`reaches`・`workflow_inputs`・`bundle_version`・`now`・`new_dispatch` を足す | 外を呼ぶポートを足す（中身は「組み立ての外部呼び出し」） |
| `_pulls_of` | `release_assemble.py` | 新設 | `def _pulls_of(requests: Mapping[str, lane.Request], batch: Sequence[str], ports: Ports) -> dict[int, Optional[Mapping[str, Any]]]` | まとめたリクエストのスプリントの PR を、PR ごとに 1 回だけ照会する |
| `_return_requests` | `release_assemble.py` | 新設 | `def _return_requests(conn: Any, plan_id: str, view: lane.PlanView, rows: lane.Lanes, returned: Mapping[str, str]) -> None` | リクエストごとに `release_recorded`（`result` が `returned`・`reason`）を書き、レーンの行へ回答 `returned` を載せる |
| `_append_generation` | `release_assemble.py` | 新設 | `def _append_generation(conn: Any, plan_id: str, view: lane.PlanView, rows: lane.Lanes, after: int, bundle: Bundle) -> Optional[dict[str, Any]]` | 排他の中で呼ばれ、`_return_requests` で `bundle.returned` を書き、`bundle.kept` が空でなければ、`bundle.kept` を並びに、`bundle.prs` を中身の `prs`（空でも必ずキーを持つ）に持つ次の世代の開始の記録を、同じトランザクションで追記する。書いた開始の記録（無ければ None）を返す。進みと世代の確かめはしない（呼び手が排他の中で済ませる） |
| `_write_started` | `release_assemble.py` | 変更 | `def _write_started(spec: Mapping[str, Any], batch: list[str], after: int, bundle: Bundle) -> Optional[dict[str, Any]]` | `lane.lock_plan` の中で、進みが `none` で並びが観測のときと同じことを確かめてから `_append_generation` を呼ぶ |
| `_dispatch` | `release_assemble.py` | 変更 | シグネチャは変えない | 開始の記録の `prs` が空でなければ、起動の入力 `prs` に空白でつないで載せる。開始の記録が `prs` のキーを持たない（この版より前に書かれた、まだ起動していない世代）ときは起動せずに `_reassemble` へ渡す。起動の記録（`release_dispatched`）は、起動の要求を送る前に書く。GitHub が受理した直後に耐久ワークフローが落ちても、再開した観測が記録を見て実行を待ち、同じ世代を 2 回起動しないためである。GitHub が要求を断った（4xx）か、要求を送り出す前に失敗した（接続できない）ときは、断ったことを示す項目（`refused`）を付けた記録を書き足し、観測（`_assembling_seen`）はそれを起動していないものとして起動し直す（PR 5319 の r1-4）。送った後に応答が切れた・5xx のときは、GitHub が受けて実行が始まっているかもしれないので、受けたか分からないことを示す項目（`unsure`）を付けた記録を書き足す。観測は、一覧の待ちの上限（`overdue`）を過ぎても実行も版上げの PR も無いと確かめてから、起動していないものとして起動し直す。受けた起動を断られたものとして扱うと、同じ世代の CD を 2 回起動するためである。見分けは `_Real.dispatch` が `PortError` と `DispatchUnsure` で上げ分ける（r2-3）。送り出す前の失敗かどうかは、githubkit の例外の写し（`github_limits.failure_of`）が `GitHubError.unsent` に載せる。応答が無い失敗をすべて含む `unreached` では、送った後の読み取りの切れ目も届かなかったものに数えてしまうためである（r3-1）。起動の要求は共通の 5xx の再試行で送り直さない（`GitHub.sending_once`）。受けたか分からない起動を確かめる場所を、実行の一覧の照合の 1 か所にするためである（r3-2）。GitHub が受けたら、受けたことを示す項目（`accepted`）を付けた記録を書き足す。観測は `refused` の記録を未起動として扱い、すぐ起動し直す。`accepted` も `refused` も無い記録（`unsure` と、送る前の記録の後にプロセスが落ちて結果の項目を書けなかった記録）は、実行の一覧と版上げの PR を照合し、一覧の待ちの上限を過ぎてもどちらも無いと確かめてから起動し直す。結果の項目の無い記録を受けた起動とみなすと、送っていない組み立てを待ち続けるためである（r3-3）。この扱いで増える照会と記録の費用と、比べた案は、設計書の「組み立ての起動を GitHub が受けたか分からないとき」にある（PR 5319 の r4-6） |
| `_start` | `release_assemble.py` | 変更 | シグネチャは変えない | 起動の前に PR を照会して `bundle_of` で分け、移行の確かめ（範囲の種類・マージ方式・workflow の入力）を通してから開始の記録を書いて起動する |
| `_restart` | `release_assemble.py` | 新設 | `def _restart(spec: Mapping[str, Any], started: Mapping[str, Any], ports: Ports) -> dict[str, Any]` | 組み立ての実行が PR を作らずに終わった世代で、照会し直して `bundle_of` で分け、`_reassemble` で `returned` と次の世代を書いて起動する |
| `_reassemble` | `release_assemble.py` | 新設 | `def _reassemble(spec: Mapping[str, Any], started: Mapping[str, Any], bundle: Bundle, ports: Ports) -> dict[str, Any]` | `lane.lock_plan` の中で、進みが組み立て中で、最新の世代が `started` と同じことを確かめてから `_append_generation` を呼ぶ。違えば何も書かずに `stale`。次の世代を書いたら `_dispatch` で起動する。`_restart` と、`prs` のキーを持たない未起動の世代を受けた `_dispatch` が使う |
| `_assembling_seen` | `release_assemble.py` | 変更 | シグネチャは変えない | 実行がすべて終わって版上げの PR もまとめの PR も無いときだけ PR を照会し直し、`moved` を足す |
| `advance_assembly` | `release_assemble.py` | 変更 | シグネチャは変えない | `restart` を `_restart` へ渡す |
| `_settle_seen` | `release_assemble.py` | 変更 | シグネチャは変えない | 質問の間とマージの前の I6、起動の状態と後処理が済んだか、本番へ入ったか、除外のイベント、証跡が古いかを、要る分だけ読む。`release_ready` の起動の記録（`dispatched`）を、観測した値として `seen` に残す |
| `_withdraw` | `release_assemble.py` | 新設 | `def _withdraw(spec: Mapping[str, Any], ready: lane.Request, moved: Mapping[str, str], ports: Ports) -> dict[str, Any]` | 承認の対象の PR を閉じてブランチを消し、動いた PR のリクエストへ `returned` を書き、`release_ready` を閉じる |
| `_dispatch_merge` | `release_assemble.py` | 変更 | `def _dispatch_merge(spec: Mapping[str, Any], ready: lane.Request, seen_dispatched: Optional[Mapping[str, Any]], ports: Ports) -> dict[str, Any]` | 起動の識別子（`ports.new_dispatch()`）と回数を決め、排他の中で起動の記録が観測のときと同じことを確かめてから記録を書き、書けたときだけ起動する。入力 `dispatch` の無い workflow には付けない。回答の記録に承認の ID（`approval`。`merge_on: dispatch` の設定だけ）があれば、入力 `approval` へ渡す（PR 5319 の r1-2）。起動の失敗では止めない |
| `_merge_stuck` | `release_assemble.py` | 変更 | `def _merge_stuck(spec: Mapping[str, Any], ready: lane.Request, reason: str, facts: Mapping[str, Any]) -> dict[str, Any]` | 止まりの中身に `prs`・`landed`・`dequeued`・`run_url`・`attempts` を載せる |
| `_recorded_results` | `release_assemble.py` | 新設（`_recorded_result` を置き換える） | `def _recorded_results(ready: lane.Request, view: lane.PlanView, seen: Mapping[str, Any], ports: Ports) -> dict[str, dict[str, Any]]` | 結果の無いリクエストごとに経路（`path`）を決め、`verdict_of` で結果を決め、`release_recorded` の中身を返す |
| `_record` | `release_assemble.py` | 変更 | `def _record(spec: Mapping[str, Any], ready: lane.Request, done: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]` | リクエストごとに違う中身を書く |
| `advance_settle` | `release_assemble.py` | 変更 | シグネチャは変えない | `withdraw` と打ち直しの `merge` を流す |

- `bundle_of`
  - 事前条件: `pulls` は `batch` のリクエストが持つ PR の番号をすべてキーに持つ（照会の失敗は呼び手が `PortError` で止めている）
  - 事後条件: `prs` は `heads` を持つリクエストの、開いていて HEAD が `heads` と同じ PR だけ。マージ済みの PR は `prs` に入らない。HEAD が違うリクエストは `returned` に「#<番号> の HEAD が <保存した SHA> から <今の SHA> へ動いた」を持つ。`heads` を持たず未マージの PR を持つリクエストは `returned` に「HEAD を保存していないリクエストで、未マージの PR を組めない」を持つ。`kept` は `returned` に無いリクエスト
- `_append_generation`
  - 副作用: `returned` にするリクエストの数だけ `release_recorded` を書き、`release_assembly_started` と同じトランザクションで計画の記録へ追記する。`returned` の書き込みと開始の記録の追記は、この関数だけが行う
- `_write_started`
  - 副作用: `_append_generation` の副作用。観測の後に進みか並びが変わっていれば何も書かない
- `_restart`
  - 事前条件: `next_assembly` が `restart` を返した（プランは起動していない・実行はすべて終わった・承認の対象の PR が無い）
  - 副作用: PR の照会（PR ごとに 1 回）・`_reassemble` の副作用
  - `_write_started` は呼ばない。`_write_started` は進みが `none` でなければ `stale` を返すが、`_restart` は進みが組み立て中の世代で動くためである
- `_reassemble`
  - 副作用: `_append_generation` の副作用・CD の起動（次の世代を書いたときだけ）
  - 未起動の古い世代（開始の記録が `prs` のキーを持たない）でも、`_start` と同じ照会（`_pulls_of`）・分け方（`bundle_of`）・移行の確かめを通してから呼ぶ。古い世代の開始の記録には `prs` が無いので、それをそのまま起動すると未マージの PR が CD へ渡らず、移行の前と同じに止まるためである。呼び手が `_dispatch` のときは、`_dispatch` が `_reassemble` の前に照会と確かめを済ませる
- `_withdraw`
  - 副作用: `cleanup_bump`（PR を閉じてブランチを消す）・計画の記録への追記（`release_recorded` と `request_closed`）。ブランチを消せなければ、これまでの却下と同じく `release_leftover` を開く
- `_dispatch_merge`
  - 事後条件: 起動の要求を送る前に、`release_dispatched` に `step`・`after`・`at`・`attempt` と、入力 `dispatch` を持つ workflow なら `dispatch` がある。`dispatch` は起動ごとに新しく作る識別子で、記録したときだけ CD へ渡す（記録して渡さないと、合う実行が現れず起動未成立と読み違える）
  - 送信を 1 つに絞る規則: `lane.lock_plan` の中で `release_ready` の今の `dispatched` を読み直し、観測のときの値（`seen_dispatched`）と同じとき（どちらも None か、`dispatch` が同じ。`dispatch` の無い前の版の記録は `at` が同じ）だけ記録を書く。違えば、別の観測が先に同じ試行の記録を書いたので、何も書かず、起動も送らずに `stale` を返す。記録を書いた処理だけが起動を送る
  - `attempt` は観測のときの `dispatched` の `attempt` に 1 を足した値で、`dispatched` が無ければ 1 である。人が `release_stuck` を閉じると、`lane/fold.py` が `dispatched` を消すので、`attempt` は 1 に戻る（上限の数え直し。これまでと同じ）。識別子は `attempt` から作らないので、数え直しの後も前の起動の識別子と重ならない
  - 副作用: workflow のファイルの読み 1 回・計画の記録への追記・CD の起動（記録を書けたときだけ）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_start`・`_reassemble` | 範囲の種類が `trunk` でないか、`merge.commit` が `squash` か `rebase` で、未マージの PR がある | 設計の対象外の設定 | `route_decide.bundle_unsupported(ports.strategy())` と `bundle_of` の結果 | 止める（起動しない。`prs` を CD へ送らない） | `release_stuck`。理由は「この設定ではスプリントの PR を先にマージしてからまとめる」 | 人が `release_stuck` を閉じると組み立て直す |
| `_start` | `prs` を付けるのに、本番ブランチの workflow が入力 `prs` を持たない | 古いテンプレートの写し | `ports.workflow_inputs()` | 止める（起動しない） | `release_stuck`。理由に `release-workflow.md` の移行の手順へのパス | 写しを置き換えて `release_stuck` を閉じると組み立て直す |
| `_start`・`_restart` | PR の照会の失敗 | GitHub の一時的な失敗 | `ports.pull` の `PortError` | 呼び出し元へ返す（何も書かない） | 耐久ワークフローの `errors`。続けば `give_up` | 次の観測で打ち直す |
| `_write_started` | 観測の後に進みか並びが変わった | 別の観測が先に書いた | 排他の中の読み直し | 何も書かずに `stale` を返す（これまでと同じ） | — | 次の観測で読み直す |
| `_reassemble` | 観測の後に進みか最新の世代が変わった | 別の観測が先に次の世代を書いた | 排他の中の読み直し | 何も書かず、起動もせずに `stale` を返す | — | 次の観測で読み直す |
| `_dispatch_merge` | 観測の後に起動の記録が変わった | 別の観測が先に同じ試行を記録した | 排他の中の読み直し | 何も書かず、起動も送らずに `stale` を返す | — | 次の観測で、先に書かれた起動の状態から続ける |
| `_withdraw` | ブランチを消せない | 人が積んだコミット・権限 | `cleanup_bump` | `release_leftover` を開いて `release_ready` を閉じる（却下と同じ） | `release_leftover` | 人がブランチを片付けて閉じる |
| `_start` | `bundle.kept` が空 | まとめたリクエストがすべて出し直し | `bundle_of` の結果 | `returned` だけを書いて開始の記録を書かない | レーンへ `returned` が届く | レーンが出し直すと次の組み立て |
| `_restart` | 照会し直しても動いた PR も古いリクエストも無い | 組み立てが別の理由で失敗した | `next_assembly` の `seen` | これまでどおり `_assembled_without_pr`（`release_stuck`） | `release_stuck` | 人が `release_stuck` を閉じると組み直す |
| `_settle_seen` | 照会の失敗 | GitHub の一時的な失敗 | 各ポートの `PortError` | 呼び出し元へ返す。`landing` は `unknown` にしない（観測ごと打ち直す） | 耐久ワークフローの `errors`。続けば `give_up_settle` が `release_waiting` を開く | 次の観測で打ち直す |
| `_dispatch_merge` | 起動の要求を GitHub が断る | 一時的な失敗・定義に無い入力 | `ports.dispatch` の `PortError` | 記録は書いてあるので止めない。起動未成立として `overdue` の後に打ち直す | 結果は `ok`。`detail` に断られたこと | `attempt` の上限まで打ち直す |
| `_dispatch_merge` | workflow のファイルを読めない | 一時的な失敗 | `ports.workflow_inputs` の `PortError` | 呼び出し元へ返す（記録も起動もしない） | 耐久ワークフローの `errors` | 次の観測で打ち直す |
| `advance_settle` | 実行が終わった後に上限に達した・証跡が古い・起動の後に除外のイベント・承認の対象の PR が反映の証跡無しに閉じられた | 人の判断が要る状態 | `next_settle` | 止める | `release_stuck`（`step` が `merge`）。中身は `_merge_stuck` の値だけ | 人が `release_stuck` を閉じると、起動の記録が無効になってマージを起動し直す（これまでと同じ） |
| `_recorded_results` | まとめの PR のバージョンを読めない | 入ったコミットの取得の失敗 | `ports.bundle_version` の `PortError` | 呼び出し元へ返す | 耐久ワークフローの `errors` | 次の観測で打ち直す |
| `_recorded_results` | バージョンが 1 行のリリースの識別子でない | 保存先の値の誤り | `table.release_answer_errors` | `PortError` で返す（これまでと同じ） | 同上 | 続けば `release_waiting` |

### 処理の手順

`next_settle` の判定表（上の行から順に当てる）。`moved` は I6 で HEAD が `heads` と違うリクエストの組、`landed` は `landing` の語、`run_state` は `dispatch_state` の起動の状態、`post_done` は後処理が済んだか、`closed` は承認の対象の PR が反映のコミット無しに閉じていること、`stale` は承認の対象の PR の今の HEAD が承認した HEAD（`recorded_head`）と違うことである。

本番へ入ったこと（反映）と、後処理（ベースブランチへ戻す PR・リリース記録など）が済んだことは、別々に判定する。これまでの CD は、ベースブランチへ戻す処理が失敗してもリリース記録を書く（`land.py` の `_land_production` は記録を戻す処理の前に書く）。そのため、記録の材料がそろったことだけでは後処理が済んだ証拠にならない。

| 条件 | 結果 |
| --- | --- |
| `release_ready` が開いていない | `done` |
| 次の 4 つをすべて満たす。(1) `answer` が無いか承認。(2) `moved` が空でない。(3) `landed` が `landed` でない。(4) 「起動の記録が無い」か「`landed` が `not_landed`」 | `withdraw` |
| `answer` が無い | `wait` |
| 次の 2 つをどちらも満たす。(1) 結果の無いリクエストがある。(2) 回答が却下である、または「`landed` が `landed` で、記録の材料がそろい、`post_done` が真」である | `record` |
| 結果の無いリクエストが無い | 承認なら `close`、却下なら `cleanup` |
| 承認の対象の PR が本番へ入らないまま開いていない（`unreachable`。人が閉じた・本番の外へマージされた）。起動の記録と識別子の有無によらない | `stuck`（組み直しを案内する。待ち続けると利用者に理由が届かずレーンが止まるため。PR 5319 の r1-5） |
| 起動の記録が無い | `merge`（PR が開いていないときは `wait`。本番へ入った PR の記録の材料を待つ） |
| `run_state` が `running` | `wait`（上限ちょうどの実行が反映した直後で、記録がまだ無い観測もここで待つ） |
| `landed` が `unknown` | `wait` |
| `landed` が `not_landed` で `stale` か `dequeued` か `closed` | `stuck` |
| `attempts` が `limit` 以上 | `stuck`（ここに来るのは、実行が終わり、反映か後処理が残ったときだけである） |
| 次の 2 つをどちらも満たす。(1) `landed` が `not_landed` である、または「`landed` が `landed` で、記録の材料か `post_done` が欠けている」。(2) `run_state` が `done` か `unsent` である | `merge`（打ち直し） |
| ほか | `wait` |

「記録の材料がそろった」は、版上げの PR ではリリース記録がそろったこと（これまでの `release_record`）、まとめの PR では PR が入ったコミットのバージョンを読めたことである（決定 5）。

`strict` の squash とは、設定のマージの方式 `branch_strategy.merge.method` が `strict`（マージの前に、PR の head が本番ブランチの先頭を含むことを求める方式）で、`merge.commit` が `squash` の設定である。この設定では、NDF が PR の変更を squash した 1 つのコミット（正規のコミット）を本番ブランチへ入れ、PR はマージ済みにせずに閉じる。この設計のまとめの PR の経路は `merge.commit` が `merge` の設定だけだが、`landing` は版上げの PR にも使うので、この設定も扱う。

`landing` の判定表（反映のコミットは、承認の対象の PR が本番ブランチへ入ったコミット。マージ済みならマージのコミット、`strict` の squash で閉じて入れたならその正規のコミット。設計書の I7）:

| PR | `queued` | 起動の状態 | `dequeued` | 結果 |
| --- | --- | --- | --- | --- |
| マージ済みで、反映のコミットがある | — | — | — | `landed` |
| 閉じていて、`strict` の squash で本番へ入れた正規のコミットがある（`record.closed_squash`） | — | — | — | `landed` |
| 閉じていて、上の証跡が無い（人が閉じた） | — | — | — | `not_landed`（`closed` が真。`next_settle` が止める） |
| 開いたまま | 偽 | `done` か `unsent` | 偽 | `not_landed` |
| 開いたまま | 偽 | `done` か `unsent` | 真 | `not_landed`（`next_settle` が `dequeued` で止める） |
| 開いたまま | 真 | — | — | `unknown` |
| 開いたまま | 偽 | `running` | — | `unknown` |
| 照会できなかった（None） | — | — | — | `unknown` |

`strict` の squash の行は、これまでの `_settle_seen` が PR の閉じた後に `release_record` で反映を確かめていた経路を引き継ぐ。`strict` の squash では、スプリントの PR を先に入れてからまとめるので、承認の対象の PR が閉じて終わる。マージ済みと同じに扱わないと、反映が済んでもレーンが結果を受け取れない。

`dequeued` は、上の 2・3 行目に当たる候補のときだけ `_settle_seen` が `ports.dequeued_after` で読む。ほかの行では None のまま渡す。

`verdict_of` の判定表（`path` は `bundled`・`merged_before`・`neither`、`reach` は次の各コミットが反映のコミットから辿れるか。`saved` は保存した HEAD（`heads`）、`current` は PR の今の HEAD）:

| `path` | `reach` | 結果と理由 |
| --- | --- | --- |
| `bundled` | `saved` が真・`current` が真 | `released` |
| `bundled` | `saved` が真・`current` が偽 | `returned`。理由に出したバージョンと `<保存した HEAD>..<今の HEAD>` |
| `bundled` | `saved` が偽 | `returned`。理由は「承認の対象の PR に入っていなかった」 |
| `merged_before` | — | `released` |
| `neither` | — | `returned`。理由は「承認の対象の PR に入っていなかった」 |

`path` は `_recorded_results` が決める。基準は組み立ての時点である。承認待ちの間に別途マージされた PR を、承認したリリースの結果にしないためである。

- 開始の記録の `prs` に番号があれば `bundled`
- 無くて、PR がマージ済みで、そのマージのコミット（squash・rebase では本番ブランチ上のコミット）が承認した HEAD（`release_ready` の `recorded_head`）から辿れれば `merged_before`。承認の対象の PR は組み立ての時点の本番ブランチの先頭から作るので、承認した HEAD から辿れるマージのコミットは、組み立ての前に本番ブランチにあった。承認した HEAD は反映のコミットの祖先なので、反映のコミットからも辿れる
- どちらでもなければ `neither`。承認待ちの間にマージされた PR のマージのコミットは、承認した HEAD から辿れないので、ここに入る

辿れるかは `ports.reaches(マージのコミット, 承認した HEAD)` で読む。却下の回答ではこれまでどおり全リクエストを `rejected` にし、`verdict_of` を呼ばない。

- 繰り返しの終わる条件: 打ち直しは `attempt` が `keep_decide.Policy.attempts` に達したら止まりにする。`restart` は残りのリクエストが減るか、照会し直して動いた PR が無ければ止まりになるので、同じ並びで回り続けない
- 計算量の注意: 質問の間の観測とマージの直前の照合は、`ports.pull_heads(まとめた PR の番号)` を 1 回だけ呼ぶ。要求の回数は `ceil(まとめた PR の数 / github.pull-heads-per-query)` で、リポジトリの開いた PR の数によらない。開始の記録に `prs` が無い世代では何も呼ばない（設計書の「進行中のまとめたリリース」）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RUNNING`・`DONE`・`UNSENT` | 定数（起動の状態の語） | `release_assemble.py` | `"running"`・`"done"`・`"unsent"` |
| `LANDED`・`NOT_LANDED`・`UNKNOWN` | 定数（本番へ入ったかの語。`release_stuck` の `landed` にも使う） | `release_assemble.py` | `"landed"`・`"not_landed"`・`"unknown"` |
| 起動の識別子 | 値の形 | `release_dispatched` の `dispatch` | `uuid.uuid4().hex`（32 桁の 16 進数）。起動ごとに `ports.new_dispatch()` が作る。`release_ready` のキーと `attempt` からは作らない（`release_stuck` を閉じて `attempt` が 1 に戻っても、前の起動と重ならない） |
| 打ち直しの上限 | 設定値 | `keep_decide.Policy.attempts`（既存） | 既存の値を使い、新しい閾値は足さない |
| `heads` | リクエストの中身 | `lane-release` の中身（`gate/release.py` が書く） | PR の番号の文字列 → 40 桁の SHA |
| `prs` | 開始の記録の中身 | `release_assembly_started` | `<番号>@<SHA>` の並び。この版からは空でも必ずキーを書く。キーの無い記録は、この版より前に書かれた世代 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 耐久ワークフローの観測と、レーンの出し直し（`gate/release.py`） | 計画の記録のリクエスト | 書き込みはどちらも `lane.lock_plan` の中で読み直してから行う（既存の `_settling`・`_write_started` と同じ） | `_return_requests` は結果の無いリクエストにだけ書く。同じ観測を打ち直しても重ねない |
| 同じ状態を見た 2 つの観測（再開や観測の重複） | `release_ready` の起動の記録 | `_dispatch_merge` が `lane.lock_plan` の中で、起動の記録が観測のときと同じことを確かめてから書く。書けた処理だけが起動を送る | 同じ試行の CD を 2 回起動しない。後の観測は `stale` で終わり、次の観測で先の起動の状態から続ける |
| マージの打ち直しと、遅れて現れた前の起動の実行 | 承認の対象の PR とマージキュー | 排他は取らない。どちらも承認した同じ HEAD をキューへ入れ、後の方は PR がキューにあるかマージ済みであることを見て終わる（設計書の決定 6 の 2） | 起動の記録を送る前に書くので、送った後に落ちても次の観測が起動の状態から続ける |
| `_withdraw` と利用者の回答 | `release_ready` | `_settling` の排他の中で開いていることを確かめてから閉じる | 回答が先に記録されていれば、次の観測で承認の後の I6 として同じ扱いになる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_merge_stuck` | `prs`・`landed`・`dequeued`・`run_url`・`attempts`・理由 | 進捗記録（`release_stuck`） | 実行のログの文・ジョブとステップの名前（決定 6） |
| `_return_requests` | `result: returned`・理由（PR の番号と両方の SHA、またはコミットの範囲） | 進捗記録（`release_recorded`）とレーンの回答 | — |
| `_dispatch_merge` | `dispatch`・`attempt` | 進捗記録（`release_dispatched`） | — |
| `_dispatch_merge` | 起動の要求を断られたこと | `log.warning` | 応答の本文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `merge_run_matches` | `approval_decide.dispatch_of` | `grep -rn "ndf merge pr=" src/ndf` | 使えない。承認の ID を数字で必須にするが、耐久ワークフローの起動では `approval=` が空になる |
| `dispatch_state` | `bump_owner`・`_settle_seen` の `runs_done`・`unlisted` | 同ファイルの読み | `dispatch` の無い記録の行は、これまでの `runs_done`・`unlisted` と同じ式を中で使う |
| `landing` | `github_merge.dequeue_decision` | `grep -n "def " adapters/github_merge.py` | 使えない。キューから外す前の照会の判定で、本番へ入ったかの 3 分類を持たない |
| `verdict_of` | 無し（新しい判定） | `grep -rn "released\|returned" src/ndf/progress/plan/*.py` | 新設する |
| `Bundle`・`bundle_of`・`_pulls_of` | `Ports.pull` | 同ファイルの読み | `_pulls_of` が中で使う。`Bundle` は判断の結果を運ぶ型で、近い既存の型は無い |
| `_recorded_results` | `_recorded_result`・`table.released_where`・`table.release_answer_errors` | 同ファイルの読み | `_recorded_result` を置き換え、残りの 2 つは中で使う |
| `_return_requests` | `_record`・`lane.record_answer`・`table.answered_row` | 同ファイルの読み | 中で同じ部品を使う |
| `_restart`・`_reassemble`・`_append_generation` | `_write_started`・`_dispatch` | 同ファイルの読み | `_restart` は `_write_started` を呼ばない（進みが `none` でないと `stale` を返し、次の世代の開始の記録が書かれないため）。`_write_started` から、`returned` の書き込みと開始の記録の追記を `_append_generation` に切り出し、`_write_started` と `_reassemble` が、それぞれの進みの確かめの後に呼ぶ。起動は `_dispatch` を使う |
| `_withdraw` | `cleanup_bump`・`_finish_release` | 同ファイルの読み | 中で使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `bundle_of` | 開いていて HEAD が同じ PR は `prs`、マージ済みは外れる | すべてマージ済み（`prs` が空。受け入れ条件 9） | HEAD が違う・`heads` が無く未マージ |
| `_start` | 照会は PR ごとに 1 回で、`prs` を付けて起動する | すべて `returned` | `trunk` でない設定で未マージ・squash で未マージ・workflow に `prs` が無い（どれも `release_stuck` で、`prs` を送らない）。HEAD が動いても `release_stuck` を開かない（I2） |
| `_restart` | 組み立ての実行が PR を作らずに終わり、動いた PR があれば `returned` を書いて次の世代で起動し直す | 残りが空 | 古い世代で「変化が無い」で終わったら、未マージの PR を持つリクエストへ `returned`。`_write_started` を通すと次の世代が書かれずに落ちる |
| `_dispatch` | — | 開始の記録の `prs` が空のリスト（キーはある）なら、`prs` を付けずに起動する | `prs` のキーを持たない未起動の世代を受けると、照会して `returned` と `prs` 付きの次の世代を書いてから起動する。そのまま起動すると落ちる |
| `_reassemble` | `returned` と次の世代の開始の記録が同じトランザクションで書かれる | — | 観測の後に別の観測が次の世代を書いていれば、何も書かずに `stale` |
| `dispatch_state` | 6 つの組み合わせ（`dispatch` の有無 × 3 つの状態）。`post_done` は、結び付けた実行が `success` で終わったときだけ真 | `overdue` の境 | `dispatch` の無い記録で別の起動の実行が混ざっても `running` を `done` と読まない。実行が `failure` で終わったのに `post_done` を真にすると落ちる |
| `merge_run_matches` | `approval=` が空でも数字でも合う | — | `pr` か `dispatch` が 1 字違えば偽 |
| `_settle_seen`（実行の結び付け） | `name`（workflow の名前）と `display_title`（`run-name`）が違う応答で、`display_title` で実行を選ぶ | — | `name` で照らすと実行が見つからずに落ちる |
| `landing` | 判定表の 8 行 | — | 照会の失敗で `unknown` |
| `_settle_seen` | 除外のイベントは `not_landed` の候補のときだけ読む | 起動の時刻より前の除外 | 候補でない観測で読むと落ちる |
| `next_settle` | 判定表の各行。`landed` で記録の材料がそろい、実行が `failure`（戻す処理の失敗）で終わったら、`record` でなく `merge` を打ち直す | `attempts` が `limit` と等しく、`run_state` が `running`（`wait`）と `done`（`stuck`） | `unknown` で打ち直すか止まると落ちる。回答の前に `merge` を返すと落ちる（I3）。上限ちょうどの実行が動いている間に `stuck` を返すと落ちる。反映済みで後処理が失敗したのに `record` を返すと落ちる |
| `_withdraw` | 質問の間とマージの直前に HEAD が動けば、PR を閉じて `returned` を書き `release_ready` を閉じる | 世代に `prs` が無ければ照らさない | `release_stuck` を開くと落ちる |
| `_dispatch_merge` | 記録を書いてから起動し、`dispatch` を渡す。2 回の起動の識別子が違う | 入力 `dispatch` の無い workflow では付けない。`release_stuck` を閉じて `attempt` が 1 に戻っても、識別子は前の起動と違う | 起動の失敗ですぐ `release_stuck` を開くと落ちる。同じ起動の記録を見た 2 つの観測が続けて呼ぶと、記録と起動が 1 つずつになる（2 つ送ると落ちる） |
| `_merge_stuck` | 中身に 5 つの値だけが載る | — | 名前の合わない実行の URL を載せると落ちる |
| `verdict_of` | 判定表の 5 行 | — | squash でマージ済みの PR を `returned` にすると落ちる |
| `_recorded_results` | まとめの PR では `release` を書かず、代表の単位のバージョンを書く。組み立ての前に squash でマージ済みの PR は `merged_before` で `released` | — | 反映のコミットの後に入った HEAD を `released` にすると落ちる。承認待ちの間に別途マージされた PR（`prs` に無く、マージのコミットが承認した HEAD から辿れない）を `released` にすると落ちる |
| `run_decide._release_act`（`test_plan_run_release.py`） | 進みが `ready` で `Settle` を出す | — | — |

## 組み立ての外部呼び出し（release_ports.py）

満たす決定: 決定 3・5・6、受け入れ条件 7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_Real.cd_runs` | `release_ports.py` | 変更 | シグネチャは変えない | 返す項目に実行の表示名（`display_title`）と URL（`html_url`）を足す。実行を結び付けるのは `display_title` で、`name`（workflow の名前）は使わない。既存の `approval_decide.RunFacts` が `run-name` を `display_title` から読むのと同じ読み方である |
| `_Real.open_bump` | `release_ports.py` | 変更 | シグネチャは変えない | まとめの PR のブランチも見つけ、上げたかどうか（`bumped`）を足す |
| `_Real.pull` | `release_ports.py` | 変更 | シグネチャは変えない | 返す項目に `merge_commit`（`Pull.merge_sha`。無ければ None）・`base`・`landing_commit` を足す。`landing_commit` は、マージ済みならマージのコミット、閉じていて `record.closed_squash` が正規のコミットを返せばそのコミット、ほかは None |
| `_Real.pull_heads` | `release_ports.py` | 新設 | `def pull_heads(self, numbers: Sequence[int]) -> dict[int, Optional[dict[str, Any]]]` | 渡した PR だけの状態（`state`・`merged`・`head`・`merge_commit`・`base`）を、GraphQL の別名を並べた照会でまとめて返す。存在しない PR は None |
| `_Real.new_dispatch` | `release_ports.py` | 新設 | `def new_dispatch(self) -> str` | 起動の識別子（`uuid.uuid4().hex`）を作る。テストで決まった値を差し込めるようにポートにする |
| `_Real.in_queue` | `release_ports.py` | 新設 | `def in_queue(self, number: int) -> bool` | PR がマージキューに入っているか（GraphQL の `isInMergeQueue`） |
| `_Real.dequeued_after` | `release_ports.py` | 新設 | `def dequeued_after(self, number: int, at: str) -> bool` | 時刻 `at` より後の `RemovedFromMergeQueueEvent` があるか |
| `_Real.reaches` | `release_ports.py` | 新設 | `def reaches(self, commit: str, landing: str) -> bool` | `commit` が `landing` から辿れるか |
| `_Real.workflow_inputs` | `release_ports.py` | 新設 | `def workflow_inputs(self) -> frozenset[str]` | 本番ブランチの先頭の CD の workflow の、`workflow_dispatch` の入力の名前 |
| `_Real.bundle_version` | `release_ports.py` | 新設 | `def bundle_version(self, number: int) -> Optional[dict[str, Any]]` | 入ったまとめの PR の反映のコミットで、代表の単位のバージョンを読む。入っていなければ None |
| `_Real.now` | `release_ports.py` | 新設 | `def now(self) -> str` | 手元の時計の今（`_now`）。起動の記録を送る前に書くために使う |
| `real_ports` | `release_ports.py` | 変更 | シグネチャは変えない | 足したポートを `Ports` へ渡す |

- `workflow_inputs`
  - 副作用: GitHub の REST（`contents/<release.cd.workflow>?ref=<本番ブランチ>`）1 回。YAML を `yaml.safe_load` で読み、`on`（YAML 1.1 で真偽値に読まれる `True` のキーも見る）の `workflow_dispatch.inputs` のキーを返す
- `bundle_version`
  - 副作用: PR の照会 1 回・反映のコミットの取得（`git fetch <remote> <SHA>`）1 回。保存先は設定のバージョンの保存先（`branch_strategy.release.version_store`）から作り、代表の単位は `assemble.branch_unit_name` で選ぶ
- `dequeued_after`
  - 副作用: GraphQL の `timelineItems(itemTypes: [REMOVED_FROM_MERGE_QUEUE_EVENT], last: 20)` を 1 回
- `pull_heads`
  - 副作用: GraphQL の照会を `ceil(len(numbers) / github.pull-heads-per-query)` 回。1 回の照会は `repository` の下に `p<番号>: pullRequest(number: <番号>) { state merged headRefOid mergeCommit { oid } baseRefName isCrossRepository }` を並べる
  - 上限 `github.pull-heads-per-query`（既定 50）は、`hub.pages` のページ数の上限（`github.list-pages`）と同じく `plugins/ndf/contracts/limits/github.pull-heads-per-query.json` の `count` に置き、`limits.value` で読む
  - `pull` を呼ばないので、`landing_commit` は持たない。I6 の照合（HEAD と、閉じた・マージ済みの区別）だけに使う

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| 足したすべてのポート | GitHub の照会の失敗 | 一時的な失敗・権限 | `_github_failure` | `PortError` で呼び出し元へ返す | 耐久ワークフローの `errors` | 次の観測で打ち直す |
| `workflow_inputs` | ファイルが無い・YAML として読めない | 設定の誤り | `yaml.YAMLError`・HTTP 404 | `PortError` で返す | 同上。続けば `release_waiting` か `release_stuck` | 設定を直せば進む |
| `bundle_version` | 保存先にバージョンが無い | 保存先の設定の誤り | 保存先の `read` が None | `PortError` で返す | 同上 | 設定を直せば進む |
| `reaches` | 比べるコミットが GitHub に無い（HTTP 404） | 消されたブランチだけにあったコミット | `hub.compare_contains` | 偽を返す（辿れない） | `verdict_of` が `returned` にする | レーンが出し直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `pull_heads` | `open_bump` の一覧（`hub.pages`）・`Ports.pull` | 同ファイルの読み | どちらも使わない。`hub.pages` は本番ブランチ宛ての開いた PR を全件ページ単位で読むので、要求の回数がリポジトリの開いた PR の数に比例する。`Ports.pull` を PR ごとに呼ぶと、まとめた PR の数だけ要求が要る。別名を並べた GraphQL の照会は、照合する PR だけを読み、上限までは 1 回で済む。照会の窓口（`hub.graphql`）は使う |
| `new_dispatch` | 無し | `grep -rn "uuid" src/ndf/progress/plan` | 新設する |
| `in_queue` | `github_merge.IN_MERGE_QUEUE_QUERY` | `grep -n "IN_MERGE_QUEUE_QUERY" adapters/github_merge.py` | 使う |
| `dequeued_after` | 無し | `grep -rn "REMOVED_FROM_MERGE_QUEUE" src/ndf` で 0 件 | 新設する |
| `reaches` | `GitHub.compare_contains` | `grep -n "def compare_contains" adapters/github.py` | 使う（`compare_contains(commit, landing)`） |
| `workflow_inputs` | `release_config` の設定の読み | `grep -rn "contents/" src/ndf/core/release_config.py` | 照会の窓口だけを使う。workflow の YAML を読む関数は無いので新設する |
| `bundle_version` | `landed_record`（`release-steps records --landed`） | 同ファイルの読み | 使えない。リリース記録を読む処理で、まとめの PR は記録を持たない |
| `now` | `_now` | 同ファイルの読み | 中で呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `open_bump` | まとめの PR を見つけ `bumped` が偽 | 版上げの PR とまとめの PR が両方開いている（番号の小さい方） | フォークの PR は見つけない |
| `pull_heads` | まとめた PR が 3 本で、要求が 1 回。開いた PR が多いリポジトリでも要求の回数が変わらない | 上限ちょうどで 1 回、上限 + 1 本で 2 回。存在しない PR は None | 照会の失敗で `PortError` |
| `pull` | 閉じた `strict` の squash の PR で `landing_commit` が正規のコミット | 人が閉じた PR で `landing_commit` が None | — |
| `workflow_inputs` | `on` が `True` のキーで読まれても入力を返す | 入力が無い workflow は空 | 読めない YAML で `PortError` |
| `dequeued_after` | 起動の時刻より後のイベントで真 | 同じ時刻 | 照会の失敗で `PortError` |
| `bundle_version` | 反映のコミットの代表の単位のバージョン | 単位が 1 つ | 開いたままなら None |
| `cd_runs` | `display_title`・`html_url`・`conclusion` を返す | — | — |

## レーンのリリースのリクエスト（gate/release.py）

満たす決定: 決定 3、受け入れ条件 5、不変条件 I2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_request_fields` | `gate/release.py` | 変更 | シグネチャは変えない | `q.pr` と提示した対象の HEAD（`q.target.head`）がそろえば、`heads` に `{str(q.pr): q.target.head}` を足す |
| `_live_request` | `gate/release.py` | 新設 | `def _live_request(conn: Any, q: Question) -> Optional[tuple[str, str, Optional[lane.Request]]]` | `asking.release_request_of` と同じ組を返す。リクエストは、同じ ID のリクエストのうち記録の順で最後のものを選ぶ。ただし、閉じていて結果が `returned` のものは飛ばす（今の試行のリクエスト） |
| `_record_and_send` | `gate/release.py` | 変更 | シグネチャは変えない | 既にあるリクエストを `_live_request` で探す（`returned` の後は新しいリクエストを開く） |
| `_organizer_reply` | `gate/release.py` | 変更 | シグネチャは変えない | リクエストを `release_request_of` でなく `_live_request` で探し、その記録を回答として返す。結果が `returned` の記録も返す |
| `_reissue` | `gate/release.py` | 新設 | `def _reissue(st: store.Store, q: Question, env: Mapping[str, str]) -> Optional[dict[str, Any]]` | `returned` を受けたリクエストを閉じ、今の提示の HEAD で新しいリクエストを開く |
| `take_reply` | `gate/release.py` | 変更 | シグネチャは変えない | 回答が `returned` なら承認ゲートへ回答を書かずに `_reissue` を呼ぶ |

- `_request_fields` の HEAD は、ゲートが提示のときに照会して固定した対象（`read_presented`）の HEAD である。これまでも、提示の後に PR の HEAD が動けば、ゲートが資料を出し直して新しいリクエストの ID を作る（`_close_earlier`）。そのため、リクエストの `heads` は常に提示した HEAD と一致する
- 発行（`_record_and_send`）と回答の読み（`_organizer_reply`）は、同じ `_live_request` で今の試行のリクエストを探す。これまでの `asking.plan_request` は同じ ID の最初のリクエストを返すので、提示の HEAD が変わらずに同じ ID で出し直すと（旧テンプレートからの移行など）、閉じた `returned` の記録を読み続け、新しいリクエストへの `released` を受け取れない
- 閉じた `returned` のリクエストは `_live_request` が飛ばすので、`take_reply` が同じ `returned` を 2 回処理することは無い
- `_reissue`
  - 事前条件: 計画のステートマシンのレーン（外のオーガナイザーのファイルでは `returned` を書かない）
  - 副作用: 計画の記録へ `request_closed` と `request_opened` を同じトランザクションで追記する。`requests.record_issued` で発行を記録する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_request_fields` | 提示した対象の HEAD が無い | 提示の前の古い記録 | `q.target.head` が None | `heads` を書かない（耐久ワークフローは「`heads` の無いリクエスト」として扱う） | — | ゲートが出し直せば書かれる |
| `_reissue` | 計画の記録へ書けない | DB の一時的な失敗 | `store.Conflict` など | 呼び出し元へ返す（既存の `request_release` と同じ） | ゲートの観測の警告 | 次の観測で打ち直す。閉じる記録と開く記録は同じトランザクションなので、落ちればどちらも書かれず、同じ `returned` をもう一度読む |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_live_request` | `asking.release_request_of`・`asking.plan_request` | `grep -n "def release_request_of\|def plan_request" progress/gate/asking.py` | 使えない。同じ ID の最初のリクエストを返し、`returned` の後の新しいリクエストを見ない。行の探し方（`lane.sprint_row`）は中で使う。`_organizer_reply` もこれまでの `release_request_of` をやめて `_live_request` を使い、発行と回答の読みで探し方を 1 つにする |
| `_reissue` | `_record_and_send`・`_open_request` | 同ファイルの読み | 古いリクエストを閉じた後は `_record_and_send` を呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_request_fields` | `heads` に PR の番号と提示の HEAD | PR が無い質問（`heads` を書かない） | — |
| `take_reply` | `returned` で承認ゲートへ回答を書かず、新しいリクエストを開く。提示の HEAD が変わらず同じ ID で出し直した後、新しいリクエストへの `released` を受け取ってゲートが閉じる | 2 回続けて `returned` | 外のオーガナイザーの下では `returned` を読まない。閉じた `returned` を読み続けて出し直しを繰り返すと落ちる |
| `_live_request` | 閉じた `returned` のリクエストを飛ばして、同じ ID の後のリクエストを返す | 同じ ID のリクエストが 1 つだけ。閉じた `released` のリクエストは飛ばさない | — |

## このリポジトリの CD の workflow（release-cd.yml）

満たす決定: 決定 6、受け入れ条件 8

| 変える所 | 変えた後 |
| --- | --- |
| `workflow_dispatch.inputs` | `prs`（`required: false`・`type: string`・既定は空）と `dispatch`（`required: false`・`type: string`・既定は空）を足す |
| `run-name` | `step` が `merge` のとき `ndf merge pr=<pr> approval= dispatch=<dispatch>`、ほかは今の `Release CD (<イベント> <step>)` |
| job `assemble` | 環境変数 `PRS: ${{ inputs.prs }}` を足し、空でなければ `release-steps assemble` に `--prs $PRS` を付ける |

`approval=` は空のまま出す。このリポジトリの workflow は入力 `approval` を持たない（設計書の「構成要素」）。

### 単体テストの観点

| 対象 | 正常 | 異常 |
| --- | --- | --- |
| `release-cd.yml`（`tests/domains/release/test_release_cd.py`） | 入力に `prs`・`dispatch` があり、`run-name` が `merge_run_matches` に合う形になる | — |

## 再利用可能なワークフロー（ndf-release-reusable.yml）

満たす決定: 決定 1、受け入れ条件 1・9

| 変える所 | 変えた後 |
| --- | --- |
| `workflow_call.inputs` | `prs`（`required: false`・`type: string`・既定は空）を足す |
| job `assemble` | 環境変数 `PRS: ${{ inputs.prs }}` を足し、空でなければ `release-steps assemble` に `--prs $PRS` を付ける |

テンプレート `ndf-release.yml` は `with.prs: ${{ inputs.prs }}` で渡す（「CD の workflow の組み立て」）。

## リリースの手順書（release-workflow.md）

満たす決定: 決定 1（設計書の「CD の workflow の移行」の手順 2）

「テンプレートの置き方」に、入力 `prs` を持たない写しの見分け方（`workflow_dispatch.inputs` に `prs` が無い）と、今のテンプレートで置き換えて `NDF_TAG`・本番ブランチの名前・秘密の名前を書き直す手順を足す。耐久ワークフローが `release_stuck` の理由に載せるのは、この節のパスである。

## 並列開発の手順書（parallel.md）

満たす決定: 決定 1・4・5

「まとめたリリース」に次の 3 つを書き足す。

- 組み立ては、まとめたスプリントの PR のうち main に入っていないものを main の先頭へ入れてから版上げの PR を作る。利用者の承認は 1 回で、承認の対象の PR が入るとスプリントの PR もマージ済みになる
- どの PR もバージョンを上げないときは、まとめの PR（`release/bundle-<番号>-<番号>`）を作る。タグと GitHub Release は作られない
- レーンがリクエストを出した後にスプリントの PR へコミットを積むと、耐久ワークフローが `returned` で出し直させる
