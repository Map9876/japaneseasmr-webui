#!/usr/bin/env python3
"""
MP3 分割模块
根据时长列表将完整 MP3 文件分割为多个片段。
使用 pydub 或 ffmpeg 命令行进行切割。

时长区间计算逻辑：
  第1段: 0秒 ~ durations[0]
  第2段: durations[0] ~ durations[0]+durations[1]
  第N段: sum(durations[0:N-1]) ~ sum(durations[0:N])
"""

import os
import subprocess


def _detect_audio_ext(input_file: str) -> str:
    """Detect output extension based on input file codec/container.
    Returns '.m4a' for AAC, '.mp3' for MP3, '.ogg' for OGG, etc."""
    # Try probing with ffprobe
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_name", "-of", "csv=p=0",
             input_file],
            capture_output=True, text=True, timeout=10,
        )
        codec = result.stdout.strip().lower()
        if codec.startswith("aac") or codec in ("alac",):
            return ".m4a"
        elif codec.startswith("mp3") or codec in ("mp3float",):
            return ".mp3"
        elif codec.startswith("opus"):
            return ".ogg"
        elif codec.startswith("flac"):
            return ".flac"
    except Exception:
        pass

    # Fallback: use input file extension
    _, ext = os.path.splitext(input_file)
    if ext.lower() in (".m4a", ".aac", ".mp4"):
        return ".m4a"
    if ext.lower() in (".mp3",):
        return ".mp3"
    return ".m4a"  # default to m4a


def split_mp3(
    input_file: str,
    durations: list[str],
    output_dir: str,
    prefix: str = "track",
    use_ffmpeg_cli: bool = True,
) -> list[str]:
    """按时长列表分割音频文件（支持 MP3/M4A/其他格式）。

    Args:
        input_file: 输入音频文件路径（支持 mp3/m4a 等）
        durations: 时长列表，如 ["3:01", "6:09", "22:20"]
        output_dir: 输出目录（不存在会自动创建）
        prefix: 输出文件名前缀，默认 "track"
        use_ffmpeg_cli: True=使用ffmpeg命令行(更快), False=使用pydub

    Returns:
        生成的文件路径列表
    """
    if not os.path.exists(input_file):
        print(f"[Splitter] 文件不存在: {input_file}")
        return []

    os.makedirs(output_dir, exist_ok=True)

    # Detect output extension from input codec
    out_ext = _detect_audio_ext(input_file)

    # 转换时长为秒数
    seconds_list = _durations_to_seconds(durations)
    if not seconds_list:
        print("[Splitter] 无有效时长数据")
        return []

    output_files = []
    start = 0.0

    for i, seg_dur in enumerate(seconds_list):
        start_str = f"{int(start // 60)}:{int(start % 60):02d}"
        dur_str = f"{int(seg_dur // 60)}:{int(seg_dur % 60):02d}"
        filename = f"{prefix}_{i + 1:02d}{out_ext}"
        filepath = os.path.join(output_dir, filename)

        print(f"[Splitter] 切割 {i + 1}/{len(seconds_list)}: "
              f"[{start_str} -> +{dur_str}] -> {filename}")

        if use_ffmpeg_cli:
            success = _split_with_ffmpeg(input_file, start, seg_dur, filepath)
        else:
            success = _split_with_pydub(input_file, start, seg_dur, filepath)

        if success:
            output_files.append(filepath)
            print(f"  -> 成功: {os.path.basename(filepath)}")
        else:
            print(f"  -> 失败: {filename}")

        start += seg_dur

    print(f"\n[Splitter] 完成! 共 {len(output_files)}/{len(seconds_list)} 个文件")
    print(f"[Splitter] 输出目录: {output_dir}")
    return output_files


def _durations_to_seconds(durations: list[str]) -> list[float]:
    """将时长列表转换为秒数。"""
    result = []
    for d in durations:
        parts = d.split(":")
        if len(parts) == 3:
            result.append(int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]))
        elif len(parts) == 2:
            result.append(int(parts[0]) * 60 + int(parts[1]))
        else:
            print(f"[Splitter] 无法解析时长: {d}")
    return result


def _split_with_ffmpeg(
    input_file: str, start: float, duration: float, output_file: str
) -> bool:
    """使用 ffmpeg 命令行切割（推荐，更快更稳定）。"""
    try:
        cmd = [
            "ffmpeg", "-y",
            "-i", input_file,
            "-ss", str(start),
            "-t", str(duration),
            "-acodec", "copy",
            "-avoid_negative_ts", "make_zero",
            output_file,
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=300
        )
        if result.returncode == 0:
            return os.path.exists(output_file) and os.path.getsize(output_file) > 0
        else:
            print(f"  ffmpeg error: {result.stderr[:200]}")
            return False
    except FileNotFoundError:
        print("[Splitter] ffmpeg 未安装，请安装: apt install ffmpeg 或 brew install ffmpeg")
        return False
    except subprocess.TimeoutExpired:
        print(f"  ffmpeg timeout")
        return False


def _split_with_pydub(
    input_file: str, start: float, duration: float, output_file: str
) -> bool:
    """使用 pydub 切割（需要 ffmpeg 作为后端）。"""
    try:
        from pydub import AudioSegment
        audio = AudioSegment.from_mp3(input_file)
        segment = audio[int(start * 1000):int((start + duration) * 1000)]
        segment.export(output_file, format="mp3")
        return os.path.exists(output_file) and os.path.getsize(output_file) > 0
    except ImportError:
        print("[Splitter] pydub 未安装，请运行: pip install pydub")
        return False
    except Exception as e:
        print(f"  pydub error: {e}")
        return False


def print_split_plan(durations: list[str]):
    """打印分割计划（预览各段区间）。"""
    seconds_list = _durations_to_seconds(durations)
    start = 0
    print("=== 分割计划 ===")
    print(f"总段数: {len(seconds_list)}")
    total = sum(seconds_list)
    print(f"总时长: {int(total // 60)}:{int(total % 60):02d}")
    print("-" * 50)
    for i, seg in enumerate(seconds_list):
        end = start + seg
        print(f"  第{i + 1}段: [{_fmt(start)} ~ {_fmt(end)}] 时长={_fmt(seg)}")
        start = end


def _fmt(seconds: float) -> str:
    """格式化秒数为 H:MM:SS 或 M:SS。"""
    s = int(seconds)
    if s >= 3600:
        return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"
    return f"{s // 60}:{s % 60:02d}"


# --- 快速测试 ---
if __name__ == "__main__":
    test_durations = ["3:01", "6:09", "22:20", "15:30"]
    print_split_plan(test_durations)
