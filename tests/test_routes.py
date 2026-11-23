"""Synthetic route responses: estimates never come from POI straight-line distance."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import httpx
from china_search import route
from china_search.cli import main
from china_search.core import SearchError

ORIGIN = "117.267000,31.836000"
DESTINATION = "117.280000,31.850000"


def response(**fields):
    return httpx.Response(200, json={"status": "1", "infocode": "10000", "route": fields})


class RouteTests(unittest.TestCase):
    def setUp(self):
        files = patch("china_search.config.configuration_paths", return_value=[])
        files.start()
        self.addCleanup(files.stop)
        key = patch.dict("os.environ", {"AMAP_API_KEY": "synthetic-route-key"})
        key.start()
        self.addCleanup(key.stop)

    def invoke(self, reply, **kwargs):
        calls = []
        def handle(request):
            calls.append(request)
            if isinstance(reply, Exception):
                raise reply
            return reply
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch("httpx.Client", return_value=client):
            result = route(ORIGIN, DESTINATION, **kwargs)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].url.host, "restapi.amap.com")
        self.assertEqual(calls[0].url.params["origin"], ORIGIN)
        self.assertEqual(calls[0].url.params["destination"], DESTINATION)
        self.assertEqual(calls[0].url.params["key"], "synthetic-route-key")
        self.assertNotIn("synthetic-route-key", json.dumps(result))
        return result, calls[0]

    def test_walking_route_keeps_actual_route_distance_and_estimate(self):
        result, request = self.invoke(response(paths=[{"distance": "2100", "duration": "1800"}]))
        self.assertEqual(request.url.path, "/v3/direction/walking")
        first = result["routes"][0]
        self.assertEqual((first["distance_m"], first["duration_s"]), (2100, 1800))
        self.assertEqual(first["duration_kind"], "estimated")
        self.assertEqual(result["request"]["origin"]["coordinate_system"], "GCJ-02")
        self.assertIsNone(result["request"]["departure_date"])
        self.assertIsNone(first["cost_cny"])
        self.assertEqual(result["source"]["method"], "amap_api")
        self.assertTrue(result["source"]["observed_at"])

    def test_driving_limit_order_tolls_and_missing_duration(self):
        result, request = self.invoke(response(paths=[{"distance": "4100", "duration": [], "tolls": "2.5"},
                                                     {"distance": "4500", "duration": "900"}]),
                                      mode="driving", limit=1)
        self.assertEqual(request.url.path, "/v3/direction/driving")
        self.assertEqual(request.url.params["strategy"], "0")
        self.assertEqual(len(result["routes"]), 1)
        first = result["routes"][0]
        self.assertIsNone(first["duration_s"])
        self.assertEqual(first["tolls_cny"], 2.5)

    def test_transit_city_date_time_cost_and_alternative_lines(self):
        transit = {"duration": "1900", "distance": "6000", "cost": "3", "walking_distance": "900",
                   "segments": [{"bus": {"buslines": [{"name": "地铁1号线"}, {"name": "备用公交"}]}},
                                {"railway": {"name": "测试城际"}}]}
        result, request = self.invoke(response(transits=[transit]), mode="transit", city="合肥",
                                      destination_city="南京", date="2026-11-07", time="18:30")
        self.assertEqual(request.url.path, "/v3/direction/transit/integrated")
        for key, value in {"city": "合肥", "cityd": "南京", "date": "2026-11-07", "time": "18:30"}.items():
            self.assertEqual(request.url.params[key], value)
        first = result["routes"][0]
        self.assertEqual((first["cost_cny"], first["walking_distance_m"]), (3, 900))
        self.assertEqual(first["transit_segments"][0]["alternatives"], ["地铁1号线", "备用公交"])
        self.assertEqual(result["request"]["departure_time_basis"], "origin_local")

    def test_transit_without_departure_does_not_send_current_date(self):
        result, request = self.invoke(response(transits=[{"duration": "1200"}]), mode="transit", city="合肥")
        self.assertNotIn("date", request.url.params)
        self.assertNotIn("time", request.url.params)
        self.assertIsNone(result["routes"][0]["distance_m"])
        self.assertIsNone(result["routes"][0]["cost_cny"])

    def test_invalid_conditions_fail_before_network(self):
        cases = ({"mode": "bicycling"}, {"mode": "transit"}, {"city": "合肥"}, {"limit": True},
                 {"limit": 4}, {"date": "2026-11-07", "time": "18:30"},
                 {"mode": "transit", "city": "合肥", "date": "2026-11-07"},
                 {"mode": "transit", "city": "合肥", "time": "18:30"},
                 {"mode": "transit", "city": "合肥", "date": "2026-02-29", "time": "18:30"},
                 {"mode": "transit", "city": "合肥", "date": "2026-11-07", "time": "24:00"})
        with patch("httpx.Client") as client:
            for kwargs in cases:
                with self.subTest(kwargs=kwargs), self.assertRaises(SearchError) as caught:
                    route(ORIGIN, DESTINATION, **kwargs)
                self.assertEqual(caught.exception.code, "invalid_input")
            with self.assertRaises(SearchError):
                route("31.836,117.267", DESTINATION)
        client.assert_not_called()

    def test_empty_routes_and_malformed_response_are_different(self):
        empty, _ = self.invoke(response(paths=[]))
        self.assertEqual(empty["status"], "no_match")
        for reply in (response(), response(paths={}), response(paths=[{}]),
                      httpx.Response(200, json={"status": "1", "infocode": "10000"})):
            with self.subTest(reply=reply), self.assertRaises(SearchError) as caught:
                self.invoke(reply)
            self.assertEqual(caught.exception.code, "provider_error")

    def test_missing_key_cli_is_structured_and_offline(self):
        out = io.StringIO()
        with patch.dict("os.environ", {"AMAP_API_KEY": ""}), patch("httpx.Client") as client, redirect_stdout(out):
            status = main(["route", "--origin", ORIGIN, "--destination", DESTINATION])
        self.assertEqual(status, 3)
        self.assertEqual(json.loads(out.getvalue())["status"], "configuration_required")
        client.return_value.__enter__.return_value.stream.assert_not_called()

    def test_key_and_network_errors_are_sanitized_without_retry(self):
        for reply, expected in ((httpx.Response(200, json={"status": "0", "infocode": "10001",
                                                          "info": "synthetic-route-key"}), "configuration_required"),
                                (httpx.ConnectError("?key=synthetic-route-key"), "network_unavailable")):
            calls = []
            def handle(request):
                calls.append(request)
                if isinstance(reply, Exception):
                    raise reply
                return reply
            client = httpx.Client(transport=httpx.MockTransport(handle))
            with patch("httpx.Client", return_value=client), self.assertRaises(SearchError) as caught:
                route(ORIGIN, DESTINATION)
            self.assertEqual(caught.exception.code, expected)
            self.assertNotIn("synthetic-route-key", str(caught.exception))
            self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
