"""Full Guangdong Intercity (广东城际) bus-style network.

These six lines support the Guangdong Intercity card / QR payment system (in
addition to 12306 ticketing).  The lists below are the complete current
station sequences, including stations in Foshan, Huizhou, Zhaoqing and
Qingyuan.  白云机场南 is temporarily skipped (飞站) and is therefore not
included; 广州东环 otherwise runs from 花都 to 番禺.
"""
from __future__ import annotations

BUS_LINES = [
    {
        "id": "ic:suishen",
        "name": "穗深城际",
        "short": "穗深城际",
        "color": "#d62828",
        "service_class": "bus_intercity",
        "dedicated": True,
        "stations": [
            "竹料", "钟落潭东", "九佛", "佛塱", "新龙", "镇龙", "永宁北", "永宁南", "新塘南",
            "中堂", "望牛墩", "东莞西", "洪梅", "东莞港", "厚街", "虎门北", "虎门东",
            "长安西", "长安", "沙井西", "福海西", "深圳机场北", "深圳机场",
        ],
    },
    {
        "id": "ic:guihui",
        "name": "广惠城际",
        "short": "广惠城际",
        "color": "#c2185b",
        "service_class": "bus_intercity",
        "dedicated": True,
        "stations": [
            "番禺", "广州长隆", "东环", "官桥北", "广州莲花山", "麻涌", "东莞西", "道滘",
            "西平西", "东城南", "寮步", "松山湖北", "大朗镇", "常平南", "常平东",
            "樟木头东", "银瓶", "沥林北", "陈江南", "惠环", "龙丰", "西湖东", "云山",
            "小金口", "惠州北",
        ],
    },
    {
        "id": "ic:guangzhao",
        "name": "广肇城际",
        "short": "广肇城际",
        "color": "#e76f51",
        "service_class": "bus_intercity",
        "dedicated": True,
        "stations": [
            "番禺", "陈村", "北滘西", "顺德北", "张槎", "佛山西", "狮山", "狮山北",
            "三水北", "云东海", "大旺", "四会", "鼎湖东", "鼎湖山", "端州", "肇庆",
        ],
    },
    {
        "id": "ic:guangqing",
        "name": "广清城际",
        "short": "广清城际",
        "color": "#6a994e",
        "service_class": "bus_intercity",
        "dedicated": True,
        "stations": [
            "广州白云", "白云湖", "江高", "神山", "花都", "乐同", "狮岭", "银盏", "龙塘镇",
            "清城", "燕湖", "洲心", "飞霞",
        ],
    },
    {
        "id": "ic:donghuan",
        "name": "广州东环城际",
        "short": "广州东环",
        "color": "#2a9d8f",
        "service_class": "bus_intercity",
        "dedicated": True,
        "stations": [
            "花都", "花城街", "花山镇", "白云机场北", "白云机场东", "竹料", "帽峰山",
            "大源", "龙洞", "岑村", "科韵路", "琶洲", "广州大学城", "大石东", "番禺",
        ],
    },
    {
        "id": "ic:palian",
        "name": "琶莲城际",
        "short": "琶莲城际",
        "color": "#7b2cbf",
        "service_class": "bus_intercity",
        "dedicated": True,
        "stations": ["琶洲", "深井", "化龙南", "广州莲花山"],
    },
]

BUS_STATION_NAMES = frozenset(name for line in BUS_LINES for name in line["stations"])
