# 並列開発計画: 回答の後に起動し直したレーンの conductor にも、行を始めたときと同じ `/goal` コマンドを付ける（#4261）

これまで、オーガナイザーが回答を記録した後に、耐久ワークフローがレーンの conductor を起動し直していた。その最初の入力には `/goal` コマンドの行が無く、conductor が最初のターンの終わりで止まっていた（[要求仕様](./issue-4261-requirements.md)）。回答の後の起動し直しは 2 つの経路から起き、どちらの入力も `/goal` コマンドの行を持たなかった。この設計では、入力の本文の前に行を始める入力と同じ `/goal` コマンドの行を付ける関数をレーンの起動のモジュールに 1 つ足し、2 つの経路の両方で使う。続けるコマンドの並びと、動いている会話へ回答を入力する 1 行は今のまま渡す。採らなかった形は決定の記録に、調べなかった理由は末尾の外部の調査にある。

この文書では、次の語をこの意味で使う。「行」と「`/goal` コマンドの行」は別のもので、この文書はこの呼び分けで書く。

| 語 | 意味 |
| --- | --- |
| レーン | 並列開発計画の下で、1 つの中継のラッパーの中の conductor（開発を進める AI）が進める開発の流れ |
| 中継のラッパー | `ndf relay spawn` が起動するプロセス。レーンの conductor（claude の会話）を動かし、入力を渡し、終わったら起動し直す（[relay.md](../plugins/ndf/skills/development-workflow/references/relay.md)） |
| 耐久ワークフロー | 計画を進め、レーンの conductor を中継のラッパーで起動・起動し直す処理（`ndf lanes run`）。落ちた後も計画の記録から続ける（[parallel.md](../plugins/ndf/skills/development-workflow/references/parallel.md)） |
| 行（レーンの行） | レーンが順に進める作業の単位。各行はスプリントか開発ループである |
| `/goal` コマンドの行 | conductor へ渡す最初の入力の先頭に置く 1 行（`/goal /ndf:development-workflow <Skill の引数> -- <終わりの条件>`）。Claude Code の `/goal` コマンド（ターンの終わりごとに条件を確かめ、満たすまで作業を続けさせる機能）を付ける |
| 前置き | `/goal` コマンドの行の Skill の名前の前に付く、プラグインの名前空間（`ndf:`）。NDF のプラグインの定義（`plugin.json` の `name`）から `identity.load().prefix` が読む |
| 引き継ぎ（takeover） | 開発ループの行で、消えた会話が持っていたループのオーナーのキーを、起動し直した conductor の会話へ移すコマンド（`ndf loop start <レーン> --row <ID> --takeover`） |
| MVV の Value | このリポジトリの判断基準（プロジェクトの MVV。バージョン 11。本文は [.ndf/mvv.md](../.ndf/mvv.md)）の Value の番号と文。決定の記録の「根拠」で引く |

## 今の姿

要求仕様書（[issue-4261-requirements.md](./issue-4261-requirements.md)。要求の正本）が、回答の後に起動し直したレーンが `/goal` コマンドの付かないまま止まった事象を示している。この文書は、回答の後の起動の入力をどこで組み直すかだけを書く。

回答の後にレーンの conductor を新しい会話で起動し直す経路は、これまで次の 2 つがあった。どちらも `/goal` コマンドの行を付けていなかった。

```mermaid
graph TD
    FI[first_input<br/>起動の入力を選ぶ] -->|中止| CP[prompt<br/>/goal なし]
    FI -->|回答の後| RP[prompt<br/>/goal なし]
    FI -->|認証の失敗・再開の指示| GP[goal_prompt<br/>/goal あり]
    FI -->|行を始める| SP[start_prompt<br/>/goal あり]
    DV[deliver<br/>回答・結果の返送] -->|動いている会話の質問へ| AL[answer_line<br/>今の会話の /goal が残る]
    DV -->|質問が無い・入力できない| RL[_relaunch に answer_line<br/>/goal なし]
```

- 経路 1（起動の理由ごとの入力）: 耐久ワークフローがレーンを起動するとき、最初の入力は `first_input`（[plan/run.py](../plugins/ndf/src/ndf/progress/plan/run.py)）が起動の理由ごとに選ぶ。回答の後の起動（`act.resume`）は、続け方のコマンドの並び（`resume_commands`）を `/goal` コマンドの行を付けない `prompt` へ渡している
- 経路 2（回答の返送からの起動し直し）: 回答とまとめたリリースの結果は、返送の対象（[plan/deliver.py](../plugins/ndf/src/ndf/progress/plan/deliver.py) の `pending`）に載り、`deliver`（[plan/run.py](../plugins/ndf/src/ndf/progress/plan/run.py)）が返す。`deliver` は、画面へ渡す質問（`tool_use_id`）が無いとき、または `ndf relay answer` で入力できなかったときに、`delivery.answer_line` が組んだ 1 行（回答・`row resumed`・続け方）を `_relaunch` へ渡して新しい会話を起動する。この 1 行も `/goal` コマンドの行を持たない。まとめたリリースの結果は質問を持たないので、必ずこの起動し直しに回る
- `/goal` コマンドの行は `_goal_line`（Skill の引数）と `GOAL_END`（終わりの条件）から組む（[lane/launch.py](../plugins/ndf/src/ndf/progress/lane/launch.py)）。行を始める入力（`start_prompt`）は、Skill の引数をスプリントの行なら `#<Issue の番号>`、開発ループの行なら `--loop <レーン>` にする（`_workflow_args`）
- **根本原因**: `/goal` コマンドの行を付ける関数は、行を始める入力の `start_prompt` と、認証の失敗の後の入力の `goal_prompt` の 2 つだけである。新しい会話を起動する入力のうち、回答の後の 2 つの経路だけが、`/goal` コマンドの行を付けずに入力を組んでいる
- 同じ形の箇所が 2 つある。どちらも直さない
  - 動いている会話へ回答の 1 行を入力する経路（`deliver` が `ndf relay answer` で渡す `answer_line`）も、同じ `resume_commands` を使う。会話の `/goal` は付いたまま残るため直さない（要求仕様の「含まない」）。今は、経路 2 が新しい会話へ渡す 1 行も同じ `answer_line` から組み、どちらも `/goal` コマンドの行を持たない。この設計の後は、経路 2 の 1 行にだけ `/goal` コマンドの行が付く
  - 認証の失敗の後の入力（`goal_prompt`）は、スプリントの行の Skill の引数を空にしており、`#<Issue の番号>` を持たない。この設計では変えない（決定 2）

## 文脈と制約

- 続けるコマンドの並びは変えない（受け入れ条件 3）。並びは `row resumed` の後に工程を続けるコマンドで、開発ループの行で引き継ぎが必要なときは引き継ぎを先頭に置く
- 中止の指示の後の起動の入力は、`/goal` コマンドの行を持たないまま残す（受け入れ条件 4）
- `/goal` コマンドの行の 1 行目の形（`/goal /<前置き>development-workflow`）は、hook（`guards.unattended`）が conductor の起動と読むため変えない
- `/goal` の終わりの条件の文面は、待ちの間にターンを終えられるようにする #5350 の設計（[issue-5350-design.md](./issue-5350-design.md)）が変える。この設計は `GOAL_END` を読むだけで、文面に触れない

## 解き方の全体像

この設計では、入力の本文の前に、行を始める入力と同じ `/goal` コマンドの行を付ける関数 `with_goal` を、レーンの起動のモジュールに足す。`with_goal` を使うのは、行を始める入力と、回答の後に新しい会話を起動する 2 つの経路（`launch_lane` と `deliver`）だけである。中止の後の入力と、認証の失敗・再開の指示の後の入力（`goal_prompt`）は `with_goal` を通さず、今の組み方のまま残す。

この設計では、回答の後の 2 つの経路で、`/goal` コマンドの行の Skill の前置き（`ndf:` など）を、起動に使う導入先のプラグインの定義から読む。耐久ワークフローは長く動き続けるため、プラグインを更新した後も、更新前の版の保存先のコードで動いていることがある。その保存先は、プラグインの更新で片付けられることがある。これまで回答の後の起動は、耐久ワークフロー自身の版の `plugin.json` を読まなかった。起動先を選ぶ処理（`installed_entry`）が今導入されている版（導入先）の `bin/ndf` を選んで起動していたので、旧版の保存先が片付けられても、現行版で起動できた。この設計でも、前置きを `installed_entry` が選んだ導入先の `plugin.json` から読み、旧版の保存先が片付けられても起動できるようにする。

```mermaid
graph TD
    FI[first_input] -->|中止| CP[prompt<br/>/goal なし]
    FI -->|回答の後| RS[prompt を launch_lane が<br/>起動先を選んだ後に with_goal で包む<br/>/goal あり]
    FI -->|認証の失敗・再開の指示| GP[goal_prompt<br/>/goal あり]
    FI -->|行を始める| SP[start_prompt = with_goal + prompt<br/>/goal あり]
    DV[deliver] -->|動いている会話の質問へ| AL[answer_line<br/>今のまま]
    DV -->|質問が無い・入力できない| RL[_relaunch に with_goal + answer_line<br/>/goal あり]
```

この設計では、次のようにする。

- `with_goal(lane, row, body, entry=None)` は、`/goal` コマンドの行（`_goal_line`）と `GOAL_END` を先頭に置き、続けて `body` をつなぐ。`entry` は起動に使う `bin/ndf` で、渡されたらその導入先の `plugin.json` から前置きを読む。渡されなければ、今の `start_prompt` と同じく自分の版の定義（`identity.load()`）から読む。`start_prompt` は `entry` を渡さずにこの関数で組み直す
- 経路 1: `launch_lane` は、起動先を選ぶ時点と回数を今のまま変えない。今の `launch_lane` は、続きの起動（`act.continues`）で実際に起動すると決めた後にだけ、起動先（`installed_entry`）を 1 回選ぶ。`first_input` が別のリポジトリの行を `Unsupported` で断った場合と、再開の指示の起動し直しで `_relaunch_check` が動いているラッパーを見つけた場合は、起動先を選ばずに返る。この設計では、回答の後の起動（`act.resume` を持つ）で、選んだ起動先を渡した `with_goal` で `first_input` が返した本文（今の `prompt(…resume_commands…)`）を包み、それを起動の入力にする。`first_input` は今のまま本文を返し、起動先を知らない
- 経路 2: `deliver` は、新しい会話を起動するときだけ、`answer_line` の 1 行を `_relaunch` へ渡す。`_relaunch` が起動先を選んだ後に、その起動先を渡した `with_goal` で包む。まとめたリリースの結果もこの経路で `/goal` コマンドが付く。動いている会話へ `ndf relay answer` で渡す 1 行は包まない
- 旧版の保存先が消えても、起動先は `installed_entry` が現行版を選ぶので、前置きも現行版の定義から読める。選んだ導入先の定義も読めないときは、起動できない理由を返して起動しない（経路 1 は `launch.Unsupported`、経路 2 は `{"ok": False, "detail": …}`）。どちらも、その導入先の `bin/ndf` で起動しても失敗する場合である
- `/goal` コマンドの行を組む部品（Skill の引数と終わりの条件）は、行を始める入力と同じ関数を使う。#5350 で終わりの条件を変えると、回答の後の 2 つの経路にも同じ条件が付く
- 中止の入力は変わらない

## 決定の記録

### 決定 1: `/goal` コマンドの行の組み方を 1 か所に保つため、本文の前に `/goal` コマンドの行を付ける関数をレーンの起動のモジュールに足し、回答の後の 2 つの経路で使う

- 質問: 回答の後の起動に `/goal` コマンドの行を付ける処理を、どこに置くか。新しい会話を起動する経路が `first_input` と `deliver` の 2 つあり、本文の形（コマンドの並びの JSON と、回答を含む 1 行）が違う
- 選んだ案: レーンの起動のモジュール（[lane/launch.py](../plugins/ndf/src/ndf/progress/lane/launch.py)）に `with_goal(lane, row, body, entry=None)` を足す。先頭は `/goal` コマンドの行（`_goal_line`）と `GOAL_END` で組み、`body` をそのまま後ろにつなぐ。`start_prompt`・`launch_lane` の回答の後の起動・`_relaunch`（`deliver` の起動し直し）の 3 か所がこれを呼ぶ。回答の後の 2 か所は、実際に起動すると決めた後に `installed_entry` が選んだ起動の `bin/ndf` を `entry` に渡し、`/goal` コマンドの行の前置きをその導入先の `plugin.json` から読む
- 理由: `/goal` コマンドの行を組む部品が同じモジュールにそろい、行を始める入力と回答の後の 2 つの経路の入力が同じ関数から作られる。本文を受け取る形なので、コマンドの並びと回答の 1 行のどちらにも同じ `/goal` コマンドの行を付けられる。`first_input` と `deliver` は、どの本文を新しい会話へ渡すかを選ぶだけになり、`/goal` コマンドの行の形を知らない
- 採らなかった案: 回答の後の入力を組む専用の関数（`resume_prompt`）を足す（経路 1 のコマンドの並びしか組めない。経路 2 の回答の 1 行には別の関数か分岐が必要になり、`/goal` コマンドの行を付ける所が 2 つに分かれる）
- 採らなかった案: `first_input` と `deliver` の中で `_goal_line` と `GOAL_END` を連結する（`/goal` コマンドの行の形を計画の側のモジュールにも持つことになる。終わりの条件を変えたときに 3 か所を見ることになる）
- 採らなかった案: `answer_line` に `/goal` コマンドの行を付ける引数を足す（`answer_line` は回答の 1 行を組む関数で、`/goal` コマンドの行の形を返送のモジュールにも持つことになる）
- 採らなかった案: `goal_prompt` に回答の後のコマンドの並びを渡す引数を足す（`goal_prompt` は止まった所から `progress next` で続ける関数である。`row resumed` を打つ並びと役割が違い、引数で分岐を持つことになる）
- 採らなかった案: 回答の後の 2 か所でも、`start_prompt` と同じく自分の版の定義（`identity.load()`）から前置きを読む（これまで回答の後の起動は自分の版の `plugin.json` を読んでいなかった。プラグインの更新で旧版の保存先が片付けられると、記録済みの回答を受けたレーンが、現行版へ切り替わる前に起動に失敗するようになる）
- 採らなかった案: 続きの起動のすべてで、起動先を `first_input` より先に選んで `first_input` へ渡す（別のリポジトリの行を断る場合と、動いているラッパーを見つけて起動しない場合にも、起動先を選ぶ `claude plugin list --json` の呼び出しが 0 回から 1 回に増える。Value 2「安く使える」の「役に立たない繰り返しに費用を使わない」に反する）
- 代償: レーンの起動のモジュールの公開の関数が 1 つ増える。`_relaunch` の引数が 1 つ増える。回答の後の起動では、`first_input` が返す本文だけでは最初の入力にならず、`launch_lane` が包んで仕上げる
- 根拠: Value 11（MVV バージョン 11）。Value 11「重複と冗長が無い」の「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」に当たる。起動の入力で共有する `/goal` コマンドの行の組み方を 1 か所に置くため、既存の組み立て部品（`_goal_line`・`_workflow_args`・`GOAL_END`）を使う。Value 1 の「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」にも当たる。どちらの経路で起動し直しても `/goal` コマンドが付くので、オーガナイザーが `/goal` コマンドを手で入力し直さずに済む

### 決定 2: 回答の後の起動の範囲に絞るため、認証の失敗の後の入力の Skill の引数は変えない

- 質問: 認証の失敗の後の入力（`goal_prompt`）が、スプリントの行で `#<Issue の番号>` を持たない点も合わせて直すか
- 選んだ案: 直さない。`with_goal` を通す入力だけが `_workflow_args` を使う
- 理由: 要求仕様の受け入れ条件と対象範囲は回答の後の起動だけで、認証の失敗の後の入力で、レーンが止まったという報告は無い。`goal_prompt` は `/goal` コマンドの行を持っており、条件を満たすまで止まらない
- 採らなかった案: `goal_prompt` も `_workflow_args` に寄せる（呼び出しの引数が変わり、報告の無い経路の振る舞いを変える）
- 代償: スプリントの行で、認証の失敗の後の `/goal` コマンドの行と、行を始める・回答の後の `/goal` コマンドの行の Skill の引数が違ったまま残る
- 根拠: Value 9（MVV バージョン 11）。Value 9「責務の分かれた設計で作られる」の「まだ要らない仕組みは先回りして作らず、後から足せる土台に留める」に当たる。止まったという報告の無い経路の振る舞いを、この直しの中で先回りして変えない。直す範囲そのものは要求仕様の対象範囲が決めたもので、MVV の文から決めたものではない

## 影響と危険

- **働く範囲**: 並列開発計画を使う、利用先のどのリポジトリでも働く（NDF のレーンの起動の入力が変わる）
- **プロジェクトごとに違うもの**: 無い。`/goal` コマンドの行の前置き（`ndf:`）は、今と同じくプロジェクトの設定ではなく NDF のプラグインの定義から読む
- **当たるモード**: 並列開発計画のレーンで動く、すべてのモードのスプリントの行と開発ループの行
- 同じファイルを触る別の変更: #5350 の設計が同じ [lane/launch.py](../plugins/ndf/src/ndf/progress/lane/launch.py) の `GOAL_END` を変える。この設計は `GOAL_END` を参照するだけである。同じファイルでも、変える関数・定数は重ならない。#5350 の受け入れ条件 7（待ちが解けた後と、リリース承認の回答が記録された後の起動し直しで工程が続く）は、この設計の 2 つの経路が `/goal` コマンドを付けることを前提にする
- 起動の入力が長くなる。経路 1・2 のどちらも、`/goal` コマンドの行の分（約 150 文字）だけ増えるが、中継のラッパーへ引数で渡す長さの上限には当たらない（行を始める入力が同じ長さで今も通っている）

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | スプリントの行で回答の後の起動の入力を組むと、先頭が行を始める入力と同じ `/goal` コマンドの行（`/goal /<前置き>development-workflow #<Issue の番号> -- <GOAL_END>`）である | 回答の後の分岐を `prompt` に戻す・Skill の引数を空にする |
| 2 | 開発ループの行で回答の後の起動の入力を組むと、先頭が `--loop <レーン>` の `/goal` コマンドの行である | `_workflow_args` を使わずにスプリントの形で組む |
| 3 | 条件 1・2 の入力の `/goal` コマンドの行の後のコマンドの並びが、`resume_commands` の並び（引き継ぎがあれば先頭）と一致する | `row resumed` を落とす・引き継ぎの位置を入れ替える |
| 1・2（経路 2） | 質問が開いていないレーンへ回答を返すと、`_relaunch` へ渡す入力の先頭が、行を始める入力と同じ `/goal` コマンドの行である。まとめたリリースの結果（質問を持たない）を返したときも同じである | `deliver` の起動し直しで `with_goal` を外す・まとめたリリースの結果の起動し直しだけ包まない |
| 3（経路 2） | 経路 2 で `/goal` コマンドの行の後に続く 1 行が、今の `answer_line` の 1 行（回答・`row resumed`・続け方）と一致する。動いている会話へ `ndf relay answer` で渡す 1 行は `/goal` コマンドの行を持たない | 画面へ渡す 1 行にも `/goal` コマンドの行を付ける・`/goal` コマンドの行の後の回答を落とす |
| 4 | 中止の指示の後の起動の入力は、`/goal` コマンドの行を持たない | 中止の分岐にも `/goal` コマンドの行を付ける |
| 1・2（旧版が消えた後） | 自分の版の保存先に `plugin.json` が無く、起動先が別の版の導入先を指すとき、経路 1・2 の入力の `/goal` コマンドの行の前置きは、その導入先の名前から組まれ、起動に失敗しない。起動先の名前も読めないときは、経路 1 は `Unsupported`、経路 2 は `ok` が偽の結果になる | `with_goal` が `entry` を無視して `identity.load()` を読む・起動先を選ぶ前に入力を組む |
| 1・2（起動しない続きの起動要求） | 別のリポジトリの行で回答の後の起動を求めたときと、再開の指示の起動し直しで動いているラッパーが見つかったときは、起動先を選ぶ処理（`installed_entry`）が 1 回も呼ばれず、今と同じ結果を返す | 起動先を `first_input` より先に選ぶ・`_relaunch_check` より先に選ぶ |
| 5 | 実地: 回答を 1 回返して起動し直したレーンの画面に `/goal active` が出る | （リリース後に、オーガナイザーか利用者が画面を見て確かめる） |

## どこを変えるか

詳細設計はこのセクションに畳む。新設する関数 1（`with_goal`）・シグネチャを変える関数 2（`_goal_line`・`_relaunch`。どれも同じモジュールの中か、耐久ワークフローの中だけで呼ばれる）のため。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | `with_goal(lane: str, row: LaneRow, body: str, entry: Optional[Path] = None) -> str` を新設する。入力はレーン・`/goal` コマンドの行の Skill の引数を決める行・`/goal` コマンドの行の後に置く本文・起動に使う `bin/ndf`。返りは `f"{_goal_line(_workflow_args(lane, row), prefix)} {GOAL_END}。{body}"`。前置き `prefix` は、`entry` があれば `identity.name_of(_root_of(entry))` に `:` を付けたもの、無ければ `identity.load().prefix`。`entry` の導入先の名前を読めなければ `Unsupported` を投げる。`_goal_line` は前置きを引数で受け取る形に変え、`goal_prompt` は今と同じく `identity.load().prefix` を渡す。`start_prompt` は `entry` を渡さずにこれで組み直し、返す文字列は変えない | 1 |
| `plugins/ndf/src/ndf/progress/plan/run.py` | `launch_lane` の判定の順は変えない。`first_input` の呼び出し・再開の指示の `_relaunch_check`・続きの起動（`act.continues`）だけで呼ぶ `launch.installed_entry` の順のまま、起動先を選ぶのは実際に起動する場合の 1 回だけにする。続きの起動で回答の後の起動（`act.resume is not None`）なら、選んだ `chosen` と `launch_lane` が既に読んでいる行（`ran`）を渡した `launch.with_goal(lane_name, ran, first, chosen)` を、`go` が起動に渡す入力にする。`first` は `first_input` が返した本文である。`ran` が無いか、`with_goal` が `Unsupported` を投げたら、`{"ok": False, "final": True, "detail": …}` を返して起動しない。`first_input` は変えない（回答の後の分岐は今のまま `/goal` コマンドの行の無い本文を返す）。`deliver` は、`_relaunch(spec, lane_name, row, relaunch_line, work)` を呼ぶ。`relaunch_line` は、今も `deliver` が `answer_line` で組んで `_relaunch` へ渡している起動し直しの 1 行である。今の引数 `row` は行のキー（文字列）のまま残し、足す引数 `work` は `deliver` が既に読んでいる返送の対象の行（`LaneRow`）である。`_relaunch` は、今と同じ位置で `installed_entry` が選んだ `chosen` を渡した `launch.with_goal(lane_name, work, relaunch_line, chosen)` を最初の入力にする。`Unsupported` を受けたら `{"ok": False, "detail": …}` を返して起動しない（`_relaunch` を呼ぶ時点で `work` と `work.sprint_id` があることは今の分岐が確かめている）。`ndf relay answer` へ渡す `line` は変えない。ほかの分岐は変えない | 1、2 |
| `plugins/ndf/tests/progress/test_lane_launch.py` | テスト設計の 1〜3（スプリントの行と開発ループの行の `/goal` コマンドの行、`/goal` コマンドの行の後の本文がそのまま続くこと、`start_prompt` の文字列が変わらないこと）と、`entry` を渡すと自分の版の `plugin.json` が無くてもその導入先の名前で前置きを組むこと | — |
| `plugins/ndf/tests/progress/test_plan_run_relaunch.py` | テスト設計の 1・4（`launch_lane` が回答の後の起動で起動に渡す入力が `/goal` コマンドの行を先頭に持ち、中止の後の起動では持たない）と、旧版が消えた後の経路 1（自分の版の `plugin.json` が無くても、選んだ起動先の名前で前置きを組んで起動する）と、起動しない続きの起動要求で起動先を選ばないこと | — |
| `plugins/ndf/tests/progress/test_plan_run_deliver.py` | テスト設計の 1〜3 の経路 2。既存の `test_4304_a_lane_without_the_question_open_is_relaunched_with_the_answer` に `/goal` コマンドの行が先頭にあることの確かめを足し、既存の `test_4304_a_wrapper_with_the_question_open_gets_the_answer_on_the_screen_and_is_not_relaunched` に画面へ渡す 1 行が `/goal` コマンドの行を持たないことの確かめを足す。まとめたリリースの結果を返して起動し直す入力が `/goal` コマンドの行を先頭に持つテストを 1 件足す。旧版が消えた後の経路 2（起動先の名前で前置きを組む・名前を読めなければ起動せずに `ok` が偽）のテストを足す | — |

`with_goal` は引数に行（`row`）を持ち、本文の組み方を知らない。`/goal` コマンドの行の Skill の引数は行から（`_workflow_args`）組み、続けるコマンドの並びや回答の 1 行は呼び手が今のまま組む。行はどちらの呼び手も既に読んでいる値で、`with_goal` の中で計画の記録を読み直さない。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4261 | 実装する | — | `plugins/ndf/src/ndf/progress/lane/launch.py::with_goal`、`plugins/ndf/src/ndf/progress/lane/launch.py::start_prompt`、`plugins/ndf/src/ndf/progress/lane/launch.py::_goal_line`、`plugins/ndf/src/ndf/progress/plan/run.py::launch_lane`、`plugins/ndf/src/ndf/progress/plan/run.py::_relaunch`、`plugins/ndf/src/ndf/progress/plan/run.py::deliver`、`plugins/ndf/tests/progress/test_lane_launch.py`、`plugins/ndf/tests/progress/test_plan_run_relaunch.py`、`plugins/ndf/tests/progress/test_plan_run_deliver.py` |

## 外部の調査

省く: 既存の形の延長（行を始める入力が使う `/goal` コマンドの行の部品を、回答の後の 2 つの経路の入力でも呼ぶ）で、外部の判断を必要としない。
