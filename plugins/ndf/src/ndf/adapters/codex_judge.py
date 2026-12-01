"""構造化された判断を Codex CLI で実行する。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from ndf.adapters import agents, claude, claude_choice, run_log
from ndf.adapters.judge_reply import Reply

# 判断用の子にはプロジェクトや利用者の設定、シェル、MCP、サブエージェントを渡さない。
_DISABLE = (
    "features.shell_tool",
    "features.unified_exec",
    "features.multi_agent",
    "features.multi_agent_v2",
    "features.plugins",
    "features.hooks",
    "features.apps",
)
_FAILURES = {
    agents.AgentState.REFUSED: claude.Failure.REFUSED,
    agents.AgentState.NO_SLOT: claude.Failure.NO_SLOT,
    agents.AgentState.TIMEOUT: claude.Failure.TIMEOUT,
    agents.AgentState.STALLED: claude.Failure.TIMEOUT,
    agents.AgentState.USAGE_LIMIT: claude.Failure.USAGE_LIMIT,
}


def run_judge(run: claude_choice.ChoiceRun, schema: dict[str, Any], instructions: str, prompt: str, timeout: float) -> Reply:
    with tempfile.TemporaryDirectory(prefix="ndf-codex-judge-") as temporary:
        cwd = Path(temporary)
        paths = agents.AgentPaths.at(cwd / "judge")
        schema_path = cwd / "schema.json"
        answer_path = agents.codex_answer_path(paths.out)
        question_path = cwd / "question.txt"
        schema_path.write_text(json.dumps(schema), encoding="utf-8")
        question_path.write_text(f"{instructions}\n\n{prompt}", encoding="utf-8")
        flags = [arg for feature in _DISABLE for arg in ("-c", f"{feature}=false")]
        argv = [
            agents.executable("codex"),
            "exec",
            "--ignore-user-config",
            "--ignore-rules",
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-c",
            "project_doc_max_bytes=0",
            "-c",
            'web_search="disabled"',
            *flags,
            *run.cli_args(),
            "--json",
            "--output-schema",
            str(schema_path),
            "-o",
            str(answer_path),
            "-",
        ]
        status = agents.run_agent(
            agents.Launch(
                "codex",
                tuple(argv),
                cwd,
                paths,
                timeout,
                env=run.env_changes(),
                private=True,
                stdin=question_path,
            )
        )
        events = agents.codex_events(paths.out)
        reply = _reply(status, events, answer_path)
        recorder = claude.launch_recorder
        if (
            status.seconds is not None
            and status.exit_code is not None
            and recorder is not None
            and run.choice is not None
            and hasattr(recorder, "record_codex")
        ):
            try:
                recorder.record_codex(agents.codex_usage(events), run.meta("ask"), run.choice)
            except (OSError, ValueError) as exc:
                run_log.diag(f"Codex の判断の使用量を記録できない: {type(exc).__name__}", kind="judge_usage")
        return reply


def _reply(status: agents.AgentStatus, events: list[dict[str, Any]], answer: Path) -> Reply:
    if status.state != agents.AgentState.DONE:
        failure = _FAILURES.get(status.state)
        if status.state == agents.AgentState.FAILED:
            if status.exit_code is None:
                failure = claude.Failure.LAUNCH
            elif agents.codex_refused(events):
                failure = claude.Failure.MODEL_REFUSED
        got = Reply(error=f"Codex: {status.shown}", failure=failure)
    else:
        text = agents.whole_output(answer)
        try:
            got = Reply(answer=json.loads(text), raw=text)
        except json.JSONDecodeError:
            got = Reply(raw=text, error="Codex の回答を JSON として読めない")
    return got._replace(seconds=status.seconds)
