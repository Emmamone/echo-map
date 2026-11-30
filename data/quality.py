# -*- coding: utf-8 -*-
"""人物数据清洗与校验。

在 characters.py 合并主卡与 added_characters 之后统一执行：
1. 过滤「全球 / 多地 / 各地」和经纬度同时贴近 0 的幽灵站点；
2. 按 年份 + 名称 + 坐标 去重，再合并同年同名条目；
3. 为每个转折点确定唯一的地图锚点（anchor_year），没有可靠落点时置空；
4. 校验坐标范围、0 坐标、同年重复和地点数量。
"""

GHOST_NAMES = {'全球', '多地', '各地'}
GHOST_EPS = 0.05

# 66 个「没有同年站点」的转折点逐条人工判定结果。
# ('anchor', 站点年份, 名称提示) —— 吸附到该年份的路线上站；
# ('fix', lat, lng)              —— 直接修正到可靠的实地坐标，但不吸附（anchor_year 为空）；
# ('none',)                       —— 地点不可靠，坐标置空，不落图。
TP_OVERRIDES = {
    ('luxun', '1918'): ('anchor', '1912', '北京'),
    ('luxun', '1926'): ('anchor', '1912', '北京'),
    ('curie', '1898'): ('fix', 48.86, 2.35),
    ('curie', '1906'): ('anchor', '1910', '巴黎'),
    ('curie', '1911'): ('anchor', '1903', '斯德哥尔摩'),
    ('helenkeller', '1882'): ('anchor', '1880', '塔斯坎比亚'),
    ('helenkeller', '1904'): ('anchor', '1900', '剑桥'),
    ('tuyouyou', '1971'): ('anchor', '1972', '北京'),
    ('xuxiake', '1636'): ('anchor', '1637', '桂林'),
    ('libai', '759'): ('anchor', '758', '夜郎'),
    ('du-fu', '755'): ('anchor', '746', '长安'),
    ('ernest-hemingway', '1954'): ('none',),
    ('michelangelo', '1527'): ('anchor', '1529', '佛罗伦萨'),
    ('mother-teresa', '1946'): ('none',),
    ('nikola-tesla', '1888'): ('anchor', '1884', '纽约'),
    ('nikola-tesla', '1900'): ('anchor', '1901', '纽约'),
    ('lin-qiaozhi', '1949'): ('fix', 39.91, 116.42),
    ('stephen-hawking', '1985'): ('anchor', '1988', '剑桥'),
    ('coco-chanel', '1939'): ('anchor', '1935', '巴黎'),
    ('andrew-carnegie', '1865'): ('fix', 40.44, -79.99),
    ('zhan-tianyou', '1905'): ('anchor', '1909', '北京'),
    ('li-qingzhao', '1134'): ('anchor', '1132', '杭州'),
    ('mei-lanfang', '1945'): ('anchor', '1942', '上海'),
    ('thomas-edison', '1914'): ('anchor', '1892', '西奥兰治'),
    ('marco-polo', '1298'): ('fix', 44.41, 8.93),
    ('shen-congwen', '1981'): ('anchor', '1988', '北京'),
    ('yang-jiang', '2003'): ('anchor', '2016', '北京'),
    ('hans-christian-andersen', '1843'): ('fix', 55.68, 12.57),
    ('yuan-longping', '1961'): ('fix', 27.30, 110.10),
    ('hua-luogeng', '1930'): ('fix', 31.74, 119.58),
    ('hua-luogeng', '1950'): ('anchor', '1931', '北京'),
    ('john-d-rockefeller', '1911'): ('anchor', '1892', '纽约'),
    ('john-d-rockefeller', '1913'): ('anchor', '1921', '北京'),
    ('neil-armstrong', '1994'): ('anchor', '1971', '辛辛那提'),
    ('alexander-fleming', '1941'): ('anchor', '1945', '伦敦'),
    ('ji-xianlin', '1966'): ('anchor', '1950', '北京'),
    ('aristotle', '前323'): ('anchor', '前322', '哈尔基斯'),
    ('xu-zhimo', '1928'): ('fix', 52.20, 0.12),
    ('bing-xin', '1966'): ('anchor', '1980', '北京'),
    ('xu-beihong', '1946'): ('fix', 39.90, 116.40),
    ('ba-jin', '1978'): ('anchor', '1986', '上海'),
    ('nicolaus-copernicus', '1514'): ('anchor', '1512', '弗龙堡'),
    ('immanuel-kant', '1794'): ('anchor', '1790', '柯尼斯堡'),
    ('sun-simiao', '670'): ('anchor', '682', '华原'),
    ('mao-yisheng', '1953'): ('anchor', '1949', '杭州'),
    ('he-zehui', '1969'): ('anchor', '1948', '北京'),
    ('li-siguang', '1966'): ('anchor', '1971', '北京'),
    ('su-buqing', '1966'): ('anchor', '1952', '上海'),
    ('huang-lingyi', '2001'): ('anchor', '2002', '北京'),
    ('xie-daoyun', '400'): ('anchor', '399', '会稽'),
    ('archimedes', '前214'): ('anchor', '前212', '叙拉古'),
    ('jane-austen', '1811'): ('anchor', '1809', '乔顿'),
    ('frida-kahlo', '1926'): ('anchor', '1925', '墨西哥城'),
    ('zhuge-liang', '223'): ('fix', 31.02, 109.47),
    ('zhu-yuanzhang', '1392'): ('anchor', '1398', '南京'),
    ('kangxi', '1673'): ('anchor', '1669', '北京'),
    ('emperor-wu-of-han', '前91'): ('anchor', '前87', '长安'),
    ('peter-the-great', '1718'): ('anchor', '1703', '圣彼得堡'),
    ('xin-qiji', '1181'): ('anchor', '1188', '上饶'),
    ('wang-wei', '760'): ('anchor', '761', '辋川'),
    ('zhang-heng', '136'): ('anchor', '138', '洛阳'),
    ('george-washington', '1783'): ('anchor', '1781', '约克镇'),
    ('isaac-newton', '1666'): ('anchor', '1665', '伍尔索普'),
    ('albert-einstein', '1939'): ('anchor', '1940', '普林斯顿'),
    ('victor-hugo', '1862'): ('anchor', '1855', '根西岛'),
    ('cai-yuanpei', '1923'): ('anchor', '1917', '北京'),
}


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _near_zero(lat, lng):
    return lat is not None and lng is not None and abs(lat) < GHOST_EPS and abs(lng) < GHOST_EPS


def _is_ghost(location):
    if str(location.get('name', '')).strip() in GHOST_NAMES:
        return True
    return _near_zero(_number(location.get('lat')), _number(location.get('lng')))


def _replace_jane_global(location):
    """珍妮·古道尔 1986 的「全球」条目落到贡贝研究站；2020 仍按全球性质过滤。"""
    if str(location.get('year')) == '1986' and str(location.get('name', '')).strip() in GHOST_NAMES:
        location.update({
            'name': '贡贝（坦桑尼亚）',
            'lat': -4.65,
            'lng': 29.63,
        })


def _dedupe_locations(locations):
    exact = set()
    unique = []
    for location in locations:
        key = (
            str(location.get('year')),
            str(location.get('name')),
            round(_number(location.get('lat')) or 0, 4),
            round(_number(location.get('lng')) or 0, 4),
        )
        if key in exact:
            continue
        exact.add(key)
        unique.append(location)

    # 同年同名只保留首条（如莎士比亚 1599 伦敦、花木兰「?」故乡的轻微坐标出入）。
    seen_year_name = set()
    result = []
    for location in unique:
        key = (str(location.get('year')), str(location.get('name')))
        if key in seen_year_name:
            continue
        seen_year_name.add(key)
        result.append(location)
    return result


def _coord_gap(point, location):
    lat = _number(point.get('lat'))
    lng = _number(point.get('lng'))
    if lat is None or lng is None:
        return None
    return abs(lat - _number(location.get('lat'))) + abs(lng - _number(location.get('lng')))


def _pick_location(candidates, hint, point):
    if hint:
        for location in candidates:
            if hint in str(location.get('name', '')):
                return location
    best = candidates[0]
    best_gap = None
    for location in candidates:
        gap = _coord_gap(point, location)
        if gap is None:
            continue
        if best_gap is None or gap < best_gap:
            best, best_gap = location, gap
    return best


def _resolve_point(character, point, locations):
    point['lat'] = _number(point.get('lat'))
    point['lng'] = _number(point.get('lng'))
    year_text = str(point.get('year'))
    candidates = [location for location in locations if str(location.get('year')) == year_text]
    if candidates:
        anchor = _pick_location(candidates, None, point)
        point['anchor_year'] = str(anchor.get('year'))
        point['lat'] = _number(anchor.get('lat'))
        point['lng'] = _number(anchor.get('lng'))
        return

    override = TP_OVERRIDES.get((character.get('id'), year_text))
    if override and override[0] == 'anchor':
        _, anchor_year, hint = override
        same_year = [location for location in locations if str(location.get('year')) == str(anchor_year)]
        if same_year:
            anchor = _pick_location(same_year, hint, point)
            point['anchor_year'] = str(anchor.get('year'))
            point['lat'] = _number(anchor.get('lat'))
            point['lng'] = _number(anchor.get('lng'))
            return
    if override and override[0] == 'fix':
        point['anchor_year'] = None
        point['lat'] = round(override[1], 2)
        point['lng'] = round(override[2], 2)
        return
    if override and override[0] == 'none':
        point['anchor_year'] = None
        point['lat'] = None
        point['lng'] = None
        return

    # 没有同年站点、也没有人工结论时，宁可不上图，也不用坐标或年份去猜。
    point['anchor_year'] = None


def normalize_characters(characters):
    for character in characters:
        if character.get('id') == 'jane-goodall':
            for location in character.get('locations', []):
                _replace_jane_global(location)
        character['locations'] = _dedupe_locations([
            location for location in character.get('locations', [])
            if not _is_ghost(location)
        ])
        locations = character['locations']
        for point in character.get('turning_points', []):
            _resolve_point(character, point, locations)


def validate_characters(characters):
    errors = []
    for character in characters:
        name = character.get('name') or character.get('id')
        locations = character.get('locations') or []
        if len(locations) < 2:
            errors.append(f'{name}：地点少于 2 个（{len(locations)}）')

        exact = set()
        year_name = set()
        for location in locations:
            lat = _number(location.get('lat'))
            lng = _number(location.get('lng'))
            label = f"{location.get('year')}·{location.get('name')}"
            if lat is None or lng is None:
                errors.append(f'{name}：{label} 缺少经纬度')
            else:
                if not -90 <= lat <= 90 or not -180 <= lng <= 180:
                    errors.append(f'{name}：{label} 坐标越界（{lat},{lng}）')
                if _near_zero(lat, lng):
                    errors.append(f'{name}：{label} 坐标为 0（{lat},{lng}）')
            if str(location.get('name', '')).strip() in GHOST_NAMES:
                errors.append(f'{name}：{label} 仍是全球/多地类地点')
            key = (str(location.get('year')), str(location.get('name')), round(lat or 0, 4), round(lng or 0, 4))
            if key in exact:
                errors.append(f'{name}：{label} 同年同坐标重复')
            exact.add(key)
            key_name = (str(location.get('year')), str(location.get('name')))
            if key_name in year_name:
                errors.append(f'{name}：{label} 同一人物同年重复')
            year_name.add(key_name)

        location_years = {str(location.get('year')) for location in locations}
        for point in character.get('turning_points', []):
            label = f"{point.get('year')}·{point.get('title')}"
            if 'anchor_year' not in point:
                errors.append(f'{name}：{label} 未经过锚点处理')
                continue
            anchor = point.get('anchor_year')
            if anchor is not None and str(anchor) not in location_years:
                errors.append(f'{name}：{label} 锚点年份 {anchor} 不在路线站点中')
            lat = _number(point.get('lat'))
            lng = _number(point.get('lng'))
            if lat is not None and lng is not None:
                if not -90 <= lat <= 90 or not -180 <= lng <= 180:
                    errors.append(f'{name}：{label} 坐标越界（{lat},{lng}）')
                if _near_zero(lat, lng):
                    errors.append(f'{name}：{label} 坐标为 0（{lat},{lng}）')

    if errors:
        raise ValueError('人物数据校验未通过：\n' + '\n'.join(errors))
