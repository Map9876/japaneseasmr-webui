"""Download utilities — optimized for high-speed streaming."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin

import httpx

logger = logging.getLogger(__name__)

CHUNK_SIZE = 131072  # 128 KB — balance between syscalls and memory


def _find_nm3u8dl(*, auto_install: bool = True) -> str | None:
    """Find N_m3u8DL-RE binary: bundled first, then PATH, then auto-install.

    Args:
        auto_install: If True, auto-download N_m3u8DL-RE when not found.

    Returns:
        Path string to the binary, or None.
    """
    # 1) Check project-local bin/
    from .bootstrap import get_nm3u8dl_path
    bundled = get_nm3u8dl_path()
    if bundled.is_file():
        return str(bundled)

    # 2) Check system PATH
    system = shutil.which("N_m3u8DL-RE")
    if system:
        return system

    # 3) Auto-install
    if auto_install:
        from .bootstrap import ensure_nm3u8dl
        installed = ensure_nm3u8dl()
        if installed:
            return str(installed)

    return None


def _is_hls(url: str) -> bool:
    """Check if a URL points to an HLS playlist."""
    from urllib.parse import urlparse
    return urlparse(url).path.lower().endswith(".m3u8")


def sanitize_filename(name: str) -> str:
    """Remove illegal characters from a filename."""
    illegal = r'<>:"/\|?*'
    for ch in illegal:
        name = name.replace(ch, "_")
    return name.strip(". ")


def _build_headers(extra: dict | None = None) -> dict[str, str]:
    """Build browser-like headers matching the reference Rust project."""
    h = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64; rv:109.0) "
            "Gecko/20100101 Firefox/110.0"
        ),
        "Accept": (
            "audio/webm,audio/ogg,audio/wav,audio/*;q=0.9,"
            "application/ogg;q=0.7,video/*;q=0.6,*/*;q=0.5"
        ),
        "Accept-Language": "en-US,en;q=0.5",
        "Accept-Encoding": "identity",
        "Range": "bytes=0-",
        "Connection": "keep-alive",
        "Referer": "https://japaneseasmr.com/",
        "Sec-Fetch-Dest": "audio",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Site": "cross-site",
    }
    if extra:
        h.update(extra)
    return h


def _fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1048576:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1048576:.2f} MB"


def download_file(
    url: str,
    dest: str | Path,
    *,
    headers: dict | None = None,
    timeout: float = 120.0,
    desc: str = "",
) -> Path:
    """Stream-download a file with real-time speed display.

    Returns the path to the downloaded file.
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req_headers = _build_headers(headers)
    label = desc or dest.name

    try:
        with httpx.Client(headers=req_headers, follow_redirects=True, timeout=timeout, verify=False) as client:
            with client.stream("GET", url, headers=req_headers) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("content-length", 0))

                downloaded = 0
                t_start = time.monotonic()
                t_last = t_start

                with open(dest, "wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=CHUNK_SIZE):
                        f.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - t_last >= 0.4 or downloaded == total:
                            elapsed = now - t_start
                            speed = downloaded / elapsed if elapsed > 0 else 0
                            if total:
                                pct = downloaded * 100 / total
                                eta = (total - downloaded) / speed if speed > 0 else 0
                                print(
                                    f"\r  {label}: {pct:5.1f}%  "
                                    f"{_fmt_size(downloaded)}/{_fmt_size(total)}  "
                                    f"{_fmt_size(speed)}/s  ETA {eta:.0f}s",
                                    end="", flush=True,
                                )
                            else:
                                print(
                                    f"\r  {label}: {_fmt_size(downloaded)}  "
                                    f"{_fmt_size(speed)}/s",
                                    end="", flush=True,
                                )
                            t_last = now

    except httpx.HTTPError as e:
        logger.error("Download failed for %s: %s", url, e)
        if dest.exists():
            dest.unlink()
        raise

    elapsed = time.monotonic() - t_start
    speed = downloaded / elapsed if elapsed > 0 else 0
    print(f"\r  {label}: done  {_fmt_size(downloaded)}  {_fmt_size(speed)}/s  {elapsed:.1f}s   ")
    logger.info("Downloaded %s -> %s (%s, %s/s)", url, dest, _fmt_size(downloaded), _fmt_size(speed))
    return dest


def _parse_m3u8(m3u8_url: str, *, headers: dict | None = None) -> list[str]:
    """Fetch and parse an m3u8 playlist, return list of absolute .ts URLs."""
    req_headers = _build_headers(headers)
    with httpx.Client(headers=req_headers, follow_redirects=True, timeout=30, verify=False) as c:
        resp = c.get(m3u8_url)
        resp.raise_for_status()

    base = m3u8_url.rsplit("/", 1)[0] + "/"
    segments: list[str] = []
    for line in resp.text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            segments.append(urljoin(base, line))
    return segments


def _download_segment(idx: int, url: str, seg_dir: Path, headers: dict) -> tuple[int, int, bool]:
    """Download a single .ts segment to seg_dir. Returns (idx, bytes, ok)."""
    dest = seg_dir / f"seg_{idx:05d}.ts"
    try:
        with httpx.Client(headers=headers, follow_redirects=True, timeout=30, verify=False) as c:
            r = c.get(url)
            r.raise_for_status()
            dest.write_bytes(r.content)
        return (idx, len(r.content), True)
    except Exception as e:
        logger.debug("Segment %d failed: %s", idx, e)
        return (idx, 0, False)


def _worker_batch(worker_id: int, assignments: list[tuple[int, str]], seg_dir: Path,
                  headers: dict, progress: dict) -> int:
    """Worker: download a batch of segments with one persistent httpx Client."""
    total_bytes = 0
    with httpx.Client(headers=headers, follow_redirects=True, timeout=30,
                      verify=False, http2=False,
                      limits=httpx.Limits(max_connections=1, max_keepalive_connections=1)) as client:
        for idx, url in assignments:
            try:
                r = client.get(url)
                r.raise_for_status()
                dest = seg_dir / f"seg_{idx:05d}.ts"
                dest.write_bytes(r.content)
                total_bytes += len(r.content)
                progress["bytes"] += len(r.content)
                progress["done"] += 1
            except Exception as e:
                logger.debug("Worker %d segment %d failed: %s", worker_id, idx, e)
                progress["done"] += 1
    return total_bytes


def download_hls(
    m3u8_url: str,
    dest: str | Path,
    *,
    headers: dict | None = None,
    timeout: float = 600.0,
    workers: int = 16,
) -> Path:
    """Download an HLS stream. Uses N_m3u8DL-RE if available (~5 MB/s), else Python fallback."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    nm3u8dl = _find_nm3u8dl(auto_install=True)
    if nm3u8dl:
        return _download_hls_nm3u8dl(nm3u8dl, m3u8_url, dest, headers=headers, workers=workers)

    logger.info("N_m3u8DL-RE not available, using Python fallback")
    print("  N_m3u8DL-RE not available, using Python fallback (slower)...")
    return _download_hls_python(m3u8_url, dest, headers=headers, workers=workers)


def _download_hls_nm3u8dl(
    bin_path: str,
    m3u8_url: str,
    dest: Path,
    *,
    headers: dict | None = None,
    workers: int = 16,
) -> Path:
    """Download HLS via N_m3u8DL-RE subprocess (~5 MB/s with 16 threads)."""
    tmp_dir = dest.parent / f".hls_tmp_{dest.stem}"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        bin_path, m3u8_url,
        "--tmp-dir", str(tmp_dir),
        "--save-dir", str(dest.parent),
        "--save-name", dest.stem,
        "--thread-count", str(workers),
        "--force-ansi-console",
    ]
    # Pass Referer and User-Agent headers if provided
    default_headers = _build_headers(headers)
    for key in ("Referer", "User-Agent"):
        if key in default_headers:
            cmd.extend(["-H", f"{key}: {default_headers[key]}"])

    logger.info("Running N_m3u8DL-RE: %s", " ".join(cmd))
    print(f"  [N_m3u8DL-RE] Downloading HLS stream ({workers} threads)...")

    t_start = time.monotonic()
    # Set DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 to avoid libicu dependency
    env = {**os.environ, "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1"}
    try:
        result = subprocess.run(cmd, capture_output=False, text=True, timeout=7200, env=env)
    except subprocess.TimeoutExpired:
        logger.error("N_m3u8DL-RE timed out")
        raise
    except FileNotFoundError:
        logger.error("N_m3u8DL-RE binary not found: %s", bin_path)
        raise
    finally:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)

    elapsed = time.monotonic() - t_start
    if result.returncode != 0:
        raise RuntimeError(f"N_m3u8DL-RE failed (rc={result.returncode})")

    # N_m3u8DL-RE may output .mp4 or .ts — find the actual file
    for ext in (".mp4", ".ts", ".m4a", ".mkv", ""):
        candidate = dest.with_suffix(ext) if ext else dest
        if candidate.is_file():
            if ext and ext != dest.suffix:
                shutil.move(str(candidate), str(dest))
            size = dest.stat().st_size
            speed = size / elapsed / 1048576 if elapsed > 0 else 0
            print(f"  Done: {_fmt_size(size)} in {elapsed:.1f}s = {speed:.2f} MB/s -> {dest.name}")
            return dest

    raise RuntimeError(f"N_m3u8DL-RE completed but output file not found: {dest}")


def _download_hls_python(
    m3u8_url: str,
    dest: Path,
    *,
    headers: dict | None = None,
    workers: int = 16,
) -> Path:
    """Fallback: Python parallel segment download + ffmpeg merge."""
    req_headers = _build_headers(headers)

    # 1) Parse playlist
    print(f"  Parsing m3u8 playlist...")
    segments = _parse_m3u8(m3u8_url, headers=headers)
    total = len(segments)
    if total == 0:
        raise RuntimeError("Empty m3u8 playlist")
    print(f"  {total} segments, {workers} parallel workers (persistent connections)...")

    # 2) Split segments across workers (round-robin)
    seg_dir = dest.parent / f".hls_tmp_{id(dest)}"
    seg_dir.mkdir(parents=True, exist_ok=True)

    try:
        batches: list[list[tuple[int, str]]] = [[] for _ in range(workers)]
        for i, url in enumerate(segments):
            batches[i % workers].append((i, url))

        # Shared progress counter
        progress = {"done": 0, "bytes": 0}
        import threading
        progress_lock = threading.Lock()

        t_start = time.monotonic()
        t_last = t_start

        def _tracked_worker(wid, batch):
            _worker_batch(wid, batch, seg_dir, req_headers, progress)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_tracked_worker, wid, batch)
                for wid, batch in enumerate(batches)
            ]
            # Monitor progress
            while any(f.running() for f in futures):
                time.sleep(0.5)
                with progress_lock:
                    d = progress["done"]
                    b = progress["bytes"]
                now = time.monotonic()
                if now - t_last >= 0.5 or d >= total:
                    elapsed = now - t_start
                    speed = b / elapsed / 1048576 if elapsed > 0 else 0
                    pct = d * 100 / total
                    eta = (total - d) / (d / elapsed) if d > 1 and elapsed > 0 else 0
                    print(
                        f"\r  Segments: {d}/{total} ({pct:5.1f}%)  "
                        f"{_fmt_size(b)}  {speed:.2f} MB/s  ETA {eta:.0f}s",
                        end="", flush=True,
                    )
                    t_last = now
            # Wait for all
            for f in futures:
                f.result()

        done = progress["done"]
        bytes_done = progress["bytes"]
        dl_elapsed = time.monotonic() - t_start
        dl_speed = bytes_done / dl_elapsed / 1048576 if dl_elapsed > 0 else 0
        print(f"\r  Downloaded: {done}/{total} segments, {_fmt_size(bytes_done)} in {dl_elapsed:.1f}s = {dl_speed:.2f} MB/s   ")

        # 3) Merge segments -> final audio file
        print(f"  Merging with ffmpeg...")
        concat_file = seg_dir / "concat.txt"
        with open(concat_file, "w") as f:
            for i in range(total):
                seg_path = seg_dir / f"seg_{i:05d}.ts"
                if seg_path.exists():
                    f.write(f"file '{seg_path}'\n")

        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-c", "copy", "-bsf:a", "aac_adtstoasc",
            str(dest),
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True)

    finally:
        if seg_dir.exists():
            shutil.rmtree(seg_dir, ignore_errors=True)

    total_elapsed = time.monotonic() - t_start
    size = dest.stat().st_size
    total_speed = size / total_elapsed / 1048576 if total_elapsed > 0 else 0
    print(f"  Done: {_fmt_size(size)} in {total_elapsed:.1f}s = {total_speed:.2f} MB/s -> {dest.name}")
    logger.info("HLS %s -> %s (%s, avg %s/s)", m3u8_url, dest, _fmt_size(size), _fmt_size(int(total_speed * 1048576)))
    return dest


def download_audio(
    url: str,
    dest: str | Path,
    *,
    headers: dict | None = None,
    timeout: float = 120.0,
    desc: str = "",
) -> Path:
    """Download audio: auto-detect HLS (.m3u8) vs direct file."""
    if _is_hls(url):
        print(f"  {desc}: HLS stream, parallel download...")
        return download_hls(url, dest, headers=headers, timeout=timeout)
    return download_file(url, dest, headers=headers, timeout=timeout, desc=desc)


def download_audio_files(
    audio_urls: list[str],
    output_dir: str | Path,
    prefix: str = "audio",
    *,
    headers: dict | None = None,
) -> list[Path]:
    """Download multiple audio files (HLS or direct) sequentially.

    Returns list of downloaded file paths.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []

    for i, url in enumerate(audio_urls):
        if _is_hls(url):
            ext = ".m4a"
        elif ".mp3" in url:
            ext = ".mp3"
        else:
            ext = ".m4a"
        dest = output_dir / f"{prefix}.{i}{ext}"
        desc = f"Audio {i+1}/{len(audio_urls)}"
        try:
            path = download_audio(url, dest, headers=headers, desc=desc)
            paths.append(path)
        except Exception as exc:
            logger.warning("Download failed for audio %d: %s", i + 1, exc)

    if len(paths) < len(audio_urls):
        logger.warning("%d/%d download(s) failed", len(audio_urls) - len(paths), len(audio_urls))

    return paths


def download_image(
    url: str,
    dest: str | Path,
    *,
    headers: dict | None = None,
) -> Path:
    """Download cover image."""
    return download_file(url, dest, headers=headers, desc="Cover image")


def merge_audio_image_to_video(
    audio_path: str | Path,
    image_path: str | Path,
    output_path: str | Path,
) -> Path:
    """Merge audio + image into an mp4 video using ffmpeg."""
    audio_path = Path(audio_path)
    image_path = Path(image_path)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        "ffmpeg", "-y",
        "-i", str(audio_path),
        "-framerate", "1", "-loop", "1", "-i", str(image_path),
        "-map", "0:a", "-map", "1:v",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
        "-c:a", "copy", "-pix_fmt", "yuv420p", "-shortest",
        str(output_path),
    ]

    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except FileNotFoundError:
        raise
    except subprocess.CalledProcessError as e:
        logger.error("ffmpeg failed (rc=%d): %s", e.returncode, e.stderr)
        raise RuntimeError(f"ffmpeg failed: {e.stderr}") from e

    logger.info("Rendered video: %s", output_path)
    return output_path


def render_videos(
    audio_urls: list[str],
    image_url: Optional[str],
    output_dir: str | Path,
    title: str,
    *,
    referrer: str = "",
) -> list[Path]:
    """Full pipeline: download audio + image, render videos, cleanup temps."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    clean_title = sanitize_filename(title)
    headers = {"referer": referrer} if referrer else None

    with tempfile.TemporaryDirectory(prefix="japanese-asmr-") as tmp:
        tmp_dir = Path(tmp)

        audio_paths = download_audio_files(audio_urls, tmp_dir, prefix="audio", headers=headers)
        if not audio_paths:
            logger.error("No audio files downloaded, aborting.")
            return []

        image_path = tmp_dir / "cover.jpg"
        if image_url:
            try:
                download_image(image_url, image_path, headers=headers)
            except Exception as e:
                logger.warning("Failed to download cover image: %s", e)
                image_path = None
        else:
            image_path = None

        video_paths: list[Path] = []
        for i, ap in enumerate(audio_paths):
            out = output_dir / f"{clean_title}.{i+1}.mp4"
            if image_path:
                merge_audio_image_to_video(ap, image_path, out)
            else:
                out = out.with_suffix(ap.suffix)
                shutil.copy2(ap, out)
            video_paths.append(out)

    return video_paths
