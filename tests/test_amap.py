"""Synthetic AMap replies exercise the public API without consuming a real key."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import httpx
from china_search import search
from china_search.cli import main
from china_search.core import SearchError, validate_url


def poi(poi_id="BTEST1", name="测试江西菜", **extra):
    return {"id": poi_id, "name": name, "location": "117.267000,31.836000",
            "cityname": "合肥市", "adname": "包河区", **extra}


def reply(rows):
    return httpx.Response(200, json={"status": "1", "infocode": "10000", "pois": rows})


class AMapTests(unittest.TestCase):
    def setUp(self):
        files = patch("china_search.config.configuration_paths", return_value=[])
        files.start()
        self.addCleanup(files.stop)
        self.key = patch.dict("os.environ", {"AMAP_API_KEY": "synthetic-test-key"})
        self.key.start()
        self.addCleanup(self.key.stop)

    def test_city_search_normalizes_source_and_unknowns(self):
        def handle(request):
            self.assertEqual(request.url.host, "restapi.amap.com")
            self.assertEqual(request.url.path, "/v3/place/text")
            self.assertEqual(request.url.params["citylimit"], "true")
            self.assertEqual(request.url.params["city"], "合肥")
            self.assertEqual(request.url.params["key"], "synthetic-test-key")
            return reply([poi(address=[], biz_ext={"rating": [], "cost": ""})])
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch("httpx.Client", return_value=client):
            result = search("江西菜", "amap", city="合肥")
        item = result["items"][0]
        self.assertEqual(item["platform"], "amap")
        self.assertEqual(item["canonical_url"], "https://www.amap.com/place/BTEST1")
        self.assertEqual(item["kind"], "place")
        self.assertNotIn("rating", item["facts"])
        self.assertNotIn("address", item["facts"])
        self.assertIsNone(item["reviews"])
        self.assertEqual(item["field_provenance"]["facts"]["method"], "amap_api")
        self.assertNotIn("synthetic-test-key", json.dumps(result))
        with self.assertRaises(SearchError):
            validate_url(item["original_url"])

    def test_ambiguous_campus_stops_before_nearby(self):
        calls = []
        def handle(request):
            calls.append(request)
            return reply([poi("BEAST", "科大东校区"), poi("BWEST", "科大西校区")])
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch("httpx.Client", return_value=client):
            result = search("江西菜", "amap", city="合肥", near="科大")
        self.assertEqual(result["status"], "ambiguous_location")
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["search_context"]["stage"], "resolve_center")

    def test_exact_landmark_and_distance_sort(self):
        calls = []
        def handle(request):
            calls.append(request)
            if request.url.path.endswith("/text"):
                return reply([poi("BWEST", "科大西校区"), poi("BEAST", "科大东校区")])
            self.assertEqual(request.url.params["location"], "117.267000,31.836000")
            self.assertEqual(request.url.params["radius"], "2000")
            self.assertEqual(request.url.params["types"], "050000")
            return reply([poi("BFAR", "稍远分店", distance="800"),
                          poi("BNEAR", "较近分店", distance="200", biz_ext={"rating": "4.6", "cost": "52"})])
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch("httpx.Client", return_value=client):
            result = search("江西菜", "amap", city="合肥", near="科大东校区", radius=2000,
                            poi_types="050000")
        self.assertEqual(len(calls), 2)
        first = result["items"][0]
        self.assertEqual(first["platform_id"], "BNEAR")
        self.assertEqual(first["facts"]["distance_m"], 200)
        self.assertEqual(first["facts"]["distance_kind"], "straight_line")
        self.assertEqual(first["facts"]["location"]["coordinate_system"], "GCJ-02")
        self.assertEqual(first["facts"]["price_per_person"]["value"], 52)
        self.assertEqual(result["search_context"]["center"]["name"], "科大东校区")

    def test_coordinates_and_city_validation_happens_before_request(self):
        invalid = ({"location": "31.8,117.2"}, {"location": "181,30"}, {"location": "117.1234567,31"},
                   {"near": "科大", "location": "117,31", "city": "合肥"}, {"radius": 50001},
                   {"city": ""}, {"poi_types": "restaurant"})
        with patch("httpx.Client") as client:
            for kwargs in invalid:
                with self.subTest(kwargs=kwargs), self.assertRaises(SearchError):
                    search("江西菜", "amap", **kwargs)
        client.assert_not_called()

    def test_key_missing_cli_is_structured_and_offline(self):
        output = io.StringIO()
        with patch.dict("os.environ", {"AMAP_API_KEY": ""}), patch("httpx.Client") as client, redirect_stdout(output):
            status = main(["search", "江西菜", "--platform", "amap", "--city", "合肥"])
        self.assertEqual(status, 3)
        self.assertEqual(json.loads(output.getvalue())["status"], "configuration_required")
        client.return_value.__enter__.return_value.stream.assert_not_called()

    def test_api_quota_redirect_and_network_failures_do_not_leak_key(self):
        responses = (
            httpx.Response(200, json={"status": "0", "infocode": "10003", "info": "synthetic-test-key"}),
            httpx.Response(200, json={"status": "0", "infocode": "10001"}),
            httpx.Response(302, headers={"Location": "https://example.com/?key=synthetic-test-key"}),
            httpx.ConnectError("https://restapi.amap.com/?key=synthetic-test-key"),
        )
        for response, expected in zip(responses, ("rate_limited", "configuration_required",
                                                  "provider_error", "network_unavailable")):
            calls = []
            def handle(request):
                calls.append(request)
                if isinstance(response, Exception):
                    raise response
                return response
            client = httpx.Client(transport=httpx.MockTransport(handle))
            with self.subTest(expected=expected), patch("httpx.Client", return_value=client):
                with self.assertRaises(SearchError) as caught:
                    search("江西菜", "amap", city="合肥")
                self.assertEqual(caught.exception.code, expected)
                self.assertNotIn("synthetic-test-key", str(caught.exception))
                self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
