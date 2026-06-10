"""CLI for japanese-asmr-parser."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys

import click

from .parser import AsmrPage, parse_page, _time_to_seconds
from .downloader import render_videos, download_file, download_audio_files, sanitize_filename

logger = logging.getLogger("japanese_asmr")


def _save_meta(audio_path, page: AsmrPage) -> None:
    """Save .meta.json alongside the audio file for app.py to read."""
    import json as _json
    from pathlib import Path
    meta_path = Path(audio_path).parent / f"{Path(audio_path).stem}.meta.json"
    meta = {
        "rj_number": page.rj_number or "",
        "title": page.title,
        "cv": page.cv,
        "url": page.url,
        "audio_urls": page.audio_urls,
        "image_url": page.image_url or "",
        "chapters": [
            {"title": ch.title, "start_time": ch.start_time, "start_seconds": ch.start_seconds}
            for ch in page.chapters
        ],
        "description": page.description[:4000] if page.description else "",
    }
    meta_path.write_text(_json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info(f"Saved metadata to {meta_path}")


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


@click.group()
@click.option("-v", "--verbose", is_flag=True, help="Enable debug logging.")
def cli(verbose: bool) -> None:
    """japanese-asmr-parser: Extract RJ numbers & download audio from japaneseasmr.com."""
    _setup_logging(verbose)


@cli.command("setup")
@click.option("--force", is_flag=True, help="Force re-download even if already installed.")
def setup(force: bool) -> None:
    """Download and install the N_m3u8DL-RE binary for high-speed HLS downloads."""
    from .bootstrap import ensure_nm3u8dl, get_nm3u8dl_path, _is_supported_platform
    import platform

    print(f"Platform: {platform.system()}/{platform.machine()}")
    print(f"Install dir: {get_nm3u8dl_path().parent}")

    if not _is_supported_platform():
        print(f"\nNo prebuilt N_m3u8DL-RE binary for {platform.system()}/{platform.machine()}.")
        print("HLS downloads will use Python fallback. You can manually place the binary in the bin/ directory.")
        sys.exit(1)

    result = ensure_nm3u8dl(force=force)
    if result:
        print(f"\nN_m3u8DL-RE is ready: {result}")
    else:
        print("\nInstallation failed. HLS downloads will use Python fallback.")
        sys.exit(1)


@cli.command()
@click.argument("url")
@click.option("-o", "--output", default="./downloads", help="Output directory.")
@click.option("--no-video", is_flag=True, help="Download audio only, skip video rendering.")
@click.option("--split", "do_split", is_flag=True, help="Split into chapter MP3s after download.")
@click.option("--image-only", is_flag=True, help="Download cover image only.")
def download(url: str, output: str, no_video: bool, do_split: bool, image_only: bool) -> None:
    """Download audio (and optionally render video) from a japaneseasmr.com page."""
    page = parse_page(url)
    click.echo(click.style(f"Title: {page.title}", bold=True))
    if page.rj_number:
        click.echo(f"RJ Number: {click.style(page.rj_number, fg='cyan')}")
    click.echo(f"Audio files: {len(page.audio_urls)}")
    if page.chapters:
        click.echo(f"Chapters: {len(page.chapters)}")
    if page.image_url:
        click.echo(f"Cover image: {page.image_url}")
    click.echo()

    if image_only:
        if not page.image_url:
            click.echo("No cover image found.", err=True)
            sys.exit(1)
        dest = f"{output}/{sanitize_filename(page.title)}.jpg"
        click.echo(f"Downloading cover image -> {dest}")
        download_file(page.image_url, dest)
        click.echo("Done.")
        return

    if no_video or do_split:
        # Use RJ number as prefix if available, otherwise title
        if page.rj_number:
            prefix = page.rj_number
        else:
            prefix = sanitize_filename(page.title)
        # Download audio only
        paths = download_audio_files(page.audio_urls, output, prefix=prefix)
        click.echo(f"\nDownloaded {len(paths)} audio file(s) to {output}/")

        if do_split and page.chapters and paths:
            # Split the first (main) audio file by chapters
            main_audio = paths[0]
            if page.rj_number:
                split_dir = os.path.join(output, f"{page.rj_number}_{sanitize_filename(page.title)}")
            else:
                split_dir = os.path.join(output, sanitize_filename(page.title))
            click.echo(f"\nSplitting by {len(page.chapters)} chapters...")
            output_files = split_by_chapters(main_audio, page.chapters, split_dir)
            click.echo(f"Split into {len(output_files)} file(s) in {split_dir}/")

        # Save .meta.json alongside the audio file so app.py can read it
        if paths:
            _save_meta(paths[0], page)
        return

    # Full pipeline: download + render video
    click.echo("Downloading and rendering videos...")
    video_paths = render_videos(
        page.audio_urls,
        page.image_url,
        output_dir=output,
        title=page.title,
        referrer=url,
    )
    click.echo(f"\nDone! {len(video_paths)} video(s) saved to {output}/")


@cli.command()
@click.argument("url")
def info(url: str) -> None:
    """Parse a page and print extracted metadata (no download)."""
    page = parse_page(url)
    click.echo(click.style(page.title, bold=True))
    click.echo(f"URL:        {page.url}")
    if page.rj_number:
        click.echo(f"RJ Number:  {click.style(page.rj_number, fg='cyan')}")
    else:
        click.echo("RJ Number:  (not found)")
    click.echo(f"Audio URLs: {len(page.audio_urls)}")
    for i, a in enumerate(page.audio_urls):
        click.echo(f"  [{i+1}] {a}")
    if page.image_url:
        click.echo(f"Cover:      {page.image_url}")
    if page.chapters:
        click.echo(f"Chapters:   {len(page.chapters)}")
        for ch in page.chapters:
            dur = ""
            idx = page.chapters.index(ch)
            if idx + 1 < len(page.chapters):
                dur_sec = page.chapters[idx + 1].start_seconds - ch.start_seconds
            else:
                dur = " (until end)"
            if not dur:
                m, s = divmod(int(dur_sec), 60)
                dur = f" ({m}:{s:02d})"
            click.echo(f"  {click.style(ch.start_time, fg='green')}  {ch.title}{dur}")
    if page.description:
        click.echo(f"Description: {page.description[:200]}...")


@cli.command()
@click.argument("url")
def rj(url: str) -> None:
    """Extract and print only the RJ number from a page."""
    page = parse_page(url)
    if page.rj_number:
        click.echo(page.rj_number)
    else:
        click.echo("No RJ number found.", err=True)
        sys.exit(1)


def split_by_chapters(input_file: str, chapters: list, output_dir: str) -> list[str]:
    """Split an audio file into MP3 segments by chapters using ffmpeg.

    Args:
        input_file: Path to the input audio file (m4a/mp3/etc.)
        chapters: List of Chapter objects with start_seconds and title
        output_dir: Output directory for split files

    Returns:
        List of output file paths
    """
    from .parser import Chapter

    os.makedirs(output_dir, exist_ok=True)
    output_files: list[str] = []

    # Always output as MP3 (high quality VBR)
    out_ext = ".mp3"

    # Get total duration from ffprobe
    total_duration = None
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", input_file],
            capture_output=True, text=True, timeout=10,
        )
        total_duration = float(probe.stdout.strip())
    except Exception:
        pass

    for i, ch in enumerate(chapters):
        start = ch.start_seconds
        # Duration: until next chapter start, or until end of file
        if i + 1 < len(chapters):
            duration = chapters[i + 1].start_seconds - start
        elif total_duration:
            duration = total_duration - start
        else:
            duration = None  # let ffmpeg figure it out

        # Sanitize title for filename
        safe_title = sanitize_filename(ch.title) or f"track_{i:02d}"
        filename = f"{safe_title}{out_ext}"
        filepath = os.path.join(output_dir, filename)

        dur_str = f"{int(duration // 60)}:{int(duration % 60):02d}" if duration else "end"
        click.echo(f"  [{i+1}/{len(chapters)}] {ch.start_time} +{dur_str} -> {filename}")

        cmd = [
            "ffmpeg", "-y",
            "-i", input_file,
            "-ss", str(start),
        ]
        if duration is not None:
            cmd.extend(["-t", str(duration)])
        cmd.extend([
            "-acodec", "libmp3lame", "-q:a", "2",  # VBR ~190kbps, high quality
            "-avoid_negative_ts", "make_zero",
            filepath,
        ])

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if result.returncode == 0 and os.path.exists(filepath) and os.path.getsize(filepath) > 0:
                output_files.append(filepath)
            else:
                click.echo(f"    Failed: {result.stderr[:100]}", err=True)
        except Exception as e:
            click.echo(f"    Error: {e}", err=True)

    return output_files


@cli.command()
@click.argument("input_file")
@click.argument("url")
@click.option("-o", "--output", default=None, help="Output directory (default: same as input file).")
def split(input_file: str, url: str, output: str) -> None:
    """Split an already-downloaded audio file by chapters from a page URL."""
    page = parse_page(url)
    if not page.chapters:
        click.echo("No chapters found on this page.", err=True)
        sys.exit(1)

    click.echo(f"Title: {page.title}")
    click.echo(f"Chapters: {len(page.chapters)}")

    out_dir = output or os.path.join(os.path.dirname(input_file) or ".", sanitize_filename(page.title))
    output_files = split_by_chapters(input_file, page.chapters, out_dir)
    _save_meta(input_file, page)
    click.echo(f"\nSplit into {len(output_files)} file(s) in {out_dir}/")


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
