# #5119 の詳細設計: まとめたリリースで、main に入っていないスプリントの PR も 1 回の承認で出す

設計書 [issue-5119-design.md](./issue-5119-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、設計書に畳まずに別ファイルにした。読み手は実装する人とコードレビュー担当で、構成要素ごとに引いて読む。

決定・不変条件（I1〜I7）・受け入れ条件の番号は、設計書と要求仕様書（[issue-5119-requirements.md](./issue-5119-requirements.md)）の番号を指す。

## 地図

パッケージ・モジュール構成（触るファイルだけ。新設のファイルは無い）:

```text
.github/workflows/
├── release-cd.yml                     # このリポジトリの CD の workflow
└── ndf-release-reusable.yml           # 利用先が呼ぶ再利用可能なワークフロー
plugins/ndf/
├── contracts/schemas/result.schema.json
├── skills/
│   ├── release/assets/workflows/ndf-release.yml
│   ├── release/references/release-workflow.md
│   └── development-workflow/references/parallel.md
└── src/ndf/
    ├── domains/release/
    │   ├── cli.py                     # release-steps assemble・merge
    │   ├── assemble.py                # 組み立て
    │   ├── units.py                   # ブランチや PR を入れるマージ
    │   ├── names_decide.py            # ブランチ名の書式
    │   ├── included_decide.py         # 件名から含む PR を読む
    │   └── gather.py                  # 範囲の含む PR を数える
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
| `plugins/ndf/contracts/schemas/result.schema.json` | 変更 | `release-steps assemble` の結果の `outputs` に `bumped`・`bundled`・`moved` を足す | — | JSON スキーマ | `outputs.properties` |
| `plugins/ndf/src/ndf/domains/release/cli.py` | 変更 | `--prs` を受けて組み立てへ渡し、結果の出力とマージの記録の要否を決める | `assemble.py`・`names_decide.py` | モジュール | `_pin_arg`（新設）・`_target_args`・`_target`・`cmd_assemble`・`assembled`・`cmd_merge`（変更） |
| `plugins/ndf/src/ndf/domains/release/assemble.py` | 変更 | まとめたスプリントの PR を本番ブランチの先頭へ入れてから計画し、版上げの PR かまとめの PR を作る | `units.py`・`gather.py`・`names_decide.py`・`included_decide.py` | モジュール | `PullPin`・`HeadsMoved`・`branch_unit_name`・`_pull_pins`・`_require_contains`（新設）・`Target`・`Built`・`_select_branch_unit`・`_bumps_of`・`open_releases`・`assemble`・`_build`（変更） |
| `plugins/ndf/src/ndf/domains/release/units.py` | 変更 | 入れる単位ごとに件名を持てるようにする | `included_decide.py` | モジュール | `Pins`・`_merge_unit`・`build`（変更） |
| `plugins/ndf/src/ndf/domains/release/names_decide.py` | 変更 | まとめの PR のブランチ名を組み、読み分ける | — | モジュール | `bundle_branch`・`bundle_numbers`・`NameFormats.is_assembled_branch`（新設） |
| `plugins/ndf/src/ndf/domains/release/included_decide.py` | 変更 | GitHub のマージコミットの件名とまとめの PR の題を 1 か所に持つ | — | モジュール | `PULL_MERGE_SUBJECT`・`BUNDLE_TITLE`（定数を新設）・`is_assembled_merge`（新設） |
| `plugins/ndf/src/ndf/domains/release/gather.py` | 変更 | first-parent で版上げの PR とまとめの PR のマージに当たったら、中の PR を数える | `included_decide.py`・`names_decide.py` | モジュール | `included_commits`（変更） |
| `plugins/ndf/src/ndf/progress/plan/run_acts.py` | 変更 | 進みが `ready`（承認の質問を出している間）のときも、承認の後の処理（`Settle`）を出すようにする | — | モジュール | `SETTLE_PHASES`（定数を変更） |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | 変更 | `_release_act` の説明を、`ready` でも `Settle` を出す振る舞いに合わせる | `run_acts.py` | モジュール | `_release_act`（説明の文だけ） |
| `plugins/ndf/src/ndf/progress/plan/release_assemble.py` | 変更 | まとめる PR と HEAD を集めて組み立てを起動し、HEAD の照合・マージの打ち直し・リクエストごとの結果を決める | `release_ports.py`（`Ports` 経由）・`run_acts.py` | モジュール | `Bundle`・`bundle_of`・`merge_run_matches`・`dispatch_state`・`landing`・`verdict_of`・`_pulls_of`・`_return_requests`・`_restart`・`_withdraw`・`_recorded_results`（新設）・`Ports`・`phase`・`next_assembly`・`next_settle`・`_write_started`・`_dispatch`・`_start`・`_assembling_seen`・`advance_assembly`・`_merge_stuck`・`_dispatch_merge`・`_record`・`_settle_seen`・`advance_settle`（変更）・`_recorded_result`（削除。`_recorded_results` へ置き換える） |
| `plugins/ndf/src/ndf/progress/plan/release_ports.py` | 変更 | 起動の入力に `prs`・`dispatch` を載せ、PR・マージキュー・workflow の定義・コミットの祖先の関係を読む | `names_decide.py`・`assemble.py`・GitHub の窓口 | `_Real` | `open_pulls`・`in_queue`・`dequeued_after`・`reaches`・`workflow_inputs`・`bundle_version`・`now`（新設）・`cd_runs`・`open_bump`・`pull`・`real_ports`（変更） |
| `plugins/ndf/src/ndf/progress/gate/release.py` | 変更 | リクエストに HEAD を保存し、`returned` を受けたら新しい HEAD で出し直す | `progress.plan`・`gate.asking` | モジュール | `_live_request`・`_reissue`（新設）・`_request_fields`・`_record_and_send`・`_organizer_reply`・`take_reply`（変更） |
| `plugins/ndf/skills/release/references/release-workflow.md` | 変更 | 写し済みのテンプレートに `prs` を足す移行の手順を書き足す | — | 文書 | — |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 変更 | 「まとめたリリース」に、スプリントの PR を入れて組むことと、まとめの PR を書き足す | — | 文書 | — |

テストは次のファイルに足す。

- `plugins/ndf/tests/domains/release/` の `test_release_assemble.py`・`test_release_materials.py`・`test_release_names.py`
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
  - 事後条件: 返す `Pins.production` は取得した本番ブランチの先頭、`Pins.units` は渡した順の `(f"#{番号}", 固定した HEAD, 件名)`。マージ済みの PR は並びに入らない。件名は `included_decide.PULL_MERGE_SUBJECT`（所有者は `hub.repo` の所有者、ブランチは PR の `head_ref`）
  - 副作用: PR ごとに GitHub の照会 1 回（`hub.pull`）。`git fetch <remote> refs/pull/<番号>/head` を PR ごとに 1 回
- `_build`
  - 事後条件: まとめの PR では、PR の head がスプリントの PR を入れた最後のマージコミットで、題は `included_decide.BUNDLE_TITLE`、`Built.version` は None
  - 副作用: 版上げのコミットか、まとめのブランチの push（これまでと同じ 1 回）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_pull_pins` | PR が開いていない（閉じた・マージされずに閉じた） | レーンの外で PR が閉じられた | `hub.pull` の `state` | 止める（`AssembleError`） | `stopped`（`precondition`）。終了コードは結果の `status` に従う | 何も作らない。耐久ワークフローが照会し直して扱う |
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
| `assemble` | 範囲の種類が `units`（リリース方式が `release_branch`） | これまでどおり `units.pin` で固定する。`target.prs` が渡されたら `AssembleError` で止める（`release_branch` はまとめたリリースの組み立ての対象外） |
| `assemble` | 範囲の種類が `trunk` で `target.prs` が空 | これまでどおり本番ブランチの先頭で組む |
| `assemble` | 範囲の種類が `trunk` で `target.prs` がある | `_pull_pins` で固定し、本番ブランチの先頭から作る作業場所で `units.build` を流してから組む |
| `_build` | 計画に上げる単位がある | `branch_unit_name` で選んだ単位の次のバージョンでリリースブランチを名付け、版上げのコミットを足す |
| `_build` | 計画が空で、入れた PR がある | `names_decide.bundle_branch(入れた PR の番号)` で名付け、`_write`・`_commit` を流さない |
| `_bumps_of` | `materials --pr` から呼ばれて `pull` があり、`pull.head_ref` がまとめの PR のブランチ | 空の計画 |
| `_bumps_of` | `pull` が無く、`target.prs` があり、`_plan` が `NothingToRelease` を投げ、範囲に入れた PR がある | 空の計画 |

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
| `_pull_pins` | 渡した順に件名付きで固定する | PR が 1 本 | 閉じた・宛先が違う・フォーク・HEAD が違う（`moved` に番号と両方の SHA）・取得の失敗 |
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

## マージの出力（cli.py の cmd_merge）

満たす決定: 決定 4・5、受け入れ条件 3・7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cmd_merge` | `cli.py` | 変更 | シグネチャは変えない | `outputs.records` を、まとめの PR（`names_decide.bundle_numbers(pull.head_ref)` が None でない）では偽にする |

公開（`tagging.publish`）はこれまでも新しいバージョンの無いコミットを飛ばすので、まとめの PR が入っても `tagging.py` は変えない。

### 単体テストの観点

| 関数 | 正常 | 異常 |
| --- | --- | --- |
| `cmd_merge` | 版上げの PR では `records` が真、まとめの PR では偽 | — |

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
| `merge_run_matches` | `release_assemble.py` | 新設 | `def merge_run_matches(name: str, pr: int, dispatch: str) -> bool` | 実行の名前が `ndf merge pr=<pr> approval=<数字か空> dispatch=<dispatch>` に合うか |
| `dispatch_state` | `release_assemble.py` | 新設 | `def dispatch_state(dispatched: Mapping[str, Any], runs: Sequence[Mapping[str, Any]], pr: int, overdue: bool) -> tuple[str, Optional[str]]` | 決定 6 の 2 の表で起動の状態（`running`・`done`・`unsent`）と、結び付けた実行の URL を決める |
| `landing` | `release_assemble.py` | 新設 | `def landing(pull: Optional[Mapping[str, Any]], state: str, queued: Optional[bool], dequeued: Optional[bool]) -> str` | 本番へ入ったかを `landed`・`not_landed`・`unknown` に分ける |
| `verdict_of` | `release_assemble.py` | 新設 | `def verdict_of(path: str, reach: Mapping[str, Optional[bool]]) -> tuple[str, Optional[str]]` | I7 の「記録の前の判定」の 2 つの表で、リクエストの結果（`released`・`returned`）と `returned` の理由を決める |
| `phase` | `release_assemble.py` | 変更 | シグネチャは変えない | 開始の記録の並びのリクエストがすべて結果を持てば、その世代を組み立て中と見なさない |
| `next_assembly` | `release_assemble.py` | 変更 | シグネチャは変えない | 組み立ての実行が PR を作らずに終わった後、`seen` の `moved` があれば `restart` を返す。`moved` は、動いた PR か、入らなかった古いリクエストがあることを表す |
| `next_settle` | `release_assemble.py` | 変更 | シグネチャは変えない | `seen` に `moved`・`landed`（3 つの語）・`dequeued`・`stale`・`attempts`・`limit` を足し、`withdraw` と打ち直しを決める |
| `Ports` | `release_assemble.py` | 変更 | フィールド `open_pulls`・`in_queue`・`dequeued_after`・`reaches`・`workflow_inputs`・`bundle_version`・`now` を足す | 外を呼ぶポートを足す（中身は「組み立ての外部呼び出し」） |
| `_pulls_of` | `release_assemble.py` | 新設 | `def _pulls_of(requests: Mapping[str, lane.Request], batch: Sequence[str], ports: Ports) -> dict[int, Optional[Mapping[str, Any]]]` | まとめたリクエストのスプリントの PR を、PR ごとに 1 回だけ照会する |
| `_return_requests` | `release_assemble.py` | 新設 | `def _return_requests(conn: Any, plan_id: str, view: lane.PlanView, rows: lane.Lanes, returned: Mapping[str, str]) -> None` | リクエストごとに `release_recorded`（`result` が `returned`・`reason`）を書き、レーンの行へ回答 `returned` を載せる |
| `_write_started` | `release_assemble.py` | 変更 | `def _write_started(spec: Mapping[str, Any], batch: list[str], after: int, bundle: Bundle) -> Optional[dict[str, Any]]` | 同じ排他の中で `bundle.returned` を書き、`bundle.kept` を並びに、`bundle.prs` を中身の `prs` に持つ開始の記録を書く |
| `_dispatch` | `release_assemble.py` | 変更 | シグネチャは変えない | 開始の記録の `prs` が空でなければ、起動の入力 `prs` に空白でつないで載せる |
| `_start` | `release_assemble.py` | 変更 | シグネチャは変えない | 起動の前に PR を照会して `bundle_of` で分け、移行の確かめ（マージ方式・workflow の入力）を通してから開始の記録を書いて起動する |
| `_restart` | `release_assemble.py` | 新設 | `def _restart(spec: Mapping[str, Any], started: Mapping[str, Any], ports: Ports) -> dict[str, Any]` | 組み立ての実行が PR を作らずに終わった世代で、照会し直した結果の `returned` を書き、残りがあれば次の世代の開始の記録を書いて起動する |
| `_assembling_seen` | `release_assemble.py` | 変更 | シグネチャは変えない | 実行がすべて終わって版上げの PR もまとめの PR も無いときだけ PR を照会し直し、`moved` を足す |
| `advance_assembly` | `release_assemble.py` | 変更 | シグネチャは変えない | `restart` を `_restart` へ渡す |
| `_settle_seen` | `release_assemble.py` | 変更 | シグネチャは変えない | 質問の間とマージの前の I6、起動の状態、本番へ入ったか、除外のイベント、証跡が古いかを、要る分だけ読む |
| `_withdraw` | `release_assemble.py` | 新設 | `def _withdraw(spec: Mapping[str, Any], ready: lane.Request, moved: Mapping[str, str], ports: Ports) -> dict[str, Any]` | 承認の対象の PR を閉じてブランチを消し、動いた PR のリクエストへ `returned` を書き、`release_ready` を閉じる |
| `_dispatch_merge` | `release_assemble.py` | 変更 | シグネチャは変えない | 起動の識別子と回数を決め、記録を書いてから起動する。入力 `dispatch` の無い workflow には付けない。起動の失敗では止めない |
| `_merge_stuck` | `release_assemble.py` | 変更 | `def _merge_stuck(spec: Mapping[str, Any], ready: lane.Request, reason: str, facts: Mapping[str, Any]) -> dict[str, Any]` | 止まりの中身に `prs`・`landed`・`dequeued`・`run_url`・`attempts` を載せる |
| `_recorded_results` | `release_assemble.py` | 新設（`_recorded_result` を置き換える） | `def _recorded_results(ready: lane.Request, view: lane.PlanView, seen: Mapping[str, Any], ports: Ports) -> dict[str, dict[str, Any]]` | 結果の無いリクエストごとに `verdict_of` で結果を決め、`release_recorded` の中身を返す |
| `_record` | `release_assemble.py` | 変更 | `def _record(spec: Mapping[str, Any], ready: lane.Request, done: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]` | リクエストごとに違う中身を書く |
| `advance_settle` | `release_assemble.py` | 変更 | シグネチャは変えない | `withdraw` と打ち直しの `merge` を流す |

- `bundle_of`
  - 事前条件: `pulls` は `batch` のリクエストが持つ PR の番号をすべてキーに持つ（照会の失敗は呼び手が `PortError` で止めている）
  - 事後条件: `prs` は `heads` を持つリクエストの、開いていて HEAD が `heads` と同じ PR だけ。マージ済みの PR は `prs` に入らない。HEAD が違うリクエストは `returned` に「#<番号> の HEAD が <保存した SHA> から <今の SHA> へ動いた」を持つ。`heads` を持たず未マージの PR を持つリクエストは `returned` に「HEAD を保存していないリクエストで、未マージの PR を組めない」を持つ。`kept` は `returned` に無いリクエスト
- `_write_started`
  - 副作用: `returned` にするリクエストの数だけ `release_recorded` を書き、`release_assembly_started` と同じトランザクションで計画の記録へ追記する。観測の後に進みか並びが変わっていれば何も書かない
- `_restart`
  - 事前条件: `next_assembly` が `restart` を返した（プランは起動していない・実行はすべて終わった・承認の対象の PR が無い）
  - 副作用: PR の照会（PR ごとに 1 回）・計画の記録への追記・CD の起動（残りがあるときだけ）
- `_withdraw`
  - 副作用: `cleanup_bump`（PR を閉じてブランチを消す）・計画の記録への追記（`release_recorded` と `request_closed`）。ブランチを消せなければ、これまでの却下と同じく `release_leftover` を開く
- `_dispatch_merge`
  - 事後条件: 起動の要求を送る前に、`release_dispatched` に `step`・`after`・`at`・`attempt` と、入力 `dispatch` を持つ workflow なら `dispatch` がある
  - 副作用: workflow のファイルの読み 1 回・計画の記録への追記・CD の起動

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_start` | `merge.commit` が `squash` か `rebase` で、未マージの PR がある | 設計の対象外の設定 | `ports.strategy()` と `bundle_of` の結果 | 止める（起動しない） | `release_stuck`。理由は「この設定ではスプリントの PR を先にマージしてからまとめる」 | 人が `release_stuck` を閉じると組み立て直す |
| `_start` | `prs` を付けるのに、本番ブランチの workflow が入力 `prs` を持たない | 古いテンプレートの写し | `ports.workflow_inputs()` | 止める（起動しない） | `release_stuck`。理由に `release-workflow.md` の移行の手順へのパス | 写しを置き換えて `release_stuck` を閉じると組み立て直す |
| `_start`・`_restart` | PR の照会の失敗 | GitHub の一時的な失敗 | `ports.pull` の `PortError` | 呼び出し元へ返す（何も書かない） | 耐久ワークフローの `errors`。続けば `give_up` | 次の観測で打ち直す |
| `_write_started` | 観測の後に進みか並びが変わった | 別の観測が先に書いた | 排他の中の読み直し | 何も書かずに `stale` を返す（これまでと同じ） | — | 次の観測で読み直す |
| `_withdraw` | ブランチを消せない | 人が積んだコミット・権限 | `cleanup_bump` | `release_leftover` を開いて `release_ready` を閉じる（却下と同じ） | `release_leftover` | 人がブランチを片付けて閉じる |
| `_start` | `bundle.kept` が空 | まとめたリクエストがすべて出し直し | `bundle_of` の結果 | `returned` だけを書いて開始の記録を書かない | レーンへ `returned` が届く | レーンが出し直すと次の組み立て |
| `_restart` | 照会し直しても動いた PR も古いリクエストも無い | 組み立てが別の理由で失敗した | `next_assembly` の `seen` | これまでどおり `_assembled_without_pr`（`release_stuck`） | `release_stuck` | 人が `release_stuck` を閉じると組み直す |
| `_settle_seen` | 照会の失敗 | GitHub の一時的な失敗 | 各ポートの `PortError` | 呼び出し元へ返す。`landing` は `unknown` にしない（観測ごと打ち直す） | 耐久ワークフローの `errors`。続けば `give_up_settle` が `release_waiting` を開く | 次の観測で打ち直す |
| `_dispatch_merge` | 起動の要求を GitHub が断る | 一時的な失敗・定義に無い入力 | `ports.dispatch` の `PortError` | 記録は書いてあるので止めない。起動未成立として `overdue` の後に打ち直す | 結果は `ok`。`detail` に断られたこと | `attempt` の上限まで打ち直す |
| `_dispatch_merge` | workflow のファイルを読めない | 一時的な失敗 | `ports.workflow_inputs` の `PortError` | 呼び出し元へ返す（記録も起動もしない） | 耐久ワークフローの `errors` | 次の観測で打ち直す |
| `advance_settle` | `not_landed` で上限に達した・証跡が古い・起動の後に除外のイベント | 人の判断が要る状態 | `next_settle` | 止める | `release_stuck`（`step` が `merge`）。中身は `_merge_stuck` の値だけ | 人が `release_stuck` を閉じると、起動の記録が無効になってマージを起動し直す（これまでと同じ） |
| `_recorded_results` | まとめの PR のバージョンを読めない | 入ったコミットの取得の失敗 | `ports.bundle_version` の `PortError` | 呼び出し元へ返す | 耐久ワークフローの `errors` | 次の観測で打ち直す |
| `_recorded_results` | バージョンが 1 行のリリースの識別子でない | 保存先の値の誤り | `table.release_answer_errors` | `PortError` で返す（これまでと同じ） | 同上 | 続けば `release_waiting` |

### 処理の手順

`next_settle` の判定表（上の行から順に当てる）。`moved` は I6 で HEAD が `heads` と違うリクエストの組、`landed` は `landing` の語、`stale` は承認の対象の PR の今の HEAD が承認した HEAD（`recorded_head`）と違うことである。

| 条件 | 結果 |
| --- | --- |
| `release_ready` が開いていない | `done` |
| 次の 4 つをすべて満たす。(1) `answer` が無いか承認。(2) `moved` が空でない。(3) `landed` が `landed` でない。(4) 「起動の記録が無い」か「`landed` が `not_landed`」 | `withdraw` |
| `answer` が無い | `wait` |
| 結果の無いリクエストがあり、却下か、`landed` が `landed` で記録の材料がそろった | `record` |
| 結果の無いリクエストが無い | 承認なら `close`、却下なら `cleanup` |
| 起動の記録が無い | `merge` |
| `landed` が `unknown` | `wait` |
| `landed` が `not_landed` で `stale` か `dequeued` | `stuck` |
| `attempts` が `limit` 以上 | `stuck` |
| `landed` が `not_landed`、または `landed` が `landed` で記録の材料がそろわないまま起動の状態が `done` | `merge`（打ち直し） |
| ほか | `wait` |

「記録の材料がそろった」は、版上げの PR ではリリース記録がそろったこと（これまでの `release_record`）、まとめの PR では PR が入ったコミットのバージョンを読めたことである（決定 5）。

`landing` の判定表（反映のコミットは、承認の対象の PR が本番ブランチへ入ったマージコミット。設計書の I7）:

| PR | `queued` | 起動の状態 | `dequeued` | 結果 |
| --- | --- | --- | --- | --- |
| マージ済みで、反映のコミットがある | — | — | — | `landed` |
| 開いたまま | 偽 | `done` か `unsent` | 偽 | `not_landed` |
| 開いたまま | 偽 | `done` か `unsent` | 真 | `not_landed`（`next_settle` が `dequeued` で止める） |
| 開いたまま | 真 | — | — | `unknown` |
| 開いたまま | 偽 | `running` | — | `unknown` |
| 照会できなかった（None） | — | — | — | `unknown` |

`dequeued` は、上の 2・3 行目に当たる候補のときだけ `_settle_seen` が `ports.dequeued_after` で読む。ほかの行では None のまま渡す。

`verdict_of` の判定表（`path` は `bundled`・`merged_before`・`neither`、`reach` は次の各コミットが反映のコミットから辿れるか。`saved` は保存した HEAD（`heads`）、`current` は PR の今の HEAD、`merge_commit` は PR 自身のマージのコミット）:

| `path` | `reach` | 結果と理由 |
| --- | --- | --- |
| `bundled` | `saved` が真・`current` が真 | `released` |
| `bundled` | `saved` が真・`current` が偽 | `returned`。理由に出したバージョンと `<保存した HEAD>..<今の HEAD>` |
| `bundled` | `saved` が偽 | `returned`。理由は「承認の対象の PR に入っていなかった」 |
| `merged_before` | `merge_commit` が真 | `released` |
| `merged_before` | `merge_commit` が偽 | `returned`。理由は「マージのコミットが反映のコミットから辿れない」 |
| `neither` | — | `returned`。理由は「承認の対象の PR に入っていなかった」 |

`path` は `_recorded_results` が決める。開始の記録の `prs` に番号があれば `bundled`、無くて PR が反映のコミットより前にマージ済みなら `merged_before`、どちらでもなければ `neither` である。却下の回答ではこれまでどおり全リクエストを `rejected` にし、`verdict_of` を呼ばない。

- 繰り返しの終わる条件: 打ち直しは `attempt` が `keep_decide.Policy.attempts` に達したら止まりにする。`restart` は残りのリクエストが減るか、照会し直して動いた PR が無ければ止まりになるので、同じ並びで回り続けない
- 計算量の注意: 質問の間の観測は `ports.open_pulls()` の 1 回と、一覧に無い PR の分の `ports.pull` だけを呼ぶ。開始の記録に `prs` が無い世代では何も呼ばない（設計書の「進行中のまとめたリリース」）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RUNNING`・`DONE`・`UNSENT` | 定数（起動の状態の語） | `release_assemble.py` | `"running"`・`"done"`・`"unsent"` |
| `LANDED`・`NOT_LANDED`・`UNKNOWN` | 定数（本番へ入ったかの語。`release_stuck` の `landed` にも使う） | `release_assemble.py` | `"landed"`・`"not_landed"`・`"unknown"` |
| 起動の識別子 | 値の形 | `release_dispatched` の `dispatch` | `f"{release_ready のキー}-{attempt}"` |
| 打ち直しの上限 | 設定値 | `keep_decide.Policy.attempts`（既存） | 既存の値を使い、新しい閾値は足さない |
| `heads` | リクエストの中身 | `lane-release` の中身（`gate/release.py` が書く） | PR の番号の文字列 → 40 桁の SHA |
| `prs` | 開始の記録の中身 | `release_assembly_started` | `<番号>@<SHA>` の並び。無い記録は古い版の世代 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 耐久ワークフローの観測と、レーンの出し直し（`gate/release.py`） | 計画の記録のリクエスト | 書き込みはどちらも `lane.lock_plan` の中で読み直してから行う（既存の `_settling`・`_write_started` と同じ） | `_return_requests` は結果の無いリクエストにだけ書く。同じ観測を打ち直しても重ねない |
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
| `_restart` | `_write_started`・`_dispatch` | 同ファイルの読み | 中で使う。`_write_started` の「進みが `none`」の条件は、`_restart` から呼ぶときは「進みが組み立て中で、世代が同じ」に読み替える引数を足さず、`_restart` の中で同じ排他を取って書く |
| `_withdraw` | `cleanup_bump`・`_finish_release` | 同ファイルの読み | 中で使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `bundle_of` | 開いていて HEAD が同じ PR は `prs`、マージ済みは外れる | すべてマージ済み（`prs` が空。受け入れ条件 9） | HEAD が違う・`heads` が無く未マージ |
| `_start` | 照会は PR ごとに 1 回で、`prs` を付けて起動する | すべて `returned` | squash で未マージ・workflow に `prs` が無い（`release_stuck`）。HEAD が動いても `release_stuck` を開かない（I2） |
| `_restart` | 組み立ての実行が PR を作らずに終わり、動いた PR があれば `returned` を書いて残りで起動し直す | 残りが空 | 古い世代で「変化が無い」で終わったら、未マージの PR を持つリクエストへ `returned` |
| `dispatch_state` | 6 つの組み合わせ（`dispatch` の有無 × 3 つの状態） | `overdue` の境 | `dispatch` の無い記録で別の起動の実行が混ざっても `running` を `done` と読まない |
| `merge_run_matches` | `approval=` が空でも数字でも合う | — | `pr` か `dispatch` が 1 字違えば偽 |
| `landing` | 判定表の 6 行 | — | 照会の失敗で `unknown` |
| `_settle_seen` | 除外のイベントは `not_landed` の候補のときだけ読む | 起動の時刻より前の除外 | 候補でない観測で読むと落ちる |
| `next_settle` | 判定表の各行 | `attempts` が `limit` と等しい | `unknown` で打ち直すか止まると落ちる。回答の前に `merge` を返すと落ちる（I3） |
| `_withdraw` | 質問の間とマージの直前に HEAD が動けば、PR を閉じて `returned` を書き `release_ready` を閉じる | 世代に `prs` が無ければ照らさない | `release_stuck` を開くと落ちる |
| `_dispatch_merge` | 記録を書いてから起動し、`dispatch` を渡す | 入力 `dispatch` の無い workflow では付けない | 起動の失敗ですぐ `release_stuck` を開くと落ちる |
| `_merge_stuck` | 中身に 5 つの値だけが載る | — | 名前の合わない実行の URL を載せると落ちる |
| `verdict_of` | 判定表の 6 行 | — | squash でマージ済みの PR を `returned` にすると落ちる |
| `_recorded_results` | まとめの PR では `release` を書かず、代表の単位のバージョンを書く | — | 反映のコミットの後に入った HEAD を `released` にすると落ちる |
| `run_decide._release_act`（`test_plan_run_release.py`） | 進みが `ready` で `Settle` を出す | — | — |

## 組み立ての外部呼び出し（release_ports.py）

満たす決定: 決定 3・5・6、受け入れ条件 7・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_Real.cd_runs` | `release_ports.py` | 変更 | シグネチャは変えない | 返す項目に実行の名前（`name`）と URL（`html_url`）を足す |
| `_Real.open_bump` | `release_ports.py` | 変更 | シグネチャは変えない | まとめの PR のブランチも見つけ、上げたかどうか（`bumped`）を足す |
| `_Real.pull` | `release_ports.py` | 変更 | シグネチャは変えない | 返す項目に `merge_commit`（`Pull.merge_sha`。無ければ None）と `base` を足す |
| `_Real.open_pulls` | `release_ports.py` | 新設 | `def open_pulls(self) -> dict[int, str]` | 本番ブランチ宛ての開いた PR（同じリポジトリの head だけ）の番号 → head の SHA を、1 回の一覧で返す |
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
| `open_pulls` | `open_bump` の一覧（`hub.pages`） | 同ファイルの読み | 同じ一覧の読み方を使う。`open_bump` と同じ観測で両方が要るときも、呼ぶのはどちらか片方（質問の間は `open_pulls` だけ） |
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
| `open_pulls` | 1 回の一覧で番号 → SHA | 0 件 | 照会の失敗で `PortError` |
| `workflow_inputs` | `on` が `True` のキーで読まれても入力を返す | 入力が無い workflow は空 | 読めない YAML で `PortError` |
| `dequeued_after` | 起動の時刻より後のイベントで真 | 同じ時刻 | 照会の失敗で `PortError` |
| `bundle_version` | 反映のコミットの代表の単位のバージョン | 単位が 1 つ | 開いたままなら None |
| `cd_runs` | `name`・`html_url` を返す | — | — |

## レーンのリリースのリクエスト（gate/release.py）

満たす決定: 決定 3、受け入れ条件 5、不変条件 I2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_request_fields` | `gate/release.py` | 変更 | シグネチャは変えない | `q.pr` と提示した対象の HEAD（`q.target.head`）がそろえば、`heads` に `{str(q.pr): q.target.head}` を足す |
| `_live_request` | `gate/release.py` | 新設 | `def _live_request(conn: Any, q: Question) -> Optional[tuple[str, str, Optional[lane.Request]]]` | `asking.release_request_of` と同じ組を返すが、結果が `returned` のリクエストは見ない |
| `_record_and_send` | `gate/release.py` | 変更 | シグネチャは変えない | 既にあるリクエストを `_live_request` で探す（`returned` の後は新しいリクエストを開く） |
| `_organizer_reply` | `gate/release.py` | 変更 | シグネチャは変えない | 結果が `returned` の記録も回答として返す |
| `_reissue` | `gate/release.py` | 新設 | `def _reissue(st: store.Store, q: Question, env: Mapping[str, str]) -> Optional[dict[str, Any]]` | `returned` を受けたリクエストを閉じ、今の提示の HEAD で新しいリクエストを開く |
| `take_reply` | `gate/release.py` | 変更 | シグネチャは変えない | 回答が `returned` なら承認ゲートへ回答を書かずに `_reissue` を呼ぶ |

- `_request_fields` の HEAD は、ゲートが提示のときに照会して固定した対象（`read_presented`）の HEAD である。これまでも、提示の後に PR の HEAD が動けば、ゲートが資料を出し直して新しいリクエストの ID を作る（`_close_earlier`）。そのため、リクエストの `heads` は常に提示した HEAD と一致する
- `_reissue`
  - 事前条件: 計画のステートマシンのレーン（外のオーガナイザーのファイルでは `returned` を書かない）
  - 副作用: 計画の記録へ `request_closed` と `request_opened` を追記する。`requests.record_issued` で発行を記録する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_request_fields` | 提示した対象の HEAD が無い | 提示の前の古い記録 | `q.target.head` が None | `heads` を書かない（耐久ワークフローは「`heads` の無いリクエスト」として扱う） | — | ゲートが出し直せば書かれる |
| `_reissue` | 計画の記録へ書けない | DB の一時的な失敗 | `store.Conflict` など | 呼び出し元へ返す（既存の `request_release` と同じ） | ゲートの観測の警告 | 次の観測で打ち直す。閉じる前に落ちれば同じ `returned` をもう一度読む |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_live_request` | `asking.release_request_of`・`asking.plan_request` | `grep -n "def release_request_of\|def plan_request" progress/gate/asking.py` | 使えない。同じ ID の最初のリクエストを返し、`returned` の後の新しいリクエストを見ない。行の探し方（`lane.sprint_row`）は中で使う |
| `_reissue` | `_record_and_send`・`_open_request` | 同ファイルの読み | 古いリクエストを閉じた後は `_record_and_send` を呼ぶ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_request_fields` | `heads` に PR の番号と提示の HEAD | PR が無い質問（`heads` を書かない） | — |
| `take_reply` | `returned` で承認ゲートへ回答を書かず、新しいリクエストを開く | 2 回続けて `returned` | 外のオーガナイザーの下では `returned` を読まない |
| `_live_request` | `returned` のリクエストを飛ばして、開いたものを返す | 同じ ID のリクエストが 1 つだけ | — |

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
