# 用語集: NDF の文書の組み直し（`ndf-document`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

書き上げた文書を文書形式と文書の目的に合わせて組み直すときの語。document-rebuild が持つ

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| 文書形式 | — | 文書を読ませる形。リポジトリの Markdown・文書・ページ・スライド・表計算。保存先（Notion・Confluence・Google Drive などのシステム）とは別の軸 | — | — | `plugins/ndf/skills/document-rebuild/SKILL.md` |
| 文書の目的 | — | 読み手にその文書で何をしてもらうか・何を渡すかの種類（決議リクエスト・議論・アジェンダ・小説・エッセイ・ブログ・作業レポート・論文など） | — | — | `docs/ndf/methodology.md` |
| 共通ルール | — | 文書形式と文書の目的に関わらず、組み直した文書が満たす決まり | — | — | `plugins/ndf/skills/document-rebuild/references/common.md` |
| キーワード | — | 文書の題・見出しと、本文で繰り返し使い、読み手がその文書の主題として受け取る語 | — | — | `plugins/ndf/skills/document-rebuild/SKILL.md` |
| 確定事項を伝える文書 | — | 確定した設計・報告書のように、結論が既に決まっている文書 | — | — | `plugins/ndf/skills/document-rebuild/references/purpose-discussion.md` |
| 議論用の文書 | — | 仕様案・提案書・論点の整理のように、まだ決まっていないことを読み手と決めるための文書 | — | — | `plugins/ndf/skills/document-rebuild/references/purpose-discussion.md` |
| 形式別ガイド | — | 文書形式 1 つについて、文章量の数え方と目安・題と見出しの付け方・呼び出し先を持つ document-rebuild の参照ファイル（references/format-<形式>.md） | — | — | `plugins/ndf/skills/document-rebuild/SKILL.md` |
| 目的別ガイド | — | 文書の目的 1 つについて、構成・文章量・見分ける手がかりを持つ document-rebuild の参照ファイル（references/purpose-<目的>.md） | — | — | `plugins/ndf/skills/document-rebuild/SKILL.md` |
| 読み手役 | — | 文書と、想定した読み手の説明と、通じない文の 4 つの型だけを渡され、会話や経緯を知らずに読む AI（サブエージェントか external-ai で呼ぶ別の CLI）。要点の言い直しと、読み手に通じない文の引用を返す | — | — | `plugins/ndf/skills/document-rebuild/SKILL.md` |
| 必要 | — | 何かが欠かせないこと。説明の文では `要る`・`要らない` と書かず、`必要`・`不要` と書く。コマンドの入出力や設定で定めた値（Factory の結果の `判断が要る`、Issue の棚卸しの区分の `追記が要る` など）は書き換えない。説明の文でその値を引くときはバッククォートで囲む。値そのものを報告や設定に書くときは、定めたとおりの文字列で書き、バッククォートで囲まない | 要る（単独）、要ら（単独）、要り（単独）、要れ（単独） | — | `docs/ndf/detail/queue.md` |
| 実行する | — | コマンド・スラッシュコマンド・手順を動かすこと。もう一度動かすときは `打ち直す` と書かず、文脈に合わせて `実行し直す`・`再実行` と書く | 打ち直 | — | `docs/ndf/detail/run.md` |
| まとめの文書 | — | 文書の断片から組み立てた文書と、用語集の元データから作る文書。設定（`.ndf/project.json` の `workflow.assembled_docs`）が `untracked` なら追跡しない。`release` なら追跡し、版上げの PR だけが組み立てて入れ、ふだんの PR は断片と元データだけを変える | — | — | `plugins/ndf/src/ndf/domains/records/assembled.py` |
| テーマ | `theme` | 人が続けて考える構想や業務の 1 つ。フォルダに置いた theme.md 1 本に、頭書き（id・status）・名前・ねらい・決めたことと理由・まだ決めていないこと・次に考えることと渡したものを残し、会話が消えても文書から続ける。形の SSOT は contracts/domains/theme.json で、ndf records theme check が欠けたセクション・知らない見出し・重なった ID を返す | — | — | `plugins/ndf/contracts/domains/theme.json` |
| 文書の断片 | — | 文書の一式をリポジトリに置くときの 1 つずつのファイル。段落・見出し・コードブロック・表の 1 行・箇条書きの 1 項目のどれか 1 つを 1 ファイル（`docs/<対象>/fragments/<文書のパス>/<順番>[-<名前>].md`）に持つ。順番の昇順に組み立てた文書（まとめの文書）は、設定で追跡しないか、版上げの PR だけが組み立てて入れる。書き足すときは既存の断片に行を足さず、新しい断片を足す | — | — | `plugins/ndf/src/ndf/domains/records/doc_parts_decide.py` |
| 決めた人のマーカー | `mark` | テーマの文書（theme.md）の「決めたことと理由」の行に付ける `[本人]` か `[AI]`。決めたことには決めた人を、理由には理由を言った人を書く。無い行は、分からないと読む | — | — | `plugins/ndf/contracts/domains/theme.json` |
