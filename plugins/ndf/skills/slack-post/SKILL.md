---
name: slack-post
description: "Post to Slack as the user from their own Chrome over CDP, so the message carries no app label such as 'by Claude'. Use when a Slack message or thread reply must look like the user's own post（Slackに投稿・by Claudeを付けずに送る・スレッドに返信）."
allowed-tools:
  - Read
  - Write
  - Bash
---

# Slack へ利用者として投稿する

利用者の Chrome で開いた Slack の画面を CDP で操作し、利用者のアカウントの投稿として送る手順。

**使う場面:** Slack の連携（MCP のコネクタ・アプリ）で送ると「by Claude」のようなアプリの表記が付く。この表記は Slack が付けるもので、送る側の指定では外せず、投稿の後で編集しても消えない。表記を付けずに送りたいときに、この手順を使う。

**使わない場面:** 表記が付いてよい投稿と、下書きで足りる投稿。連携のツールで送るか、下書きを作って利用者に送ってもらう方が速い。

## 1. Chrome につなぐ

接続は `chrome-cdp` の Skill に従う（`/ndf:chrome-cdp`）。1〜4 で経路を決めてつながったことを確かめ、5 のコードで `browser` と `context` を得る。経路・中継・Host ヘッダの扱い・安全のための決まりは、すべてそちらが持つ。

Slack には、その Chrome（専用のプロファイル）で利用者がログインしておく。ログインしていなければ、`app.slack.com` を開いてログインしてもらう（`ndf-ask:human-action`）。

## 2. 送り先の URL を決める

送り先は Slack の Web の URL で指す。

| 送り先 | URL の形 |
| --- | --- |
| チャンネル・DM | `https://app.slack.com/client/<チーム ID>/<チャンネル ID>` |
| スレッドへの返信 | `https://app.slack.com/client/<チーム ID>/<チャンネル ID>/thread/<チャンネル ID>-<親の ts>` |

- チーム ID とチャンネル ID は、利用者が開いている Slack のタブの URL か、Slack の MCP の検索で得る
- 親の ts は、投稿のリンク（`…/archives/<チャンネル ID>/p1797928802792939`）の `p` の後ろの数字の、末尾 6 桁の前に `.` を入れたもの（`1797928802.792939`）
- スレッドの URL を開くと、アドレスはチャンネルの URL に戻るが、右の欄にスレッドが開く

## 3. 送る文を書く

送る文は一般的な Markdown で書き、ファイルに置く。入力欄へ貼り付けると、Slack が Markdown を書式に変える。**Slack の独自の記法（mrkdwn）ではない**ので、記号の意味が違う。

| 書きたいもの | 書き方 | 注意 |
| --- | --- | --- |
| 太字 | `**太字**` | `*太字*` は斜体になる |
| 斜体 | `*斜体*`・`_斜体_` | |
| 取り消し線 | `~~取り消し~~` | `~取り消し~` は記号のまま残る |
| 箇条書き・番号つき | `- 項目`・`1. 項目` | **箇条書きの後は空行を 1 行入れる。** 空行が無いと、次の行が最後の項目に連結される |
| 見出し・引用 | `# 見出し`・`> 引用` | |
| リンク | `[文字](URL)`・`<URL>` | |
| コード | `` `code` ``・` ``` ` で囲んだブロック | |
| 表 | 使わない | 書式にならず、`\| a \| b \|` の文字のまま 1 行に連結される |

## 4. 入力欄に文を入れる（送らない）

**利用者のタブは使わない。** 新しいタブで送り先を開き、目印に `window.name` を付ける。送信と取り消しは、この目印でタブを探す。

```js
const fs = require('fs');
const norm = (s) => s.replace(/\u00a0/g, ' ').split('\n')
  .map((l) => l.replace(/^\s*(?:[-*•>]|\d+\.|#{1,6})\s+/, '').replace(/^`{3}.*$/, '')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, (m, t) => t).replace(/<(https?:[^>]+)>/g, (m, u) => u).replace(/[*_`~]/g, '').trim())
  .filter(Boolean).join('\n');
const URL_TO = 'https://app.slack.com/client/T0000000/C0000000';   // 2 で決めた URL
const TEXT = fs.readFileSync('message.md', 'utf8').replace(/\s+$/, '');
const scope = URL_TO.includes('/thread/') ? '[data-qa="threads_flexpane"]' : '[data-qa="message_input_container"]';
const editorSel = `${scope} [data-qa="message_input"] .ql-editor`;

const page = await context.newPage();
await page.goto(URL_TO);
await page.locator(editorSel).waitFor({ timeout: 60000 });
await page.evaluate(() => { window.name = 'slack-post'; });

// 開いているダイアログ（チャンネルの詳細など）が入力欄を覆うので閉じる
for (let i = 0; i < 3 && await page.locator('.ReactModal__Overlay').count(); i++) {
  await page.keyboard.press('Escape');
  await page.waitForTimeout(500);
}

const editor = page.locator(editorSel).first();
if (norm(await editor.innerText()) !== '') throw new Error('入力欄に書きかけの文がある');

// 貼り付けとして入れる。改行が段落になり、Markdown（箇条書き・太字・コード）が書式になる
await editor.evaluate((el, t) => {
  el.focus();
  const dt = new DataTransfer();
  dt.setData('text/plain', t);
  el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
}, TEXT);
await page.waitForTimeout(800);
if (norm(await editor.innerText()) !== norm(TEXT)) throw new Error('入力欄の文が送る文と違う');
await page.bringToFront();
await page.screenshot({ path: 'slack-post.png' });
await browser.close();   // 接続だけを切る。タブは残す
```

送る文と入力欄の文の検証に使う `norm` は、書式の記号と空行を除いて比べる。箇条書きの連結のように、書式に変わる途中で文が崩れたときは、ここで食い違いとして止まる。貼り付けた Markdown は書式に変わり、入力欄から読み戻すと記号が消えて空行が増えるためである。

- **入力欄に書きかけの文があれば止める。** Slack は下書きをタブと端末をまたいで同期するので、新しいタブにも利用者の書きかけが出る。消さずに利用者へ伝える
- **キーボードの Enter で送らない。** 「Enter で改行」の設定の利用者では、送られずに改行が入る。文を入れるのは貼り付け、送るのは送信ボタンに限る
- 文字を 1 字ずつ打つ（`keyboard.type`）と、行頭の `- ` などで入力欄の自動の書式が働き、改行も Enter になる。使わない

## 5. 利用者の同意を取る

送ると、利用者のアカウントの発言として相手に届き、取り消せない。**送る前に、送り先・本文・4 のスクリーンショットを見せて同意を取る**（`ndf-ask:irreversible`）。利用者がこの会話で、同じ送り先と同じ本文で送るよう指示しているときは、それを同意とみなす。

本文を直すと決まったら、6 の取り消しをしてから 4 をやり直す。

## 6. 送る・取り消す

4 と同じ `norm`・`scope`・`editorSel`・`TEXT` を使う。4 で付けた目印のタブを探し、入力欄の文がまだ送る文と同じかを確かめてから送る。

```js
let page;
for (const p of context.pages()) {
  if (p.url().startsWith('https://app.slack.com/') && await p.evaluate(() => window.name) === 'slack-post') { page = p; break; }
}
if (!page) throw new Error('4 で開いたタブが無い');
const editor = page.locator(editorSel).first();
if (norm(await editor.innerText()) !== norm(TEXT)) throw new Error('入力欄の文が送る文と違う');

await page.locator(`${scope} [data-qa="texty_send_button"]`).first().click();
await page.waitForFunction((sel) => document.querySelector(sel)?.innerText.trim() === '', editorSel, { timeout: 15000 });
await page.waitForTimeout(1500);

// 送った投稿の ts とリンクを読む
const posted = await page.evaluate((thread) => {
  const root = document.querySelector(thread ? '[data-qa="threads_flexpane"]' : '[data-qa="message_pane"]') || document;
  const items = [...root.querySelectorAll('[data-qa="virtual-list-item"]')]
    .filter((e) => /^\d+\.\d+$/.test(e.getAttribute('data-item-key') || ''));
  const last = items[items.length - 1];
  return { ts: last?.getAttribute('data-item-key'), link: last?.querySelector('a.c-timestamp')?.href, text: last?.innerText };
}, URL_TO.includes('/thread/'));
await page.close();      // 4 で開いたタブだけを閉じる
await browser.close();
```

- `posted.text` に本文が入っていることを確かめ、`posted.link` を利用者に返す
- 送信ボタンを押した後に入力欄が空にならなければ、送れていない。画面を撮って利用者に見せる

**送らずにやめるとき**は、目印のタブで入力欄を空にしてから閉じる。入れた文は下書きとして同期されているので、空にしないと利用者の Slack に残る。

```js
await editor.click();
await page.keyboard.press('Control+A');   // macOS の Chrome なら Meta+A
await page.keyboard.press('Delete');
await page.close();
```

## 画面の作りが変わったとき

セレクタは Slack の Web の画面の `data-qa` 属性に頼っている。入力欄や送信ボタンが見つからないときは、推測で別の要素を押さない。画面を撮って利用者に見せ、Slack の連携のツールの下書き（送らずに利用者の Slack に置く）へ切り替える。

| 使う要素 | セレクタ |
| --- | --- |
| チャンネル・DM の入力欄 | `[data-qa="message_input_container"] [data-qa="message_input"] .ql-editor` |
| スレッドの入力欄 | `[data-qa="threads_flexpane"] [data-qa="message_input"] .ql-editor` |
| 送信ボタン | 同じ範囲の `[data-qa="texty_send_button"]` |
| 投稿 | `[data-qa="virtual-list-item"]`（`data-item-key` が ts）、リンクは `a.c-timestamp` |
| 入力欄を覆うダイアログ | `.ReactModal__Overlay` |

## 完了報告に書くこと

- 送り先（チャンネル名かスレッド）と、送った投稿のリンク
- 同意を取った方法（5 の質問か、利用者の指示）
- 送らずにやめたときは、入力欄を空にしてタブを閉じたこと
