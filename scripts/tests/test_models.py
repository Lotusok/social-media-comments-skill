"""Row/column contract tests: numbers stay numbers, text stays one line."""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sf.models import COMMENT_FIELDS, Comment, dedupe, enrich_rows, thread_rows  # noqa: E402


class ThreadTest(unittest.TestCase):
    def _mk(self, cid, author, text, **kw):
        return Comment(platform="bilibili", post_id="p", post_url="u", post_title="t",
                       comment_id=cid, author=author, text=text, **kw)

    def test_floor_level_and_reply_to(self):
        root = self._mk("r1", "楼主", "root")
        sub = self._mk("s1", "甲", "reply", parent_id="r1", root_id="r1", is_sub=True)
        sub2 = self._mk("s2", "乙", "nested", parent_id="s1", root_id="r1", is_sub=True)
        rows = thread_rows([root, sub, sub2])
        self.assertEqual([r["level"] for r in rows], [1, 2, 2])
        self.assertEqual([r["floor"] for r in rows], [1, 1, 1])
        self.assertEqual(rows[0]["is_sub"], "根评论")
        self.assertEqual(rows[1]["reply_to"], "楼主")
        self.assertEqual(rows[2]["reply_to"], "甲")  # 楼中楼回复上一层
        # 线程顺序：根评论后紧跟它的子评论
        self.assertEqual([r["comment_id"] for r in rows], ["r1", "s1", "s2"])

    def test_orphan_reply_becomes_root(self):
        orphan = self._mk("x1", "孤", "lost", parent_id="gone", root_id="gone", is_sub=True)
        rows = thread_rows([orphan])
        self.assertEqual(rows[0]["level"], 1)
        self.assertEqual(rows[0]["floor"], 1)

    def test_enrich_rows_from_jsonl(self):
        row = self._mk("r1", "楼主", "root").to_row()
        rows = enrich_rows([row])
        self.assertEqual(rows[0]["floor"], 1)
        self.assertEqual(rows[0]["level"], 1)


class ToRowTest(unittest.TestCase):
    def test_numeric_fields_not_stringified(self):
        c = Comment(
            platform="bilibili",
            post_id="BV1",
            post_url="u",
            post_title="t",
            comment_id="1",
            text=" 多行\n\n\n文本 ",
            like_count=42,
            reply_count=0,
        )
        row = c.to_row()
        self.assertIsInstance(row["like_count"], int)
        self.assertEqual(row["like_count"], 42)
        self.assertEqual(row["reply_count"], 0)
        self.assertEqual(set(row), set(COMMENT_FIELDS))

    def test_text_collapsed_and_media_joined(self):
        c = Comment(
            platform="xhs",
            post_id="p",
            post_url="u",
            post_title="t",
            comment_id="c",
            text="a\r\nb\n\n\n\nc",
            media=["https://a/1.jpg", "https://a/2.jpg"],
        )
        row = c.to_row()
        self.assertNotIn("\r", row["text"])
        self.assertEqual(row["media"], "https://a/1.jpg https://a/2.jpg")
        self.assertEqual(row["is_sub"], "0")

    def test_none_like_count_preserved(self):
        c = Comment(platform="p", post_id="p", post_url="u", post_title="t", comment_id="c", text="x")
        self.assertIsNone(c.to_row()["like_count"])

    def test_dedupe_keeps_first(self):
        a = Comment(platform="p", post_id="p", post_url="u", post_title="t", comment_id="1", text="a")
        b = Comment(platform="p", post_id="p", post_url="u", post_title="t", comment_id="1", text="b")
        self.assertEqual([c.text for c in dedupe([a, b])], ["a"])


if __name__ == "__main__":
    unittest.main()
