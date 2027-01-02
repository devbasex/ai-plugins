# 用語集: NDF のプロジェクトの設定（`ndf-project-settings`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

プロジェクトの設定（.ndf/）を解析で作り、選べる値と旧いキーの改名を扱うときの語

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| 設定 | — | リポジトリ側に置く .ndf/<名前>.json。無ければその機能は既定の動きだけになるか、何も動かない。「<対象>の設定」の形で呼ぶ（指示書チェックの設定・リリースの設定・ボードの設定・worktree の設定・用語集の設定）。git で追跡するものを共有設定、追跡しないものを個人設定と呼ぶ | 宣言 | — | `docs/ndf/detail/run.md` |
| 共有設定 | — | .ndf/ の設定のうち、git で追跡してチームで共有するもの | 共有の宣言 | — | `plugins/ndf/skills/worktree/references/ndf-settings.md` |
| 個人設定 | — | .ndf/ の設定のうち、git で追跡せず、各自の機械や認証の出所などの値を書くもの | 個人の宣言 | — | `docs/ndf/detail/worktree.md` |
| 実効設定 | — | 共有設定に、個人設定の重ねてよいキーを重ねた結果。工程はこの値を読む | 重ね合わせた宣言 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-worktree-declaration-and-entry-points.md` |
| プロジェクトの設定 | — | リポジトリの根の `.ndf/` に置く、そのプロジェクトの形（テスト・CI・ブランチ・デプロイなど）を表すファイルの集まり。機能ごとの JSON と、解析が書く `project.json` からなる | — | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| 解析 | — | プロジェクトの設定を作るために、リポジトリと CI を決定論で測り、測った値から設定の中身を決めること | — | — | `docs/ndf/detail/settings.md` |
| 値の案 | — | 設定ファイルを作る前に、承認を取るために示す中身の候補と、その根拠 | — | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| 不明 | — | 解析が測れなかった・決められなかった項目の値。ai-plugins の値で埋めない | — | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| 測った値 | — | 解析の測定が、ファイル・git・`gh` の出力から決定論で決めた項目の値 | — | — | `docs/ndf/detail/queue.md` |
| 質問 | `question` | 解析の測定が値を 1 つに決められず、候補と根拠を付けて conductor へ渡す項目 | 問い直、問い返、問い方、問い（単独） | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| 回答 | `answer` | 解析の質問ごとに conductor が選んだ値か不明。書き出しが形を確かめて設定へ書く | 答え | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| 入力の指紋 | — | 解析が読んだファイルの、HEAD の木での blob の SHA と、ブランチの構成の組。プロジェクトの設定の新しさの判定に使う | — | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| ハードコード | — | ai-plugins 固有の名前（リポジトリ名・組織名・ブランチ名・タグの形・マーケットプレイスの登録名など）を、設定から読まずに ndf-next のコード・コントラクト・Skill の本文へ直接書くこと。検査が例外リストの外の件数を数えて落とす | — | — | `plugins/playwright-kit/skills/playwright-planning/docs/checklists/checklist-common.md` |
| 設定で選べる値 | — | `.ndf/` の設定ファイルに書ける値の選択肢（リリース方式の表の行・delivery の種類・リリースの形）。コントラクトから数え、Issue の番号のある例外なしに減ると検査が落ちる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-repo-neutral-defaults.md` |
| リモート名 | — | ndf が取得・検証・差分の基準・送信に使う git のリモートの名前。`.ndf/worktree.json` の `remote` に書き、省けば `origin` | — | — | `plugins/ndf/skills/release/references/release-steps.md` |
| 選べる値の基準 | — | 設定で選べる値の集合ごとに、出所と値の一覧を持つファイル（`scripts/ndf-choices.json`）。値を減らすときは Issue の番号と理由を持つ例外を足す | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-repo-neutral-defaults.md` |
| 設定のキーの改名表 | `ndf_settings_renames` | 利用者の設定（.ndf/）の旧いキーの位置・新しいキーの位置・値の対応を行ごとに持つコントラクトの表（contracts/data/ndf-settings-renames.json）。ブランチ戦略の移行（ndf project branch-strategy migrate）と旧い設定の検査、設定のキーの移行（ndf settings migrate）と設定を読む側の止める検査が、行を分けて同じ表を読む | — | — | `https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf-next/skills/worktree/references/ndf-settings.md` |
| 移行のコマンド | `settings_migrate` | 設定のキーの改名表に従い、利用者の .ndf/ を新しいキーへ書き換えるサブコマンド。差分と差分のハッシュを示す実行と、利用者が承認した差分のハッシュを渡して書く実行に分かれる | — | — | `https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf-next/skills/worktree/references/ndf-settings.md` |
| 解析の記録 | — | 解析が書く、解析をどの入力で行ったかの値（解析器のバージョン・入力のファイルのハッシュ・ブランチの構成）と、その解析が書いた設定の指紋。設定が古くなっていないかの判定が読む。git で追跡しないファイルに置き、設定には置かない | — | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| 書いた値の指紋 | — | 解析が書いた設定の値の SHA-256。今の値の指紋と一致すれば解析が書いた値、違えば人が直した値として扱う。設定の値が変わったときだけ変わるため、設定と一緒に追跡する | — | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| キッズモード | `kids` | GitHub のアカウントを持たない子ども（小学 2 年から中学卒業ごろまで）のための、ビギナーモードから分けた振る舞い（devbasex/nd-factory#1695）。学年の段階（`grade2`〜`grade6`）と `familiar` を持ち、学年の段階では学年の漢字の表で文を直し、専門の語を言い換えで置き換え、工程 `game` を強い、外へ出る操作を許す人の回答まで止める。決まりは nd-factory の設計の承認で決め直す（#6728） | — | — | `docs/ndf/detail/beginner-mode.md` |
| ビギナーモード | `beginner` | 13 歳以上で自分の GitHub のアカウントを使う開発の初心者のための振る舞い（設定 `beginner.stage` の段階 `starter`）。できることは通常モードと同じで、人へ出す文（質問・報告・知らせ）を常用漢字と短い文にし、専門の語を言い換えと並べて書き、選ぶだけの質問と学ぶ問いを出す。工程を強いず、守りは通常と同じく直前に人へ聞く。Issue・PR・コードの文は変えない。フィーチャートグル `features.beginner_mode` の下に置く（#6695・#6728） | — | — | `docs/ndf/detail/beginner-mode.md` |
| フィーチャートグル | `features` | 既定で働く振る舞いを変える新しい機能を On/Off する、`ndf settings` の区分 `features` の真偽のキー（`features.<名前>`）。入れるときの既定は Off で、書かれた値に 1 つでも Off があれば Off になる。nd-factory の SaaS 管理画面で決めた値はユーザーのスコープで渡る。常設の On/Off の設定（`verify.enabled` など）とは別で、既定を On にした後に外す（#6691） | — | — | `docs/ndf/detail/feature-toggles.md` |
| 使ってよい字の表 | `kids.kanji` | 子どもへ返す文で、読みを付けずに書いてよい漢字の一覧（設定 `kids.kanji`）。無ければ段の学年の漢字の表を使い、表に無い漢字を含む語は `{漢字\|かんじ}` の形で読みを付ける（#7509） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 公開の設定 | `public_setting` | 利用者が値を選べて、一覧（ndf settings list・schema）と文書に出る NDF の設定。設定のスキーマにあるキーの全部 | — | — | `issues/7719/design.md` |
| 内部の設定 | `internal_setting` | NDF が contracts/ の表に持ち、利用先の設定からは変えられない値。一覧と文書には出ない | — | — | `issues/7719/design.md` |
| 効く時点 | — | 書き換えた設定がいつから使われるか。すぐ・次の工程から・次の起動からの 3 つがあり、キーごとに決める（#6247 の設計。未実装） | — | — | `docs/ndf/detail/settings.md` |
| 外したキー | `gone_key` | 公開の設定から外した設定のキー。設定のキーの改名表の、外した理由（reason）を持つ行が持つ。設定に書いてあると、ndf のコマンドが停止理由と消し方を示して止まる（行の stops が false のキーは、止めずに読み飛ばし、消す案内だけを出す） | — | — | `issues/7719/design.md` |
| 子どもに言う量 | `support` | キッズモードの子どものセッションで、黙って作りに入れた 5 つの観点（機能の抜け漏れ・例外の扱い・非機能の要件・資源の管理・セキュリティ）を、AI が子どもにどれだけ言ってよいかの決まり。段ごとに `contracts/kids/writing.json` の `support` が持つ（#7512） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 学年の漢字の表 | `kanji` | ビギナーモードの段階ごとに使ってよい漢字の表。文部科学省の学年別漢字配当表（1026 字）と常用漢字表（2136 字）を NDF のデータに 1 つだけ置き、nd-factory も同じ表を読む。表に無い漢字は、人へ出す文の出口で、名詞はふりがな、ほかはかなに開く（#6695） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 守りの指示 | `contracts/kids/safety.json` | キッズモードの子どものセッションの指示に入れる、子どもを守るための決まり。Anthropic の未成年に向けた指針の項目ごとに 1 行を持ち、どの段にも同じ文を入れる（#7513） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 対応の記録 | `upgrade_record` | 対応の項目ごとに、済み・行わない（理由）・当てはまらないを残す、リポジトリのファイル（.ndf/upgrades.json）。記録のある項目は、また案内しない。同じファイルが、設定の決定も分けて持つ | — | — | `docs/ndf/detail/settings.md` |
| 対応の項目 | `upgrade_item` | NDF の新しいバージョンに合わせて、リポジトリの設定（.ndf/）で対応すること 1 件の定義。良くなること・当てはまる条件・手順・済んだかの判定・人の承認の要否を持つ（contracts/upgrades/items/<ID>.json）。リリースのたびに PR 本文に書く「移行の手順」とは別 | — | — | `docs/ndf/detail/settings.md` |
| 所有PC | — | 利用者が持つ PC 1 台。設定のスコープの 1 つで、その PC と、そこで動くコンテナの全部に効く。コンテナは所有PC に含まれる別の環境で、所有PC とは呼ばない（#6247 の設計。未実装） | — | — | `docs/ndf/detail/settings.md` |
| 抽出条件 | `issues.redmine.filter` | Redmine のどのチケットをリポジトリの対象にするかを決める設定。プロジェクト・トラッカー・カテゴリ・対象バージョン・親チケット・カスタムフィールド・題と本文の語で書き、当たるチケットだけを計画・棚卸し・課題発見・確かめが扱う | — | — | `docs/ndf/detail/external-services.md` |
| 抽出条件の走査 | `ndf tickets scan` | Redmine のチケットを読み、過去の PR・コミット・ブランチが指すチケットを見本にして、リポジトリの抽出条件を選ぶこと。チケットは変えず、今の条件との違いも出す | — | — | `docs/ndf/detail/external-services.md` |
| 段 | `kids.stage` | キッズモードの子どものセッションで、使ってよい字・言葉の調子・1 文の長さ・子どもに言う量を決める区分（設定 `kids.stage` の `g2`〜`g6`・`junior_first`・`junior_familiar`）。ビギナーモードの段階（設定 `beginner.stage`）とは別のキーである（#7509） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 見守る人 | `guardian` | キッズモードの子どもを見守る大人（保護者か先生。誰かは nd-factory が決める）。子どものセッションでは、共通原則の C1〜C8・外へ出る操作・リリースなど、作品の中で戻せないことの承認を受け持つ | — | — | `docs/ndf/detail/beginner-mode.md` |
| 言い換えの辞書 | `plain_words` | 専門の語を、ビギナーモードの段階の利用者に分かる言葉へ言い換えるデータ（`contracts/beginner/plain-words.json`）。語と並べる言い換え・語の代わりに書く言い換え・形態素解析が読みを誤る語の正しい読みを持つ。人へ出す文だけに使い、Issue・PR・コードの文には使わない | — | — | `docs/ndf/detail/beginner-mode.md` |
| 設定のスコープ | — | 設定が効く範囲の区分。既定・ユーザー・所有PC・コンテナ・リポジトリ・個人設定・起動ごとの 7 つがあり、後ろほど優先する。指示書の置く場所の区分は指示書スコープと呼ぶ（#6247） | — | — | `docs/ndf/detail/settings.md` |
| 設定の前提 | `setting_premise` | 設定の決定をしたときに判断に使った、リポジトリの事実かほかの設定の値。変わると、そのキーだけを見直す | — | — | `docs/ndf/detail/settings.md` |
| 設定の決定 | `setting_decision` | 設定のキー 1 つについて、値・決めた者（人か AI）・根拠・日付・NDF のバージョン・前提を残した記録。既定のままと決めたことも含む。リポジトリの設定は対応の記録のファイル（.ndf/upgrades.json）に、PC と個人の設定はその PC に残す | — | — | `docs/ndf/detail/settings.md` |
| 設定の見回り | `setting_patrol` | `ndf supervisor` が、設定の調べで見つけたことから、人に出す設定の質問と、AI が決めるキーの Issue を、1 回の上限の中で選んで出す仕組み。「NDF の設定を行うか」に「行わない」と回答したリポジトリでは、設定の食い違い・値の誤り・古いキーだけを質問で知らせる | — | — | `docs/ndf/detail/queue.md` |
| 設定の質問 | `setting_question` | 守りの方針か、リポジトリの運用、使う人について人に聞き、回答から、属する設定の値をまとめて決める質問。どの設定のキーも、ちょうど 1 つの質問に属する | — | — | `docs/ndf/detail/settings.md` |
| 設定の食い違い | `setting_mismatch` | 設定の値が、リポジトリの事実から分かる開発の状況と合わないこと（リリースがあるのに段階が initial など）。規則は contracts/data/setting-mismatches.json が持ち、読めなかった事実では食い違いとしない | — | — | `docs/ndf/detail/settings.md` |
| 遊ぶ所 | `preview` | 作ったゲームを、マージの前に作業場所のテスト環境で動かして遊べるようにした場所。URL は質問の links に kind: preview で渡す | — | — | `docs/ndf/detail/beginner-mode.md` |
| 遊んで確かめる質問 | `ndf-ask:play` | ndf run のモード game が、作ったゲームが思ったとおりかを人に聞く質問。区分は ndf-ask:play で、人だけが選択肢で回答し、回答で PR へ進むか作り直すかが決まる。対象の Issue を変える検証リクエストとは別 | — | — | `docs/ndf/detail/beginner-mode.md` |
| 重ね方 | — | 同じキーを複数の設定のスコープに書いたときに 1 つの値へ決める決まり。上書き・下のキーごとに重ねる・小さい方・大きい方の 4 つがあり、キーごとに決める（#6247） | — | — | `docs/ndf/detail/settings.md` |
