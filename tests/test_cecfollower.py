import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import cecfollower as cf  # noqa: E402

ME = 4          # Playback Device 1
TV = 0
PHYS = 0x1000   # 1.0.0.0


def handle(msg, state=None):
    state = state if state is not None else {"active": True, "last_key": None}
    return cf.handle_message(bytes(msg), ME, PHYS, state), state


class HandleMessageTest(unittest.TestCase):
    def test_remote_press_becomes_key(self):
        (replies, keys), _ = handle([0x04, cf.USER_CONTROL_PRESSED, 0x00])
        self.assertEqual(keys, [("KEY_OK", 1)])
        self.assertEqual(replies, [])

    def test_held_button_repeats_until_released(self):
        state = {"active": True, "last_key": None}
        (_, k1), _ = handle([0x04, 0x44, 0x02], state)
        (_, k2), _ = handle([0x04, 0x44, 0x02], state)
        handle([0x04, cf.USER_CONTROL_RELEASED], state)
        (_, k3), _ = handle([0x04, 0x44, 0x02], state)
        self.assertEqual([k1, k2, k3], [[("KEY_DOWN", 1)], [("KEY_DOWN", 2)], [("KEY_DOWN", 1)]])

    def test_back_and_unknown_buttons(self):
        (_, keys), _ = handle([0x04, 0x44, 0x0D])
        self.assertEqual(keys, [("KEY_BACK", 1)])
        (_, keys), _ = handle([0x04, 0x44, 0x7E])
        self.assertEqual(keys, [("CEC_UI_0x7e", 1)])

    def test_menu_request_answered_activated(self):
        (replies, _), _ = handle([0x04, cf.MENU_REQUEST, 0x02])
        self.assertEqual(replies, [bytes([0x40, cf.MENU_STATUS, 0x00])])

    def test_power_status_answered_on(self):
        (replies, _), _ = handle([0x04, cf.GIVE_DEVICE_POWER_STATUS])
        self.assertEqual(replies, [bytes([0x40, cf.REPORT_POWER_STATUS, 0x00])])

    def test_requests_for_other_devices_ignored(self):
        (replies, _), _ = handle([0x08, cf.MENU_REQUEST, 0x02])  # to Playback Device 2
        self.assertEqual(replies, [])

    def test_request_active_source(self):
        (replies, _), _ = handle([0x0F, cf.REQUEST_ACTIVE_SOURCE])
        self.assertEqual(replies, [bytes([0x4F, cf.ACTIVE_SOURCE, 0x10, 0x00])])
        (replies, _), _ = handle([0x0F, cf.REQUEST_ACTIVE_SOURCE], {"active": False})
        self.assertEqual(replies, [])

    def test_set_stream_path(self):
        state = {"active": False}
        (replies, _), _ = handle([0x0F, cf.SET_STREAM_PATH, 0x10, 0x00], state)
        self.assertEqual(replies, [bytes([0x4F, cf.ACTIVE_SOURCE, 0x10, 0x00])])
        self.assertTrue(state["active"])
        (replies, _), _ = handle([0x0F, cf.SET_STREAM_PATH, 0x20, 0x00], state)
        self.assertEqual(replies, [])
        self.assertFalse(state["active"])

    def test_other_device_active_source(self):
        state = {"active": True}
        handle([0x8F, cf.ACTIVE_SOURCE, 0x20, 0x00], state)
        self.assertFalse(state["active"])

    def test_poll_ignored(self):
        self.assertEqual(handle([0x04])[0], ([], []))


class MsgStructTest(unittest.TestCase):
    def test_size_matches_kernel_struct(self):
        self.assertEqual(len(cf.pack_msg(b"\x40\x8e\x00")), 56)
        # ioctl numbers encode the struct size in bits 16-29
        self.assertEqual((cf.CEC_RECEIVE >> 16) & 0x3FFF, 56)
        self.assertEqual((cf.CEC_TRANSMIT >> 16) & 0x3FFF, 56)
        self.assertEqual((cf.CEC_ADAP_G_LOG_ADDRS >> 16) & 0x3FFF, 92)

    def test_round_trip(self):
        buf = cf.pack_msg(b"\x04\x44\x01")
        self.assertEqual(struct.unpack_from("=I", buf, 16)[0], 3)
        self.assertEqual(cf.unpack_msg(buf), b"\x04\x44\x01")


if __name__ == "__main__":
    unittest.main()
