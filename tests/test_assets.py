from __future__ import annotations

import gzip
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

from app import assets

PAGE = ("<!doctype html><html><body>" + "<p>Today</p>" * 400 + "</body></html>").encode()


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = pathlib.Path(self._tmp.name)
        self.page = self.dir / "index.html"
        self.page.write_bytes(PAGE)
        self.sidecars = self.dir / "prebuilt"
        patcher = patch.object(assets, "PRECOMPRESSED_DIR", self.sidecars)
        patcher.start()
        self.addCleanup(patcher.stop)
        saved = dict(assets._assets)
        assets._assets.clear()
        self.addCleanup(lambda: (assets._assets.clear(), assets._assets.update(saved)))


class ShellResponseTests(_Base):
    def test_the_page_is_sent_gzipped_with_a_content_hash_etag(self) -> None:
        reply = assets.response(self.page, {"accept-encoding": "gzip, deflate"})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["content-encoding"], "gzip")
        self.assertEqual(reply.headers["vary"], "Accept-Encoding")
        self.assertEqual(reply.headers["cache-control"], "no-cache")
        self.assertEqual(gzip.decompress(reply.body), PAGE)
        version = assets.version(self.page)
        self.assertEqual(reply.headers["etag"], f'"{version}-gz"')
        self.assertEqual(reply.headers["x-asset-version"], version)
        self.assertLess(len(reply.body), len(PAGE) // 4)

    def test_a_browser_that_has_this_version_gets_a_304_with_no_body(self) -> None:
        first = assets.response(self.page, {"accept-encoding": "gzip"})
        for tag in (first.headers["etag"], f'W/{first.headers["etag"]}',
                    f'"{assets.version(self.page)}"', f'"other", {first.headers["etag"]}', "*"):
            again = assets.response(self.page, {"accept-encoding": "gzip", "if-none-match": tag})
            self.assertEqual(again.status_code, 304, tag)
            self.assertEqual(again.body, b"")
            self.assertEqual(again.headers["etag"], first.headers["etag"])
            self.assertNotIn("content-encoding", again.headers)

    def test_an_old_version_is_sent_the_new_page(self) -> None:
        reply = assets.response(self.page, {"accept-encoding": "gzip",
                                            "if-none-match": '"0123456789abcdef-gz"'})
        self.assertEqual(reply.status_code, 200)

    def test_compression_happens_once_per_version_of_the_file(self) -> None:
        with patch.object(assets.gzip, "compress", wraps=gzip.compress) as compress:
            for _ in range(5):
                assets.response(self.page, {"accept-encoding": "gzip"})
            self.assertEqual(compress.call_count, 1)
            # The file changes (a deploy): it is read and compressed again, once.
            self.page.write_bytes(PAGE + b"<!-- v2 -->")
            os.utime(self.page, ns=(1, 1))
            reply = assets.response(self.page, {"accept-encoding": "gzip"})
            assets.response(self.page, {"accept-encoding": "gzip"})
            self.assertEqual(compress.call_count, 2)
        self.assertEqual(gzip.decompress(reply.body), PAGE + b"<!-- v2 -->")

    def test_the_etag_changes_with_the_content_and_only_with_it(self) -> None:
        before = assets.version(self.page)
        os.utime(self.page, ns=(5, 5))                      # touched, same bytes
        self.assertEqual(assets.version(self.page), before)
        self.page.write_bytes(PAGE + b"x")
        self.assertNotEqual(assets.version(self.page), before)

    def test_a_client_that_takes_no_encoding_gets_the_plain_bytes(self) -> None:
        for header in ({}, {"accept-encoding": "identity"}, {"accept-encoding": "gzip;q=0"}):
            reply = assets.response(self.page, header)
            self.assertNotIn("content-encoding", reply.headers)
            self.assertEqual(reply.body, PAGE)
            self.assertEqual(reply.headers["etag"], f'"{assets.version(self.page)}"')

    def test_a_tiny_file_is_not_worth_compressing(self) -> None:
        small = self.dir / "small.js"
        small.write_bytes(b"self.x=1;")
        reply = assets.response(small, {"accept-encoding": "gzip, br"})
        self.assertNotIn("content-encoding", reply.headers)
        self.assertNotIn("vary", reply.headers)
        self.assertEqual(reply.body, b"self.x=1;")

    def test_extra_headers_and_media_type_are_kept(self) -> None:
        reply = assets.response(self.page, {}, media_type="application/javascript",
                                extra_headers={"Service-Worker-Allowed": "/"})
        self.assertEqual(reply.headers["service-worker-allowed"], "/")
        self.assertTrue(reply.headers["content-type"].startswith("application/javascript"))

    def test_a_missing_file_has_no_version(self) -> None:
        self.assertIsNone(assets.version(self.dir / "nope.html"))


class BrotliTests(_Base):
    def test_without_a_brotli_body_the_first_request_gets_gzip(self) -> None:
        with patch.object(assets, "_brotli", None):
            reply = assets.response(self.page, {"accept-encoding": "br, gzip"})
        self.assertEqual(reply.headers["content-encoding"], "gzip")

    def test_a_body_made_at_build_time_is_served_without_the_package(self) -> None:
        version = assets.Asset(self.page, PAGE, (0, 0)).version
        self.sidecars.mkdir()
        (self.sidecars / f"index.html.{version}.br").write_bytes(b"BROTLI-BODY")
        with patch.object(assets, "_brotli", None):
            reply = assets.response(self.page, {"accept-encoding": "gzip, br"})
            self.assertEqual(reply.headers["content-encoding"], "br")
            self.assertEqual(reply.body, b"BROTLI-BODY")
            self.assertEqual(reply.headers["etag"], f'"{version}-br"')
            # A client without Brotli still gets gzip of the same version.
            plain = assets.response(self.page, {"accept-encoding": "gzip"})
            self.assertEqual(gzip.decompress(plain.body), PAGE)

    def test_a_build_time_body_for_another_version_is_never_used(self) -> None:
        self.sidecars.mkdir()
        (self.sidecars / "index.html.0000000000000000.br").write_bytes(b"OLD-PAGE")
        with patch.object(assets, "_brotli", None):
            reply = assets.response(self.page, {"accept-encoding": "br, gzip"})
        self.assertEqual(reply.headers["content-encoding"], "gzip")
        self.assertEqual(gzip.decompress(reply.body), PAGE)

    def test_brotli_is_built_off_the_request_path_then_used(self) -> None:
        class _Fake:
            calls = 0

            @classmethod
            def compress(cls, raw: bytes, quality: int = 11) -> bytes:
                cls.calls += 1
                return b"br:" + raw[:8]

        with patch.object(assets, "_brotli", _Fake):
            asset = assets.load(self.page)
            self.assertIsNone(asset.brotli())               # not ready: nobody waits for it
            self.assertEqual(asset.brotli(wait=True), b"br:" + PAGE[:8])
            reply = assets.response(self.page, {"accept-encoding": "br"})
            self.assertEqual(reply.headers["content-encoding"], "br")
            assets.response(self.page, {"accept-encoding": "br"})
            self.assertEqual(_Fake.calls, 1)


class PrecompressTests(_Base):
    def test_the_build_step_writes_bodies_named_by_content_hash(self) -> None:
        small = self.dir / "small.js"
        small.write_bytes(b"self.x=1;")
        with patch.object(assets, "_brotli", None):
            written = assets.precompress([self.page, small, self.dir / "missing.html"])
        version = assets.Asset(self.page, PAGE, (0, 0)).version
        self.assertEqual([p.name for p in written], [f"index.html.{version}.gz"])
        self.assertEqual(gzip.decompress(written[0].read_bytes()), PAGE)

    def test_a_prebuilt_gzip_body_is_used_instead_of_compressing(self) -> None:
        with patch.object(assets, "_brotli", None):
            assets.precompress([self.page])
        with patch.object(assets.gzip, "compress", wraps=gzip.compress) as compress:
            reply = assets.response(self.page, {"accept-encoding": "gzip"})
            self.assertEqual(compress.call_count, 0)
        self.assertEqual(gzip.decompress(reply.body), PAGE)

    def test_warm_builds_every_form_before_a_request_asks(self) -> None:
        assets.warm([self.page, self.dir / "missing.js"])
        with patch.object(assets.gzip, "compress", wraps=gzip.compress) as compress:
            assets.response(self.page, {"accept-encoding": "gzip"})
            self.assertEqual(compress.call_count, 0)


class StaticCachingTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        (self.dir / "app.js").write_bytes(b"const today = 1;\n" * 200)
        (self.dir / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 2048)
        app = Starlette(routes=[Mount("/static", app=assets.static_files(self.dir))])
        self.client = TestClient(app)

    def test_the_rule_follows_the_url_and_the_kind_of_file(self) -> None:
        self.assertEqual(assets.cache_control_for("a/app.js", versioned=True), assets.IMMUTABLE)
        self.assertEqual(assets.cache_control_for("a/icon.png", versioned=True), assets.IMMUTABLE)
        self.assertEqual(assets.cache_control_for("a/icon.png", versioned=False),
                         assets.RARELY_CHANGES)
        self.assertEqual(assets.cache_control_for("a/app.js", versioned=False), assets.REVALIDATE)
        self.assertEqual(assets.cache_control_for("a/index.html", versioned=False),
                         assets.REVALIDATE)

    def test_a_fingerprinted_url_is_cached_for_a_year_and_never_asked_about(self) -> None:
        reply = self.client.get("/static/app.js?v=3f2a9c", headers={"accept-encoding": "gzip"})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["cache-control"], "public, max-age=31536000, immutable")
        self.assertEqual(reply.headers["content-encoding"], "gzip")
        self.assertEqual(reply.content, b"const today = 1;\n" * 200)

    def test_text_without_a_fingerprint_is_revalidated_by_etag(self) -> None:
        first = self.client.get("/static/app.js", headers={"accept-encoding": "gzip"})
        self.assertEqual(first.headers["cache-control"], "no-cache")
        again = self.client.get("/static/app.js", headers={
            "accept-encoding": "gzip", "if-none-match": first.headers["etag"]})
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.content, b"")

    def test_icons_are_cached_for_a_week_and_still_revalidate(self) -> None:
        first = self.client.get("/static/icon.png")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["cache-control"], assets.RARELY_CHANGES)
        self.assertNotIn("content-encoding", first.headers)
        self.assertEqual(self.client.get("/static/icon.png?v=2").headers["cache-control"],
                         assets.IMMUTABLE)
        again = self.client.get("/static/icon.png",
                                headers={"if-none-match": first.headers["etag"]})
        self.assertEqual(again.status_code, 304)

    def test_a_missing_file_is_a_404(self) -> None:
        self.assertEqual(self.client.get("/static/nope.js").status_code, 404)


if __name__ == "__main__":
    unittest.main()
