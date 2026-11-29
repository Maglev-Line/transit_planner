"""数据模型：线路、方向、城市库、行程方案。

所有数据以 JSON 形式存储（人类可读、可手工编辑）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict, fields
from pathlib import Path
from typing import Any

# 交通类型常量
TYPE_METRO = "metro"          # 地铁
TYPE_SUBURBAN = "suburban"    # 市域铁路
TYPE_TRAM = "tram"            # 有轨电车
TYPE_MONORAIL = "monorail"    # 单轨
TYPE_CLOUDRAIL = "cloudrail"  # 比亚迪云巴
TYPE_BUS = "bus"              # 公交
TYPE_RAIL = "national_rail"   # 国家铁路
TYPE_MAGLEV = "maglev"        # 磁浮
TYPE_FERRY = "ferry"          # 轮渡
TYPE_CABLEWAY = "cableway"    # 索道（缆车）
TYPE_APM = "apm"              # 自动旅客捷运（APM）

TYPE_LABELS = {
    TYPE_METRO: "地铁",
    TYPE_SUBURBAN: "市域铁路",
    TYPE_TRAM: "有轨电车",
    TYPE_MONORAIL: "单轨",
    TYPE_CLOUDRAIL: "比亚迪云巴",
    TYPE_BUS: "公交",
    TYPE_RAIL: "国家铁路",
    TYPE_MAGLEV: "磁浮",
    TYPE_FERRY: "轮渡",
    TYPE_CABLEWAY: "索道",
    TYPE_APM: "APM",
}


def type_display(key: str) -> str:
    """交通类型的显示文字：内置类型查表；用户自定义类型直接以名称为 key。"""
    return TYPE_LABELS.get(key, key)


def all_type_keys() -> list[str]:
    """内置交通类型 key 列表（含轮渡/索道/APM）。"""
    return list(TYPE_LABELS)


class LineError(Exception):
    pass


@dataclass
class Direction:
    """一个乘车方向，用『终点站』命名（如：富锦路方向）。"""
    label: str
    terminal: str | None = None   # 终点站名；环线等可为 None
    reverse: bool = False         # 沿站表反向运行（环线/自定义方向用）

    @property
    def display(self) -> str:
        return self.label


@dataclass
class StationRef:
    """『系统 + 站名』引用。

    分系统后，站名的唯一标识是 (系统, 站名)：同一系统内同名才是同一座车站，
    不同系统的同名站是两座车站（如需换乘须在 transfers 中转乘站组里登记）。
    旧版数据只有站名，此时 system 为空串，表示「未分系统」。
    """
    station: str = ""
    system: str = ""

    def to_dict(self) -> dict:
        return {"station": self.station, "system": self.system}

    @classmethod
    def from_dict(cls, data: dict | str) -> "StationRef":
        if isinstance(data, str):        # 兼容旧格式：转乘站组只写站名
            return cls(station=data, system="")
        return cls(station=str(data.get("station", "")), system=str(data.get("system", "")))


@dataclass
class StationSystem:
    """只录入站名、没有线路数据的『强互通』系统（如 国家铁路系统 / 广东城际系统）。

    这类系统内的车站按站名互通（国铁/城际站名即站点），用于手动行程段的站名识别与转乘判定。
    """
    type: str = ""
    stations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"type": self.type, "stations": list(self.stations)}

    @classmethod
    def from_dict(cls, data: dict) -> "StationSystem":
        return cls(type=str(data.get("type", "")), stations=[str(x) for x in data.get("stations", [])])


@dataclass
class Line:
    """一条线路。stations 为有序站表，travel_minutes[i] 为 stations[i]->stations[i+1] 的时长(分钟)。"""
    id: str
    name: str
    short_name: str = ""
    type: str = TYPE_METRO
    color: str = "#888888"
    color2: str = ""        # 副色（双色标志色，如国铁黑白、上海磁浮）
    operator: str = ""
    stations: list[str] = field(default_factory=list)
    travel_minutes: list[float] = field(default_factory=list)
    headway_rush: float = 10.0     # 高峰发车间隔(分钟)
    headway_normal: float = 15.0   # 平峰发车间隔(分钟)
    first_train: str = ""
    last_train: str = ""
    ring: bool = False
    directions: list[Direction] = field(default_factory=list)
    system: str = ""        # 所属运营系统（如 地铁系统 / 磁浮系统）；旧数据为空串
    # 本程序尚未识别的线路字段（如 express 大站车 / direction_stops 方向站表），读写时原样保留
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.directions and len(self.stations) >= 2:
            first, last = self.stations[0], self.stations[-1]
            if self.ring:
                self.directions = [
                    Direction(label=f"{first} → {last}", terminal=None, reverse=False),
                    Direction(label=f"{last} → {first}", terminal=None, reverse=True),
                ]
            else:
                self.directions = [
                    Direction(label=f"{last}方向", terminal=last, reverse=False),
                    Direction(label=f"{first}方向", terminal=first, reverse=False),
                ]
        if not self.short_name:
            self.short_name = self.name

    @property
    def type_label(self) -> str:
        return TYPE_LABELS.get(self.type, self.type)

    @property
    def headway_text(self) -> str:
        """发车班次文字（不写等车时间）。0 表示「不定班」（无固定间隔）。"""
        r, n = self.headway_rush, self.headway_normal
        if r <= 0 or n <= 0:
            return "不定班"
        if r == n:
            return f"{fmt_minutes(r)}一班"
        return f"高峰{fmt_minutes(r)}一班 / 平峰{fmt_minutes(n)}一班"

    def station_index(self, station: str) -> int:
        try:
            return self.stations.index(station)
        except ValueError:
            raise LineError(f"线路 {self.name} 不包含站点 {station}")

    def direction_index(self, label: str) -> int:
        for i, d in enumerate(self.directions):
            if d.label == label:
                return i
        raise LineError(f"线路 {self.name} 不存在方向 {label}")

    def to_dict(self) -> dict:
        d = asdict(self)
        d.update(d.pop("extra", None) or {})
        if not d.get("system"):
            d.pop("system", None)  # 旧数据未分系统：不写空字段，保持文件原样
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "Line":
        data = dict(data)
        data["directions"] = [Direction(**x) for x in (data.get("directions") or [])]
        known = {f.name for f in fields(cls)}
        extra = {k: v for k, v in data.items() if k not in known}
        kwargs = {k: v for k, v in data.items() if k in known}
        return cls(extra=extra, **kwargs)


@dataclass
class City:
    """一个城市的线路库。"""
    name: str
    region: str = ""
    version: str = "1.0"
    lines: list[Line] = field(default_factory=list)
    external_walks: dict[str, float] = field(default_factory=dict)  # "A|B" -> 步行分钟
    systems: list[str] = field(default_factory=list)
    # 本城市库内出现的运营系统名（分系统后，同一站名可属于不同系统）。
    station_systems: dict[str, StationSystem] = field(default_factory=dict)
    # 只录入站名的『强互通』系统（国家铁路系统 / 广东城际系统）：无线路数据，站名即可互通。
    combined_shared_stations: list[str] = field(default_factory=list)
    # 组合城市中共用站名：同名但分属不同城市/系统，不能并作一座车站，换乘按「转乘」处理。
    transfers: list[list[StationRef]] = field(default_factory=list)
    # 转乘站组：同一地点、换乘须出闸/换系统的车站集合（可能是同名不同系统，也可能异名）。
    aliases: list[list[str]] = field(default_factory=list)
    # 同站异名组：同一车站、同一付费系统、仅名称不同（如广州"西塱"↔广佛线"西朗"），
    # 换乘不出闸，按同站换乘（步行 0 分钟）处理。
    extra: dict[str, Any] = field(default_factory=dict)
    # 本程序尚未识别的城市级字段（如 through_services 跨线车），读写时原样保留
    combined: bool = field(default=False, compare=False)
    # 运行时标记：由多个城市在内存合并出来的虚拟城市，不落盘

    def line(self, line_id: str) -> Line:
        for ln in self.lines:
            if ln.id == line_id:
                return ln
        raise LineError(f"城市 {self.name} 中不存在线路 {line_id}")

    def lines_serving(self, station: str) -> list[Line]:
        return [ln for ln in self.lines if station in ln.stations]

    def all_system_names(self) -> list[str]:
        """城市库中出现的全部系统名（声明的 + 线路使用的 + 仅录站名的），去重保序。"""
        names: list[str] = []
        candidates = [*self.systems, *self.station_systems, *(ln.system for ln in self.lines)]
        for name in candidates:
            if name and name not in names:
                names.append(name)
        return names

    def systems_of_station(self, station: str) -> list[str]:
        """某站名可能归属的全部系统（可能不止一个：不同系统的同名车站）。"""
        out: list[str] = []
        for ln in self.lines:
            if ln.system and station in ln.stations and ln.system not in out:
                out.append(ln.system)
        for sys_name, ss in self.station_systems.items():
            if station in ss.stations and sys_name not in out:
                out.append(sys_name)
        return out

    def system_of_station(self, station: str) -> str:
        """站名唯一归属的系统；同名跨系统等无法唯一确定时返回空串（表示未知）。"""
        names = self.systems_of_station(station)
        return names[0] if len(names) == 1 else ""

    def is_mutual_system(self, system: str) -> bool:
        """是否为仅录站名的『强互通』系统（国家铁路系统 / 广东城际系统等）。"""
        return bool(system) and system in self.station_systems

    def station_names(self) -> list[str]:
        """全部站名（线路站点 + 仅录站名的系统站点），去重保序。"""
        seen: dict[str, None] = {}
        for ln in self.lines:
            for s in ln.stations:
                seen.setdefault(s)
        for ss in self.station_systems.values():
            for s in ss.stations:
                seen.setdefault(s)
        return list(seen)

    def lines_by_system(self) -> list[tuple[str, list[Line]]]:
        """按运营系统分组线路（顺序同 all_system_names，未分系统的线路排在最后）。"""
        groups: dict[str, list[Line]] = {}
        for ln in self.lines:
            groups.setdefault(ln.system, []).append(ln)
        order = [s for s in self.all_system_names() if s in groups]
        if "" in groups:
            order.append("")
        return [(s, groups[s]) for s in order]

    def to_dict(self) -> dict:
        doc: dict[str, Any] = {
            "city": self.name,
            "region": self.region,
            "version": self.version,
        }
        if self.systems:
            doc["systems"] = list(self.systems)
        if self.station_systems:
            doc["station_systems"] = {k: v.to_dict() for k, v in self.station_systems.items()}
        if self.combined_shared_stations:
            doc["combined_shared_stations"] = list(self.combined_shared_stations)
        transfers = [
            [ref if isinstance(ref, StationRef) else StationRef(station=str(ref)) for ref in grp]
            for grp in self.transfers
        ]
        use_refs = any(ref.system for grp in transfers for ref in grp)
        doc["lines"] = [ln.to_dict() for ln in self.lines]
        doc["external_walks"] = self.external_walks
        doc["transfers"] = [
            [ref.to_dict() for ref in grp] if use_refs else [ref.station for ref in grp]
            for grp in transfers
        ]
        doc["aliases"] = self.aliases
        for key, value in self.extra.items():
            doc.setdefault(key, value)
        return doc

    @classmethod
    def from_dict(cls, data: dict) -> "City":
        known = {"city", "region", "version", "lines", "external_walks", "systems",
                 "station_systems", "combined_shared_stations", "transfers", "aliases"}
        return cls(
            name=data.get("city", "未命名"),
            region=data.get("region", ""),
            version=data.get("version", "1.0"),
            lines=[Line.from_dict(x) for x in (data.get("lines") or [])],
            external_walks=data.get("external_walks") or {},
            systems=[str(x) for x in (data.get("systems") or [])],
            station_systems={
                str(k): StationSystem.from_dict(v)
                for k, v in (data.get("station_systems") or {}).items()
            },
            combined_shared_stations=[str(x) for x in (data.get("combined_shared_stations") or [])],
            transfers=[[StationRef.from_dict(x) for x in grp]
                       for grp in (data.get("transfers") or [])],
            aliases=[list(x) for x in (data.get("aliases") or [])],
            extra={k: v for k, v in data.items() if k not in known},
        )


def merge_lines(first: Line, second: Line) -> Line:
    """合并同一条线路的两份数据：站点数据更完整的一方优先，缺失字段由另一方补齐。"""
    primary, secondary = (
        (first, second) if len(first.stations) >= len(second.stations) else (second, first)
    )
    color = primary.color
    if not color or color == "#888888":
        color = secondary.color or color
    return Line(
        id=primary.id,
        name=primary.name or secondary.name,
        short_name=primary.short_name or secondary.short_name,
        type=primary.type or secondary.type,
        color=color,
        color2=primary.color2 or secondary.color2,
        operator=primary.operator or secondary.operator,
        system=primary.system or secondary.system,
        stations=list(primary.stations),
        travel_minutes=list(primary.travel_minutes),
        headway_rush=primary.headway_rush,
        headway_normal=primary.headway_normal,
        first_train=primary.first_train or secondary.first_train,
        last_train=primary.last_train or secondary.last_train,
        ring=primary.ring or secondary.ring,
        directions=list(primary.directions) or list(secondary.directions),
        extra=dict(primary.extra) | {k: v for k, v in secondary.extra.items() if k not in primary.extra},
    )


def _union_unique(first: list, second: list) -> list:
    """合并两个列表并去重（保持先出现者在前）。"""
    out = list(first)
    out.extend(x for x in second if x not in out)
    return out


def merge_station_systems(first: dict[str, StationSystem],
                          second: dict[str, StationSystem]) -> dict[str, StationSystem]:
    """合并两套『仅录站名』系统：同名系统取并集，类型缺失时互相补齐。"""
    out = {k: StationSystem(v.type, list(v.stations)) for k, v in first.items()}
    for name, ss in second.items():
        target = out.get(name)
        if target is None:
            out[name] = StationSystem(ss.type, list(ss.stations))
        else:
            if not target.type:
                target.type = ss.type
            target.stations = _union_unique(target.stations, ss.stations)
    return out


def merge_extras(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    """合并未识别字段：列表取并集、字典取合并，其余保留先出现者。"""
    out = dict(first)
    for key, value in second.items():
        if key not in out:
            out[key] = value
        elif isinstance(out[key], list) and isinstance(value, list):
            out[key] = _union_unique(out[key], value)
        elif isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = {**out[key], **value}
    return out


class CityLibrary:
    """管理多个城市的 JSON 城市库。

    支持「同城」组合模式：将多座城市的数据在内存中合并为一座虚拟城市
    （不额外生成大文件），用于上海-苏州 / 广州-佛山 / 珠江三角洲等跨城规划。
    """

    # 同城组合：键 = 界面显示的城市名，值 = 参与合并的真实城市文件
    COMBINED_CITIES: dict[str, tuple[str, ...]] = {
        "上海-苏州": ("上海", "苏州"),
        "广州-佛山": ("广州", "佛山"),
        "珠江三角洲": ("广州", "深圳", "佛山", "东莞"),
    }

    # 多城共用一份线路库文件：城市名 -> 数据文件 stem（广州 / 佛山 的线路统一存放于 广州-佛山.json）
    SHARED_CITY_FILES: dict[str, str] = {
        "广州": "广州-佛山",
        "佛山": "广州-佛山",
    }

    # 共用文件中线路的归属：按线路 ID 前缀区分，用于分别保存各城市的改动
    CITY_LINE_PREFIXES: dict[str, str] = {
        "广州": "gz_",
        "佛山": "fs_",
    }

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def file_stem(self, city: str) -> str:
        """城市对应的数据文件 stem（共用文件的城市返回共用文件）。"""
        return self.SHARED_CITY_FILES.get(city, city)

    def list_cities(self) -> list[str]:
        files = sorted(p.stem for p in self.data_dir.glob("*.json"))
        return sorted(set(files) | set(self.COMBINED_CITIES) | set(self.SHARED_CITY_FILES))

    @staticmethod
    def is_combined(name: str) -> bool:
        return name in CityLibrary.COMBINED_CITIES

    def load(self, city: str) -> City:
        if city in self.COMBINED_CITIES:
            return self._load_combined(city)
        path = self.data_dir / f"{self.file_stem(city)}.json"
        if not path.exists():
            raise FileNotFoundError(f"未找到城市线路库：{path}")
        with path.open("r", encoding="utf-8") as f:
            c = City.from_dict(json.load(f))
        if city in self.SHARED_CITY_FILES:
            c.name = city
        return c

    def _load_combined(self, key: str) -> City:
        """合并多座城市为一座虚拟城市（同 ID / 同名的线路自动合并，换乘与同站异名全部合并）。

        参与合并的每座城市视为各自独立的运营系统（系统名加「城市·」前缀），
        这样不同城市的同名车站（如 广州「中山公园」与 深圳「中山公园」）不会被当成同一座车站。
        """
        merged = City(name=key, region="同城组合", version="1.0", combined=True)
        index_by_id: dict[str, int] = {}
        index_by_name: dict[str, int] = {}
        loaded_stems: set[str] = set()
        for part in self.COMBINED_CITIES[key]:
            stem = self.file_stem(part)
            if stem in loaded_stems:
                continue  # 多座城市共用同一文件时只读一次
            loaded_stems.add(stem)
            path = self.data_dir / f"{stem}.json"
            if not path.exists():
                continue
            with path.open("r", encoding="utf-8") as f:
                c = City.from_dict(json.load(f))
            prefix = f"{part}·"
            for ln in c.lines:
                if ln.system:
                    ln.system = f"{prefix}{ln.system}"
                idx = index_by_id.get(ln.id)
                if idx is None and ln.name.strip():
                    idx = index_by_name.get(ln.name.strip())
                if idx is not None:
                    ln = merge_lines(merged.lines[idx], ln)
                    merged.lines[idx] = ln
                else:
                    idx = len(merged.lines)
                    merged.lines.append(ln)
                index_by_id[ln.id] = idx
                if ln.name.strip():
                    index_by_name[ln.name.strip()] = idx
            merged.external_walks.update(c.external_walks)
            merged.systems = _union_unique(
                merged.systems, [f"{prefix}{s}" for s in c.systems if s])
            merged.station_systems = merge_station_systems(
                merged.station_systems,
                {f"{prefix}{name}": ss for name, ss in c.station_systems.items()},
            )
            merged.combined_shared_stations = _union_unique(
                merged.combined_shared_stations, c.combined_shared_stations)
            for grp in c.transfers:
                prefixed = [
                    StationRef(ref.station, f"{prefix}{ref.system}" if ref.system else "")
                    for ref in grp
                ]
                if prefixed not in merged.transfers:
                    merged.transfers.append(prefixed)
            for grp in c.aliases:
                if grp not in merged.aliases:
                    merged.aliases.append(grp)
            merged.extra = merge_extras(merged.extra, c.extra)
        return merged

    def _shared_siblings(self, city: str) -> tuple[str, ...]:
        """同一份共用文件中其它城市的线路 ID 前缀。"""
        stem = self.file_stem(city)
        return tuple(
            self.CITY_LINE_PREFIXES[name]
            for name in self.SHARED_CITY_FILES
            if self.file_stem(name) == stem and name != city and name in self.CITY_LINE_PREFIXES
        )

    def _merge_into_shared(self, city: City, path: Path) -> City:
        """把某城市的线路合并回共用文件：只替换本城市的线路，保留同文件内其它城市的线路。"""
        with path.open("r", encoding="utf-8") as f:
            existing = City.from_dict(json.load(f))
        sibling_prefixes = self._shared_siblings(city.name)
        keep = [ln for ln in existing.lines if ln.id.startswith(sibling_prefixes)]
        mine = [ln for ln in city.lines if not ln.id.startswith(sibling_prefixes)]
        lines = [*keep, *mine]
        # 按城市顺序归位（广州线路在前、佛山线路在后），组内保持原顺序
        order = tuple(
            self.CITY_LINE_PREFIXES[n] for n in self.SHARED_CITY_FILES
            if self.file_stem(n) == self.file_stem(city.name) and n in self.CITY_LINE_PREFIXES
        )
        lines = [ln for p in order for ln in lines if ln.id.startswith(p)] + [
            ln for ln in lines if not ln.id.startswith(order)
        ]
        transfers = list(existing.transfers)
        transfers += [g for g in city.transfers if g not in transfers]
        aliases = list(existing.aliases)
        aliases += [g for g in city.aliases if g not in aliases]
        walks = dict(existing.external_walks)
        walks.update(city.external_walks)
        return City(
            name=self.file_stem(city.name),
            region=city.region or existing.region,
            version=city.version or existing.version,
            lines=lines,
            external_walks=walks,
            systems=_union_unique(existing.systems, city.systems),
            station_systems=merge_station_systems(existing.station_systems, city.station_systems),
            combined_shared_stations=_union_unique(
                existing.combined_shared_stations, city.combined_shared_stations),
            transfers=transfers,
            aliases=aliases,
            extra=merge_extras(existing.extra, city.extra),
        )

    def save(self, city: City) -> None:
        path = self.data_dir / f"{self.file_stem(city.name)}.json"
        doc = city.to_dict()
        if city.name in self.SHARED_CITY_FILES and path.exists():
            doc = self._merge_into_shared(city, path).to_dict()
        tmp = path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        tmp.replace(path)

    def delete(self, city: str) -> None:
        shared_stems = set(self.SHARED_CITY_FILES.values())
        if city in self.SHARED_CITY_FILES or city in shared_stems:
            raise LineError(f"{city} 与其它城市共用线路库文件，不能单独删除，请直接编辑其中的线路")
        path = self.data_dir / f"{city}.json"
        if path.exists():
            path.unlink()


# ---------------- 行程方案 ----------------

@dataclass
class Step:
    """一步行程。

    manual=False：基于线路数据库，乘坐某线某方向，从某站到某站。
    manual=True ：完全手动填写（自定义线路名/方向/时长/经停站/颜色），
                  适用于跨城国铁、数据库未收录的线路等。
    walk_minutes：上车前（从上一到达站）的换乘/步行分钟；首步忽略。None 表示用默认值。
    """
    line_id: str = ""
    direction_label: str = ""
    from_station: str = ""
    to_station: str = ""
    walk_minutes: float | None = None
    manual: bool = False
    type: str = ""                # 交通类型（地铁/公交/市域铁路/轮渡…；手动段可自定义）
    line_name: str = ""
    run_minutes: float | None = None
    stops_text: str = ""
    color: str = ""
    color2: str = ""              # 手动段副色（双色）
    note: str = ""
    headway_text: str = ""            # 手动发车班次文字（如"高峰8/平峰15 分钟一班"）
    timetable: list = field(default_factory=list)  # 时刻表：[[车次, 发时, 到时], ...]
    use_timetable: bool = False       # 按时刻表乘坐列车（勾选后启用时刻表编辑）
    price: float | None = None        # 票价(元)，手动输入
    transfer: bool | None = None      # 跨付费区转乘（转乘）：上车前需出闸/换系统。
                                     # None=自动（按数据中的转乘站组判定）；True/False=用户强制指定。

    def to_dict(self) -> dict:
        return {
            "line_id": self.line_id,
            "direction_label": self.direction_label,
            "from_station": self.from_station,
            "to_station": self.to_station,
            "walk_minutes": self.walk_minutes,
            "manual": self.manual,
            "type": self.type,
            "line_name": self.line_name,
            "run_minutes": self.run_minutes,
            "stops_text": self.stops_text,
            "color": self.color,
            "color2": self.color2,
            "note": self.note,
            "headway_text": self.headway_text,
            "timetable": self.timetable,
            "use_timetable": self.use_timetable,
            "price": self.price,
            "transfer": self.transfer,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Step":
        return cls(
            line_id=data.get("line_id", ""),
            direction_label=data.get("direction_label", ""),
            from_station=data.get("from_station", ""),
            to_station=data.get("to_station", ""),
            walk_minutes=data.get("walk_minutes"),
            manual=data.get("manual", False),
            type=data.get("type", ""),
            line_name=data.get("line_name", ""),
            run_minutes=data.get("run_minutes"),
            stops_text=data.get("stops_text", ""),
            color=data.get("color", ""),
            color2=data.get("color2", ""),
            note=data.get("note", ""),
            headway_text=data.get("headway_text", ""),
            timetable=data.get("timetable", []),
            use_timetable=data.get("use_timetable", False),
            price=data.get("price"),
            transfer=data.get("transfer"),
        )


@dataclass
class Trip:
    """一个完整运转行程方案。"""
    name: str = "我的运转方案"
    date: str = ""
    city: str = "上海"
    note: str = ""
    transfer_walk_default: float = 5.0   # 默认换乘/站外步行分钟
    paid_zone_mode: bool = False         # 付费区模式：按进闸站→出闸站计费，跨付费区转车标记「转乘」
    steps: list[Step] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "date": self.date,
            "city": self.city,
            "note": self.note,
            "transfer_walk_default": self.transfer_walk_default,
            "paid_zone_mode": self.paid_zone_mode,
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Trip":
        d = dict(data)
        d["steps"] = [Step.from_dict(x) for x in d.get("steps", [])]
        return cls(**d)

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, path: str | Path) -> "Trip":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


def fmt_minutes(m: float) -> str:
    """分钟格式化：整数则去掉小数点。"""
    if float(m).is_integer():
        return f"{int(m)}分钟"
    return f"{m:.1f}分钟"
