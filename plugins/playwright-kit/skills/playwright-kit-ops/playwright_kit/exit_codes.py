"""単発スキャンの CLI (`scripts/run_a11y_scan.py` / `scripts/check_cwv.py`) が共有する終了コード。"""

# 検査できなかった URL が 1 件以上ある。違反・poor あり (1) と引数の誤り (2) のどちらとも分ける。
EXIT_NOT_CHECKED = 3
