"""URL の userinfo（`user:pass@`）を探すパターン。誤りの文とバックアップで伏せる側と、値を保存しない側が同じ定義を使う。"""

from __future__ import annotations

import re

# `://` の直後の userinfo と `@`。1 つ目は `/`・`?`・`#` の手前の最後の `@` まで。2 つ目は `?`・`#` を符号化せずに持つ
# パスワードも拾う（伏せ漏れより、伏せすぎと数えすぎを選ぶ）
URL_USERINFO = re.compile(r"(?<=://)(?:[^\s/?#]*@|[^\s/@]+@)")
