# #4062: 環境変数の契約が、中継が子へ渡す変数をすべて持つ

元の Issue: https://github.com/devbasex/ai-plugins/issues/4062

正は Issue #4062 の本文で、この文書はその写しである。本文から作り直す。手で直さない。

この文書は、#4061・#4062・#4064 をまとめた要求仕様書（https://github.com/devbasex/ai-plugins/blob/af8a90fe984fe27f64ab9f6c7b35cd2e2dfee9dc/issues/issue-4061-4062-4064-requirements.md ）から、#4062 の分を書き直したものである（#5300 の移行で、要求仕様書を Issue ごとに 1 本にした）。受け入れ条件の番号は、まとめた設計書（[design.md](../4061-4062-4064/design.md)・[design-detail.md](../4061-4062-4064/design-detail.md)）が番号で指すので、まとめた文書の番号のまま残す。#4061 の要求は [../4061/requirements.md](../4061/requirements.md) にある。

中継が子へ渡す環境変数を環境変数の契約にすべて載せ、載せ漏れをテストで落とす。

## 何が起きたか

#4049 の設計（PR #4060）で見つけた。中継のラッパーが子へ渡す `NDF_RELAY_LAUNCH`（`relay/signals.py` の `LAUNCH_ENV`・`launch_env`）が、環境変数の契約 `plugins/ndf/contracts/domains/env.json` に無い。契約の要約は「コードは名前をこの表から引き、表に無い名前を読まない」と書くが、hook の経路は契約を import しない（`signals.py` の冒頭・決定 111）ため、名前を文字列で持ち、載せ漏れを落とす検査が無い。#4049 は同じ経路で `NDF_RELAY_SESSION` を足す。

## 種類

不具合の修正（契約の載せ漏れ）

## 対象範囲

含む:

- 中継の変数の環境変数の契約（`env.json` の行と `child` の列）と、ラッパーが子へ渡す名前と契約を結ぶテスト
- 生成文書（`plugins/ndf/docs/contracts/env.md`）の直し

含まない:

- 環境変数の契約に無いほかの名前の棚卸し（`NDF_RUN_ID` など。この課題の外）
- Codex（中継のラッパーは Claude Code だけを包む）

## 前提

- 前提 1: #4049 の実装の後に実装する。#4049 がラッパーから子へ子の会話の ID（`NDF_RELAY_SESSION`）を渡す
- 前提 3: `--resume` で起動し直した子の会話は、前の起動と同じ `session_id` を持つ（`wrapper.py` の `_start` が同じ会話の ID を渡す）
- 前提 4: NDF は普及のフェーズの前で、環境変数の契約を変えても互換の経路を持たない（MVV 版 11 の Value 4）

## 受け入れ条件

- [ ] 6. 環境変数の契約（`env.json`）に `NDF_RELAY_LAUNCH` の行があり、意味・値を入れる者・読む者・中継が起動する子への渡し方を持つ。`NDF_RELAY_DIR`・`NDF_RELAY_SESSION` の行も同じ項目を持つ
- [ ] 7. 中継のラッパーが子へ渡す環境変数の名前（`signals.launch_env` が返す名前）が、どれも契約の `relay` の行にあることをテストが確かめる。契約に無い名前を `launch_env` に足すとテストが落ちる
- [ ] 8. 生成文書 `plugins/ndf/docs/contracts/env.md` に 3 つの行が出る（`ndf check --write-spec` で作り、手で書かない）

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる。環境変数の契約の行が増え、中継の変数の子への渡し方が決まる。コマンドの引数と結果 JSON は変わらない |
| データ | 変わらない |
| 既存の振る舞い | 変わらない |

## 用語

| 用語 | 意味 |
| --- | --- |
| 中継のラッパー | 利用者の claude を包んで常駐し、文脈が大きくなった会話を区切って次の会話（セグメント）を起動し直し、子の質問を人やオーガナイザー（並列のレーンを束ねる会話）へ回す NDF の仕組み（`ndf relay run`） |
| 起動の ID | ラッパーが子を起動するたびに作る ID（`NDF_RELAY_LAUNCH`・`launch.json`）。止めた前の起動の hook を見分ける（#3814） |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/relay -q -n 4`（CI テストの設定があれば PR の CI の結果で決める） |
| 静的解析・型検査 | CI の既存のジョブ（PR の CI の結果で決める） |
| 生成文書 | `ndf check --write-spec` の後に差分が無いこと（CI の既存のジョブ） |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S2 | `NDF_RELAY_LAUNCH` を「使わないなら消す」 | #4062 の本文 | 使う（止めた前の起動を見分けるのに要る。前提 3）。載せる |

## リクエスト（原文）

「契約に載せ、意味・書き手・読み手を書く（または使わないなら消す）」

## 由来

- #4049 の設計（PR #4060）の中の範囲の外の発見
- 全体の方針: #4069（並列開発の全体の設計方針）
