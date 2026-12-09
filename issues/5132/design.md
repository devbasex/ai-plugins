# 承認と判断の質問: 読み手役の確認の記録が無くても止めずに利用者へ届ける（#5132）

これまで、承認と判断の質問は、読み手役が確認した記録が無いと hook に止められていた。止められた質問は利用者に届かなかった（要求は [issue-5132-requirements.md](./issue-5132-requirements.md) ）。この設計では、hook の guard `reading-check` を外し、質問を記録の有無によらず通す。あわせて、この guard の結果を読んでいたレーンの拒否と、区分の接頭辞の保存先も直す。外部の調査は既存の形の延長のため省き、採らなかった案は決定の記録にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5132-requirements.md](./issue-5132-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

`AskUserQuestion` の PreToolUse には、これまで 2 つの guard が順に働いていた。変更の位置は `reading-check` と、その結果を読む `ask-forward` の 2 か所である。図の order は guard の表（`plugins/ndf/contracts/hooks/guards.json`）の呼ぶ順で、小さい順に呼ばれる。

質問の書き込み先は 2 つある。この文書では次のように呼ぶ。

| 呼び方 | 何か | 質問を書くファイル | 書く条件 |
| --- | --- | --- | --- |
| 中継 | AI の会話を子のプロセスとして起動し、子が出した質問を人か取りまとめ役へ届けるラッパー（`ndf relay`） | 中継の保存先（環境変数 `NDF_RELAY_DIR`）の `question.json` | 会話が中継の下で動いているとき |
| オーガナイザー | 並列開発の計画で、レーンの質問を受けて利用者に問うか自分で決める取りまとめ役 | オーガナイザーの保存先（`NDF_ORGANIZER_DIR`）の `questions/<レーン名>.json` | `NDF_ORGANIZER_DIR` と `NDF_ORGANIZER_LANE` があるとき |

計画のレーンは中継の下で動き、オーガナイザーの変数も持つので、両方へ書く。オーガナイザーのレーン（計画の外でオーガナイザーが動かすレーン。要求仕様書の用語）は、中継の下で動くときだけ中継へも書き、そうでなければオーガナイザーのファイルだけへ書く。

```mermaid
graph LR
    Q[AskUserQuestion] --> R[reading-check<br/>order 55]
    R -->|結果の語を持たせる| F[ask-forward<br/>order 60]
    F --> T[中継・オーガナイザー]
    R -.->|no_record・head_moved で拒否| X[利用者に届かない]
```

- `reading-check` は、区分つきの質問を `reading-checks.jsonl` の記録と突き合わせて止めていた。実装は `plugins/ndf/src/ndf/domains/hooks/guards/reading_check.py` にある。区分つきとは、`metadata.source` が `ndf-gate:` か `ndf-ask:` で始まることを指す
- `reading-check` は、結果の語（`ok`・`unreadable`・`no_head`・`no_record`・`head_moved`）をモジュールの変数に持たせていた。同じ実行の中で `ask-forward` が読めるようにするためである
- `ask-forward`（`.../guards/ask.py`）は、レーンでは `no_record`・`head_moved` の質問を拒否して回数を数えていた。通した質問のファイルには、結果の語（項目 `reading`）を足していた。区分の接頭辞も、`reading-check` の `params` から読んでいた
- 承認ゲートの質問かを決める `gate_question` も、同じ `params` から `ndf-gate:` を読んでいた。実装は `plugins/ndf/src/ndf/progress/plan/__init__.py` にある。guard を消すだけでは、この読み取りが落ちる
- 止められた質問が届くかは、レーンの内外で違っていた
  - レーンの外では、hook の共通の仕組みが、同じ guard の同じ理由の拒否を利用者の入力ごとに 2 回まで返していた（回数は `contracts/limits/hook.deny-repeat.json` の `attempts`）。3 回目は止めずに注意を付けて通していた。そのため、利用者に届くのは AI が同じ質問を 3 回出した後で、AI が 1・2 回目で諦めると届かなかった
  - レーンでは `ask-forward` が拒否していた。この guard は、同じ拒否を数えて通す仕組みの外（`fail_closed`・`deny_key` が `none`）にある。そのため、何回出しても届かなかった

`reading-check` の名前を持つ所は、guard を指すものと、記録の種類を指すものの 2 つに分かれる。記録の種類は、`reading-checks.jsonl` の行の形・スキーマ・保存先の表である。記録の種類は、guard を外した後も読み手役のステップと `ndf records reading` が使う。そのため、この設計では記録の種類を残す。

## 文脈と制約

- 利用者は 2026-12-02 に、読み手役を hook で強制する機能を削除すると決めた。読み手役そのもの（工程の中で文書を読ませる手順）の廃止は含まない（[要求仕様](./issue-5132-requirements.md)の「含まない」）
- 区分の無い質問をレーンで拒否する振る舞いと、guard の `ask-answered`・`ask-closed` は変えない
- 区分の接頭辞（`ndf-gate:`・`ndf-ask:`）は、`ask-forward`・`gate_question`・手順書が使う契約の値である。値は変えない
- hook は標準ライブラリだけで動く部分（表の `strict` が真の guard）と、依存を読む部分に分かれる。`ask-forward` は依存を読む部分に属する（`strict` が偽）。`kind_of` は文字列の先頭を比べるだけなので、移しても依存は増えない。`ask-forward` は `fail_closed` の guard で、例外を拒否にする。この性質は変えない
- 普及のフェーズまで後方互換は求めない（Value 4 の運用。守るのは代表のリポジトリの種類を扱えることだけ）
- 決定の「根拠」に引く Value の本文は、MVV の正本（[.ndf/mvv.md](../.ndf/mvv.md) 、バージョン 11）にある。各決定には、その Value が判断にどう効いたかを理由として書く
- 環境変数 `NDF_HOOK_OFF` に書く名前は、`frozenset` の所属で判定する（`plugins/ndf/src/ndf/domains/hooks/tables.py` の `is_off` ）。そのため `reading-check` と書き続けても何も起きない

## 解き方の全体像

```mermaid
graph LR
    Q[AskUserQuestion] --> F[ask-forward<br/>区分の接頭辞を params に持つ]
    F -->|区分つきは常に通す| T[中継・オーガナイザー]
    F -.->|レーンで区分なしだけ拒否| X[拒否と回数]
```

この設計では、次のようにする。

- guard `reading-check` を表と実装から消し、質問は読み手役の記録を調べずに `ask-forward` へ進める
- `ask-forward` は、レーンの区分なしの質問だけを拒否して数え、区分つきの質問は記録の有無によらず通す。質問のファイルに結果の語（`reading`）を書かない
- 区分の接頭辞は `ask-forward` の `params` が持つ。区分を見分ける関数は `ask.py` が持ち、`gate_question` も同じ `params` から読む
- 手順書と確定仕様は、hook が質問を止めることを前提にした記述を、止めない振る舞いに合わせる。読み手役のステップと、記録を作るコマンドは残す

## 構成要素

この設計では、各要素が次の責務を持つ。

| 要素 | この設計での責務 |
| --- | --- |
| `contracts/hooks/guards.json` の `ask-forward` | 区分の接頭辞（`gate_prefix`・`ask_prefix`）を `params` に持つ。要約から `reading-check` への言及を消す |
| `domains/hooks/guards/ask.py` | 区分の見分け（`kind_of`）と、レーンの区分なしの拒否・回数・上限の記録を持つ |
| `progress/plan/__init__.py` の `gate_question`・質問の項目の一覧 | 接頭辞を `ask-forward` の `params` から読む（コードは変えず、説明の文だけ直す。決定 2）。質問のファイルから `reading` の項目を外す |
| `contracts/hooks/runtimes.json` | `reading-check` の行（Codex に Tool が無い理由）を消す |
| 手順書・確定仕様（下の「`reading-check` の当たりの判定」） | hook が止める前提の文を直す |

## 決定の記録

### 決定 1: 質問を利用者へ届けるため、読み手役の記録を hook の通過条件にしない

- **質問**: 記録が無い質問を止める guard を、外すか、止めずに助言だけ出す形へ下げるか
- **選んだ案**: guard を外す。質問は記録を調べずに通す
- 採らなかった案: 止めずに「読み手役に読ませるとよい」と助言を付けて通す（利用者が機能の削除を決めており、助言も記録を調べる処理と guard の保守を残す）
- 採らなかった案: 止める回数を増やして最後に通す（レーンの外では、これまでも同じ質問の 3 回目は注意つきで通していた。それでも 2 回目までは利用者に届かず、レーンでは何回出しても届かなかった。回数を増やすと届くまでがさらに遅れる）
- **代償**: 読み手に通じない質問の文を、hook は検出しなくなる。用語集の整理と、工程の中の読み手役のステップが防ぐ範囲に頼る
- 根拠: Value 1 / Value 3（MVV バージョン 11）。人の判断を求める質問を確実に利用者へ届け、同じ質問が出した回数やレーンの内外で届いたり届かなかったりしないようにするため。利用者の判断（2026-12-02）

### 決定 2: 区分の接頭辞を `reading-check` の `params` から外すため、`ask-forward` の `params` へ移す

- **質問**: 消す guard が持っていた接頭辞を、どこへ置くか
- **選んだ案**: `ask-forward` の `params` に `gate_prefix`・`ask_prefix` を移し、`kind_of` を `ask.py` に置く。`gate_question` は、`gate_prefix` を持つ guard を表から探すコードで、項目の名前を見ない。そのため、`gate_question` のコードは変えずに `ask-forward` の項目を見つける。直すのは「接頭辞は guard `reading-check` の `params` が持つ」という説明の文だけである
- 採らなかった案: 新しい契約のファイルを作る（読むのは `ask-forward` と `gate_question` の 2 か所だけで、guard の表で足りる）
- 採らなかった案: `reading_check.py` を区分の関数だけ残す（guard が無いのに guard の名前のモジュールが残り、読む人が guard の有無を誤る）
- **代償**: `gate_question` が guard の表の `ask-forward` の項目に依存する。表の項目名を直すときは、この読み取りも確かめる
- 根拠: Value 8（MVV バージョン 11）。区分の接頭辞を、それを使う guard の項目に置き、使わない guard に持たせないため

### 決定 3: 読む側の無い値を持たないため、質問のファイルに結果の語を書かない

- **質問**: 通した質問に足していた `reading` の項目を残すか
- **選んだ案**: 書かない。`plan/__init__.py` の項目の一覧からも外す
- 採らなかった案: `unreadable` などの固定の値を書き続ける（調べる処理が無く、読み手がいない値になる）
- **代償**: 計画の質問のリクエストから、読み手役の確認の有無を後から調べられなくなる
- 根拠: Value 6（MVV バージョン 11）。読み手のいない値を書き続けて記録を散らかさないため

### 決定 4: 範囲を hook に絞るため、読み手役のステップと記録のコマンドを残す

- **質問**: 記録を作るコマンドと、手順書の決まりを残すか。コマンドは `ndf document-rebuild gate`・`ndf records reading add`・`ndf records reading check` である
- **選んだ案**: コマンドとステップは残す。手順書は、hook を通すために記録を作る・確かめる手順を外す。承認ゲートの質問を出す前の `check` は、質問と回答のコマンドが同じ対象を指すかを確かめるために残す。読み手役のステップが何のためにあるかは、承認資料を読み手に通じる文にするため、と書く。承認の質問の出し方は次のとおり書き直す

承認ゲートの質問を作るコマンドは、場面によって違う。

- **工程が自動で承認ゲートへ進んだとき**: `ndf document-rebuild gate` が作る。このコマンドは、承認資料と質問を作って読み手役に読ませる。質問は状態の保存先の `questions.json` に書き、そのパスを結果の `outputs.questions` に返す。工程の中では、承認ゲートの直前にある「読み手役のステップ」（設計では `design-reading`）がこのコマンドを打つ
- **`ndf progress finish` で手で終えて回答待ちにした工程**: このステップが流れず、`ndf progress reread` も断る。そのため、`outputs.questions` は無い。根拠は [approval-answer.md](../plugins/ndf/skills/development-workflow/references/approval-answer.md) の「手で終えた設計の質問を読み手役の確認に通す」と「デプロイなしで終える承認」にある

手順書は場面ごとに次のように書き直す。

| 場面 | これまでの手順書 | この設計での手順書 |
| --- | --- | --- |
| 工程の承認ゲートで質問を出す | `ndf records reading check --questions-out` で記録と突き合わせ、返った質問を出す | `ndf records reading check` に、回答のコマンド（`routes`）と提示資料の隣の対象のファイルから HEAD・マージ先・題と本文のハッシュを渡し、成功したときに書き出された質問を 1 字も変えずに出す。記録との違いで止まれば `ndf progress reread` で作り直す。`questions.json` は後から更新されず、HEAD を変えずに題や本文が直されると、古い質問と新しい回答のコマンドが組み合わさるため（PR #5170 のレビューの指摘で、`check` を打たない案から改めた） |
| 工程の外で承認を求める（会話のセッションのリリースなど） | `ndf document-rebuild gate` を打ち、記録と突き合わせてから出す | これまでどおり。`ndf document-rebuild gate` を打ち、`ndf records reading check` が成功したときに書き出された質問をそのまま出す |
| `finish` で手で終えた設計の回答待ち | `ndf records reading check --gate design` で対象と記録を確かめる。記録が無ければ `ndf document-rebuild gate --no-doc-fix` で読み手役に記録させ、`check` を打ち直してから、書き出された質問を出す | 新しい一時ファイルを出力先にして、`ndf records reading check` を 1 回打つ（コマンドは表の下）。結果ごとの扱いは表の下の 2 つ目の表のとおり |
| `finish` で手で終えたデプロイなしの回答待ち（人が会話している実行） | 質問を出す前に止まり、問えない理由と承認資料のパスを利用者へ報告する | これまでどおり止まって報告する。止まる理由は、hook ではなく、リリースせずに終えてよいかを問う質問を作るコマンドが無いことである（`ndf records reading check --gate release` はリリースを承認する質問を作り、中身が違う）。手順書の理由の文だけを直す |
| 判断の質問（`ndf-ask:`） | 質問を JSON に書き、`ndf records reading add` で記録してから出す | 記録せずに出す。`ndf records reading add` は任意の確かめとして残す |

`finish` で手で終えた設計の回答待ちでは、次のコマンドを 1 回打つ。

```bash
ndf records reading check --gate design --pr <設計 PR> --questions-out <ファイル> --head … --base … --title-sha256 … --body-sha256 …
```

結果ごとに次のとおり扱う。

| 結果 | 扱い |
| --- | --- |
| 次のどちらかで、今回の出力先に質問のファイルが書かれたとき。(1) 成功した。(2) 読み手役の記録の状態を示す語（`no_record`: 記録が無い、`head_moved`: 記録の後に PR の head が動いた、`material_changed`: 記録の後に承認資料が変わった）だけで止まった | そのファイルの質問を 1 字も変えずに出す。記録を作るための `gate` は打たない |
| `changed` で止まったとき（承認資料で見た対象の PR・head・マージ先などが、今の PR と違う。記録を照らす前に止まる） | これまでどおり `ndf progress next` から承認資料と `routes`（回答ごとに打つコマンドの一覧）を取り直して打ち直す |
| PR を読めない・ファイルを書けないなど、ほかの理由で止まったとき。質問のファイルが無いとき | 質問を出さず、止まった理由を利用者へ報告する |

- `ndf progress reread` は残す。使うのは、承認ゲートで待っている間に承認の対象（PR の head や承認資料）が変わったときだけである。読み手役のステップを打ち直して、今の対象で承認資料と質問を作り直し、承認ゲートの待ちを新しい質問で出し直す。hook を通すために打つ手順は消す。要求仕様の未決「`ndf progress reread` をどう直すか」への答えは、「コマンドは変えず、手順書から hook を通すための使い方を消し、対象が変わったときの使い方だけを残す」である
- 採らなかった案: コマンドと `reading-checks.jsonl` を消す（工程のステップが同じ経路で承認資料の記録を書くため、範囲が承認資料の作り方まで広がる。要求仕様でも読み手役そのものの廃止は含まない）
- **代償**: `ndf records reading add`・`ndf records reading check` を、hook を通すために呼ぶ必要は無くなる。使われ方は、NDF の Skill とコマンドの使われ方を定期的に見直す次の棚卸しで見る
- 根拠: Value 3（MVV バージョン 11）。承認の質問を作る手順を場面ごとに 1 つに決め、同じ場面で同じ質問が出るようにするため。要求仕様の「含まない」

## `reading-check` の当たりの判定

`grep -rn 'reading-check'`（`issues/`・`docs/archive/`・`docs/development-history/` を除く。2026-12-02、この worktree）の当たりを、ファイルごとに判定する。この検索は記録のファイル名 `reading-checks.jsonl` と、仕様の文書名 `ndf-reading-check-before-approval-gate.md` の一部にも当たる。判定の規則は 2 つである。hook の guard を指す行は直し、記録の種類・ファイル名・文書名を指す行は残す。ファイルの中の行ごとの判定は、実装で当たりを 1 行ずつ読んで行う。

| ファイル（当たりの数） | 何を指すか | 判定 |
| --- | --- | --- |
| `plugins/ndf/contracts/hooks/guards.json`（2） | guard の項目と `ask-forward` の要約 | 直す |
| `plugins/ndf/contracts/hooks/runtimes.json`（1） | guard の Codex の行 | 直す（消す） |
| `plugins/ndf/src/ndf/domains/hooks/guards/reading_check.py`（3） | guard の実装 | 直す（ファイルを消す） |
| `plugins/ndf/src/ndf/domains/hooks/guards/ask.py`（2） | 結果の語を読む記述 | 直す |
| `plugins/ndf/src/ndf/progress/plan/__init__.py`（1） | 接頭辞の出所の説明 | 直す |
| `plugins/ndf/tests/domains/hooks/test_reading_check.py`（2） | guard のテスト | 直す（ファイルを消す） |
| `plugins/ndf/tests/domains/hooks/test_budget.py`（2）・`test_guards.py`（1）・`test_env_key_guards.py`（1） | guard の予算の期待値・コメント | 直す |
| `plugins/ndf/skills/development-workflow/references/asking.md`（3） | guard の説明と止めない例外 | 直す（「質問の前に調べること」を、記録を調べない説明に書き換える） |
| `plugins/ndf/skills/launch-config/SKILL.md`（1） | 「記録が無いと guard が止める」 | 直す |
| `plugins/ndf/skills/document-rebuild/SKILL.md`（1） | 承認ゲートの前のステップが書く記録（`reading-checks.jsonl`）の名前 | 残す |
| `plugins/ndf/skills/development-workflow/references/approval-request.md`・`approval-answer.md`（`reading-check` の語は無い。guard の止めを前提にする行が、前者の 441・476・489 行目と後者の 242 行目にある） | 質問の前の確かめと、止められたときの打ち直し | 直す（grep に当たらないが、guard の止めを前提にする行） |
| `docs/ndf-plugin-reference.md`（4） | guard の説明と一覧 | 直す |
| `docs/specifications/ndf-writing-criteria-and-reading-check.md`（10）・`ndf-reading-check-before-approval-gate.md`（9） | guard の振る舞いと決定 | 直す（hook の節を、外した事実と理由に置き換える） |
| `docs/specifications/ndf-relay-pending-question-guard.md`（1）・`ndf-parallel-unattended-progress.md`（`reading_check.py` の名前が 1） | `ask-forward` の前提・触るファイルの表 | 直す |
| `docs/specifications/ndf-document-rebuild.md`（2）・`ndf-document-rebuild-default-launch.md`（2）・`ndf-development-document-roles.md`（1）・`ndf-workflow-unit-and-gates.md`（1）・`ndf-release-approval-on-pr.md`（1）・`ndf-release-approval-from-settings.md`（1）・`cross-review-impact-severity.md`（1） | 別の仕様から、読み手役の仕様への参照 | 残す（参照先の文書の題は変えない） |
| `docs/specifications/README.md`（2） | 仕様の一覧の説明 | 直す（説明の中の hook の語だけ） |
| `docs/specifications/ndf-internal-data-versions.md`（2） | 記録の種類の名前 | 残す |
| `plugins/ndf/src/ndf/domains/records/reading.py`（5）・`domains/docrebuild/gate.py`（1）・`contracts/internal.py`（1）・`contracts/schemas/internal/reading-check.schema.json`（2）・`reading-docs.schema.json`（1）・`contracts/data/internal-names.json`（3）・`contracts/domains/ndf-files.json`（1）・`docs/contracts/files.md`（1）・`tests/contracts/test_internal.py`（3）・`tests/domains/docrebuild/test_docrebuild_gate.py`（1） | 記録の種類・保存先の名前 | 残す（決定 4） |
| `scripts/ndf-next-parity/parity/field/local-logs.md`（1） | 過去の実測の記録 | 残す |

## 影響と危険

- **働く範囲**: プラグインを入れたすべてのリポジトリの会話で働く。質問が通るようになるのは、承認と判断の質問すべてである
- **プロジェクトごとに違うもの**: 無し。区分の接頭辞は NDF の契約の値で、プロジェクトの設定では変えない
- **当たるモード**: すべて。hook は工程のモードを見ない
- **壊れうる箇所**: `gate_question` が接頭辞を引けなくなると、承認ゲートの質問への回答が承認ゲートの回答として記録されない（受け入れ条件 11）。レーンの区分なしの拒否は `reading_check` の定数を参照していたため、参照を直し忘れると拒否の理由に空の語が出る（受け入れ条件 9）

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 工程と hook は種類に依らず同じ | 質問が記録の有無によらず利用者へ届く | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上 | 同上 | 無し |

### このリポジトリだけの事情

- 無し（guard の表・手順書・確定仕様はすべて NDF の配布物で、このリポジトリ固有の値を持たない）

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・2・3 | レーンの外で、区分つきの質問を記録が無い・head が動いた状態で出しても、hook が拒否を返さない | guard を表へ戻す、または `ask-forward` に記録の検査を足すと落ちる |
| 4 | 計画のレーン（中継の下で、オーガナイザーの変数を持つ）で、記録の無い区分つきの質問が、中継の `question.json` とオーガナイザーの `questions/<レーン名>.json` の両方へ書かれる | 区分つきの質問を拒否する側へ戻すと落ちる。どちらかへ書かないと落ちる |
| 5 | オーガナイザーのレーン（中継の下でない）で、記録の無い区分つきの質問が、オーガナイザーの `questions/<レーン名>.json` へ書かれる。中継の保存先が無いので `question.json` は無い | 区分つきの質問を拒否する側へ戻すと落ちる |
| 6 | レーンで区分つきの質問を続けて出しても、拒否の回数が増えず `denied.json` が無い | 区分つきの経路で回数を数えるように戻すと落ちる |
| 7 | guard の表に `reading-check` の名前が無く、表の各項目の module が実在する | 表に項目だけ残す、または module を消し忘れると落ちる |
| 8 | 拒否の理由の全文に、読み手役の確認の記録を求める語（`ndf records reading add`）が出ない | 理由の文を残すと落ちる |
| 9・10 | レーンの区分なしの質問は拒否され、レーンの外の区分なしの質問は通る | 区分なしの拒否を外す、または外でも拒否すると落ちる |
| 11 | 承認ゲートの質問（区分 `ndf-gate:`）への回答が承認ゲートの回答として記録され、判断の質問（`ndf-ask:`）は記録されない | `gate_question` の接頭辞の読み取りを壊すと落ちる |
| 12 | 上の判定表の「直す」のファイルに、hook が質問を止める前提の文が無い（レビューで読んで確かめる。文言を照合するテストは書かない） | — |

## 設計の結果

詳細設計は [issue-5132-design-detail.md](./issue-5132-design-detail.md) にある。既存の関数のシグネチャを 1 つ変えるため、別ファイルにした。

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5132 | 実装する | — | `plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/contracts/hooks/runtimes.json`、`plugins/ndf/contracts/limits/hook.git-rev-parse.json`、`plugins/ndf/src/ndf/domains/hooks/guards/reading_check.py`、`plugins/ndf/src/ndf/domains/hooks/guards/ask.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/tests/domains/hooks/test_reading_check.py`、`plugins/ndf/tests/domains/hooks/test_ask_forward_lane.py`、`plugins/ndf/tests/domains/hooks/test_budget.py`、`plugins/ndf/tests/domains/hooks/test_guards.py`、`plugins/ndf/tests/domains/hooks/test_env_key_guards.py`、`plugins/ndf/tests/core/test_places.py`、`plugins/ndf/skills/development-workflow/references/asking.md`、`plugins/ndf/skills/launch-config/SKILL.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`plugins/ndf/skills/development-workflow/references/approval-answer.md`、`docs/ndf-plugin-reference.md`、`docs/specifications/ndf-writing-criteria-and-reading-check.md`、`docs/specifications/ndf-reading-check-before-approval-gate.md`、`docs/specifications/ndf-relay-pending-question-guard.md`、`docs/specifications/ndf-parallel-unattended-progress.md`、`docs/specifications/README.md`、`scripts/pytest-shard-seconds.json` |

触るファイルのうち、次の 2 つは触る理由を補う。

- `plugins/ndf/tests/core/test_places.py` の 1 行（480 行目）は `reading_check._tracked` を呼ぶ。この行は、別の Git ディレクトリを指す linked worktree で、guard が PR の head（git のリモート追跡ブランチ）を読まずに空を返すことを確かめている。guard と一緒に、この振る舞いも無くなるので、行を消す。同じ試験のほかの行が、`strict.main_dir_of`（作業ディレクトリからメインディレクトリを求める関数）などの同じ場面の振る舞いを確かめ続ける
- `scripts/pytest-shard-seconds.json` は、CI でテストを分けて並べるための各テストのファイルの所要時間の表である。消す `test_reading_check.py` の行を消すために触る

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| `hook.git-rev-parse` の上限の読み手 | この上限は、hook が git を 1 回起動して参照を読む時間の上限（0.4 秒、`plugins/ndf/contracts/limits/hook.git-rev-parse.json`）である。2026-12-02 の検索では、値を読むコードは `reading_check.py` だけだった。上限のファイルの `read_by` には `ndf.domains.hooks.budget` も載っている。実装の最初に `budget` が実際に読むかを確かめ、読まなければ上限のファイルも消す。読むなら `read_by` から `reading_check` だけを外す。同じ PR の #5133 の設計（[issue-5133-design.md](./issue-5133-design.md)）は、hook で git を起動しないので、この上限を使わない |

## 外部の調査

省く: 既存の形の延長（hook の guard を 1 つ外し、同じ表の別の項目へ値を移す）で、形がプロジェクトの中の取り決めだけで決まる
