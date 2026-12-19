"""Run with Python 3 and the same FFmpeg as PortalMedia; no model required."""
from io import BytesIO
from pathlib import Path
from struct import pack
import sys
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'packages/portal/media'))
from audio import _decode


def stereo(frames):
    stream = BytesIO()
    with wave.open(stream, 'wb') as output:
        output.setparams((2, 2, 16000, 0, 'NONE', ''))
        output.writeframes(frames)
    return stream.getvalue()


class PortalAudioTest(unittest.TestCase):
    def test_only_complete_stereo_cancellation_uses_left(self):
        inverse = pack('<hhhh', 1200, -1200, -800, 800) * 4000
        self.assertEqual(_decode(stereo(inverse)), pack('<hh', 1200, -800) * 4000)
        right = pack('<hh', 0, 1600) * 8000
        self.assertEqual(_decode(stereo(inverse + right)), bytes(16000) + pack('<h', 800) * 8000)


if __name__ == '__main__':
    unittest.main()
