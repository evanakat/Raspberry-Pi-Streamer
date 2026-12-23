import os
import sys
import tempfile
import unittest
from unittest import mock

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


class VolumeTest(unittest.TestCase):
    """change_volume() against a pretend pactl that remembers what it was told."""

    def setUp(self):
        self.volume, self.mute, self.calls = 50, False, []
        for name, value in (("pactl", self.pactl), ("connected_ports", lambda: [0])):
            patcher = mock.patch.object(audio, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def pactl(self, *args):
        self.calls.append(args)
        if args == ("list", "sinks"):
            text = (f"Sink #1\n\tName: {HDMI0}\n\tMute: {'yes' if self.mute else 'no'}\n"
                    f"\tVolume: front-left: 1 / {self.volume}% / 0 dB,   front-right: 1 / {self.volume}% / 0 dB\n"
                    "\tBase Volume: 65536 / 100% / 0.00 dB\n")
            return mock.Mock(returncode=0, stdout=text)
        self.assertEqual(args[1], HDMI0)
        if args[0] == "set-sink-volume":
            self.volume = int(args[2].rstrip("%"))
        elif args[0] == "set-sink-mute":
            self.mute = args[2] == "1"
        return mock.Mock(returncode=0, stdout="", stderr="")

    def test_up_and_down(self):
        self.assertEqual(audio.change_volume("up"), {"volume": 55, "muted": False})
        self.assertEqual(audio.change_volume("down"), {"volume": 50, "muted": False})
        self.assertEqual(self.volume, 50)

    def test_stays_between_0_and_100(self):
        self.volume = 98
        self.assertEqual(audio.change_volume("up")["volume"], 100)
        self.volume = 3
        self.assertEqual(audio.change_volume("down")["volume"], 0)

    def test_mute_toggles_and_up_unmutes(self):
        self.assertEqual(audio.change_volume("mute"), {"volume": 50, "muted": True})
        self.assertEqual(audio.change_volume("down"), {"volume": 45, "muted": True})
        self.assertEqual(audio.change_volume("up"), {"volume": 50, "muted": False})

    def test_no_tv_output_is_an_error(self):
        with mock.patch.object(audio, "get_sinks", lambda: []), self.assertRaises(audio.AudioError):
            audio.change_volume("up")
        with mock.patch.object(audio, "get_sinks", lambda: None), self.assertRaises(audio.AudioError):
            audio.volume_status()

    def test_home_keeps_the_volume_but_a_reboot_resets_it(self):
        with tempfile.TemporaryDirectory() as run, mock.patch.dict(os.environ, XDG_RUNTIME_DIR=run), \
                mock.patch("builtins.print"):
            audio.main(["--start"])
            self.assertEqual(self.volume, 100)
            self.volume, self.mute = 30, True
            audio.main(["--start"])  # Home restarts the kiosk
            self.assertEqual((self.volume, self.mute), (30, True))
            os.unlink(os.path.join(run, "pi-streamer-audio-started"))  # a reboot empties /run
            audio.main(["--start"])
            self.assertEqual((self.volume, self.mute), (100, False))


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
