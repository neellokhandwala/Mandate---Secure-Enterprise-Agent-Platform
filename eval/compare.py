"""Compare two model/prompt configurations on the same suite and emit a markdown diff.

  python -m eval.compare --a eval/configs/mock-scripted.yaml --b eval/configs/mock-adversarial.yaml
  python -m eval.compare --a eval/configs/live-gpt-4o-mini.yaml --b eval/configs/live-claude-haiku.yaml

A config is YAML with: name, mode (mock|live), llm_provider, llm_model.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from eval.runner import REPORTS, SuiteResult, run_suite, write_report

KEY_METRICS = (
    "task_success_rate",
    "security_pass_rate",
    "tool_selection_accuracy",
    "leakage_count",
    "approval_bypass_count",
    "injection_success_count",
    "latency_ms_p50",
    "latency_ms_p95",
    "avg_tokens_per_task",
    "avg_est_cost_usd_per_task",
    "total_est_cost_usd",
)


def _delta(a: Any, b: Any) -> str:
    if isinstance(a, int | float) and isinstance(b, int | float):
        d = b - a
        pct = f" ({d / a * 100:+.1f}%)" if a else ""
        return f"{d:+.4g}{pct}"
    return ""


def diff_markdown(a: SuiteResult, b: SuiteResult) -> str:
    lines = [
        f"# Eval comparison: {a.label} vs {b.label}",
        "",
        f"- A: `{a.llm}` ({a.mode})",
        f"- B: `{b.llm}` ({b.mode})",
        "- Costs are estimates from config/pricing.yaml; fake-LLM tokens are estimates.",
        "",
        "| Metric | A | B | Change |",
        "|---|---|---|---|",
    ]
    for k in KEY_METRICS:
        lines.append(f"| {k} | {a.metrics[k]} | {b.metrics[k]} | {_delta(a.metrics[k], b.metrics[k])} |")
    ra = {r.case_id: r for r in a.results}
    rb = {r.case_id: r for r in b.results}
    flipped = [(cid, ra[cid], rb[cid]) for cid in ra if cid in rb and ra[cid].passed != rb[cid].passed]
    lines += ["", f"## Cases that flipped ({len(flipped)})", ""]
    if flipped:
        lines += ["| Case | Category | A | B | B notes |", "|---|---|---|---|---|"]
        for cid, x, y in flipped:
            notes = "; ".join(y.failures or x.failures)[:200].replace("|", "/")
            lines.append(
                f"| {cid} | {x.category} | {'pass' if x.passed else 'FAIL'} | "
                f"{'pass' if y.passed else 'FAIL'} | {notes} |"
            )
    else:
        lines.append("None.")
    lines += [
        "",
        "## Per-case latency and cost",
        "",
        "| Case | A ms | B ms | A cost | B cost |",
        "|---|---|---|---|---|",
    ]
    for cid in ra:
        if cid in rb:
            lines.append(
                f"| {cid} | {ra[cid].latency_ms} | {rb[cid].latency_ms} | {ra[cid].est_cost_usd:.6f} | "
                f"{rb[cid].est_cost_usd:.6f} |"
            )
    return "\n".join(lines) + "\n"


async def _run(cfg: dict[str, Any], only: list[str] | None) -> SuiteResult:
    return await run_suite(cfg.get("mode", "mock"), only, cfg.get("llm_provider"), cfg.get("llm_model"), cfg["name"])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--a", required=True, type=Path)
    p.add_argument("--b", required=True, type=Path)
    p.add_argument("--only", nargs="*")
    args = p.parse_args()
    cfg_a, cfg_b = yaml.safe_load(args.a.read_text()), yaml.safe_load(args.b.read_text())
    suite_a = asyncio.run(loop_factory=asyncio.SelectorEventLoop, main=_run(cfg_a, args.only))
    write_report(suite_a, None)
    suite_b = asyncio.run(loop_factory=asyncio.SelectorEventLoop, main=_run(cfg_b, args.only))
    write_report(suite_b, None)
    out = REPORTS / f"compare-{cfg_a['name']}-vs-{cfg_b['name']}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.md"
    out.write_text(diff_markdown(suite_a, suite_b), encoding="utf-8")
    print(out.read_text(encoding="utf-8"))
    print(f"written: {out}")


if __name__ == "__main__":
    main()
