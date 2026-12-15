# 文書系 Skill との関係

**組み直しは、他の文書系 Skill の規約を書き写さず、セクションを指して従う。** ただし目的別ガイド（`purpose-*.md`）が「行わない」「使わない」とした事柄は、他の Skill の規約より先に効かせて当てない。この表は、それぞれの Skill が何を求めるか・組み直しのどの手順で読むか（または読まない理由）を持つ。

**文書系 Skill は、`description` が文書の執筆・組み直し・出所・保存先・版面・判断の材料のどれかを扱う Skill とする。** 文書を書く手順を自分で持つ Skill（`pr`・振り返り（`backlog-refinement` の `references/retrospective.md`）など）は、本文の形を自分で固定しているため、共通ルール K3 で扱う。

| Skill・参照 | 何を求めるか | 読む手順 |
| --- | --- | --- |
| [document-style](../../document-style/SKILL.md) | 書き方の規則 1〜12・セルフチェック | 手順 3（すべての文書形式。ソースが Markdown のとき） |
| [document-drafting](../../document-drafting/SKILL.md) と `references/type-*.md` | 必ず書くセクション・読み手が最初に問うこと | 手順 0（目的との対応）・手順 2（セクションを消さない） |
| `document-drafting` の [document-types.md](../../document-drafting/references/document-types.md) | 文書タイプの判定 | 手順 0 |
| `design` の [design-writing.md](../../design/references/design-writing.md) | 承認する人が読む欄（題・要約の段落・今の姿・解き方の全体像・決定の見出し・影響と危険）。`legacy-refactor` の設計文書は「`legacy-refactor` の書き方」の欄（目的・適用範囲・目指す姿・目指す姿の根拠） | 手順 2（動かさない） |
| `design` の [layout-common.md](../../design/references/layout-common.md)・`layout-<形>.md` | 版面で決める項目（見出しの階層・1 ページの情報量） | 手順 1（形式別ガイドから指される） |
| `release` の [form-slide.md](../../release/references/form-slide.md) | ページの文言・章扉・台本の尺 | 手順 1・3（文書形式がスライド） |
| `release` の [form-document.md](../../release/references/form-document.md)・[form-page.md](../../release/references/form-page.md)・[form-spreadsheet.md](../../release/references/form-spreadsheet.md) | 区切り（ページ・シートの単位） | 手順 1（文書形式が当たるとき） |
| [decision-request](../../decision-request/SKILL.md) | 判断を求める前に示す 5 項目 | 手順 2（目的が決議リクエスト・議論） |
| [document-sources](../../document-sources/SKILL.md) | 出典のセクションと区別の語 | 手順 2（出典のセクションを末尾に保つ）・手順 3（区別の語を消さない） |
| [problem-solving の negative-claims.md](../../problem-solving/references/negative-claims.md) | 否定の結論に探した跡を示す | 手順 3（目的が作業レポート） |
| [document-systems](../../document-systems/SKILL.md)・[google-workspace.md](../../document-systems/references/google-workspace.md) | 保存先からの取得と投稿 | 手順 0 の前（ソースが保存先にあるとき、取得だけ）。投稿は読まない（組み直しの外） |
| [document-systems の notion-writing.md](../../document-systems/references/notion-writing.md) | Notion の記法と、子ページを消さない編集 | 手順 2・3（ソースが Notion の記法のとき）。投稿は読まない |
| [layout-review](../../layout-review/SKILL.md) | 生成物の版面 | 読まない（生成の後の工程）。報告の「呼び出し先」に書く |
| [official-skills-autoloader](../../official-skills-autoloader/SKILL.md) | Office と PDF の生成 | 読まない（生成の手段） |

## 文書タイプと目的別ガイドの対応

**`documentation` モードの文書は、文書タイプ（`document-types.md` の 6 つ）から目的別ガイドを選ぶ。** 対応させた文書では、最初の章に `type-*.md` の「読み手が最初に問うこと」の回答を置く。目的別ガイドはその回答を書き写さずにセクションを指す。

| 文書タイプ | 目的別ガイド | 分かれ目 |
| --- | --- | --- |
| 提案・企画 | `purpose-decision.md`（未決の質問を含むなら `purpose-discussion.md`） | 読み手が採否を返すか、読み手と論点を決めるか |
| 決裁・稟議 | `purpose-decision.md` | — |
| 定例報告 | `purpose-report.md` | — |
| 指標定義 | `purpose-decided.md`（定義を変える提案なら `purpose-decision.md`） | 定義が決まっているか |
| 運用マニュアル | `purpose-manual.md` | — |
| 説明・研修 | `purpose-decided.md` | — |

## 規約が食い違ったとき

**SSOT の側に従う。** 組み直しの参照と他の Skill の規約が食い違ったら、他の Skill のセクションを SSOT として従い、食い違いを範囲外の課題として `out-of-scope` で残す。組み直しの中で他の Skill の規約を書き換えない。ただし目的別ガイド（`purpose-*.md`）が「行わない」「使わない」とした事柄は例外で、他の Skill の規約より先に効かせて当てない（3 行目と SKILL.md の手順 3。例: エッセイの対比を表へ置き換えない・文長の目安で文を分けない）。この例外は食い違いとして残さない。

## `document-style` と重なっていた規約

| 対象 | SSOT | もう片方の扱い |
| --- | --- | --- |
| 文書の長さ | ファイルの長さと分割: `document-style` のルール 9。章と文の長さ: `format-<形式>.md` | 単位が違うため両方に残し、互いに 1 行で指す |
| 文の長さ | `format-<形式>.md`（数え方は `lang-<言語>.md`） | `document-style` は持たない |
| 対比・列挙の形 | `document-style` のルール 8 | 組み直しの手順 3 はルール 8 を指す |
| 多義語 | `document-style` のルール 2 | 組み直しは手順 3 のセルフチェックの多義語の候補で見る |
