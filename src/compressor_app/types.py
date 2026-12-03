"""Types for the request options, as the API defines them.

These are plain ``TypedDict``s: at runtime every value is an ordinary ``dict``
with the API's own field names. Two keys, ``async`` and ``class``, are Python
keywords, so the dicts that hold them are declared with the functional
``TypedDict`` syntax.
"""

from __future__ import annotations

from typing import Dict, Literal, TypedDict

CompressionLevel = Literal["medium", "high", "ultra"]
FileType = Literal["image", "video", "audio", "document", "webfile", "archive", "app", "ebook"]
JobStatus = Literal["enqueued", "processing", "completed", "failed"]

ImageFormat = Literal["jpeg", "png", "webp", "avif"]
ImageResizeMode = Literal["auto", "cover", "contain"]
ImageGravity = Literal[
    "center",
    "top-left",
    "top",
    "top-right",
    "right",
    "bottom-right",
    "bottom",
    "bottom-left",
    "left",
]
VideoFormat = Literal["mp4", "webm"]
VideoCodec = Literal["h264", "av1", "vp8", "vp9"]
VideoResizeMode = Literal["auto", "cover", "contain", "exact"]
AudioFormat = Literal["mp3", "opus"]
DocumentFormat = Literal["pdf"]
StorageClass = Literal[
    "standard",
    "reduced-redundancy",
    "standard-ia",
    "onezone-ia",
    "intelligent-tiering",
    "glacier",
    "deep-archive",
]


class ImageResize(TypedDict, total=False):
    """Resize an image. At least one of ``width`` and ``height`` is required."""

    mode: ImageResizeMode
    width: int
    height: int
    gravity: ImageGravity
    background: str


class ImageOutput(TypedDict, total=False):
    format: ImageFormat


class ImageOptions(TypedDict, total=False):
    compression: CompressionLevel
    resize: ImageResize
    output: ImageOutput


class VideoResize(TypedDict, total=False):
    """Resize a video. At least one of ``width`` and ``height`` is required."""

    mode: VideoResizeMode
    width: int
    height: int
    background: str
    upscale: bool


class VideoOutput(TypedDict, total=False):
    format: VideoFormat
    codec: VideoCodec


class VideoOptions(TypedDict, total=False):
    compression: CompressionLevel
    resize: VideoResize
    output: VideoOutput


class AudioOutput(TypedDict, total=False):
    format: AudioFormat


class AudioOptions(TypedDict, total=False):
    compression: CompressionLevel
    output: AudioOutput


class DocumentOutput(TypedDict, total=False):
    format: DocumentFormat


class DocumentOptions(TypedDict, total=False):
    compression: CompressionLevel
    output: DocumentOutput


class Webhook(TypedDict):
    """Where to send the result. A request with a webhook is always asynchronous."""

    url: str


class _StoreRequired(TypedDict):
    id: str
    bucket: str


_StoreOptional = TypedDict(
    "_StoreOptional",
    {
        "path": str,
        "region": str,
        "acl": str,
        "class": StorageClass,
        "headers": Dict[str, str],
        "metadata": Dict[str, str],
        "tags": Dict[str, str],
    },
    total=False,
)


class Store(_StoreRequired, _StoreOptional):
    """Write the result to your own storage through a storage connector.

    ``id`` and ``bucket`` are required. The other keys are ``path``,
    ``region``, ``acl``, ``class``, ``headers``, ``metadata`` and ``tags``.
    """


ProcessingOptions = TypedDict(
    "ProcessingOptions",
    {
        "image": ImageOptions,
        "video": VideoOptions,
        "audio": AudioOptions,
        "document": DocumentOptions,
        "store": Store,
        "webhook": Webhook,
        "async": bool,
    },
    total=False,
)
"""What to do with the file. Every key is optional. Used by ``upload``."""


class FetchOptions(ProcessingOptions, total=False):
    """The options of ``fetch``: ``ProcessingOptions`` plus ``headers``.

    ``headers`` are sent to the origin when the API downloads the file.
    """

    headers: Dict[str, str]


class FieldError(TypedDict):
    """One entry of ``ValidationError.errors``."""

    field: str
    message: str


__all__ = [
    "AudioFormat",
    "AudioOptions",
    "AudioOutput",
    "CompressionLevel",
    "DocumentFormat",
    "DocumentOptions",
    "DocumentOutput",
    "FetchOptions",
    "FieldError",
    "FileType",
    "ImageFormat",
    "ImageGravity",
    "ImageOptions",
    "ImageOutput",
    "ImageResize",
    "ImageResizeMode",
    "JobStatus",
    "ProcessingOptions",
    "StorageClass",
    "Store",
    "VideoCodec",
    "VideoFormat",
    "VideoOptions",
    "VideoOutput",
    "VideoResize",
    "VideoResizeMode",
    "Webhook",
]
