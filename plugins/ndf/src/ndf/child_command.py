"""このプラグインのサブコマンドを子プロセスで打つ argv（`ndf_command`）と、その出力を読む文字コード（`child_encoding`・`child_decoding`）。

サブコマンドを子プロセスで打つ所は、ここの `ndf_command` で argv を組む。`bin/start.py` が `PYTHONPATH` を呼び出し元の値へ
戻すので（#4029）、子へは自分の `src` を argv で渡して子の `sys.path` にだけ入れる（環境変数は呼び出し元の値のまま）。
子は `-I` で起動し、起動時の import の探索に呼び出し元の `PYTHONPATH` を使わない（その道の `sitecustomize` が同じ名前の
パッケージを先に `sys.modules` へ入れない）。環境変数は消さないので、子の下のステップは呼び出し元の値をそのまま受ける。
子の標準出力・標準エラーは UTF-8 に決め（`CHILD_ENCODING`）、読む側も `child_encoding` で UTF-8 と分かる。ロケールの
文字コードは呼び出し元のまま（`-I` が無視する `PYTHONUTF8` は `-X utf8=` で写す）なので、子の下のステップの出力は従来どおり
ロケールで読む。`os.execv` で自分を置き換えるとき（`ndf answer work`）は、呼び出し元が置き換える前の文字コードで読むので、
今の標準出力・標準エラーの文字コードを写す（`ndf_command` の `keep_streams`）。
このモジュールはエントリポイント（`ndf.cli`）を読まず、標準ライブラリだけを使うので、どの層からも読める。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Optional

# このプラグインの Python のパッケージの名前（`python -m` で打つ名前）
PACKAGE = __package__.partition(".")[0]
# このパッケージの保存先（`src`。子プロセスの import の道）
SRC = Path(__file__).resolve().parents[1]
# `ndf_command` の子の標準出力・標準エラーの文字コード。子の出力をパイプで読む側はこれで読む（`child_encoding`）
CHILD_ENCODING = "utf-8"
# `ndf_command` の子の標準出力・標準エラーの文字コードと誤りの扱い（既定。`keep_streams` なら呼び出し元の値を写す）
_CHILD_STREAMS = ((CHILD_ENCODING, "surrogateescape"), (CHILD_ENCODING, "backslashreplace"))


def _boot(streams: tuple[tuple[str, str], tuple[str, str]]) -> str:
    """子プロセスの起動の 1 行（標準出力・標準エラーを `streams` の文字コードと誤りの扱いに決め直し、第 1 引数の `src` を
    sys.path の頭へ入れ、残りの引数で `python -m ndf` と同じに走らせる）。ロケールの文字コードは変えない。"""
    (out_enc, out_err), (err_enc, err_err) = streams
    return (
        "import runpy, sys; "
        f"sys.stdout and sys.stdout.reconfigure(encoding={out_enc!r}, errors={out_err!r}); "
        f"sys.stderr and sys.stderr.reconfigure(encoding={err_enc!r}, errors={err_err!r}); "
        f"sys.path.insert(0, sys.argv.pop(1)); runpy.run_module({PACKAGE!r}, run_name='__main__', alter_sys=True)"
    )


# `-I` が無視する UTF-8 モードの指定（`PYTHONUTF8`）。呼び出し元の値を `-X utf8=` で子へ写す
_UTF8_MODE_ENV = "PYTHONUTF8"
_UTF8_MODES = ("0", "1")


def ndf_command(*args: str, keep_streams: bool = False) -> list[str]:
    """このプラグインのサブコマンドを子プロセスで打つ argv（同じ Python で `python -m ndf` と同じに走らせる）。

    自分の `src` は子の `sys.path` の頭へだけ入れ、環境変数（`PYTHONPATH`）には入れない（子孫のステップへ渡らない。#4029）。
    `-I` で作業ディレクトリと `PYTHON*` の環境変数（呼び出し元の `PYTHONPATH` とその道の `sitecustomize`）を import の道に
    入れない。環境変数そのものは子の `os.environ` に残る。

    `-I` は `PYTHONUTF8`・`PYTHONIOENCODING` も無視するので、子の標準出力・標準エラーは起動の 1 行で決める。既定は
    `CHILD_ENCODING`（ロケールや呼び出し元の指定で親子の文字コードが食い違わない。読む側は `child_encoding` で選ぶ）。
    `keep_streams` は今の標準出力・標準エラーの文字コードと誤りの扱いを写す（`os.execv` で自分を置き換えるとき。呼び出し元は
    置き換える前のプロセスの文字コードで読むため。`ndf answer work`）。ロケールの文字コードは変えず、`PYTHONUTF8` は
    `-X utf8=` で写す（子の下のステップの出力は、従来どおり呼び出し元のロケールで読む。#4029）。"""
    mode = os.environ.get(_UTF8_MODE_ENV)
    utf8 = ["-X", f"utf8={mode}"] if mode in _UTF8_MODES else []
    streams = _current_streams() if keep_streams else _CHILD_STREAMS
    return [sys.executable, "-I", *utf8, "-c", _boot(streams), str(SRC), *args]


def _current_streams() -> tuple[tuple[str, str], tuple[str, str]]:
    """今の標準出力・標準エラーの文字コードと誤りの扱い（無いストリームは `_CHILD_STREAMS` の値）。"""
    pairs = []
    for stream, fallback in zip((sys.stdout, sys.stderr), _CHILD_STREAMS):
        encoding, errors = getattr(stream, "encoding", None), getattr(stream, "errors", None)
        pairs.append((encoding, errors or fallback[1]) if encoding else fallback)
    return pairs[0], pairs[1]


def child_encoding(argv: list[str]) -> Optional[str]:
    """`argv` の出力を読む文字コード。`ndf_command` の子なら `CHILD_ENCODING`、ほかのコマンドは None（ロケールで読む）。"""
    head = ndf_command()
    return CHILD_ENCODING if argv[: len(head)] == head else None


def child_decoding(argv: list[str]) -> dict[str, Any]:
    """`argv` の出力を読む `subprocess.run` の引数。`ndf_command` の子は `CHILD_ENCODING` で厳密に読み（読めなければ
    `UnicodeDecodeError`）、ほかのコマンドはロケールで読む（`text=True`）。"""
    encoding = child_encoding(argv)
    return {"text": True} if encoding is None else {"encoding": encoding}
