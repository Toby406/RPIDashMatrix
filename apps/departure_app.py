"""Departure screen: next matching Transitous departure + walk/run urgency."""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

from apps import base_app
from apis import db_api
from core import settings


class DepartureApp(base_app.BaseApp):
    def __init__(self):
        super().__init__()
        self.tracker = db_api.DepartureTracker()
        self.big_font = ImageFont.truetype(settings.font_path, 14)

        self.last_minutes = None
        self.last_status = None
        self.last_when = None
        self.last_error = None

    def update(self) -> bool:
        update = False
        if not settings.input.held:
            update = super().update()

        when, error, _ = self.tracker.snapshot()
        minutes = self.tracker.minutes_left()
        status = self.tracker.status()

        state = (minutes, status, when, error)
        if state != (self.last_minutes, self.last_status, self.last_when, self.last_error):
            self.last_minutes = minutes
            self.last_status = status
            self.last_when = when
            self.last_error = error
            update = True
        return update

    def _marker_x(self, minutes: int) -> int:
        """Slide the marker continuously across the green/yellow/red scale."""
        walk = max(1, settings.departure_walk_minutes)
        if minutes >= walk + 3:
            span = max(1, 20 - (walk + 3))
            ratio = min(1.0, (minutes - (walk + 3)) / span)
            marker = round(20 - 20 * ratio)
        elif minutes >= walk:
            ratio = (minutes - walk) / 3.0
            marker = round(42 - 21 * ratio)
        else:
            ratio = minutes / walk
            marker = round(63 - 20 * ratio)
        return max(3, min(60, marker))

    def generate(self) -> Image:
        frame = Image.new(
            "RGB",
            (settings.canvas_width, settings.canvas_height),
            settings.background_color,
        )
        canvas = ImageDraw.Draw(frame)

        # Line and destination.
        label = f"{settings.departure_line} {settings.departure_direction}"
        canvas.text((0, 0), label[:21], fill=settings.text_color, font=self.font)

        if self.last_minutes is None:
            canvas.text((0, 8), "No data", fill=settings.text_color, font=self.font)
            if self.last_error:
                canvas.text(
                    (0, 18),
                    str(self.last_error)[:20],
                    fill=settings.text_color,
                    font=self.font,
                )
        else:
            minutes = f"{self.last_minutes:02d}"
            canvas.text((0, 7), minutes, fill=settings.text_color, font=self.big_font)
            width = self.big_font.getlength(minutes)
            canvas.text((width + 2, 16), "min", fill=settings.text_color, font=self.font)

            # Green/yellow/red scale with a marker for the current urgency.
            y = 29
            canvas.rectangle((0, y, 20, y + 1), fill=(0, 255, 0))
            canvas.rectangle((21, y, 42, y + 1), fill=(255, 220, 0))
            canvas.rectangle((43, y, 63, y + 1), fill=(255, 0, 0))

            marker = self._marker_x(self.last_minutes)
            canvas.polygon(
                [(marker - 3, 24), (marker + 3, 24), (marker, 27)],
                fill=settings.text_color,
            )

        super().postprocessing(frame)

        if not settings.input.horizontal:
            rotated = Image.new(
                "RGB",
                (settings.canvas_width, settings.canvas_height),
                settings.background_color,
            )
            rotated.paste(frame.rotate(90, expand=True), (0, -settings.canvas_height))
            rotated.paste(frame.rotate(90, expand=True), (settings.canvas_height, 0))
            frame = rotated

        return frame
