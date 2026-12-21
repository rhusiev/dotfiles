"""Verify topic selection and read enforcement without touching installed hooks."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import instruction_state as state
import task_topics as topics


class TopicGateTest(unittest.TestCase):
    """Exercise matched and unrelated actions against an isolated session."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.reference = self.root / "skills"
        self.topic = self.reference / "code-style" / "SKILL.md"
        self.topic.parent.mkdir(parents=True)
        self.topic.write_text("first\nsecond\n")
        for patch in (
            mock.patch.object(topics, "SKILLS", self.reference),
            mock.patch.object(state, "ROOT", self.root / "state"),
            mock.patch.object(state, "sources", return_value=[]),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.session = {"session_id": "test", "cwd": str(self.root)}
        self.edit = {**self.session, "tool_name": "Edit", "tool_input": {"file_path": "app.py"}}
        self.read = {**self.session, "tool_name": "Read", "tool_input": {"file_path": str(self.topic)}}
        checks = topics.skill_path("verification")
        checks.parent.mkdir()
        checks.write_text("test policy\n")
        for runtime in ("claude", "codex"):
            event = {**self.read, "tool_input": {"file_path": str(checks)}}
            state.before_tool(event, runtime)
            state.after_tool({**event, "tool_response": checks.read_text()}, runtime)

    def assert_blocked(self, event: dict, runtime: str = "claude") -> None:
        result = state.before_tool(event, runtime)
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn(str(self.topic), result["permissionDecisionReason"])

    def read_source(self, path: Path, session: dict) -> None:
        action = {**session, "tool_name": "Read", "tool_input": {"file_path": str(path)}}
        self.assertIsNone(state.before_tool(action, "claude"))
        state.after_tool({**action, "tool_response": path.read_text()}, "claude")

    def test_require_complete_current_topic_only_for_related_actions(self) -> None:
        for _ in range(6):
            self.assert_blocked(self.edit)
        lookup = {**self.session, "tool_name": "Bash", "tool_input": {"command": "git status"}}
        self.assertIsNone(state.before_tool(lookup, "claude"))
        first = {**self.read, "tool_input": {**self.read["tool_input"], "limit": 1}}
        self.assertIsNone(state.before_tool(first, "claude"))
        state.after_tool({**first, "tool_response": "first\n"}, "claude")
        self.assert_blocked(self.edit)
        self.assertIsNone(state.before_tool(self.read, "claude"))
        state.after_tool({**self.read, "tool_response": self.topic.read_text()}, "claude")
        self.assertIsNone(state.before_tool(self.edit, "claude"))
        self.topic.write_text("changed\n")
        self.assert_blocked(self.edit)
        self.topic.unlink()
        self.assert_blocked(self.edit)

    def test_proactive_read_survives_only_in_its_own_context(self) -> None:
        self.assertIsNone(state.before_tool(self.read, "claude"))
        post = {**self.read, "tool_response": self.topic.read_text()}
        state.after_tool(post, "claude")
        self.assertIsNone(state.before_tool(self.edit, "claude"))
        self.assert_blocked({**self.edit, "session_id": "other"})
        self.assert_blocked(self.edit, "codex")
        # A new read started in the old context must not count in the new one.
        self.topic.write_text("new version\n")
        state.before_tool(self.read, "claude")
        state.startup_status({**self.session, "source": "compact"}, "claude")
        state.after_tool({**self.read, "tool_response": self.topic.read_text()}, "claude")
        self.assert_blocked(self.edit)

    def test_copied_topic_needs_matching_bytes_and_successful_result(self) -> None:
        copy = self.root / "copy" / "code-style" / "SKILL.md"
        copy.parent.mkdir(parents=True)
        read = {**self.session, "tool_name": "exec_command", "tool_input": {"cmd": f"cat {copy}"}}
        for text, code in (("different\n", 0), (self.topic.read_text(), 1)):
            copy.write_text(text)
            state.before_tool(read, "codex")
            state.after_tool({**read, "tool_response": {"exit_code": code, "stdout": text}}, "codex")
            self.assert_blocked(self.edit, "codex")
        state.before_tool(read, "codex")
        state.after_tool({**read, "tool_response": {"exit_code": 0, "stdout": copy.read_text()}}, "codex")
        self.assertIsNone(state.before_tool(self.edit, "codex"))

    def test_routes_additive_topics_and_keeps_unrelated_tasks_free(self) -> None:
        cases = [
            ("apply_patch", {"command": "*** Update File: README.md\n*** Move to: ui.tsx\n"},
             {"code-style", "verification", "design"}),
            ("Write", {"file_path": str(topics.GUIDES_ROOT / "subject/README.md")}, {"guides"}),
            ("Write", {"file_path": "docs/guides/README.md"}, set()),
            ("Write", {"file_path": "config/claude/reference/orchestration-dispatch.md"},
             {"agent-controls"}),
            ("Write", {"file_path": "docs/reference/orchestration-dispatch.md"}, set()),
            ("Bash", {"command": "git status && git -C 'another repo' commit -m 'fix: demo'"},
             {"git", "reviews"}),
            ("Bash", {"command": "echo 'git merge branch' && git branch --show-current"}, set()),
            ("Bash", {"command": "~/.copilot/bin/agent-lock acquire bench"}, {"locks"}),
            ("Bash", {"command": "agent-lock release bench"}, set()),
            ("functions.add_pr_review_comment", {}, {"reviews"}),
            ("create_session", {}, {"orchestration", "delegation"}),
            ("functions.bash", {"command": "agent-lock run target -- cargo test && git add ."},
             {"locks", "rust", "verification", "git"}),
            ("Agent", {"subagent_type": "complex-code-reviewer"},
             {"code-style", "verification", "reviews", "delegation"}),
            ("exec_command", {"cmd": "python3 /bin/agent_check.py run"},
             {"agent-evidence", "verification"}),
            ("Bash", {"command": "python3 /bin/coordinator_wake.py --plan plan.md --owner x record"},
             {"orchestration", "delegation", "session"}),
            ("apply_patch", "*** Update File: config/claude/hooks/test.py\n*** Move to: lib.rs\n",
             {"agent-controls", "code-style", "rust", "verification"}),
            ("Write", {"file_path": "plan.md"}, {"session"}),
            ("Write", {"file_path": "config/claude/skills/design/critique-rubric.md"},
             {"agent-controls"}),
        ]
        for name, args, expected in cases:
            with self.subTest(tool=name, args=args):
                event = {**self.session, "tool_name": name, "tool_input": args}
                self.assertEqual(topics.required_topics(event), expected)

    def test_every_toolkit_family_and_ui_file_kind_requires_design(self) -> None:
        code = {"code-style", "verification"}
        imports = {
            "A.kt": ["androidx.viewpager2.widget.ViewPager2", "androidx.cardview.widget.CardView",
                     "androidx.coordinatorlayout.widget.CoordinatorLayout",
                     "androidx.swiperefreshlayout.widget.SwipeRefreshLayout",
                     "androidx.leanback.widget.Presenter", "androidx.appcompat.app.AppCompatActivity",
                     "androidx.fragment.app.Fragment", "androidx.recyclerview.widget.RecyclerView",
                     "androidx.constraintlayout.widget.ConstraintLayout",
                     "com.google.android.material.button.MaterialButton", "androidx.tv.material3.Card"],
            "A.swift": ["WebKit", "MapKit", "PhotosUI", "AVKit", "SpriteKit", "Charts"],
        }
        for name, modules in imports.items():
            for module in modules:
                with self.subTest(module=module):
                    event = {**self.session, "tool_name": "Write", "tool_input": {
                        "file_path": str(self.root / name), "content": f"import {module}\n"}}
                    self.assertEqual(topics.required_topics(event), code | {"design"})
        files = {
            "e.dart": "export 'package:flutter/widgets.dart';\n",
            "app/res/transition/fade.xml": "", "app/res/interpolator/ease.xml": "",
            "uk.lproj/Plurals.stringsdict": "", "Cell.xib": "",
        }
        for name, content in files.items():
            with self.subTest(file=name):
                event = {**self.session, "tool_name": "Write", "tool_input": {
                    "file_path": str(self.root / name), "content": content}}
                self.assertIn("design", topics.required_topics(event))

    def test_native_ui_sources_require_design_and_their_logic_does_not(self) -> None:
        widget = self.root / "lib" / "panel.dart"
        planner = self.root / "lib" / "scan.dart"
        widget.parent.mkdir(parents=True)
        widget.write_text("import 'package:flutter/material.dart';\nclass Panel {}\n")
        planner.write_text("import 'dart:math';\nint scan() => 1;\n")
        part = widget.parent / "cell.dart"
        part.write_text("part of 'panel.dart';\nclass Cell {}\n")
        settings = self.root / "app/res/xml/prefs.xml"
        settings.parent.mkdir(parents=True)
        settings.write_text("<PreferenceScreen>\n</PreferenceScreen>\n")
        code = {"code-style", "verification"}
        cases = [
            ("Edit", {"file_path": str(widget), "new_string": "x"}, code | {"design"}),
            ("Edit", {"file_path": str(planner), "new_string": "x"}, code),
            ("Write", {"file_path": str(self.root / "new.dart"),
                       "content": "import 'package:flutter/widgets.dart';\n"}, code | {"design"}),
            ("MultiEdit", {"file_path": str(self.root / "Screen.kt"),
                           "edits": [{"new_string": "import androidx.compose.material3.Text"}]},
             code | {"design"}),
            ("Write", {"file_path": str(self.root / "View.swift"), "content": "import SwiftUI\n"},
             code | {"design"}),
            ("Write", {"file_path": str(self.root / "Model.swift"), "content": "import Foundation\n"},
             code),
            ("Write", {"file_path": str(self.root / "app/src/main/res/layout/main.xml")}, {"design"}),
            ("Write", {"file_path": str(self.root / "app/res/layout-land/main.xml")}, {"design"}),
            ("Write", {"file_path": str(self.root / "app/res/values-uk/strings.xml")}, {"design"}),
            ("Write", {"file_path": str(self.root / "app/res/xml/backup_rules.xml")}, set()),
            # Existing files decide by their head when the edit text cannot
            ("Edit", {"file_path": str(settings), "new_string": "x"}, {"design"}),
            ("Edit", {"file_path": str(part), "new_string": "x"}, code | {"design"}),
            # Wider toolkit families
            ("Write", {"file_path": str(self.root / "Prefs.kt"),
                       "content": "import androidx.preference.PreferenceFragmentCompat\n"},
             code | {"design"}),
            ("Write", {"file_path": str(self.root / "Widget.kt"),
                       "content": "import androidx.glance.text.Text\n"}, code | {"design"}),
            ("Write", {"file_path": str(self.root / "Web.java"),
                       "content": "import android.webkit.WebView;\n"}, code | {"design"}),
            ("Write", {"file_path": str(self.root / "Home.swift"), "content": "import WidgetKit\n"},
             code | {"design"}),
            ("MultiEdit", {"file_path": str(self.root / "g.dart"),
                           "edits": [{"new_str": "import 'package:flutter/material.dart';"}]},
             code | {"design"}),
            ("Write", {"file_path": str(self.root / "app/res/xml/settings.xml"),
                       "content": "<androidx.preference.PreferenceScreen>\n"}, {"design"}),
            # Copilot's create and OpenCode's edit name the text differently
            ("Write", {"file_path": str(self.root / "a.dart"),
                       "file_text": "import 'package:flutter/material.dart';\n"}, code | {"design"}),
            ("Edit", {"file_path": str(self.root / "b.dart"),
                      "newString": "import 'package:flutter/widgets.dart';\n"}, code | {"design"}),
            ("MultiEdit", {"file_path": str(self.root / "c.dart"),
                           "edits": [{"newString": "import 'package:flutter/material.dart';"}]},
             code | {"design"}),
            # Logic that imports only a toolkit's non-UI library
            ("Write", {"file_path": str(self.root / "d.dart"),
                       "content": "import 'package:flutter/foundation.dart';\n"}, code),
            ("Write", {"file_path": str(self.root / "Model.kt"),
                       "content": "import androidx.compose.runtime.mutableStateOf\n"}, code),
            # UI imports in other forms
            ("Write", {"file_path": str(self.root / "Holder.java"),
                       "content": "import android.widget.TextView;\n"}, code | {"design"}),
            ("Write", {"file_path": str(self.root / "Test.swift"),
                       "content": "#if canImport(UIKit)\n  @testable import UIKit\n#endif\n"},
             code | {"design"}),
            ("Write", {"file_path": str(self.root / "Color.swift"),
                       "content": "\ufeffimport struct SwiftUI.Color\n"}, code | {"design"}),
            # The mark of a Compose UI function, though it lives in the runtime
            ("Write", {"file_path": str(self.root / "Screen2.kt"),
                       "content": "import androidx.compose.runtime.Composable\n"}, code | {"design"}),
            ("Write", {"file_path": str(self.root / "Watch.kt"),
                       "content": "import androidx.wear.compose.material.Text\n"}, code | {"design"}),
            # A Dart part is judged by its library: widgets, or bloc events
            ("Write", {"file_path": str(widget.parent / "row.dart"),
                       "content": "part of 'panel.dart';\n"}, code | {"design"}),
            ("Write", {"file_path": str(planner.parent / "scan_event.dart"),
                       "content": "part of 'scan.dart';\n"}, code),
            ("Write", {"file_path": str(self.root / "orphan.dart"),
                       "content": "part of 'missing.dart';\n"}, code),
            # The legacy library-name form names no file to judge by
            ("Write", {"file_path": str(widget.parent / "legacy.dart"),
                       "content": "part of app.panel;\n"}, code),
            ("Write", {"file_path": str(widget.parent / "src" / "tile.dart"),
                       "content": "part of 'package:app/panel.dart';\n"}, code | {"design"}),
            # Compose entry points and wildcard runtime imports
            ("Write", {"file_path": str(self.root / "Main.kt"),
                       "content": "import androidx.activity.compose.setContent\n"}, code | {"design"}),
            ("Write", {"file_path": str(self.root / "Nav.kt"),
                       "content": "import androidx.navigation.compose.NavHost\n"}, code | {"design"}),
            ("Write", {"file_path": str(self.root / "Any.kt"),
                       "content": "import androidx.compose.runtime.*\n"}, code | {"design"}),
            # Swift 5.9 access levels and attributes with arguments
            ("Write", {"file_path": str(self.root / "Pub.swift"),
                       "content": "public import SwiftUI\n"}, code | {"design"}),
            ("Write", {"file_path": str(self.root / "Spi.swift"),
                       "content": "@_spi(Private) import UIKit\n"}, code | {"design"}),
            # A malformed edit list neither crashes nor counts
            ("MultiEdit", {"file_path": str(planner), "edits": 5}, code),
            # A toolkit named outside an import line is not UI
            ("Write", {"file_path": str(self.root / "e.dart"),
                       "content": "// unlike package:flutter/material.dart\nint e() => 1;\n"},
             code),
            ("Write", {"file_path": str(self.root / "f2.dart"),
                       "content": "import 'dart:math'; // vs package:flutter/material.dart\n"},
             code),
            ("Write", {"file_path": str(self.root / "Acme.java"),
                       "content": "import com.acme.android.view.Foo;\n"}, code),
            ("Write", {"file_path": str(self.root / "Log.kt"),
                       "content": "val tag = \"android.view.Window\"\n"}, code),
            # Copy and interface builder files are seen, not run
            ("Write", {"file_path": str(self.root / "lib/l10n/app_uk.arb")}, {"design"}),
            ("Write", {"file_path": str(self.root / "Main.storyboard")}, {"design"}),
            ("Write", {"file_path": str(self.root / "uk.lproj/Localizable.strings")}, {"design"}),
            ("Write", {"file_path": str(self.root / "Localizable.xcstrings")}, {"design"}),
            ("Write", {"file_path": str(self.root / "pom.xml")}, set()),
            # Android takes no folders below a resource folder
            ("Write", {"file_path": str(self.root / "app/res/layout/sub/main.xml")}, set()),
            # OpenCode's write, as its plugin maps it
            ("Write", {"file_path": str(self.root / "f.dart"), "filePath": str(self.root / "f.dart"),
                       "content": "import 'package:flutter/material.dart';\n"}, code | {"design"}),
        ]
        for name, args, expected in cases:
            with self.subTest(tool=name, args=args):
                event = {**self.session, "tool_name": name, "tool_input": args}
                self.assertEqual(topics.required_topics(event), expected)

    def test_a_patch_judges_each_file_by_its_own_section(self) -> None:
        patch = (
            "*** Begin Patch\n"
            "*** Add File: lib/scan.dart\n+int scan() => 1;\n"
            "*** Add File: notes.md\n+import 'package:flutter/material.dart';\n"
            "*** End Patch\n"
        )
        ui = patch.replace("+int scan() => 1;", "+import 'package:flutter/material.dart';")
        # Codex and Copilot send the patch bare or as `input`; OpenCode sends
        # `patchText`, which its plugin copies to `patch`
        shapes = (
            lambda text: text,
            lambda text: {"input": text},
            lambda text: {"patchText": text},
            lambda text: {"patchText": text, "patch": text},
            lambda text: {"command": text},
        )
        for i, shape in enumerate(shapes):
            for text, design in ((patch, False), (ui, True)):
                with self.subTest(shape=i, design=design):
                    event = {**self.session, "cwd": str(self.root),
                             "tool_name": "apply_patch", "tool_input": shape(text)}
                    found = topics.required_topics(event)
                    self.assertIn("code-style", found)
                    self.assertEqual("design" in found, design)

    def test_a_file_moved_into_a_native_name_is_judged_by_its_moved_text(self) -> None:
        patch = ("*** Begin Patch\n*** Update File: a.txt\n*** Move to: a.dart\n@@\n-x\n"
                 "+import 'package:flutter/material.dart';\n*** End Patch\n")
        event = {**self.session, "cwd": str(self.root), "tool_name": "apply_patch",
                 "tool_input": patch}
        self.assertIn("design", topics.required_topics(event))

    def test_an_edit_without_imports_is_judged_by_the_file_it_changes(self) -> None:
        lib = self.root / "lib"
        lib.mkdir()
        (lib / "panel.dart").write_text("import 'package:flutter/material.dart';\n")
        # Invalid UTF-8 before the import still reads
        (lib / "bytes.dart").write_bytes(b"// \xff\xfe\nimport 'package:flutter/widgets.dart';\n")
        # Imports sit at the top: one past the sniffed head does not count
        (lib / "long.dart").write_text(
            "//\n" * (topics.UI_SNIFF_BYTES // 3 + 1) + "import 'package:flutter/material.dart';\n")
        code = {"code-style", "verification"}
        cases = [
            # Relative to the session's directory, as every runtime may send it
            ({"file_path": "lib/panel.dart", "new_string": "x"}, code | {"design"}),
            ({"file_path": str(lib / "bytes.dart"), "new_string": "x"}, code | {"design"}),
            ({"file_path": str(lib / "long.dart"), "new_string": "x"}, code),
            ({"input": "*** Begin Patch\n*** Update File: lib/panel.dart \r\n@@\n-a\n+b\n"
                       "*** End Patch\n"}, code | {"design"}),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                event = {**self.session, "cwd": str(self.root), "tool_name": "Edit",
                         "tool_input": args}
                self.assertEqual(topics.required_topics(event), expected)

    def test_a_source_that_cannot_be_read_as_a_file_is_not_ui(self) -> None:
        fifo = self.root / "pipe.dart"
        os.mkfifo(fifo)
        linked = self.root / "linked.dart"
        linked.symlink_to(fifo)
        locked = self.root / "locked.dart"
        locked.write_text("import 'package:flutter/material.dart';\n")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        device = self.root / "device.dart"
        device.symlink_to("/dev/null")
        paths = [fifo, linked, device] + ([] if os.access(locked, os.R_OK) else [locked])
        real_open = os.open

        def guarded_open(path, *args, **kwargs):
            # The stat check must keep anything but a regular file unopened
            self.assertNotIn(Path(path).name, {"pipe.dart", "linked.dart", "device.dart"})
            return real_open(path, *args, **kwargs)

        patch = mock.patch.object(topics.os, "open", guarded_open)
        patch.start()
        self.addCleanup(patch.stop)
        for path in paths:
            with self.subTest(path=path.name):
                event = {**self.session, "tool_name": "Edit",
                         "tool_input": {"file_path": str(path), "new_string": "x"}}
                self.assertEqual(topics.required_topics(event), {"code-style", "verification"})

    def test_wake_receipts_require_current_page_without_adding_it_to_startup(self) -> None:
        wake = {**self.session, "tool_name": "Bash", "tool_input": {
            "command": "python3 /bin/coordinator_wake.py --plan plan.md --owner x probe",
        }}
        names = ("delegation", "orchestration", "session")
        for name in names:
            path = topics.skill_path(name)
            path.parent.mkdir()
            path.write_text(f"{name} core policy\n")
        reference = topics.reference_path(topics.WAKE_PAGE)
        reference.parent.mkdir()
        reference.write_text("Detailed wake procedure\nNext step\n")

        def read(path: Path, text: str | None = None, **span: int) -> None:
            pre = {**self.session, "tool_name": "Read", "tool_input": {
                "file_path": str(path), **span,
            }}
            self.assertIsNone(state.before_tool(pre, "claude"))
            state.after_tool({
                **pre, "tool_response": path.read_text() if text is None else text,
            }, "claude")

        def page_blocked() -> str:
            reason = state.before_tool(wake, "claude")["permissionDecisionReason"]
            self.assertIn(str(reference), reason)
            return reason

        for name in names:
            read(topics.skill_path(name))
        page_blocked()
        read(reference, "Detailed wake procedure\n", limit=1)
        page_blocked()
        read(reference, "Next step\n", offset=2)
        self.assertIsNone(state.before_tool(wake, "claude"))
        reference.write_text("Updated procedure\n")
        page_blocked()
        self.assertIsNone(state.before_tool({**wake, "tool_input": {
            "command": "git status",
        }}, "claude"))
        read(reference)
        self.assertIsNone(state.before_tool(wake, "claude"))

        self.assertEqual(state.startup_status({**self.session, "source": "compact"}, "claude"), "")
        reason = page_blocked()
        for name in names:
            self.assertIn(str(topics.skill_path(name)), reason)
            read(topics.skill_path(name))
        page_blocked()
        read(reference)
        self.assertIsNone(state.before_tool(wake, "claude"))
        reference.unlink()
        page_blocked()

    def test_routes_pages_only_for_observable_actions(self) -> None:
        comments = topics.COMMENTS_PAGE
        publication = topics.PUBLICATION_PAGE
        git = topics.GIT_PAGE
        runtime = topics.RUNTIME_PAGE
        delivery = topics.DELIVERY_PAGE
        shell = (
            ("git -C repo commit -m 'fix: demo'", {publication}),
            ("gh pr create --draft", {comments, publication}),
            ("glab mr update 17 --description demo", {comments, publication}),
            ("gh issue create", {publication}),
            ("glab issue note 17 --message demo", {comments}),
            ("gh pr review 17 --approve", {comments}),
            ("gh pr merge 17 --squash", set()),
            ("gh release edit v1.2.3", {git}),
            ("git -C repo branch demo", {git}),
            ("git branch --list 'demo-*'", set()),
            ("git worktree add demo", {git}),
            ("git checkout -- --orphan", set()),
            ("git config --replace-all core.example true", {git}),
            ("git config --get core.example", set()),
            ("agent-worker run reviewer @prompt.md", {runtime, delivery}),
            ("agent-worker unread", set()),
            ("agent-slots recover some-id --confirm-stopped", {runtime}),
            ("agent-lock run repo -- git commit && gh pr comment 17", {comments, publication}),
            ("echo 'gh pr review 17' && git status", set()),
        )
        native = (
            ("functions.add_pr_review_comment", {}, {comments}),
            ("edit_pr_review_comment", {}, {comments}),
            ("reply_and_resolve_review_thread", {}, {comments}),
            ("create_pull_request", {}, {comments, publication}),
            ("update_pull_request", {}, {comments, publication}),
            ("create_issue", {}, {publication}),
            ("rename_branch", {}, {git}),
            ("create_session", {"kickoff": {"prompt": "draft"}}, {
                runtime, delivery, topics.DISPATCH_PAGE,
            }),
            ("create_session", {"coordinate_with_creator": False, "kickoff": {"prompt": "draft"}}, set()),
            ("Agent", {"subagent_type": "code-review"}, {topics.JUDGMENT_PAGE}),
            ("task", {"agent_type": "code-review"}, {runtime, topics.JUDGMENT_PAGE}),
            ("Agent", {"subagent_type": "design-specialist"}, topics.DESIGN_PAGES),
            ("Edit", {"file_path": "page.tsx"}, topics.DESIGN_PAGES),
            ("Edit", {"file_path": "tool.py"}, set()),
        )
        for tool, args, expected in (
            *native,
            *(("Bash", {"command": command}, pages) for command, pages in shell),
        ):
            with self.subTest(tool=tool, args=args):
                pages = set()
                topics.required_topics({"tool_name": tool, "tool_input": args}, pages)
                self.assertEqual(pages, expected)

    def test_review_receipts_are_distinct_current_and_post_compaction(self) -> None:
        comment = {**self.session, "tool_name": "add_pr_review_comment"}
        commit = {**self.session, "tool_name": "Bash", "tool_input": {
            "command": "git commit -m 'fix: demo'",
        }}
        issue = {**self.session, "tool_name": "create_issue"}
        pr = {**self.session, "tool_name": "create_pull_request"}
        comments = topics.reference_path(topics.COMMENTS_PAGE)
        publication = topics.reference_path(topics.PUBLICATION_PAGE)
        comments.parent.mkdir()
        publication.write_text("Publication policy\n")
        core = [topics.skill_path(name) for name in ("git", "reviews")]
        for path in core:
            path.parent.mkdir()
            path.write_text(f"{path.parent.name} core policy\n")
            self.read_source(path, self.session)

        def refusal(event: dict) -> str:
            result = state.before_tool(event, "claude")
            self.assertEqual(result["permissionDecision"], "deny")
            return result["permissionDecisionReason"]

        self.assertIn(f"{comments}: missing", refusal(comment))
        for event in (commit, issue, pr):
            self.assertIn(str(publication), refusal(event))
        comments.write_text("Review comments policy\n")
        self.read_source(publication, self.session)
        self.assertIsNone(state.before_tool(commit, "claude"))
        self.assertIsNone(state.before_tool(issue, "claude"))
        for event in (comment, pr):
            self.assertIn(str(comments), refusal(event))
        self.read_source(comments, self.session)
        for event in (comment, pr):
            self.assertIsNone(state.before_tool(event, "claude"))

        comments.write_text("Updated review comments policy\n")
        self.assertIn(str(comments), refusal(comment))
        self.assertIsNone(state.before_tool(commit, "claude"))
        self.read_source(comments, self.session)
        publication.write_text("Updated publication policy\n")
        self.assertIn(str(publication), refusal(commit))
        self.assertIsNone(state.before_tool(comment, "claude"))
        self.read_source(publication, self.session)

        self.assertEqual(state.startup_status({**self.session, "source": "compact"}, "claude"), "")
        for path in core:
            self.read_source(path, self.session)
        self.assertIn(str(comments), refusal(comment))
        self.assertIn(str(publication), refusal(commit))
        self.read_source(comments, self.session)
        self.assertIsNone(state.before_tool(comment, "claude"))
        self.assertIn(str(publication), refusal(pr))
        self.read_source(publication, self.session)
        self.assertIsNone(state.before_tool(pr, "claude"))

    def test_design_stages_and_rubric_bind_like_the_design_skill(self) -> None:
        edit = {**self.session, "tool_name": "Edit", "tool_input": {"file_path": "page.tsx"}}
        design = topics.skill_path("design")
        design.parent.mkdir()
        design.write_text("design core policy\n")
        stages = topics.reference_path("stages.md")
        rubric = topics.reference_path("critique-rubric.md")
        self.assertEqual({stages.parent, rubric.parent}, {design.parent})
        stages.write_text("design stages\n")
        rubric.write_text("critique rubric\n")
        for path in (self.topic, design):
            self.read_source(path, self.session)

        def refusal() -> str:
            result = state.before_tool(edit, "claude")
            self.assertEqual(result["permissionDecision"], "deny")
            return result["permissionDecisionReason"]

        self.assertIn(str(stages), refusal())
        self.assertIn(str(rubric), refusal())
        self.read_source(stages, self.session)
        self.assertNotIn(str(stages), refusal())
        self.read_source(rubric, self.session)
        self.assertIsNone(state.before_tool(edit, "claude"))
        stages.write_text("changed design stages\n")
        self.assertIn(str(stages), refusal())

    def test_every_skill_requires_current_complete_bytes_in_each_context(self) -> None:
        calls = {
            "Edit": {"file_path": "config/claude/hooks/tool.py"},
            "Write": {"file_path": str(topics.GUIDES_ROOT / "sample/index.md")},
            "Agent": {"subagent_type": "complex-code-reviewer"},
            "create_session": {},
            "apply_patch": "*** Update File: page.tsx\n*** Move to: app.rs\n",
            "Bash": {"command": "agent-lock run bench -- git commit && python3 agent_check.py run"},
            "MultiEdit": {"file_path": "plan.md"},
        }
        session = {**self.session, "session_id": "matrix"}
        events = [{**session, "tool_name": tool, "tool_input": args} for tool, args in calls.items()]
        skills = set().union(*(topics.required_topics(event) for event in events))
        self.assertEqual(skills, topics.TOPICS)
        pages = set()
        for event in events:
            topics.required_topics(event, pages)
        for name in pages:
            path = topics.reference_path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{name} details\n")
            self.read_source(path, session)
        for name in skills:
            path = topics.skill_path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{name}\nbody\n")

        for name in sorted(skills):
            with self.subTest(skill=name):
                path = topics.skill_path(name)
                action = next(event for event in events if name in topics.required_topics(event))

                def blocked() -> None:
                    result = state.before_tool(action, "claude")
                    self.assertEqual(result["permissionDecision"], "deny")
                    self.assertIn(str(path), result["permissionDecisionReason"])

                def deliver(offset: int, text: str) -> None:
                    request = {**session, "tool_name": "Read", "tool_input": {
                        "file_path": str(path), "offset": offset, "limit": 1,
                    }}
                    state.before_tool(request, "claude")
                    state.after_tool({**request, "tool_response": text}, "claude")

                blocked()
                deliver(1, f"{name}\n")
                blocked()
                path.write_text(f"{name}\nchanged\n")
                deliver(2, "changed\n")
                blocked()
                deliver(1, f"{name}\n")
        for event in events:
            self.assertIsNone(state.before_tool(event, "claude"))
        state.startup_status({**session, "source": "compact"}, "claude")
        for event in events:
            result = state.before_tool(event, "claude")
            for name in topics.required_topics(event):
                self.assertIn(str(topics.skill_path(name)), result["permissionDecisionReason"])
