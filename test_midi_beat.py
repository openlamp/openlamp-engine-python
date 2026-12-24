#!/usr/bin/env python3
"""The beat modifier and MIDI clock, from the MIDI message to the lamp.

The bridge talks to a real engine, which drives fake WLED lamps.
Run:  python3 test_midi_beat.py"""
import contextlib, io, os, sys, threading, time, types, unittest
from unittest import mock

sys.modules.setdefault("rtmidi", types.ModuleType("rtmidi"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import midi  # noqa: E402
from engine_testkit import FakeWled, settle, start, wait_until  # noqa: E402

OFF, ON, TOGGLE, BLACKOUT, RESTORE, BEAT = 48, 50, 52, 53, 55, 72
TICK, START, CONTINUE, STOP = 0xF8, 0xFA, 0xFB, 0xFC


class Beat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lamps = [FakeWled(bri=60), FakeWled(bri=100)]
        cls.eng = start(*cls.lamps, groups={"front": ["L2"]})

    @classmethod
    def tearDownClass(cls):
        for lamp in cls.lamps:
            lamp.close()

    def setUp(self):
        mock.patch.object(midi, "API", "http://127.0.0.1:%d" % self.eng.module.API_PORT).start()
        self.addCleanup(mock.patch.stopall)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)
        self.play({"on": True, "bri": 60}, ["L1"])
        self.play({"on": True, "bri": 100}, ["L2"])
        self.bridge()

    def play(self, patch, lamps):
        self.eng.dispatch(patch, {"lamps": lamps})
        settle(self.eng)

    def bridge(self, **over):
        self.br = midi.Bridge({**midi.DEFAULT, "beat_batch_ms": 0, **over})

    def note(self, *notes, chan=1):
        for n in notes:
            self.br.dispatch([0x90 | (chan - 1), n, 100])
        settle(self.eng)

    def ticks(self, n):
        """n clock ticks; returns {tick: brightness sent to L1 on that tick}."""
        sent = {}
        for i in range(n):
            before = len(self.lamps[0].posts)
            self.br.dispatch([TICK])
            settle(self.eng)
            for post in self.lamps[0].posts[before:]:
                sent[i] = post["bri"]
        return sent

    def lit(self):
        return [lamp.state["on"] for lamp in self.lamps]

    def bri(self):
        return [lamp.state["bri"] for lamp in self.lamps]

    def near(self, got, want):                  # the engine keeps the brightness in percent
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, delta=2)

    def test_the_first_tick_after_start_is_the_beat(self):
        self.note(BEAT)
        self.ticks(10)                          # stopped in the middle of a beat
        self.br.dispatch([START])
        self.assertEqual(sorted(self.ticks(30)), [0, 6, 24])

    def test_continue_resumes_in_the_middle_of_the_beat(self):
        self.note(BEAT)
        self.ticks(10)
        self.br.dispatch([STOP])
        self.br.dispatch([CONTINUE])
        settle(self.eng)
        self.assertEqual(sorted(self.ticks(24)), [14, 20])

    def test_it_pulses_from_the_brightness_the_lamp_had(self):
        self.note(BEAT)
        pulse = self.ticks(24)
        self.near([pulse[0], pulse[6]], [60, 15])
        self.note(BEAT)
        self.near(self.bri()[:1], [60])

    def test_the_pulses_come_without_a_fade(self):
        self.note(BEAT)
        posts = self.lamps[0].posts
        posts.clear()
        self.ticks(48)
        self.assertEqual({p.get("tt") for p in posts}, {0})
        self.note(BEAT)                         # back to the brightness of the lamp, with its fade
        self.assertNotIn("tt", posts[-1])

    def test_a_channel_follows_its_own_group(self):
        self.note(BEAT, chan=2)
        self.ticks(24)
        self.note(BEAT, chan=2)
        self.near(self.bri(), [60, 100])

    def test_stop_leaves_the_lamp_at_its_brightness(self):
        self.note(BEAT)
        self.ticks(10)                          # in the trough
        self.br.dispatch([STOP])
        settle(self.eng)
        self.near(self.bri()[:1], [60])

    def test_a_lamp_turned_off_stays_off(self):
        for off, on in ((OFF, ON), (BLACKOUT, RESTORE), (TOGGLE, TOGGLE)):
            with self.subTest(off=off):
                self.bridge()
                self.note(BEAT, off)
                self.ticks(48)
                self.assertEqual(self.lit(), [False, False])
                self.br.dispatch([STOP])
                self.note(BEAT)                 # beat off: nothing to settle in the dark
                self.assertEqual(self.lit(), [False, False])
                self.note(BEAT, off, on)
                self.assertTrue(self.ticks(24))
                self.assertEqual(self.lit(), [True, True])
                self.note(BEAT)

    def test_a_fader_at_zero_stays_dark(self):
        self.note(BEAT)
        self.br.dispatch([0xB0, 1, 0])
        self.ticks(24)
        self.assertEqual(self.lit(), [False, False])

    def test_a_preset_does_not_lower_a_running_beat(self):
        self.note(BEAT)
        self.ticks(10)                          # the lamp is in the trough: not its brightness
        self.br.dispatch([0xC0, 4])
        settle(self.eng)
        self.near([self.ticks(24)[14]], [60])

    def test_velocity_sets_the_brightness_it_pulses_from(self):
        self.bridge(velocity_to_bri=True)
        self.br.dispatch([0x90, 60, 20])
        self.note(BEAT)
        self.near([self.ticks(1)[0]], [40])

    def test_a_waiting_pulse_does_not_come_after_the_end(self):
        for last in (BEAT, OFF):
            with self.subTest(last=last):
                self.bridge(beat_batch_ms=33)
                self.play({"on": True, "bri": 60}, ["L1"])
                self.note(BEAT)
                self.ticks(7)                   # the trough waits for the next window
                self.note(last)
                before = len(self.lamps[0].posts)
                self.br.flush_beat()
                settle(self.eng)
                self.assertEqual(self.lamps[0].posts[before:], [])

    def later(self):
        """Two seconds go by for the bridge."""
        for when in (self.br.bri_at, self.br.dark):
            for chan in when:
                when[chan] -= 2

    def test_stop_changes_nothing_when_no_beat_ran_since_the_last_one(self):
        self.note(BEAT)
        self.ticks(10)
        self.br.dispatch([STOP])
        settle(self.eng)
        self.play({"on": False}, ["L1"])        # from another remote
        self.play({"bri": 220}, ["L2"])
        self.br.dispatch([STOP])
        self.note(BEAT)
        self.assertEqual(self.lit(), [False, True])
        self.near(self.bri()[1:], [220])

    def test_a_new_start_takes_the_brightness_set_elsewhere_meanwhile(self):
        self.note(BEAT)
        self.ticks(10)
        self.br.dispatch([STOP])
        settle(self.eng)
        self.play({"bri": 150}, ["L1"])
        self.later()
        self.br.dispatch([START])
        self.near([self.ticks(1)[0]], [150])

    def test_the_beat_comes_back_with_a_lamp_turned_on_elsewhere(self):
        self.note(BEAT, OFF)
        self.later()
        self.assertEqual(self.ticks(24), {})    # still off
        self.play({"on": True}, [])
        self.ticks(24)
        self.assertEqual(sorted(self.ticks(24)), [0, 6])

    def test_a_lamp_turned_on_elsewhere_keeps_its_brightness(self):
        for end in ([BEAT], []):
            for note, lit in ((ON, True), (TOGGLE, False)):
                with self.subTest(end=end, note=note):
                    self.bridge()
                    self.play({"on": True, "bri": 200}, [])
                    self.note(BEAT)
                    self.ticks(10)
                    self.note(OFF, *end)
                    self.br.dispatch([STOP])
                    self.later()
                    self.play({"on": True, "bri": 60}, [])
                    self.note(note)
                    self.assertEqual(self.lit(), [lit, lit])
                    self.near(self.bri(), [60, 60])

    def test_an_unplugged_lamp_does_not_speak_for_the_others(self):
        gone, lamp = FakeWled(bri=200), FakeWled(bri=200)
        eng = start(gone, lamp)
        gone.down = True
        with mock.patch.object(midi, "API", "http://127.0.0.1:%d" % eng.module.API_PORT):
            self.br.dispatch([0xB0, 1, 20])
            self.assertTrue(wait_until(lambda: lamp.state["bri"] < 50 and not eng.lamps[0].ok))
            self.later()
            self.br.dispatch([0x90, BEAT, 100])
            self.br.dispatch([TICK])
            time.sleep(0.2)
            self.near([lamp.state["bri"]], [40])
            self.br.dispatch([0x90, OFF, 100])
            self.assertTrue(wait_until(lambda: not eng.lamps[1].is_on))
            self.later()
            for _ in range(48):
                self.br.dispatch([TICK])
            time.sleep(0.2)
            self.assertFalse(lamp.state["on"])

    def test_the_look_under_a_flash_is_the_one_that_counts(self):
        lamp = self.eng.lamps[0]
        with mock.patch.object(lamp, "_under_flash", {"bri": 40}, create=True):
            self.near([midi.lamp_state(["L1"])["bri"]], [102])

    def test_a_lamp_turned_off_in_the_trough_comes_back_bright(self):
        for off, on in ((OFF, ON), (BLACKOUT, RESTORE)):
            for end in ([BEAT], []):            # the beat ended in the dark, or still on
                with self.subTest(off=off, end=end):
                    self.bridge()
                    self.play({"on": True, "bri": 200}, ["L1"])
                    self.note(BEAT)
                    self.ticks(10)
                    self.note(off, *end, on)
                    self.near(self.bri()[:1], [200])

    def test_a_program_that_does_not_exist_changes_nothing(self):
        self.bridge(programs=["1"])
        self.note(BEAT, OFF)
        self.br.dispatch([0xC0, 9])
        self.assertEqual(self.ticks(24), {})

    def test_an_engine_that_does_not_answer_never_holds_the_clock(self):
        self.bridge(beat_batch_ms=33)
        self.note(BEAT)
        self.br.dispatch([STOP])
        self.br.bri_at.clear()                  # (a second later: the brightness is asked again)
        stuck = threading.Event()
        with mock.patch.object(midi, "send", lambda cmd, lamps: stuck.wait(5)), \
                mock.patch.object(midi, "lamp_state", lambda target: stuck.wait(5) and {}):
            self.br.dispatch([TICK])
            flush = threading.Thread(target=self.br.flush_beat)
            flush.start()
            begun = time.monotonic()
            for _ in range(48):
                self.br.dispatch([TICK])
            took = time.monotonic() - begun
            stuck.set()
            flush.join()
        self.assertLess(took, 1)

    def test_the_answer_of_the_engine_ignores_the_proxy(self):
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "no_proxy": ""}), \
                mock.patch("urllib.request._opener", None):
            self.assertTrue(midi.lamp_state(["L1"]).get("on"))


class Tempo(unittest.TestCase):
    def tempos(self, *beats, **over):
        """The commands sent for these: a beat of so many seconds, or a MIDI message."""
        sent, now = [], [100.0]
        br = midi.Bridge({**midi.DEFAULT, "clock_tempo": True, **over})
        with mock.patch.object(midi, "send", lambda cmd, lamps: sent.append(cmd)), \
                mock.patch.object(midi, "lamp_state", lambda target: {}), \
                mock.patch.object(midi.time, "monotonic", lambda: now[0]), \
                contextlib.redirect_stdout(io.StringIO()):
            for beat in beats:
                if isinstance(beat, list):
                    br.dispatch(beat)
                    continue
                for _ in range(24):
                    br.dispatch([TICK])
                    now[0] += beat / 24
            br.dispatch([TICK])
            sent.append("|")
            br.dispatch([STOP])
            br.dispatch([STOP])
        return sent

    def test_jitter_does_not_restart_the_pulse(self):
        wobble = [60 / 100.4 + d for d in (0, .003, -.003, .002, -.002)] * 4
        self.assertEqual(self.tempos(*wobble), ["tempo:100", "|", "animstop"])

    def test_a_fast_tempo_is_halved_to_stay_on_the_beat(self):
        self.assertEqual(self.tempos(*[60 / 174] * 4)[0], "tempo:87")

    def test_a_real_change_is_followed(self):
        sent = self.tempos(*[60 / 90] * 6, *[60 / 110] * 6)
        self.assertEqual((sent[0], sent[-3]), ("tempo:90", "tempo:110"))

    def test_120_is_not_halved_when_measured_a_bit_above(self):
        for off in (0, .001, -.001):
            self.assertEqual(self.tempos(*[.5 + off] * 6), ["tempo:120", "|", "animstop"])

    def test_a_first_beat_out_of_time_is_forgotten(self):
        sent = self.tempos(.55, *[.5] * 12)
        self.assertEqual(sent[-3:], ["tempo:120", "|", "animstop"])

    def test_the_pulse_starts_again_after_a_command(self):
        sent = self.tempos(*[.6] * 6, [0x90, 60, 100], *[.6] * 6)
        self.assertEqual(sent, ["tempo:100", '{"col":[255,0,0],"fx":0}', "tempo:100", "|", "animstop"])

    def test_no_pulse_on_a_channel_turned_off(self):
        sent = self.tempos(*[.6] * 6, [0x90, OFF, 100], [STOP], [START], *[.6] * 6)
        self.assertEqual(sent, ["tempo:100", '{"on":false}', "animstop", "|"])
        sent = self.tempos(*[.6] * 6, [0x90, OFF, 100], *[.6] * 6, clock_channel=2)      # "all" off
        self.assertEqual(sent, ["tempo:100", '{"on":false}', "|", "animstop"])

    def test_only_a_command_to_its_lamps_brings_the_pulse_back(self):
        sent = self.tempos(*[.6] * 6, [0x93, OFF, 100], *[.6] * 6)                       # channel 4
        self.assertEqual(sent, ["tempo:100", '{"on":false}', "|", "animstop"])

    def test_a_cycle_is_left_alone(self):
        sent = self.tempos(*[.6] * 6, [0x90, 57, 100], *[.6] * 6, util={"57": "cycle:rouge,vert"})
        self.assertEqual(sent, ["tempo:100", "cycle:rouge,vert", "|", "animstop"])

    def test_the_beat_is_pulse_enough(self):
        sent = self.tempos([0x90, BEAT, 100], *[.6] * 12)
        self.assertEqual([cmd for cmd in sent if cmd.startswith("tempo")], [])


if __name__ == "__main__":
    unittest.main()
