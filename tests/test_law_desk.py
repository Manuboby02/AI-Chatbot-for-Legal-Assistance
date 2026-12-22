import json
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch

import requests
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from streamlit.testing.v1 import AppTest

from answers import NO_EVIDENCE, answer, contextual_question
from retrieval import SearchIndex, load_library, read_upload


def pdf_bytes(lines):
    writer = PdfWriter()
    for line in lines:
        page = writer.add_blank_page(width=300, height=300)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 200 Td ({line}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


class LibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = SearchIndex(load_library())

    def test_exact_references_have_distinct_evidence(self):
        for ref, number, fragment in [("Article 21", "21", "personal liberty"),
                                      ("Article 21A", "21A", "six to fourteen"),
                                      ("§303", "303", "movable property"),
                                      ("BNS 358", "358", "repealed")]:
            with self.subTest(ref=ref):
                first = self.index.search(ref)[0]
                self.assertEqual(first.number, number)
                self.assertIn(fragment, first.text)
        self.assertTrue(self.index.search("Article 21")[0].url.endswith("#page=42"))

    def test_bns_section_coverage(self):
        self.assertEqual({int(p.number) for p in self.index.passages if p.collection == "BNS"},
                         set(range(1, 359)))

    def test_multiple_articles(self):
        results = self.index.search("Compare Articles 14 and 21")
        self.assertEqual([p.number for p in results[:2]], ["14", "21"])

    def test_topic_lookup(self):
        for query, number in [("free schooling under the Constitution", "21A"),
                              ("What is the punishment for theft under BNS?", "303"),
                              ("freedom of speech", "19")]:
            with self.subTest(query=query):
                self.assertEqual(self.index.search(query)[0].number, number)
        penalty = self.index.search("What is the punishment for theft under BNS?")
        self.assertTrue(any("community service" in p.text for p in penalty))

    def test_abstains_before_calling_provider(self):
        for query in ["Article 999", "BNS section 420", "IPC section 303", "what is the weather?",
                      "compare Article 14 and Article 999", "Sections 3 to 6", "What is the date today?"]:
            with self.subTest(query=query), patch("answers.requests.post") as post:
                self.assertEqual(answer(self.index, query, key="test").message, NO_EVIDENCE)
                post.assert_not_called()

    def test_scope_and_commencement(self):
        self.assertEqual(self.index.search("Article 14", "BNS"), [])
        results = self.index.search("BNS section 106(2)", "BNS")
        notice = next(p for p in results if p.collection == "Notification")
        self.assertIn("except section 106(2)", notice.text)
        self.assertEqual(self.index.search("When did BNS come into force?")[0].collection, "Notification")

    def test_local_mode_and_followup(self):
        with patch("answers.requests.post") as post:
            first = answer(self.index, "Article 21")
            follow = contextual_question("Explain it in simpler words", "Article 21", first.sources)
            self.assertEqual(answer(self.index, follow).sources[0].number, "21")
            self.assertEqual(contextual_question("What is the weather?", "Article 21", first.sources),
                             "What is the weather?")
            post.assert_not_called()

    def model_response(self, rows):
        response = Mock()
        response.json.return_value = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": json.dumps({"claims": rows})}]}}]}
        return response

    def test_generation_and_checked_quote(self):
        quote = "except according to procedure established by law"
        rows = [{"statement": "Article 21 protects personal liberty.", "source": 1, "quotation": quote}]
        with patch("answers.requests.post", return_value=self.model_response(rows)) as post:
            result = answer(self.index, "Article 21", key="test")
            self.assertEqual(result.claims[0].quotation, quote)
            self.assertIn(quote, result.sources[0].text)
            self.assertNotIn("test", post.call_args.args[0].split("/models/")[0])
            self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "test")

    def test_provider_failure_and_unsupported_citations(self):
        for response in [self.model_response([{"source": 99, "statement": "Example", "quotation": "bad"}]),
                         self.model_response([{"source": 1, "statement": "Example", "quotation": "Invented quote."}]),
                         self.model_response([])]:
            with patch("answers.requests.post", return_value=response):
                result = answer(self.index, "Article 21", key="test")
                self.assertFalse(result.claims)
                self.assertTrue(result.sources)
        with patch("answers.requests.post", side_effect=requests.Timeout()):
            self.assertIn("unavailable", answer(self.index, "Article 21", key="test").message)


class UploadTests(unittest.TestCase):
    def test_upload_search_and_page_numbers(self):
        passages = read_upload(pdf_bytes(["A tenancy agreement", "The deposit is refundable"]), "lease.pdf")
        index = SearchIndex(passages)
        result = index.search("deposit", "Upload")[0]
        self.assertEqual(result.label, "lease.pdf · PDF page 2")
        self.assertIn("refundable", result.text)
        self.assertFalse(result.url)

    def test_invalid_empty_and_encrypted_pdfs(self):
        for data in [b"not a pdf", pdf_bytes([""])]:
            with self.assertRaises(ValueError):
                read_upload(data, "sample.pdf")
        writer = PdfWriter()
        writer.add_blank_page(width=300, height=300)
        writer.encrypt("secret")
        stream = BytesIO()
        writer.write(stream)
        with self.assertRaisesRegex(ValueError, "unlocked"):
            read_upload(stream.getvalue(), "locked.pdf")


class ChatTests(unittest.TestCase):
    def test_ollama_without_key_through_chat(self):
        calls = []
        quote = "except according to procedure established by law"

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, body, self.headers.get("Authorization")))
                if self.path == "/api/show":
                    result = {"details": {"family": "qwen2"}}
                else:
                    claim = {"statement": "Article 21 protects personal liberty.", "source": 1, "quotation": quote}
                    result = {"done": True, "done_reason": "stop",
                              "message": {"content": json.dumps({"claims": [claim]})}}
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch("answers.OLLAMA_API", f"http://127.0.0.1:{server.server_port}/api"), patch.dict(
                    "os.environ", {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": "", "LEGAL_EMBEDDING_MODEL": "",
                                   "OLLAMA_MODEL": "test-local"}
                ):
                    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
                    app.chat_input[0].set_value("What does Article 21 protect?").run()
                    self.assertFalse(app.exception)
                    self.assertIn(quote, [widget.value for widget in app.text])
                    self.assertEqual(app.expander[0].label, "Supporting quotation [1]")
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual([c[0] for c in calls], ["/api/show", "/api/chat"])
        _, body, authorization = calls[-1]
        self.assertIsNone(authorization)
        self.assertEqual(body["model"], "test-local")
        self.assertIn(quote, json.loads(body["messages"][1]["content"])["passages"][0]["text"])

    def test_chat_entry_clear_and_source_switch(self):
        path = Path(__file__).resolve().parents[1] / "app.py"
        with patch.dict("os.environ", {"GOOGLE_API_KEY": "", "GEMINI_API_KEY": "", "LEGAL_EMBEDDING_MODEL": ""}):
            app = AppTest.from_file(str(path), default_timeout=30).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.radio[0].options, ["Ollama (local)", "Source excerpts"])
            app.radio[0].set_value("Source excerpts").run()
            app.chat_input[0].set_value("Article 21").run()
            self.assertIn("Article 21", app.expander[0].label)
            app.selectbox[0].select("Bharatiya Nyaya Sanhita").run()
            self.assertFalse(app.chat_message)
            app.chat_input[0].set_value("Section 303").run()
            self.assertIn("303", app.expander[0].label)
            next(b for b in app.button if b.label == "Clear conversation").click().run()
            self.assertFalse(app.chat_message)
            app.selectbox[0].select("Uploaded PDF").run()
            self.assertTrue(app.chat_input[0].disabled)
            self.assertFalse(app.exception)


if __name__ == "__main__":
    unittest.main()
