import json
import contextlib
import io
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from app import Handler, WorkbenchHTTPServer, WorkbenchBusyError, load_static_assets, main
from epub_inventory import EpubError


class WorkbenchHTTPTests(unittest.TestCase):
    def test_missing_destination_requires_explicit_configuration(self):
        with patch.dict("os.environ", {}, clear=True), \
                patch("sys.argv", ["app.py", "--abs-url", "https://example.test"]), \
                contextlib.redirect_stderr(io.StringIO()) as output, self.assertRaises(SystemExit) as exit:
            main()
        self.assertEqual(exit.exception.code, 2)
        self.assertIn("Configure --ssh-host and --remote-dir", output.getvalue())

    def test_listener_cannot_be_shared(self):
        with WorkbenchHTTPServer(("127.0.0.1", 0), Handler) as server:
            with self.assertRaises(OSError):
                WorkbenchHTTPServer(("127.0.0.1", server.server_port), Handler)

    def test_epub_errors_reach_actual_http_client(self):
        with WorkbenchHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.host = "127.0.0.1:" + str(server.server_port)
            server.workbench = SimpleNamespace()
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                for error, status, message in (
                        (EpubError("Invalid EPUB mimetype"), 422, "Invalid EPUB mimetype"),
                        (WorkbenchBusyError("Workbench is busy"), 409, "Workbench is busy"),
                        (ValueError("private path"), 400, "Invalid EPUB operation parameters"),
                        (OSError("private path"), 500, "Local file or storage operation failed")):
                    with patch.object(server.workbench, "epub_inventory", create=True, side_effect=error), \
                            patch.object(server.workbench, "epub_alignment", create=True), \
                            patch.object(server.workbench, "epub_assets", create=True), \
                            patch.object(server.workbench, "epub_timing", create=True), \
                            patch.object(server.workbench, "epub_enrichment", create=True):
                        request = Request("http://" + server.host + "/api/epub-inventory",
                                          data=b'{"item_id":"book","file_id":"42"}',
                                          headers={"Origin": "http://" + server.host,
                                                   "Content-Type": "application/json"})
                        with self.assertRaises(HTTPError) as failure:
                            urlopen(request, timeout=5)
                        with failure.exception as response:
                            self.assertEqual(response.code, status)
                            self.assertEqual(json.load(response), {"error": message})
            finally:
                server.shutdown()
                thread.join()

    def test_actual_companion_route_and_static_snapshot(self):
        book = "book-123"
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.host = "127.0.0.1:" + str(server.server_port)
            server.static_assets = load_static_assets()
            server.workbench = SimpleNamespace(companions=lambda item: {
                "item_id": item, "files": [{"file_id": "42", "format": "epub"}]})
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                with urlopen("http://" + server.host + "/api/companions/" + book, timeout=5) as response:
                    self.assertEqual(json.load(response), {"item_id": book,
                                                           "files": [{"file_id": "42", "format": "epub"}]})
                with urlopen("http://" + server.host + "/app.js", timeout=5) as response:
                    self.assertEqual(response.read(), server.static_assets["/app.js"][1])
                self.assertNotIn(b"VEGA", server.static_assets["/"][1])
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
