# -*- coding: utf-8 -*-
"""人物头像对照表：人物 id -> static/img/avatars 下的文件名

这是全站唯一的一份头像映射。「心声对话」「人生地图」「3D 地图」都应该从这里取，
不要在页面里各写一套硬编码。

新增头像时只在这里补一行；名字对不上人物时宁可不写，页面会回退到原来的占位显示。
文件名写错或文件被删掉时，filename() 会返回空串，不会让页面出现破图。
"""

from __future__ import annotations

import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AVATAR_DIR = os.path.join(BASE_DIR, "static", "img", "avatars")

AVATARS: dict[str, str] = {
    # 古代
    "shangguan-wan-er": "上官婉儿.jpg",
    "hua-tuo": "华佗.jpg",
    "sima-qian": "司马迁.jpg",
    "qu-yuan": "屈原.jpg",
    "yue-fei": "岳飞.jpg",
    "kangxi": "康熙.jpg",
    "cao-cao": "曹操.jpg",
    "libai": "李白.jpg",
    "wu-zetian": "武则天.jpg",
    "xuanzang": "玄奘.jpg",
    "wang-zhaojun": "王昭君.jpg",
    "wang-wei": "王维.jpg",
    "qin-shi-huang": "秦始皇.jpg",
    "hua-mulan": "花木兰.jpg",
    "cai-wenji": "蔡文姬.jpg",
    "zhuge-liang": "诸葛亮.jpg",
    # 近代 / 现代
    "voltaire": "伏尔泰.jpg",
    "columbus": "哥伦布.jpg",
    "curie": "居里夫人.jpg",
    "eileen-chang": "张爱玲.jpg",
    "napoleon-bonaparte": "拿破仑.jpg",
    "lin-huiyin": "林徽因.jpg",
    "albert-einstein": "爱因斯坦.jpg",
    "isaac-newton": "牛顿.jpg",
    "qiu-jin": "秋瑾.jpg",
    "michelangelo": "米开朗基罗.jpg",
    "lao-she": "老舍.jpg",
    "beethoven": "贝多芬.jpg",
    "davinci": "达芬奇.jpg",
    "elonmusk": "马斯克.jpg",     # 人物卡全名是「埃隆·马斯克」，头像是简称
    "luxun": "鲁迅.jpg",
    # 2026-11 新增
    # 中国人物
    "bing-xin": "冰心.jpg",
    "cai-lun": "蔡伦.jpg",
    "du-fu": "杜甫.jpg",
    "li-qingzhao": "李清照.jpg",
    "li-shizhen": "李时珍.jpg",
    "li-shimin": "李世民.jpg",
    "liang-qichao": "梁启超.jpg",
    "lin-zexu": "林则徐.jpg",
    "sushi": "苏轼.jpg",
    "wangyangming": "王阳明.jpg",
    "wen-tianxiang": "文天祥.jpg",
    "xin-qiji": "辛弃疾.jpg",
    "yuan-longping": "袁隆平.jpg",
    "zhangqian": "张骞.jpg",
    "zhenghe": "郑和.jpg",
    "zhu-shuzhen": "朱淑真.jpg",
    "zhu-yuanzhang": "朱元璋.jpg",
    # 外国人物
    "alan-turing": "图灵.jpg",           # id 用英文名
    "abraham-lincoln": "林肯.jpg",        # id 用英文全名
    "charles-darwin": "达尔文.jpg",
    "galileo-galilei": "伽利略.jpg",
    "helenkeller": "海伦·凯勒.jpg",       # id 连写、文件名带间隔号
    "leo-tolstoy": "托尔斯泰.jpg",
    "mahatma-gandhi": "甘地.jpg",
    "mandela": "曼德拉.jpg",
    "queen-victoria": "维多利亚女王.jpg",
    "socrates": "苏格拉底.jpg",
    "vincent-van-gogh": "梵高.jpg",
    "william-shakespeare": "莎士比亚.jpg",
    "winston-churchill": "丘吉尔.jpg",
    # 2026-11 第二批新增
    # 中国人物
    "ding-ling": "丁玲.jpg",
    "hua-luogeng": "华罗庚.jpg",
    "li-siguang": "李四光.jpg",
    "lin-qiaozhi": "林巧稚.jpg",
    "liu-bang": "刘邦.jpg",
    "liu-zongyuan": "柳宗元.jpg",
    "mei-lanfang": "梅兰芳.jpg",
    "nan-rendong": "南仁东.jpg",
    "ouyang-xiu": "欧阳修.jpg",
    "song-yingxing": "宋应星.jpg",
    "yang-jiang": "杨绛.jpg",
    "zhuo-wenjun": "卓文君.jpg",
    "jobs": "乔布斯.jpg",                  # 库里同一个人有两条记录，这里按 id 分别挂
    "stevejobs": "史蒂夫·乔布斯.jpg",
    # 外国人物
    "plato": "柏拉图.jpg",
    "peter-the-great": "彼得大帝.jpg",
    "richard-feynman": "费曼.jpg",         # id 用英文全名
    "ernest-hemingway": "海明威.jpg",
    "stephen-hawking": "霍金.jpg",
    "franklin-d-roosevelt": "罗斯福.jpg",
    "magellan": "麦哲伦.jpg",
    "joan-of-arc": "圣女贞德.jpg",
    "mother-teresa": "特蕾莎修女.jpg",
    "coco-chanel": "香奈儿.jpg",
    "aristotle": "亚里士多德.jpg",
    "alexander-the-great": "亚历山大大帝.jpg",
    "victor-hugo": "雨果.jpg",
    # 2026-11 第三批新增
    # 中国人物
    "bai-juyi": "白居易.jpg",
    "ban-chao": "班超.jpg",
    "ban-gu": "班固.jpg",
    "ban-zhao": "班昭.jpg",
    "bi-sheng": "毕昇.jpg",
    "emperor-wu-of-han": "汉武帝.jpg",
    "liu-xiu": "刘秀.jpg",
    "shen-kuo": "沈括.jpg",
    "su-wu": "苏武.jpg",
    "sun-simiao": "孙思邈.jpg",
    "tang-yin": "唐寅.jpg",
    "wang-anshi": "王安石.jpg",
    "wang-xizhi": "王羲之.jpg",
    "wu-daozi": "吴道子.jpg",
    "xie-daoyun": "谢道韫.jpg",
    "xu-guangqi": "徐光启.jpg",
    "xuxiake": "徐霞客.jpg",
    "zhang-heng": "张衡.jpg",
    "zhang-juzheng": "张居正.jpg",
    "zhang-zhongjing": "张仲景.jpg",
    "zu-chongzhi": "祖冲之.jpg",
    # 外国人物
    "hippocrates": "希波克拉底.jpg",
    "catherine-the-great": "叶卡捷琳娜二世.jpg",
    "battuta": "伊本・白图泰.jpg",        # 文件名用片假名中点「・」，与人物名里的间隔号不同
    "elizabeth-i": "伊丽莎白一世.jpg",
}


def filename(pid: str) -> str:
    """该人物头像的文件名；没有对应头像或文件缺失时返回空串。"""
    name = AVATARS.get((pid or "").strip(), "")
    if not name:
        return ""
    if not os.path.isfile(os.path.join(AVATAR_DIR, name)):
        return ""
    return name


def static_path(pid: str) -> str:
    """头像相对 static 的路径，可直接交给 url_for('static', filename=...)；没有则返回空串。"""
    name = filename(pid)
    return f"img/avatars/{name}" if name else ""
