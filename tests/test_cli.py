#!/usr/bin/env python3
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import requests
from PIL import Image
from wechat_draft_publisher import cli as wechat_draft


class FakeResponse:
    def __init__(self, data: dict):
        self.data = data

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self.data


class WeChatDraftTests(unittest.TestCase):
    def test_parse_and_render_remove_duplicate_title(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            article = Path(temp_name) / "article.md"
            cover = Path(temp_name) / "cover.jpg"
            Image.new("RGB", (100, 100), "green").save(cover)
            article.write_text(
                "---\n"
                "title: Test title\n"
                "author: Demo Author\n"
                "cover: ./cover.jpg\n"
                "---\n"
                "# Test title\n\n"
                "Hello **world**.\n",
                encoding="utf-8",
            )
            source = wechat_draft.parse_frontmatter(article)
            prepared, assets = wechat_draft.prepare_article(source, None, upload=False)
            self.assertEqual(prepared.title, "Test title")
            self.assertNotIn("<h1", prepared.content)
            self.assertIn("<strong>world</strong>", prepared.content)
            self.assertEqual(assets["cover"], str(cover.resolve()))

    def test_prepare_article_uploads_local_body_image_and_cover(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            directory = Path(temp_name)
            article = directory / "article.md"
            cover = directory / "cover.jpg"
            body_image = directory / "body.png"
            Image.new("RGB", (100, 100), "green").save(cover)
            Image.new("RGB", (100, 100), "blue").save(body_image)
            article.write_text(
                "---\n"
                "title: Upload test\n"
                "cover: ./cover.jpg\n"
                "---\n"
                "Body\n\n"
                "![demo](./body.png)\n",
                encoding="utf-8",
            )
            client = Mock()
            client.upload_content_image.return_value = "https://mmbiz.qpic.cn/demo"
            client.upload_permanent_cover.return_value = "COVER_MEDIA_ID"
            prepared, assets = wechat_draft.prepare_article(
                wechat_draft.parse_frontmatter(article), client, upload=True
            )
            self.assertEqual(prepared.thumb_media_id, "COVER_MEDIA_ID")
            self.assertIn("https://mmbiz.qpic.cn/demo", prepared.content)
            self.assertEqual(assets["body_images"], [str(body_image.resolve())])
            client.upload_content_image.assert_called_once()
            client.upload_permanent_cover.assert_called_once_with(cover.resolve())

    def test_stable_token_is_cached(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            token_file = Path(temp_name) / "token.json"
            session = Mock()
            session.request.return_value = FakeResponse(
                {"access_token": "TOKEN", "expires_in": 7200}
            )
            client = wechat_draft.WeChatClient(
                "APPID", "SECRET", session=session, token_file=token_file
            )
            self.assertEqual(client.get_stable_token(), "TOKEN")
            self.assertEqual(client.get_stable_token(), "TOKEN")
            self.assertEqual(session.request.call_count, 1)
            cached = json.loads(token_file.read_text(encoding="utf-8"))
            self.assertEqual(cached["access_token"], "TOKEN")

    def test_external_body_image_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            directory = Path(temp_name)
            article = directory / "article.md"
            cover = directory / "cover.jpg"
            Image.new("RGB", (100, 100), "green").save(cover)
            article.write_text(
                "---\n"
                "title: External image test\n"
                "cover: ./cover.jpg\n"
                "---\n"
                "![demo](https://example.com/demo.jpg)\n",
                encoding="utf-8",
            )
            with self.assertRaises(wechat_draft.WeChatDraftError):
                wechat_draft.prepare_article(
                    wechat_draft.parse_frontmatter(article), None, upload=False
                )

    def test_extract_wechat_observed_ip(self) -> None:
        error = wechat_draft.WeChatAPIError(
            "WeChat API error 40164: invalid ip 120.231.206.194 "
            "ipv6 ::ffff:120.231.206.194, not in whitelist",
            40164,
        )
        self.assertEqual(
            wechat_draft.extract_wechat_observed_ip(error), "120.231.206.194"
        )

    def test_compact_html_for_wechat_preserves_visual_structure(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            html = Path(temp_name) / "article.html"
            repeated = "".join(
                '<h3 style="font-size:20px;color:#1A1A2E;margin:32px 0 14px;'
                'padding-left:12px;border-left:4px solid #FF6B81;">Section</h3>'
                '<p style="margin:12px 0;">Body</p>'
                for _ in range(100)
            )
            html.write_text(
                '<html><body><div class="cover" style="padding:90px 50px;">'
                "<h1>Cover</h1></div>"
                '<div class="container" style="padding:40px 30px;">'
                f"{repeated}</div></body></html>",
                encoding="utf-8",
            )
            soup = wechat_draft.compact_html_for_wechat(html)
            compact = str(soup)
            self.assertIn("Cover", compact)
            self.assertIn("border-left:4px solid #f68", compact)
            self.assertIn("font-size:18px", compact)
            self.assertLess(len(compact), len(html.read_text(encoding="utf-8")))

    def test_html_cli_accepts_hybrid_selectors(self) -> None:
        args = wechat_draft.build_parser().parse_args(
            [
                "update-html",
                "MEDIA_ID",
                "article.html",
                "--title",
                "Hybrid test",
                "--hybrid",
                "--hybrid-selector",
                ".cover",
                "--hybrid-selector",
                ".timeline",
            ]
        )
        self.assertTrue(args.hybrid)
        self.assertEqual(args.hybrid_selector, [".cover", ".timeline"])

    def test_wechat_title_accepts_direct_chinese_text(self) -> None:
        wechat_draft.validate_article_metadata(
            "泡泡玛特与王宁：段永平118亿押注的底层逻辑", "Demo", ""
        )
        with self.assertRaises(wechat_draft.WeChatDraftError):
            wechat_draft.validate_article_metadata(
                "这是一个超过微信限制的公众号草稿标题这是一个超过微信限制的公众号草稿标题",
                "Demo",
                "",
            )

    def test_json_payload_preserves_chinese_text(self) -> None:
        session = Mock()
        session.request.return_value = FakeResponse({"errcode": 0, "errmsg": "ok"})
        client = wechat_draft.WeChatClient("APPID", "SECRET", session=session)
        client._request_json(
            "POST",
            "/cgi-bin/draft/update",
            token="TOKEN",
            json_data={"title": "泡泡玛特"},
        )
        body = session.request.call_args.kwargs["data"]
        self.assertIn("泡泡玛特".encode("utf-8"), body)
        self.assertNotIn(b"\\\\u", body)

    def test_json_response_is_decoded_as_utf8(self) -> None:
        response = requests.Response()
        response.status_code = 200
        response.headers["Content-Type"] = "text/plain"
        response._content = '{"title":"泡泡玛特"}'.encode("utf-8")
        session = Mock()
        session.request.return_value = response
        client = wechat_draft.WeChatClient("APPID", "SECRET", session=session)
        data = client._request_json("GET", "/cgi-bin/example", token="TOKEN")
        self.assertEqual(data["title"], "泡泡玛特")

    def test_delete_permanent_material_uses_official_endpoint(self) -> None:
        client = wechat_draft.WeChatClient("APPID", "SECRET")
        client.api_json = Mock(return_value={"errcode": 0})
        client.delete_permanent_material("MEDIA_ID")
        client.api_json.assert_called_once_with(
            "POST",
            "/cgi-bin/material/del_material",
            json_data={"media_id": "MEDIA_ID"},
        )


if __name__ == "__main__":
    unittest.main()
