"""GUI Worker: the vision describer behind the brain tool screenshot_by_subagent."""

import base64
import io
import logging
import os
import time
from typing import Any

from pydantic import BaseModel

from ..llm.session import llm_session
from ..llm.base import LLMClient
from ..llm.schema import ContentPart, Message
from ..llm.json_extract import extract_json_object
from .capture import take_screenshot

logger = logging.getLogger(__name__)

_SCREEN_DESCRIPTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "description": {"type": "string"},
        "crop_bbox": {
            "type": ["array", "null"],
            "items": {"type": "integer"},
            "minItems": 4,
            "maxItems": 4,
        },
        "crop_label": {"type": ["string", "null"]},
    },
    "required": ["description"],
    "additionalProperties": False,
}


class ScreenDescription(BaseModel):
    """Result from describe_screen(): text analysis + optional crop."""

    description: str
    crop_path: str | None = None


class GUIWorker:
    """Single-shot screenshot describer using a vision-capable LLM.

    Each call is stateless: fresh system + user messages.
    """

    def __init__(
        self,
        client: LLMClient,
        describe_prompt: str,
        *,
        screenshot_max_width: int | None,
        screenshot_quality: int,
    ):
        self.client = client
        self.describe_prompt = describe_prompt
        self._screenshot_max_width = screenshot_max_width
        self._screenshot_quality = screenshot_quality

    @llm_session("gui_worker")
    def describe_screen(self, context: str, *, save_dir: str) -> ScreenDescription:
        """Take screenshot, analyze with context, optionally crop and save.

        The vision LLM receives a full-screen screenshot plus the context
        string from the caller. If the LLM identifies a region of interest
        it returns a crop_bbox; the region is then cropped from the original
        screenshot and saved as a JPEG file under save_dir.
        """
        screenshot = take_screenshot(
            max_width=self._screenshot_max_width,
            quality=self._screenshot_quality,
        )
        messages = [
            Message(role="system", content=self.describe_prompt),
            Message(role="user", content=[
                screenshot,
                ContentPart(type="text", text=context),
            ]),
        ]
        raw = self.client.chat(
            messages, response_schema=_SCREEN_DESCRIPTION_SCHEMA,
        )

        data = extract_json_object(raw)
        if data is None:
            # Fallback: treat raw text as description
            logger.warning("describe_screen parse failed: %s", raw[:200])
            return ScreenDescription(description=raw.strip())

        desc = data.get("description", raw.strip())
        crop_path: str | None = None
        crop_bbox = data.get("crop_bbox")
        if crop_bbox and len(crop_bbox) == 4 and screenshot.width and screenshot.height:
            crop_path = self._crop_and_save(
                screenshot, crop_bbox,
                label=data.get("crop_label", "crop"),
                save_dir=save_dir,
            )

        return ScreenDescription(description=desc, crop_path=crop_path)

    @staticmethod
    def _crop_and_save(
        screenshot: ContentPart,
        bbox: list[int],
        *,
        label: str | None,
        save_dir: str,
    ) -> str | None:
        """Crop a region from the screenshot and save as JPEG.

        Args:
            screenshot: The original screenshot ContentPart (base64 JPEG).
            bbox: Gemini normalized [ymin, xmin, ymax, xmax], 0-1000.
            label: Short filename label for the saved file.
            save_dir: Directory to save the crop.

        Returns:
            Absolute path to the saved JPEG, or None on failure.
        """
        from PIL import Image

        try:
            img_data = base64.b64decode(screenshot.data)
            img = Image.open(io.BytesIO(img_data))

            ymin, xmin, ymax, xmax = bbox
            w, h = img.size
            left = int(xmin / 1000 * w)
            top = int(ymin / 1000 * h)
            right = int(xmax / 1000 * w)
            bottom = int(ymax / 1000 * h)

            # Clamp to image bounds
            left = max(0, min(left, w))
            top = max(0, min(top, h))
            right = max(left + 1, min(right, w))
            bottom = max(top + 1, min(bottom, h))

            cropped = img.crop((left, top, right, bottom))
            if cropped.mode != "RGB":
                cropped = cropped.convert("RGB")

            safe_label = (label or "crop").replace("/", "_")[:32]
            os.makedirs(save_dir, exist_ok=True)

            ts = int(time.time())
            path = os.path.join(save_dir, f"crop_{ts}_{safe_label}.jpg")
            cropped.save(path, format="JPEG", quality=85)
            logger.info("Cropped screenshot saved: %s", path)
            return path
        except Exception:
            logger.warning("Failed to crop screenshot", exc_info=True)
            return None
