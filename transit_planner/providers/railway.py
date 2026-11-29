# -*- coding: utf-8 -*-
"""国家铁路在线查询（RailKale Next V3 接口）。

接口说明：https://next.laide.net.cn/
- `GET /api/v3/stationCode`：车站表（每项为 `代码|站名|电报码|拼音|…|城市` 的竖线分隔串）
- `GET /api/v3/getTrains?from&to&date`：站站车次，**含同城匹配**
- `GET /api/v3/trainTimeTable?train&date`：车次时刻表

注意：`getTrains` 会做同城匹配（查 上海虹桥→北京南 时也会返回 上海 / 上海南 始发的车），
且返回的 `fromStation` / `toStation` 是**车次的始发/终到站电报码**（不是查询站），
发时/到时才是与该车次匹配到的车站对应的时刻，因此无法只靠这两个字段判断同站。
本模块先用车站表校验站名（顺带给出友好错误），再逐车次拉取时刻表核对停靠，
只保留**真正由指定车站出发、到达指定车站**的车次（同站数据），时刻也以时刻表为准。

所有请求均为尽力而为：网络异常、接口返回格式变化时抛出 `RailwayQueryError`，
由界面优雅降级（提示用户后继续手动填写）。
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .. import __version__
from .online import OnlineProviderError

# 接口基址（V3）
RAILWAY_API_BASE = "https://next.laide.net.cn/api/v3"

_UA = {"User-Agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) TransitPlanner/{__version__}"}  # HTTP 头须为 ASCII


class RailwayQueryError(OnlineProviderError):
    """国家铁路查询失败。message 面向用户，可直接弹窗提示。"""


@dataclass
class StationInfo:
    """车站表中的一个车站。"""
    name: str
    telecode: str
    city: str = ""


@dataclass
class TrainJourney:
    """一班车在指定起终点站之间的行程（时刻均为该两站的到发时刻）。"""
    train_no: str
    from_station: str
    to_station: str
    depart: str
    arrive: str
    duration: str

    @property
    def summary(self) -> str:
        return f"{self.train_no}　{self.from_station} {self.depart} → {self.to_station} {self.arrive}（{self.duration}）"


# 车站表缓存（进程内；车站表约 130KB，一次会话取一次即可）
_stations: list[StationInfo] | None = None
_name_to_code: dict[str, str] = {}


def _http_json(url: str, timeout: int = 15):
    req = urllib.request.Request(url, headers=_UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except RailwayQueryError:
        raise
    except Exception as ex:  # 网络异常 / 超时 / 返回非 JSON
        raise RailwayQueryError(f"国家铁路查询失败：无法连接铁路数据服务（{ex}）") from ex


def _parse_station_row(row: str) -> StationInfo | None:
    """解析车站表的一项：`@代码|站名|电报码|拼音|简拼|序号|城市代码|城市`。"""
    if not isinstance(row, str):
        return None
    parts = row.replace("\r", "").replace("\n", "").split("|")
    if len(parts) < 3:
        return None
    name = parts[1].strip()
    telecode = parts[2].strip().upper()
    city = parts[7].strip() if len(parts) > 7 else ""
    if not name or not telecode:
        return None
    return StationInfo(name=name, telecode=telecode, city=city)


def load_stations(force: bool = False, timeout: int = 20) -> list[StationInfo]:
    """加载（并缓存）全国铁路车站表；用于站名 ↔ 电报码互查。"""
    global _stations
    if _stations is not None and not force:
        return _stations
    raw = _http_json(f"{RAILWAY_API_BASE}/stationCode", timeout=timeout)
    if not isinstance(raw, list):
        raise RailwayQueryError("国家铁路查询失败：车站表返回格式异常")
    stations: list[StationInfo] = []
    _name_to_code.clear()
    for row in raw:
        info = _parse_station_row(row)
        if info is None:
            continue
        stations.append(info)
        # 同名车站（如改名重录）保留先出现者
        _name_to_code.setdefault(info.name, info.telecode)
    if not stations:
        raise RailwayQueryError("国家铁路查询失败：车站表为空")
    _stations = stations
    return stations


def station_telecode(name: str) -> str | None:
    """按站名查电报码（须与车站表中的站名完全一致）。"""
    if not name:
        return None
    if not _name_to_code:
        load_stations()
    return _name_to_code.get(name.strip())


def _normalize_date(date: str) -> str:
    """把用户输入的日期规范成 YYYY-MM-DD；无法识别则返回空串（交给接口取当天）。"""
    text = (date or "").strip().replace("/", "-").replace(".", "-")
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if not match:
        return ""
    return f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"


def query_trains(from_station: str, to_station: str, date: str = "",
                 timeout: int = 20, max_workers: int = 8) -> list[TrainJourney]:
    """查询两站之间的国铁车次，**只返回同站数据**（不含同城其它车站）。

    from_station / to_station 为车站表中的标准站名（如 上海虹桥、北京南）。
    date 为空时由接口取当天。

    接口的 `getTrains` 是「同城匹配」：查 上海虹桥→北京南 时也会返回 上海 / 上海南 /
    杭州 始发的车，且 `fromStation` / `toStation` 是车次的始发/终到站电报码而非查询站。
    因此这里逐车次核对时刻表：两个查询站必须都在停站表里且先发后到，
    发时/到时也以时刻表中的到发时刻为准。
    """
    from_name = from_station.strip()
    to_name = to_station.strip()
    if not from_name or not to_name:
        raise RailwayQueryError("请先填写起点站与到达站")
    if from_name == to_name:
        raise RailwayQueryError("起点站与到达站相同")
    missing = [n for n in (from_name, to_name) if not station_telecode(n)]
    if missing:
        raise RailwayQueryError(
            f"车站表中未找到：{'、'.join(missing)}。"
            "请填写标准站名（如「上海虹桥」而不是「虹桥」）。")

    params = {"from": from_name, "to": to_name}
    day = _normalize_date(date)
    if day:
        params["date"] = day
    doc = _http_json(f"{RAILWAY_API_BASE}/getTrains?" + urllib.parse.urlencode(params), timeout=timeout)
    if not isinstance(doc, dict) or not doc.get("success"):
        message = doc.get("message") if isinstance(doc, dict) else ""
        raise RailwayQueryError(f"国家铁路查询失败：{message or '接口返回异常'}")

    # 同城候选：按车次去重（同一车次会因同城多个车站返回多行）
    candidates: list[str] = []
    for item in doc.get("trains") or []:
        if not isinstance(item, dict):
            continue
        train_no = str(item.get("trainNo", "")).strip()
        if train_no and train_no not in candidates:
            candidates.append(train_no)
    if not candidates:
        return []

    # 逐车次核对停站（同站过滤），并发请求以缩短等待
    workers = max(1, min(max_workers, len(candidates)))

    def verify(train_no: str) -> tuple[TrainJourney | None, bool]:
        # 单次失败重试一次：并发拉取时刻表时偶发失败不应静默漏掉车次
        for attempt in range(2):
            try:
                stops = train_stops(train_no, day, timeout=timeout)
            except RailwayQueryError:
                if attempt == 0:
                    time.sleep(0.3)
                    continue
                return None, True
            return _journey_from_stops(train_no, stops, from_name, to_name), False
        return None, True

    if workers == 1:
        results = [verify(t) for t in candidates]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(verify, candidates))
    journeys = [j for j, _ in results if j is not None]
    failures = sum(1 for _, failed in results if failed)
    if not journeys and failures:
        raise RailwayQueryError("国家铁路查询失败：车次停站核对未成功，请检查网络后重试")
    journeys.sort(key=lambda j: (j.depart, j.train_no))
    return journeys


def _parse_hhmm(text: str) -> int | None:
    parts = (text or "").strip().split(":")
    if len(parts) != 2:
        return None
    try:
        return int(parts[0]) * 60 + int(parts[1])
    except ValueError:
        return None


def _format_duration(depart: str, arrive: str) -> str:
    d, a = _parse_hhmm(depart), _parse_hhmm(arrive)
    if d is None or a is None:
        return ""
    minutes = (a - d) % (24 * 60)   # 跨零点
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _journey_from_stops(train_no: str, stops: list[tuple[str, str, str]],
                        from_station: str, to_station: str) -> TrainJourney | None:
    """在车次停站表中核对起终点（必须同站且先发后到），取该两站的到发时刻。"""
    names = [s[0] for s in stops]
    try:
        i = names.index(from_station)
        j = names.index(to_station, i + 1)
    except ValueError:
        return None
    depart = stops[i][2] or stops[i][1]
    arrive = stops[j][1] or stops[j][2]
    if not depart or not arrive:
        return None
    return TrainJourney(
        train_no=train_no,
        from_station=from_station,
        to_station=to_station,
        depart=depart,
        arrive=arrive,
        duration=_format_duration(depart, arrive),
    )


# 车次时刻表缓存（同一会话内重复查询秒回）
_stop_cache: dict[tuple[str, str], list[tuple[str, str, str]]] = {}


def train_stops(train_no: str, date: str = "", timeout: int = 20) -> list[tuple[str, str, str]]:
    """查询车次完整时刻表，返回 [(站名, 到达时刻, 发车时刻)]（按运行顺序）。"""
    train = (train_no or "").strip()
    if not train:
        raise RailwayQueryError("请先选择车次")
    day = _normalize_date(date)
    key = (train, day)
    cached = _stop_cache.get(key)
    if cached is not None:
        return cached
    params = {"train": train}
    if day:
        params["date"] = day
    url = f"{RAILWAY_API_BASE}/trainTimeTable?" + urllib.parse.urlencode(params)
    doc = _http_json(url, timeout=timeout)
    if not isinstance(doc, dict) or doc.get("code") != 0:
        message = doc.get("msg") if isinstance(doc, dict) else ""
        raise RailwayQueryError(f"车次时刻表查询失败：{message or '接口返回异常'}")
    data = doc.get("data") or {}
    out: list[tuple[str, str, str]] = []
    for stop in data.get("stops") or []:
        if not isinstance(stop, dict):
            continue
        name = str(stop.get("station_name", "")).strip()
        if not name:
            continue
        out.append((name, str(stop.get("arrive_time", "")).strip(), str(stop.get("depart_time", "")).strip()))
    _stop_cache[key] = out
    return out
