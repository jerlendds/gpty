"""ash daemon adapter bridge: event mapping, marker stripping, state persistence.

No credentials or network required.
"""
import json
import tempfile
import unittest
from pathlib import Path

from gpty.harness.ash_adapter import AshEventSink, strip_bind_marker, tool_kind
from gpty.harness.state import EventKind, HarnessState, load_state, save_state


class ToolKindTests(unittest.TestCase):
    def test_read_style_tools_map_to_file_read(self):
        for name in ("read_file", "read", "view", "glob", "grep"):
            self.assertEqual(tool_kind(name), "file_read", name)

    def test_write_and_patch_style_tools_map_to_file_edit(self):
        for name in ("write", "apply_patch", "edit_file"):
            self.assertEqual(tool_kind(name), "file_edit", name)

    def test_shell_style_tools_map_to_shell_exec(self):
        for name in ("shell", "bash", "exec_command", "shell_command"):
            self.assertEqual(tool_kind(name), "shell_exec", name)

    def test_ask_user_tools_map_to_question(self):
        self.assertEqual(tool_kind("AskUserQuestion"), "question")
        self.assertEqual(tool_kind("request_user_input"), "question")

    def test_unrecognized_tool_falls_back_to_tool_call(self):
        self.assertEqual(tool_kind("list_files"), "tool_call")


class StripBindMarkerTests(unittest.TestCase):
    def test_strips_the_leading_marker_and_its_newline(self):
        text = "[ASH_BIND:9c1c9b3e-...; session metadata only]\nfix the bug"
        self.assertEqual(strip_bind_marker(text), "fix the bug")

    def test_only_the_leading_occurrence_is_stripped(self):
        text = (
            "[ASH_BIND:abc; session metadata only]\n"
            "please quote this: [ASH_BIND:abc; session metadata only]"
        )
        self.assertEqual(
            strip_bind_marker(text),
            "please quote this: [ASH_BIND:abc; session metadata only]",
        )

    def test_text_without_a_marker_is_unchanged(self):
        self.assertEqual(strip_bind_marker("fix the bug"), "fix the bug")


class AshEventSinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name, "events.jsonl")

    def records(self):
        return [
            json.loads(line) for line in self.path.read_text().splitlines() if line
        ]

    def test_opening_writes_a_protocol_hello_first(self):
        AshEventSink(self.path)
        hello = self.records()[0]
        self.assertEqual(hello["protocol"], 1)
        self.assertEqual(hello["type"], "hello")
        self.assertIn("message", hello["capabilities"])

    def test_open_returns_none_for_a_falsy_path_without_raising(self):
        self.assertIsNone(AshEventSink.open(None))
        self.assertIsNone(AshEventSink.open(""))

    def test_open_degrades_to_none_when_the_path_cannot_be_opened(self):
        # A directory can never be opened as a file.
        self.assertIsNone(AshEventSink.open(self.tmp.name))

    def test_user_and_model_events_become_role_tagged_messages(self):
        sink = AshEventSink(self.path)
        state = HarnessState.empty()
        sink.handle(state.append(EventKind.USER, "do the thing"))
        sink.handle(state.append(EventKind.MODEL, "done"))
        sink.close()

        _, user, model = self.records()
        self.assertEqual(user, {"kind": "message", "data": {"role": "user", "text": "do the thing"}})
        self.assertEqual(model, {"kind": "message", "data": {"role": "assistant", "text": "done"}})

    def test_instructions_prefix_is_trimmed_to_the_task(self):
        sink = AshEventSink(self.path)
        state = HarnessState.empty()
        event = state.append(
            EventKind.USER,
            "SESSION CONTRACT\n\nfix the parser",
            metadata={"prompt_offset": len("SESSION CONTRACT\n\n")},
        )
        sink.handle(event)
        sink.close()

        _, message = self.records()
        self.assertEqual(message["data"]["text"], "fix the parser")

    def test_tool_call_reports_its_ash_kind_and_carries_a_call_id(self):
        sink = AshEventSink(self.path)
        state = HarnessState.empty()
        event = state.append(
            EventKind.TOOL_CALL,
            json.dumps({"name": "read_file", "arguments": {"path": "a.py"}}),
            metadata={"tool": "read_file"},
        )
        sink.handle(event)
        sink.close()

        _, call = self.records()
        self.assertEqual(call["kind"], "file_read")
        self.assertEqual(call["data"], {
            "name": "read_file", "call_id": event.id, "input": {"path": "a.py"},
        })

    def test_tool_result_carries_the_matching_call_id_and_error_flag(self):
        sink = AshEventSink(self.path)
        state = HarnessState.empty()
        call = state.append(EventKind.TOOL_CALL, "{}", metadata={"tool": "shell"})
        ok = state.append(
            EventKind.TOOL_RESULT,
            json.dumps({"exit_code": 0, "stdout": "hi"}),
            metadata={"call_id": call.id},
        )
        failed = state.append(
            EventKind.TOOL_RESULT,
            json.dumps({"error": "PermissionError", "message": "nope"}),
            metadata={"call_id": call.id},
        )
        sink.handle(ok)
        sink.handle(failed)
        sink.close()

        _, ok_record, failed_record = self.records()
        self.assertEqual(ok_record["kind"], "tool_result")
        self.assertEqual(ok_record["data"]["call_id"], call.id)
        self.assertFalse(ok_record["data"]["is_error"])
        self.assertTrue(failed_record["data"]["is_error"])

    def test_error_events_carry_plain_text(self):
        sink = AshEventSink(self.path)
        state = HarnessState.empty()
        sink.handle(state.append(EventKind.ERROR, "model inference failed: boom"))
        sink.close()

        _, error = self.records()
        self.assertEqual(error, {"kind": "error", "data": {"text": "model inference failed: boom"}})

    def test_system_and_compaction_events_are_preserved_as_provider_extension(self):
        sink = AshEventSink(self.path)
        state = HarnessState.empty()
        sink.handle(state.append(EventKind.SYSTEM, "run cancelled by harness"))
        sink.handle(state.append(EventKind.COMPACTION, "events_removed=6"))
        sink.close()

        _, system, compaction = self.records()
        self.assertEqual(system["kind"], "provider_extension")
        self.assertEqual(system["data"]["text"], "run cancelled by harness")
        self.assertEqual(compaction["kind"], "provider_extension")

    def test_status_writes_a_bare_state_record(self):
        sink = AshEventSink(self.path)
        sink.status("idle")
        sink.close()
        _, status = self.records()
        self.assertEqual(status, {"kind": "status", "data": {"state": "idle"}})


class StatePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name, "nested", "state.json")

    def test_round_trips_events_branches_and_the_active_branch(self):
        state = HarnessState.empty()
        state.append(EventKind.USER, "one")
        state.fork("alt")
        state.append(EventKind.MODEL, "two", metadata={"step": 1})

        save_state(state, self.path)
        restored = load_state(self.path)

        self.assertIsNotNone(restored)
        self.assertEqual(restored.active_branch_id, state.active_branch_id)
        self.assertEqual(
            [(e.kind, e.content, e.metadata) for e in restored.ancestry()],
            [(e.kind, e.content, e.metadata) for e in state.ancestry()],
        )
        self.assertEqual(set(restored.branches), set(state.branches))

    def test_missing_file_returns_none_rather_than_raising(self):
        self.assertIsNone(load_state(Path(self.tmp.name, "nope.json")))

    def test_corrupt_file_returns_none_rather_than_raising(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("not json")
        self.assertIsNone(load_state(self.path))

    def test_save_is_atomic_and_leaves_no_tmp_file_behind(self):
        state = HarnessState.empty()
        save_state(state, self.path)
        leftovers = list(self.path.parent.glob(".*.tmp-*"))
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
