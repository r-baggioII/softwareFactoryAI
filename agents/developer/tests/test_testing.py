"""The generic test runner: any command, read through its JUnit XML report (ADR 11)."""

import subprocess
from pathlib import Path

import pytest
from sfai_developer.prompt import build_prompt
from sfai_developer.run import _setup_repo
from sfai_developer.sandbox import ExecResult
from sfai_developer.testing import (
    REPORT_MARK,
    SEP,
    ReportError,
    parse_junit,
    restore_tests,
    run_script,
    run_tests,
)
from sfai_schemas import Spec, TestConfig, TestSummary

PYTEST = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="1" failures="1" skipped="1" tests="5">
<testcase classname="tests.test_cart" name="test_total" time="0.01"/>
<testcase classname="tests.test_cart" name="test_discount" time="0.01">
  <failure message="assert 9 == 10">assert 9 == 10</failure>
</testcase>
<testcase classname="tests.test_cart" name="test_import" time="0.01">
  <error message="ImportError">boom</error>
</testcase>
<testcase classname="tests.test_cart" name="test_later" time="0.0">
  <skipped message="todo"/>
</testcase>
<testcase classname="tests.test_api" name="test_health[ok]" time="0.01"/>
</testsuite></testsuites>
"""
# Playwright's JUnit reporter: one suite per file, describe titles in the case name.
PLAYWRIGHT = """<testsuites><testsuite name="app.spec.mjs">
<testcase name="dibujar un rectángulo" classname="app.spec.mjs"/>
<testcase name="papelera \u203a restaurar" classname="app.spec.mjs"/>
</testsuite></testsuites>
"""
# Maven Surefire writes a bare <testsuite>; Go's gotestsum may repeat a test it reran.
SUREFIRE = """<testsuite name="com.shop.CartTest">
<testcase name="total" classname="com.shop.CartTest"/>
<testcase name="total" classname="com.shop.CartTest"><failure/></testcase>
<testcase name="com.shop.CartTest.empty" classname="com.shop.CartTest"/>
<testcase name="orphan"/>
</testsuite>
"""
SPEC = Spec.model_validate(
    {
        "type": "change",
        "title": "t",
        "description": "d",
        "acceptance_criteria": [{"id": "AC1", "then": "x"}],
    }
)
CONFIG = TestConfig(command="pytest -q --junitxml=out/junit.xml", report="out/junit.xml")


def test_pytest_report() -> None:
    assert parse_junit(PYTEST) == {
        f"tests.test_cart{SEP}test_total": True,
        f"tests.test_cart{SEP}test_discount": False,
        f"tests.test_cart{SEP}test_import": False,
        f"tests.test_api{SEP}test_health[ok]": True,
    }


def test_playwright_names_match_its_json_report() -> None:
    # The names `expected.json` of whiteboard-v1 was built with.
    assert parse_junit(PLAYWRIGHT) == {
        f"app.spec.mjs{SEP}dibujar un rectángulo": True,
        f"app.spec.mjs{SEP}papelera{SEP}restaurar": True,
    }


def test_bare_testsuite_repeats_and_names_that_carry_the_class() -> None:
    assert parse_junit(SUREFIRE) == {
        f"com.shop.CartTest{SEP}total": False,  # failed once: failed
        "com.shop.CartTest.empty": True,
        "orphan": True,
    }


@pytest.mark.parametrize(
    "xml",
    [
        "not xml",
        '<!DOCTYPE x [<!ENTITY a "aaaa">]><testsuite><testcase name="&a;"/></testsuite>',
    ],
)
def test_bad_reports_are_refused(xml: str) -> None:
    with pytest.raises(ReportError):
        parse_junit(xml)


class FakeSandbox:
    def __init__(self, out: str) -> None:
        self.out = out
        self.scripts: list[str] = []

    def exec(self, script: str, *, timeout: float = 0, check: bool = True) -> ExecResult:
        self.scripts.append(script)
        return ExecResult(1, self.out, "")


def test_run_tests_reads_the_report_after_the_mark() -> None:
    sandbox = FakeSandbox(f"{REPORT_MARK}\n{PYTEST}")
    summary = run_tests(sandbox, CONFIG, 60)
    assert (summary.passed, summary.failed) == (2, 2)
    assert summary.failures == [
        f"tests.test_cart{SEP}test_discount",
        f"tests.test_cart{SEP}test_import",
    ]
    script = sandbox.scripts[0]
    # The old report goes first, so a stale one is never read; the command's own output
    # goes to a log, so it cannot fake the report.
    assert script.index("rm -f -- out/junit.xml") < script.index(CONFIG.command)
    assert "> /tmp/tests.log" in script


@pytest.mark.parametrize(
    ("out", "failure"),
    [
        ("", "left no JUnit report"),
        (f"{REPORT_MARK}\n", "left no JUnit report at out/junit.xml"),
        (f"{REPORT_MARK}\n<testsuite/>", "no tests ran"),
        (f"{REPORT_MARK}\n<testsuite", "not valid XML"),
    ],
)
def test_no_usable_report_is_one_failure(out: str, failure: str) -> None:
    summary = run_tests(FakeSandbox(out), CONFIG, 60)
    assert (summary.passed, summary.failed) == (0, 1)
    assert failure in summary.failures[0]
    assert not summary.green


def test_the_script_quotes_the_report_path() -> None:
    config = TestConfig(command="make test", report="build/test-results/junit.xml")
    assert "head -c 5000000 -- build/test-results/junit.xml" in run_script(config)


def test_the_report_stays_out_of_the_commit() -> None:
    assert "printf '%s\\n' /out/junit.xml >> .git/info/exclude" in _setup_repo(
        "ai/x", "out/junit.xml"
    )


def test_prompt_names_the_command_and_no_framework() -> None:
    prompt = build_prompt(SPEC, test_command="go test ./...", blocked=[])
    assert "go test ./..." in prompt
    assert "tests/" not in prompt
    assert "Playwright" not in prompt
    assert "existing test files" not in prompt
    protected = build_prompt(SPEC, test_command="pytest", blocked=[], test_paths=["tests"])
    assert "Do not change or delete existing test files" in protected
    assert "`tests`" in protected


def test_green_needs_a_test() -> None:
    assert not TestSummary(passed=0, failed=0).green


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


class LocalShell:
    """Runs scripts in a real git checkout, as the sandbox would."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo

    def exec(self, script: str, *, timeout: float = 0, check: bool = True) -> ExecResult:
        proc = subprocess.run(
            ["bash", "-c", script], cwd=self.repo, capture_output=True, text=True, check=check
        )
        return ExecResult(proc.returncode, proc.stdout, proc.stderr)


def test_existing_tests_are_restored_and_new_ones_kept(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "src").mkdir()
    (repo / "tests" / "a.spec.mjs").write_text("expect(1).toBe(1)\n")
    (repo / "tests" / "b.spec.mjs").write_text("expect(2).toBe(2)\n")
    (repo / "playwright.config.mjs").write_text("retries: 0\n")
    (repo / "src" / "app.js").write_text("old\n")
    _git(tmp_path, "init", "--quiet", str(repo))
    _git(repo, "add", "--all")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "--quiet", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD").strip()

    (repo / "tests" / "a.spec.mjs").write_text("test.skip()\n")  # weakened
    (repo / "tests" / "b.spec.mjs").unlink()  # deleted
    (repo / "tests" / "c.spec.mjs").write_text("new test\n")  # added
    (repo / "playwright.config.mjs").write_text("retries: 5\n")
    (repo / "src" / "app.js").write_text("new\n")  # the change itself

    restored = restore_tests(LocalShell(repo), ["tests", "playwright.config.mjs"], base)
    assert restored == ["playwright.config.mjs", "tests/a.spec.mjs", "tests/b.spec.mjs"]
    assert (repo / "tests" / "a.spec.mjs").read_text() == "expect(1).toBe(1)\n"
    assert (repo / "tests" / "b.spec.mjs").exists()
    assert (repo / "tests" / "c.spec.mjs").read_text() == "new test\n"
    assert (repo / "playwright.config.mjs").read_text() == "retries: 0\n"
    assert (repo / "src" / "app.js").read_text() == "new\n"
    # Nothing left to restore the second time.
    assert restore_tests(LocalShell(repo), ["tests", "playwright.config.mjs"], base) == []


def test_no_test_paths_means_nothing_to_restore() -> None:
    sandbox = FakeSandbox("tests/a.spec.mjs\n")
    assert restore_tests(sandbox, [], "HEAD") == []
    assert sandbox.scripts == []
