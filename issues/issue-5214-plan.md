# #5214: ndf を uv の tool のランチャーにし、ndf self で入れる・片付ける

受け入れ条件のハッシュ値: #5214=38e83ce47afd

## 関連リンク
- 要求仕様: [issue-5214-requirements.md](./issue-5214-requirements.md)。受け入れ条件は番号で指す
- 設計書: [issue-5214-design.md](./issue-5214-design.md)、詳細設計 [issue-5214-design-detail.md](./issue-5214-design-detail.md)
- モード: `standard`（conductor の判定。公開インタフェースとエントリポイントの形を変える）

## 修正対象

詳細設計の「地図」の表と同じ。新設はランチャー（`plugins/ndf/cli/`）・`ndf self`（`src/ndf/domains/entry/`）・古いエントリポイントの表（`contracts/domains/entry-legacy.json`）・規則 `legacy-entry`。削除は `src/ndf/domains/relay/install.py` とそのテスト。

## タスク分解

### Task 1: ランチャーのパッケージを作り、導入の記録から探して呼ぶ
- **対象ファイル:** `plugins/ndf/cli/pyproject.toml`、`plugins/ndf/cli/src/ndf_cli/__init__.py`、`plugins/ndf/cli/src/ndf_cli/launch.py`、`plugins/ndf/cli/src/ndf_cli/claude.py`、`plugins/ndf/cli/src/ndf_cli/codex.py`、`plugins/ndf/cli/src/ndf_cli/codex_trust.py`、`plugins/ndf/cli/src/ndf_cli/sources.py`、`plugins/ndf/cli/src/ndf_cli/places.py`、`plugins/ndf/cli/src/ndf_cli/report.py`、`plugins/ndf/cli/src/ndf_cli/digest.py`、`plugins/ndf/tests/domains/entry/conftest.py`、`plugins/ndf/tests/domains/entry/test_launcher.py`、`plugins/ndf/tests/domains/entry/test_launcher_codex.py`
- **変更内容:** 詳細設計の「ランチャー」。`candidates`・`project_of`・`enabled_claude`・`enabled_codex`（項目が無ければ無効。Claude Code の管理の追加のディレクトリ、Codex の作業ディレクトリに近い設定と `project_root_markers`、管理・システムの設定）・`pick`・`version_key`・`digest`・`main`（`ndf` が PATH に無いセッションで初めて入れるときに、手順書の Skill を読み込んだプラグインのディレクトリから Python で直に打てるようにする）。`os.execve` を差し替えて、渡すパス・引数・`NDF_LAUNCHER_DIGEST` を確かめるテストと、共有の設定ディレクトリと 2 つのプラグインルートで再現手順を `pick` に流すテスト。pytest から実際の `uv tool install`・導入した CLI・対話シェルは起動しない（実機での確かめはリリース後テスト）
- **満たす受け入れ条件:** 1・2・3・8・9
- **進め方:** 機能追加なので、最初に今の振る舞い（`relay.root` が他のコンテナのパスを指すと止まる）を再現するテストを置き、ランチャーで通す → 最小実装 → 整理

### Task 2: ndf --version とランチャーの食い違いの確かめ
- **対象ファイル:** `plugins/ndf/src/ndf/cli.py`、`plugins/ndf/bin/ndf`、`plugins/ndf/src/ndf/domains/entry/__init__.py`、`plugins/ndf/src/ndf/domains/entry/cli.py`（`launcher_hint`）、`plugins/ndf/tests/domains/entry/test_self_install.py`
- **変更内容:** `ndf --version`、`launcher_hint`（同じプラグインの `cli/src/ndf_cli/digest.py` をパスで読み込み、その `package_digest` で求めたパッケージ全体のダイジェストと `NDF_LAUNCHER_DIGEST` を比べる。1 つのファイルの SHA-256 では比べない。ランチャーはパッケージ全体のダイジェストを渡すので、1 つのファイルの値と比べると、正しいランチャーを入れた利用者にも起動のたびに入れ直しを案内してしまう）と、`_run` が `NDF_LAUNCHER_DIGEST` を読んだ直後に自分の環境から外すこと、`bin/ndf` の `NDF_UV_BIN`。`self` の登録と振り分けはこのタスクでは足さない（振り分け先の `entry.cli.main` と同じ Task 4 で足す。先に公開すると、呼び出せる処理の無い `ndf self` ができるため）
- **満たす受け入れ条件:** 2・3
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 3: 古いエントリポイントの表と片付け
- **対象ファイル:** `plugins/ndf/contracts/domains/entry-legacy.json`、`plugins/ndf/src/ndf/domains/entry/legacy.py`、`plugins/ndf/tests/domains/entry/test_legacy.py`
- **変更内容:** 詳細設計の `Leftover`・`config_dirs`・`sweep`。表の 7 つのファイルとマーカーと、読む・呼ぶ先（`with`）をたどって残す範囲を広げる規則。`shellrc`・`ndf-relay.sh` は表の `shipped`（10.x の版の履歴から集めた中身の型）と同じときだけ消し、違えば残して違う行の数だけを出す（中身は出さない）
- **満たす受け入れ条件:** 7
- **進め方:** 失敗するテスト（マーカーのあるもの・無いもの・10.x のラッパーが動く場合）→ 通す最小実装 → 整理

### Task 4: ndf self install・uninstall・status
- **対象ファイル:** `plugins/ndf/src/ndf/cli.py`（`_run` の `self` の登録と振り分け）、`plugins/ndf/src/ndf/domains/entry/cli.py`（`main`・`run_uv`）、`plugins/ndf/src/ndf/domains/entry/place.py`、`plugins/ndf/src/ndf/domains/relay/signals.py`（`replace_text` に所有グループの引数を足す）、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/limits/entry.self-lock.json`、`plugins/ndf/contracts/schemas/io/self.args.schema.json`（生成物）、`plugins/ndf/contracts/schemas/io/self.result.schema.json`、`ndf check --write-spec` のほかの生成物（`plugins/ndf/docs/contracts/commands.md` など）、`plugins/ndf/tests/domains/entry/test_self_install.py`
- **変更内容:** `_run` への `self` の登録と振り分け（`cli.COMMANDS` に `self` を足し、`entry.cli` の引数を argparse で定義する。引数のスキーマは手で書かず、`ndf check --write-spec` で生成物を作り直してコミットする）・入れ元が有効な導入の候補かの確かめ（`own_root_ok`。ランチャーの `candidates` を使う）・置き場の決定・置き場の錠・`--dry-run` と変える前の表示（置く `ndf.sh` の中身の全文と rc の 1 行。消すファイルと残すファイルはパスと理由だけで、利用者の行を出さない）・配った形と同じシェルの設定だけを消すこと・rc の権限と所有グループを保つ置き換え（所有者が自分で ACL が無いと確かめたときだけ）・bash のログインシェルの起動ファイルと記録による撤去・bash と zsh 以外のシェルでは何も置かないこと・`--no-claude-function` で入れ直すと、NDF の `ndf.sh` が足した分を除いても PATH にあるときだけ前の `ndf.sh` と rc の 1 行を消すこと・置き場の `ndf` と前の導入の記録の実行ファイルと `.ndf` の持ち主の確かめ・`uv tool install --force`（確かめを通ったときだけ。devbase では `--managed-python` と共有の Python の置き場）・NDF が作った専用のディレクトリへの Python の導入とその記録と、記録にあるものだけの撤去・uv の導入記録の `install-path` がすべて NDF のものと確かめたときだけの `uv tool uninstall`・`ndf.sh`（PATH と `claude` 関数。パスを `shlex.quote` で引用する。`--no-claude-function`）と、devbase でない環境の `~/.config/ndf/ndf.sh` と rc の 1 行・片付けの呼び出し・結果 JSON。`env.json` に `DEVBASE_SHELLRC_DIR`・`NDF_LAUNCHER_DIGEST`・`NDF_UV_BIN`・`CODEX_HOME` を足す。テストは `run_uv` を差し替え、子のプロセスを起動しない
- **満たす受け入れ条件:** 1・4（リリース後テストで確かめる）・5・9・10・12（関数の振る舞いはリリース後テストで確かめる）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 5: relay.py の経路を外す
- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/install.py`（削除）、`plugins/ndf/src/ndf/domains/relay/cli.py`（モジュールの説明の文・`install` の import・`COMMANDS`・`_status_items`・`_missing_code`・`_do_install`・`_emit_installed`・`_install_run`・`_parser`・`HANDLERS`。`_run` には触れない）、`plugins/ndf/src/ndf/domains/relay/wrapper.py`、`plugins/ndf/src/ndf/domains/hooks/main.py`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/domains/launchers.json`、`plugins/ndf/tests/domains/relay/test_install.py`（削除）、`plugins/ndf/tests/domains/relay/test_relay_cli.py`
- **変更内容:** 詳細設計の「中継と SessionStart の後始末」。`relay install`・`uninstall`・`status`・`_follow_relay`・向け直しを外し、`relay-copy-*` の行を消す
- **満たす受け入れ条件:** 5
- **進め方:** 大きな版上げの停止が設定ディレクトリへ書かないテストを先に置く → 削除 → 今のテストを通す

### Task 6: 古い名前の検査と案内の書き換え
- **対象ファイル:** `plugins/ndf/src/ndf/checks/legacy_entry.py`、`plugins/ndf/src/ndf/checks/model.py`、`plugins/ndf/src/ndf/checks/rules.json`、`plugins/ndf/src/ndf/checks/run.py`、`plugins/ndf/tests/checks/test_legacy_entry.py`、`plugins/ndf/src/ndf/identity.py`、`plugins/ndf/skills/install-wrapper/SKILL.md`、`plugins/ndf/skills/restart/SKILL.md`、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/skills/development-workflow/references/relay-accounts.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/glossary.md`、`README.md`、`.claude/skills/resume-suspended-claude/SKILL.md`、`.github/workflows/script-structure.yml`、`plugins/ndf/src/ndf/domains/relay/account_login.py`、`plugins/ndf/src/ndf/domains/relay/account_metered.py`、`plugins/ndf/src/ndf/domains/relay/account_registry.py`、`plugins/ndf/src/ndf/domains/relay/cli_account.py`、`plugins/ndf/src/ndf/domains/relay/keep_cache.py`、`plugins/ndf/src/ndf/domains/relay/launch_target.py`、`plugins/ndf/src/ndf/domains/relay/notice.py`、`plugins/ndf/src/ndf/domains/relay/registry.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_auth.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_launch.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_stop.py`、`plugins/ndf/src/ndf/domains/relay/__init__.py`
- **変更内容:** 規則 `legacy-entry`（`ndf check` が集めた入力を読み、Git のプロセスを起動しない）。CI の差分判定（`script-structure.yml`）に `README.md`・`.claude/skills` を規則 `legacy-entry` の入力として足し、それらだけを変えた Pull Request でも `--only legacy-entry` で打つ（その Pull Request では `ndf check` の起動が 0 回から 1 回に増える。ほかの規則の入力にも当たるときは全規則の 1 回にまとめる）。詳細設計の「案内の書き換え」（`relay/` の残りのファイルの文の書き換えを含む）。`install-wrapper` の手順（初めに示す 3 点・`claude` で起動する手順・取り込み前の使い捨ての環境での確かめ）
- **満たす受け入れ条件:** 6・11
- **進め方:** 検査のテスト（範囲に古い名前を足すと落ちる）→ 規則 → `ndf check` が指す箇所を 0 件まで直す

### Task 7: 大きな版上げの停止の 1 行で、起動し直しの経路を名指す（#5250）
- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/wrapper.py`、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/tests/domains/relay/test_relay_wrapper.py`、`plugins/ndf/tests/domains/relay/test_relay_hub.py`
- **変更内容:** 実装計画 [issue-5250-plan.md](./issue-5250-plan.md) と設計書 [issue-5250-design.md](./issue-5250-design.md) の詳細設計
- **満たす受け入れ条件:** #5250 の「期待する結果」（要求仕様書を持たないので番号では指さない）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ランチャー | Task 1・2 | 5214:1・5214:2・5214:3・5214:8・5214:9 | 450 | 1 | 無し | 1 |  |
| 片付け | Task 3 | 5214:7 | 350 | 1 | 無し | 2 |  |
| 自分の導入 | Task 4 | 5214:1・5214:4・5214:5・5214:9・5214:10・5214:12 | 600 | 2 | ランチャー（ndf self install が入れる cli/ のパッケージと entry パッケージを使い、_run に self を足す）、片付け（install と uninstall が片付けを呼ぶ） | 4 |  |
| 古い経路の撤去 | Task 5 | 5214:5 | 550 | 3 | 自分の導入（relay install を外す前に、代わりの ndf self install が要る）、使用率の取得（#5215。contracts/domains/ndf-files.json を両方が書き換える（relay-copy の行の削除と、relay-usage-fetch の keys の追加））、起動の選択（#5215。relay/cli.py を両方が書き換える（install・uninstall・status の削除と、_run の端末の扱いの変更）） | 7 |  |
| 案内と検査 | Task 6 | 5214:6・5214:11 | 450 | 4 | 古い経路の撤去（古い名前を持つコードが消えてから検査を 0 件にできる）、一覧（#5215。account_registry.py・cli_account.py の案内の文を両方が書き換える）、起動の選択（#5215。wrapper_launch.py・launch_target.py を両方が書き換える） | 8 |  |
| 打ち直しの案内 | Task 7 | 無し | 150 | 5 | 古い経路の撤去（wrapper.py の _stop_for_major と relay.md の大きな版上げの節を両方が書き換える（向け直しを外した後の 1 行を出し分ける））、案内と検査（relay.md を両方が書き換える（ndf-relay の名前の書き換えと、大きな版上げの 1 行の説明）） | 9 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | ランチャー、片付け | ランチャー: 片付け、使用率の取得（#5215）、一覧（#5215）、起動の選択（#5215）<br>片付け: ランチャー、使用率の取得（#5215）、一覧（#5215）、起動の選択（#5215） | 無し |
| 2 | 自分の導入 | 自分の導入: 使用率の取得（#5215）、一覧（#5215）、起動の選択（#5215） | ランチャー → 自分の導入: ndf self install が入れる cli/ のパッケージと entry パッケージを使い、_run に self を足す<br>片付け → 自分の導入: install と uninstall が片付けを呼ぶ |
| 3 | 古い経路の撤去 | 古い経路の撤去: 一覧（#5215） | 自分の導入 → 古い経路の撤去: relay install を外す前に、代わりの ndf self install が要る<br>使用率の取得（#5215） → 古い経路の撤去: contracts/domains/ndf-files.json を両方が書き換える（relay-copy の行の削除と、relay-usage-fetch の keys の追加）<br>起動の選択（#5215） → 古い経路の撤去: relay/cli.py を両方が書き換える（install・uninstall・status の削除と、_run の端末の扱いの変更） |
| 4 | 案内と検査 | 案内と検査: 無し | 古い経路の撤去 → 案内と検査: 古い名前を持つコードが消えてから検査を 0 件にできる<br>一覧（#5215） → 案内と検査: account_registry.py・cli_account.py の案内の文を両方が書き換える<br>起動の選択（#5215） → 案内と検査: wrapper_launch.py・launch_target.py を両方が書き換える |
| 5 | 打ち直しの案内 | 打ち直しの案内: 無し | 古い経路の撤去 → 打ち直しの案内: wrapper.py の _stop_for_major と relay.md の大きな版上げの節を両方が書き換える（向け直しを外した後の 1 行を出し分ける）<br>案内と検査 → 打ち直しの案内: relay.md を両方が書き換える（ndf-relay の名前の書き換えと、大きな版上げの 1 行の説明） |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触る既存のファイルは消すか（`install.py` 254 行）呼び出しを外すだけで、積む先は新設のパッケージである |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `entry/legacy.py` と `checks/legacy_entry.py` の表の読み方 | 同じ表を 2 か所で読むため、読み込みの重なりを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #5138 が `relay/cli.py`・`env.json` を同時に変える | 後から入る側がマージで解く。単位「古い経路の撤去」は `relay/cli.py` の振り分けの表だけを触る |
| 片付けが利用者のファイルを消す | マーカーで確かめる。テストでマーカー無しを残すことを縛る |
| uv の振る舞いの違い（版） | pytest は `run_uv` を差し替えて渡す引数と環境変数を確かめ、実際の `uv tool install` とシェルの読み込みはリリース後テストで打つ（受け入れ条件 4・11 と同じ扱い） |

## 完了の定義
- [ ] 受け入れ条件 1〜12 をすべて満たし、条件ごとに検証手段と結果が対応している（4・11 と 12 の関数の振る舞いはリリース後テスト）
- [ ] `ndf check` の規則 `legacy-entry` が 0 件、全体のテストと静的解析が通る
- [ ] 性能: 今のエントリポイントとランチャーの `ndf --help` の中央値を PR の本文に残す（今の CLI は `--version` を持たないため、両方にある同じ成功の経路を測る）
