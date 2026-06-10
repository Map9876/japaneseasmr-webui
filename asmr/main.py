#!/usr/bin/env python3
"""
ASMR Toolkit - 主流程入口
整合所有模块，实现从 RJ 号到分割音频的完整流程。

使用方式:
  1. 单个RJ号查询: python main.py RJ01552180
  2. 批量提取RJ号: python main.py "RJ01552180RJ01552181 https://dlsite.com/.../RJ01552183.html"
  3. 交互模式:     python main.py
  4. 完整流程:     python main.py --full RJ01552180 --audio /path/to/full.mp3 --output /path/to/output

环境变量:
  OPENROUTER_API_KEY - AI API密钥（用于时长提取）
"""

import sys
import os
import json
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rj_extractor import extract_rj_numbers
from dlsite import fetch_metadata, format_metadata
from duration_parser import extract_durations_from_description, durations_to_seconds
from audio_splitter import split_mp3, print_split_plan


def query_metadata(rj_list: list[str]):
    """查询并显示RJ号对应的DLSite元数据。"""
    for rj in rj_list:
        print(f"\n{'='*60}")
        print(f"  {rj}")
        print(f"{'='*60}")
        meta = fetch_metadata(rj)
        print(format_metadata(meta))
        print()


def run_full_pipeline(
    rj: str,
    audio_file: str = "",
    output_dir: str = "",
    api_key: str = "",
    model: str = "xiaomi/mimo-v2-pro",
):
    """运行完整流程: 获取元数据 -> AI提取时长 -> 分割音频。"""
    print(f"\n{'='*60}")
    print(f"  ASMR Toolkit - 完整流程: {rj}")
    print(f"{'='*60}\n")

    # Step 1: 获取元数据
    print("[Step 1/3] 获取 DLSite 元数据...")
    meta = fetch_metadata(rj)
    if not meta.get("title"):
        print("  无法获取元数据，流程终止")
        return

    print(f"  标题:   {meta['title']}")
    print(f"  社团:   {meta['circle']}")
    print(f"  声优:   {', '.join(meta.get('vas', []))}")

    description = meta.get("description", "")
    if not description:
        print("  未获取到简介，无法提取时长")
        return
    print(f"  简介:   {description[:150]}...")

    # Step 2: AI 提取时长
    print(f"\n[Step 2/3] 用 AI 从简介中提取时长...")
    durations = extract_durations_from_description(description, api_key=api_key, model=model)
    if not durations:
        print("  未能提取到时长信息")
        return

    print(f"  提取到 {len(durations)} 段时长:")
    for i, d in enumerate(durations):
        print(f"    第{i+1}段: {d}")

    print()
    print_split_plan(durations)

    # Step 3: 分割音频
    if not audio_file:
        print(f"\n[Step 3/3] 未指定音频文件，跳过分割")
        print(f"  如需分割，请使用: python main.py --full {rj} --audio /path/to/file.mp3 --output /path/to/output")
        return

    if not os.path.exists(audio_file):
        print(f"\n[Step 3/3] 音频文件不存在: {audio_file}")
        return

    if not output_dir:
        output_dir = os.path.join(os.path.dirname(audio_file), rj)
    print(f"\n[Step 3/3] 分割音频...")
    output_files = split_mp3(audio_file, durations, output_dir, prefix=rj)
    if output_files:
        print(f"\n  完成! 输出 {len(output_files)} 个文件到: {output_dir}")


def interactive_mode():
    """交互模式。"""
    print("\n  ASMR Toolkit - 交互模式")
    print("  输入任意文本（含RJ号/链接），或输入 'q' 退出\n")

    while True:
        try:
            user_input = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见!")
            break

        if not user_input or user_input.lower() in ("q", "quit", "exit"):
            print("再见!")
            break

        rj_list = extract_rj_numbers(user_input)
        if not rj_list:
            print("  未找到RJ号")
            continue

        print(f"  找到 {len(rj_list)} 个RJ号: {rj_list}")
        query_metadata(rj_list)


def main():
    parser = argparse.ArgumentParser(description="ASMR Toolkit - ASMR工具集")
    parser.add_argument("input", nargs="*", help="RJ号/链接/包含RJ号的文本")
    parser.add_argument("--full", metavar="RJ", help="完整流程模式（获取元数据+AI提取时长+分割音频）")
    parser.add_argument("--audio", metavar="FILE", help="完整MP3文件路径")
    parser.add_argument("--output", metavar="DIR", help="分割输出目录")
    parser.add_argument("--api-key", metavar="KEY", help="AI API密钥")
    parser.add_argument("--model", default="xiaomi/mimo-v2-pro", help="AI模型名")

    args = parser.parse_args()

    if args.full:
        api_key = args.api_key or os.environ.get("OPENROUTER_API_KEY", "")
        run_full_pipeline(
            rj=args.full,
            audio_file=args.audio or "",
            output_dir=args.output or "",
            api_key=api_key,
            model=args.model,
        )
    elif args.input:
        text = " ".join(args.input)
        rj_list = extract_rj_numbers(text)
        if rj_list:
            query_metadata(rj_list)
        else:
            print("未找到RJ号")
    else:
        interactive_mode()


if __name__ == "__main__":
    main()
