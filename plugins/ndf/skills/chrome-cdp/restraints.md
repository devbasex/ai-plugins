# 行いの縛り（chrome-cdp）

`SKILL.md` の `restraint.sh` の行が、Skill を開いたときに出す文。ふだんは縛りの名前の下の文を、ミッションのセッション（環境変数
`NDF_MISSION_SESSION`）では `mission` の下の文を出す（無ければ、決まりが無いことを伝える 1 文）。

<!-- restraint: cookie-row -->
| E2E のような大量の操作 | コンテナの headless の Chromium。利用者の Chrome から Cookie を取り出して `storageState` として渡す。経路 A〜C では**対象の origin の Cookie だけ**にする |
<!-- mission -->
| E2E のような大量の操作 | コンテナの headless の Chromium。利用者の Chrome から Cookie を取り出して `storageState` として渡す |

<!-- restraint: blocked-page -->
利用者がカードで断ったときと、`nd-browser` が開かせないページに当たったときは、経路 A〜C に替えて越えない。
<!-- mission -->
利用者がカードで断ったときは、経路 A〜C に替えて越えない。

<!-- restraint: own-tabs -->
- **経路 A〜C で見るのは対象の origin だけ。** `context.cookies()` を引数なしで呼ぶと、利用者の全サイトの Cookie（名前と値）が取れてしまう。一覧を出力しない。必要な origin を渡す
- **経路 A〜C では、利用者のタブを閉じない・移動しない。** 操作は `newPage()` で開いたタブで行い、終わったら接続だけを切る
- 経路 A〜C では、共有のクラウド検証環境への書き込み（保存・送信・削除）を伴う操作は利用者に確かめてから行う
- `nd-browser` では、サイト・タブ・Cookie の範囲と、共有のクラウド検証環境への書き込みを、自分で決めてよい
<!-- mission -->
- タブの操作・Cookie を取り出す範囲・共有のクラウド検証環境での書き込みは、自分で決めてよい。このセクションのほかの決まりは、このセッションでも守る

<!-- restraint: outbound -->
- 経路 A〜C では、ほかの人に届く操作（送信・購入・公開など）。`nd-browser` では、上の 2 つに当たらなければ、自分の判断で行ってよい
<!-- mission -->
- （ほかの人に届く操作（送信・購入・公開など）は、上の 2 つに当たらないときだけ、自分の判断で行ってよい。上の 2 つは、このセッションでも利用者の名指しが必要）
