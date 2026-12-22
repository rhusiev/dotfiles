"""Exercise the public CLI against private project, source and Git fixtures."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE / "sansio-check"
REASON = "io-test: verify the host clock binding"
PURE_PYTHON = """\
import http
import io
import os
import random
import secrets
import subprocess
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote, urlparse

__all__ = ["decode"]
KINDS = {"request": 1}
CASES: list = [(1, b"one")]
IDS = ["one"]
FLAGS = {1, 2}

def decode():
    io.StringIO("hello").read()
    io.StringIO("hello").getvalue()
    io.BytesIO(b"hello").read()
    io.BytesIO(b"hello").getvalue()
    os.path.basename(os.path.join("a", "b"))
    os.fspath(Path("a"))
    quote("x")
    urlparse("https://example.invalid").hostname
    Path("a").joinpath("b").with_suffix(".txt").as_posix()
    random.Random(7).random()
    subprocess.CalledProcessError(1, "command")
    http.HTTPStatus(200)
    time.struct_time((2026, 1, 1, 0, 0, 0, 0, 1, 0))
    threading.Lock()
    secrets.compare_digest(b"a", b"b")
    uuid.UUID(int=0)
    time.gmtime(0)
"""


class CheckTest(unittest.TestCase):
    def setUp(self) -> None:
        fixture = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.config = self.root / ".sansio.toml"
        self.env = dict(os.environ, HOME=str(self.root), TMPDIR=str(self.root),
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            self.env.pop(key, None)

    def tool(self, *args: str, expected: int = 0) -> dict:
        result = subprocess.run(
            [sys.executable, "-I", "-B", TOOL, "--json", *args], env=self.env,
            cwd=self.root, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def configure(self, **tools: str) -> None:
        lines = ['tests = ["tests/**/*"]', 'core = ["core/**/*"]', "[presets]"]
        for name, filename in tools.items():
            shutil.copy(HERE / "presets" / filename, self.root)
            lines.append(f'{name} = "{filename}"')
        self.config.write_text("\n".join(lines) + "\n")

    def write(self, path: str, text: str) -> None:
        file = self.root / path
        file.parent.mkdir(exist_ok=True)
        file.write_text(text)

    def git(self, *args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.email=test@example.invalid", "-c", "user.name=fixture",
             *args], check=True, cwd=self.root, env=self.env, capture_output=True,
        )

    def test_upstream_opt_out_and_excluded_shell(self) -> None:
        self.write("adapters/io.py", "open('f')")
        self.assertEqual(self.tool()["status"], "disabled")
        self.configure(python="pyproject.toml")
        self.assertIn("No supported files", self.tool(expected=2)["error"])
        self.write("core/data.py", "value = 'time.sleep(1)'")
        self.assertEqual(self.tool()["files"], 1)

    def test_python_alias_marker_and_an_unmarked_sibling(self) -> None:
        self.configure(python="pyproject.toml")
        code = "from time import sleep as pause\n\ndef test_a():\n    pause(1)\n"
        self.write("tests/test_a.py", code)
        self.assertEqual(self.tool(expected=1)["findings"][0]["api"], "time.sleep")
        marker = f'@pytest.mark.io(reason="{REASON}")\n'
        code = code.replace("def test", marker + "def test")
        self.write("tests/test_a.py", code)
        self.assertEqual(self.tool()["status"], "pass")
        self.write("tests/test_a.py", code + "def test_b():\n    pause(2)\n")
        self.assertEqual(len(self.tool(expected=1)["findings"]), 1)
        self.write("tests/test_a.py", code.replace(REASON, "io-test: TODO"))
        self.assertIn("12+", self.tool(expected=2)["error"])
        self.write("tests/test_a.py", code.replace(marker, "@pytest.mark.io\n"))
        self.assertIn("reason", self.tool(expected=2)["error"])

    def test_python_values_buffers_and_seeded_randomness_need_no_exceptions(self) -> None:
        self.configure(python="pyproject.toml")
        self.write("core/codec.py", PURE_PYTHON)
        self.write("tests/test_codec.py", PURE_PYTHON.replace("decode", "test_decode"))
        self.assertEqual(self.tool()["findings"], [])
        self.assertEqual(self.tool("--list-exceptions")["findings"], [])
        self.write("core/state.py", "cache = {}\n")
        finding, = self.tool(expected=1)["findings"]
        self.assertEqual(finding["api"], "mutable global")

    def test_path_methods_require_a_path_receiver(self) -> None:
        self.configure(python="pyproject.toml")
        self.write("core/files.py", """\
from pathlib import Path as FilePath
import io, zipfile
fake_fs.exists("a")
cache.stat("k")
breaker.open()
zipfile.ZipFile(io.BytesIO(raw)).open("a")
FilePath("a").exists()
tmp_path.open()
def inspect(entry: FilePath):
    entry.stat()
""")
        rows = self.tool(expected=1)["findings"]
        self.assertEqual([row["line"] for row in rows], [7, 8, 10])

    def test_python_host_effects_still_need_reasons(self) -> None:
        self.configure(python="pyproject.toml")
        self.write("tests/test_host.py", """\
from sqlite3 import connect as database
from glob import glob as files
from uuid import uuid4 as fresh
def test_host(tmp_path):
    database("db")
    files("*")
    fresh()
    tempfile.TemporaryDirectory()
    shutil.copy("a", "b")
    sched.scheduler()
    secrets.token_bytes(4)
    time.time()
    os.environ.get("HOME")
    tmp_path.read_text()
    tmp_path.write_text("x")
    open("x")
    print("x")
    random.Random()
    subprocess.run(["true"])
    logging.warning("warning")
    threading.Thread(target=work).start()
""")
        issues = self.tool(expected=1)["findings"]
        self.assertCountEqual([i["api"] for i in issues], [
            "sqlite3.connect", "glob.glob", "uuid.uuid4", "tempfile.TemporaryDirectory",
            "shutil.copy", "sched.scheduler", "secrets.token_bytes", "time.time",
            "os.environ", "tmp_path.read_text", "tmp_path.write_text", "open", "print",
            "random.Random", "subprocess.run", "logging.warning", "threading.Thread.start",
        ])

    def test_ruff_override_and_missing_configuration(self) -> None:
        self.configure(python="pyproject.toml")
        code = "import socket  # noqa: TID251"
        self.write("core/api.py", code)
        self.assertEqual(self.tool(expected=1)["findings"][0]["api"], "python override")
        self.write("core/api.py", f"{code}  # {REASON}")
        self.assertEqual(self.tool()["findings"], [])
        self.write("core/api.py", "# noqa: E501\n")
        self.tool()
        pyproject = self.root / "pyproject.toml"
        for word in ("TID251", "time.sleep", "--strict-markers", "forbidden",
                     "subprocess.check_output", "threading.Thread", '"socket"'):
            original = pyproject.read_text()
            replacement = '"missing"' if word.startswith('"') else "missing"
            pyproject.write_text(original.replace(word, replacement))
            self.assertIn("Ruff", self.tool(expected=2)["error"])
            pyproject.write_text(original)

    def test_rust_clippy_configuration_and_override(self) -> None:
        self.configure(rust="clippy.toml", cargo_deny="deny.toml")
        self.write("core/pure.rs", (HERE / "presets/pure.rs").read_text())
        self.assertEqual(self.tool("--list-exceptions")["findings"], [])
        for category in ("methods", "types", "macros"):
            code = f"#[allow(clippy::disallowed_{category})]"
            self.write("tests/t.rs", code)
            self.assertEqual(self.tool(expected=1)["findings"][0]["api"], "Clippy override")
            self.write("tests/t.rs", f"{code} // {REASON}\n#[test]\nfn witness() {{}}")
            listed = self.tool("--list-exceptions")["findings"]
            self.assertEqual(len(listed), 1)
            self.assertIn("clock binding", listed[0]["reason"])
        self.write("tests/t.rs", "#[expect(\n clippy::disallowed_types\n)]\n")
        self.tool(expected=1)
        self.write("tests/t.rs", "// #[allow(clippy::disallowed_types)]\n")
        self.tool()
        config = self.root / "clippy.toml"
        for word in ("std::thread::sleep", "std::net::UdpSocket", "std::println",
                     "uuid::Uuid::new_v4", "rand::thread_rng", "tempfile::tempdir"):
            original = config.read_text()
            config.write_text(original.replace(word, "missing"))
            self.assertIn("Clippy", self.tool(expected=2)["error"])
            config.write_text(original)

    def test_rust_lifetimes_do_not_swallow_suppressions_or_comments(self) -> None:
        self.configure(rust="clippy.toml")
        for directive in ("allow", "expect"):
            source = (
                "const MSG: &'static str = \"can't connect\";\n"
                f"#[{directive}(clippy::disallowed_methods)]\n"
                "fn sneak() { let _ = std::time::Instant::now(); }\n"
                'const END: &str = "done";\n'
            )
            self.write("core/lib.rs", source)
            finding, = self.tool(expected=1)["findings"]
            self.assertEqual(finding["line"], 2)
        self.write("core/lib.rs", "#[allow(clippy::disallowed_methods)] "
                   "fn f<'a>() {} // io-test: can't fake host clock\n")
        self.tool()
        self.assertIn("can't fake", self.tool("--list-exceptions")["findings"][0]["reason"])

    def test_rust_strings_chars_and_nested_comments_are_not_code(self) -> None:
        self.configure(rust="clippy.toml")
        text = r"""
const A: &str = r##"quote "# #[allow(clippy::all)] // io-test: no"##;
const B: &[u8] = br#"bytes " #[expect(clippy::all)]"#;
const C: &str = "quote \" #[allow(clippy::all)]";
const D: char = '\'';
const E: char = '\u{1F600}';
const F: u8 = b'\x22';
const G: char = '"';
/* outer /* inner */ #[allow(clippy::all)] */
// #[allow(clippy::all)]
"""
        self.write("tests/parser.rs", text)
        self.tool()
        self.assertEqual(self.tool("--list-exceptions")["findings"], [])
        self.write("tests/parser.rs", text + "#[allow(clippy::all)]\nfn witness() {}\n")
        issue, = self.tool(expected=1)["findings"]
        self.assertEqual(issue["line"], text.count("\n") + 1)

    def test_same_line_comments_preserve_directives_and_markers(self) -> None:
        self.configure(js="eslint.config.mjs", rust="clippy.toml")
        self.write("tests/a.js", "/* eslint-disable no-restricted-imports */ /* note */")
        self.assertEqual(self.tool(expected=1)["findings"][0]["api"], "js override")
        self.write("tests/a.js", f"/* note */ /* eslint-disable -- {REASON} */")
        self.write("tests/a.rs", f"#[allow(clippy::all)] /* {REASON} */ /* note */")
        self.tool()
        self.assertEqual(len(self.tool("--list-exceptions")["findings"]), 2)

    def test_compiler_report_requires_completion_and_counts_real_locations(self) -> None:
        self.configure(rust="clippy.toml")
        self.write("tests/t.rs", "fn read() { let _ = Clock::now(); }")
        row = {"reason": "compiler-message", "message": {
            "code": {"code": "clippy::disallowed_methods"},
            "message": "use of a disallowed method `std::time::Instant::now`",
            "spans": [{"file_name": "tests/t.rs", "is_primary": True, "line_start": 1}],
        }}
        report = self.root / "report.json"
        report.write_text(json.dumps(row) + "\n")
        self.tool("--clippy-report", report, expected=2)
        report.write_text(report.read_text() + '{"reason":"build-finished","success":true}\n')
        issue, = self.tool("--clippy-report", report, expected=1)["findings"]
        self.assertIn("Instant::now", issue["api"])
        self.assertEqual(issue["line"], 1)

    def test_non_python_native_template_suppressions(self) -> None:
        tools = dict(go="golangci.yml", js="eslint.config.mjs",
                     cruiser="dependency-cruiser.cjs", jvm="forbiddenapis.txt",
                     archunit="CoreBoundaryTest.java")
        self.configure(**tools)
        for ext, comment in (
            ("go", "//nolint:depguard"), ("js", "// eslint-disable-next-line"),
            ("ts", "/* eslint-disable no-restricted-imports */"),
            ("java", "@SuppressForbidden"), ("kt", '@Suppress("ForbiddenApi")'),
        ):
            path = "core/logic." + ext
            self.write(path, comment)
            self.assertEqual(self.tool(expected=1)["findings"][0]["path"], path)
            self.write(path, f"// {REASON}\n{comment}")
            self.tool()
        for name in tools.values():
            (self.root / name).write_text("")
            self.tool(expected=2)
            shutil.copy(HERE / "presets" / name, self.root)

    def test_c_fallback_ignores_literals_and_distant_comments(self) -> None:
        self.configure()
        self.write("core/x.cpp", '// sleep(1);\nconst char *s = "time()";\n')
        self.tool()
        self.write("tests/x.c", f"// {REASON}\n\nvoid t() {{ sleep(1); }}\n")
        self.assertEqual(self.tool(expected=1)["findings"][0]["api"], "sleep")
        self.write("tests/x.c", f"// {REASON}\nvoid t() {{ sleep(1); }}\n")
        self.tool()

    def test_git_base_and_legacy_allowance_can_only_shrink_without_a_record(self) -> None:
        self.configure()
        self.git("init", "-q", "--template=")
        self.write("core/io.c", "sleep(1);\n")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        self.write("core/io.c", "sleep(2);\n")
        self.tool("--new-only", "--base", "HEAD")
        self.write("core/io.c", "sleep(2);\nsleep(1);\n")
        self.assertEqual(len(self.tool("--new-only", "--base", "HEAD",
                                       expected=1)["findings"]), 1)
        self.tool("--update-baseline", expected=2)
        self.tool("--update-baseline", "--reason", "initial migration")
        self.tool("--base", "HEAD")
        self.git("add", ".")
        self.git("commit", "-qm", "record legacy debt")
        self.write("core/io.c", "sleep(1);\n")
        self.tool("--update-baseline")
        self.git("add", ".")
        self.git("commit", "-qm", "shrink")
        self.write("core/io.c", "sleep(2);\nsleep(1);\n")
        self.tool("--base", "HEAD", expected=1)
        ledger = self.root / ".sansio-baseline.json"
        rows = json.loads(ledger.read_text())
        rows[0]["count"] = 2
        ledger.write_text(json.dumps(rows))
        self.assertIn("increase", self.tool("--base", "HEAD", expected=2)["error"])
        self.git("restore", "--", ledger.name)
        self.tool("--update-baseline", "--reason", "reviewed driver import")
        self.tool("--base", "HEAD")
        self.write("core/added.c", "sleep(3);\n")
        self.tool("--new-only", "--base", "HEAD", expected=1)
        self.tool("--base", "not-a-revision", expected=2)

    def test_standalone_ratchet_does_not_bank_removed_violations(self) -> None:
        self.configure()
        self.write("core/io.c", "sleep(1);\n" * 3)
        self.tool("--update-baseline", "--reason", "legacy migration")
        self.write("core/io.c", "sleep(1);\n")
        self.tool("--update-baseline")
        path = self.root / ".sansio-baseline.json"
        row, = json.loads(path.read_text())
        self.assertEqual((row["count"], row["approved_count"]), (1, 1))
        self.write("core/io.c", "sleep(1);\n" * 3)
        self.tool(expected=1)
        for changed in (dict(row, count=3), dict(row, approved_count=3)):
            path.write_text(json.dumps([changed]))
            self.tool(expected=2)


if __name__ == "__main__":
    unittest.main()
