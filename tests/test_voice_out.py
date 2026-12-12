import base64
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import media
from envoyclaw.assistant.capabilities import Reply
from envoyclaw.channels import telegram

CFG = {"providers": [{"name": "gemini", "model": "gemini-2.5-flash",
                      "base_url": "https://generativelanguage.googleapis.com"
                                  "/v1beta/openai/",
                      "api_key_env": "GEMINI_API_KEY"}]}
ENV = {"GEMINI_API_KEY": "test-key"}


def tts_reply(pcm_bytes):
    return {"candidates": [{"content": {"parts": [
        {"inlineData": {"data": base64.b64encode(pcm_bytes).decode()}}]}}]}


class VoiceOutTest(unittest.TestCase):
    def test_a_voice_note_is_answered_with_voice(self):
        self.assertTrue(media.should_speak("voice", ""))
        self.assertFalse(media.should_speak("photo", ""))

    def test_a_typed_question_stays_text(self):
        self.assertFalse(media.should_speak("text", "calculatr.in er speed kemon"))

    def test_he_can_ask_for_speech_in_a_typed_message(self):
        for text in ("eta voice e bolo", "audio te bolo", "voice kore bolo",
                     "reply ta speak koro"):
            self.assertTrue(media.should_speak("text", text), text)

    def test_speech_text_drops_code_links_and_markdown(self):
        out = media.speech_text("**jinis** `x`\n```\ncode here\n```\n"
                                "dekho https://calculatr.in/abc aro")
        self.assertNotIn("code here", out)
        self.assertNotIn("https://", out)
        self.assertNotIn("*", out)
        self.assertIn("jinis", out)

    def test_speech_text_is_trimmed_to_a_speakable_length(self):
        self.assertLessEqual(len(media.speech_text("kotha " * 500)),
                             media.MAX_SPEECH_CHARS)

    def test_speak_returns_audio_and_its_length(self):
        pcm = b"\x00\x01" * 24000          # one second of 24 kHz 16-bit mono
        seen = {}

        def fake_http(req):
            seen["url"] = req.full_url
            seen["body"] = json.loads(req.data.decode())
            return tts_reply(pcm)

        data, seconds = media.speak(CFG, "aj bhalo din", env=ENV,
                                    http=fake_http, to_ogg=lambda p: b"OGG")
        self.assertEqual(data, b"OGG")
        self.assertAlmostEqual(seconds, 1.0, places=2)
        self.assertIn(media.TTS_MODEL, seen["url"])
        self.assertEqual(seen["body"]["generationConfig"]["responseModalities"],
                         ["AUDIO"])

    def test_speak_refuses_without_a_key_instead_of_going_silent(self):
        with self.assertRaises(media.MediaError):
            media.speak(CFG, "kotha", env={}, http=lambda r: tts_reply(b"x"))

    def test_speak_reports_a_failed_call(self):
        def boom(req):
            raise media.urllib.error.URLError("no network")
        with self.assertRaises(media.MediaError):
            media.speak(CFG, "kotha", env=ENV, http=boom)

    def test_a_reply_can_carry_a_voice_flag(self):
        self.assertFalse(Reply("plain").voice)
        self.assertTrue(Reply("spoken", voice=True).voice)

    def test_send_voice_posts_the_file_to_sendvoice(self):
        path = os.path.join("/tmp", "voice-test-%d.ogg" % os.getpid())
        with open(path, "wb") as f:
            f.write(b"OggS-not-really")
        seen = {}

        class R:
            def read(self):
                return b'{"ok": true}'

        def fake_urlopen(req, timeout=None):
            seen["url"] = req.full_url
            seen["body"] = req.data
            return R()

        real = telegram.urllib.request.urlopen
        telegram.urllib.request.urlopen = fake_urlopen
        try:
            tg = telegram.TelegramClient.__new__(telegram.TelegramClient)
            tg.token = "123:abc"
            tg.api = "https://api.telegram.org/bot%s/%s"
            tg.send_voice("42", path, duration=3)
        finally:
            telegram.urllib.request.urlopen = real
            os.remove(path)
        self.assertTrue(seen["url"].endswith("/sendVoice"))
        self.assertIn(b'name="voice"', seen["body"])
        self.assertIn(b"OggS-not-really", seen["body"])
        self.assertIn(b'name="duration"', seen["body"])


if __name__ == "__main__":
    unittest.main()
