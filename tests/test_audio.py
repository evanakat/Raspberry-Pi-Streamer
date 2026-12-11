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


if __name__ == "__main__":
    unittest.main()
