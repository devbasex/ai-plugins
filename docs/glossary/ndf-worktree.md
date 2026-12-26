# 用語集: NDF の worktree（`ndf-worktree`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

worktree の設定・セッション開始 hook・テスト環境の割り当ての語

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| worktree | `worktree` | 開発の変更を行う git worktree。Issue ごとに 1 つ切る | 作業ツリー | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| メインディレクトリ | — | リポジトリを clone したディレクトリ | 主ディレクトリ | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| worktree レジストリ | `registry` | 割り当て・ポート・基準のタグ・公開の記録を持つ JSON（<メインディレクトリ>/.ndf/var/worktree-registry.json） | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| 追従 | — | セッション開始 hook がメインディレクトリの HEAD を git checkout --detach で動かすこと（follow_branch） | — | — | `docs/ndf/detail/worktree.md` |
| セッション開始 hook | — | worktree-session.sh。Claude Code / Codex の SessionStart、Kiro の agentSpawn などで動く | 開始時の hook | — | `plugins/ndf/skills/worktree/references/ndf-settings.md` |
| 開発 worktree | — | 人が変更を加えて Pull Request にする worktree。ブランチを持つ | 開発用の worktree | — | `plugins/ndf/skills/worktree/SKILL.md` |
| レビュー worktree | — | cross-review と cross-refactoring が一時的に使う worktree。システムの一時ディレクトリに置く | レビュー用の worktree | — | `plugins/ndf/skills/worktree/SKILL.md` |
| 依存物 | — | パッケージマネージャが入れる、追跡されないディレクトリ（`vendor/`・`node_modules/`・`.venv` など）。worktree には最初から無い | — | — | `plugins/ndf/skills/worktree/SKILL.md` |
| 依存の用意 | — | worktree を作った直後、または未用意の既存 worktree を使う前（使い回し・手で打つやり直し）に、設定に従って依存物を worktree で使える状態にすること。手段（コマンド・参照・複製）は問わない | — | — | `plugins/ndf/skills/worktree/SKILL.md` |
| テスト環境 | — | 1 つの worktree に対応して立ち上げる、テスト実行に必要なサービスの一式。番号で識別され、他の worktree とポートとネットワークを共有しない。データ保存先も共有しないが、共用のストアを設定したリポジトリでは DB とキャッシュを共用し、データの接頭辞で分ける | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| 共用のストア | `shared_store` | 全部の worktree のテスト環境が共用する DB とキャッシュ。テスト環境とは別の compose プロジェクト 1 つで動き、設定の testenv.shared_store が定める | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| ホストのパスの対応表 | `host_paths` | 開発コンテナの中のパスからホストのパスへの対応。開発コンテナがホストの Docker を使う形（DooD）で、テスト環境の compose へ渡す worktree のパスを直すのに使う。設定の testenv.host_paths か環境変数 NDF_HOST_PATHS で明示する | — | — | `plugins/ndf/skills/worktree/references/dood.md` |
| データの接頭辞 | `store_prefix` | 共用のストアの中で worktree のテストのデータを分ける、割り当ての環境名から決まる固定長の文字列。テストは DB の名前とキャッシュのキーの頭に付ける | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| テスト環境の用意 | — | 到達の確認が通らないときに、テスト環境を起動して到達を確かめ直すこと | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| テスト環境のスロット | — | テスト環境へ割り当てる 0〜63 の番号。worktree ごとのポートの計算に使う | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-testenv-reclaim.md` |
| テスト環境の割り当て | — | worktree とテスト環境の環境名・スロット・ポートの対応。worktree レジストリの 1 行で、解放の時刻が空の間は有効である | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-testenv-reclaim.md` |
| 割り当ての無い環境 | `compose_sweep` | 作業場所の下を作業ディレクトリに持つ compose のプロジェクトのうち、割り当て表に有効な行が無いもの。docker compose run を直に打つと立つ。ndf worktree testenv sweep と ndf worktree merged が見回る | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| 残った割り当て | — | 解放の時刻が空で、worktree のディレクトリが無く、git worktree lock もされていない割り当て | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| テスト環境の回収 | — | 残った割り当てのテスト環境を compose の定義なしで破棄し、解放の時刻を書くこと | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-testenv-reclaim.md` |
| 見えない位置の割り当て | — | worktree のパスがメインディレクトリの下に無く、親のディレクトリが無いか、親のディレクトリがメインディレクトリと別のファイルシステムにある割り当て。回収を打った位置から存在を確かめられないため、残った割り当てとして判定しない | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| 回収の予約 | — | 環境名ごとのロック。回収が環境名の共有を確かめてから解放を終えるまで持ち、割り当ての追加と使い始めが短く取って通る | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| 到達の確認 | — | コンテナの中から worktree の探りのマーカーを読み、テストのコンテナが worktree を見ているかを確かめること | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| ツールのパス | `tool_paths` | CLI が起動したツール（MCP サーバーなど）が、利用者の操作なしに worktree の中で書き換える既知のパス。既定（`.serena/project.yml` と `.serena/serena_config.yml`）と `.ndf/worktree.json` の `tool_paths`（`add` / `remove`）で決まる。検査とコミットの対象から外す | — | — | `plugins/ndf/skills/worktree/references/ndf-settings.md` |
| 残る状態 | — | NDF の実行が作り、その実行が終わった後もディスクに残るもの（レビュー worktree・状態ファイル・一時ファイル・投稿キューの項目）（#2229） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-run-state-owner-and-sweep.md` |
| 状態のオーナー | — | 残る状態を作った実行。オーナーが生きている間は、別の実行がその状態を消さない（#2229） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-run-state-owner-and-sweep.md` |
| 状態の寿命 | — | 残る状態を片付けてよくなる条件（オーナーのプロセスの終わり・Pull Request が閉じたこと・送り終えたこと など）。状態の種類ごとに 1 つ決める（#2229） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-run-state-owner-and-sweep.md` |
| 以前の実行 | — | 今の実行より前に同じ Pull Request・同じリポジトリで回った、終わった実行。supervise.py の run --from の「前の実行」とは別（#2229） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-run-state-owner-and-sweep.md` |
| オーナーの記録 | — | オーナーのキーごとに 1 つ、状態の保存先の leases/<リポジトリ>/ に置く記録。実行の識別子・エントリポイント・開始・最後に動いた時刻・終わった時刻・オーナーのプロセス（pid・開始時刻・ホスト名）を持つ。片付けがオーナーの生存を判定するときに読む（#2229・#2342） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-run-state-owner-and-sweep.md` |
| 寿命の窓 | — | オーナーの記録が終わっていなくても、最後に動いた時刻からこの長さを過ぎたオーナーを死んでいるとみなす長さ。オーナーの部品（leases/）の記録では別のホストの記録にだけ使い、同じホストの生死は pid と開始時刻で決める。値はオーナーのコントラクトの window_seconds に置く。レビュー worktree は 24 時間（#2229・#2342）、見直しのオーナーは既定 15 分（#2315） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-run-state-owner-and-sweep.md` |
| 片付け | — | 状態の一覧に従い、オーナーの終わった残る状態を外し、残したものと理由を返す処理（run_state.sweep_states）。git が拒めば止まる操作だけで行う（#2229） | — | — | `docs/ndf/detail/worktree.md` |
| オーナーのキー | `lease_key` | オーナーの記録を取り合う対象。エントリポイントのコントラクトが、解決した入力から作る形を定義する（例 cross-refactoring:pr=2301。#2335） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-parallel-resume-lost-lanes.md` |
| オーナーのコントラクト | — | エントリポイントのコントラクトの行が持つ lease の設定。サブコマンドごとにキーの形・オーナーのスコープ・寿命の窓・返すサブコマンドかを決める。見直しのオーナーが実行時に取る記録（オーナーの設定）とは別の物である（#2342） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-lease-stage-and-concurrent-runs.md` |
| オーナーのスコープ | — | オーナーの記録を誰が持つか。run はエントリポイントの 1 回の実行で、実行の終わりで返す。session はランタイムのセッション（Claude Code・Codex のプロセス）で、返すエントリポイントが呼ばれるかセッションが終わるまで持つ（#2342） | オーナーの単位 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-lease-stage-and-concurrent-runs.md` |
| 割り当て表 | `allocations` | テスト環境の割り当ての一覧（worktree-registry.json） | 台帳 | — | `docs/ndf/detail/worktree.md` |
| 依存物の共有 | — | worktree ごとの依存物を、同じファイルシステムにあるパッケージのキャッシュからのリンクで作り、ファイルの実体を worktree の数だけ複写しないこと。依存物のディレクトリは worktree ごとに別である | — | — | `docs/ndf/detail/worktree.md` |
| 空きの下限 | — | worktree の保存先とステートマシンの DB の保存先のファイルシステムで、新しい worktree の作成と行を始めるレーンの起動を許す空きの最小の量。既定はファイルシステムの大きさの 10% を 5 GiB 以上・20 GiB 以下に収めた値 | — | — | `docs/ndf/detail/worktree.md` |
| PC 本体の空き | `host_free` | Docker Desktop などの仮想ディスクの外の、PC のディスクの空き。コンテナからは見えないので、nd ランタイムが環境変数 NDF_HOST_DISK_FILE のファイル（{"free_bytes": 空きのバイト数}）で渡す。渡されていれば、ディスクの空きの確認はコンテナから見える空きとこの空きの小さい方で下限を判断する | — | — | `plugins/ndf/src/ndf/core/disk_space.py` |
| docker の差し込み | `docker_shim` | ndf run が工程の一時領域の bin/docker に置き、子の PATH の先頭へ足すスクリプト。docker run・docker create にラベル ndf.issue（Issue の番号）と ndf.records（記録の保存先）を足してから本物の docker を打つ。ndf supervisor の片付けが、Issue の閉じたコンテナをこのラベルで探して消す | — | — | `plugins/ndf/src/ndf/domains/worktree/docker_shim.py` |
