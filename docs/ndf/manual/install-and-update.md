# NDF を入れる・新しくする・前に戻す

自分のパソコンに NDF を入れ、新しいバージョンに上げ、困ったときに前のバージョンへ戻すためのマニュアルです。読み終えると、この 3 つを自分で行い、今のバージョンを確かめられるようになります。

## このマニュアルに出てくる言葉

| 言葉 | 何のことか |
| --- | --- |
| NDF | ソフトウェアを作る仕事を、AI に順番どおり進めさせる道具です。次の会話ソフトに足して使います |
| Claude Code・Codex | AI と会話しながら仕事を進めるソフトです。NDF は、どちらにも入れられます |
| バージョン | NDF の新しさを表す番号です。「12.17.0」のように、点で区切った 3 つの数字です |
| コマンド | 文字で打つ命令です |
| 入手先 | NDF を受け取る場所です。画面には「marketplace」と出ます |
| 追加機能 | 会話ソフトに後から足す機能です。NDF もその 1 つです。画面には「plugin」と出ます |

## 全体の流れ

したいことに合う章だけを行います。

| したいこと | 読む章 |
| --- | --- |
| 初めて使う | 「NDF を入れる」 |
| 新しいバージョンにする | 「新しいバージョンに上げる」 |
| 上げたら調子が悪いので、前に戻す | 「前のバージョンに戻す」 |
| 今のバージョンを知りたい | 「今のバージョンを確かめる」 |

入れる・上げる・戻すときは、コマンドを打つ → 会話ソフトを起動し直す → 変わったことを確かめる、の順に進みます。**起動し直すまで、変更は使えません。**

## 始める前に用意するもの

- Claude Code か Codex が入っていて、ログインが済んでいるパソコン
- コマンドを入力する画面（Mac なら「ターミナル」、Windows なら「WSL」や「Ubuntu」という名前の画面）。会話ソフトの画面とは別に開きます
- インターネットへの接続
- NDF と一緒に使うソフト。[NDF に必要なソフトの一覧](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/docs/prerequisites.md) の「どの使い方でも必要なもの」を、先に入れておきます。専門的な内容なので、難しければ、パソコンを管理している人にこの一覧を見せて頼んでください

コマンドは 1 行ずつ打ち、そのたびに Enter キーを押します。前のコマンドが終わってから、次を打ちます。

### 会話ソフトの起動し直し方

1. 会話の画面で `/exit` と打ち、Enter キーを押します。
   - 会話が終わり、コマンドを入力する画面に戻ります。
2. Claude Code なら `claude`、Codex なら `codex` と打ち、Enter キーを押します。
   - 会話の画面が出ます。

会話ソフトを専用のアプリで使っているときは、アプリを終了し、もう一度開きます。

## NDF を入れる

### Claude Code に入れる

1. 次のコマンドを打ちます。

   ```bash
   claude plugin marketplace add https://github.com/devbasex/ai-plugins
   ```

   - 「Successfully added marketplace: ai-plugins」と出れば、入手先を登録できています。
2. 次のコマンドを打ちます。

   ```bash
   claude plugin install ndf@ai-plugins
   ```

   - 「Successfully installed plugin: ndf@ai-plugins」と出れば、入っています。
3. 上の「会話ソフトの起動し直し方」で、Claude Code を起動し直します。開いていなければ、2 だけを行います。
   - 会話の画面が出ます。
4. 会話の画面で `/ndf:` と打ちます。Enter キーはまだ押しません。
   - `ndf:` で始まる候補が並べば完了です。打った文字は消して構いません。

### Codex に入れる

1. 次のコマンドを打ちます。

   ```bash
   codex plugin marketplace add https://github.com/devbasex/ai-plugins
   ```

   - 「Added marketplace `ai-plugins`」と出れば、入手先を登録できています。
2. 次のコマンドを打ちます。

   ```bash
   codex plugin add ndf@ai-plugins
   ```

   - 「Added plugin `ndf` from marketplace `ai-plugins`」と出れば、入っています。
3. 上の「会話ソフトの起動し直し方」で、Codex を起動し直します。開いていなければ、2 だけを行います。
   - 会話の画面が出ます。
4. 下の「今のバージョンを確かめる」を行います。
   - `ndf@ai-plugins` の行に「installed, enabled」と出れば完了です。

### コマンドを入力する画面でも使えるようにする

NDF の設定を変えるときや、頼んだ仕事の進み具合を自分で見るときは、`ndf` で始まるコマンドを打ちます。ほかのマニュアルに `ndf` で始まるコマンドが出てきて、打ちたくなったときに、次の手順を行います。この手順は、Claude Code だけで行えます。Codex だけを使っているときは、進み具合や設定を、AI との会話で聞いたり頼んだりしてください。

**次の手順 1 の文を打つと、確認の質問は出ず、そのまま最後まで進みます。** 先に、パソコンの何が変わるかを読み、よければ始めてください。

- コマンドを入力する画面で、`ndf` で始まるコマンドが使えるようになります。そのために、この画面を開いたときに読み込まれる設定が書き換わります
- `claude` と打つと、NDF を通して Claude Code が始まるようになります。会話が長くなったときに、NDF が Claude Code を自動で起動し直せるようにするためです。打つ文字は、これまでと同じ `claude` です

1. Claude Code の会話の画面で、次の文を打ちます。

   ```text
   /ndf:install-wrapper
   ```

   - 変わる内容の説明が出た後、続けて導入が進み、入れ終わったと返事が来ます。
2. コマンドを入力する画面を閉じて、新しく開きます。
   - 新しい画面が開き、文字を打てるようになります。
3. 次のコマンドを打ちます。

   ```bash
   ndf --help
   ```

   - 「使い方: ndf」で始まる説明が出れば完了です。

入れた後にやめたくなったら、次の手順で元に戻します。このときも、確認の質問は出ません。

1. Claude Code の会話の画面で、`/ndf:install-wrapper uninstall` と打ちます。
   - 取り外しが終わったと返事が来ます。
2. コマンドを入力する画面を閉じて、新しく開きます。
   - これで元に戻ります。`ndf` で始まるコマンドは使えなくなり、`claude` は NDF を通さずに始まります。

## 今のバージョンを確かめる

使っている会話ソフトに合わせて、どちらかのコマンドを打ちます。

Claude Code:

```bash
claude plugin list
```

- `ndf@ai-plugins` の下の「Version」に、今のバージョンが出ます。

Codex:

```bash
codex plugin list
```

- `ndf@ai-plugins` の行に、今のバージョンが出ます。

## 新しいバージョンに上げる

何が変わったかは、[バージョンごとの変更点の一覧](https://github.com/devbasex/ai-plugins/releases) の「ndf」で始まる項目で読めます。

始める前に、今のバージョンを確かめて、書き留めておきます。前に戻すときに使います。

### Claude Code で上げる

1. 次のコマンドを打ちます。

   ```bash
   claude plugin marketplace update ai-plugins
   ```

   - 「Successfully updated marketplace: ai-plugins」と出ます。
2. 次のコマンドを打ちます。

   ```bash
   claude plugin update ndf@ai-plugins
   ```

   - 「updated from … to …」と出れば、上がっています。
   - 「already at the latest version」と出れば、もう最新です。ここで終わりです。
3. 「会話ソフトの起動し直し方」で、Claude Code を起動し直します。
   - 会話の画面が出ます。
4. 「今のバージョンを確かめる」を行います。
   - 新しい番号が出れば完了です。

### Codex で上げる

1. 次のコマンドを打ちます。

   ```bash
   codex plugin marketplace upgrade ai-plugins
   ```

   - 「Upgraded marketplace `ai-plugins`」と出ます。「timed out」（時間切れ）と出たら、数分待ってからもう一度打ちます。
2. 次のコマンドを打ちます。

   ```bash
   codex plugin add ndf@ai-plugins
   ```

   - 「Added plugin `ndf` from marketplace `ai-plugins`」と出ます。
3. 「会話ソフトの起動し直し方」で、Codex を起動し直します。
   - 会話の画面が出ます。
4. 「今のバージョンを確かめる」を行います。
   - 書き留めた番号より新しい番号が出れば完了です。同じ番号なら、もう最新です。

NDF に仕事を任せている途中でも、上げて構いません。進めていた仕事は失われません。起動し直した後に進んでいなければ、会話で「前の仕事の続きを進めて」と頼みます。

## 前のバージョンに戻す

入手先をいったん消し、戻したいバージョンを指定して登録し直します。

**先に、次の 2 つを確かめてください。**

- 名前の後ろが `@ai-plugins` のほかの追加機能にも影響します。Claude Code では一度すべて消え、入れ直すと、NDF と同じ時期の古いものになります。Codex でも、古いものに変わることがあります。「今のバージョンを確かめる」のコマンドで、入っているものの名前を書き留めておきます
- Claude Code では、それらの追加機能のために Claude Code の中に保存した設定も消えます。プロジェクトごとに決めた NDF の設定は残ります

戻す番号は、上げる前に書き留めた番号です。書き留めていなければ、[バージョンごとの変更点の一覧](https://github.com/devbasex/ai-plugins/releases) で、今より 1 つ前の「ndf」の番号を選びます。戻せるのは 9.5.0 以降です。下の手順の `12.16.0` は例です。戻したいバージョンの番号に置き換えます。番号のすぐ前にある `ndf--v` という文字は、消さずに残します。

### Claude Code で戻す

1. 次のコマンドを打ちます。

   ```bash
   claude plugin marketplace remove ai-plugins
   ```

   - 「Also uninstalled … ndf@ai-plugins」と出ます。NDF が一度消えますが、このまま進みます。
2. 次のコマンドを打ちます。

   ```bash
   claude plugin marketplace add devbasex/ai-plugins@ndf--v12.16.0
   ```

   - 「Successfully added marketplace: ai-plugins」と出ます。
3. 次のコマンドを打ちます。

   ```bash
   claude plugin install ndf@ai-plugins
   ```

   - 「Successfully installed plugin: ndf@ai-plugins」と出ます。
4. ほかの追加機能も使っていたら、書き留めた名前で、3 のコマンドの `ndf@ai-plugins` を置き換えて打ちます。
   - 「Successfully installed plugin」と出ます。
5. 「会話ソフトの起動し直し方」で、Claude Code を起動し直します。
   - 会話の画面が出ます。
6. 「今のバージョンを確かめる」を行います。
   - 指定した番号が出れば完了です。

### Codex で戻す

1. 次のコマンドを打ちます。

   ```bash
   codex plugin marketplace remove ai-plugins
   ```

   - 「Removed marketplace `ai-plugins`」と出ます。
2. 次のコマンドを打ちます。

   ```bash
   codex plugin marketplace add https://github.com/devbasex/ai-plugins --ref ndf--v12.16.0
   ```

   - 「Added marketplace `ai-plugins`」と出ます。
3. 次のコマンドを打ちます。

   ```bash
   codex plugin add ndf@ai-plugins
   ```

   - 「Added plugin `ndf` from marketplace `ai-plugins`」と出ます。
4. 「会話ソフトの起動し直し方」で、Codex を起動し直します。
   - 会話の画面が出ます。
5. 「今のバージョンを確かめる」を行います。
   - 指定した番号が出れば完了です。

### 最新に戻るとき

前のバージョンに戻した後は、「新しいバージョンに上げる」の手順を行っても、バージョンは上がりません。次の順で戻ります。

1. 使っている会話ソフトの「戻す」の手順 1 のコマンドを打ち、入手先を消します。
   - Claude Code では「Also uninstalled … ndf@ai-plugins」、Codex では「Removed marketplace `ai-plugins`」と出ます。
2. 「NDF を入れる」のうち、「Claude Code に入れる」か「Codex に入れる」を最初から行います。「コマンドを入力する画面でも使えるようにする」は、やり直しません。
   - 「今のバージョンを確かめる」で、最新の番号が出れば完了です。
3. ほかの追加機能も使っていたら、NDF を入れたコマンドの `ndf@ai-plugins` を、書き留めた名前に置き換えて打ちます。
   - Claude Code では「Successfully installed plugin」、Codex では「Added plugin」と出ます。

## うまくいかないとき

| 困ったこと | すること |
| --- | --- |
| 「Cannot add marketplace "ai-plugins"」と出る | 入手先が、違う書き方でもう登録されています。「最新に戻るとき」を行います。その前に、「前のバージョンに戻す」の初めにある 2 つの注意を読みます |
| 上げたのに、前の番号のまま | 会話ソフトを起動し直したかを確かめます。前のバージョンに戻したことがあれば、「最新に戻るとき」を行います |
| `claude` や `codex` が見つからないと出る | 会話ソフトが入っていないか、コマンドで使えるようになっていません。パソコンを管理している人に聞いてください |
| `/ndf:` の候補が出ない | Claude Code を起動し直します。それでも出なければ、「今のバージョンを確かめる」で `ndf@ai-plugins` があるかを見ます |
| 解決しない | 社内で NDF に詳しい人か、パソコンを管理している人に、打ったコマンドと、出た文を伝えます |
