"""出したものを指す値と届け先のキー。リリースの処理と worker の結果が同じ名前で読む。"""

from __future__ import annotations

# 出したものを指す値のキー（worker の結果の outputs が書く。#4513）
PRODUCT_VERSION = "product_version"
# 届け先のキー（リリースの結果の items の種類。#4513）
DELIVERY = "delivery"
