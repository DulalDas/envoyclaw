import json
import os
import socket
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.providers import Provider, ProviderError


class Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class ProviderRetryTest(unittest.TestCase):
    def setUp(self):
        self.provider = Provider("test", "https://example.test/v1", "model")
        self.messages = [{"role": "user", "content": "hello"}]
        self.success = Response({"choices": [{"message": {"content": "ok"}}]})

    def http_error(self, code):
        return urllib.error.HTTPError("https://example.test", code,
                                      "failure", {}, None)

    @mock.patch("envoyclaw.providers.time.sleep")
    @mock.patch("envoyclaw.providers.urllib.request.urlopen")
    def test_retries_503_then_succeeds(self, urlopen, sleep):
        urlopen.side_effect = [self.http_error(503), self.http_error(503),
                               self.success]
        self.assertEqual(self.provider.chat(self.messages), "ok")
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list],
                         [2, 4])

    @mock.patch("envoyclaw.providers.time.sleep")
    @mock.patch("envoyclaw.providers.urllib.request.urlopen")
    def test_persistent_503_stops_after_bounded_retries(self, urlopen, sleep):
        urlopen.side_effect = [self.http_error(503) for _ in range(4)]
        with self.assertRaisesRegex(ProviderError, "test: HTTP 503"):
            self.provider.chat(self.messages)
        self.assertEqual(urlopen.call_count, 4)
        self.assertEqual([call.args[0] for call in sleep.call_args_list],
                         [2, 4, 8])

    @mock.patch("envoyclaw.providers.time.sleep")
    @mock.patch("envoyclaw.providers.urllib.request.urlopen")
    def test_client_errors_fail_without_retry(self, urlopen, sleep):
        for code in (401, 403, 429):
            with self.subTest(code=code):
                urlopen.reset_mock()
                urlopen.side_effect = self.http_error(code)
                with self.assertRaisesRegex(ProviderError,
                                            "test: HTTP %s" % code):
                    self.provider.chat(self.messages)
                self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()

    @mock.patch("envoyclaw.providers.time.sleep")
    @mock.patch("envoyclaw.providers.urllib.request.urlopen")
    def test_timeout_retries(self, urlopen, sleep):
        urlopen.side_effect = [TimeoutError("timed out"), self.success]
        self.assertEqual(self.provider.chat(self.messages), "ok")
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(2)

    @mock.patch("envoyclaw.providers.time.sleep")
    @mock.patch("envoyclaw.providers.urllib.request.urlopen")
    def test_wrapped_connection_timeout_retries(self, urlopen, sleep):
        urlopen.side_effect = [urllib.error.URLError(socket.timeout("timed out")),
                               self.success]
        self.assertEqual(self.provider.chat(self.messages), "ok")
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
