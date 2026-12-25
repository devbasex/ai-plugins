"""AI の呼び出しの使用量（#6351）: 人が読む報告はトークンの量で出し、ドルは従量の接続で払った分だけを出す。

回答は `claude -p` の結果の JSON の形の偽の値で、実の claude を使わない。
"""

from __future__ import annotations

from ndf.adapters import claude
from ndf.domains.run import spend
from ndf.domains.run.spend import Spend

# 実測の形の `modelUsage`（主モデルとサブエージェントのモデル。値は偽の値）
MODELS = {
    "claude-opus": {
        "inputTokens": 1_000,
        "outputTokens": 300_000,
        "cacheReadInputTokens": 40_000_000,
        "cacheCreationInputTokens": 1_500_000,
    },
    "claude-haiku": {"inputTokens": 20, "outputTokens": 5, "cacheReadInputTokens": 2_000_000, "cacheCreationInputTokens": 0},
}


def _reply(**values: object) -> claude.ClaudeReply:
    return claude.ClaudeReply(True, {}, "", 1.25, launched=True)._replace(**values)


def test_サブスクリプションのアカウントの呼び出しは_トークンの量で読み_ドルを書かない() -> None:
    got = spend.of_reply(_reply(model_usage=MODELS), metered=False)

    assert got.tokens_record() == {
        "input_tokens": 1_020,
        "output_tokens": 300_005,
        "cache_creation_input_tokens": 1_500_000,
        "cache_read_input_tokens": 42_000_000,
        spend.UNREAD: 0,
    }
    assert (got.usd, got.metered_usd) == (1.25, 0.0)  # 機械が読む換算の額は残す
    assert got.line() == "1.8M トークン（ほかにキャッシュの読み取り 42M）" and "$" not in got.line()


def test_従量の接続の呼び出しは_払った額をドルで添える() -> None:
    got = spend.of_reply(_reply(model_usage=MODELS), metered=True)

    assert got.metered_usd == 1.25 and "従量の費用 $1.25" in got.line()


def test_サブスクリプションと従量の接続が混ざった実行は_従量の分だけをドルで出す() -> None:
    got = spend.of_reply(_reply(model_usage=MODELS), metered=False) + spend.of_reply(_reply(cost=0.5, model_usage=MODELS), metered=True)

    assert (got.usd, got.metered_usd) == (1.75, 0.5) and "従量の費用 $0.50" in got.line()


def test_modelUsage_が無ければ_起動の_usage_を読む() -> None:
    usage = {"input_tokens": 3, "output_tokens": 4, "cache_creation_input_tokens": 5, "cache_read_input_tokens": 6}

    assert spend.of_reply(_reply(usage=usage), metered=False).tokens.as_dict() == usage


def test_トークンを読めなかった呼び出しは_0_と見せず_読めた範囲と分かる() -> None:
    got = spend.of_reply(_reply(model_usage=MODELS), metered=False) + spend.of_reply(_reply(), metered=False)

    assert got.unread == 1 and got.tokens.input_tokens == 1_020
    assert "読めた範囲（トークンを読めなかった呼び出し 1 件を除く）" in got.line()


def test_起動しなかった呼び出しは何も数えない() -> None:
    got = spend.of_reply(claude.ClaudeReply.failed("", "スロットが無い"), metered=False)

    assert got == Spend()


def test_続けて流した記録は累計になる() -> None:
    first = Spend(tokens=spend.usage_of({"input_tokens": 10, "output_tokens": 1}), unread=1).tokens_record()
    second = Spend(tokens=spend.usage_of({"input_tokens": 5, "cache_read_input_tokens": 7})).tokens_record()

    assert spend.summed([first, second, None]) == {
        "input_tokens": 15,
        "output_tokens": 1,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 7,
        spend.UNREAD: 1,
    }


def test_応答の回数は結果の_num_turns_を読み_会話を続けた呼び出しでも引かない() -> None:
    reply = claude.parse_reply('{"result": "{}", "num_turns": 7, "total_cost_usd": 2.0, "modelUsage": {}, "usage": {"input_tokens": 9}}')
    first = spend.of_reply(reply, metered=False)

    assert (first + first).turns == 14
    assert spend.since(first, spend.session_total(reply)).turns == 7  # num_turns は起動 1 回分で、累計ではない
