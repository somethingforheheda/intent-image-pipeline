"""Offline tests. All network requests are intercepted, including edits and retries."""
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gemini_image as gemini
import image_pipeline as edit
import text_to_image as generate


def fixture(fmt):
    buf = io.BytesIO()
    Image.new("RGB", (7, 5)).save(buf, format=fmt)
    return buf.getvalue()


class GeminiTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(mock.patch.dict(os.environ, {}, clear=True))
        stack.enter_context(mock.patch.object(edit.time, "sleep"))
        self.post = stack.enter_context(mock.patch.object(edit.requests, "post"))
        stack.enter_context(mock.patch.object(edit.requests.sessions.Session, "request",
                                             side_effect=AssertionError("Unexpected network")))
        self.profile = self.root / "gemini-image.json"
        self.model = "gemini-nano-banana-3"
        self.url = "https://api.qijixing.fun/v1beta/models/" + self.model + ":generateContent"
        self.profile.write_text(json.dumps({"api_key": "offline-test", "default_model": self.model,
                                            "group_name": "gemini-image", "base_url": gemini.ORIGIN + "/v1"}))
        self.out = self.root / "out"
        self.cli = ["--prompt", "test", "--output-dir", str(self.out)]
        self.jpeg = fixture("JPEG")
        self.png = fixture("PNG")
        self.b64 = base64.b64encode(self.jpeg).decode()
        self.response = self.post.return_value
        self.response.status_code = 200
        self.parts({"text": "![image](data:image/jpeg;base64," + self.b64 + ")"})

    def parts(self, *parts):
        self.response.json.return_value = {"candidates": [{"content": {"parts": list(parts)}}]}

    def run_cli(self, module, args):
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["test", "--user-config", str(self.profile)] + args), \
                contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            self.assertEqual(module.main(), 0)
        self.assertNotIn("offline-test", buf.getvalue())
        return buf.getvalue()

    def inspect_post(self):
        self.assertEqual(self.post.call_args.args[0], self.url)
        kwargs = self.post.call_args.kwargs
        self.assertEqual(kwargs["headers"], {"x-goog-api-key": "offline-test"})
        self.assertIs(kwargs["allow_redirects"], False)
        self.assertNotIn("offline-test", str(kwargs["json"]))
        return kwargs["json"]

    def test_plan_all_four_models(self):
        for model in (self.model, "gemini-nano-banana-2.1", "gemini-3-pro-image-preview", "gemini-3.1-flash-image-preview"):
            plan = self.run_cli(generate, self.cli + ["--model", model, "--plan-only"])
            self.assertIn("/v1beta/models/" + model + ":generateContent", plan)
        self.post.assert_not_called()

    def test_markdown_generate_and_resume(self):
        args = self.cli + ["--image-size", "2K", "--aspect-ratio", "16:9"]
        self.run_cli(generate, args)
        body = self.inspect_post()
        self.assertEqual(body["contents"][0]["parts"], [{"text": "test"}])
        self.assertEqual(body["generationConfig"]["imageConfig"], {"imageSize": "2K", "aspectRatio": "16:9"})
        self.assertEqual((self.out / "generated_01.jpg").read_bytes(), self.jpeg)
        self.run_cli(generate, args)
        self.post.assert_called_once()

    def test_batch_edit_job_smoke_and_resume(self):
        inputs = self.root / "inputs"
        inputs.mkdir()
        source = inputs / "input.png"
        source.write_bytes(self.png)
        job = self.root / "job.json"
        job.write_text(json.dumps({"input_dir": "inputs", "output_dir": "out", "prompts": ["a", "b"],
                                   "image_size": "4K", "aspect_ratio": "3:4", "model": self.model}))
        self.parts({"thought": True, "inlineData": {"data": self.b64}},
                   {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(self.png).decode()}})
        self.run_cli(edit, ["--job", str(job), "--plan-only"])
        self.post.assert_not_called()
        self.run_cli(edit, ["--job", str(job), "--smoke-test"])
        self.post.assert_called_once()
        body = self.inspect_post()
        self.assertEqual(body["generationConfig"]["imageConfig"], {"imageSize": "4K", "aspectRatio": "3:4"})
        parts = body["contents"][0]["parts"]
        self.assertEqual(parts[0]["inlineData"]["mimeType"], "image/png")
        self.assertEqual(base64.b64decode(parts[0]["inlineData"]["data"]), self.png)
        self.assertEqual(parts[1]["text"], "a")
        self.run_cli(edit, ["--job", str(job)])
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(source.read_bytes(), self.png)
        for i in (1, 2):
            self.assertEqual((self.out / "input" / f"prompt_{i:02}.png").read_bytes(), self.png)

    def test_square_and_native_reply(self):
        self.parts({"inlineData": {"mimeType": "image/jpeg", "data": self.b64}})
        log = self.run_cli(generate, self.cli + ["--size", "2048x2048", "--output-format", "jpeg"])
        self.assertIn("does not meet", log)
        self.assertEqual(self.inspect_post()["generationConfig"]["imageConfig"], {"imageSize": "2K", "aspectRatio": "1:1"})

    def test_reject_non_qijixing_and_bad_parameters(self):
        for option in (["--base-url", "https://api.qijixing.fun.other.invalid/v1"],
                       ["--base-url", "http://api.qijixing.fun"], ["--model", "gemini-../test"],
                       ["--size", "1000x532"], ["--size", "1024x1024", "--image-size", "2K"],
                       ["--quality", "high"], ["--output-format", "gif"]):
            with self.subTest(option=option), self.assertRaises(ValueError):
                self.run_cli(generate, self.cli + option)
        self.post.assert_not_called()

    def test_redirect_is_not_followed_or_retried(self):
        self.response.status_code = 307
        with self.assertRaisesRegex(RuntimeError, "redirect refused"):
            self.run_cli(generate, self.cli)
        self.inspect_post()
        self.post.assert_called_once()

    def test_refusal_url_and_bad_data(self):
        for part in ({"text": "![image](https://private.invalid/secret)"}, {"fileData": {"fileUri": "secret"}},
                     {"inlineData": {"data": "??secret"}}, {"thought": True, "text": "secret"}):
            self.parts(part)
            self.post.reset_mock()
            with self.assertRaises(RuntimeError) as err:
                self.run_cli(generate, self.cli)
            self.post.assert_called_once()
            self.assertNotIn("secret", str(err.exception))
            self.assertEqual(list(self.out.iterdir()), [])

    def test_empty_profile_is_plan_only(self):
        self.profile.write_text(json.dumps({"default_model": self.model, "api_key": ""}))
        self.assertIn("plan-only", self.run_cli(generate, self.cli + ["--plan-only"]))
        with self.assertRaisesRegex(ValueError, "Missing gemini-image"):
            self.run_cli(generate, self.cli)
        self.post.assert_not_called()

    def test_no_gpt_key_fallback(self):
        self.profile.write_text(json.dumps({"default_model": "gpt-image-2", "api_key": "offline-test"}))
        with self.assertRaisesRegex(ValueError, "dedicated"):
            self.run_cli(generate, self.cli + ["--model", self.model])
        self.post.assert_not_called()

    def test_mismatched_output_format(self):
        with self.assertRaisesRegex(gemini.ImageResponseError, "jpeg"):
            self.run_cli(generate, self.cli + ["--output-format", "png"])
        self.assertFalse((self.out / "generated_01.png").exists())
