"""无网络单元测试：日期、相关性、去重哈希、去哪儿 JSON 解析。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from furong.adapters.qunar import parse_qunar
from furong.relevance import analyze
from furong.utils import normalize_text, parse_date, simhash64, text_hash


class TestDate(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(parse_date("2026-10-30"), "2026-10-30")
        self.assertEqual(parse_date("2026/1/5"), "2026-01-05")
        self.assertEqual(parse_date("2026年3月7日"), "2026-03-07")
        self.assertEqual(parse_date("/Date(1793115970000+0800)/"), "2026-10-27")
        self.assertEqual(parse_date(""), "")
        self.assertEqual(parse_date("not-a-date"), "")


class TestRelevance(unittest.TestCase):
    def test_local_only(self):
        r = analyze("芙蓉镇的瀑布和夜景很震撼，米豆腐好吃", source_is_poi=True)
        self.assertEqual(r.scope, "芙蓉镇")
        self.assertTrue(r.is_relevant)

    def test_mixed(self):
        r = analyze("芙蓉镇瀑布很美，第二天去了凤凰古城，人太多", source_is_poi=True)
        self.assertEqual(r.scope, "联游芙蓉镇")
        self.assertTrue(r.is_relevant)
        self.assertIn("芙蓉镇", r.scoped_body)
        self.assertNotIn("凤凰", r.scoped_body)

    def test_other(self):
        r = analyze("张家界天门山索道很壮观，袁家界风景好", source_is_poi=True)
        self.assertEqual(r.scope, "其他景区")
        self.assertFalse(r.is_relevant)

    def test_focused_local(self):
        text = ("芙蓉镇" * 6) + "值得来，顺便去了凤凰古城"
        r = analyze(text, source_is_poi=False)
        self.assertEqual(r.scope, "芙蓉镇")


class TestHash(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_text("芙蓉镇，真 美！"), normalize_text("芙蓉镇真美"))
        self.assertEqual(text_hash("芙蓉镇，真 美！"), text_hash("芙蓉镇真美"))

    def test_simhash_close(self):
        a = simhash64("芙蓉镇的瀑布夜景非常震撼，吊脚楼很有特色")
        b = simhash64("芙蓉镇的瀑布夜景非常震撼，吊脚楼很有特色！")
        self.assertLessEqual(bin(a ^ b).count("1"), 8)


class TestQunarParse(unittest.TestCase):
    def test_parse(self):
        html = (
            '<script>window.context = {"touchTimeObj": touchTimeObj, "data": '
            '{"ret":true,"data":{"total":1,"commentAvgScore":4.5,'
            '"commentList":[{"commentId":"1","content":"很好","date":"2026-01-01","score":5}]}}};</script>'
        )
        out = parse_qunar(html)
        self.assertEqual(out["total"], 1)
        self.assertEqual(len(out["comments"]), 1)
        self.assertEqual(out["comments"][0]["commentId"], "1")


if __name__ == "__main__":
    unittest.main()
