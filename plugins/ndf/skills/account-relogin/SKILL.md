---
name: account-relogin
description: "Log a registered Claude account of the NDF relay in again: list, show the auth URL, take the code, verify. Use when an account login is expired or about to expire, or an account must be registered（アカウントを再登録したい・ログインが切れた・ログインの期限が近い・アカウントを登録）."
allowed-tools:
  - Read
  - Bash
---

# 登録済みアカウントのログインを登録し直す

**利用者がするのは、ブラウザでの認可と、認可コードの受け渡しだけである。** 対象選び・コマンド・確かめは AI が行う。新しいアカウントの登録も同じ手順で進める。

**使わない場面:** `gh`・`aws`・MCP サーバーなど、claude のアカウントのほかのログイン（`url-login` が受け持つ）。API キーの登録。

例: 「work1 のログインが切れた」と頼まれた。一覧で `work1` に再登録が必要だと確かめ、`ndf relay account add work1` の URL と、選ぶ組織の名前を示す。利用者が貼った認可コードを標準入力で渡し、一覧で `使える` に戻ったと伝える。

## 1. 一覧で対象を選ぶ

```bash
ndf relay account list
```

`items` のうち、`state` が `再登録が要る` のものと、`login_expires_at`（UTC）が 3 日以内のものが対象である。名前・メールアドレス・組織（`org_name`）・期限を利用者へ示す。期限が 3 日より先のアカウントは、登録し直しが断られる。

- **期限の前**: そのアカウントで会話が動いていても、そのまま登録し直せる
- **期限を過ぎた**: そのアカウントで動いている会話を `/exit` で終えてもらってから、登録し直す。残っていると `refused` で止まり、使っているプロセスが `summary` に出る

対象が複数のときは、期限を過ぎたものから **1 件ずつ**、2〜4 を終えてから次へ進む。URL は 10 分で切れるので、まとめて出さない。

## 2. 認可の URL を出す

```bash
ndf relay account add work1
```

終了コード 3（`input_missing`）で止まり、`items` の `url` と `expires_at` が返る。これは失敗ではない。次を利用者へ示して応答を終える。

- URL と、切れる時刻（10 分後）
- サインインするメールアドレスと、**認可の画面で選ぶ組織の名前**（一覧の `org_name`）。同じメールアドレスで複数の組織に属していると、別の組織を選んだ認可は登録と一致せずに断られる
- 認可の後に出るコードの渡し方。次の 2 つから選んでもらう
  - この会話に貼る。コードは 1 回だけ使え、短い時間で切れる
  - **会話の記録に残さない**: 利用者が自分の端末（この会話の入力欄の `!` ではない）で `ndf relay account add work1 --code -` を打ち、出た入力待ちに貼って Enter を押す。貼った値は画面に出ない。終わったら「済んだ」とだけ伝えてもらう

## 3. 認可コードを渡す

会話に貼られたコードは、標準入力で渡す。引数に載せると、`ps` と打った側の記録に残る。

```bash
printf '%s\n' '<認可コード>' | ndf relay account add work1 --code -
```

`status` が `ok` なら登録し直しが済んでいる。10 分を過ぎていると終了コード 3 で止まるので、2 からやり直して新しい URL を示す。前の URL は使えない。`refused` は `summary` の理由を伝え、直してから 2 へ戻る。`store_in_use` は、ほかの処理が登録簿を使っている。繰り返さずに利用者へ伝える。

## 4. 一覧で確かめる

`ndf relay account list` をもう一度打ち、対象の `state` が変わり、`login_expires_at` が約 4 週間先へ延びたことを確かめて、利用者へ伝える。

## 関連

- [ログインの期限と予告](../development-workflow/references/relay-login-expiry.md): 期限の仕組みと、いつ知らせが出るか
- [利用上限でアカウントを替えて続ける](../development-workflow/references/relay-accounts.md): 登録・一覧の項目・切り替えの条件
