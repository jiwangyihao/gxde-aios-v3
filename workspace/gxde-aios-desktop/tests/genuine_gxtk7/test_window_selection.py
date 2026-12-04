import importlib.util
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location(
    "genuine_gxtk7_verify", Path(__file__).with_name("verify.py"))
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


def native_window(xid, title, kind="NORMAL"):
    return {"xid": xid, "pid": 123, "title": title,
            "windowTypes": ["_NET_WM_WINDOW_TYPE_" + kind]}


class ChatWindowSelection(unittest.TestCase):
    def test_other_windows_from_same_pid_cannot_satisfy_chat(self):
        windows = [native_window("0x10", "Portal"), native_window("0x20", "Todo")]
        self.assertEqual(verify.chat_windows(windows, "Chat"), [])

    def test_capture_selects_chat_xid_not_the_first_process_window(self):
        windows = [native_window("0x10", "Portal"), native_window("0x20", "Chat"),
                   native_window("0x30", "Todo")]
        self.assertEqual([window["xid"] for window in verify.chat_windows(windows, "Chat")], ["0x20"])

    def test_matching_dialog_title_is_not_the_chat_main_window(self):
        self.assertEqual(verify.chat_windows([native_window("0x20", "Chat", "DIALOG")], "Chat"), [])

    def test_duplicate_chat_identity_is_rejected_instead_of_arbitrarily_photographed(self):
        with self.assertRaisesRegex(RuntimeError, "Ambiguous mapped shipping Chat"):
            verify.chat_windows([native_window("0x20", "Chat"), native_window("0x30", "Chat")], "Chat")


if __name__ == "__main__":
    unittest.main()
