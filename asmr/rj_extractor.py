#!/usr/bin/env python3
"""
RJ号提取模块
从任意文本、URL或剪贴板内容中提取RJ号。
支持连续无分隔的RJ号、DLSite链接、asmr-300链接等。
"""

import re


def extract_rj_numbers(text: str) -> list[str]:
    """从任意文本中提取所有RJ号（去重，保持顺序）。

    匹配规则：RJ紧接6到8位纯数字，不区分大小写。
    支持输入：
      - 单个RJ号: "RJ01552180"
      - DLSite链接: "https://www.dlsite.com/maniax/work/=/product_id/RJ01552180.html"
      - asmr-300链接: "https://asmr-300.com/work/RJ01552180?path=..."
      - 连续无空格: "RJ01552180RJ01552181RJ01552183"
      - 混合文本: 任意包含RJ\\d{6,8}的内容

    Args:
        text: 任意输入文本

    Returns:
        去重后的RJ号列表（大写），保持出现顺序
    """
    matches = re.findall(r'RJ(\d{6,8})', text, re.IGNORECASE)
    seen = set()
    result = []
    for num in matches:
        rj = f"RJ{num}"
        if rj not in seen:
            seen.add(rj)
            result.append(rj)
    return result


# --- 快速测试 ---
if __name__ == "__main__":
    tests = [
        "RJ01552180",
        "https://www.dlsite.com/maniax/work/=/product_id/RJ01552180.html",
        "https://asmr-300.com/work/RJ01552180?path=%5B%2203%EF%BC%9Amp3%22%5D#work-tree",
        "RJ01552180RJ01552181RJ01552183",
        "https://asmr-300.com/work/RJ01552180?path=xxxhttps://www.dlsite.com/maniax/work/=/product_id/RJ01552180.html",
        "rj123456 and RJ01020304 mixed RJ01552180RJ01552180",
    ]
    for t in tests:
        print(f"输入: {t}")
        print(f"提取: {extract_rj_numbers(t)}")
        print()
