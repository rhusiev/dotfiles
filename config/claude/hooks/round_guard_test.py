"""Test admission effects without executing the commands under inspection."""

from __future__ import annotations

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import round_clock as clock
import round_guard as guard

SHA = "a" * 40
LIMITS = {
    "fix": 900, "feature": 1500, "qualification": 1200, "focused": 60, "review": 300,
}
WIDE = "cargo +stable nextest run --workspace"
BUILD = "podman build -t local ."


class RoundTest(unittest.TestCase):
    """Use an isolated project, a deterministic clock and no real tool installs."""

    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(home.cleanup)
        self.home = Path(home.name).resolve()
        self.root = self.home / "work"
        self.root.mkdir()
        (self.root / ".git").mkdir()
        self.policy = self.root / ".agent-rounds.json"
        self.policy.write_text(json.dumps(LIMITS))
        self.store = self.home / ".local/state/ai-rounds"
        self.directory = self.store / clock.digest(str(self.root))
        self.now = (1000, 200, "boot")
        for stub in (
            patch.object(clock, "STORE", self.store),
            patch.object(clock, "_reading", lambda: self.now),
            patch.object(clock, "_clean_head", return_value=SHA),
        ):
            stub.start()
            self.addCleanup(stub.stop)

    def check(
        self, command: str, owner: str = "worker", cwd: Path | None = None,
    ) -> str:
        event = {
            "tool_input": {"command": command}, "cwd": str(cwd or self.root),
            "agent_id": owner, "session_id": "main",
        }
        return guard.refusal(event, command) or ""

    def freeze(self, *commands: str, inputs: str = "", after: str = "") -> None:
        clock.start(
            self.root, "qualification", "q", owner="worker", candidate=SHA,
            commands=commands, inputs=inputs, previous=after,
        )

    def test_iteration_refuses_broad_launches_with_action_and_clock(self) -> None:
        clock.start(self.root, "fix", "f42")
        self.now = (1034, 234, "boot")
        for cmd in (
            WIDE, "cargo test", "cargo test --workspace --all-features",
            "cargo test --profile ci --features debug -- --nocapture",
            "cargo nextest run --profile ci", "cargo nextest run -E 'all()'",
            "cargo nextest run --final-status-level fail --profile ci",
            "cargo nextest r", "cargo nextest run -E 'not test(slow)'",
            "cargo nextest run -p '*'",
            "cargo nextest run -p app -E 'test(ok) | all()'",
            "cargo test --manifest-path crates/app/Cargo.toml",
            "cargo test -p engine", "cargo test --package app --all-targets",
            "cargo nextest run --package=app", "cargo nextest run -E 'package(app)'",
            "cargo nextest run -E 'package(app) | test(foo)'",
            "cargo nextest run -E 'test(foo) + package(app)'",
            "cargo nextest run -E 'test(=a) + binary(app)'",
            "cargo nextest run -E 'test(/./)'", "cargo nextest run -E 'test(//)'",
            "cargo nextest run -E 'test(/.+/)'", "cargo nextest run -E 'test(/.*/)'",
            "cargo nextest run -E 'test(foo) + test(/./)'",
            "cargo nextest run -E 'test(/.+|restart/)'",
            "cargo nextest run -E 'package(app) - test(=slow)'",
            "cargo nextest run -E 'binary(app) - test(=slow)'",
            "cargo nextest run -E 'package(my-app)-test(=slow)'",
            "cargo nextest run -E '(binary(app))-(test(slow) | test(fast))'",
            "cargo nextest run -E 'test(one) + (package(app) - test(=slow))'",
            "cargo nextest run -E 'package(app) & ~test(=slow)'",
            "cargo test -p app -- --no-run", "cargo test --workspace --no-run",
            "nice -n 10 cargo test", "python3 -W ignore -m pytest",
            "eval 'cargo test'", 'eval "pytest"', "eval 'eval \"pytest\"'",
            "echo `pytest`", "echo \"`cargo test`\"",
            "bash -s <<< 'cargo test'", "sh <<< 'pytest'",
            "{ cargo test; }", "cargo t", "xargs -n1 cargo test",
            "caffeinate cargo test", "stdbuf -o0 pytest", "arch -arm64 cargo test",
            "docker compose up --build", "just test", "make tests",
            "python3 -E -m pytest", "python3 -OO -s -S -X dev -m pytest",
            "python3 -m unittest discover -p '*_test.py'",
            "python3 -m unittest discover -s . -p '*_test.py'",
            "env -u FOO cargo test", "env -i PATH=/usr/bin pytest",
            "sudo -u root pytest", "command -p pytest",
            "python3 -m pytest -q --ignore=legacy", "pytest -k 'not slow'",
            "npm test -- --runInBand", "npm run test", "node --test",
            "npm run test:all", "uvx pytest", "python3 -m unittest discover",
            "npm test -- --config jest.config.js", "npx vitest run",
            "go test ./...", "make test", "pytest -k test", "go test ./... -run Test",
            "AGENT_QUALIFICATION=f42 cargo test",
            "agent-lock run build -- agent-lock run target -- " + WIDE,
            "bash -lc 'cargo test --all'", "env CI=1 timeout 10m cargo test",
            "echo ok && pytest | tee results", "cargo test 2>&1",
            "uv run pytest", "podman run --rm dev cargo test",
            "npx playwright test", "playwright test a.spec.ts",
            "npx playwright test a.spec.ts --project=chromium --project=webkit",
            "docker build .", "docker compose build",
            "docker buildx build -f Dockerfile .", BUILD,
            "npx playwright install --with-deps", "docker run dev npm ci",
            "podman run dev sh -c 'pip install pytest'",
            "podman run dev apt-get -y install x",
        ):
            with self.subTest(cmd=cmd):
                message = self.check(cmd)
                self.assertIn("elapsed 34s", message)
                self.assertIn("baseline 900s", message)
                self.assertIn("Instead:", message)

    def test_narrow_or_unrelated_work_needs_no_clock(self) -> None:
        for cmd in (
            "cargo check --workspace", "cargo nextest list", "pytest --collect-only",
            "cargo test --help", "docker build --help", "python -m unittest test_mod",
            "cargo test -p engine route::restart", "cargo test --test smoke",
            "cargo test -p app --no-run", "cargo nextest run --no-run",
            "cargo nextest run -p engine --no-run",
            "cargo test one::case -- --exact", "cargo test --package=app restart",
            "cargo test -- --exact route::restart", "cargo add serde", "cargo update",
            "cargo nextest run -E 'test(=route::restart)'",
            "cargo nextest run -p app -E 'test(/(^|::)restart$/)'",
            "cargo nextest run -E 'test(=a) + test(=b)'",
            "cargo nextest run -E 'test(=foo) - test(=bar)'",
            "cargo nextest run -E 'package(my-app) & test(=my-case)'",
            "cargo nextest run -E 'test(~restart)'",
            "go test ./pkg -run '^TestCase$'", "go test ./pkg -run '^TestFoo$'",
            "go test -run '^TestCase$'", "go test ./pkg -run '^TestFoo|TestBar$'",
            "go test ./pkg -run '^TestFoo/subtest$'",
            "go test ./pkg -run '^TestX$/^sub$'",
            "go test ./pkg/... -run '^TestX$/^sub$' -v",
            "go test -list . ./pkg", "pytest --version", "pytest -V",
            "eval 'pytest case.py'", "bash -s <<< 'pytest case.py'",
            "echo '`pytest`'", "echo ready # `pytest`",
            "pytest path/test_foo.py::test_r", "pytest -q -k restart",
            "python -m pytest tests/test_route.py", "npm test -- foo.test.js",
            "npm run test -- case.spec.ts", "jest -t restart", "go test ./p -run X",
            "npm test -- route-restart",
            "npx playwright test case.spec.ts --project=chromium",
            "npm install lodash", "pip install -e .", "pnpm install", "yarn add x",
            "python3 -m pip install pytest", "cargo +nightly install cargo-nextest",
            "python3 -m unittest discover -s config/claude/hooks -p '*_test.py'",
            "command -v pytest", "env -u FOO pytest some_case.py",
            "rg 'cargo test' src", "printf '%s' 'npm test && docker build .'",
            "cat <<'DOC'\npytest\npodman build .\nDOC\n",
            "git status", "agent-lock release target", "python3 round_clock.py status",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.check(cmd), "")
        self.assertFalse(self.directory.exists())
        self.assertIn("No clock", self.check("pytest"))

    def test_redirect_operands_are_data_not_commands(self) -> None:
        for cmd in (
            "grep foo <<< 'pytest'", "cat < pytest", "echo hi > pytest",
            "echo hi >> pytest", "echo ok > /tmp/pytest", "cat < /path/to/pytest",
            "echo hi >| pytest", "cat <> pytest", "cat <pytest >pytest",
            "cat < input pytest", "echo hi 2>pytest", "echo hi &>pytest",
            "echo hi\n> pytest", "echo hi;>pytest", "echo hi 2>&1 >pytest",
            "grep foo <<< 'cargo test'", "cat < 'test files/pytest' | wc -l",
            "pytest -k route > pytest", "cargo test > log route::case -- --exact",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.check(cmd), "")
        for cmd in (
            "> log pytest", "< input cargo test", "cargo >log test",
            "true;>log pytest", "echo hi\n<input cargo test",
            "cat < pytest && pytest", "grep foo <<< 'pytest' | pytest",
            "cat <pytest >pytest; cargo test", "pytest 2>&1",
        ):
            with self.subTest(cmd=cmd):
                self.assertIn("ROUND", self.check(cmd))

    def test_go_hint_is_runnable_but_not_a_generic_filter(self) -> None:
        hint = self.check("go test ./...").split("Instead: ")[1]
        self.assertEqual(self.check(hint), "")
        for pattern in (
            "Test", "^Test", "Test$", "^Test$", "$VAR", "${VAR}", "`value`",
            "*", "?", ".", ".*", ".+", "TestFoo|", "TestFoo|Test",
        ):
            with self.subTest(pattern=pattern):
                self.assertIn("ROUND", self.check(f"go test ./pkg -run '{pattern}'"))

    def test_pair_selector_needs_both_parts_and_explicit_format(self) -> None:
        rule = {
            "prefix": ["custom"], "stage": "tests", "focus": "select a case",
            "selector": "CASE", "selector_format": "pair",
        }
        self.policy.write_text(json.dumps(dict(LIMITS, commands=[rule])))
        for value in ("engine", "engine=", "=case", "engine=one=two", "engine=*"):
            self.assertIn("ROUND", self.check(f"CASE={value} custom"))
        self.assertEqual(self.check("CASE=engine=one.case custom"), "")
        rule["selector_format"] = "unknown"
        self.policy.write_text(json.dumps(dict(LIMITS, commands=[rule])))
        with self.assertRaises(ValueError):
            clock.start(self.root, "fix", "invalid")

    def test_additive_project_commands_and_wrappers_are_not_global(self) -> None:
        cmd = "batch-tool python3 local.py check --quick suite"
        self.assertEqual(self.check(cmd), "")
        self.policy.write_text(json.dumps(dict(
            LIMITS, wrappers=["batch-tool"], commands=[{
                "prefix": ["local.py", "check"], "any": ["suite"],
                "selector": "EXACT_CASE", "stage": "tests", "focus": "select CASE",
            }],
        )))
        self.assertIn("select CASE", self.check(cmd))
        clock.start(self.root, "fix", "fx")
        self.policy.unlink()
        self.assertIn("select CASE", self.check(cmd))
        self.assertEqual(self.check("EXACT_CASE=one " + cmd), "")
        self.assertIn("select CASE", self.check("EXACT_CASE=one,two " + cmd))
        self.assertIsNone(guard.refusal({"tool_input": None}, "git status"))

    def test_dispatch_does_not_let_nested_workers_self_qualify(self) -> None:
        cmd = "python3 -B round_clock.py start qualification q --allow 'cargo test'"
        self.assertIn("coordinator", self.check(cmd))
        self.assertIn("coordinator", self.check("python3 -m round_clock start fix f"))
        flagged = "python3 -W ignore round_clock.py start fix f"
        self.assertIn("coordinator", self.check(flagged))
        self.assertEqual(self.check(cmd, owner=""), "")
        self.assertIn("coordinator", self.check(cmd + " && cargo test", owner=""))

    def test_project_clock_survives_reassignment_reboot_and_repair(self) -> None:
        clock.start(self.root, "feature", "f")
        subdir = self.root / "src"
        subdir.mkdir()
        self.now = (1010, 212, "boot")
        self.assertIn("elapsed 12s", self.check(WIDE, "next", subdir))
        self.now = (1020, 2, "new-boot")
        self.assertIn("elapsed 22s", self.check("cd work && pytest", cwd=self.home))
        state = self.directory / "f/clock.json"
        state.write_text("{")
        self.assertIn("repair ID", self.check(WIDE))
        self.assertEqual(self.check("pytest case.py"), "")
        with self.assertRaises(ValueError):
            clock.start(self.root, "feature", "f", previous="f")
        self.assertIn("elapsed 22s", clock.inspect_round(self.root, repair="f"))
        self.now = (800, 4, "new-boot")
        self.assertIn("rollback", self.check(WIDE))
        self.assertIn("No clock", self.check(WIDE, cwd=self.home))

    def test_missing_baseline_is_unknown_not_a_gate(self) -> None:
        self.policy.unlink()
        self.freeze(WIDE)
        self.assertIn("baseline unknown", clock.inspect_round(self.root))
        self.assertEqual(self.check(WIDE), "")
        self.assertIn("already admitted", self.check(WIDE))

    def test_expectations_are_validated_and_pinned_at_dispatch(self) -> None:
        self.policy.write_text('{"fix":1,' + json.dumps(LIMITS)[1:])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            clock.start(self.root, "fix", "new")
        for invalid in (0, False, -1, 1.2, "5"):
            self.policy.write_text(json.dumps(dict(LIMITS, fix=invalid)))
            with self.assertRaises(ValueError):
                clock.start(self.root, "fix", "new")
        plan = self.home / "plan.md"
        plan.write_text("round-expectations: " + json.dumps(dict(LIMITS, fix=424)))
        clock.start(self.root, "fix", "new", policy=plan)
        plan.write_text("round-limits: " + json.dumps(LIMITS))
        self.assertIn("baseline 424s", self.check(WIDE))

    def test_frozen_owner_command_and_consumption_outlive_expectation(self) -> None:
        clock.start(self.root, "fix", "f")
        self.freeze(WIDE, "pytest", "npm test", after="f")
        self.assertIn("owner", self.check(WIDE, "other"))
        self.assertIn("exact command", self.check("cargo test"))
        self.assertIn("Split", self.check("pytest && npm test"))
        with patch.object(clock, "_clean_head", return_value="b" * 40):
            self.assertIn("HEAD changed", self.check(WIDE))
        with clock.locked(self.root):
            self.assertIn("busy", self.check(WIDE))
        self.assertEqual(self.check(WIDE), "")
        self.assertEqual(self.check("pytest"), "")
        self.assertIn("already admitted", self.check("pytest"))
        (self.directory / "q/clock.json").unlink()
        clock.inspect_round(self.root, repair="q")
        self.assertIn("already admitted", self.check(WIDE))
        self.now = (2200, 1400, "boot")
        self.assertEqual(self.check("npm test"), "")
        self.assertIn("already admitted", self.check("npm test"))
        with self.assertRaisesRegex(ValueError, "already frozen"):
            clock.start(
                self.root, "qualification", "q2", candidate=SHA, owner="worker",
                commands=(WIDE,), previous="q",
            )

    def test_retry_needs_an_exact_failed_receipt_and_only_works_once(self) -> None:
        self.freeze(WIDE)
        self.assertEqual(self.check(WIDE), "")
        receipt = self.home / "failure.json"
        failure = {
            "round": "q", "candidate": SHA, "stage": "tests",
            "owner": "worker", "command": clock.digest(WIDE), "outcome": "passed",
            "cause": "missing fixture", "correction": "restored fixture",
        }
        receipt.write_text(json.dumps(failure))
        with self.assertRaises(ValueError):
            clock.inspect_round(self.root, retry=receipt)
        receipt.write_text(json.dumps(dict(failure, outcome="failed")))
        clock.inspect_round(self.root, retry=receipt)
        self.assertEqual(self.check(WIDE), "")
        self.assertIn("already admitted", self.check(WIDE))
        with self.assertRaises(ValueError):
            clock.inspect_round(self.root, retry=receipt)

    def test_transfer_preserves_elapsed_and_prior_claims(self) -> None:
        browser = "npx playwright test"
        self.freeze(WIDE, browser)
        self.assertEqual(self.check(WIDE), "")
        self.now = (4600, 3800, "boot")
        clock.inspect_round(self.root, transfer="q", owner="successor")
        self.assertIn("owner", self.check(browser))
        message = self.check(WIDE, owner="successor")
        self.assertIn("3x baseline 1200s", message)
        self.assertIn("already admitted", message)
        self.assertEqual(self.check(browser, owner="successor"), "")

    def test_elapsed_time_never_refuses_a_fresh_claim_or_grants_a_repeat(self) -> None:
        self.freeze(WIDE)
        self.now = (4600, 3800, "boot")
        event = {"cwd": str(self.root), "agent_id": "worker"}
        notes = []
        self.assertIsNone(guard.refusal(event, WIDE, notices=notes))
        self.assertIn("ANOMALY qualification", notes[0])
        self.assertIn("3x baseline", notes[0])
        self.assertIn("already admitted", self.check(WIDE))
        self.assertEqual(len(list(self.directory.glob("spent-*"))), 1)

    def test_bad_timing_cannot_bypass_or_block_source_and_repeat_checks(self) -> None:
        self.freeze(WIDE, "npm test")
        (self.directory / "q/clock.json").write_text("{")
        self.assertIn("owner", self.check(WIDE, owner="other"))
        self.assertEqual(self.check(WIDE), "")
        self.assertIn("already admitted", self.check(WIDE))
        clock.inspect_round(self.root, repair="q")
        self.now = (700, 225, "boot")
        self.assertEqual(self.check("npm test"), "")
        self.assertIn("rollback", self.check("npm test"))

    def test_telemetry_failure_neither_charges_early_nor_blocks_close(self) -> None:
        self.freeze(WIDE)
        with patch.object(clock, "_advance", side_effect=RuntimeError("bad timer")):
            self.assertIn("owner", self.check(WIDE, "other"))
            self.assertEqual(self.check("pytest case.py"), "")
            self.assertEqual(self.check(WIDE), "")
            self.assertIn("already admitted", self.check(WIDE))
            closed = clock.inspect_round(self.root, close="q")
            self.assertIn("timing unavailable", closed)
        receipt = json.loads((self.directory / "q/closed.json").read_text())
        self.assertIsNone(receipt["elapsed"])

    def test_breakdown_is_reported_not_inferred_and_never_double_counts(self) -> None:
        self.policy.write_text(json.dumps({
            "expectations_s": {"fix": 100, "focused": 25, "review": 10},
        }))
        clock.start(self.root, "fix", "f")
        self.now = (1300, 500, "boot")
        self.assertIn("phase times unknown", self.check(WIDE))
        snapshot = clock.inspect_round(
            self.root, record="f", seconds=["queue=120", "rebuild=105", "focused=30"],
        )
        for text in ("3x baseline 100s", "queue 40%", "rebuild 35%",
                     "unattributed 25%", "ANOMALY fix, focused"):
            self.assertIn(text, snapshot)
        self.assertEqual(clock.snapshot(self.root), snapshot)
        for invalid in (["edits=76"], ["queue=119"], ["tests=-1"], ["builds=x"],
                        ["made_up=3"], ["tests=1", "tests=2"]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                clock.inspect_round(self.root, record="f", seconds=invalid)
        self.assertEqual(clock.snapshot(self.root), snapshot)
        clock.inspect_round(
            self.root, record="f",
            seconds=["edits=15", "builds=15", "tests=15", "review=15", "reruns=15"],
        )
        notes = []
        self.assertIsNone(guard.refusal({"cwd": str(self.root)}, "pytest x.py",
                                        notices=notes))
        self.assertIn("ANOMALY fix, focused, review", notes[0])
        self.assertIn("Iteration permits focused", self.check(WIDE))
        closed = clock.inspect_round(self.root, close="f")
        self.assertIn("review 5%", closed)
        self.assertNotIn("unattributed", closed)

    def test_legacy_frozen_state_keeps_its_claim_but_not_its_expiry(self) -> None:
        self.freeze(WIDE)
        folder = self.directory / "q"
        for path in (
            folder / "frozen.json", folder / "dispatch.json",
            self.directory / "active.json", folder / "clock.json",
            folder / "checkpoint.json",
        ):
            data = json.loads(path.read_text())
            data["limits"] = data.pop("expectations_s")
            data["deadline"] = data["start"] + data["limits"]["qualification"]
            if "frozen" in data:
                data["frozen"] = clock.digest((folder / "frozen.json").read_text())
            path.write_text(json.dumps(data))
        self.now = (4600, 3800, "boot")
        self.assertEqual(self.check(WIDE), "")
        self.assertIn("3x baseline", self.check(WIDE))
        self.assertIn("already admitted", self.check(WIDE))

    def test_advisory_only_even_when_reviewed_retry_is_late(self) -> None:
        self.freeze(WIDE)
        self.assertEqual(self.check(WIDE), "")
        receipt = self.home / "failed.json"
        receipt.write_text(json.dumps({
            "round": "q", "candidate": SHA, "stage": "tests",
            "owner": "worker", "command": clock.digest(WIDE), "outcome": "failed",
            "cause": "lost cache", "correction": "cache restored",
        }))
        self.now = (4600, 3800, "boot")
        self.assertIn("ANOMALY", clock.inspect_round(self.root, retry=receipt))
        self.assertEqual(self.check(WIDE), "")
        self.assertIn("already admitted", self.check(WIDE))

    def test_changed_frozen_marker_is_not_a_grant(self) -> None:
        self.freeze(WIDE)
        (self.directory / "q/frozen.json").write_text("{}")
        self.assertIn("differs from dispatch", self.check(WIDE))

    def test_guard_failure_holds_launch_not_reads_steering_or_recovery(self) -> None:
        entry = runpy.run_path(str(Path(__file__).with_name("pre-tool-use.py")))
        refusal = entry["pre_tool_refusal"]
        event = {"tool_name": "Bash", "tool_input": {"command": WIDE},
                 "agent_id": "nested"}
        with patch.dict(sys.modules, {"round_guard": None}):
            self.assertIn("ROUND", refusal(event))
            self.assertIsNone(refusal(dict(event, tool_name="write_agent")))
            self.assertIsNone(refusal(dict(event, tool_name="Read")))
            for cmd in ("git status", "python3 round_clock.py status"):
                self.assertIsNone(refusal(dict(event, tool_input={"command": cmd})))
        with patch.dict(refusal.__globals__, {"load_gate": lambda key: 1 / 0}):
            with patch("sys.stderr"):
                self.assertIn("ROUND", refusal(dict(
                    event, agent_id=None, cwd=str(self.root),
                )))

    def test_bad_layer_order_never_spends_the_image_claim(self) -> None:
        self.freeze(BUILD)
        recipe = self.root / "Containerfile"
        for text in (
            "FROM dev\nCOPY . .\nRUN npm ci",
            "ADD project.tar /src\nRUN python3 -m pip install pytest",
            'COPY ["src/", "/src/"]\nRUN ["npm", "install"]',
            "COPY --chown=dev src /src\nRUN cargo +stable install tool",
            "COPY . .\nRUN echo ok && \\\n npx playwright install chromium",
            "FROM dev AS bad\nCOPY source .\nFROM bad\nRUN apt-get install -y foo",
        ):
            with self.subTest(text=text):
                recipe.write_text(text)
                self.assertIn("before volatile COPY/ADD", self.check(BUILD))
        recipe.write_text(
            "FROM base AS deps\nCOPY build.gradle pom.xml pubspec.yaml ./\n"
            "COPY crates/*/Cargo.toml ./\nCOPY .npmrc .cargo/config.toml ./\n"
            "COPY root.crt CMakeLists.txt ./\nRUN apt-get install libfoo\n"
            "FROM toolchain\nCOPY --from=deps /usr/lib /usr/lib\nRUN npm ci\n"
            "FROM pinned\nCOPY package.json package-lock.json ./\nRUN npm ci\n"
            "RUN npx playwright install chromium\nCOPY . .\nRUN npm run build\n"
        )
        self.assertIn("cache", self.check(BUILD + " --no-cache"))
        self.assertEqual(self.check(BUILD), "")
        self.assertIn("already admitted", self.check(BUILD))

    def test_parallel_clocks_close_independently(self) -> None:
        clock.start(self.root, "feature", "a")
        clock.start(self.root, "fix", "b", scope="docs")
        self.assertIn("fix b:", self.check("AGENT_ROUND_SCOPE=docs pytest"))
        self.assertIn("feature a:", self.check("pytest"))
        self.assertIn("Closed", clock.inspect_round(self.root, scope="docs", close="b"))
        self.assertIn("feature a:", self.check("pytest"))
        self.assertIn("ROUND", self.check("AGENT_ROUND_SCOPE=docs pytest"))

    def test_compose_does_not_lint_a_spurious_root_dockerfile(self) -> None:
        cmd = "docker compose build backend"
        self.freeze(cmd)
        self.assertEqual(self.check(cmd), "")

    def test_same_cached_input_cannot_be_provisioned_again(self) -> None:
        cmd = "npx playwright install chromium"
        self.freeze(cmd, inputs="3" * 64)
        self.assertEqual(self.check(cmd), "")
        with patch.object(clock, "_clean_head", return_value="b" * 40):
            clock.start(
                self.root, "qualification", "q2", candidate="b" * 40, owner="worker",
                commands=(cmd,), inputs="3" * 64, previous="q",
            )
            self.assertIn("already admitted", self.check(cmd))

    def test_real_cli_state_is_shared_with_an_independent_hook_process(self) -> None:
        env = dict(
            os.environ, HOME=str(self.home), TMPDIR=str(self.home),
            XDG_CONFIG_HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
        )
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                    "GIT_OBJECT_DIRECTORY", "GIT_TEMPLATE_DIR", "GIT_CONFIG_GLOBAL"):
            env.pop(key, None)
        hooks = Path(__file__).resolve().parent

        def run(script: str, *args: str, event: dict | None = None) -> str:
            return subprocess.check_output(
                [sys.executable, "-B", str(hooks / script), *args],
                cwd=self.root, env=env, input=json.dumps(event), text=True,
            )

        self.assertIn("baseline 900s", run("round_clock.py", "start", "fix", "fx"))
        self.assertIn("elapsed", run("round_clock.py", "record", "fx", "tests=0"))
        event = {
            "tool_name": "Bash", "tool_input": {"command": WIDE},
            "agent_id": "replacement", "cwd": str(self.root),
        }
        result = json.loads(run("pre-tool-use.py", event=event))["hookSpecificOutput"]
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn("fix fx: elapsed", result["permissionDecisionReason"])
        self.assertIn("fix fx:", run("round_clock.py", "status"))

        def git(*args: str) -> str:
            return subprocess.check_output(
                ["git", *args], env=env, cwd=self.root, text=True,
            ).strip()

        git("init", "-q", "--template=")
        git("add", ".agent-rounds.json")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-qm", "Empty fixture", "--allow-empty")
        sha = git("rev-parse", "HEAD")
        run("round_clock.py", "start", "qualification", "q", "--after", "fx",
            "--candidate", sha, "--owner", "replacement", "--allow", WIDE)
        dirty = self.root / "new.txt"
        dirty.write_text("pending change")
        self.assertIn("Dirty candidate", run("pre-tool-use.py", event=event))
        dirty.unlink()
        output = json.loads(run("pre-tool-use.py", event=event))
        permitted = output["hookSpecificOutput"]
        self.assertNotIn("permissionDecision", permitted)
        self.assertIn("qualification q: elapsed", permitted["additionalContext"])
        self.assertIn("already admitted", run("pre-tool-use.py", event=event))


if __name__ == "__main__":
    unittest.main()
