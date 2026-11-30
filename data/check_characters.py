# -*- coding: utf-8 -*-
"""可重复运行的人物数据校验脚本：python data/check_characters.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from data.characters import all_characters
from data.quality import validate_characters


def main():
    characters = all_characters()
    validate_characters(characters)
    locations = sum(len(c["locations"]) for c in characters)
    points = sum(len(c["turning_points"]) for c in characters)
    anchored = sum(
        1 for c in characters for p in c["turning_points"] if p.get("anchor_year") is not None
    )
    print(f"人物 {len(characters)} 位 · 地点 {locations} 个 · 转折点 {points} 个")
    print(f"有地图锚点 {anchored} 个 · 无落点 {points - anchored} 个")
    print("校验通过。")


if __name__ == "__main__":
    main()
