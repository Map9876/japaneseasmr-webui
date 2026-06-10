"""Custom exceptions for japanese_asmr."""


class JapaneseAsmrError(Exception):
    """Base exception."""


class PageParseError(JapaneseAsmrError):
    """Failed to parse the page."""


class AudioNotFoundError(JapaneseAsmrError):
    """No audio sources found on the page."""


class DownloadError(JapaneseAsmrError):
    """Failed to download a resource."""


class FFmpegNotFoundError(JapaneseAsmrError):
    """ffmpeg is not installed or not on PATH."""
