import io
import contextlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import image_pipeline as pipeline
import text_to_image


class FormatsAndRoutingTests(unittest.TestCase):
    def test_raster_formats_and_sizes(self):
        for fmt in ("PNG", "JPEG", "WEBP", "GIF"):
            with self.subTest(fmt=fmt):
                data = io.BytesIO()
                Image.new("RGB", (16, 32)).save(data, format=fmt)
                pipeline.check_output_format(data.getvalue(), fmt.lower())
                logs = []
                pipeline.report_image_size(data.getvalue(), "32x32", logs.append)
                self.assertIn("actual_size=16x32", logs[0])
                self.assertIn("does not meet", logs[1])
                with self.assertRaises(pipeline.ImageResponseError):
                    pipeline.check_output_format(data.getvalue(), "svg")

    def test_svg_and_mismatched_content(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"></svg>'
        pipeline.check_output_format(svg, "svg")
        with self.assertRaises(pipeline.ImageResponseError):
            pipeline.check_output_format(svg, "png")

    def test_token_model_and_config_are_labelled(self):
        self.assertIn("按量付费", pipeline.describe_config({"group_name": "Adobe-token"}, "gpt-image-2-t"))
        self.assertIn("价格较高", pipeline.describe_config({"billing": "token"}, "other-model"))
        self.assertNotIn("按量付费", pipeline.describe_config({}, "gpt-image-2"))

    def test_http_400_stops_without_retry(self):
        response = mock.Mock(status_code=400)
        response.raise_for_status.side_effect = pipeline.requests.HTTPError(response=response)
        with mock.patch.object(text_to_image.requests, "post", return_value=response) as post, mock.patch.object(text_to_image.time, "sleep") as sleep:
            with self.assertRaises(RuntimeError):
                text_to_image.generate_one(prompt="cat", api_key="key", base_url="https://example.test/v1", model="gpt-image-2.6-flare", size="auto", quality="auto", output_format="gif", output_compression=None, request_timeout=120, max_retries=3)
        self.assertEqual(post.call_count, 1)
        sleep.assert_not_called()

    def test_svg_is_rejected_for_edit(self):
        from types import SimpleNamespace
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            runtime = SimpleNamespace(api_key="key")
            job = SimpleNamespace(input_dir=Path(d), prompts=["cat"], model="gpt-image-2.6-flare", output_format="svg")
            with self.assertRaisesRegex(ValueError, "generation-only"):
                pipeline.validate(runtime, job)

    def test_config_selection_plan_reports_group_and_cost_without_request(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            configs = [
                {"group_name": "standard", "api_key": "key-a", "default_model": "gpt-image-2"},
                {"group_name": "token", "api_key": "key-b", "billing": "token", "default_model": "gpt-image-2.6-flare-t"},
            ]
            for index, config in enumerate(configs):
                path = root / f"{index}.json"
                path.write_text(json.dumps(config))
                argv = ["text_to_image.py", "--prompt", "cat", "--output-dir", str(root / "out"), "--user-config", str(path), "--plan-only"]
                output = io.StringIO()
                with mock.patch.object(sys, "argv", argv), mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(pipeline.requests, "post") as post, contextlib.redirect_stdout(output):
                    self.assertEqual(text_to_image.main(), 0)
                post.assert_not_called()
                self.assertIn(config["group_name"], output.getvalue())
                self.assertIn(config["default_model"], output.getvalue())
                self.assertEqual("按量付费" in output.getvalue(), index == 1)
                self.assertNotIn(config["api_key"], output.getvalue())


if __name__ == "__main__":
    unittest.main()
