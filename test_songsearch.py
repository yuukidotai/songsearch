import contextlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch


cli = runpy.run_path(str(Path(__file__).with_name("songsearch")))
google = cli["GOOGLE"]
listen = ("a1", google + "/.SoundSearchActivity", "10")
result = ("b2", google + "/.InternalGoogleAppActivityEntrypoint", "10")
card = {"query": "Wonder Girls Tell Me", "lines": ["Tell Me", "Song by Wonder Girls ‧ 2007"]}


class SearchTests(unittest.TestCase):
    def test_notification_escapes_markup_not_quotes(self):
        main = cli["main"]
        with (
            tempfile.TemporaryDirectory() as root,
            patch.dict(main.__globals__, ROOT=Path(root), phone=lambda _: contextlib.nullcontext(),
                       search=lambda _: """C'd — "BGM" <live> & more""", status=lambda *_: None),
            patch("sys.argv", ["songsearch"]),
            patch("subprocess.run") as send,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main()
        self.assertEqual(send.call_args.args[0][-1], """C'd — "BGM" &lt;live&gt; &amp; more""")

    def test_unlock_cleanup(self):
        phone = cli["phone"]
        shell = Mock(side_effect=["SM-M315F", "showing=true\ninteractiveState=INTERACTIVE_STATE_SLEEP",
                                  "streamVolume:4", "", ""])
        unlock = Mock()
        with patch.dict(phone.__wrapped__.__globals__, shell=shell, adb=Mock(return_value="device"),
                        unlock_once=unlock, SERIAL="RZ8N70RKM0T"):
            with self.assertRaises(KeyboardInterrupt), phone(True):
                raise KeyboardInterrupt
        unlock.assert_called_once_with()
        shell.assert_called_with("input", "keyevent", "KEYCODE_SLEEP", timeout=3)

    def test_leave_unlocked_phone_alone(self):
        phone = cli["phone"]
        shell = Mock(side_effect=["SM-M315F", "showing=false", "streamVolume:4"])
        unlock = Mock()
        with patch.dict(phone.__wrapped__.__globals__, shell=shell, adb=Mock(return_value="device"),
                        unlock_once=unlock, SERIAL="RZ8N70RKM0T"), phone(True):
            pass
        unlock.assert_not_called()
        self.assertEqual(shell.call_count, 3)

    def replay(self, frames, old=()):
        packets = io.BytesIO(b"".join(json.dumps(ui).encode() + b"\n" for _, ui in frames))
        activities = [a if isinstance(a, Exception) else (a, set(), {"b2"})
                      for a, _ in frames]
        recognize = cli["recognize"]
        with patch.dict(recognize.__globals__, activities=Mock(side_effect=activities),
                        status=lambda *_: None):
            return recognize(packets, Mock(), set(old))

    def test_back_stack(self):
        for old in [result, ("b2", result[1], "9")]:
            with self.assertRaisesRegex(RuntimeError, "no fresh"):
                self.replay([(listen, {})] + [(old, card)] * 3, old=["b2"])

    def test_same_query_on_new_activity(self):
        frames = [(listen, {}), (result, card), (result, card)]
        for _ in range(2):
            self.assertEqual(self.replay(frames, old=["previous"]), "Wonder Girls — Tell Me")

    def test_transitions_and_skeleton(self):
        frames = [(listen, {}), (None, {}), (("c3", "com.android.systemui/.Dialog", "1"), {}),
                  (subprocess.TimeoutExpired("adb", 1), {}), (("d4", "launcher", "2"), {}),
                  (result, {}), (result, {}), (result, card)]
        self.assertEqual(self.replay(frames), "Wonder Girls — Tell Me")

    def test_no_match_ignores_history(self):
        with self.assertRaisesRegex(RuntimeError, "^no match$"):
            self.replay([(listen, {"lines": ["No matched song", "Recent Song Searches", "Nyan Cat"]})])

    def test_candidates_not_confirmed(self):
        lines = ["Results", "朋友的酒", "Li Xiaojie", "13% match",
                 "Drinking Buddies, Richie Jen, 8% match", "Try again"]
        with self.assertRaisesRegex(RuntimeError, "13%  Li Xiaojie — 朋友的酒") as cm:
            self.replay([(listen, {"lines": lines})])
        self.assertIn("8%  Richie Jen — Drinking Buddies", str(cm.exception))

    def test_video_card_not_view_count(self):
        lines = ["76L views · 2 months ago", "YouTube · Niyam", "Tum Se Tum Tak - Niyam",
                 "YouTube", "Niyam"]
        self.assertEqual(cli["video_title"](lines, "Niyam Tum Se Tum Tak"), "Niyam — Tum Se Tum Tak")

    def test_samsung_activity_records(self):
        text = f"""ResumedActivity: ActivityRecord{{b2 u0 {result[1]} t10}}
          * Hist #0: ActivityRecord{{b2 u0 {result[1]} t10}}
            Intent {{ act={google}.GOOGLE_SEARCH dat=ga:/data?ga_query_options=abc cmp=x }}
          * Hist #1: ActivityRecord{{a1 u0 {listen[1]} t10}}"""
        self.assertEqual(cli["parse_activities"](text), (result, {"a1", "b2"}, {"b2"}))
