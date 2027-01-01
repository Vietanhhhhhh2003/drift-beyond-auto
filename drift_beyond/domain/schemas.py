"""Schemas for input scripts and durable publishing checkpoints."""

import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class AudioSample(BaseModel):
    file: NonBlank
    label: NonBlank
    source: NonBlank


class Scene(BaseModel):
    model_config = ConfigDict(strict=True)

    narration: NonBlank
    query: NonBlank | None = None
    visual_query: NonBlank | None = None
    visual_queries: list[NonBlank] = Field(default_factory=list)
    context_visual_queries: list[NonBlank] = Field(default_factory=list)
    source_links: list[NonBlank] = Field(default_factory=list)
    media_type: Literal["video", "image"] = "video"
    audio_sample: AudioSample | None = None
    chapter: str = ""
    chapter_title: str = ""
    subtitle_text: str = ""
    is_outro: bool = False


class ShortClip(Scene):
    hook: NonBlank
    title: NonBlank


class Episode(BaseModel):
    model_config = ConfigDict(strict=True)

    title: NonBlank
    extended_runtime: bool = False
    series: Literal["", "the_last_light"] = ""
    scenes: list[Scene] = Field(min_length=1)
    short_clips: list[ShortClip] = Field(default_factory=list)
    voice: NonBlank = "en-US-AndrewNeural"
    rate: str = "-8%"
    description: str = ""
    source_links: list[NonBlank] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    ambient_volume: float = Field(default=0.14, ge=0, allow_inf_nan=False)
    burn_subtitles: bool = True
    burn_short_subtitles: bool = False
    mascot: bool = True
    include_outro: bool = True
    outro_query: NonBlank = "milky way night sky stars"
    outro_text: NonBlank = "Thank you for watching."
    short_hook: str = ""
    short_hook_2: str = ""
    thumbnail_query: str = ""
    thumbnail_text: str = ""
    thumbnail_subtitle: str = ""
    channel_name: str = "Drift Beyond"

    @model_validator(mode="after")
    def require_last_light_sources(self) -> "Episode":
        if self.series == "the_last_light" and (
            not self.extended_runtime or not self.source_links
            or any(not scene.source_links for scene in [*self.scenes, *self.short_clips])
        ):
            raise ValueError("The Last Light requires extended runtime and source links for its scenes and Shorts")
        return self


def validate_episode(data: Any, path: Path) -> None:
    try:
        Episode.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"Invalid episode script {path}: {exc}") from exc


def load_episode(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in episode script {path}: {exc}") from exc
    validate_episode(data, path)
    return data


class UploadSlot(BaseModel):
    model_config = ConfigDict(strict=True)

    phase: Literal["rendered", "uploading", "uploaded"] | None = None
    video_id: NonBlank | None = None
    rendered_files: dict[NonBlank, NonBlank] = Field(default_factory=dict)
    render_version: NonBlank | None = None
    attempt_id: NonBlank | None = None
    started_at: NonBlank | None = None

    @model_validator(mode="after")
    def check_receipt(self) -> "UploadSlot":
        if self.phase == "uploaded" and not self.video_id:
            raise ValueError("Missing uploaded video ID")
        return self


class PublishingConfig(BaseModel):
    model_config = ConfigDict(strict=True)

    privacy: Literal["private", "unlisted", "public"]
    scheduled: str | None = None
    publish_at: str | None = None
    playlist: str = ""


class PublishingCheckpoint(BaseModel):
    model_config = ConfigDict(strict=True)

    version: Literal[1]
    episode: NonBlank
    fingerprint: NonBlank
    completed: bool
    slots: dict[Literal["long", "short_1", "short_2", "short_3", "short_4", "short_5"], UploadSlot] = Field(min_length=1)
    config: PublishingConfig | None = None

    @model_validator(mode="after")
    def check_completion(self) -> "PublishingCheckpoint":
        if self.completed and any(entry.phase != "uploaded" for entry in self.slots.values()):
            raise ValueError("Completed journal has unfinished uploads")
        return self
