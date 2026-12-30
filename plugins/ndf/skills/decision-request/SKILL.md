---
name: decision-request
description: "Before asking the user to decide or approve, lay out the findings, the evidence, what each option changes, and a recommendation with its reason. Use when a question, choice or approval is about to be put to the user（判断を仰ぐ・承認を求める・選択肢を示す・確認の質問）."
---

# 判断を求める前に材料を示す

**利用者に判断を求めるときは、先に判断の材料を示す。** 選択肢だけを並べて聞くと、利用者は
何が起きたかを知らないまま選ぶことになるか、聞き返して材料を引き出すことになる。どちらも、
材料を持っている側が先に出せば起きない。

## 当たる場面

**判断・承認・選択を利用者に求める場面**に当たる。利用者へ問ってよいのは、質問の区分（承認ゲート `ndf-gate:<番号>`・
レッドライン `ndf-ask:redline:<番号>`・`.ndf/ask.json` が許す `ndf-ask:<名前>`）に当たるときだけである。区分の表と付け方の SSOT は
`development-workflow` の `references/asking.md` にあり、ここには写さない。**区分の無い判断は問わない。** 下の「示すもの」と同じ材料から
自分で決めて進み、決めたことと理由を報告に 1 行で書く（形は `asking.md` の「例」）。

| 場面 | 例 |
| --- | --- |
| 承認ゲート | 設計の承認・リリースの前（`ndf-gate:1` / `ndf-gate:2`） |
| レッドラインの操作 | 強制 push・他のリポジトリへの起票・`.ndf/` の書き換え（`ndf-ask:redline:<番号>`） |
| 区分に当たる質問 | 有料の資源の起動（`ndf-ask:cost`）・会話の中で済ませられないログイン（`ndf-ask:human-action`） |
| 下位の担当が「判断が要る」で止まった | 実装の担当が、設計に無い前提に当たって止まった。会話が区分に当たるかを見て、当たらなければ決める |

**材料から 1 つに決まるなら聞かない。** 慣例の既定があるもの、コードや記録を読めば決まるものは、
決めて進み、決めたことを報告に書く。

## 質問の出し方

**利用者に判断を求めるときは、`ndf ask` か AskUserQuestion で質問する。報告の本文に質問を埋め込まない。** 「この形でよければ進めます」の
ような本文の質問は返事が漏れ、判断待ちのまま残る。本文で回答を待って終えると、Stop の hook の guard `stop-wait` が
変更を要求する。

道は、会話を起動したフロント（環境変数 `NDF_ASK_SCREEN`。nd-factory が渡す）があるかで分かれる。表の SSOT は `asking.md` の「フロントがある会話とない会話」にある。

**フロントがある会話（nd-factory）**: AskUserQuestion を使わない。

- **区分 `ndf-ask:` の付く質問は、`ndf ask` で出す。** 下の「`ndf ask` で聞く」に従う。質問はフロントに並ぶ
- **承認ゲート（`ndf-gate:<番号>`）は問わない。** `ndf run` の承認待ちとして、承認の材料つきでフロントに出る（`ndf supervisor --status` の `asking` の行）。応答を終え、フロントの回答で `ndf supervisor --approve`・`--reject` が打たれるのを待つ
- 複数を選ぶ質問だけは `ndf ask` が受けないので、AskUserQuestion で聞く
- ほかを AskUserQuestion で呼ぶと、承認ゲートと区分の無い質問も含めて hook の guard `ask-redirect` が止め、道を案内する。区分の無い質問は、区分の表から `ndf-ask:<名前>` を選んで出す。`ndf ask` が失敗して出せないときだけ、同じ質問を AskUserQuestion で呼び直す（同じ拒否が続くと通る）

**フロントが無い会話（ほか）**: 承認ゲートは AskUserQuestion に `metadata.source: ndf-gate:<番号>` を付けて問う。区分 `ndf-ask:` の付く質問は AskUserQuestion か `ndf ask` で出す（`ndf ask` は AskUserQuestion へそのまま渡せる入力を返す）。

**どちらの会話でも**:

- **人に操作してもらう確認（本人だけが持つ権限での操作など）は、質問でなく検証リクエストで出す。** 書式は `development-workflow` の [verification-request.md](../development-workflow/references/verification-request.md) にある。決めるだけのものは質問で出す
- **推奨を 1 番目の選択肢にする。** 承認ゲートでも並びだけを入れ替える
- **例外はログインの待ちだけ。** 認可の URL を本文に出し、許可されるか、認可コードか戻り先の URL が貼られるのを待つ（AskUserQuestion を通さない）。手順は `url-login` の Skill（[SKILL.md](../url-login/SKILL.md)）が持つ

## `ndf ask` で聞く

下の「示すもの」を 1 つの JSON にして `ndf ask open` の標準入力へ渡す。**材料はすべて JSON の中に書く。** フロントのある会話では、人は質問だけを読んで決めるので、会話の本文に書いた材料は届かない。フロントの無い会話では、`ndf ask` がこの JSON から、本文に書く全文を組んで返す。
承認ゲート（`ndf-gate:<番号>`）の質問は受けない。マージとリリースの承認は `ndf run <番号> --approve`・`--reject` で行う。

```bash
ndf ask open --language ja <<'JSON'
{
  "source": "ndf-ask:cost",
  "asks_for": "choice",
  "target": {"kind": "github", "place": "#123", "title": "負荷の確かめを自動で流す"},
  "background": "新しい検索の処理が、同時に 100 人が使っても遅くならないかを確かめる作業の話。確かめを「負荷の確かめ」と呼ぶ",
  "happens_next": "選んだ環境で、今日の夕方に 1 回目の確かめを流す",
  "materials": [
    {"kind": "url", "place": "https://docs.example.com/load-plan", "title": "負荷の確かめの計画", "version": "2026-12-29 に更新したもの"}
  ],
  "question": "負荷の確かめに有料の環境を足すか",
  "blocked": "負荷の確かめを始められない",
  "findings": ["手元では 1 回に 3 時間かかる", "有料の環境は 1 時間 0.3 ドル"],
  "evidence": [
    {"kind": "output", "ref": "/tmp/load.txt", "command": "python3 tools/load.py"}
  ],
  "options": [
    {"label": "足さない", "changes": "費用は増えない。確かめは 1 日 2 回まで"},
    {"label": "足す", "changes": "月 10 ドル増える。確かめは 10 分で終わる"}
  ],
  "recommendation": {"option": "足さない", "reason": "確かめは今週だけで、2 回で足りる"},
  "changes_if": "確かめを毎日続けるなら足す",
  "reversible": "いつでも足せる"
}
JSON
```

**先頭の 4 項目（`asks_for`・`target`・`background`・`happens_next`）は、どれも省けない。** 欠けるか空なら、足りない項目と書き方が返り、質問は出ない。人が読む形は `ndf ask show <ID>` で見られる。

対象（`target`）は 1 件、資料（`materials`）は何件でも書ける（省いてよい）。どちらも `kind`・`place`・`title` を持ち、開けるかを `ndf ask` が出す前に確かめる。

| `kind` | 使うとき | `place` に書くもの | 確かめること |
| --- | --- | --- | --- |
| `github` | GitHub にあるもの | リポジトリのパス（`docs/plan.md:10-40` のように行の範囲を付けてよい）・`#<番号>`・`<所有者>/<リポジトリ>#<番号>`・GitHub の URL | 在るか。ファイルは push 済みか。URL はコミットで固定する |
| `inline` | 手元にしか無いファイル | 手元のファイルのパス（行の範囲を付けてよい） | 文字のファイルか。全文を質問の中に載せるので、大きければ行の範囲で絞る |
| `url` | GitHub の外の文書（共有文書など） | URL。`version`（いつの内容か）も必ず書く | 形だけ。開けるかは確かめず、そのことが質問の中に出る |

- 根拠（`evidence`）は、`kind` が `github` か `inline` の対象か資料があれば省ける。ファイルを指す根拠（`file`）も push 済みでなければ断られる。push するか、`inline` の資料にする
- 根拠の抜粋は `ndf ask` が実物から取る。自分で書き写さない
- 承認を頼む（`asks_for` が `approval`）文に挙げたファイルと URL は、対象・資料・根拠のどれかにも入れる
- シークレットの値を、文にも資料にも書かない。定義したシークレットの値は伏せて出るが、知らない形の値は残る
- `--language` には、読む人の言語のコード（`ja` など）を渡す。その言語で書いていない文があれば、質問を出さない
- 指す先の無い言い方（「この案」「前回の件」）と、題も説明も無い番号（`#123` だけ）を書かない。番号は `#123「題」` と書くか、対象・資料・根拠に挙げる
- 止めたときは、直す所と書き直し方が全部まとめて `items` に返る。止めずに知らせるだけのときは `metrics.notices` に返る
- 選択肢には、比べる観点（`compare`。観点の名前と値）と見本（`sample`）を付けてよい
- 結果の `next`（`ndf ask wait <ID>`）を Bash の `run_in_background`（`timeout` は 7200000）で打ち、応答を終える。終わったら、`metrics.delivered` が `true` なら回答に従って続きを始め、`next` があれば待ち直す。回答を待つと書いて応答を終えてよい（`stop-wait` は止めない）
- 会話を再開したときは、止まっている間に来た回答を hook が 1 回だけ渡す。回答が渡されなかった質問は、同じコマンドで待ち直す
- 出した質問の説明を足すか書き誤りを直すときは、取り下げずに `ndf ask revise <ID> --reason <理由> --language <言語>` で直す。直せる項目と、取り下げて出し直す場合は `development-workflow` の [asking.md](../development-workflow/references/asking.md) の「出した質問を直すとき」にある
- 自分で決められるようになったら `ndf ask retract <ID> --reason <理由>` で取り下げる
- `metrics.receiver` が `none` なら `AskUserQuestion` で聞く。質問は、設定の値を選ぶもの（`ndf-ask:setting`）のほかは残っていない。`metrics.material_text`（質問の全文）を応答の本文に書き、`metrics.ask_user_question` をそのまま入力にする

## 示すもの

**次の 7 つを、質問と一緒に示す。** 書く場所は、下の「置く場所」で決まる。今の状態と、選んだ後に変わることは、
[文書の書き方の基準の「現状と改善の案の書き分け」](../../contracts/data/writing-criteria.md#現状と改善の案の書き分け)に従って書き分ける。

| # | 項目 | 書くこと | `ndf ask` の項目 |
| ---: | --- | --- | --- |
| 1 | 何を頼んでいるか | 承認か選択か。質問を 1 文で。決めないと何が止まっているか | `asks_for`・`question`・`blocked` |
| 2 | 対象と背景 | 何についての話か。対象の文書か Issue の場所と、初めて読む人に必要な説明（用語を含む） | `target`・`background` |
| 3 | すぐ起きること | 承認する（選ぶ）と、次に何が始まるか | `happens_next` |
| 4 | 分かったこと | 調べた事実。数値・出力・再現の結果など、確かめたものだけ | `findings` |
| 5 | 根拠と資料の場所 | ファイルのパス・Pull Request や Issue の URL・実行したコマンド。利用者が自分で開けるように書く | `evidence`・`materials` |
| 6 | 選択肢ごとに何が変わるか | 得るもの・失うもの・後に残る作業・取り消せるか。選択肢どうしを同じ観点で並べる | `options`・`reversible` |
| 7 | 推奨とその理由 | どれを勧めるか、なぜか。勧めないなら勧めない理由。まだ確かめていないことと、それで推奨が変わりうるか | `recommendation`・`changes_if` |

**推奨は理由と一緒に書く。** 選択肢に「推奨」のマーカーを付けるだけでは、利用者はマーカーの根拠を確かめ
られない。

**下位の担当の報告は、そのまま渡さない。** 報告の要点を自分で確かめ、上の 7 つへ組み直す。
報告が複数あるときは、共通の原因と個別の問題を分けて書く。

**比較や図をファイルに書いたときは**、`document-style` の[ルール 13](../document-style/SKILL.md#13-人に見せる報告比較図は相手が開ける形で渡す)のとおりに、URL かファイルのパスで示す。

## 置く場所

材料を置く場所は、質問をどちらで聞くかで決まる。

- **フロントのある会話で `ndf ask` で出すとき: 質問の中だけに置く。** フロントで読む人に、会話の応答は見えない。応答の本文に同じ材料を書き写さない
- **`AskUserQuestion` で聞くとき: その直前の応答の本文に書く。** 質問の欄に入る長さが短く、本文に書かないと材料が人に見えないためである。当たるのは次のとき
  - フロントの無い会話で聞くとき（承認ゲートを含む）。`ndf ask` が `metrics.receiver` に `none` を返したときは、`metrics.material_text` をそのまま書く
  - フロントのある会話で、複数を選ぶ質問を聞くときと、`ndf ask` が失敗して出せないとき

**選択肢の説明は、その選択肢を選ぶと変わることだけにする。** 材料を選択肢の説明へ押し込むと、選ぶつもりの無い選択肢の説明は
読まれない。

**1 回に出す質問は、材料がそろったものだけにする。** 別の質問の材料がまだ揃っていないなら、揃ってから聞く。

## 出す前に読ませる

**判断の質問は、会話の経緯を知らない読み手の立場で、質問の文と材料を読み直してから出す。** 言い方と資料の誤りは `ndf ask` が見つけるが、背景の説明が足りるかは見ない。

## しないこと

| しないこと | 起きること |
| --- | --- |
| 選択肢だけを並べて聞く | 利用者が「どれがよいのか分からない」と聞き返す |
| 根拠の場所を書かない | 利用者が確かめる手段を持たず、要約を信じるしかない |
| 聞き返されてから説明する | 材料を持つ側が出し惜しんだ分だけ、往復が増える |
| 推奨のマーカーだけを付ける | マーカーの理由を確かめられず、承認が形だけになる |

## 例

**悪い形**（材料が無い）:

```text
（質問）ライブラリ X へ置き換えますか？
  - 置き換える（推奨）: 後で置き換える
  - 置き換えない: 今のまま残す
```

**良い形**: 上の「`ndf ask` で聞く」の JSON のように、何を頼んでいるか・対象・背景・すぐ起きることから始め、分かったこと・根拠・選択肢・推奨までをそろえる。

## 関連

- `problem-solving` の `references/negative-claims.md` — 「無い」と言うときに検索を示す（材料の 2 と 3 に効く）
- `development-workflow` — 承認ゲートで出す承認資料の項目（この形に加えて求めるもの）
- `development-workflow` の `references/asking.md` — 出した質問について人から聞かれたときの決まり
