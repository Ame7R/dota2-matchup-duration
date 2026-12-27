#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按比赛结束时长分段，统计两个 Dota 2 英雄分属对立双方时的胜率。"""

from __future__ import annotations

import argparse
import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence


HEROES_URL = "https://api.opendota.com/api/constants/heroes"
EXPLORER_URL = "https://api.opendota.com/api/explorer"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
REQUEST_TIMEOUT = 45
DEFAULT_DAYS = 7
DEFAULT_GAME_MODE = 22
SECONDS_PER_DAY = 86400

DURATION_NOTE = "这里的时长是比赛结束时的长度，不是打到某一分钟时的局势"

GAME_MODE_LABELS = {
    1: "All Pick",
    2: "Captains Mode",
    3: "Random Draft",
    4: "Single Draft",
    5: "All Random",
    16: "Captains Draft",
    18: "Ability Draft",
    20: "All Random Deathmatch",
    21: "1v1 Mid",
    22: "All Draft",
    23: "Turbo",
}


@dataclass(frozen=True)
class DurationBucket:
    label: str
    description: str


BUCKETS = (
    DurationBucket("20 分钟以下", "duration < 1200 秒"),
    DurationBucket("20 到 30 分钟", "1200 <= duration < 1800 秒"),
    DurationBucket("30 到 40 分钟", "1800 <= duration < 2400 秒"),
    DurationBucket("40 分钟以上", "duration >= 2400 秒"),
)
BUCKET_BY_LABEL = {bucket.label: bucket for bucket in BUCKETS}


class MatchupError(Exception):
    """可以直接展示给用户的错误，不携带堆栈。"""

    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class ChineseArgumentParser(argparse.ArgumentParser):
    """把 argparse 的错误统一转换为中文提示。"""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        if "--days" in message:
            raise MatchupError("参数错误：--days 必须是正整数。", exit_code=2)
        if "--game-mode" in message:
            raise MatchupError(
                "参数错误：--game-mode 必须是正整数。", exit_code=2
            )
        raise MatchupError(
            "参数错误：需要提供两个英雄，请检查命令行用法。", exit_code=2
        )

    def format_usage(self) -> str:
        usage = super().format_usage()
        if usage.startswith("usage: "):
            usage = "用法：" + usage[len("usage: ") :]
        elif usage.startswith("usage:"):
            usage = "用法：" + usage[len("usage:") :]
        return usage

    def format_help(self) -> str:
        text = super().format_help()
        replacements = (
            ("usage: ", "用法："),
            ("positional arguments:", "位置参数："),
            ("optional arguments:", "选项："),
            ("options:", "选项："),
            ("show this help message and exit", "显示此帮助信息并退出"),
        )
        for old, new in replacements:
            text = text.replace(old, new, 1)
        return text


def parse_positive_days(value: str) -> int:
    try:
        days = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("--days 必须是正整数")
    if days <= 0:
        raise argparse.ArgumentTypeError("--days 必须是正整数")
    return days


def parse_game_mode(value: str) -> int:
    try:
        game_mode = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("--game-mode 必须是正整数")
    if game_mode <= 0:
        raise argparse.ArgumentTypeError("--game-mode 必须是正整数")
    return game_mode


def build_parser() -> ChineseArgumentParser:
    parser = ChineseArgumentParser(
        prog="matchup_duration.py",
        description=(
            "统计两个 Dota 2 英雄分属对立双方的公开比赛，"
            "按比赛结束时长分段给出第一个英雄的胜率和场次。"
        ),
        add_help=True,
    )
    parser.add_argument(
        "hero_a",
        help="第一个英雄：OpenDota 英文 localized_name（大小写不敏感）或英雄数字 ID",
    )
    parser.add_argument(
        "hero_b",
        help="第二个英雄：OpenDota 英文 localized_name（大小写不敏感）或英雄数字 ID",
    )
    parser.add_argument(
        "--days",
        type=parse_positive_days,
        default=DEFAULT_DAYS,
        metavar="N",
        help="统计最近 N 天内开始的比赛（默认 7）",
    )
    parser.add_argument(
        "--game-mode",
        type=parse_game_mode,
        default=DEFAULT_GAME_MODE,
        metavar="MODE",
        help=(
            "只统计该 game_mode 的比赛（默认 22，即 All Draft；"
            "例如 23 为 Turbo 加速模式）"
        ),
    )
    return parser


def _extract_http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read()
        body = json.loads(raw.decode("utf-8"))
        if isinstance(body, dict):
            detail = body.get("err") or body.get("error")
            if detail:
                return f"：{str(detail).strip()[:300]}"
    except Exception:
        pass
    return ""


def _request_json(url: str, description: str) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = _extract_http_error_detail(exc)
        raise MatchupError(
            f"{description}失败：OpenDota 接口返回 HTTP {exc.code}{detail}，请稍后重试。"
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        raise MatchupError(
            f"{description}失败：网络请求异常（{reason}），请检查网络后重试。"
        ) from None

    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MatchupError(
            f"{description}失败：OpenDota 接口返回异常，响应不是有效的 JSON。"
        ) from None


def fetch_heroes() -> Mapping[str, Any]:
    data = _request_json(HEROES_URL, "获取英雄列表")
    if not isinstance(data, dict) or not data:
        raise MatchupError(
            "获取英雄列表失败：OpenDota 接口返回异常，英雄数据格式不正确。"
        )
    return data


@dataclass(frozen=True)
class HeroCatalog:
    names_by_id: Mapping[int, str]
    ids_by_name: Mapping[str, int]

    @classmethod
    def from_api_data(cls, data: Any) -> "HeroCatalog":
        if not isinstance(data, dict) or not data:
            raise MatchupError(
                "获取英雄列表失败：OpenDota 接口返回异常，英雄数据格式不正确。"
            )

        names_by_id: dict[int, str] = {}
        ids_by_name: dict[str, int] = {}
        for hero in data.values():
            if not isinstance(hero, dict):
                raise MatchupError(
                    "获取英雄列表失败：OpenDota 接口返回异常，英雄条目格式不正确。"
                )
            hero_id = hero.get("id")
            name = hero.get("localized_name")
            if (
                isinstance(hero_id, bool)
                or not isinstance(hero_id, int)
                or not isinstance(name, str)
                or not name.strip()
            ):
                raise MatchupError(
                    "获取英雄列表失败：OpenDota 接口返回异常，英雄条目缺少有效字段。"
                )
            clean_name = name.strip()
            names_by_id[hero_id] = clean_name
            ids_by_name[clean_name.casefold()] = hero_id

        if not names_by_id:
            raise MatchupError(
                "获取英雄列表失败：OpenDota 接口返回异常，英雄数据为空。"
            )
        return cls(names_by_id=names_by_id, ids_by_name=ids_by_name)

    def resolve(self, value: str) -> tuple[int, str]:
        text = value.strip()
        if not text:
            raise MatchupError(
                "未知英雄：英雄输入不能为空。请使用英文英雄名或英雄数字 ID。",
                exit_code=2,
            )
        if re.fullmatch(r"[0-9]+", text):
            hero_id = int(text)
            name = self.names_by_id.get(hero_id)
            if name is None:
                raise MatchupError(
                    f"未知英雄：{value!r}（英雄 ID 不存在）。"
                    "请使用 OpenDota 英文英雄名或有效英雄 ID。",
                    exit_code=2,
                )
            return hero_id, name

        hero_id = self.ids_by_name.get(text.casefold())
        if hero_id is None:
            raise MatchupError(
                f"未知英雄：{value!r}。请使用 OpenDota 的英文 localized_name"
                "（不区分大小写）或英雄数字 ID。",
                exit_code=2,
            )
        return hero_id, self.names_by_id[hero_id]


def build_matchup_query(
    hero_a_id: int,
    hero_b_id: int,
    start_ts: int,
    end_ts: int,
    game_mode: int = DEFAULT_GAME_MODE,
) -> str:
    a = int(hero_a_id)
    b = int(hero_b_id)
    start = int(start_ts)
    end = int(end_ts)
    time_filter = f"start_time >= {start} AND start_time <= {end}"
    mode_filter = f"game_mode = {int(game_mode)}"
    columns = "start_time, duration, radiant_win, radiant_team, dire_team"
    return (
        f"SELECT {columns} FROM ("
        f"SELECT {columns} FROM public_matches "
        f"WHERE {time_filter} AND {mode_filter} "
        f"AND radiant_team @> ARRAY[{a}] AND dire_team @> ARRAY[{b}] "
        "UNION ALL "
        f"SELECT {columns} FROM public_matches "
        f"WHERE {time_filter} AND {mode_filter} "
        f"AND radiant_team @> ARRAY[{b}] AND dire_team @> ARRAY[{a}]"
        ") AS matchup_matches"
    )


def fetch_matchup_rows(
    hero_a_id: int,
    hero_b_id: int,
    start_ts: int,
    end_ts: int,
    game_mode: int = DEFAULT_GAME_MODE,
) -> list[Any]:
    sql = build_matchup_query(
        hero_a_id, hero_b_id, start_ts, end_ts, game_mode
    )
    url = f"{EXPLORER_URL}?{urllib.parse.urlencode({'sql': sql})}"
    data = _request_json(url, "查询比赛数据")
    if not isinstance(data, dict):
        raise MatchupError(
            "查询比赛数据失败：OpenDota 接口返回异常，响应格式不正确。"
        )
    if data.get("err"):
        raise MatchupError(
            "查询比赛数据失败：OpenDota 接口返回异常"
            f"（{str(data['err']).strip()[:300]}）。"
        )
    rows = data.get("rows")
    if not isinstance(rows, list):
        raise MatchupError(
            "查询比赛数据失败：OpenDota 接口返回异常，缺少 rows 字段。"
        )
    return rows


@dataclass(frozen=True)
class MatchRow:
    start_time: int
    duration: int
    radiant_win: bool
    radiant_team: tuple[int, ...]
    dire_team: tuple[int, ...]


def parse_match_row(row: Any) -> MatchRow:
    if not isinstance(row, dict):
        raise MatchupError(
            "查询比赛数据失败：OpenDota 接口返回异常，比赛记录格式不正确。"
        )

    start_time = row.get("start_time")
    duration = row.get("duration")
    radiant_win = row.get("radiant_win")
    radiant_team = row.get("radiant_team")
    dire_team = row.get("dire_team")

    if (
        isinstance(start_time, bool)
        or not isinstance(start_time, int)
        or isinstance(duration, bool)
        or not isinstance(duration, int)
        or duration < 0
        or not isinstance(radiant_win, bool)
        or not isinstance(radiant_team, list)
        or not isinstance(dire_team, list)
        or any(
            isinstance(x, bool) or not isinstance(x, int)
            for x in radiant_team + dire_team
        )
    ):
        raise MatchupError(
            "查询比赛数据失败：OpenDota 接口返回异常，比赛记录字段格式不正确。"
        )

    return MatchRow(
        start_time=start_time,
        duration=duration,
        radiant_win=radiant_win,
        radiant_team=tuple(radiant_team),
        dire_team=tuple(dire_team),
    )


def classify_duration(duration: int) -> str:
    """按比赛结束时长返回所属分段名称。"""
    if duration < 1200:
        return "20 分钟以下"
    if duration < 1800:
        return "20 到 30 分钟"
    if duration < 2400:
        return "30 到 40 分钟"
    return "40 分钟以上"


def matchup_side(
    hero_a_id: int,
    hero_b_id: int,
    radiant_team: Sequence[int],
    dire_team: Sequence[int],
) -> Optional[str]:
    """返回英雄 A 所在阵营；不是对位或同边时返回 None。"""
    if hero_a_id == hero_b_id:
        return None
    radiant = set(radiant_team)
    dire = set(dire_team)
    a_in_radiant = hero_a_id in radiant
    a_in_dire = hero_a_id in dire
    b_in_radiant = hero_b_id in radiant
    b_in_dire = hero_b_id in dire

    if a_in_radiant and b_in_dire and not a_in_dire and not b_in_radiant:
        return "radiant"
    if a_in_dire and b_in_radiant and not a_in_radiant and not b_in_dire:
        return "dire"
    return None


def hero_a_won(radiant_win: bool, side: str) -> bool:
    if side == "radiant":
        return bool(radiant_win)
    if side == "dire":
        return not bool(radiant_win)
    raise ValueError(f"未知阵营：{side}")


@dataclass
class BucketStats:
    matches: int = 0
    wins: int = 0


@dataclass
class MatchupStats:
    total_matches: int = 0
    total_wins: int = 0
    buckets: Optional[dict[str, BucketStats]] = None


def aggregate_matches(
    rows: Sequence[Any],
    hero_a_id: int,
    hero_b_id: int,
    start_ts: int,
    end_ts: int,
) -> MatchupStats:
    bucket_stats = {bucket.label: BucketStats() for bucket in BUCKETS}
    for raw_row in rows:
        match = parse_match_row(raw_row)
        if not (start_ts <= match.start_time <= end_ts):
            continue
        side = matchup_side(
            hero_a_id, hero_b_id, match.radiant_team, match.dire_team
        )
        if side is None:
            continue
        bucket = bucket_stats[classify_duration(match.duration)]
        bucket.matches += 1
        if hero_a_won(match.radiant_win, side):
            bucket.wins += 1

    total_matches = sum(bucket.matches for bucket in bucket_stats.values())
    total_wins = sum(bucket.wins for bucket in bucket_stats.values())
    return MatchupStats(
        total_matches=total_matches,
        total_wins=total_wins,
        buckets=bucket_stats,
    )


def format_win_rate(wins: int, matches: int) -> str:
    if matches == 0:
        return "无样本"
    return f"{wins / matches * 100:.2f}%"


def format_timestamp(timestamp: int) -> str:
    local_time = datetime.fromtimestamp(timestamp, tz=timezone.utc).astimezone()
    return local_time.strftime("%Y-%m-%d %H:%M:%S %z")


def render_report(
    hero_a_name: str,
    hero_b_name: str,
    days: int,
    start_ts: int,
    end_ts: int,
    stats: MatchupStats,
    game_mode: int = DEFAULT_GAME_MODE,
) -> str:
    buckets = stats.buckets or {
        bucket.label: BucketStats() for bucket in BUCKETS
    }
    lines = [
        "Dota 2 对位胜率（按比赛结束时长分段）",
        f"对位英雄：{hero_a_name}（第一个英雄） vs {hero_b_name}（第二个英雄）",
        f"胜率口径：以下所有胜率均为第一个英雄 {hero_a_name} 的胜率。",
        f"统计模式：当前只统计 {game_mode_label(game_mode)}。",
        f"统计时间范围：{format_timestamp(start_ts)} 至 {format_timestamp(end_ts)}"
        f"（最近 {days} 天，按比赛开始时间 start_time 筛选）",
        f"说明：{DURATION_NOTE}。",
        "",
        f"总场次：{stats.total_matches}",
        f"{hero_a_name} 胜场：{stats.total_wins}",
        f"{hero_a_name} 胜率：{format_win_rate(stats.total_wins, stats.total_matches)}",
        "",
        "按时长分段（按比赛结束时长 duration 分段）：",
    ]
    for bucket in BUCKETS:
        bucket_stat = buckets[bucket.label]
        win_rate = format_win_rate(bucket_stat.wins, bucket_stat.matches)
        lines.append(
            f"- {bucket.label}（{bucket.description}）："
            f"场次 {bucket_stat.matches}，胜场 {bucket_stat.wins}，胜率 {win_rate}"
        )
    return "\n".join(lines)


def game_mode_label(game_mode: int) -> str:
    mode = int(game_mode)
    name = GAME_MODE_LABELS.get(mode)
    if name is None:
        return f"game_mode = {mode}"
    return f"{name}（game_mode = {mode}）"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        end_ts = int(time.time())
        start_ts = end_ts - args.days * SECONDS_PER_DAY

        catalog = HeroCatalog.from_api_data(fetch_heroes())
        hero_a_id, hero_a_name = catalog.resolve(args.hero_a)
        hero_b_id, hero_b_name = catalog.resolve(args.hero_b)
        if hero_a_id == hero_b_id:
            raise MatchupError(
                f"两个英雄相同：{hero_a_name}（ID {hero_a_id}）。"
                "请指定两个不同的英雄。",
                exit_code=2,
            )

        rows = fetch_matchup_rows(
            hero_a_id,
            hero_b_id,
            start_ts,
            end_ts,
            args.game_mode,
        )
        stats = aggregate_matches(
            rows, hero_a_id, hero_b_id, start_ts, end_ts
        )
        report = render_report(
            hero_a_name,
            hero_b_name,
            args.days,
            start_ts,
            end_ts,
            stats,
            args.game_mode,
        )
        print(report)
        return 0
    except MatchupError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("错误：操作已取消。", file=sys.stderr)
        return 130
    except Exception as exc:  # 兜底：命令行工具不向用户打印堆栈。
        print(
            f"错误：程序运行异常，请稍后重试。（{type(exc).__name__}）",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
