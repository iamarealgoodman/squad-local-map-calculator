"""Data mirrors used by the local map cache."""

DATA_SOURCES = (
    {
        'label': 'Gitee 数据仓库',
        'root': 'https://gitee.com/geng_shen_admin/squad-local-map-data/raw/main/mortar',
        'kind': 'owned',
    },
    {
        'label': 'GitHub 数据仓库',
        'root': 'https://raw.githubusercontent.com/iamarealgoodman/squad-local-map-data/main/mortar',
        'kind': 'owned',
    },
    {
        'label': '中文社区旧数据',
        'root': 'https://www.squad.wiki/mortar',
        'kind': 'community',
    },
)


def source_url(source, relative):
    return f"{source['root'].rstrip('/')}/{relative.lstrip('/')}"
