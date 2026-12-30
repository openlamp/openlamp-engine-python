#!/usr/bin/env python3
"""Real-state feedback over the WLED WebSocket.   Run:  python3 test_midi_feedback.py"""
import json, os, sys, types, unittest

sys.modules.setdefault("rtmidi", types.ModuleType("rtmidi"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import midi  # noqa: E402


class Silence(Exception):
    """Stands for websocket.WebSocketTimeoutException."""


class FakeSocket:
    """Plays a script: a dict is received as JSON, Silence is a receive timeout."""
    def __init__(self, script):
        self.script, self.sent, self.closed = list(script), [], False

    def settimeout(self, seconds):
        pass

    def send(self, text):
        self.sent.append(text)

    def recv(self):
        step = self.script.pop(0)
        if step is Silence:
            raise Silence("timed out")
        return json.dumps(step)

    def close(self):
        self.closed = True


class Follow(unittest.TestCase):
    def follow(self, *script):
        ws, states = FakeSocket(script), []
        module = types.SimpleNamespace(WebSocketTimeoutException=Silence,
                                       create_connection=lambda url, timeout: ws)
        with self.assertRaises((Silence, IndexError)) as end:       # IndexError: script over
            midi.follow_wled("lamp", states.append, module)
        self.assertTrue(ws.closed)
        return states, ws.sent, end.exception

    def test_an_idle_lamp_keeps_its_connection(self):
        a, b = {"state": {"bri": 1}}, {"state": {"bri": 2}}
        states, sent, end = self.follow(a, Silence, a, Silence, a, b)
        self.assertEqual([s["bri"] for s in states], [1, 1, 1, 2])
        self.assertEqual(len(sent), 3)                    # the first request, one per silence
        self.assertIsInstance(end, IndexError)

    def test_a_lamp_that_stops_answering_is_left(self):
        states, _, end = self.follow({"state": {"bri": 1}}, Silence, Silence, {"state": {"bri": 9}})
        self.assertEqual(len(states), 1)
        self.assertIsInstance(end, Silence)

    def test_a_partial_state_does_not_repeat_the_rest(self):
        sent = []
        out = types.SimpleNamespace(send_message=sent.append)
        reflector = midi.WledStateReflector(midi.Feedback(out))
        full = {"on": True, "bri": 128, "seg": [{"col": [[255, 0, 0]], "fx": 0}]}
        reflector.reflect(full)
        del sent[:]
        reflector.reflect({"seg": [{}]})
        reflector.reflect(full)
        self.assertEqual(sent, [])

    def test_one_of_the_on_and_off_pads_is_lit(self):
        sent = []
        reflector = midi.WledStateReflector(midi.Feedback(types.SimpleNamespace(send_message=sent.append)))
        lit = set()
        for on in (True, False, True):
            reflector.reflect({"on": on})
            for status, note, _ in sent:
                lit.add(note) if status == 0x90 else lit.discard(note)
            del sent[:]
            self.assertEqual(lit, {50 if on else 48})

    def test_an_effect_past_the_known_count_stays_at_the_top(self):
        sent = []                  # recent WLED builds have more effects than the fallback 118
        reflector = midi.WledStateReflector(midi.Feedback(types.SimpleNamespace(send_message=sent.append)))
        reflector.reflect({"seg": [{"fx": 186}]})
        self.assertEqual(sent, [[0xB0, 5, 127]])


if __name__ == "__main__":
    unittest.main()
