#!/usr/bin/env python3
"""
Web interface for japanese-asmr-parser — Audio file management and splitting.

Usage:
    cd /workspace/test/japanese-asmr-parser/web
    pip install -r requirements.txt
    python app.py
    # Open http://localhost:5000
"""

import os
import sys
import json
import re
import uuid
import shutil
import threading
import subprocess
import zipfile
import io
import difflib
import tempfile
import requests as req_lib
from pathlib import Path
from datetime import datetime

from flask import Flask, render_template, request, jsonify, send_from_directory, send_file, Response

# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Always add source paths so dev without pip install also works.
# If asmr-toolkit is pip-installed, these paths are simply ignored by Python.
PARSER_SRC = PROJECT_ROOT / "src"
ASMR_PARENT = PROJECT_ROOT.parent

sys.path.insert(0, str(PARSER_SRC))
sys.path.insert(0, str(ASMR_PARENT))

DOWNLOADS_DIR = str(PROJECT_ROOT / "downloads")
SUBTITLES_DIR = str(PROJECT_ROOT / "subtitles")
AUDIO_EXTENSIONS = {".m4a", ".mp3", ".ogg", ".flac", ".wav", ".aac", ".wma"}
SUBTITLE_EXTENSIONS = {".lrc", ".vtt", ".srt", ".ass"}

app = Flask(__name__)

# In-memory task storage
tasks: dict[str, dict] = {}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _rj_from_name(name: str) -> str | None:
    """Extract RJ number from a filename stem."""
    m = re.search(r"(RJ\d{6,10})", name, re.IGNORECASE)
    return m.group(1).upper() if m else None


def _read_meta(audio_stem: str, parent: Path) -> dict | None:
    """Read .meta.json for an audio file if it exists."""
    meta_path = parent / f"{audio_stem}.meta.json"
    if meta_path.exists():
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return None


def _find_split_dir(audio_stem: str, rj_number: str | None, parent: Path) -> str | None:
    """Find the split-output directory for an audio file, if any."""
    # 1) Exact name match
    candidate = parent / audio_stem
    if candidate.is_dir() and any(candidate.iterdir()):
        return str(candidate)
    # 2) Strip trailing .0, .1 etc. (download index suffix)
    base_stem = re.sub(r'\.\d+$', '', audio_stem)
    if base_stem != audio_stem:
        candidate = parent / base_stem
        if candidate.is_dir() and any(candidate.iterdir()):
            return str(candidate)
    # 3) RJ-based folder
    if rj_number:
        for d in parent.iterdir():
            if d.is_dir() and rj_number in d.name and any(d.iterdir()):
                return str(d)
    # 4) Fuzzy: check if any directory name is a prefix of the audio stem
    for d in parent.iterdir():
        if d.is_dir() and (audio_stem.startswith(d.name) or d.name.startswith(base_stem)) and any(d.iterdir()):
            return str(d)
    return None


def _list_split_files(split_dir: str) -> list[str]:
    """Return sorted list of audio filenames inside a split directory."""
    p = Path(split_dir)
    if not p.exists():
        return []
    return sorted(
        f.name for f in p.iterdir()
        if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS
    )


def _get_audio_duration(filepath: str) -> float | None:
    """Get audio duration in seconds using ffprobe."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", filepath],
            capture_output=True, text=True, timeout=10,
        )
        return float(result.stdout.strip())
    except Exception:
        return None


def _parse_manual_durations(text: str) -> dict:
    """Parse simple manual duration input.

    Supported formats (one per line):
      - 3:01
      - 3:01 标题
      - Track00_标题朗读 (02:51)
    """
    chapters = []
    for i, line in enumerate(text.strip().splitlines()):
        line = line.strip()
        if not line:
            continue

        # Try Track+duration format first
        m = re.match(r'(?:Track\d+(?:-\d+)?)[_\s]*(.*?)[\s(]*\((\d{1,2}:\d{2}(?::\d{2})?)\)', line)
        if m:
            title = m.group(1).strip().rstrip('_').strip() or f"Track {i+1}"
            duration = m.group(2)
            chapters.append({
                "index": i + 1,
                "original_id": f"Track{i:02d}",
                "title": title,
                "duration": duration,
            })
            continue

        # Try "duration title" or just "duration"
        m = re.match(r'(\d{1,2}:\d{2}(?::\d{2})?)\s+(.*)', line)
        if m:
            duration = m.group(1)
            title = m.group(2).strip() or f"Track {i+1}"
            chapters.append({
                "index": i + 1,
                "original_id": f"Track{i:02d}",
                "title": title,
                "duration": duration,
            })
            continue

        # Just duration
        m = re.match(r'(\d{1,2}:\d{2}(?::\d{2})?)', line)
        if m:
            duration = m.group(1)
            chapters.append({
                "index": i + 1,
                "original_id": f"Track{i:02d}",
                "title": f"Track {i+1}",
                "duration": duration,
            })
            continue

    return {
        "language": "",
        "total_duration": "",
        "translation_note": "(手动输入)",
        "chapters": chapters,
    }


# ---------------------------------------------------------------------------
# Subtitle helpers
# ---------------------------------------------------------------------------


def _extract_rj_from_path(path_str: str) -> str | None:
    """Extract RJ number from any path component."""
    m = re.search(r"(RJ\d{6,10})", path_str, re.IGNORECASE)
    return m.group(1).upper() if m else None


def _smart_extract_subtitles_from_zip(zip_bytes: bytes, zip_name: str = "") -> dict[str, list[dict]]:
    """Parse a zip file and extract subtitle files, organized by RJ number.

    Handles:
      - zip with RJ folders at root: RJ01615886/*.lrc
      - zip with nested folder: some_folder/RJ01615886/*.lrc
      - zip with nested zip (not extracted, just looks for RJ in paths)
      - subtitle files at root without RJ folder (matched later)

    Returns: { "RJ01615886": [{"name": "00.プロローグ.lrc", "content": "..."}], ... }
             Unknown RJ files go under key "_unmatched"
    """
    result: dict[str, list[dict]] = {}
    unmatched: list[dict] = []

    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                # Skip macOS metadata
                if "__MACOSX" in info.filename or info.filename.startswith("."):
                    continue

                # Check if it's a subtitle file
                name_lower = info.filename.lower()
                ext = Path(info.filename).suffix.lower()
                if ext not in SUBTITLE_EXTENSIONS:
                    continue

                # Try to extract RJ number from the path
                rj = _extract_rj_from_path(info.filename)

                # Read content
                try:
                    # Try utf-8 first, fallback to shift-jis (common for Japanese files)
                    raw = zf.read(info.filename)
                    try:
                        content = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        try:
                            content = raw.decode("shift-jis")
                        except UnicodeDecodeError:
                            content = raw.decode("utf-8", errors="replace")
                except Exception:
                    continue

                # Just the filename (not the full path)
                basename = Path(info.filename).name

                entry = {"name": basename, "content": content, "ext": ext}

                if rj:
                    if rj not in result:
                        result[rj] = []
                    result[rj].append(entry)
                else:
                    unmatched.append(entry)

    except zipfile.BadZipFile:
        pass

    if unmatched:
        result["_unmatched"] = unmatched

    return result


def _save_subtitles(subtitles: dict[str, list[dict]]) -> dict:
    """Save extracted subtitles to the subtitles directory.

    Structure: subtitles/RJ01615886/00.プロローグ.lrc
    Returns: summary dict with counts.
    """
    os.makedirs(SUBTITLES_DIR, exist_ok=True)

    saved_rjs = []
    total_files = 0
    unmatched_count = 0

    for rj, files in subtitles.items():
        if rj == "_unmatched":
            unmatched_count = len(files)
            continue

        rj_dir = os.path.join(SUBTITLES_DIR, rj)
        os.makedirs(rj_dir, exist_ok=True)

        for f in files:
            filepath = os.path.join(rj_dir, f["name"])
            with open(filepath, "w", encoding="utf-8") as fh:
                fh.write(f["content"])
            total_files += 1

        saved_rjs.append(rj)

    return {
        "saved_rjs": saved_rjs,
        "total_files": total_files,
        "unmatched_count": unmatched_count,
    }


def _get_subtitles_for_rj(rj_number: str) -> list[dict]:
    """Get subtitle files for a given RJ number from the subtitles directory."""
    rj_dir = Path(SUBTITLES_DIR) / rj_number
    if not rj_dir.exists():
        return []

    result = []
    for f in sorted(rj_dir.iterdir()):
        if f.is_file() and f.suffix.lower() in SUBTITLE_EXTENSIONS:
            result.append({
                "name": f.name,
                "stem": f.stem,
                "ext": f.suffix.lower(),
                "size": f.stat().st_size,
            })
    return result


def _match_subtitles_to_audio(rj_number: str, split_dir: str | None) -> list[dict]:
    """Match subtitle files to audio files by stem name, with fuzzy fallback."""
    subtitles = _get_subtitles_for_rj(rj_number)
    if not subtitles:
        return []

    # Get audio files
    audio_files = []
    if split_dir:
        audio_path = Path(split_dir)
        if audio_path.exists():
            for f in sorted(audio_path.iterdir()):
                if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
                    audio_files.append({"name": f.name, "stem": f.stem})

    if not audio_files:
        # Return subtitles without matching
        return [{"subtitle": s, "audio": None, "match": "none"} for s in subtitles]

    # Build subtitle stem list
    sub_stems = {s["stem"]: s for s in subtitles}

    # Exact match by stem
    matched_subs = set()
    result = []
    for af in audio_files:
        if af["stem"] in sub_stems:
            result.append({
                "audio": af["name"],
                "subtitle": sub_stems[af["stem"]],
                "match": "exact",
            })
            matched_subs.add(af["stem"])
        else:
            # Fuzzy match
            best_ratio = 0
            best_stem = None
            for ss, sub in sub_stems.items():
                if ss in matched_subs:
                    continue
                ratio = difflib.SequenceMatcher(None, af["stem"], ss).ratio()
                if ratio > best_ratio and ratio > 0.5:
                    best_ratio = ratio
                    best_stem = ss
            if best_stem:
                result.append({
                    "audio": af["name"],
                    "subtitle": sub_stems[best_stem],
                    "match": f"fuzzy({best_ratio:.0%})",
                })
                matched_subs.add(best_stem)
            else:
                result.append({"audio": af["name"], "subtitle": None, "match": "none"})

    # Add unmatched subtitles
    for s in subtitles:
        if s["stem"] not in matched_subs:
            result.append({"audio": None, "subtitle": s, "match": "unmatched"})

    return result


def _translate_subtitle_titles(rj_number: str, api_type: str = "", api_key: str = "", model: str = "") -> dict:
    """Use AI to translate Japanese subtitle filenames and content titles to Chinese.

    Returns: {original_stem: translated_stem, ...}
    """
    subtitles = _get_subtitles_for_rj(rj_number)
    if not subtitles:
        return {"error": "No subtitles found for this RJ"}

    # Build a list of subtitle filenames for translation
    names_text = "\n".join(f"{i+1}. {s['stem']}" for i, s in enumerate(subtitles))

    prompt = f"""你是一个日语翻译助手。请将以下ASMR音频字幕文件名从日语翻译为中文。

文件名列表：
{names_text}

要求：
1. 保持文件名前缀编号不变（如 00. 01. Track00_ 等）
2. 只翻译日文标题部分为中文
3. 保持文件名格式一致（编号+标题）
4. 返回JSON格式：{{"原文件名stem": "翻译后文件名stem"}}

示例：
{{"00.プロローグ": "00.序章", "01.初めまして": "01.初次见面"}}

请只返回JSON，不要其他内容。"""

    try:
        from asmr.duration_parser import _resolve_api_config, _call_ai_stream, _call_ai

        api_url, resolved_key, resolved_model, extra_headers_str = _resolve_api_config(
            api_type=api_type, api_key=api_key, model=model
        )

        headers = {
            "Authorization": f"Bearer {resolved_key}",
            "Content-Type": "application/json",
        }
        if extra_headers_str and extra_headers_str != "{}":
            try:
                extra = json.loads(extra_headers_str)
                headers.update(extra)
            except Exception:
                pass

        messages = [{"role": "user", "content": prompt}]

        if api_type in ("cnb", "cnb.cool"):
            response_text = _call_ai_stream(api_url, headers, resolved_model, messages)
        else:
            response_text = _call_ai(api_url, headers, resolved_model, messages)

        # Parse JSON from response
        # Try to find JSON in the response
        json_match = re.search(r'\{[^{}]*\}', response_text, re.DOTALL)
        if not json_match:
            # Try to find a larger JSON block
            json_match = re.search(r'\{.*\}', response_text, re.DOTALL)

        if json_match:
            translations = json.loads(json_match.group())
            return {"translations": translations}
        else:
            return {"error": "AI response could not be parsed as JSON", "raw": response_text}

    except Exception as e:
        return {"error": str(e)}


def _find_split_dir_by_rj(rj: str, parent: Path) -> str | None:
    """通过 RJ 号查找分割目录，支持两种方式：
    
    1) 目录名包含 RJ 号
    2) 通过 .meta.json 反查 RJ 号（文件名不含 RJ 号的情况）
    """
    # 1) 目录名包含 RJ 号
    for d in parent.iterdir():
        if d.is_dir() and rj in d.name and any(d.iterdir()):
            return str(d)
    # 2) 遍历音频文件的 meta.json，匹配 RJ 号
    for f in parent.iterdir():
        if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
            meta = _read_meta(f.stem, parent)
            if meta and meta.get("rj_number") == rj:
                # 找到对应音频文件，再查找其分割目录
                split_dir = _find_split_dir(f.stem, rj, parent)
                if split_dir:
                    return split_dir
    return None


def _create_download_zip(rj_numbers: list[str]) -> bytes:
    """在内存中创建包含音频+字幕的 zip 包。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rj in rj_numbers:
            # 查找该 RJ 号的分割目录
            dl = Path(DOWNLOADS_DIR)
            split_dir = _find_split_dir_by_rj(rj, dl) if dl.exists() else None

            # 添加音频文件
            if split_dir and Path(split_dir).exists():
                for f in sorted(Path(split_dir).iterdir()):
                    if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
                        arcname = f"{rj}/{f.name}"
                        zf.write(f, arcname)

            # 添加字幕文件
            sub_dir = Path(SUBTITLES_DIR) / rj
            if sub_dir.exists():
                for f in sorted(sub_dir.iterdir()):
                    if f.is_file() and f.suffix.lower() in SUBTITLE_EXTENSIONS:
                        arcname = f"{rj}/{f.name}"
                        zf.write(f, arcname)

    return buf.getvalue()


def _stream_download_zip(rj_numbers: list[str]):
    """生成 zip 流式下载的迭代器。

    先写入临时文件以获取 Content-Length，再以 64KB 块流式输出，完成后清理。
    """
    fd, tmp_path = tempfile.mkstemp(suffix=".zip")
    os.close(fd)

    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for rj in rj_numbers:
                # 查找该 RJ 号的分割目录
                dl = Path(DOWNLOADS_DIR)
                split_dir = _find_split_dir_by_rj(rj, dl) if dl.exists() else None

                # 添加音频文件
                if split_dir and Path(split_dir).exists():
                    for f in sorted(Path(split_dir).iterdir()):
                        if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
                            arcname = f"{rj}/{f.name}"
                            zf.write(f, arcname)

                # 添加字幕文件
                sub_dir = Path(SUBTITLES_DIR) / rj
                if sub_dir.exists():
                    for f in sorted(sub_dir.iterdir()):
                        if f.is_file() and f.suffix.lower() in SUBTITLE_EXTENSIONS:
                            arcname = f"{rj}/{f.name}"
                            zf.write(f, arcname)

        # 以 64KB 块流式输出临时文件
        try:
            with open(tmp_path, "rb") as fp:
                while True:
                    chunk = fp.read(65536)  # 64KB chunks
                    if not chunk:
                        break
                    yield chunk
        finally:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass

    except Exception:
        # Clean up temp file on error
        try:
            os.unlink(tmp_path)
        except Exception:
            pass
        raise


# ---------------------------------------------------------------------------
# Core scan
# ---------------------------------------------------------------------------


def scan_downloads() -> list[dict]:
    """Scan downloads directory and return file info list."""
    files: list[dict] = []
    dl = Path(DOWNLOADS_DIR)
    if not dl.exists():
        dl.mkdir(parents=True, exist_ok=True)
        return files

    for f in sorted(dl.iterdir()):
        if not f.is_file():
            continue
        if f.suffix.lower() not in AUDIO_EXTENSIONS:
            continue

        name = f.stem
        rj_number = _rj_from_name(name)
        meta = _read_meta(name, f.parent)
        split_dir = _find_split_dir(name, rj_number, f.parent)
        is_split = split_dir is not None
        split_files = _list_split_files(split_dir) if split_dir else []

        # Try to get RJ from meta or split dir name
        if not rj_number and meta and meta.get("rj_number"):
            rj_number = meta["rj_number"]
        if not rj_number and split_dir:
            rj_number = _rj_from_name(Path(split_dir).name)
        # Try to get title from meta
        title = meta.get("title", name) if meta else name
        if title == name:
            # Try to clean up title by removing .0.copy etc.
            title = re.sub(r'\.\d+(\.copy)?$', '', name)

        # Check subtitles
        has_subtitles = False
        subtitle_count = 0
        if rj_number:
            subs = _get_subtitles_for_rj(rj_number)
            subtitle_count = len(subs)
            has_subtitles = subtitle_count > 0

        files.append({
            "filename": f.name,
            "path": str(f),
            "name": name,
            "rj_number": rj_number,
            "title": title,
            "size_mb": round(f.stat().st_size / 1024 / 1024, 2),
            "modified": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
            "has_meta": meta is not None,
            "meta": meta,
            "is_split": is_split,
            "split_dir": split_dir,
            "split_count": len(split_files),
            "split_files": split_files,
            "has_subtitles": has_subtitles,
            "subtitle_count": subtitle_count,
        })

    return files


# ---------------------------------------------------------------------------
# Background split
# ---------------------------------------------------------------------------


def do_split(task_id: str, audio_path: str, durations: list[str],
             output_dir: str, chapter_titles: list[str] | None,
             rj_number: str | None, title: str):
    """后台线程中执行分割。"""
    try:
        from asmr.audio_splitter import split_mp3 as _split_mp3
        from asmr.duration_parser import generate_filename

        tasks[task_id]["status"] = "running"
        tasks[task_id]["progress"] = "分割中..."

        output_files = _split_mp3(
            input_file=audio_path,
            durations=durations,
            output_dir=output_dir,
            prefix="track",
            use_ffmpeg_cli=True,
        )

        # Rename with chapter titles if provided
        if chapter_titles and len(chapter_titles) == len(output_files):
            renamed = []
            for idx, (old_path, ch_title) in enumerate(zip(output_files, chapter_titles)):
                ch = {"index": idx + 1, "original_id": f"Track{idx:02d}", "title": ch_title}
                new_base = generate_filename(ch)
                old = Path(old_path)
                new_path = old.parent / f"{new_base}{old.suffix}"
                try:
                    old.rename(new_path)
                    renamed.append(str(new_path))
                except Exception:
                    renamed.append(old_path)
            output_files = renamed

        # Save metadata
        audio_name = Path(audio_path).stem
        meta_path = Path(audio_path).parent / f"{audio_name}.meta.json"
        meta = {
            "rj_number": rj_number,
            "title": title or audio_name,
            "split_time": datetime.now().isoformat(),
            "durations": durations,
            "chapters": chapter_titles or [],
            "output_dir": output_dir,
            "output_files": [Path(p).name for p in output_files],
        }
        with open(meta_path, "w", encoding="utf-8") as mf:
            json.dump(meta, mf, ensure_ascii=False, indent=2)

        tasks[task_id]["status"] = "completed"
        tasks[task_id]["progress"] = f"完成! 已生成 {len(output_files)} 个文件"
        tasks[task_id]["output_files"] = output_files

    except Exception as e:
        tasks[task_id]["status"] = "failed"
        tasks[task_id]["progress"] = f"失败: {e}"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/files")
def list_files():
    return jsonify(scan_downloads())


@app.route("/api/extract", methods=["POST"])
def extract():
    """Extract chapters from pasted text."""
    data = request.json or {}
    text = data.get("text", "")
    method = data.get("method", "regex")  # regex | ai | manual
    api_key = data.get("api_key", "")
    model = data.get("model", "")
    api_type = data.get("api_type", "")  # "cnb.cool" | "" (openrouter)

    # ---- 请求日志 ----
    print(f"\n[EXTRACT] method={method}, api_type={api_type}, model={model or '(默认)'}, text={len(text)}字")

    if not text.strip():
        return jsonify({"error": "请输入文本"}), 400

    if method == "ai":
        # If api_type is cnb.cool, let _resolve_api_config handle everything
        if api_type in ("cnb", "cnb.cool"):
            try:
                from asmr.duration_parser import extract_chapters
                result = extract_chapters(text, api_key=api_key, model=model or None, api_type=api_type)
            except Exception as e:
                print(f"[EXTRACT] AI 提取异常: {e}")
                return jsonify({"error": f"AI 提取失败: {e}"}), 500
        else:
            # Legacy OpenRouter path
            if not api_key:
                api_key = os.environ.get("OPENROUTER_API_KEY", "")
            if not api_key:
                return jsonify({"error": "AI 提取需要 API Key，请设置 OPENROUTER_API_KEY 环境变量或在页面中输入"}), 400
            try:
                from asmr.duration_parser import extract_chapters
                print(f"[EXTRACT] 使用 OpenRouter, model={model or 'xiaomi/mimo-v2-pro'}")
                result = extract_chapters(text, api_key=api_key, model=model or "xiaomi/mimo-v2-pro")
            except Exception as e:
                print(f"[EXTRACT] AI 提取异常: {e}")
                return jsonify({"error": f"AI 提取失败: {e}"}), 500

    elif method == "manual":
        result = _parse_manual_durations(text)

    else:  # regex
        try:
            from asmr.duration_parser import extract_chapters_dry
            print(f"[EXTRACT] 使用正则提取")
            result = extract_chapters_dry(text)
        except Exception as e:
            print(f"[EXTRACT] 正则提取异常: {e}")
            return jsonify({"error": f"正则提取失败: {e}"}), 500

    # ---- 响应日志 ----
    n = len(result.get("chapters", []))
    print(f"[EXTRACT] 响应: language={result.get('language','')}, chapters={n}, note={result.get('translation_note','')[:50]}")

    return jsonify(result)


@app.route("/api/split", methods=["POST"])
def split():
    """Start a background split task."""
    data = request.json or {}
    audio_path = data.get("audio_path", "")
    durations = data.get("durations", [])
    chapter_titles = data.get("chapter_titles", [])
    rj_number = data.get("rj_number", "")
    title = data.get("title", "")

    if not audio_path or not Path(audio_path).exists():
        return jsonify({"error": "音频文件不存在"}), 400
    if not durations:
        return jsonify({"error": "未提供时长列表"}), 400

    # Determine output directory
    audio_dir = Path(audio_path).parent
    audio_name = Path(audio_path).stem

    if rj_number:
        dir_name = f"{rj_number}_{title}" if title else rj_number
    else:
        dir_name = audio_name

    output_dir = str(audio_dir / dir_name)

    # Dedup protection
    if Path(output_dir).exists() and any(Path(output_dir).iterdir()):
        return jsonify({"error": "已存在分割输出! 请先删除旧输出文件夹。"}), 400

    # Create task
    task_id = uuid.uuid4().hex[:8]
    tasks[task_id] = {
        "id": task_id,
        "status": "pending",
        "progress": "排队中",
        "audio_path": audio_path,
        "rj_number": rj_number,
        "title": title,
        "created": datetime.now().isoformat(),
    }

    thread = threading.Thread(
        target=do_split,
        args=(task_id, audio_path, durations, output_dir, chapter_titles, rj_number, title),
        daemon=True,
    )
    thread.start()

    return jsonify({"task_id": task_id, "status": "started"})


@app.route("/api/task/<task_id>")
def task_status(task_id):
    if task_id not in tasks:
        return jsonify({"error": "任务不存在"}), 404
    return jsonify(tasks[task_id])


@app.route("/api/delete-split", methods=["POST"])
def delete_split():
    """Delete split output directory and its meta.json."""
    data = request.json or {}
    split_dir = data.get("split_dir", "")
    audio_path = data.get("audio_path", "")

    if not split_dir or not Path(split_dir).exists():
        return jsonify({"error": "目录不存在"}), 400

    try:
        shutil.rmtree(split_dir)
    except Exception as e:
        return jsonify({"error": f"删除失败: {e}"}), 500

    # Also remove meta.json
    if audio_path:
        meta_path = Path(audio_path).parent / f"{Path(audio_path).stem}.meta.json"
        if meta_path.exists():
            meta_path.unlink()

    return jsonify({"status": "deleted"})


@app.route("/api/audio-info", methods=["POST"])
def audio_info():
    """Get audio file duration via ffprobe."""
    data = request.json or {}
    filepath = data.get("path", "")
    if not filepath or not Path(filepath).exists():
        return jsonify({"error": "文件不存在"}), 400

    duration = _get_audio_duration(filepath)
    return jsonify({"duration": duration})


@app.route("/api/upload-subtitles", methods=["POST"])
def upload_subtitles():
    """Upload a zip file containing subtitle files organized by RJ number."""
    if "file" not in request.files:
        return jsonify({"error": "请上传文件"}), 400

    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "文件名为空"}), 400

    if not f.filename.lower().endswith(".zip"):
        return jsonify({"error": "请上传 .zip 文件"}), 400

    zip_bytes = f.read()
    subtitles = _smart_extract_subtitles_from_zip(zip_bytes, f.filename)

    if not subtitles or all(len(v) == 0 for v in subtitles.values()):
        return jsonify({"error": "压缩包内未找到字幕文件（.lrc/.vtt/.srt/.ass）"}), 400

    # Check for unmatched files - try to auto-assign to RJ numbers found in the downloads
    if "_unmatched" in subtitles:
        unmatched = subtitles.pop("_unmatched")
        # Try to match unmatched files to existing RJ folders in downloads
        dl = Path(DOWNLOADS_DIR)
        if dl.exists():
            # Get all RJ numbers from split directories
            rj_dirs = {}
            for d in dl.iterdir():
                if d.is_dir():
                    rj = _rj_from_name(d.name)
                    if rj:
                        rj_dirs[rj] = d

            # Try to match each unmatched file to an RJ by checking audio stems
            still_unmatched = []
            for sub_entry in unmatched:
                matched = False
                sub_stem = Path(sub_entry["name"]).stem
                for rj, rj_dir in rj_dirs.items():
                    # Check if any audio file in this RJ's split dir matches the subtitle stem
                    for audio_f in rj_dir.iterdir():
                        if audio_f.is_file() and audio_f.suffix.lower() in AUDIO_EXTENSIONS:
                            ratio = difflib.SequenceMatcher(None, sub_stem, audio_f.stem).ratio()
                            if ratio > 0.6:
                                if rj not in subtitles:
                                    subtitles[rj] = []
                                subtitles[rj].append(sub_entry)
                                matched = True
                                break
                    if matched:
                        break
                if not matched:
                    still_unmatched.append(sub_entry)

            if still_unmatched:
                subtitles["_unmatched"] = still_unmatched

    result = _save_subtitles(subtitles)

    return jsonify({
        "status": "ok",
        "message": f"成功导入 {result['total_files']} 个字幕文件，涉及 {len(result['saved_rjs'])} 个RJ号" +
                   (f"，{result['unmatched_count']} 个文件未匹配到RJ号" if result['unmatched_count'] else ""),
        "saved_rjs": result["saved_rjs"],
        "total_files": result["total_files"],
        "unmatched_count": result["unmatched_count"],
    })


@app.route("/api/subtitles/<rj_number>")
def get_subtitles(rj_number):
    """Get subtitle files for a given RJ number, with matching info."""
    rj_number = rj_number.upper()
    if not re.match(r"RJ\d{6,10}", rj_number):
        return jsonify({"error": "无效的RJ号"}), 400

    subtitles = _get_subtitles_for_rj(rj_number)

    # Find split_dir for this RJ to do matching
    split_dir = None
    dl = Path(DOWNLOADS_DIR)
    if dl.exists():
        for d in dl.iterdir():
            if d.is_dir() and rj_number in d.name:
                split_dir = str(d)
                break

    matches = _match_subtitles_to_audio(rj_number, split_dir)

    return jsonify({
        "rj_number": rj_number,
        "subtitles": subtitles,
        "matches": matches,
        "split_dir": split_dir,
    })


@app.route("/api/translate-subtitles", methods=["POST"])
def translate_subtitles():
    """Translate subtitle filenames from Japanese to Chinese using AI."""
    data = request.json or {}
    rj_number = data.get("rj_number", "").upper()
    api_type = data.get("api_type", "")
    api_key = data.get("api_key", "")
    model = data.get("model", "")

    if not rj_number or not re.match(r"RJ\d{6,10}", rj_number):
        return jsonify({"error": "请提供有效的RJ号"}), 400

    result = _translate_subtitle_titles(rj_number, api_type=api_type, api_key=api_key, model=model)

    if "error" in result:
        return jsonify(result), 500

    # Apply translations: rename subtitle files with translated names
    translations = result.get("translations", {})
    rj_dir = Path(SUBTITLES_DIR) / rj_number
    renamed = []

    if rj_dir.exists() and translations:
        for f in rj_dir.iterdir():
            if f.is_file() and f.stem in translations:
                new_stem = translations[f.stem]
                new_name = f"{new_stem}{f.suffix}"
                new_path = rj_dir / new_name
                if not new_path.exists():
                    # Also translate content if it's lrc - update title tags
                    if f.suffix.lower() == ".lrc":
                        content = f.read_text(encoding="utf-8")
                        # Try to update the title tag in lrc
                        if "[ti:" in content.lower() or "[ti:" in content:
                            content = re.sub(
                                r'\[ti:[^\]]*\]',
                                f'[ti:{new_stem}]',
                                content,
                                count=1,
                                flags=re.IGNORECASE
                            )
                        with open(new_path, "w", encoding="utf-8") as fh:
                            fh.write(content)
                        # Remove original file since we wrote a new one
                        f.unlink()
                    else:
                        f.rename(new_path)
                    renamed.append({"original": f.name, "translated": new_name})

    return jsonify({
        "translations": translations,
        "renamed": renamed,
    })


@app.route("/api/rename-subtitles", methods=["POST"])
def rename_subtitles():
    """Rename subtitle files based on provided mapping."""
    data = request.json or {}
    rj_number = data.get("rj_number", "").upper()
    renames = data.get("renames", {})  # {original_name: new_name}

    if not rj_number or not re.match(r"RJ\d{6,10}", rj_number):
        return jsonify({"error": "请提供有效的RJ号"}), 400

    rj_dir = Path(SUBTITLES_DIR) / rj_number
    if not rj_dir.exists():
        return jsonify({"error": "该RJ号没有字幕文件"}), 404

    renamed = []
    for orig, new in renames.items():
        orig_path = rj_dir / orig
        new_path = rj_dir / new
        if orig_path.exists() and not new_path.exists():
            orig_path.rename(new_path)
            renamed.append({"original": orig, "new": new})

    return jsonify({"renamed": renamed})


@app.route("/api/download-zip")
def download_zip():
    """下载包含音频+字幕的 zip 包。

    支持流式响应（Content-Length），客户端可用 streamsaver.js 处理大文件。
    """
    rj_param = request.args.get("rj", "")
    if not rj_param:
        return jsonify({"error": "请提供RJ号，多个用逗号分隔"}), 400

    rj_numbers = [rj.strip().upper() for rj in rj_param.split(",") if re.match(r"RJ\d{6,10}", rj.strip().upper())]

    if not rj_numbers:
        return jsonify({"error": "无有效的RJ号"}), 400

    if len(rj_numbers) == 1:
        filename = f"{rj_numbers[0]}.zip"
    else:
        filename = f"ASMR_{len(rj_numbers)}RJs.zip"

    # Calculate total size first (build zip to temp, get size, then stream)
    fd, tmp_path = tempfile.mkstemp(suffix=".zip")
    os.close(fd)

    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for rj in rj_numbers:
                dl = Path(DOWNLOADS_DIR)
                split_dir = _find_split_dir_by_rj(rj, dl) if dl.exists() else None

                if split_dir:
                    split_path = Path(split_dir)
                    for f in sorted(split_path.iterdir()):
                        if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
                            zf.write(f, f"{rj}/{f.name}")

                sub_dir = Path(SUBTITLES_DIR) / rj
                if sub_dir.exists():
                    for f in sorted(sub_dir.iterdir()):
                        if f.is_file() and f.suffix.lower() in SUBTITLE_EXTENSIONS:
                            zf.write(f, f"{rj}/{f.name}")

        file_size = os.path.getsize(tmp_path)

        def generate():
            try:
                with open(tmp_path, "rb") as fp:
                    while True:
                        chunk = fp.read(65536)
                        if not chunk:
                            break
                        yield chunk
            finally:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

        return Response(
            generate(),
            mimetype="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Length": str(file_size),
                "X-Zip-Filename": filename,
            },
        )
    except Exception:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass
        raise


@app.route("/api/delete-subtitles", methods=["POST"])
def delete_subtitles():
    """Delete all subtitle files for a given RJ number."""
    data = request.json or {}
    rj_number = data.get("rj_number", "").upper()

    if not rj_number or not re.match(r"RJ\d{6,10}", rj_number):
        return jsonify({"error": "请提供有效的RJ号"}), 400

    rj_dir = Path(SUBTITLES_DIR) / rj_number
    if not rj_dir.exists():
        return jsonify({"error": "该RJ号没有字幕文件"}), 404

    try:
        shutil.rmtree(rj_dir)
        return jsonify({"status": "deleted", "rj_number": rj_number})
    except Exception as e:
        return jsonify({"error": f"删除失败: {e}"}), 500


@app.route("/api/download-zip-info")
def download_zip_info():
    """Get info about a zip download (size, files) without actually downloading."""
    rj_param = request.args.get("rj", "")
    if not rj_param:
        return jsonify({"error": "请提供RJ号"}), 400

    rj_numbers = [rj.strip().upper() for rj in rj_param.split(",") if re.match(r"RJ\d{6,10}", rj.strip().upper())]
    if not rj_numbers:
        return jsonify({"error": "无有效的RJ号"}), 400

    info = []
    total_size = 0
    for rj in rj_numbers:
        rj_info = {"rj_number": rj, "audio_files": [], "subtitle_files": []}

        # Check audio
        dl = Path(DOWNLOADS_DIR)
        if dl.exists():
            for d in dl.iterdir():
                if d.is_dir() and rj in d.name:
                    for f in sorted(d.iterdir()):
                        if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
                            rj_info["audio_files"].append({"name": f.name, "size": f.stat().st_size})
                            total_size += f.stat().st_size
                    break

        # Check subtitles
        sub_dir = Path(SUBTITLES_DIR) / rj
        if sub_dir.exists():
            for f in sorted(sub_dir.iterdir()):
                if f.is_file() and f.suffix.lower() in SUBTITLE_EXTENSIONS:
                    rj_info["subtitle_files"].append({"name": f.name, "size": f.stat().st_size})
                    total_size += f.stat().st_size

        info.append(rj_info)

    return jsonify({
        "rj_numbers": rj_numbers,
        "estimated_size": total_size,
        "estimated_size_mb": round(total_size / 1024 / 1024, 2),
        "details": info,
    })


@app.route("/subtitles/<path:filename>")
def serve_subtitle(filename):
    """Serve subtitle files from the subtitles directory."""
    return send_from_directory(SUBTITLES_DIR, filename)


@app.route("/mitm.html")
def streamsaver_mitm():
    """Serve streamsaver.js MITM page for cross-origin stream writing."""
    return Response("""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>StreamSaver.js</title></head>
<body>
<script>
// StreamSaver MITM script - intercepts message from parent and creates download
;(function(){
  var worker = null;
  window.addEventListener('message', function(e) {
    if (e.data && e.data.type === 'StreamSaver::mitm') {
      var url = e.data.url;
      if (!url) return;

      // Create a hidden iframe or use fetch to pipe the stream
      var a = document.createElement('a');
      a.href = url;
      a.download = e.data.filename || 'download';
      document.body.appendChild(a);
      a.click();
      a.remove();
    }
  });

  // Signal to parent that we are ready
  if (window.opener) {
    window.opener.postMessage({ type: 'StreamSaver::mitm-ready' }, '*');
  }
  if (window.parent !== window) {
    window.parent.postMessage({ type: 'StreamSaver::mitm-ready' }, '*');
  }
})();
</script>
</body>
</html>""", mimetype="text/html")


@app.route("/downloads/<path:filename>")
def serve_download(filename):
    return send_from_directory(DOWNLOADS_DIR, filename)


# ---------------------------------------------------------------------------
# Cloudflare Workers proxy fetch + HLS download
# ---------------------------------------------------------------------------

@app.route("/api/fetch-page", methods=["POST"])
def fetch_page():
    """Fetch a page and parse work info using CLI module's parser.
    
    Uses CF Workers proxy if direct request fails (same logic as CLI).
    """
    data = request.json or {}
    url = data.get("url", "").strip()
    
    if not url:
        return jsonify({"error": "请提供 URL"}), 400
    
    try:
        from japanese_asmr.parser import parse_page, PageParseError, AudioNotFoundError
        page = parse_page(url)
    except AudioNotFoundError:
        return jsonify({"error": "页面中未找到音频源"}), 404
    except PageParseError as e:
        return jsonify({"error": f"页面解析失败: {e}"}), 500
    except Exception as e:
        return jsonify({"error": f"获取失败: {e}"}), 500
    
    info = {
        "source_url": url,
        "title": page.title,
        "rj_number": page.rj_number or "",
        "cv": page.cv or "",
        "m3u8_url": page.audio_urls[0] if page.audio_urls else "",
        "audio_urls": page.audio_urls,
        "image_url": page.image_url or "",
        "total_chapters": len(page.chapters),
        "chapters": [
            {
                "original_id": str(i + 1),
                "title": ch.title,
                "start_time": ch.start_time,
                "duration": "",
                "start_seconds": ch.start_seconds,
            }
            for i, ch in enumerate(page.chapters)
        ],
        "description": page.description[:2000] if page.description else "",
    }
    return jsonify(info)


@app.route("/api/download-hls", methods=["POST"])
def download_hls():
    """Download an HLS/m3u8 stream and convert to m4a using ffmpeg.
    
    This is a long-running operation that runs in a background thread.
    """
    data = request.json or {}
    m3u8_url = data.get("m3u8_url", "").strip()
    rj_number = data.get("rj_number", "").strip()
    title = data.get("title", "").strip()
    
    if not m3u8_url:
        return jsonify({"error": "请提供 m3u8_url"}), 400
    
    # Determine output filename
    if rj_number:
        base_name = rj_number
    else:
        base_name = "audio_download"
    
    output_path = str(Path(DOWNLOADS_DIR) / f"{base_name}.m4a")
    
    # Check if already exists
    if Path(output_path).exists():
        return jsonify({"error": f"文件已存在: {output_path}，请先删除再下载"}), 400
    
    # Create task
    task_id = uuid.uuid4().hex[:8]
    tasks[task_id] = {
        "id": task_id,
        "status": "pending",
        "progress": "排队中",
        "output_path": output_path,
        "rj_number": rj_number,
        "title": title,
        "created": datetime.now().isoformat(),
    }
    
    thread = threading.Thread(
        target=_do_hls_download,
        args=(task_id, m3u8_url, output_path, rj_number, title),
        daemon=True,
    )
    thread.start()
    
    return jsonify({"task_id": task_id, "status": "started", "output_path": output_path})


def _do_hls_download(task_id: str, m3u8_url: str, output_path: str, rj_number: str, title: str):
    """Download HLS stream via CLI module (N_m3u8DL-RE with headers) in a background thread."""
    try:
        from japanese_asmr.downloader import download_hls as cli_download_hls

        tasks[task_id]["status"] = "running"
        tasks[task_id]["progress"] = "下载中..."
        
        print(f"[HLS-DL] Starting: {m3u8_url} -> {output_path}")
        
        # Use CLI module's download_hls — it uses N_m3u8DL-RE with proper
        # Referer/User-Agent headers (avoids 403 from m3u8 server)
        cli_download_hls(m3u8_url, output_path, workers=16)
        
        if not Path(output_path).exists():
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["progress"] = "下载失败: 输出文件未生成"
            return

        # Save meta.json
        meta = {
            "download_time": datetime.now().isoformat(),
            "source_m3u8": m3u8_url,
        }
        if rj_number:
            meta["rj_number"] = rj_number
        if title:
            meta["title"] = title
        meta_path = Path(output_path).parent / f"{Path(output_path).stem}.meta.json"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        
        file_size_mb = round(Path(output_path).stat().st_size / 1024 / 1024, 2)
        print(f"[HLS-DL] Complete: {output_path} ({file_size_mb} MB)")
        
        tasks[task_id]["status"] = "completed"
        tasks[task_id]["progress"] = f"下载完成! {file_size_mb} MB"
        tasks[task_id]["output_path"] = output_path
        
    except Exception as e:
        tasks[task_id]["status"] = "failed"
        tasks[task_id]["progress"] = f"下载失败: {e}"


@app.route("/api/download-full", methods=["POST"])
def download_full():
    """完整流程：解析页面 → 下载音频 → 按章节分割 → 保存元数据。

    耗时操作，在后台线程中运行。
    使用 CLI 模块的 parse_page() + 下载 + 分割逻辑。
    """
    data = request.json or {}
    url = data.get("url", "").strip()
    split = data.get("split", True)

    if not url:
        return jsonify({"error": "请提供 url"}), 400

    task_id = uuid.uuid4().hex[:8]
    tasks[task_id] = {
        "id": task_id,
        "status": "pending",
        "progress": "排队中",
        "url": url,
        "created": datetime.now().isoformat(),
    }

    thread = threading.Thread(
        target=_do_full_download,
        args=(task_id, url, split),
        daemon=True,
    )
    thread.start()

    return jsonify({"task_id": task_id, "status": "started"})


@app.route("/api/translate-whisper", methods=["POST"])
def api_translate_whisper():
    """手动触发 Whisper 翻译: 为指定音频文件生成中文字幕。"""
    data = request.get_json(force=True)
    file_path = data.get("file_path", "")
    rj_number = data.get("rj_number", "")

    if not file_path or not os.path.exists(file_path):
        return jsonify({"error": "文件不存在"}), 400
    if not rj_number:
        rj_number = _rj_from_name(os.path.basename(file_path)) or "unknown"

    task_id = f"whisper-{uuid.uuid4().hex[:8]}"
    tasks[task_id] = {
        "id": task_id, "type": "whisper-translate",
        "status": "pending", "progress": "排队中...",
        "rj_number": rj_number, "created": datetime.now().isoformat(),
    }

    thread = threading.Thread(
        target=_do_whisper_translate,
        args=(task_id, file_path, rj_number),
        daemon=True,
    )
    thread.start()

    return jsonify({"task_id": task_id, "status": "started"})


def _do_full_download(task_id: str, url: str, do_split: bool):
    """后台线程中的完整下载流程。

    1. parse_page(url) — 抓取并解析页面，获取 AsmrPage
    2. download_audio_files() — 下载音频 (N_m3u8DL-RE / Python 回退)
    3. split_by_chapters() — 按章节分割为 MP3（可选）
    4. _save_meta() — 保存 .meta.json 完整元数据
    """
    try:
        from japanese_asmr.parser import parse_page, PageParseError, AudioNotFoundError
        from japanese_asmr.downloader import download_audio_files, sanitize_filename
        from japanese_asmr.cli import split_by_chapters, _save_meta

        # --- 步骤1: 解析页面 ---
        tasks[task_id]["status"] = "running"
        tasks[task_id]["progress"] = "解析页面中..."
        print(f"[FULL-DL] Parsing: {url}")

        page = parse_page(url)

        # Use RJ number as prefix if available
        if page.rj_number:
            prefix = page.rj_number
        else:
            prefix = sanitize_filename(page.title)

        tasks[task_id]["progress"] = f"解析完成: {page.title[:50]} | RJ:{page.rj_number or 'N/A'} | 下载中..."
        tasks[task_id]["rj_number"] = page.rj_number or ""
        tasks[task_id]["title"] = page.title

        # --- 步骤2: 下载音频 ---
        print(f"[FULL-DL] Downloading {len(page.audio_urls)} audio file(s)...")
        paths = download_audio_files(page.audio_urls, DOWNLOADS_DIR, prefix=prefix)

        if not paths:
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["progress"] = "下载失败: 无音频文件生成"
            return

        # --- 步骤3: 按章节分割 ---
        split_dir = None
        if do_split and page.chapters and paths:
            if page.rj_number:
                split_dir = os.path.join(DOWNLOADS_DIR, f"{page.rj_number}_{sanitize_filename(page.title)}")
            else:
                split_dir = os.path.join(DOWNLOADS_DIR, sanitize_filename(page.title))

            tasks[task_id]["progress"] = f"下载完成，分割中... ({len(page.chapters)} chapters)"
            print(f"[FULL-DL] Splitting by {len(page.chapters)} chapters...")
            output_files = split_by_chapters(paths[0], page.chapters, split_dir)
            print(f"[FULL-DL] Split into {len(output_files)} file(s)")
        else:
            tasks[task_id]["progress"] = "下载完成"

        # --- 步骤4: 保存元数据 ---
        _save_meta(paths[0], page)

        # Summary
        total_size = sum(Path(p).stat().st_size for p in paths if Path(p).exists())
        size_mb = round(total_size / 1024 / 1024, 2)
        summary = f"完成! RJ:{page.rj_number or 'N/A'} | {len(paths)} 音频 | {size_mb} MB"
        if split_dir:
            summary += f" | 已分割 {len(page.chapters)} chapters"

        tasks[task_id]["status"] = "completed"
        tasks[task_id]["progress"] = summary
        tasks[task_id]["output_path"] = str(paths[0])
        tasks[task_id]["rj_number"] = page.rj_number or ""
        tasks[task_id]["title"] = page.title

        print(f"[FULL-DL] {summary}")

        # --- 步骤5: 自动触发 Whisper 翻译 ---
        if page.rj_number:
            whisper_task_id = f"whisper-{uuid.uuid4().hex[:8]}"
            tasks[whisper_task_id] = {
                "id": whisper_task_id, "type": "whisper-translate",
                "status": "pending", "progress": "排队中...",
                "rj_number": page.rj_number, "created": datetime.now().isoformat(),
            }
            tasks[task_id]["whisper_task_id"] = whisper_task_id
            wthread = threading.Thread(
                target=_do_whisper_translate,
                args=(whisper_task_id, str(paths[0]), page.rj_number),
                daemon=True,
            )
            wthread.start()

    except Exception as e:
        import traceback
        traceback.print_exc()
        tasks[task_id]["status"] = "failed"
        tasks[task_id]["progress"] = f"失败: {e}"


CHICKENRICE_DIR = "/workspace/Faster-Whisper-TransWithAI-ChickenRice"
CHICKENRICE_MODEL = os.path.join(CHICKENRICE_DIR, "models/whisper-large-v2-translate-zh-v0.2-st-ct2")


def _do_whisper_translate(task_id: str, audio_path: str, rj_number: str):
    """后台线程: 用 Faster-Whisper (ChickenRice) 生成中文 VTT 字幕。"""
    try:
        tasks[task_id]["status"] = "running"
        tasks[task_id]["progress"] = "Whisper翻译中 (首次加载模型较慢)..."

        output_dir = os.path.join(SUBTITLES_DIR, rj_number)
        os.makedirs(output_dir, exist_ok=True)

        ext = os.path.splitext(audio_path)[1].lstrip(".")
        infer_script = os.path.join(CHICKENRICE_DIR, "infer.py")

        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = "/opt/conda311/lib:" + env.get("LD_LIBRARY_PATH", "")

        cmd = [
            sys.executable, infer_script,
            "--model_name_or_path", CHICKENRICE_MODEL,
            "--device", "cuda",
            "--audio_suffixes", ext,
            "--sub_formats", "vtt",
            "--output_dir", output_dir,
            audio_path,
        ]

        print(f"[WHISPER] Starting translation: {audio_path}")
        result = subprocess.run(cmd, env=env, cwd=CHICKENRICE_DIR,
                                capture_output=True, text=True, timeout=3600)

        if result.returncode != 0:
            tasks[task_id]["status"] = "failed"
            tasks[task_id]["progress"] = f"翻译失败: {result.stderr[-300:]}"
            print(f"[WHISPER] Failed: {result.stderr[-300:]}")
            return

        # 找到生成的 VTT 文件
        vtt_files = list(Path(output_dir).glob("*.vtt"))
        if vtt_files:
            tasks[task_id]["status"] = "completed"
            tasks[task_id]["progress"] = f"翻译完成: {len(vtt_files)} 个字幕文件"
            tasks[task_id]["subtitle_dir"] = output_dir
            print(f"[WHISPER] Done: {vtt_files}")
        else:
            tasks[task_id]["status"] = "completed"
            tasks[task_id]["progress"] = "翻译完成 (未生成字幕文件)"

    except subprocess.TimeoutExpired:
        tasks[task_id]["status"] = "failed"
        tasks[task_id]["progress"] = "翻译超时 (>1小时)"
    except Exception as e:
        import traceback
        traceback.print_exc()
        tasks[task_id]["status"] = "failed"
        tasks[task_id]["progress"] = f"翻译失败: {e}"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print(f"Downloads dir: {DOWNLOADS_DIR}")
    print(f"Starting server at http://localhost:5000")
    app.run(host="0.0.0.0", port=5000, debug=False, use_reloader=False)
