import asyncio

import pytest

import crowd_test_mcp.server as server
from crowd_test_mcp.server import (
    build_summary,
    collect_personas,
    default_out_dir,
    read_report,
    resolve_llm,
    run_crowd_test,
)
from crowdtest.results import CrewResult, Finding, PersonaResult


def make_crew() -> CrewResult:
    return CrewResult(
        url="https://example.com",
        results=[
            PersonaResult(
                persona_name="mai", display_name="Mai", ok=True,
                satisfaction_score=4,
                findings=[
                    Finding(type="bug", severity="critical", title="Checkout dies",
                            verified="confirmed", where="payment page"),
                    Finding(type="bug", severity="major", title="Ghost click",
                            verified="disputed"),
                    Finding(type="ux", severity="minor", title="Tiny font"),
                ],
            ),
            PersonaResult(
                persona_name="rex", display_name="Rex", ok=False, error="crashed",
            ),
        ],
    )


def test_resolve_llm_raises_without_keys(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="No API key"):
        resolve_llm("auto", None)
    with pytest.raises(RuntimeError, match="Unknown provider"):
        resolve_llm("mistral", None)


def test_collect_personas_mix_and_empty():
    crowd = collect_personas("mai-impatient-shopper", mob=3, seed=7)
    assert len(crowd) == 4
    with pytest.raises(RuntimeError, match="No personas selected"):
        collect_personas("none", mob=0, seed=None)


def test_default_out_dir_uses_host():
    path = default_out_dir("https://shop.example.com:8080/checkout")
    assert "shop.example.com_8080" in path.name


def test_build_summary_content(tmp_path):
    crew = make_crew()
    text = build_summary(crew, tmp_path / "report.md", tmp_path / "report.html")
    assert "Survival grade" in text
    assert "1 critical, 0 major, 1 minor" in text  # disputed major not counted
    assert "Checkout dies (verified)" in text
    assert "disputed by an independent engine" in text
    assert "Rex: FAILED (crashed)" in text


def test_run_crowd_test_wires_verify_levels(monkeypatch, tmp_path):
    captured = {}

    async def fake_run_crew(personas, url, llm_factory, **kwargs):
        captured.update(kwargs, n_personas=len(personas), url=url)
        return make_crew()

    monkeypatch.setattr(server, "run_crew", fake_run_crew)
    monkeypatch.setattr(
        server, "resolve_llm",
        lambda p, m: ("anthropic", "claude-sonnet-5", lambda: None),
    )

    summary = asyncio.run(
        run_crowd_test(
            "https://example.com", personas="none", mob=2, seed=1,
            verify="tribunal", out_dir=str(tmp_path),
        )
    )
    assert captured["verify"] and captured["cross"] and captured["tribunal"]
    assert captured["provider"] == "anthropic"
    assert captured["n_personas"] == 2
    assert "Survival grade" in summary
    assert (tmp_path / "report.md").exists()

    asyncio.run(
        run_crowd_test(
            "https://example.com", personas="none", mob=1,
            verify="none", out_dir=str(tmp_path),
        )
    )
    assert not captured["verify"] and not captured["cross"] and not captured["tribunal"]

    with pytest.raises(RuntimeError, match="verify must be one of"):
        asyncio.run(run_crowd_test("https://example.com", verify="jury"))


def test_read_report_returns_newest(tmp_path):
    old = tmp_path / "run1"
    new = tmp_path / "run2"
    old.mkdir()
    new.mkdir()
    (old / "report.md").write_text("old report", encoding="utf-8")
    (new / "report.md").write_text("new report", encoding="utf-8")
    import os
    os.utime(old / "report.md", (1, 1))
    assert asyncio.run(read_report(str(tmp_path))) == "new report"
    with pytest.raises(RuntimeError, match="No report.md"):
        asyncio.run(read_report(str(tmp_path / "empty")))
