# GAS（Google Apps Script）の検証用のスプレッドシートとスクリプト

**検証用のスプレッドシートとスクリプトを、本番とは別に作る。** GAS は Google のサーバーで動くので、コンテナは立てない。Google の公式の道具 [clasp](https://github.com/google/clasp)（3 系）を使う。

- **本番のスプレッドシートを複製しない。** 本番のデータが写るためである。空のものを作り、見本のデータを入れる
- 本番の値（API キー・顧客の一覧の ID など）を、スクリプト プロパティに写さない

## 初めの 1 回

1. clasp を入れる: `npm install -g @google/clasp`
2. 利用者に、[Apps Script の設定](https://script.google.com/home/usersettings) で「Google Apps Script API」をオンにしてもらう
3. clasp にログインする。`clasp login` が出す URL の開き方は Skill `url-login` に従う。ログインするのは GAS を使う人だけで、1 回で済む
4. GAS のリポジトリの根で、検証用のスプレッドシートとスクリプトを作る。`<Skill のフォルダ>` は、[SKILL.md](../SKILL.md#1-種類を選ぶ) に出ている絶対パスに置き換える（下の `push` も同じ）

    ```bash
    node "<Skill のフォルダ>/assets/gas/verify.mjs" create "<アプリの名前> 検証用"
    ```

    検証用の `scriptId` が `.clasp.verify.json` に入る。本番の `.clasp.json` は変わらない。`rootDir` などコードのフォルダは本番と同じになる

5. シートの名前と見出しの行を本番に合わせ、見本のデータを入れる。本番のものは見て合わせるだけにし、行を写さない
6. **コードに直に書いた本番の ID・送り先・URL を探し、無くす。** 検証用のスクリプトにも本番と同じコードが載るので、残っていると、検証用のシートから操作しても本番のデータを書き換え、実在の相手へメールを送る。どちらも戻せない

    ```bash
    git grep --untracked -nE 'openById|openByUrl|getFileById|getFolderById|MailApp|GmailApp|UrlFetchApp'
    ```

    - 当たった行ごとに、渡している値の出どころ（定数・別のファイル・シートのセル）までたどる。カレンダーの ID（`CalendarApp`）や高度なサービス（`Sheets`・`Drive` など）を使うコードなら、その ID も同じように探す
    - 本番の値があれば、スクリプト プロパティから読む形に替える（`PropertiesService.getScriptProperties().getProperty("SHEET_ID")`）。値が無ければ止まるようにし、本番の値を既定にしない
    - 検証用のスクリプト プロパティには、検証用の値を入れる: 検証用のファイルの ID・利用者本人のメールアドレス・試験用の URL。試験用の URL が無い API は、呼ばずに偽の応答を返す
    - 本番のスクリプト プロパティに今の値を入れるまで、替えたコードを本番に載せない。入れるのは利用者に頼む

    **本番の値が 1 つでも残っている間は、検証用のスクリプトへ載せず、動かさない。**
7. `.clasp.verify.json` をコミットする。入っているのは ID だけで、開けるのは権限のある人だけである。`.claspignore` で配るファイルを絞っているなら、このファイルが配られないことも確かめる

本番の `.clasp.json` がまだ無い新しいアプリでも、同じ手順で始められる。コードを `src/` などに置くなら、`.clasp.verify.json` に `"rootDir": "src"` を足す。

## 変更を確かめる

1. 変更で ID・送り先・URL を直に書いていないかを、[初めの 1 回](#初めの-1-回)の手順 6 で見る。本番の値が無くなるまで、次へ進まない
2. 載せる。`clasp push` を直に打つと本番に載るので、必ずこのコマンドを使う。検証用の `scriptId` が本番と同じなら、載せずに止まる

    ```bash
    node "<Skill のフォルダ>/assets/gas/verify.mjs" push
    ```

3. 出た URL のスプレッドシートを、Skill `chrome-cdp` で利用者の Chrome で開く。カスタムメニューは、開き直すと出る
4. 操作して結果を確かめる。初めて動かすときの権限の許可は、利用者が押す

## 止める・消す・作り直す

動き続けるコンテナは無いので、止める操作は無い。時間で動くトリガーを検証用に作ったら、確かめた後に外す。

作り直すときは、利用者に検証用のスプレッドシートを Google ドライブで消してもらい、`.clasp.verify.json` を消して `create` から始める。

## 確かめの環境として登録する

`verify.environments` に足す形は [SKILL.md](../SKILL.md#4-確かめの環境として登録する) と同じで、`about` と `reach` を次にする。

| 項目 | 値 |
| --- | --- |
| `about` | GAS の検証用のスプレッドシートとスクリプト。本番とは別で、見本のデータだけが入っている |
| `reach` | 検証用のスクリプトへ載せるコマンドと、開くスプレッドシートの URL、使う Chrome へのつなぎ方 |

AI のいる所で clasp にログインしていないと使えない。
