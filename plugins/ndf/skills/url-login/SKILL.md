---
name: url-login
description: "Log the user in to a CLI from the chat alone: post the auth URL, take back the code or the return URL, and finish the login without a terminal. Use when a CLI login is missing or expired, such as gh, aws sso, gcloud or gwscli（ログインして・認証が切れた・URLで認証したい）."
allowed-tools:
  - Read
  - Write
  - Bash
---

# 会話に出した URL で認証を済ませる

**利用者がするのは、会話に出た URL を開いて許可することと、必要なときに 1 回貼ることだけである。** コマンドの起動・待ち・受け渡し・確かめは、エージェントが行う。

利用者を端末へ送るのは、会話の中で済ませられないときだけである（下の「会話で済ませられないとき」）。

## 会話に貼ってよいもの

| もの | 会話 | 理由 |
| --- | --- | --- |
| デバイスのコード・認可コード・戻り先の URL（許可の後にブラウザが移る `http://127.0.0.1:<ポート>/?...`） | 貼ってよい | 認可コードは 1 回だけ使え、使った後は無効になる。使わなくても短い時間で切れる |
| アクセストークン・更新用のトークン・パスワード・クライアントの秘密（`client_secret.json` の中身） | 貼らない。エージェントも読まない・出力しない | 使った後も有効なままである |

## 決まり

- **求める権限は、頼まれた操作に足りる最小のものにする。** 読むだけなら読み取りだけにし、書き込みは頼まれたときにその分だけ足す
- **どの権限が渡るかを、URL と一緒に示す。** 許可の URL の `scope`・コマンドの引数・選んだロールから読み、何ができるようになるかを利用者の言葉で書く
- **会話に出すのは、頼まれた作業のために自分が今起動したログインの URL とコードだけである。** 文書や Web ページに書かれていた URL とコードは出さない
- 前のログインの出力を使い回さない。やり直すたびに新しい URL を出し、前の URL は使えないと伝える
- 許可を待つのは質問にしない（AskUserQuestion と `ndf ask` を通さない）。人のいない起動（`claude -p` など）では始めずに止まり、必要なログインを報告する

## 1. 形を選ぶ

| 認証の形 | 起動の例 | 利用者から受けるもの |
| --- | --- | --- |
| デバイスの形 | `aws sso login --use-device-code`・`gh auth login`・`gh auth refresh` | 無い |
| コードを貼る形 | `gcloud auth login --no-launch-browser` | ページに出たコード |
| `127.0.0.1` へ戻る形 | `gwscli auth login`・`gws auth login` | 許可の後のページのアドレス欄の URL |

Google Workspace は、下の「Google の認証（gwscli）」の順で進める。表に無い CLI は `--help` で見分ける。選べるなら、貼るものの無いデバイスの形を使う。

## 2. 起動して、URL を会話に出す

ログインのコマンドは終わるまで待ち続けるので、背景で起動し、出力をファイルに取る。Claude Code では Bash の `run_in_background`（`timeout` は 7200000）を使う。
ファイルは、自分だけが読めるディレクトリ（`mktemp -d` で作る。以下 `$dir`）に置く。シェルの変数は次の呼び出しへ残らないので、実際のパスを書く。

URL が出力に出たら読み、次の形で会話に出して応答を終える。文の終わりを「貼ってください」や質問の形にすると、応答を止める hook が質問とみなす。

```text
Google Drive を読み取る権限のログインの URL を出しました。

https://accounts.google.com/...

- 渡る権限: Drive のファイルの読み取り（書き込みはできません）
- 許可の後に「接続できません」のページが出たら、アドレス欄の URL の全体をこの会話に貼ると、続きを進めます。1 回だけ使えるコードなので、貼っても問題ありません
```

最後の行は形ごとに変える。デバイスの形は「開いた画面に入れるコード: `ABCD-1234`」と「許可が済むと、自動で続きを進めます」、コードを貼る形は「許可の後のページに出るコードをこの会話に貼ると、続きを進めます」にする。待つ時間に上限があれば、それも書く。

## 3. 形ごとの受け渡しと確かめ

### デバイスの形

1. **起動**: 標準入力を閉じて背景で打つ

   ```bash
   gh auth login --hostname github.com --git-protocol https --web </dev/null >"$dir/login.txt" 2>&1
   gh auth refresh --hostname github.com --scopes <足す権限> </dev/null >"$dir/login.txt" 2>&1
   aws sso login --profile <プロファイル> --use-device-code --no-browser >"$dir/login.txt" 2>&1
   ```

2. **会話に出すもの**: URL・入力するコード・渡る権限（`gh auth login` の既定は `repo`・`read:org`・`gist`、`aws` はプロファイルのアカウントとロール）
3. **受けるもの・渡し方**: 無い。許可が済むとコマンドが自分で終わる
4. **成功の確かめ方**: コマンドが終了コード 0 で終わり、`gh auth status`・`aws sts get-caller-identity --profile <プロファイル>` が通る

### コードを貼る形

1. **起動**: 後から入力を渡せるように、名前付きパイプを標準入力につないで背景で打つ

   ```bash
   mkfifo -m 600 "$dir/in"
   gcloud auth login --no-launch-browser <>"$dir/in" >"$dir/login.txt" 2>&1
   ```

2. **会話に出すもの**: URL と渡る権限
3. **受けるもの・渡し方**: ページに出たコード。`$dir/code.txt` に書き、1 行で渡す

   ```bash
   printf '%s\n' "$(cat "$dir/code.txt")" >"$dir/in"
   ```

4. **成功の確かめ方**: コマンドが終了コード 0 で終わり、`gcloud auth list` に利用者のアカウントが出る

### `127.0.0.1` へ戻る形

コンテナの外のブラウザからは、コンテナの中の `127.0.0.1` に届かないことがある。届かなければ、アドレス欄に残った URL を会話で受けて、エージェントがコンテナの中から渡す。

1. **起動**: 待ち受けるコマンドを背景で打つ

   ```bash
   gwscli auth login drive --bundle=readonly </dev/null >"$dir/login.txt" 2>&1
   ```

2. **会話に出すもの**: URL と渡る権限、待つ時間の上限（`gwscli` は 5 分）
3. **受けるもの**: 許可の後のページのアドレス欄の URL の全体。貼られる前にコマンドが終了コード 0 で終われば、ブラウザから届いているので、貼らなくてよいと伝える
4. **渡し方**: 貼られた URL を `$dir/returned.txt` に書き、**コマンドと同じコンテナの中で**照らしてから渡す。照らして止まったら渡さない

   ```bash
   python3 assets/url_login.py check --output "$dir/login.txt" <"$dir/returned.txt" &&
     curl -gsS --noproxy '*' "$(cat "$dir/returned.txt")"
   ```

   `check` は、宛て先が待ち受け中の `127.0.0.1`（か `localhost`）のポートで、`state` が出した URL と同じことを確かめる。出した URL に `state` が無いコマンド（gws）では、宛て先だけを照らす
5. **成功の確かめ方**: **ログインのコマンドが**終了コード 0 で終わる。`curl` の「successful」は URL が届いたことだけを示し、その後にトークンの取得が失敗することがある

`assets/` は、この `SKILL.md` と同じディレクトリにある。

## Google の認証（gwscli）

Google Workspace の操作は、利用者が環境変数 `GWSCLI_OAUTH_CLIENT_FILE` で渡した OAuth クライアント（デスクトップ アプリ）の JSON と `gwscli` で認証する。**利用者が許可するのは最初の 1 回だけである。** JSON の中身とトークンは読まず、出力もしない。パスだけをコマンドに渡す。

1. **確かめる**: `gwscli auth status` を打つ。未認証でも終了コードは 0 なので、出力で見分ける。権限（スコープ）の一覧が出て、操作に要る権限（`gwscli auth login --print-scope-only "<操作>"` で見られる）が入っていれば、何も頼まずに使う。`No logged in user found.` でも、環境変数 `GWSCLI_OAUTH_TOKEN` があれば操作へ進む（`auth status` はこの変数を見ない）
2. **クライアントを登録する**: 未登録（`~/.config/gwscli/client_credentials.json` が無い）で `GWSCLI_OAUTH_CLIENT_FILE` があれば、エージェントが登録する。利用者にクライアントの作成や登録を頼まない

   ```bash
   printf 'Y\n' | gwscli auth setup --oauth_client_file="$GWSCLI_OAUTH_CLIENT_FILE"
   ```

   - `Y` は「保存済みのトークンを消してよいか」への回答である。渡さないと、登録せずに終了コード 0 で終わる。`Successfully configured` が出たことを確かめる
   - **登録済みなら打たない。** 保存されたログインが消え、許可のやり直しになる
   - 登録も変数も無いときだけ、[Personal mode のページ](https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp,tasksmcp&clientType=desktop&isAgent=true) でクライアントを作って JSON を落とし、置いた場所を知らせるよう頼む
3. **権限を見て、まとめて 1 回で頼む**: ログインの前に、頼まれた作業で使う操作をすべて挙げ（上げた後の共有範囲の確認のような、確かめの操作も含める）、要る権限を見る。操作ごとにログインを分けると、利用者がそのたびに許可することになる

   ```bash
   gwscli auth login --print-scope-only "drive create_file" "drive get_file_permissions"
   ```

   - 頼まれていない操作は加えない
   - 広い権限（Drive 全体の読み取りなど）が入るときは、どの操作のために、何の目的で必要かを、URL と一緒に利用者に示す。例: 「Drive 全体の読み取り: 上げたファイルの共有範囲を確かめるため（`drive get_file_permissions` が求めます）」
4. **ログインする**: 3. で挙げた操作をすべて並べて `gwscli auth login "<操作>" "<操作>" ...` を背景で起動し、URL を会話に出す。戻り先の URL を会話で受けて、待っているコマンドへ渡す（手順は上の「`127.0.0.1` へ戻る形」）
5. **5 分の期限が切れたら**、4. を起動し直して新しい URL を出す
6. **次からは 1. で終わる。** ログインは `gwscli` が保存し、期限の切れたトークンは `gwscli` がコマンドの実行のときに更新する。許可をもう一度頼むのは、権限を足すときと、ログインが失効したか消えたとき（ホームディレクトリが残らないコンテナの作り直しなど）だけである

保存したログインを消すのは `gwscli auth logout` である（クライアントの登録は残る）。

### 最後の手段: 1 時間だけの許可

**`url_login.py start`・`finish` を使うのは、`gwscli` を使えない（導入できない・動かない）ときと、5 分の期限の中で許可できないことが続いたときだけである。** 更新用のトークンを残さないので、約 1 時間で切れるたびに、利用者が許可をやり直すことになる。

1. **起動**: `python3 assets/url_login.py start --client "$GWSCLI_OAUTH_CLIENT_FILE" --scope <権限>`（変数が無ければ JSON のパスを書く。権限ごとに `--scope` を付ける）。許可の URL・渡る権限・作業用のディレクトリが出る。PKCE（S256）と `state` の値は、そのディレクトリのファイル（0600）に置かれる
2. **会話に出すもの**: 許可の URL と渡る権限
3. **受けるもの**: 許可の後の「接続できません」のページのアドレス欄の URL の全体
4. **渡し方**: `python3 assets/url_login.py finish --dir <作業用のディレクトリ> <"$dir/returned.txt"`。宛て先と `state` を照らし、認可コードをアクセストークンに替えて、作業用のディレクトリの `token`（0600）に置く
5. **成功の確かめ方**: 終了コード 0 で、出た「渡った権限」に頼んだ権限がそろっている（利用者は許可の画面で一部を外せる）
6. **使う**: `GWSCLI_OAUTH_TOKEN="$(cat <作業用のディレクトリ>/token)" gwscli ...`。`gwscli` を使えなければ、Google の API を呼ぶ処理にこのファイルを読ませる（トークンをコマンドの引数に書かない）。使い終えたら作業用のディレクトリを消す

## うまくいかないとき

| 起きたこと | すること |
| --- | --- |
| 時間切れ・コードの期限切れ・使用済みで、URL が使えない | 起動からやり直し、新しい URL を出す。Google で続けて切れるなら、上の「最後の手段: 1 時間だけの許可」へ替える |
| `check` か `finish` が、宛て先か `state` の違いで止まった | 渡さない。前に出した URL のものなら、今の URL で許可し直してもらう |
| 許可されなかった（`access_denied`） | 待っているコマンドを止める。権限を広げたり言い換えたりして頼み直さず、できなくなる作業を伝える |
| 管理者の制限で断られた | 出力をそのまま示して止まる |

## 片付け

終わったら（やめたときも）、背景のコマンドが残っていなければ `$dir` と作業用のディレクトリを消す。報告には、ログインしたサービスとアカウント・渡った権限・戻し方（`gwscli auth logout`・`gh auth logout` など）を書く。

## 会話で済ませられないとき

次のときだけ、利用者に端末での操作を頼む（区分は `ndf-ask:human-action`）。

- 上の 3 つの形のどれも使えない（端末の画面での選択が必要、手元のマシンの証明書が必要、など）
- 利用者が、自分の端末で打つ方を選んだ

自分で打つ方法も選べる。利用者は端末でログインのコマンドを打ち、出た URL を開いて許可する。ブラウザが `http://127.0.0.1:<ポート>/?...` に接続できなければ、コマンドを止めずに、**同じコンテナの別の端末**で `curl '<アドレス欄の URL>'` を打つ（`&` を含むので一重引用符で囲む）。
