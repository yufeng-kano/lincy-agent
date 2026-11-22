"""Tests for gui/worker.py: GUIWorker.describe_screen."""

import json
from pathlib import Path
from unittest.mock import patch

from lincy.gui.worker import GUIWorker
from lincy.llm.schema import ContentPart


class FakeWorkerClient:
    """LLM client that returns a canned response."""

    def __init__(self, response: str):
        self._response = response
        self.seen_messages = []

    def chat(self, messages, response_schema=None, temperature=None):
        self.seen_messages.append(messages)
        return self._response

    def chat_with_tools(self, messages, tools, temperature=None):
        raise NotImplementedError


def _make_fake_jpeg_b64() -> str:
    """Create a tiny valid JPEG image and return its base64 encoding."""
    import base64 as _b64
    import io as _io

    from PIL import Image as _Image

    img = _Image.new("RGB", (100, 50), color=(128, 128, 128))
    buf = _io.BytesIO()
    img.save(buf, format="JPEG", quality=50)
    return _b64.b64encode(buf.getvalue()).decode("ascii")


_FAKE_JPEG_B64 = _make_fake_jpeg_b64()


def _fake_screenshot(**kwargs):
    return ContentPart(type="image", media_type="image/jpeg", data=_FAKE_JPEG_B64, width=100, height=50)


def make_worker(client):
    return GUIWorker(
        client, "Analyze the screenshot.",
        screenshot_max_width=1000, screenshot_quality=70,
    )


@patch("lincy.gui.worker.take_screenshot", side_effect=_fake_screenshot)
class TestDescribeScreen:
    def test_returns_description(self, mock_ss, tmp_path: Path):
        client = FakeWorkerClient(json.dumps({"description": "I see a QR code on the right side"}))
        result = make_worker(client).describe_screen("Find the QR code", save_dir=str(tmp_path))
        assert result.description == "I see a QR code on the right side"
        assert result.crop_path is None
        [messages] = client.seen_messages
        assert messages[0].role == "system"
        assert messages[0].content == "Analyze the screenshot."
        assert [p.type for p in messages[1].content] == ["image", "text"]
        assert messages[1].content[1].text == "Find the QR code"
        mock_ss.assert_called_once_with(max_width=1000, quality=70)

    def test_with_crop_bbox(self, mock_ss, tmp_path: Path):
        client = FakeWorkerClient(json.dumps({
            "description": "QR code found at top-right",
            "crop_bbox": [100, 700, 300, 900],
            "crop_label": "qr-code",
        }))
        result = make_worker(client).describe_screen(
            "Find and crop the QR code", save_dir=str(tmp_path),
        )
        assert result.description == "QR code found at top-right"
        assert result.crop_path is not None
        assert "qr-code" in result.crop_path
        assert Path(result.crop_path).exists()

    def test_no_crop_bbox_means_no_file(self, mock_ss, tmp_path: Path):
        client = FakeWorkerClient(json.dumps({
            "description": "No QR code visible",
            "crop_bbox": None,
        }))
        result = make_worker(client).describe_screen("Find the QR code", save_dir=str(tmp_path))
        assert result.crop_path is None
        assert list(tmp_path.iterdir()) == []

    def test_bad_json_fallback(self, mock_ss, tmp_path: Path):
        client = FakeWorkerClient("This is just plain text")
        result = make_worker(client).describe_screen("What do you see?", save_dir=str(tmp_path))
        assert "plain text" in result.description
        assert result.crop_path is None
