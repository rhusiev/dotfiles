"""Optional preset smoke tests. Invoke explicitly with installed native linters."""

import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PRESETS = Path(__file__).resolve().parent / "presets"


def run(root: Path, *args: str, expected: int = 0, contains: str = "") -> None:
    """Fail both on wrong results and on failures unrelated to the policy."""
    env = dict(os.environ, TMPDIR=str(root), CLIPPY_CONF_DIR=str(root),
               PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(args, cwd=root, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(args[0], "exit", result.returncode, contains, flush=True)
    if result.returncode != expected or contains not in result.stdout:
        raise ValueError(result.stdout)


def rust(root: Path) -> None:
    """Clippy resolves imported aliases. Neither arm executes a test."""
    shutil.copy(PRESETS / "clippy.toml", root)
    lint = ["clippy-driver", "--edition=2021", "--test", "witness.rs",
            "--emit=metadata", "-Dwarnings", "-Dclippy::disallowed_methods",
            "-Dclippy::disallowed_types", "-Dclippy::disallowed_macros"]
    run(root, "clippy-driver", "--version", contains="clippy")
    source = root / "witness.rs"
    source.write_text(
        "const TABLE: [u8; 2] = [1, 2];\n"
        "#[test]\nfn pure() {\n"
        "    let bytes = std::io::Cursor::new(TABLE);\n"
        "    assert_eq!(bytes.into_inner(), TABLE);\n"
        '    let path = std::path::Path::new("a").join("b");\n'
        '    assert!(path.ends_with("b"));\n}\n'
    )
    run(root, *lint)
    for category, body in (
        ("methods", "use std::time::Instant as Clock; let _ = Clock::now();"),
        ("methods", "std::thread::sleep(std::time::Duration::ZERO);"),
        ("types", "let _: Option<std::fs::File> = None;"),
        ("macros", 'println!("example");'),
    ):
        text = "#[test]\nfn witness() { " + body + " }\n"
        source.write_text(text)
        run(root, *lint, expected=1, contains="disallowed")
        source.write_text(f"#[allow(clippy::disallowed_{category})] "
                          "// io-test: exercise the actual host binding\n" + text)
        run(root, *lint)


def python(root: Path) -> None:
    """Exercise Ruff, the import boundary and strict pytest registration."""
    shutil.copy(PRESETS / "pyproject.toml", root)
    module = root / "example"
    module.mkdir()
    (module / "__init__.py").touch()
    (module / "adapters.py").touch()
    core = module / "core.py"
    core.write_text("import example.adapters\n")
    run(root, "lint-imports", "--no-cache", expected=1, contains="BROKEN")
    core.write_text("import socket\n")
    run(root, "lint-imports", "--no-cache", expected=1, contains="BROKEN")
    core.write_text("def transform(value): return value + 1\n")
    run(root, "lint-imports", "--no-cache", contains="KEPT")
    core.write_text(runpy.run_path(str(PRESETS.parent / "sansio_test.py"))["PURE_PYTHON"])
    run(root, "lint-imports", "--no-cache", contains="KEPT")
    run(root, "ruff", "check", "--no-cache", "--config", "pyproject.toml",
        "--select", "TID", "example/core.py")
    core.write_text("from subprocess import check_output\nfrom socket import getaddrinfo\n"
                    "from threading import Thread\nfrom secrets import token_urlsafe\n")
    run(root, "ruff", "check", "--no-cache", "--config", "pyproject.toml",
        "--select", "TID", "example/core.py", expected=1, contains="Found 4 errors")
    test = root / "test_time.py"
    text = ("from time import sleep as wait\n\nimport pytest\n\n\n"
            '@pytest.mark.io(reason="io-test: actual scheduler handoff")\n'
            "def test_timer():\n    wait(0)\n")
    test.write_text(text)
    ruff = ("ruff", "check", "--no-cache", "--config", "pyproject.toml", test.name)
    run(root, *ruff, expected=1, contains="TID251")
    test.write_text(text.replace("as wait", "as wait  # noqa: TID251  # io-test: "
                                 "actual scheduler handoff"))
    run(root, *ruff)
    run(root, "pytest", "--collect-only", "-q", contains="1 test collected")
    test.write_text(text.replace("mark.io", "mark.unknown"))
    run(root, "pytest", "--collect-only", "-q", expected=2, contains="unknown")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
        {"rust": rust, "python": python}[sys.argv[1]](Path(folder))
