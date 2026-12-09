import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from envoyclaw.assistant import media
from envoyclaw.assistant.brain import Brain


class Chain:
    def __init__(self):
        self.seen = None

    def chat(self, messages, **kw):
        self.seen = messages
        return "ok"


class VoiceImageTest(unittest.TestCase):
    def brain(self):
        b = Brain(tempfile.mkdtemp(), chain=Chain())
        return b

    def test_voice_goes_through_normal_text_path(self):
        b = self.brain()
        orig = media.transcribe
        media.transcribe = lambda cfg, d, m: "sob site thik ache?"
        handled = []
        b.handle = lambda s, t: handled.append(t) or "reply"
        try:
            out = b.handle_media("tg:1", "voice", b"x", "audio/ogg", "")
        finally:
            media.transcribe = orig
        self.assertEqual(handled, ["sob site thik ache?"])
        self.assertIn("heard: sob site thik ache?", out)

    def test_voice_cannot_approve(self):
        b = self.brain()
        orig = media.transcribe
        b.handle = lambda s, t: self.fail("must not run")
        try:
            for said in ("Yes.", "haan kore dao", "confirm", "Apply 3",
                         "rollback"):
                media.transcribe = lambda cfg, d, m, s=said: s
                out = b.handle_media("tg:1", "voice", b"x", "audio/ogg", "")
                self.assertIn("টাইপ করে দিতে হবে", out)
        finally:
            media.transcribe = orig

    def test_empty_voice(self):
        b = self.brain()
        orig = media.transcribe
        media.transcribe = lambda cfg, d, m: ""
        try:
            self.assertIn("শুনতে পাইনি",
                          b.handle_media("tg:1", "voice", b"x", "a", ""))
        finally:
            media.transcribe = orig

    def test_image_prompts(self):
        self.assertEqual(media.image_prompt(""), "")
        self.assertIn("visual and usability bugs",
                      media.image_prompt("ei page e kono bug ache?"))
        self.assertEqual(media.image_prompt("what is the total?"),
                         "what is the total?")
        c = Chain()
        media.describe_image(c, b"\x89PNG", "image/png", "any problem?")
        text = c.seen[0]["content"][0]["text"]
        self.assertIn("cannot see", text)


if __name__ == "__main__":
    unittest.main()
