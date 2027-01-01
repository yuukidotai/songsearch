import contextlib
import io
import json
import os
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
receiver = f"instrumentation:{cli['APP']} (target=in.petalbit.songsearch)"


class DeviceTests(unittest.TestCase):
    usb = "abc123 device usb:1-1 model:Phone_A transport_id:3"
    tcp = "192.0.2.5:5555 device model:Phone_B transport_id:4"

    def select(self, target, *outputs):
        select = cli["select_device"]
        self.run_adb = Mock(side_effect=outputs)
        with patch.dict(select.__globals__, run=self.run_adb, status=lambda *_: None):
            return select(target)

    def test_only_online(self):
        listing = "List of devices attached\nother offline\npending unauthorized\n" + self.usb
        self.assertEqual(self.select(None, listing), "abc123")
        self.assertEqual(self.select(None, self.tcp), "192.0.2.5:5555")

    def test_none_online(self):
        with self.assertRaisesRegex(RuntimeError, "No online.*unauthorized"):
            self.select(None, "pending unauthorized")

    def test_multiple_require_selector(self):
        listing = self.usb + "\n" + self.tcp
        with self.assertRaisesRegex(RuntimeError, "Multiple ADB devices") as error:
            self.select(None, listing)
        for serial in ("abc123", "192.0.2.5:5555"):
            self.assertIn("-s " + serial, str(error.exception))
            self.assertEqual(self.select(serial, listing), serial)
            self.assertEqual(self.run_adb.call_count, 1)

    def test_connect_explicit_endpoint(self):
        target = "192.0.2.5:5555"
        self.assertEqual(self.select(target, self.usb, "connected", self.tcp), target)
        self.run_adb.assert_any_call("adb", "connect", target, timeout=35)

    def test_no_fallback_to_another_phone(self):
        with self.assertRaisesRegex(RuntimeError, "refused"):
            self.select("192.0.2.5:5555", self.usb, "connection refused", self.usb)
        with self.assertRaisesRegex(RuntimeError, "not connected"):
            self.select("missing", self.usb)
        with self.assertRaisesRegex(RuntimeError, "Empty device"):
            self.select("", self.usb)

    def test_wrong_network_phone_never_reads_pin(self):
        unlock = cli["unlock_once"]
        with (patch.dict(os.environ, M31="abc123", M31I="192.0.2.5:5555"),
              patch.dict(unlock.__wrapped__.__globals__, SERIAL="192.0.2.5:5555", shell=lambda _: "other"),
              patch("subprocess.run") as run):
            with self.assertRaisesRegex(RuntimeError, "no PIN sent"), unlock():
                self.fail("wrong device")
            run.assert_not_called()


class SearchTests(unittest.TestCase):
    def test_notification_escapes_markup_not_quotes(self):
        main = cli["main"]
        with (
            tempfile.TemporaryDirectory() as root,
            patch.dict(main.__globals__, ROOT=Path(root), phone=lambda _: contextlib.nullcontext(),
                       select_device=lambda _: "abc123",
                       search=lambda _, report, audio: report("""C'd — "BGM" <live> & more""", []),
                       status=lambda *_: None),
            patch("sys.argv", ["songsearch"]),
            patch("subprocess.run") as send,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main()
        self.assertEqual(send.call_args.args[0][-1], """C'd — "BGM" &lt;live&gt; &amp; more""")

    def test_unlock_cleanup(self):
        phone = cli["phone"]
        shell = Mock(side_effect=[receiver + "\nshowing=true\ninteractiveState=INTERACTIVE_STATE_SLEEP"
                                  "\nstreamVolume:4", "", ""])
        unlock = Mock(return_value=contextlib.nullcontext())
        with patch.dict(phone.__wrapped__.__globals__, shell=shell, unlock_once=unlock, SERIAL="abc123"):
            with self.assertRaises(KeyboardInterrupt), phone(True):
                raise KeyboardInterrupt
        unlock.assert_called_once_with()
        shell.assert_called_with("input", "keyevent", "KEYCODE_SLEEP", timeout=3)

    def test_audio_handoff_and_legacy_receiver(self):
        unlock = cli["unlock_once"]
        for reply in (b"\1\1", b""):
            conn, reader = Mock(), io.BytesIO(reply)
            session = Mock(return_value=contextlib.nullcontext((conn, reader)))
            shell = Mock(side_effect=["", "showing=true", "showing=false"])
            with (patch.dict(unlock.__wrapped__.__globals__, SERIAL="test", shell=shell, receiver=session),
                  patch("subprocess.run", return_value=Mock(returncode=0, stdout=b"0000")),
                  patch("time.sleep"), unlock() as audio):
                self.assertEqual(audio, (conn, reader) if reply else None)
                self.assertEqual(conn.sendall.call_count, 2 if reply else 1)
                if reply:
                    conn.sendall.assert_called_with(bytes(cli["FRAME"]))
                session.assert_called_once_with(keypad=True)

    def test_keypad_ack_does_not_authorize_audio(self):
        unlock = cli["unlock_once"]
        conn = Mock()
        session = Mock(return_value=contextlib.nullcontext((conn, io.BytesIO(b"\1"))))
        with (patch.dict(unlock.__wrapped__.__globals__, SERIAL="test", receiver=session,
                         shell=Mock(return_value="showing=true")),
              patch("subprocess.run", return_value=Mock(returncode=0, stdout=b"0000")),
              patch("time.sleep"), self.assertRaisesRegex(RuntimeError, "not retrying"), unlock()):
            self.fail("still locked")
        conn.sendall.assert_called_once()

    def test_leave_unlocked_phone_alone(self):
        phone = cli["phone"]
        shell = Mock(return_value=receiver + "\nshowing=false\nstreamVolume:4")
        unlock = Mock()
        with patch.dict(phone.__wrapped__.__globals__, shell=shell, unlock_once=unlock, SERIAL="abc123"), phone(True):
            pass
        unlock.assert_not_called()
        shell.assert_called_once()

    def test_muted_phone_stops_before_wake(self):
        phone = cli["phone"]
        shell = Mock(return_value=receiver + "\nshowing=true\nstreamVolume:0")
        with patch.dict(phone.__wrapped__.__globals__, shell=shell), self.assertRaisesRegex(RuntimeError, "Unmute"):
            with phone(True):
                self.fail("should not start playback")
        shell.assert_called_once()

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

    def test_progress_does_not_hide_no_match(self):
        lines = ["Almost there...", "View recent song searches", "No matched song"]
        with self.assertRaisesRegex(RuntimeError, "^no match$"):
            self.replay([(listen, {}), (listen, {"lines": lines})])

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

    def test_apple_music_preview_and_split_card(self):
        link = "AI SCREAM! - Song with Lyrics by AiScReam"
        for lines in [["Apple Music https://music.apple.com " + link], ["Apple Music", link]]:
            ui = {"query": "AiScReam AI SCREAM!", "lines": lines, "preview": True}
            self.assertEqual(self.replay([(listen, {}), (result, {}), (result, ui)]),
                             "AiScReam — AI SCREAM!")
            self.assertIsNone(cli["metadata"](lines, "Unrelated query"))

    def test_exact_topic_result_beats_reupload_without_wait(self):
        ui = {"query": "Example Hello", "lines": ["Hello (Fan Edit)", "YouTube", "Example",
              "Hello [Official Music Video] #MV", "YouTube", "Example - Topic"]}
        self.assertEqual(self.replay([(listen, {}), (result, {}), (result, ui)]), "Example — Hello")

    def test_duplicate_artist_keeps_version(self):
        self.assertEqual(cli["label"]("A and B", "Title - A & B Vocals Only"),
                         "A and B — Title (Vocals Only)")

    def test_artwork_requires_artist_or_corroborated_alias(self):
        art = cli["artwork"]
        data = {"results": [{"artistName": "Rosy", "trackName": "小小 (One Glimpse)",
                            "artworkUrl100": "https://is1-ssl.mzstatic.com/image/test.jpg"}]}
        fetch = Mock(side_effect=[io.BytesIO(json.dumps(data).encode()) for _ in range(2)]
                     + [io.BytesIO(b"\xff\xd8test\xff\xd9")])
        with (tempfile.TemporaryDirectory() as root,
              patch.dict(art.__globals__, ROOT=Path(root), urlopen=fetch)):
            name = "Zhao Lusi — 小小 (One Glimpse)"
            self.assertIsNone(art(name, ["Another Artist — 小小 (One Glimpse)"]))
            self.assertTrue(art(name, ["趙露思Rosy〈小小(One Glimpse)〉[Official Music Video]"]).is_file())
            self.assertEqual(fetch.call_count, 3)
        self.assertEqual(cli["artist_key"]("Edward Maya & Vika Jigulina"),
                         cli["artist_key"]("Edward Maya and Vika Jigulina"))

    def test_samsung_activity_records(self):
        text = f"""ResumedActivity: ActivityRecord{{b2 u0 {result[1]} t10}}
          * Hist #0: ActivityRecord{{b2 u0 {result[1]} t10}}
            Intent {{ act={google}.GOOGLE_SEARCH dat=ga:/data?ga_query_options=abc cmp=x }}
          * Hist #1: ActivityRecord{{a1 u0 {listen[1]} t10}}"""
        self.assertEqual(cli["parse_activities"](text), (result, {"a1", "b2"}, {"b2"}))
