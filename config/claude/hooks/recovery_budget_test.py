"""Guard the default coordinator's core recovery reading budget."""

from pathlib import Path
import unittest

SHARED = Path(__file__).absolute().parents[1]
# An isolated HOME-shaped copy has both runtime trees, even under a scratch HOME.
RUNTIME_ROOT = SHARED.parent.parent if SHARED.parent.name == ".config" else Path.home()
BUDGET_BYTES = 30_000


class RecoveryBudgetTest(unittest.TestCase):
    """Measure exact file bytes, not rendered text or interpreter tokens."""

    def test_coordinator_core_stays_within_30_kb(self) -> None:
        paths = {
            RUNTIME_ROOT / ".copilot/copilot-instructions.md",
            *(SHARED / file for file in ("CLAUDE.md", "work.md", "ste.md", "conventions.md")),
            *(SHARED / "skills" / skill / "SKILL.md" for skill in (
                "orchestration", "delegation", "session", "git", "reviews",
            )),
        }
        missing = sorted(str(path) for path in paths if not path.is_file())
        self.assertFalse(missing, f"Missing recovery inputs: {missing}")
        sizes = {str(path): path.stat().st_size for path in paths}
        self.assertLessEqual(sum(sizes.values()), BUDGET_BYTES, sizes)
