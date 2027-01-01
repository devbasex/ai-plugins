---
name: local-env
description: "Build and run a local test environment on the user's own PC for a web app, mobile app, or Google Apps Script, before any cloud. Use when a project has no environment to check its product in, or before the first release（動かして確かめる環境が無い・ローカル検証環境を作る・手元でアプリを動かす・動かして確かめたい）."
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
---

# ローカル検証環境を作る

所有PC の中でプロダクトを動かし、利用者と AI が同じ画面を開いて確かめられるようにする。

**ローカル検証環境は、確かめる環境が必要なときの第一の選択肢である。** 確かめる手段が無い・リリースの前に確かめる所が無いと分かったら、クラウド検証環境を提案する前に、この Skill で作る。クラウドの利用の許可も費用も使わない。クラウド検証環境は、所有PC では確かめられないもの（クラウドだけのサービスとのつながり・大人数の負荷など）が残ったときに、その理由を添えて提案する。

**使わない場面:** もう動いている手元の環境に、作業場所の変更を載せるとき（Skill `worktree` の [local-environment.md](../worktree/references/local-environment.md)）。単体テストだけで確かめられるとき。

## 1. 種類を選ぶ

| プロダクト | 手順 |
| --- | --- |
| Web アプリ・Web API | [references/web.md](references/web.md)。compose がもうあるなら、その中の「compose から移す」 |
| スマートフォンのアプリ | [references/mobile.md](references/mobile.md)。Web で動く形で確かめる。エミュレーターは使わない |
| GAS（Google Apps Script） | [references/gas.md](references/gas.md)。コンテナは立てず、検証用のスプレッドシートとスクリプトを本番と別に作る。下の 2〜4 は読まない |

手順の `<Skill のフォルダ>` は、次の絶対パスに置き換えて打つ: `${CLAUDE_SKILL_DIR}`（変数の名前のまま見えるときは、この SKILL.md があるフォルダの絶対パスを使う）

## 守ること

- **本番のデータと秘密の値を、手元の環境へ写さない。** 本番の DB のダンプ・顧客の情報・本番の API キーやパスワードを、環境定義・コード・DB・スプレッドシートのどれにも入れない。データは見本を作って入れる
- 環境定義の `env` には、作り物の値だけを書く（`POSTGRES_PASSWORD` の `example` など）。環境定義はコミットするファイルである。秘密の形に当たる値があれば、`up` は立てずに止まる
- 本物のキーが無いと動かない機能は、偽の応答を返す代わりを置くか、確かめられないことを利用者に伝える。黙ってキーを探しに行かない

## 2. 環境定義を置く

リポジトリの `.ndf/local-env.json` に、動かすサービスを書く。項目は [references/definition.md](references/definition.md)、見本は種類ごとの手順にある。

- **作り直せるもの（`node_modules`・ビルドのキャッシュ）は `caches` に、残すデータの保存先（DB のデータ・アップロードしたファイル）は `volumes` に書く。**
- **`volumes` の外に書いたデータは残らない。** `caches` は止めて 7 日で自動で消えることがあり（nd-factory）、どちらにも書いていない所は、コンテナを作り直すと消える

## 3. 立ち上げて、開いて、止める

| すること | nd-factory のセッション（`nd-app` がある） | ほか（同じ PC の Docker） |
| --- | --- | --- |
| 立ち上げる・コードの変更を渡す | `nd-app up` | `ndf local-env up` |
| 状態を読む | `nd-app status` | `ndf local-env status` |
| 開く URL を出す | `nd-app open` | `ndf local-env open` |
| 止める（データは残る） | `nd-app stop` | `ndf local-env stop` |
| データまで消す（戻せない） | `nd-app remove` | `ndf local-env remove` |

どちらを使うかは `command -v nd-app` で決める。`ndf local-env` も `nd-app` があれば同じ操作をそちらへ渡すので、スクリプトに書くなら `ndf local-env` にする。

- **AI は、画面や API を確かめるときだけ `nd-app up` を打ち、確かめ終えたら `nd-app stop` を打つ。** DB は動いているだけでメモリを使う。作業の始めに先回りして立ち上げず、使わないまま動かしておかない。`ndf local-env` には使わないときに自動で止める仕組みが無いので、必ず自分で止める。利用者が続けて触ると言ったときだけ、止める方法を伝えて残す
- 環境はリポジトリに 1 つで、`up` を打った最後の作業場所のコードが動く。`up` をもう一度打つまで、変更はコンテナに届かない
- **ファイルの変更を自分で読み直さないサーバー（`node server.js`・`go run` など）では、変更のたびに `stop` してから `up` を打つ。** `up` は動いているコンテナへコードを写すだけで、サーバーを起動し直さない。`up` だけでは古いコードが動き続け、直す前の動きを直した後の結果と取り違える。読み直すか分からないサーバーでも同じにする。Vite のように自分で読み直すものは `up` だけでよい
- `package.json` など依存を変えたときは、`stop` してから `up` を打つ。起動のコマンドの `npm install` が、足りない分だけを入れる
- 環境定義を変えたときは、`up` だけで作り直される。データから作り直すときは `remove` の後に `up` を打つ
- `up` が失敗したら、返った `summary` にあるコンテナの出力の末尾を読んで直す。よくある原因は [references/definition.md](references/definition.md#立ち上がらないとき) にある

!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" local-env remove-consent # コマンドのまま見えるときは、同じ Skill の restraints.md の remove-consent を読む`

### 画面を開く

Skill `chrome-cdp` で利用者の Chrome につなぎ、`open` が返した URL を開く。

1. nd-factory のセッションでは `nd-browser` を使う。利用者が「アプリを開く」で開いたタブがあれば、新しいタブを開かずにそのタブを操作する。タブを分けると、ログインと入力の途中が分かれる
2. nd-factory が無くても、Docker と同じ PC の Chrome なら `http://<名前>.localhost:<ポート>` がそのまま開く。ポートは `127.0.0.1` だけに出す
3. 数百回の操作を流すテストは、headless の Chromium から同じ URL を開く

AI が開発コンテナの中にいて、`curl` が URL に届かないときは、Skill `docker-container-access` で道を決める。所有PC の Chrome からは開ける。

#### 利用者に開いてもらう

nd-factory の「アプリを開く」は、会話のページの「進捗」パネルのいちばん上にある、ローカル検証環境のカードの中のボタンである。カードが閉じていれば、見出しを押して開く。ブラウザーや拡張機能のボタンではない。

1. 利用者に開いてもらうときは、`up` で立ち上げてから、場所を添えて伝える。nd-factory のセッションでは次のように書く: 「会話のページの「進捗」パネルのいちばん上にある、ローカル検証環境のカードで、「アプリを開く」を押してください。カードが閉じていれば、見出しを押すと開きます」。nd-factory が無ければボタンも無いので、`open` が返した URL を伝える
2. どちらでも、URL は所有PC のブラウザーでだけ開くことを添える。別の PC で開くには、URL のポートを所有PC へ転送する設定（SSH のポート転送など）が必要である

## 4. 確かめの環境として登録する

`ndf verify`（マージの後の確かめ）がこの環境を使えるよう、設定 `verify.environments` に足す。AI が使ってよい環境は人が決めるので、
足した後の全体の値を質問で示し、人が選んだら `--choice` を付けて書く。質問の出し方は、Skill `development-workflow` の
`references/project-analysis.md` の「会話で人が値を指定したとき」にある。リポジトリの根で打つ。

```bash
ndf settings set --scope repo verify.environments '{"local-env": {"about": "所有PC の中のローカル検証環境。画面と API を、見本のデータで確かめる。本番のデータと秘密の値は入っていない", "reach": "リポジトリの根で ndf local-env up を打ち、返った URL を headless の Chromium か curl で開く。終わったら ndf local-env stop を打つ", "parallel": 1}}' --choice <質問の ID>
```

- `verify.environments` にもう環境があるときは、`ndf settings get verify.environments` で今の値を読み、それに `local-env` を足した全体を渡す。渡した値で置き換わるためである
- `ndf settings get` は効いている値を返す。`scope` が `repo` でない値（所有PC など、ほかのスコープの値）は、リポジトリのスコープへ写さず、`local-env` だけを渡す。所有PC の環境は、写さなくても重なって効き続ける。`merged` に `pc` があるときは所有PC の環境が混ざっているので、`path` のファイルに書いてある環境だけに `local-env` を足す
- `parallel` は 1 にする。環境はリポジトリに 1 つで、同時に確かめるとコードが入れ替わる

## 報告すること

- 開く URL と、止めたか動かしたままか
- 移せなかったもの・確かめられないもの（compose の項目・本物のキーが要る機能など）
- 足したファイル（`.ndf/local-env.json` など）
