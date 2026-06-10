#!/usr/bin/env python3
"""
ASMR Pipeline - 母项目入口
整合 japanese-asmr-parser (下载) + asmr-toolkit (元数据+分割) 的完整流程。

流程:
  1. 从 japaneseasmr.com 下载音频
  2. 从 DLSite 获取元数据
  3. AI 提取章节时长
  4. 按章节分割音频

使用:
  python pipeline.py https://japaneseasmr.com/144236/
  python pipeline.py RJ0144236
"""

import sys
import os
import json
import argparse
import shutil
from pathlib import Path

BASE = Path(__file__).parent
DOWNLOADER_DIR = BASE / "japanese-asmr-parser" / "src"
TOOLKIT_DIR = BASE / "asmr-toolkit"

sys.path.insert(0, str(TOOLKIT_DIR))
sys.path.insert(0, str(DOWNLOADER_DIR))


def setup_subprojects():
    """确保子项目存在，不存在则从主项目复制。"""
    if not TOOLKIT_DIR.exists():
        src = BASE / "asmr"
        if src.exists():
            print(f"[Setup] 复制 asmr -> asmr-toolkit")
            shutil.copytree(src, TOOLKIT_DIR)
        else:
            print("[ERROR] asmr-toolkit 和 asmr 都不存在")
            sys.exit(1)

    if not (DOWNLOADER_DIR / "japanese_asmr").exists():
        src = BASE / "japanese-asmr-parser"
        if not src.exists():
            print("[ERROR] japanese-asmr-parser 不存在")
            sys.exit(1)
    print("[Setup] 子项目就绪")


def download_audio(url: str, output_dir: Path) -> list[str]:
    """Step 1: 下载音频，返回下载的文件列表。"""
    from japanese_asmr.parser import parse_page
    from japanese_asmr.downloader import download_audio_files

    print(f"\n{'='*60}")
    print(f"  Step 1: 下载音频 - {url}")
    print(f"{'='*60}")

    page = parse_page(url)
    print(f"  标题: {page.title}")
    print(f"  RJ号: {page.rj_number}")
    print(f"  音频链接: {len(page.audio_urls)} 个")

    output_dir.mkdir(parents=True, exist_ok=True)
    downloaded = []

    for audio_url in page.audio_urls:
        print(f"  下载: {audio_url[:80]}...")
        try:
            files = download_audio_files([audio_url], str(output_dir))
            downloaded.extend(files)
        except Exception as e:
            print(f"  下载失败: {e}")

    rj = page.rj_number or "unknown"
    return downloaded, rj, page


def get_metadata_and_split(rj: str, audio_files: list[str], output_dir: Path, api_key: str = "", model: str = "xiaomi/mimo-v2-pro"):
    """Step 2-4: 获取元数据 -> AI 提取章节 -> 分割音频。"""
    from dlsite import fetch_metadata, format_metadata
    from duration_parser import extract_chapters_dry, extract_chapters, format_chapters, chapters_to_duration_list
    from audio_splitter import split_mp3, print_split_plan

    # Step 2: 获取元数据
    print(f"\n{'='*60}")
    print(f"  Step 2: 获取 DLSite 元数据 - {rj}")
    print(f"{'='*60}")

    meta = fetch_metadata(rj)
    print(format_metadata(meta))

    description = meta.get("description", "")
    if not description:
        print("[ERROR] 未获取到简介，无法提取章节")
        return

    # Step 3: 提取章节
    print(f"\n{'='*60}")
    print(f"  Step 3: 提取章节")
    print(f"{'='*60}")

    # 先正则提取
    dry_result = extract_chapters_dry(description)
    print(f"  正则提取: {len(dry_result.get('chapters', []))} 个章节")
    print(format_chapters(dry_result))

    # 再 AI 提取
    api_key = api_key or os.environ.get("OPENROUTER_API_KEY", "")
    if api_key:
        print(f"\n  AI 提取中...")
        try:
            ai_result = extract_chapters(description, api_key=api_key, model=model)
            print(format_chapters(ai_result))
            chapters_data = ai_result
        except Exception as e:
            print(f"  AI 调用失败: {e}，使用正则结果")
            chapters_data = dry_result
    else:
        print("  未设置 API Key，使用正则提取结果")
        chapters_data = dry_result

    if not chapters_data.get("chapters"):
        print("[ERROR] 未提取到章节信息，无法分割")
        return

    durations = chapters_to_duration_list(chapters_data)
    print_split_plan(durations)

    # Step 4: 分割音频
    print(f"\n{'='*60}")
    print(f"  Step 4: 分割音频")
    print(f"{'='*60}")

    for audio_file in audio_files:
        if not os.path.exists(audio_file):
            print(f"  文件不存在: {audio_file}")
            continue

        file_output = output_dir / rj
        print(f"  分割: {audio_file}")
        print(f"  输出到: {file_output}")
        output_files = split_mp3(audio_file, durations, str(file_output), prefix=rj)
        if output_files:
            print(f"  完成! 生成 {len(output_files)} 个片段")

            # 重命名：使用章节信息
            for i, ch in enumerate(chapters_data.get("chapters", [])):
                from duration_parser import generate_filename
                new_name = f"{generate_filename(ch)}.mp3"
                if i < len(output_files):
                    old_path = output_files[i]
                    new_path = os.path.join(os.path.dirname(old_path), new_name)
                    os.rename(old_path, new_path)
                    print(f"  {os.path.basename(old_path)} -> {new_name}")


def main():
    parser = argparse.ArgumentParser(description="ASMR Pipeline - 下载+元数据+分割")
    parser.add_argument("input", help="japaneseasmr.com 链接 或 RJ号")
    parser.add_argument("-o", "--output", default=str(BASE / "output"), help="输出目录")
    parser.add_argument("--api-key", help="OpenRouter API Key")
    parser.add_argument("--model", default="xiaomi/mimo-v2-pro", help="AI 模型")
    args = parser.parse_args()

    setup_subprojects()

    input_str = args.input.strip()
    if input_str.upper().startswith("RJ"):
        url = f"https://japaneseasmr.com/{input_str[2:]}/"
    elif input_str.startswith("http"):
        url = input_str
    else:
        url = f"https://japaneseasmr.com/{input_str}/"

    output_dir = Path(args.output)
    audio_dir = output_dir / "audio"

    downloaded, rj, page = download_audio(url, audio_dir)

    if downloaded:
        get_metadata_and_split(
            rj, downloaded, output_dir,
            api_key=args.api_key or "",
            model=args.model,
        )
    else:
        print("\n未下载到音频文件，跳过后续步骤")


if __name__ == "__main__":
    main()
