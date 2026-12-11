import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))
import audio  # noqa: E402

# Trimmed `pactl list sinks` output from a Pi 4 running PipeWire.
SINKS = """Sink #52
\tState: SUSPENDED
\tName: alsa_output.platform-bcm2835_audio.stereo-fallback
\tDescription: Built-in Audio Stereo
\tMute: no
\tProperties:
\t\talsa.card_name = "bcm2835 Headphones"
Sink #53
\tState: SUSPENDED
\tName: alsa_output.platform-fef00700.hdmi.hdmi-stereo
\tDescription: Built-in Audio Digital Stereo (HDMI)
\tMute: yes
\tProperties:
\t\talsa.card_name = "vc4-hdmi-0"
Sink #54
\tState: SUSPENDED
\tName: alsa_output.platform-fef05700.hdmi.hdmi-stereo
\tDescription: Built-in Audio Digital Stereo (HDMI) 2
\tMute: no
\tProperties:
\t\talsa.card_name = "vc4-hdmi-1"
"""

HDMI0 = "alsa_output.platform-fef00700.hdmi.hdmi-stereo"
HDMI1 = "alsa_output.platform-fef05700.hdmi.hdmi-stereo"


class ParseTest(unittest.TestCase):
    def test_parses_names_and_mute(self):
        sinks = audio.parse_sinks(SINKS)
        self.assertEqual([s["name"] for s in sinks][1:], [HDMI0, HDMI1])
        self.assertTrue(sinks[1]["mute"])
        self.assertFalse(sinks[0]["mute"])

    def test_ports(self):
        sinks = audio.parse_sinks(SINKS)
        self.assertEqual([audio.port_of(s) for s in sinks], [None, 0, 1])
        self.assertFalse(audio.is_hdmi(sinks[0]))


class PickTest(unittest.TestCase):
    def setUp(self):
        self.sinks = audio.parse_sinks(SINKS)

    def test_follows_connected_port(self):
        self.assertEqual(audio.pick_sink(self.sinks, [1])["name"], HDMI1)
        self.assertEqual(audio.pick_sink(self.sinks, [0])["name"], HDMI0)

    def test_defaults_to_hdmi0(self):
        self.assertEqual(audio.pick_sink(self.sinks, [])["name"], HDMI0)

    def test_never_picks_headphone_jack(self):
        self.assertIsNone(audio.pick_sink(self.sinks[:1], [0]))

    def test_any_hdmi_when_port_unknown(self):
        sinks = audio.parse_sinks("Sink #1\n\tName: hdmi-thing\n\tMute: no\n")
        self.assertEqual(audio.pick_sink(sinks, [0])["name"], "hdmi-thing")


class ConnectedPortsTest(unittest.TestCase):
    def test_reads_drm_status(self):
        with tempfile.TemporaryDirectory() as root:
            for conn, status in (("card1-HDMI-A-1", "disconnected"), ("card1-HDMI-A-2", "connected")):
                os.makedirs(os.path.join(root, conn))
                with open(os.path.join(root, conn, "status"), "w") as f:
                    f.write(status + "\n")
            self.assertEqual(audio.connected_ports(root), [1])


HEADPHONE_USB = """Sink #1
\tName: alsa_output.platform-bcm2835_audio.stereo-fallback
\tMute: no
\t\talsa.card_name = "bcm2835 Headphones"
Sink #2
\tName: alsa_output.usb-C-Media_USB_Audio-00.analog-stereo
\tMute: no
"""


class ChoiceTest(unittest.TestCase):
    def test_manual_choice(self):
        sinks = audio.parse_sinks(SINKS + HEADPHONE_USB.replace("Sink #1", "Sink #61").replace("Sink #2", "Sink #62"))
        self.assertEqual(audio.pick_sink(sinks, [0], "hdmi1")["name"], HDMI1)
        self.assertIn("bcm2835", audio.pick_sink(sinks, [0], "headphones")["name"])
        self.assertIn("usb", audio.pick_sink(sinks, [0], "usb")["name"])

    def test_missing_choice(self):
        self.assertIsNone(audio.pick_sink(audio.parse_sinks(SINKS), [0], "usb"))

    def test_read_choice(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("# comment\noutput=headphones\n")
        try:
            self.assertEqual(audio.read_choice(f.name), "headphones")
            self.assertEqual(audio.read_choice("/nonexistent"), "auto")
        finally:
            os.remove(f.name)


def make_edid(cea=None):
    base = bytearray(b"\x00\xff\xff\xff\xff\xff\xff\x00" + bytes(120))
    base[126] = 1 if cea is not None else 0
    audio._checksum(base)
    out = bytes(base)
    if cea is not None:
        out += bytes(audio._checksum(bytearray(cea)))
    return out


def cea_block(data_blocks, flags=0x00, dtds=()):
    dbc = b"".join(data_blocks)
    b = bytearray([0x02, 0x03, 4 + len(dbc), flags]) + dbc
    for d in dtds:
        b += d
    return b + bytes(128 - len(b))


DTD = bytes([0x02, 0x3A] + [0x11] * 16)
VIDEO_BLOCK = bytes([(2 << 5) | 2, 0x10, 0x04])


class EdidTest(unittest.TestCase):
    def valid(self, edid):
        for i in range(0, len(edid), 128):
            self.assertEqual(sum(edid[i:i + 128]) % 256, 0)

    def test_verdicts(self):
        self.assertIsNone(audio.edid_audio(b""))
        self.assertEqual(audio.edid_audio(make_edid()), "dvi")
        self.assertEqual(audio.edid_audio(make_edid(cea_block([VIDEO_BLOCK]))), "dvi")
        self.assertEqual(audio.edid_audio(make_edid(cea_block([audio.HDMI_BLOCK]))), "no-audio")
        self.assertEqual(audio.edid_audio(make_edid(cea_block([audio.HDMI_BLOCK], flags=0x40))), "yes")
        self.assertEqual(audio.edid_audio(make_edid(cea_block([audio.AUDIO_BLOCK, audio.HDMI_BLOCK]))), "yes")

    def test_patch_dvi_without_extension(self):
        patched = audio.patch_edid(make_edid())
        self.assertEqual(len(patched), 256)
        self.valid(patched)
        self.assertEqual(audio.edid_audio(patched), "yes")

    def test_patch_keeps_video_and_timings(self):
        edid = make_edid(cea_block([VIDEO_BLOCK], dtds=[DTD, DTD]))
        patched = audio.patch_edid(edid)
        self.valid(patched)
        self.assertEqual(audio.edid_audio(patched), "yes")
        cea = patched[128:]
        self.assertIn(VIDEO_BLOCK, cea)
        self.assertEqual(cea[cea[2]:cea[2] + 36], DTD + DTD)
        self.assertEqual(patched[:128], edid[:128])

    def test_patch_drops_timings_that_no_longer_fit(self):
        edid = make_edid(cea_block([VIDEO_BLOCK], dtds=[DTD] * 6))
        patched = audio.patch_edid(edid)
        self.valid(patched)
        self.assertEqual(audio.edid_audio(patched), "yes")

    def test_patch_leaves_good_edid_saying_yes(self):
        edid = make_edid(cea_block([audio.AUDIO_BLOCK, audio.HDMI_BLOCK], flags=0x40))
        self.assertEqual(audio.edid_audio(audio.patch_edid(edid)), "yes")


class EldTest(unittest.TestCase):
    def test_reads_eld(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "card1"))
            with open(os.path.join(root, "card1", "eld#0"), "w") as f:
                f.write("monitor_present\t\t1\neld_valid\t\t0\n")
            self.assertEqual(audio.eld_report(root), {"card1": (True, False)})


if __name__ == "__main__":
    unittest.main()
