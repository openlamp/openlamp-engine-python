#!/usr/bin/env python3
"""MPE mode: which lamp each voice gets, and when it goes out.   Run:  python3 test_midi_mpe.py"""
import copy, json, os, sys, types, unittest
from unittest import mock

sys.modules.setdefault("rtmidi", types.ModuleType("rtmidi"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import midi  # noqa: E402


class Voices(unittest.TestCase):
    def setUp(self):
        self.lit = {}                           # lamp -> brightness, as the commands leave it
        patch = mock.patch.object(midi, "send", self.send)
        patch.start()
        self.addCleanup(patch.stop)
        self.br = midi.Bridge({**copy.deepcopy(midi.DEFAULT), "mode": "mpe"})   # lamps L1 to L4

    def send(self, cmd, lamps):
        for lamp in lamps:
            self.lit[lamp] = json.loads(cmd).get("bri", self.lit.get(lamp))

    def on(self, chan, note=60, vel=127):
        self.br.dispatch([0x90 | (chan - 1), note, vel])

    def off(self, chan, note=60):
        self.br.dispatch([0x80 | (chan - 1), note, 0])

    def lamps(self):
        return sorted(name for name, bri in self.lit.items() if bri)

    def test_a_new_voice_takes_a_free_lamp(self):
        self.on(2)
        self.on(6)                              # 4 lamps: channels 2 and 6 share L1
        self.assertEqual(self.lamps(), ["L1", "L2"])
        self.off(2)
        self.assertEqual(self.lamps(), ["L2"])  # the note held on channel 6 is still lit
        self.off(6)
        self.assertEqual(self.lamps(), [])

    def test_each_channel_keeps_its_lamp_when_it_is_free(self):
        for chan in (5, 4, 3, 2):
            self.on(chan)
        self.assertEqual({c: v["lamp"] for c, v in self.br.voices.items()},
                         {2: "L1", 3: "L2", 4: "L3", 5: "L4"})

    def test_past_the_last_lamp_the_oldest_note_gives_way(self):
        for first in ([3, 4, 5, 2], [2, 3, 4, 5]):
            self.br.voices.clear()
            for chan in first + [6]:            # channel 6 usually plays L1, like channel 2
                self.on(chan)
            self.assertEqual(sorted(self.br.voices), sorted(first[1:] + [6]))

    def test_a_note_that_lost_its_lamp_is_forgotten(self):
        for chan in (2, 3, 4, 5, 6):
            self.on(chan)
        self.off(2)                             # its lamp now plays channel 6
        self.assertEqual(len(self.lamps()), 4)
        self.off(6)
        self.assertEqual(self.lamps(), ["L2", "L3", "L4"])

    def test_legato_holds_the_new_note(self):
        self.on(2, 60)
        self.on(2, 64)
        self.off(2, 60)
        self.assertEqual(self.lamps(), ["L1"])
        self.off(2, 64)
        self.assertEqual(self.lamps(), [])

    def test_all_notes_off(self):
        for number in (120, 123):
            for chan in (2, 3, 4):
                self.on(chan)
            self.br.dispatch([0xB1, number, 0])       # channel 2 only
            self.assertEqual(self.lamps(), ["L2", "L3"])
            self.br.dispatch([0xB0, number, 0])       # the master channel: every voice
            self.assertEqual(self.lamps(), [])


if __name__ == "__main__":
    unittest.main()
