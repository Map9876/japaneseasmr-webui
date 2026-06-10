"""Auto-download and manage the N_m3u8DL-RE binary for HLS high-speed downloads."""

from __future__ import annotations

import logging
import os
import platform
import shutil
import stat
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Optional
from urllib.request import urlretrieve, urlopen
from urllib.error import URLError

logger = logging.getLogger(__name__)

# GitHub release info
_NM3U8DL_GITHUB = "https://github.com/nilaoda/N_m3u8DL-RE"
_LATEST_RELEASE_API = "https://api.github.com/repos/nilaoda/N_m3u8DL-RE/releases/latest"
_VERSION_FILE = "bin/.nm3u8dl-version"

# Platform → asset name pattern mapping
# Key: (os_name, machine), Value: substring to match in asset name
_PLATFORM_PATTERNS: dict[tuple[str, str], str] = {
    # Linux
    ("Linux", "x86_64"):    "linux-x64",
    ("Linux", "amd64"):     "linux-x64",
    ("Linux", "aarch64"):   "linux-arm64",
    ("Linux", "arm64"):     "linux-arm64",
    # macOS
    ("Darwin", "x86_64"):   "osx-x64",
    ("Darwin", "arm64"):    "osx-arm64",
    ("Darwin", "aarch64"):  "osx-arm64",
    # Windows
    ("Windows", "AMD64"):   "win-x64",
    ("Windows", "x86_64"):  "win-x64",
    ("Windows", "x64"):     "win-x64",
    ("Windows", "ARM64"):   "win-arm64",
}


def get_bin_dir() -> Path:
    """Return the project-local bin directory for storing binaries."""
    return Path(__file__).resolve().parent.parent.parent / "bin"


def get_nm3u8dl_path() -> Path:
    """Return the expected path for the N_m3u8DL-RE binary."""
    d = get_bin_dir()
    if platform.system() == "Windows":
        return d / "N_m3u8DL-RE.exe"
    return d / "N_m3u8DL-RE"


def _get_platform_key() -> tuple[str, str]:
    """Get the current (os_name, machine) tuple."""
    return (platform.system(), platform.machine())


def _get_asset_pattern() -> Optional[str]:
    """Return the asset name substring for the current platform."""
    key = _get_platform_key()
    return _PLATFORM_PATTERNS.get(key)


def _is_supported_platform() -> bool:
    """Check if the current platform has a prebuilt binary available."""
    return _get_asset_pattern() is not None


def _fetch_latest_release_assets() -> list[dict]:
    """Fetch the list of assets from the latest GitHub release."""
    import json
    try:
        resp = urlopen(_LATEST_RELEASE_API, timeout=15)
        data = json.loads(resp.read().decode())
        return data.get("assets", [])
    except (URLError, OSError, KeyError, ValueError) as e:
        logger.warning("Failed to fetch release info from GitHub: %s", e)
        return []


def _find_download_url(assets: list[dict]) -> Optional[str]:
    """Find the correct download URL for the current platform."""
    pattern = _get_asset_pattern()
    if not pattern:
        return None
    for asset in assets:
        name = asset.get("name", "")
        browser_url = asset.get("browser_download_url", "")
        if pattern.lower() in name.lower():
            return browser_url
    return None


def _download_and_extract(url: str, dest_dir: Path, dest_bin: Path) -> Path:
    """Download the release archive and extract the binary."""
    dest_dir.mkdir(parents=True, exist_ok=True)

    print(f"  Downloading N_m3u8DL-RE from: {url}")
    logger.info("Downloading N_m3u8DL-RE from %s", url)

    with tempfile.TemporaryDirectory(prefix="nm3u8dl-") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "nm3u8dl_release"

        # Download with progress
        def _report(block_num: int, block_size: int, total_size: int):
            downloaded = block_num * block_size
            if total_size > 0:
                pct = downloaded * 100 / total_size
                mb = downloaded / 1048576
                total_mb = total_size / 1048576
                print(f"\r  Downloading: {mb:.1f}/{total_mb:.1f} MB ({pct:.0f}%)", end="", flush=True)

        urlretrieve(url, archive, reporthook=_report)
        print()  # newline after progress

        # Extract based on file type
        extracted_name: Optional[Path] = None
        if tarfile.is_tarfile(archive):
            with tarfile.open(archive) as tf:
                tf.extractall(tmp_path)
                # Find the binary in extracted files
                for member in tf.getmembers():
                    p = Path(member.name)
                    basename = p.name
                    # Match the binary name (N_m3u8DL-RE or N_m3u8DL-RE.exe)
                    if "nm3u8dl" in basename.lower() and (
                        basename.endswith(".exe") or not basename.endswith(".txt")
                    ):
                        extracted_name = tmp_path / basename
                        break
        elif zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(tmp_path)
                for name in zf.namelist():
                    p = Path(name)
                    basename = p.name
                    if "nm3u8dl" in basename.lower() and (
                        basename.endswith(".exe") or not basename.endswith(".txt")
                    ):
                        extracted_name = tmp_path / basename
                        break

        if extracted_name is None or not extracted_name.is_file():
            raise RuntimeError(
                f"Could not find N_m3u8DL-RE binary in archive. "
                f"Platform: {platform.system()}/{platform.machine()}"
            )

        # Move to destination
        shutil.move(str(extracted_name), str(dest_bin))
        # Make executable (Unix)
        if platform.system() != "Windows":
            dest_bin.chmod(dest_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    logger.info("N_m3u8DL-RE installed to %s", dest_bin)
    return dest_bin


def _save_version(tag: str) -> None:
    """Save the installed version to a marker file."""
    version_file = get_bin_dir() / _VERSION_FILE
    get_bin_dir().mkdir(parents=True, exist_ok=True)
    version_file.write_text(tag.strip())


def _get_installed_version() -> Optional[str]:
    """Read the installed version from the marker file."""
    version_file = get_bin_dir() / _VERSION_FILE
    if version_file.is_file():
        return version_file.read_text().strip()
    return None


def _get_latest_tag(assets: list[dict]) -> Optional[str]:
    """Extract the tag from the latest release assets response."""
    # Re-fetch to get the tag
    import json
    try:
        resp = urlopen(_LATEST_RELEASE_API, timeout=15)
        data = json.loads(resp.read().decode())
        return data.get("tag_name")
    except (URLError, OSError):
        return None


def ensure_nm3u8dl(*, force: bool = False) -> Optional[Path]:
    """Ensure N_m3u8DL-RE is available. Download if missing.

    Args:
        force: Force re-download even if already installed.

    Returns:
        Path to the binary, or None if installation fails.
    """
    dest_bin = get_nm3u8dl_path()

    # Already installed and not forced?
    if dest_bin.is_file() and not force:
        logger.debug("N_m3u8DL-RE already installed: %s", dest_bin)
        return dest_bin

    # Check platform support
    if not _is_supported_platform():
        logger.warning(
            "N_m3u8DL-RE: No prebuilt binary for %s/%s. "
            "HLS downloads will use Python fallback.",
            platform.system(), platform.machine(),
        )
        print(
            f"  [Warning] N_m3u8DL-RE does not have a prebuilt binary for "
            f"{platform.system()}/{platform.machine()}. "
            f"HLS downloads will use Python fallback (slower)."
        )
        return None

    # Fetch release info
    print("  Checking for N_m3u8DL-RE update...")
    assets = _fetch_latest_release_assets()
    if not assets:
        print("  [Warning] Could not fetch N_m3u8DL-RE release info. Using Python fallback.")
        return None

    download_url = _find_download_url(assets)
    if not download_url:
        print(
            f"  [Warning] N_m3u8DL-RE asset not found for "
            f"{platform.system()}/{platform.machine()}. Using Python fallback."
        )
        return None

    # Download and extract
    try:
        _download_and_extract(download_url, get_bin_dir(), dest_bin)
        tag = _get_latest_tag(assets)
        if tag:
            _save_version(tag)
        print(f"  N_m3u8DL-RE installed successfully: {dest_bin}")
        return dest_bin
    except Exception as e:
        logger.error("Failed to install N_m3u8DL-RE: %s", e)
        print(f"  [Warning] Failed to install N_m3u8DL-RE: {e}")
        print("  HLS downloads will use Python fallback (slower).")
        return None
