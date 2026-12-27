# -*- coding: utf-8 -*-
"""matchup_duration.py 的离线单元测试，不访问外网。"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
import urllib.error
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import matchup_duration as md


FIXED_NOW = 1_800_000_000

HEROES_FIXTURE = {
    "1": {"id": 1, "localized_name": "Anti-Mage"},
    "2": {"id": 2, "localized_name": "Axe"},
    "44": {"id": 44, "localized_name": "Phantom Assassin"},
    "94": {"id": 94, "localized_name": "Medusa"},
}

MEDUSA = 94
PA = 44


def make_row(
    *,
    start_time: int = FIXED_NOW - 3600,
    duration: int = 1500,
    radiant_win: bool = True,
    radiant_team: list[int] | None = None,
    dire_team: list[int] | None = None,
) -> dict:
    return {
        "start_time": start_time,
        "duration": duration,
        "radiant_win": radiant_win,
        "radiant_team": radiant_team
        if radiant_team is not None
        else [MEDUSA, 1, 2, 3, 4],
        "dire_team": dire_team
        if dire_team is not None
        else [PA, 5, 6, 7, 8],
    }


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self.payload


class DurationBucketTests(unittest.TestCase):
    def test_duration_boundaries(self):
        cases = [
            (0, "20 分钟以下"),
            (1199, "20 分钟以下"),
            (1200, "20 到 30 分钟"),
            (1799, "20 到 30 分钟"),
            (1800, "30 到 40 分钟"),
            (2399, "30 到 40 分钟"),
            (2400, "40 分钟以上"),
            (3600, "40 分钟以上"),
        ]
        for duration, expected in cases:
            with self.subTest(duration=duration):
                self.assertEqual(md.classify_duration(duration), expected)

    def test_win_rate_formatting_and_empty_sample(self):
        self.assertEqual(md.format_win_rate(0, 0), "无样本")
        self.assertEqual(md.format_win_rate(1, 1), "100.00%")
        self.assertEqual(md.format_win_rate(2, 3), "66.67%")
        self.assertEqual(md.format_win_rate(0, 4), "0.00%")


class HeroCatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = md.HeroCatalog.from_api_data(HEROES_FIXTURE)

    def test_resolve_localized_name_case_insensitive(self):
        self.assertEqual(
            self.catalog.resolve("phantom assassin"), (PA, "Phantom Assassin")
        )
        self.assertEqual(self.catalog.resolve("  mEdUsA  "), (MEDUSA, "Medusa"))

    def test_resolve_numeric_hero_id(self):
        self.assertEqual(self.catalog.resolve("94"), (MEDUSA, "Medusa"))
        self.assertEqual(self.catalog.resolve("044"), (PA, "Phantom Assassin"))

    def test_unknown_hero_raises_chinese_error(self):
        with self.assertRaises(md.MatchupError) as ctx:
            self.catalog.resolve("NotAHero")
        self.assertIn("未知英雄", str(ctx.exception))
        self.assertEqual(ctx.exception.exit_code, 2)

    def test_unknown_numeric_id_raises_chinese_error(self):
        with self.assertRaises(md.MatchupError) as ctx:
            self.catalog.resolve("999999")
        self.assertIn("未知英雄", str(ctx.exception))
        self.assertEqual(ctx.exception.exit_code, 2)

    def test_malformed_hero_payload_raises_interface_error(self):
        with self.assertRaises(md.MatchupError) as ctx:
            md.HeroCatalog.from_api_data({"94": {"id": 94}})
        self.assertIn("接口返回异常", str(ctx.exception))


class MatchupLogicTests(unittest.TestCase):
    def test_matchup_side_with_a_on_radiant(self):
        side = md.matchup_side(
            MEDUSA, PA, [MEDUSA, 1, 2, 3, 4], [PA, 5, 6, 7, 8]
        )
        self.assertEqual(side, "radiant")

    def test_matchup_side_with_a_on_dire(self):
        side = md.matchup_side(
            MEDUSA, PA, [PA, 1, 2, 3, 4], [MEDUSA, 5, 6, 7, 8]
        )
        self.assertEqual(side, "dire")

    def test_same_side_is_not_a_matchup(self):
        self.assertIsNone(
            md.matchup_side(
                MEDUSA, PA, [MEDUSA, PA, 1, 2, 3], [4, 5, 6, 7, 8]
            )
        )
        self.assertIsNone(
            md.matchup_side(
                MEDUSA, PA, [1, 2, 3, 4, 5], [MEDUSA, PA, 6, 7, 8]
            )
        )

    def test_win_judgment_for_radiant_and_dire(self):
        self.assertTrue(md.hero_a_won(True, "radiant"))
        self.assertFalse(md.hero_a_won(False, "radiant"))
        self.assertFalse(md.hero_a_won(True, "dire"))
        self.assertTrue(md.hero_a_won(False, "dire"))


class AggregateTests(unittest.TestCase):
    def setUp(self):
        self.start_ts = FIXED_NOW - 7 * md.SECONDS_PER_DAY
        self.end_ts = FIXED_NOW

    def test_aggregate_by_bucket_win_loss_and_filtering(self):
        rows = [
            make_row(start_time=FIXED_NOW - 10, duration=1199, radiant_win=True),
            make_row(
                start_time=FIXED_NOW - 10,
                duration=1200,
                radiant_win=True,
                radiant_team=[PA, 1, 2, 3, 4],
                dire_team=[MEDUSA, 5, 6, 7, 8],
            ),
            make_row(start_time=FIXED_NOW - 10, duration=1800, radiant_win=False),
            make_row(
                start_time=FIXED_NOW - 10,
                duration=2399,
                radiant_win=False,
                radiant_team=[PA, 1, 2, 3, 4],
                dire_team=[MEDUSA, 5, 6, 7, 8],
            ),
            make_row(start_time=FIXED_NOW - 10, duration=2400, radiant_win=True),
            # 同一边，不应计入。
            make_row(
                start_time=FIXED_NOW - 10,
                duration=1500,
                radiant_win=True,
                radiant_team=[MEDUSA, PA, 1, 2, 3],
            ),
            # 超出时间范围，不应计入。
            make_row(
                start_time=self.start_ts - 1,
                duration=1500,
                radiant_win=True,
            ),
        ]
        stats = md.aggregate_matches(
            rows, MEDUSA, PA, self.start_ts, self.end_ts
        )
        self.assertEqual(stats.total_matches, 5)
        self.assertEqual(stats.total_wins, 3)
        self.assertEqual(stats.buckets["20 分钟以下"].matches, 1)
        self.assertEqual(stats.buckets["20 分钟以下"].wins, 1)
        self.assertEqual(stats.buckets["20 到 30 分钟"].matches, 1)
        self.assertEqual(stats.buckets["20 到 30 分钟"].wins, 0)
        self.assertEqual(stats.buckets["30 到 40 分钟"].matches, 2)
        self.assertEqual(stats.buckets["30 到 40 分钟"].wins, 1)
        self.assertEqual(stats.buckets["40 分钟以上"].matches, 1)
        self.assertEqual(stats.buckets["40 分钟以上"].wins, 1)

    def test_empty_buckets_show_no_sample(self):
        rows = [make_row(duration=600, radiant_win=True)]
        stats = md.aggregate_matches(
            rows, MEDUSA, PA, self.start_ts, self.end_ts
        )
        report = md.render_report(
            "Medusa",
            "Phantom Assassin",
            7,
            self.start_ts,
            self.end_ts,
            stats,
        )
        self.assertIn(
            "20 分钟以下（duration < 1200 秒）：场次 1，胜场 1，胜率 100.00%",
            report,
        )
        for label, detail in [
            ("20 到 30 分钟", "1200 <= duration < 1800 秒"),
            ("30 到 40 分钟", "1800 <= duration < 2400 秒"),
            ("40 分钟以上", "duration >= 2400 秒"),
        ]:
            with self.subTest(label=label):
                self.assertIn(
                    f"{label}（{detail}）：场次 0，胜场 0，胜率 无样本",
                    report,
                )
        self.assertNotIn("ZeroDivisionError", report)

    def test_all_empty_report_has_no_sample_total(self):
        stats = md.aggregate_matches(
            [], MEDUSA, PA, self.start_ts, self.end_ts
        )
        report = md.render_report(
            "Medusa",
            "Phantom Assassin",
            7,
            self.start_ts,
            self.end_ts,
            stats,
        )
        self.assertIn("总场次：0", report)
        self.assertIn("Medusa 胜场：0", report)
        self.assertIn("Medusa 胜率：无样本", report)
        self.assertEqual(report.count("胜率 无样本"), 4)

    def test_report_includes_required_explanations(self):
        stats = md.aggregate_matches(
            [make_row(duration=1200, radiant_win=True)],
            MEDUSA,
            PA,
            self.start_ts,
            self.end_ts,
        )
        report = md.render_report(
            "Medusa",
            "Phantom Assassin",
            7,
            self.start_ts,
            self.end_ts,
            stats,
        )
        self.assertIn("Medusa（第一个英雄）", report)
        self.assertIn("Phantom Assassin（第二个英雄）", report)
        self.assertIn("第一个英雄 Medusa 的胜率", report)
        self.assertIn("统计时间范围：", report)
        self.assertIn("最近 7 天", report)
        self.assertIn("总场次：1", report)
        self.assertIn("当前只统计 All Draft（game_mode = 22）", report)
        self.assertIn(md.DURATION_NOTE, report)
        self.assertNotIn("ZeroDivisionError", report)

    def test_malformed_match_row_raises_interface_error(self):
        with self.assertRaises(md.MatchupError) as ctx:
            md.aggregate_matches(
                [{"duration": 1200}],
                MEDUSA,
                PA,
                self.start_ts,
                self.end_ts,
            )
        self.assertIn("接口返回异常", str(ctx.exception))


class GameModeTests(unittest.TestCase):
    def test_default_query_only_keeps_all_draft(self):
        sql = md.build_matchup_query(MEDUSA, PA, 1000, 2000)
        self.assertEqual(sql.count("game_mode = 22"), 2)
        self.assertNotIn("game_mode = 23", sql)

    def test_other_game_mode_is_queried_separately(self):
        sql = md.build_matchup_query(MEDUSA, PA, 1000, 2000, 23)
        self.assertEqual(sql.count("game_mode = 23"), 2)
        self.assertNotIn("game_mode = 22", sql)

    def test_game_mode_label(self):
        self.assertEqual(
            md.game_mode_label(22), "All Draft（game_mode = 22）"
        )
        self.assertEqual(md.game_mode_label(23), "Turbo（game_mode = 23）")
        self.assertEqual(md.game_mode_label(99), "game_mode = 99")


class CliAndNetworkTests(unittest.TestCase):
    def setUp(self):
        self.start_ts = FIXED_NOW - 7 * md.SECONDS_PER_DAY
        self.rows = [
            make_row(
                start_time=FIXED_NOW - 100,
                duration=1199,
                radiant_win=True,
            ),
            make_row(
                start_time=FIXED_NOW - 100,
                duration=2400,
                radiant_win=False,
                radiant_team=[PA, 1, 2, 3, 4],
                dire_team=[MEDUSA, 5, 6, 7, 8],
            ),
        ]

    def run_main(self, argv):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.object(md.time, "time", return_value=FIXED_NOW):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = md.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_main_success_outputs_chinese_report(self):
        with mock.patch.object(
            md, "fetch_heroes", return_value=HEROES_FIXTURE
        ), mock.patch.object(
            md, "fetch_matchup_rows", return_value=self.rows
        ) as fetch_rows:
            code, stdout, stderr = self.run_main(
                ["Medusa", "Phantom Assassin"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Dota 2 对位胜率", stdout)
        self.assertIn("Medusa（第一个英雄）", stdout)
        self.assertIn("Phantom Assassin（第二个英雄）", stdout)
        self.assertIn("总场次：2", stdout)
        self.assertIn("Medusa 胜场：2", stdout)
        self.assertIn("Medusa 胜率：100.00%", stdout)
        self.assertIn("当前只统计 All Draft（game_mode = 22）", stdout)
        self.assertIn(md.DURATION_NOTE, stdout)
        fetch_rows.assert_called_once_with(
            MEDUSA, PA, self.start_ts, FIXED_NOW, 22
        )

    def test_days_option_changes_query_range(self):
        with mock.patch.object(
            md, "fetch_heroes", return_value=HEROES_FIXTURE
        ), mock.patch.object(
            md, "fetch_matchup_rows", return_value=[]
        ) as fetch_rows:
            code, stdout, stderr = self.run_main(
                ["Medusa", "Phantom Assassin", "--days", "3"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("最近 3 天", stdout)
        fetch_rows.assert_called_once_with(
            MEDUSA, PA, FIXED_NOW - 3 * md.SECONDS_PER_DAY, FIXED_NOW, 22
        )

    def test_game_mode_option_filters_and_reports_selected_mode(self):
        with mock.patch.object(
            md, "fetch_heroes", return_value=HEROES_FIXTURE
        ), mock.patch.object(
            md, "fetch_matchup_rows", return_value=[]
        ) as fetch_rows:
            code, stdout, stderr = self.run_main(
                ["Medusa", "Phantom Assassin", "--game-mode", "23"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("当前只统计 Turbo（game_mode = 23）", stdout)
        self.assertNotIn("当前只统计 All Draft", stdout)
        fetch_rows.assert_called_once_with(
            MEDUSA, PA, self.start_ts, FIXED_NOW, 23
        )

    def test_unknown_hero_returns_nonzero_and_chinese_error(self):
        with mock.patch.object(
            md, "fetch_heroes", return_value=HEROES_FIXTURE
        ), mock.patch.object(md, "fetch_matchup_rows") as fetch_rows:
            code, stdout, stderr = self.run_main(["NotAHero", "Medusa"])
        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertIn("错误：未知英雄", stderr)
        self.assertIn("NotAHero", stderr)
        self.assertNotIn("Traceback", stderr)
        fetch_rows.assert_not_called()

    def test_same_hero_via_name_and_id_returns_nonzero(self):
        with mock.patch.object(
            md, "fetch_heroes", return_value=HEROES_FIXTURE
        ), mock.patch.object(md, "fetch_matchup_rows") as fetch_rows:
            code, stdout, stderr = self.run_main(["medusa", "94"])
        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("错误：两个英雄相同", stderr)
        self.assertIn("Medusa", stderr)
        self.assertNotIn("Traceback", stderr)
        fetch_rows.assert_not_called()

    def test_parameter_error_is_chinese_and_nonzero(self):
        for argv in (
            ["Medusa"],
            ["Medusa", "Phantom Assassin", "--days", "0"],
            ["Medusa", "Phantom Assassin", "--days", "abc"],
            ["Medusa", "Phantom Assassin", "--game-mode", "0"],
            ["Medusa", "Phantom Assassin", "--game-mode", "abc"],
        ):
            with self.subTest(argv=argv):
                code, stdout, stderr = self.run_main(argv)
                self.assertNotEqual(code, 0)
                self.assertEqual(stdout, "")
                self.assertIn("错误：参数错误", stderr)
                self.assertNotIn("Traceback", stderr)

    def test_network_failure_is_chinese_without_traceback(self):
        with mock.patch.object(
            md.urllib.request,
            "urlopen",
            side_effect=urllib.error.URLError("network unreachable"),
        ):
            code, stdout, stderr = self.run_main(
                ["Medusa", "Phantom Assassin"]
            )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("错误：", stderr)
        self.assertIn("网络", stderr)
        self.assertNotIn("Traceback", stderr)

    def test_malformed_interface_response_is_chinese_without_traceback(self):
        with mock.patch.object(
            md.urllib.request,
            "urlopen",
            return_value=FakeResponse({"rows": "not-a-list"}),
        ):
            code, stdout, stderr = self.run_main(
                ["Medusa", "Phantom Assassin"]
            )
        self.assertIn(code, (1, 2))
        self.assertEqual(stdout, "")
        self.assertIn("错误：", stderr)
        self.assertIn("接口返回异常", stderr)
        self.assertNotIn("Traceback", stderr)

    def test_fetch_matchup_rows_sends_user_agent_and_time_filter(self):
        with mock.patch.object(
            md.urllib.request,
            "urlopen",
            return_value=FakeResponse({"rows": []}),
        ) as urlopen:
            rows = md.fetch_matchup_rows(MEDUSA, PA, 1000, 2000)

        self.assertEqual(rows, [])
        request = urlopen.call_args.args[0]
        self.assertTrue(
            request.get_header("User-agent").startswith("Mozilla/5.0")
        )
        parsed = urllib.parse.urlsplit(request.full_url)
        self.assertEqual(parsed.path, "/api/explorer")
        sql = urllib.parse.parse_qs(parsed.query)["sql"][0]
        self.assertIn("start_time >= 1000", sql)
        self.assertIn("start_time <= 2000", sql)
        self.assertIn("radiant_team @> ARRAY[94]", sql)
        self.assertIn("dire_team @> ARRAY[44]", sql)
        self.assertIn("UNION ALL", sql)
        self.assertEqual(sql.count("game_mode = 22"), 2)
        self.assertEqual(sql.count("start_time >= 1000"), 2)
        self.assertEqual(sql.count("start_time <= 2000"), 2)

    def test_http_error_is_chinese_without_traceback(self):
        http_error = urllib.error.HTTPError(
            md.EXPLORER_URL,
            400,
            "Bad Request",
            hdrs=None,
            fp=io.BytesIO(json.dumps({"err": "Query read timeout"}).encode()),
        )
        with mock.patch.object(
            md.urllib.request, "urlopen", side_effect=http_error
        ):
            code, stdout, stderr = self.run_main(
                ["Medusa", "Phantom Assassin"]
            )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("错误：", stderr)
        self.assertIn("HTTP 400", stderr)
        self.assertNotIn("Traceback", stderr)


if __name__ == "__main__":
    unittest.main()
