# 行いの縛り（requirements-design）

`SKILL.md` の `restraint.sh` の行が、Skill を開いたときに出す文。ふだんは縛りの名前の下の文を、ミッションのセッション（環境変数
`NDF_MISSION_SESSION`）では `mission` の下の文を出す（無ければ、決まりが無いことを伝える 1 文）。

<!-- restraint: glossary-pick -->
- 1 件以上（既に文書かコードのあるプロジェクト）: 候補から領域の語を選び、語・意味・コンテキストの案を添えて
     利用者へ一覧で示す
   - 0 件（スクラッチのプロジェクト）: リクエスト文から語とコンテキストを大まかに起動し、同じ形で示す
4. 利用者が採った語だけを用語集のファイルへ書き、`ndf records glossary render` で文書を作り直す。
   採る語が 0 件でもよい（ほぼ空の用語集のまま設計へ進める）
<!-- mission -->
採る語は自分で決め、用語集のファイルへ書き、`ndf records glossary render` で文書を作り直す。0 件でもよい

<!-- restraint: redline-row -->
| 課金・外部公開・安全性（レッドライン）に関わる | 利用者に質問して止まる。`metadata.source` は費用なら `ndf-ask:cost`、外部へ出すなら `ndf-ask:irreversible` かレッドラインの番号（`ndf-ask:redline:C5` など。[asking.md](../development-workflow/references/asking.md)） |
<!-- mission -->
| 共通原則の C3〜C5（必ず人の承認が要る操作）に当たる | 利用者に質問して止まる（`metadata.source` は `ndf-ask:redline:<番号>`） |

<!-- restraint: undecided-words -->
3. 用語集を変えたら `ndf records glossary render` で文書を作り直し、`ndf records glossary meanings` が `ok` になり、当たりが 0 件になるまで繰り返す。採るかを決められない語は
   利用者へ一覧で示す
<!-- mission -->
3. 用語集を変えたら `ndf records glossary render` で文書を作り直し、`ndf records glossary meanings` が `ok` になり、当たりが 0 件になるまで繰り返す。採るかは自分で決める

<!-- restraint: stop-and-ask -->
止まるべきときは、決められない点だけを箇条書きにして質問する。全体を作り直させる質問には
しない。
<!-- mission -->
決められない点は、最も筋の通る案を選び、前提として書いて進む。
