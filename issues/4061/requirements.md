# #4061: 中継の子の hook だけが中継の保存先へ書き、入れ子の claude の hook は書かない

元の Issue: https://github.com/devbasex/ai-plugins/issues/4061

正は Issue #4061 の本文で、この文書はその写しである。本文から作り直す。手で直さない。

この文書は、#4061・#4062・#4064 をまとめた要求仕様書（https://github.com/devbasex/ai-plugins/blob/af8a90fe984fe27f64ab9f6c7b35cd2e2dfee9dc/issues/issue-4061-4062-4064-requirements.md ）から、#4061 の分を書き直したものである（#5300 の移行で、要求仕様書を Issue ごとに 1 本にした）。受け入れ条件の番号は、まとめた設計書（[design.md](../4061-4062-4064/design.md)・[design-detail.md](../4061-4062-4064/design-detail.md)）が番号で指すので、まとめた文書の番号のまま残す。#4062 の要求は [../4062/requirements.md](../4062/requirements.md) にある。

これまでは、NDF で作業中の会話の中から別に起動した Claude Code が、その会話の質問の記録を上書きすることがあった。この変更では、質問などを記録できるのを、その会話を実行している Claude Code に限る。

実装の言葉で言うと、中継のラッパーの子（中継の下で動く claude）の hook と、その子のシェルから起動した別の claude（入れ子の claude）の hook を見分け、中継の保存先へ書くのを子の会話の hook だけにする。

## 何が起きたか

2026-11-22、#4049 の設計（ https://github.com/devbasex/ai-plugins/pull/4060 ）で背景の作業の記録を起動ごとのファイルにする理由を調べる中で、範囲の外として見つけた。中継のラッパーの子のシェルから起動した claude（`ndf plan queue` の worker・`claude -p` など）は、環境変数 `NDF_RELAY_DIR`・`NDF_RELAY_LAUNCH` をそのまま引き継ぐ。止めた前の起動を見分ける起動の ID（#3814）も同じ値なので、入れ子の claude の hook は今の子の hook として通る。

2026-11-22 に main の `1c0b79b3e` で、中継の保存先へ書く・消す hook を読んで確かめた（パスは `plugins/ndf/src/ndf/domains/` からの相対）。

| guard | 事象 | 入れ子の claude で起きること | 場所 |
| --- | --- | --- | --- |
| `ask-forward` | PreToolUse（AskUserQuestion） | 親のラッパーの `question.json` を今の起動の質問として書き、オーガナイザーのレーンなら `questions/<レーン>.json` にも書く。ラッパーとオーガナイザーは、入れ子の claude の質問を子の質問として人へ回す | `hooks/guards/ask.py` |
| `ask-closed` | Stop・UserPromptSubmit | 入れ子の claude が応答を終えるたびに、子の回答待ちの質問を「閉じた」として消す。人が答える前に質問が消える | `hooks/guards/ask_clear.py` |
| `ask-answered` | PostToolUse（AskUserQuestion） | 同じ `tool_use_id` の質問だけを消すので、子の質問には当たらない（`tool_use_id` が違う） | 同上 |
| `relay-marker` | Stop | 入れ子の claude の最後の応答が次のセグメントのブロックを持てば、親の `next.json` を書く。ラッパーは子の会話を次のセグメントへ切り替える | `hooks/guards/relay_mark.py` |
| `context-limit` | PreToolUse | 入れ子の claude が運用上限を超えると、「次のセグメントのブロックを書いて終える」と案内する（入れ子の claude のブロックは中継に拾われない） | `hooks/guards/context_limit.py` |

中継の環境変数を外しているのは、アカウントの登録（`relay/account_login.py` の `AUTH_ENV`）だけである。lracct（#3604・#3864）の設計の問い 11（`issues/issue-3604-3864-design.md`）は、`ndf plan` の `claude -p` の子から中継の変数を外すかを「hook が何を書くかは確かめていない」ので変えないとし、確かめた結果で別の課題にするとした。この課題がその確かめである。

## 種類

不具合の修正（入れ子の claude が親のラッパーの状態を書き換える）

## 対象範囲

含む:

- 中継の保存先とオーガナイザーの質問の保存先へ書く・消す hook の guard（`ask-forward`・`ask-answered`・`ask-closed`・`relay-marker`・`relay-busy`）と、中継の下かで案内を変える `context-limit`
- 手順書（`plugins/ndf/skills/development-workflow/references/relay.md` の hook の一覧）と生成文書（`plugins/ndf/docs/contracts/env.md`・`hooks.md`）の直し

含まない:

- 入れ子の claude を起動する側（`ndf plan queue`・`ndf supervise`・`external-ai` の `claude -p`）の環境の組み立ての変更
- オーガナイザーの変数（`NDF_ORGANIZER_DIR`・`NDF_ORGANIZER_LANE`）を `ndf` のコマンドが読む経路（ゲートのリクエストなど）
- 環境変数の契約に無いほかの名前の棚卸し（`NDF_RUN_ID` など。この課題の外）
- Codex（中継のラッパーは Claude Code だけを包む）

## 前提

- 前提 1: #4049 の実装の後に実装する。#4049 がラッパーから子へ子の会話の ID（`NDF_RELAY_SESSION`）を渡し、`relay-busy` を足す
- 前提 2: Claude Code の hook の入力の `session_id` は、サブエージェントの中の hook でも親の会話と同じで、`claude -p` などで起動した別の claude では違う（#4049 の設計の「文脈と制約」。2026-11-22 に 2.1.330 で実測）
- 前提 3: `--resume` で起動し直した子の会話は、前の起動と同じ `session_id` を持つ（`wrapper.py` の `_start` が同じ会話の ID を渡す）
- 前提 4: NDF は普及のフェーズの前で、環境変数・hook のエントリポイントの契約を変えても互換の経路を持たない（MVV 版 11 の Value 4）

## 受け入れ条件

- [ ] 1. 中継の下で、hook の入力の `session_id` が子の会話の ID と違う会話（入れ子の claude）の hook は、中継の保存先のファイル（`question.json`・`next.json`・背景の作業の記録）を書かず、消さず、AskUserQuestion の質問をオーガナイザーの質問の保存先へも書かない。`context-limit` は中継の外の案内を出す
- [ ] 2. 子の会話の hook（サブエージェントの中の hook を含む）は、今のとおり質問を書き、閉じた質問を消し、次のセグメントのマーカーを書く。子の会話で中継の保存先が開けない（ディレクトリが消えた）ときは、質問を中継の外として通さずに拒否し、オーガナイザーの質問の保存先と知らせにも書かない
- [ ] 3. 止めた前の起動の hook（同じ会話の ID で、起動の ID が今の起動と違う）は、今のとおり今の起動の質問を書かず、消さない（#3814）
- [ ] 4. `NDF_RELAY_DIR` があり、子の会話の ID を受け取っていない会話（`NDF_RELAY_SESSION` が無いか空）の hook は、入れ子の claude と同じに扱い、中継の保存先とオーガナイザーの質問の保存先へ書かない。`NDF_RELAY_DIR` が無い会話は今のとおり中継の外として扱う
- [ ] 5. 1〜4 を、6 つの guard（`ask-forward`・`ask-answered`・`ask-closed`・`relay-marker`・`relay-busy`・`context-limit`）それぞれに、子の会話・入れ子の claude・止めた前の起動の 3 つの入力を hook のエントリポイントから流し、書いたファイルの有無と中身で確かめるテストがある

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない（コマンドの引数と結果 JSON は変わらない） |
| データ | 変わらない（シグナルファイルの形は今のとおり） |
| 既存の振る舞い | 入れ子の claude の質問は中継とオーガナイザーへ回らなくなる（入れ子の claude の画面に出るだけ）。旧いラッパー（子の会話の ID を渡さない）の下の新しい hook は、質問を中継へ回さない |

## 用語

| 用語 | 意味 |
| --- | --- |
| 中継のラッパー | 利用者の claude を包んで常駐し、文脈が大きくなった会話を区切って次の会話（セグメント）を起動し直し、子の質問を人やオーガナイザー（並列のレーンを束ねる会話）へ回す NDF の仕組み（`ndf relay run`） |
| guard | hook の中で事象ごとに呼ばれる判定の単位。拒否（`deny`）・変更要求（`pushback`。応答を続けさせる）・案内（`advise`）・通すのどれかを返す。同じ拒否が続くと拒否を案内へ下げる（数え手）。`fail_closed` の guard は締め切りの後も `on_deadline` で拒否を返せる |
| 知らせ | 質問を待つことを利用者の通知の宛先へ送る送信待ち（`outbox`） |
| 子の会話 | 中継のラッパーが起動した claude の会話。hook の入力の `session_id` がラッパーの渡した会話の ID と同じ。サブエージェントの中の hook も含む |
| 入れ子の claude | 子のシェルから起動した別の claude（`ndf plan queue` の worker・`claude -p` など）。中継の環境変数を引き継ぐが、`session_id` が違う |
| 起動の ID | ラッパーが子を起動するたびに作る ID（`NDF_RELAY_LAUNCH`・`launch.json`）。止めた前の起動の hook を見分ける（#3814） |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/hooks plugins/ndf/tests/domains/relay -q -n 4`（CI テストの設定があれば PR の CI の結果で決める） |
| 静的解析・型検査 | CI の既存のジョブ（PR の CI の結果で決める） |
| 生成文書 | `ndf check --write-spec` の後に差分が無いこと（CI の既存のジョブ） |
| 手動確認 | リリースの後、中継の下のレーンで `ndf plan queue` の worker が動く間に、子の回答待ちの質問が消えないこと・入れ子の claude の質問が `ndf relay ls` と計画のリクエストに出ないことを、ラッパーの記録（`log.jsonl`）で利用者が見る |

## リクエスト（原文）

「入れ子の claude の hook が親のラッパーの状態を書かない（子を起動する口で中継の環境変数を外すか、hook が自分の起動かを確かめる）」

## 由来

- #4049 の設計（PR #4060）の中の範囲の外の発見
- 全体の方針: #4069（並列開発の全体の設計方針）
