"""Describe changes between two published map and weapon catalogs."""
from datetime import datetime
import json


MAP_FIELDS = {
    'cn': '中文名称', 'name': '英文名称', 'alias': '地图别名', 'key': '地图标识',
    'w': '宽度（米）', 'h': '高度（米）', 'bounds': '地图坐标边界',
    'boundsDeltaM': '边界偏差（米）', 'grid': '坐标网格', 'layers': '图层数量',
    'baseSource': '底图来源', 'baseSourceSha256': '底图哈希',
    'img': '底图资源', 'img.tiles': '分块底图', 'img.tiles.v': '分块底图版本',
    'img.px': '底图分辨率', 'height': '标准高度图', 'height16': '高精度高度图',
    'height16.v': '高精度高度图版本', 'height16.g1': '1 米高度数据',
    'height16.g2': '2 米高度数据', 'build': '索引版本', 'built': '构建时间',
    'source': '地图数据来源', 'v': '索引格式版本', 'merged': '资源合并信息',
}
WEAPON_FIELDS = {
    'velocity': '炮弹初速（米/秒）', 'moa': '散布角（角分）',
    'minDistance': '最小距离（米）', 'gravityScale': '重力系数',
    'minElevation': '仰角范围（度）', 'heightOffset': '发射高度偏移（米）',
    'angleOffset': '仰角偏移（度）', 'angleType': '弹道类型',
    'projectileLifespan': '炮弹寿命（秒）', 'elevationPrecision': '仰角精度',
    'unit': '角度单位', 'type': '武器类别', 'deceleration': '减速参数',
    'decelerationTime': '减速时间', 'explosionDamage': '爆炸伤害',
    'explosionRadius': '爆炸半径（米）', 'explosionDistanceFromImpact': '爆炸高度（米）',
    'damageFallOff': '伤害衰减系数',
}
MISSING = object()


def display_value(value):
    if value is MISSING:
        return '无'
    if isinstance(value, str):
        return value or '空'
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, separators=(', ', ': '))
        if len(text) > 240:
            return f'{len(value)} 项（内容较长）'
        return text
    return str(value)


def field_name(path, names):
    if path in names:
        return names[path]
    parent, _, child = path.rpartition('.')
    return f'{field_name(parent, names)} / {child}' if parent else path


def field_changes(before, after, names, path=''):
    if before == after:
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        changes = []
        for key in sorted(before.keys() | after.keys()):
            changes.extend(field_changes(before.get(key, MISSING), after.get(key, MISSING),
                                         names, f'{path}.{key}' if path else key))
        return changes
    label = field_name(path, names)
    old, new = display_value(before), display_value(after)
    if old == new:
        return [f'{label}：内容已变更（{old}）']
    return [f'{label}：{old} → {new}']


def compare_items(before, after, key, title, details):
    old = {key(item): item for item in before}
    new = {key(item): item for item in after}
    records = []
    for identifier in sorted(old.keys() | new.keys()):
        previous, current = old.get(identifier), new.get(identifier)
        if previous is None:
            records.append({'title': title(current), 'kind': '新增', 'details': []})
        elif current is None:
            records.append({'title': title(previous), 'kind': '移除', 'details': []})
        else:
            changes = details(previous, current)
            if changes:
                records.append({'title': title(current), 'kind': '修改', 'details': changes})
    return records


def weapon_changes(before, after):
    changes = field_changes({k: v for k, v in before.items() if k != 'shells'},
                            {k: v for k, v in after.items() if k != 'shells'}, WEAPON_FIELDS)
    shells = compare_items(before.get('shells', []), after.get('shells', []),
                           lambda shell: shell['name'], lambda shell: shell['name'],
                           lambda old, new: field_changes(old, new, WEAPON_FIELDS))
    for shell in shells:
        changes.append(f'弹种 {shell["title"]} · {shell["kind"]}')
        changes.extend(f'  {detail}' for detail in shell['details'])
    return changes


def compare_catalogs(old_index, new_index, old_weapons, new_weapons, weapon_names):
    maps = compare_items(old_index['maps'], new_index['maps'], lambda item: item['slug'],
                         lambda item: f'{item.get("cn", item["slug"])} · {item["name"]}',
                         lambda old, new: field_changes(old, new, MAP_FIELDS))

    def weapon_title(item):
        name = weapon_names.get(item['name'], item['name'])
        if item.get('mod'):
            name += f'（{item["mod"]}）'
        if item.get('mod') or item.get('deceleration'):
            name += ' · 暂不支持本地解算'
        return name

    weapons = compare_items(old_weapons, new_weapons,
                            lambda item: (item['name'], item.get('mod') or ''),
                            weapon_title, weapon_changes)
    catalog = field_changes({k: v for k, v in old_index.items() if k != 'maps'},
                            {k: v for k, v in new_index.items() if k != 'maps'}, MAP_FIELDS)
    return {'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'old_build': str(old_index.get('build', '')), 'new_build': str(new_index.get('build', '')),
            'maps': maps, 'weapons': weapons, 'catalog': catalog}
