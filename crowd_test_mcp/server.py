"""crowd-test MCP server: let any MCP client unleash the mob.

Exposes crowd-test (https://github.com/anhhuyn411-alt/crowd-test) as MCP
tools, so Claude Desktop, Claude Code, Cursor, or any other MCP client can
send a crowd of AI virtual users at a website and read back the damage report.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from crowdtest.crew import run_crew
from crowdtest.persona import generate_mob, load_builtin_personas
from crowdtest.report import write_reports
from crowdtest.results import CrewResult

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5",
    "openai": "gpt-4o",
}

VERIFY_LEVELS = ("none", "detective", "cross", "tribunal")

SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2}

BADGES = {
    "confirmed": "verified",
    "not_reproduced": "not reproduced - excluded from grade",
    "disputed": "disputed by an independent engine - excluded from grade",
    "": "unverified",
}

mcp = FastMCP(
    "crowd-test",
    instructions=(
        "Unleash a mob of AI virtual-user personas on a website and get a "
        "damage report with a survival grade. Only test sites the user owns "
        "or has permission to test. Runs drive real browsers and can take "
        "several minutes."
    ),
)


def resolve_llm(provider: str, model: str | None):
    """Resolve provider/model and return (provider, model, factory).

    Unlike the CLI this raises instead of exiting: an MCP tool error must
    reach the client as a readable message, not kill the server process.
    """
    if provider == "auto":
        if os.environ.get("ANTHROPIC_API_KEY"):
            provider = "anthropic"
        elif os.environ.get("OPENAI_API_KEY"):
            provider = "openai"
        else:
            raise RuntimeError(
                "No API key found. Set ANTHROPIC_API_KEY or OPENAI_API_KEY in "
                "the MCP server's environment (the env block of your MCP config)."
            )
    if provider not in DEFAULT_MODELS:
        raise RuntimeError(f"Unknown provider: {provider}")

    chosen = model or DEFAULT_MODELS[provider]
    if provider == "anthropic":
        from browser_use.llm import ChatAnthropic

        return provider, chosen, lambda: ChatAnthropic(model=chosen)
    from browser_use.llm import ChatOpenAI

    return provider, chosen, lambda: ChatOpenAI(model=chosen)


def collect_personas(personas: str, mob: int, seed: int | None):
    chosen = []
    if personas == "all":
        chosen.extend(load_builtin_personas())
    elif personas != "none":
        names = [n.strip() for n in personas.split(",") if n.strip()]
        chosen.extend(load_builtin_personas(names))
    if mob > 0:
        chosen.extend(generate_mob(mob, seed=seed))
    if not chosen:
        raise RuntimeError(
            'No personas selected: personas="none" and mob=0. '
            'Pass persona names, "all", or mob > 0.'
        )
    return chosen


def default_out_dir(url: str) -> Path:
    host = url.split("//")[-1].split("/")[0].replace(":", "_") or "site"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path.home() / "crowd-test-reports" / f"{host}-{stamp}"


def build_summary(crew: CrewResult, md_path: Path, html_path: Path) -> str:
    """Compact, LLM-friendly digest; the full report stays on disk."""
    grade = crew.survival_grade()
    score = crew.survival_score()
    counts = crew.findings_by_severity()
    lines = [
        f"# Survival grade: {grade or 'n/a'} (score {score if score is not None else 'n/a'}/100)",
        "",
        f"URL: {crew.url}",
        f"Personas: {len(crew.results)} sent, {len(crew.completed)} completed",
        f"Counted findings: {counts['critical']} critical, "
        f"{counts['major']} major, {counts['minor']} minor",
        "",
        "## Personas",
    ]
    for r in crew.results:
        status = "ok" if r.ok else f"FAILED ({r.error or 'unknown error'})"
        sat = f", satisfaction {r.satisfaction_score}/10" if r.satisfaction_score is not None else ""
        lines.append(f"- {r.display_name}: {status}{sat}")

    ranked = sorted(
        crew.all_findings, key=lambda rf: SEVERITY_ORDER.get(rf[1].severity, 9)
    )
    if ranked:
        lines += ["", "## Findings (all, ranked)"]
        for persona, f in ranked[:20]:
            lines.append(
                f"- [{f.severity}] {f.title} ({BADGES.get(f.verified, f.verified)}) "
                f"— reported by {persona.display_name}"
                + (f" — at {f.where}" if f.where else "")
            )
        if len(ranked) > 20:
            lines.append(f"- ... {len(ranked) - 20} more in the full report")

    lines += [
        "",
        "## Full reports",
        f"- markdown: {md_path}",
        f"- html: {html_path}",
    ]
    return "\n".join(lines)


async def run_crowd_test(
    url: str,
    personas: str = "all",
    mob: int = 0,
    seed: int | None = None,
    goal: str | None = None,
    verify: str = "cross",
    provider: str = "auto",
    model: str | None = None,
    max_steps: int = 25,
    concurrency: int = 3,
    out_dir: str | None = None,
) -> str:
    """Send a crowd of AI virtual users at a URL and return the damage summary.

    Only test sites the user owns or has permission to test. A run drives real
    browsers and typically takes several minutes; more personas and higher
    verify levels take longer.

    Args:
        url: The website to test.
        personas: Comma-separated built-in persona names, "all", or "none".
        mob: Additionally generate this many random virtual users.
        seed: Random seed making a mob reproducible.
        goal: Extra mission given to every persona.
        verify: Verification depth: "none", "detective" (independent agent
            re-checks critical/major findings), "cross" (adds a Playwright
            cross-engine probe; default), or "tribunal" (adds a Microsoft
            Webwright agent as a third harness).
        provider: "auto" (default, from env keys), "anthropic", or "openai".
        model: Model id override.
        max_steps: Max browser actions per persona.
        concurrency: How many personas browse at once.
        out_dir: Report directory (default: ~/crowd-test-reports/<host>-<time>).
    """
    if verify not in VERIFY_LEVELS:
        raise RuntimeError(f"verify must be one of {VERIFY_LEVELS}")
    crowd = collect_personas(personas, mob, seed)
    resolved_provider, _model, llm_factory = resolve_llm(provider, model)

    crew = await run_crew(
        crowd,
        url,
        llm_factory,
        extra_goal=goal,
        headless=True,
        max_steps=max_steps,
        concurrency=concurrency,
        verify=verify in ("detective", "cross", "tribunal"),
        cross=verify in ("cross", "tribunal"),
        tribunal=verify == "tribunal",
        provider=resolved_provider,
    )

    target = Path(out_dir) if out_dir else default_out_dir(url)
    target.mkdir(parents=True, exist_ok=True)
    md_path, html_path = write_reports(crew, str(target))
    return build_summary(crew, Path(md_path), Path(html_path))


async def list_personas() -> str:
    """List the built-in ringleader personas and what each one catches."""
    lines = []
    for p in load_builtin_personas():
        lines.append(
            f"- {p.name}: {p.display_name} (age {p.age}, tech {p.tech_savviness}, "
            f"patience {p.patience}, device {p.device})"
        )
    return "\n".join(lines)


async def preview_mob(count: int = 5, seed: int | None = None) -> str:
    """Preview the random mob members a given count/seed would generate."""
    lines = []
    for p in generate_mob(count, seed=seed):
        goals = "; ".join(p.goals[:2])
        lines.append(
            f"- {p.name}: {p.display_name} (age {p.age}, {p.device}) — {goals}"
        )
    return "\n".join(lines)


async def read_report(report_dir: str | None = None) -> str:
    """Return the newest crowd-test markdown report under a directory.

    Defaults to ~/crowd-test-reports, where run_crowd_test writes.
    """
    root = Path(report_dir) if report_dir else Path.home() / "crowd-test-reports"
    reports = sorted(
        root.rglob("report.md"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    if not reports:
        raise RuntimeError(f"No report.md found under {root}")
    return reports[0].read_text(encoding="utf-8")


for _tool in (run_crowd_test, list_personas, preview_mob, read_report):
    mcp.tool()(_tool)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
