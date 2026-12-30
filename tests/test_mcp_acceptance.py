"""Offline regressions for the private-plugin black-box report."""
from datetime import date, datetime, timezone
import importlib.util
import json
from pathlib import Path
import socket
from subprocess import CompletedProcess
import sys
import unittest
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from support import OfflineRuntime
from china_search import api, opencli, xiaohongshu
from china_search.core import SearchError
from china_search.transport import PublicReader


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP runtime is not installed")
class PrivateMCPAcceptanceTests(OfflineRuntime, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from china_search import mcp_server
        self.mcp = mcp_server
        today = patch.object(mcp_server.ctrip, "booking_today", return_value=date(2026, 11, 11))
        today.start()
        self.addCleanup(today.stop)

    def test_invalid_booking_requests_do_not_call_adapter(self):
        cases = [
            (self.mcp.ctrip_train, ("合肥南", "南京南", "2020-01-01")),
            (self.mcp.ctrip_flight_round, ("HFE", "CAN", "2020-01-01", "2020-01-03")),
            (self.mcp.ctrip_hotels, (12, "2020-01-01", "2020-01-02")),
            (self.mcp.ctrip_train, ("合肥南", "南京南", "2026-02-30")),
            (self.mcp.ctrip_train, ("合肥南", " 合肥南 ", "2026-11-14")),
            (self.mcp.ctrip_train, ("南京南", "合肥南", "2026-11-14", 2, "22:00", "18:00")),
            (self.mcp.ctrip_flight_round, ("HFE", "CAN", "2026-11-22", "2026-11-20")),
            (self.mcp.ctrip_hotels, (12, "2026-11-16", "2026-11-14")),
            (self.mcp.ctrip_hotels, (12, "2026-11-14", "2026-11-14")),
        ]
        with patch.object(opencli, "adapter_rows") as adapter:
            for tool, arguments in cases:
                with self.subTest(tool=tool.__name__, arguments=arguments):
                    result = tool(*arguments)
                    self.assertEqual(result["status"], "invalid_input")
                    self.assertEqual(result["items"], [])
                    self.assertEqual(result["errors"][0]["code"], "invalid_input")
            adapter.assert_not_called()

    def test_booking_day_is_utc_plus_eight(self):
        from china_search import ctrip
        instant = datetime(2026, 11, 10, 16, 0, tzinfo=timezone.utc)
        with patch.object(ctrip, "datetime") as clock:
            clock.now.side_effect = instant.astimezone
            self.assertEqual(ctrip.booking_today(), date(2026, 11, 11))

    def test_suggestions_and_hotels_publish_items_and_legacy_rows(self):
        suggestion = {"id": "4190936", "name": "南京博物院", "type": "sight", "cityId": 12}
        with patch.object(opencli, "adapter_rows", return_value=[suggestion]):
            result = self.mcp.search("ctrip", "南京博物院", city="南京")
        self.assertEqual(result["items"][0]["title"], suggestion["name"])
        self.assertEqual(result["items"][0]["facts"]["cityId"], 12)
        self.assertIsNone(result["items"][0]["canonical_url"])
        self.assertEqual(result["observed_rows"][0]["id"], suggestion["id"])
        self.assertIn("suggestions_only", result["reason_codes"])

        hotel = {"hotelId": "689773", "name": "样例酒店", "price": 192, "currency": "CNY",
                 "url": "https://hotels.ctrip.com/hotels/detail/?hotelid=689773"}
        with patch.object(opencli, "adapter_rows", return_value=[hotel]) as adapter:
            result = self.mcp.ctrip_hotels(12, "2026-11-11", "2026-11-13")
        adapter.assert_called_once()
        self.assertEqual(adapter.call_args.args, ("ctrip", "hotel-search", "12"))
        self.assertEqual(adapter.call_args.kwargs["options"],
                         ("--checkin", "2026-11-11", "--checkout", "2026-11-13", "--limit", "5"))
        self.assertEqual(result["query_context"]["checkin"], "2026-11-11")
        self.assertIn("date_unverified", result["reason_codes"])
        self.assertEqual(result["items"][0]["facts"]["display_price"]["amount"], 192)
        self.assertIsNone(result["observed_rows"][0]["price"])
        self.assertFalse(result["items"][0]["facts"]["availability_verified"])
        self.assertIsNone(result["items"][0]["facts"]["effective_dates"])
        with patch.object(opencli, "adapter_rows", return_value=[]):
            self.assertEqual(self.mcp.ctrip_hotels(999999, "2026-11-11", "2026-11-13")["status"], "no_match")

    def test_flight_list_fixture_separates_airport_terminal_and_day_offset(self):
        source = "https://flights.ctrip.com/online/list/round-hfe-can?depdate=2026-11-20_2026-11-22"
        base = {"airline": "新海航｜海南航空", "departureTime": "22:55", "departureAirport": "新桥国际机场",
                "arrivalTime": "01:10", "price": 669, "currency": "¥", "url": source}
        fixture = [
            {**base, "arrivalAirport": "+1天"},
            {**base, "airline": "另一航司", "arrivalTime": "01:10+1天", "arrivalAirport": "白云国际机场T2"},
            {**base, "arrivalAirport": "登机口", "terminal": "优惠"},
        ]
        with patch.object(opencli, "adapter_rows", return_value=fixture):
            result = self.mcp.ctrip_flight_round("HFE", "CAN", "2026-11-20", "2026-11-22")
        self.assertEqual(len(result["items"]), 3)  # shared query URL is not an entity ID
        first, second, third = (item["facts"] for item in result["items"])
        self.assertIsNone(first["arrivalAirport"])
        self.assertEqual(first["arrival_day_offset"], 1)
        self.assertEqual(second["outbound"]["arrivalAirport"], "白云国际机场")
        self.assertEqual(second["outbound"]["arrivalTime"], "01:10")
        self.assertEqual(second["outbound"]["arrival_day_offset"], 1)
        self.assertEqual(second["terminal"], "T2")
        self.assertIsNone(third["arrivalAirport"])
        self.assertIsNone(third["arrival_day_offset"])
        self.assertIsNone(third["terminal"])
        self.assertIsNone(first["inbound"])
        self.assertFalse(first["round_trip_complete"])
        self.assertEqual(first["price_basis"], "unknown")
        self.assertIsNone(first["price"])
        self.assertTrue(first["query_url_dates_match"])

    def test_mismatching_query_url_drops_observation(self):
        row = {"airline": "海南航空", "price": 669,
               "url": "https://flights.ctrip.com/online/list/round-hfe-can?depdate=2026-11-19_2026-11-22"}
        with patch.object(opencli, "adapter_rows", return_value=[row]):
            result = self.mcp.ctrip_flight_round("HFE", "CAN", "2026-11-20", "2026-11-22")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["observed_rows"], [])
        self.assertIn("query_url_date_mismatch", result["reason_codes"])

    def test_train_window_filters_without_claiming_full_coverage(self):
        base = {"departureStation": "南京南", "arrivalStation": "合肥南", "arrivalTime": "20:55",
                "seats": "二等座有票", "fromPrice": 69}
        morning = {**base, "trainNo": "G100", "departureTime": "6:53"}
        evening = {**base, "trainNo": "G101", "departureTime": "18:00"}
        with patch.object(opencli, "adapter_rows", return_value=[morning, evening]) as adapter:
            result = self.mcp.ctrip_train("南京南", "合肥南", "2026-11-14", 2, "18:00", "22:00")
        adapter.assert_called_once()
        self.assertEqual(adapter.call_args.args, ("ctrip", "train", "南京南", "合肥南"))
        self.assertEqual(adapter.call_args.kwargs["options"], ("--date", "2026-11-14", "--limit", "50"))
        self.assertEqual([item["title"] for item in result["items"]], ["G101"])
        self.assertIsNone(result["observed_rows"][0]["seats"])
        self.assertNotIn("二等座有票", json.dumps(result, ensure_ascii=False))
        self.assertIn("time_window_coverage_unverified", result["reason_codes"])
        with patch.object(opencli, "adapter_rows", return_value=[morning]):
            result = self.mcp.ctrip_train("南京南", "合肥南", "2026-11-14", 2, "18:00", "22:00")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["items"], [])
        self.assertIn("time_window_coverage_unverified", result["reason_codes"])

    def test_unknown_train_station_requires_upstream_evidence(self):
        error = opencli.command_error("COMMAND_EXEC", "unknown station", 1)
        with patch.object(opencli, "adapter_rows", side_effect=error):
            result = self.mcp.ctrip_train("XYZ", "合肥南", "2026-11-14")
        self.assertEqual(result["status"], "no_match")
        self.assertIn("station_not_found", result["reason_codes"])
        error = opencli.command_error("COMMAND_EXEC", "Ctrip train page did not render train cards", 1)
        with patch.object(opencli, "adapter_rows", side_effect=error):
            result = self.mcp.ctrip_train("XYZ", "合肥南", "2026-11-14")
        self.assertEqual(result["status"], "results_unverified")

    def test_adapter_retries_only_typed_transient_failures(self):
        row = {"name": "样例餐厅", "shop_id": "l7OiZAvzzmuws8as", "url": "https://www.dianping.com/shop/l7OiZAvzzmuws8as"}
        transient = opencli.command_error("COMMAND_EXEC", "fetch failed, ECONNRESET", 1)
        with patch.object(opencli, "run_command", side_effect=[transient, [row]]) as adapter, \
             patch.object(opencli, "sleep"), self.assertLogs(opencli.logger, "WARNING") as logs:
            result = self.mcp.search("dianping", "私有测试关键词", city="合肥")
        self.assertEqual(adapter.call_count, 2)
        self.assertEqual(result["items"][0]["title"], "样例餐厅")
        self.assertEqual(result["diagnostics"]["attempts"], 2)
        self.assertNotIn("私有测试关键词", "\n".join(logs.output))
        gate = opencli.command_error("AUTH_REQUIRED", "captcha", 77)
        with patch.object(opencli, "run_command", side_effect=gate) as adapter, self.assertLogs(opencli.logger):
            result = self.mcp.search("dianping", "南京菜", city="合肥")
        adapter.assert_called_once()
        self.assertEqual(result["status"], "verification_required")
        self.assertEqual(result["errors"][0]["failure_stage"], "platform")

    def test_xiaohongshu_latest_states_its_scope_and_invents_no_date(self):
        row = {"title": "样例", "url": "https://www.xiaohongshu.com/explore/123456789012345678901234",
               "published_at": "10-30"}
        with patch.object(xiaohongshu, "search_page", return_value=([row], {})):
            result = self.mcp.search("xiaohongshu", "南京攻略", latest=True)
        self.assertEqual((result["ranking"]["sort"], result["ranking"]["scope"]), ("latest", "candidates"))
        self.assertEqual(result["items"][0]["published_at_raw"], "10-30")
        self.assertIsNone(result["items"][0]["published_at"])

    def test_dianping_verification_does_not_fall_back_to_fake_detail(self):
        gate = opencli.command_error("AUTH_REQUIRED", "captcha", 77)
        url = "https://www.dianping.com/shop/l7OiZAvzzmuws8as"
        with patch.object(opencli, "fetch_detail", side_effect=gate) as fetch, \
             patch("china_search.transport.PublicReader.get") as http:
            result = self.mcp.fetch(url)
        fetch.assert_called_once()
        http.assert_not_called()
        self.assertEqual(result["items"], [])
        self.assertEqual(result["status"], "verification_required")
        self.assertEqual(result["errors"][0]["source_url"], url)
        self.assertTrue(result["errors"][0]["can_resume_from_open_tab"])

    def test_dianping_open_tab_reads_and_unbinds_without_navigation(self):
        url = "https://www.dianping.com/shop/l7OiZAvzzmuws8as"
        fields = {"shop_id": "l7OiZAvzzmuws8as", "url": url, "name": "样例餐厅",
                  "address": "样例路1号", "rating": 4.6, "review_count_raw": "1.2万", "price": 80}
        with patch.object(opencli, "command_prefix", return_value=["opencli"]), \
             patch.object(opencli, "run_command", side_effect=[{"url": url}, fields, {}]) as browser, \
             patch.object(api, "fetch") as navigate:
            result = self.mcp.fetch(url, from_open_tab=True)
        navigate.assert_not_called()
        self.assertEqual([call.args[1][3] for call in browser.call_args_list], ["bind", "eval", "unbind"])
        item = result["items"][0]
        self.assertEqual(item["source_scope"], "visible_shop_detail")
        self.assertEqual(item["title"], "样例餐厅")
        self.assertEqual(item["facts"]["rating"]["review_count"]["value"], 12000)
        self.assertTrue(item["facts"]["rating"]["review_count"]["approximate"])
        self.assertIsNone(item["reviews"])

    def test_dianping_open_tab_rejects_other_tabs_and_verification_before_read(self):
        url = "https://www.dianping.com/shop/l7OiZAvzzmuws8as"
        cases = [
            ("https://www.dianping.com/shop/other", "open_tab_mismatch"),
            ("https://example.com/?private=do-not-export", "open_tab_mismatch"),
            ("https://verify.meituan.com/?token=do-not-export", "verification_required"),
        ]
        for bound_url, expected in cases:
            with self.subTest(expected=expected), patch.object(opencli, "command_prefix", return_value=["opencli"]), \
                 patch.object(opencli, "run_command", side_effect=[{"url": bound_url}, {}]) as browser:
                result = self.mcp.fetch(url, from_open_tab=True)
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["items"], [])
                self.assertNotIn("do-not-export", json.dumps(result))
                self.assertEqual([call.args[1][3] for call in browser.call_args_list], ["bind", "unbind"])

    def test_dianping_open_tab_checks_identity_after_read(self):
        url = "https://www.dianping.com/shop/l7OiZAvzzmuws8as"
        wrong = {"shop_id": "l7OiZAvzzmuws8as", "url": "https://www.dianping.com/shop/other",
                 "name": "另一家店"}
        with patch.object(opencli, "command_prefix", return_value=["opencli"]), \
             patch.object(opencli, "run_command", side_effect=[{"url": url}, wrong, {}]):
            result = self.mcp.fetch(url, from_open_tab=True)
        self.assertEqual(result["status"], "permission_denied")
        self.assertEqual(result["items"], [])

    def test_amap_separates_location_candidates_and_zero_distance(self):
        with patch("china_search.amap.request_pois", return_value=[
            {"id": "ABC1", "name": "鸡鸣寺地铁站"}, {"id": "ABC2", "name": "古鸡鸣寺"},
        ]) as places:
            result = self.mcp.search("amap", "奶茶", city="南京", near="鸡鸣寺", poi_types="050000", limit=1)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["status"], "ambiguous_location")
        self.assertEqual(len(result["location_candidates"]), 2)
        places.assert_called_once()
        with patch("china_search.amap.request_amap") as request:
            result = self.mcp.amap_route("118.795246,32.061061", "118.795246,32.061061")
        request.assert_not_called()
        self.assertEqual(result["routes"][0]["distance_m"], 0)
        self.assertEqual(result["routes"][0]["duration_s"], 0)


class TransportAndOpenCLITests(unittest.TestCase):
    def test_redirect_to_non_public_address_is_blocked_before_request(self):
        def resolve(host, *args, **kwargs):
            address = "1.1.1.1" if host == "you.ctrip.com" else "198.18.0.7"
            return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (address, 443))]

        seen = []

        def respond(request):
            seen.append(request.url.host)
            return httpx.Response(302, headers={"Location": "https://hotels.ctrip.com/hotels/detail/?hotelid=689773"})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client, \
             patch("china_search.core.socket.getaddrinfo", side_effect=resolve):
            with self.assertRaises(SearchError) as captured:
                PublicReader(client=client, interval=0).get("https://you.ctrip.com/sight/nanjing12/4190936.html")
        error = captured.exception
        self.assertEqual(seen, ["you.ctrip.com"])
        self.assertEqual(error.code, "permission_denied")
        self.assertEqual(error.details["redirect_hops"], 1)
        self.assertEqual(error.details["address_scope"], "benchmark_range_present")
        self.assertNotIn("198.18.0.7", json.dumps(error.details))

    def test_opencli_distinguishes_bridge_timeout_and_malformed_json(self):
        self.assertEqual(opencli.command_error("BROWSER_CONNECT", "", 69).details["failure_stage"], "browser_bridge")
        self.assertEqual(opencli.command_error("TIMEOUT", "", 75).code, "opencli_timeout")
        with patch.object(opencli, "diagnostic_process", return_value=CompletedProcess([], 0, stdout=b"invalid json")):
            with self.assertRaises(SearchError) as captured:
                opencli.run_command(["opencli"], ["bilibili", "search"])
        self.assertEqual(captured.exception.code, "parser_changed")


if __name__ == "__main__":
    unittest.main()
