"""Optional end-to-end LG player check using only a normal home-screen tap."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from board_tests import has_tone
from desktop import HOME, has_home
from kernel import Kernel
from media import open_disk
from resume_trace import ResumeTrace
from storage import open_storage


def tone_stick(folder):
    from pyfatfs.PyFat import PyFat
    from pyfatfs.PyFatFS import PyFatFS
    track = folder / "TONE16.MP3"
    subprocess.run(["ffmpeg", "-nostdin", "-n", "-loglevel", "error", "-f", "lavfi",
                    "-i", "sine=frequency=997:sample_rate=44100:duration=4", "-ac", "2",
                    "-b:a", "128k", "-map_metadata", "-1", "-write_xing", "0",
                    "-id3v2_version", "0", str(track)], check=True)
    path = folder / "stick.img"
    path.touch()
    fat = PyFat()
    fat.mkfs(str(path), 32, size=64 << 20, volume_id=121)
    fat.close()
    with PyFatFS(str(path)) as volume:
        volume.writebytes("/TONE16.MP3", track.read_bytes())
    return path


def verified_playback(report, data):
    """Require the ordered LG route and the known tone after the first actual Run."""
    trace = report["lg_resume_trace"]
    after = trace["pcm_frames_after_first_run_call"]
    if (report["guest_audio"]["rates_hz"] != [44100] or len(data) != trace["pcm_frames"] * 4
            or after is None or not 0 < after <= trace["pcm_frames"]):
        return False
    sequence = ["AppMain.initial_mode_two.1", "AppMain.saved_source_clear", "AppMain.stack_append.2",
                "AppMain.virtual_resume_send", "MgrUSB.virtual_resume_dispatch",
                "MgrUSB.graph_run_call", "MgrUSB.graph_run_nonnegative"]
    if any(key not in trace["sites"] for key in sequence):
        return False
    ticks = [trace["sites"][key]["first_tick"] for key in sequence]
    return ticks == sorted(ticks) and has_tone(data[-4 * after:])


class Playback(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("MEDIANAV_LAB_TEST_IMAGE") and
                         os.environ.get("MEDIANAV_LAB_TEST_STORAGE") and shutil.which("ffmpeg"),
                         "requires 9.1.3, a private lab MMC and FFmpeg")
    def test_media_on_first_home_refresh(self):
        card = Path(os.environ["MEDIANAV_LAB_TEST_IMAGE"])
        image = Path(os.environ["MEDIANAV_LAB_TEST_STORAGE"])
        observer = ResumeTrace(*((card / "System" / name).read_bytes()
                                 for name in ("AppMain.exe", "MgrUSB.exe")))
        # Limit the cost of code hooks on a complete board boot.
        observer.sites = {pc: info for pc, info in observer.sites.items() if pc in (
            0xd1f58, 0xd1f90, 0xd3f04, 0xce370, 0x22478, 0x11504, 0x1150c, 0x11548)}
        frames = 0
        data = bytearray()

        def tap(pixels, buttons):
            nonlocal frames
            if pixels:
                frames += 1
                if frames == 1:
                    self.assertTrue(has_home(pixels))
                    buttons.append((7, 395, 179))
                if frames == 8:
                    buttons.append((13, 395, 179))
            return frames < 3200

        with tempfile.TemporaryDirectory() as work, open_storage(image) as storage, \
                open_disk(tone_stick(Path(work))) as disk:
            report = Kernel((card / "NK.bin").read_bytes()).trace(
                2_200_000_000, target="services", view=tap, storage=storage, disk=disk,
                micom="boot-poll", audio=lambda rate, pcm: data.extend(pcm), resume_trace=observer)
        self.assertEqual(report["stop"], HOME)
        self.assertNotIn("bus_fault", report)
        self.assertEqual(report["touch_samples"], 2)
        trace = report["lg_resume_trace"]
        print(trace, report["guest_audio"], flush=True)
        self.assertTrue(verified_playback(report, data))


if __name__ == "__main__":
    unittest.main()
