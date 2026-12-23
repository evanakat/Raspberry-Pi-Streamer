import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import remote  # noqa: E402


class ActionForTest(unittest.TestCase):
    def test_ok_becomes_enter(self):
        self.assertEqual(remote.action_for("KEY_OK", 1), ["KEY_ENTER"])
        self.assertEqual(remote.action_for("KEY_SELECT", 1), ["KEY_ENTER"])

    def test_back_and_exit_go_back_in_browser(self):
        for key in ("KEY_BACK", "KEY_EXIT"):
            self.assertEqual(remote.action_for(key, 1), ["KEY_LEFTALT", "KEY_LEFT"])

    def test_home_returns_to_menu(self):
        self.assertEqual(remote.action_for("KEY_HOME", 1), remote.GO_HOME)
        self.assertEqual(remote.action_for("KEY_ROOT_MENU", 1), remote.GO_HOME)

    def test_release_is_ignored(self):
        self.assertIsNone(remote.action_for("KEY_OK", 0))

    def test_only_arrows_repeat_when_held(self):
        self.assertEqual(remote.action_for("KEY_DOWN", 2), ["KEY_DOWN"])
        self.assertIsNone(remote.action_for("KEY_OK", 2))
        self.assertIsNone(remote.action_for("KEY_HOME", 2))

    def test_unknown_key_is_ignored(self):
        self.assertIsNone(remote.action_for("KEY_RED", 1))

    def test_numbers_pass_through(self):
        self.assertEqual(remote.action_for("KEY_NUMERIC_7", 1), ["KEY_7"])


class VolumeKeysTest(unittest.TestCase):
    def test_volume_keys(self):
        self.assertEqual(remote.volume_action("KEY_VOLUMEUP", 1), "up")
        self.assertEqual(remote.volume_action("KEY_VOLUMEDOWN", 2), "down")
        self.assertEqual(remote.volume_action("KEY_MUTE", 1), "mute")
        self.assertIsNone(remote.volume_action("KEY_MUTE", 2))
        self.assertIsNone(remote.volume_action("KEY_VOLUMEUP", 0))
        self.assertIsNone(remote.volume_action("KEY_A", 1))

    def test_a_failed_change_does_not_stop_listening(self):
        ecodes = mock.Mock(EV_KEY=1, KEY={113: ["KEY_MIN_INTERESTING", "KEY_MUTE"], 115: "KEY_VOLUMEUP"})
        change = mock.Mock(side_effect=[RuntimeError("no sound yet"), None])
        keys = remote.VolumeKeys(mock.Mock(ecodes=ecodes), change, log=lambda m: None)
        keys.handle(mock.Mock(read=lambda: [mock.Mock(type=1, code=113, value=1), mock.Mock(type=1, code=115, value=1)]))
        self.assertEqual(change.call_args_list, [mock.call("mute"), mock.call("up")])


class FakeOut:
    def __init__(self):
        self.actions = []

    def do(self, action):
        if action:
            self.actions.append(action)


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class CecKeysTest(unittest.TestCase):
    """A TV press can arrive from the kernel device and the direct listener."""

    def setUp(self):
        self.out = FakeOut()
        self.clock = FakeClock()
        # Run the fallback timer straight away instead of after a delay.
        patcher = mock.patch.object(remote.threading, "Timer",
                                    lambda _delay, fn, args: mock.Mock(start=lambda: fn(*args)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def keys(self, mode="auto"):
        return remote.CecKeys(self.out, mode, clock=self.clock)

    def test_kernel_press_is_used(self):
        k = self.keys()
        k.press("KEY_OK", 1, "kernel")
        self.assertEqual(self.out.actions, [["KEY_ENTER"]])

    def test_direct_press_used_when_kernel_silent(self):
        k = self.keys()
        k.press("KEY_OK", 1, "direct")
        self.assertEqual(self.out.actions, [["KEY_ENTER"]])

    def test_no_double_press_when_both_deliver(self):
        k = self.keys()
        k.press("KEY_DOWN", 1, "kernel")
        k.press("KEY_DOWN", 1, "direct")
        self.assertEqual(self.out.actions, [["KEY_DOWN"]])

    def test_direct_used_again_once_kernel_goes_quiet(self):
        k = self.keys()
        k.press("KEY_DOWN", 1, "kernel")
        self.clock.now += 10
        k.press("KEY_UP", 1, "direct")
        self.assertEqual(self.out.actions, [["KEY_DOWN"], ["KEY_UP"]])

    def test_forced_modes(self):
        k = self.keys("kernel")
        k.press("KEY_OK", 1, "direct")
        self.assertEqual(self.out.actions, [])
        k = self.keys("direct")
        k.press("KEY_OK", 1, "kernel")
        k.press("KEY_UP", 1, "direct")
        self.assertEqual(self.out.actions, [["KEY_UP"]])


if __name__ == "__main__":
    unittest.main()
