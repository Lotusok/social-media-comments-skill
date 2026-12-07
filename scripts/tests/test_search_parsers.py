"""Synthetic-payload tests for the browser search parsers.

These lock the field mapping; when a platform renames fields, update the
parser and this file together.

    .venv/bin/python -m unittest discover -s scripts/tests -v
"""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sf.search import parse_search_payloads  # noqa: E402


class ZhihuTest(unittest.TestCase):
    def test_answer_and_article(self):
        payload = {
            "data": [
                {
                    "object": {
                        "url": "https://api.zhihu.com/answers/123456",
                        "title": "如何评价 X",
                        "excerpt": "摘要 <b>加粗</b>",
                        "author": {"name": "张三"},
                        "voteup_count": 42,
                        "comment_count": 7,
                    }
                },
                {
                    "object": {
                        "url": "https://api.zhihu.com/articles/9988",
                        "title": "专栏文章",
                        "author": {"name": "李四"},
                    }
                },
            ]
        }
        posts = parse_search_payloads([payload], "zhihu", "测试")
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0].id, "123456")
        self.assertEqual(posts[0].url, "https://www.zhihu.com/answer/123456")
        self.assertEqual(posts[0].like_count, 42)
        self.assertNotIn("<b>", posts[0].text)
        self.assertEqual(posts[1].url, "https://zhuanlan.zhihu.com/p/9988")


class XiaohongshuTest(unittest.TestCase):
    def test_note_card(self):
        payload = {
            "data": {
                "items": [
                    {
                        "note_card": {
                            "note_id": "64f0abc123",
                            "display_title": "露营装备清单",
                            "desc": "正文",
                            "user": {"nickname": "小红"},
                            "interact_info": {"liked_count": "1.2万", "comment_count": "34"},
                        }
                    }
                ]
            }
        }
        posts = parse_search_payloads([payload], "xiaohongshu", "露营")
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].url, "https://www.xiaohongshu.com/explore/64f0abc123")
        self.assertEqual(posts[0].like_count, 12000)
        self.assertEqual(posts[0].comment_count, 34)


class DouyinTest(unittest.TestCase):
    def test_aweme_info(self):
        payload = {
            "data": [
                {
                    "aweme_info": {
                        "aweme_id": "7600000000000000001",
                        "desc": "一条抖音",
                        "author": {"nickname": "老王"},
                        "statistics": {"digg_count": 99, "comment_count": 8},
                    }
                }
            ]
        }
        posts = parse_search_payloads([payload], "douyin", "测试")
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].id, "7600000000000000001")
        self.assertEqual(posts[0].like_count, 99)
        self.assertEqual(posts[0].url, "https://www.douyin.com/video/7600000000000000001")


class KuaishouTest(unittest.TestCase):
    def test_photo_node(self):
        payload = {
            "data": {
                "search": {
                    "list": [
                        {
                            "photo": {
                                "id": "3xabc",
                                "photoId": "3xabc",
                                "caption": "快手标题",
                                "likeCount": 7,
                                "user": {"name": "老铁"},
                            }
                        }
                    ]
                }
            }
        }
        posts = parse_search_payloads([payload], "kuaishou", "测试")
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].id, "3xabc")
        self.assertEqual(posts[0].author, "老铁")


class DedupeTest(unittest.TestCase):
    def test_same_id_across_pages_kept_once(self):
        payload = {"data": [{"aweme_info": {"aweme_id": "1", "desc": "a"}}]}
        posts = parse_search_payloads([payload, payload], "douyin", "x")
        self.assertEqual(len(posts), 1)


if __name__ == "__main__":
    unittest.main()
