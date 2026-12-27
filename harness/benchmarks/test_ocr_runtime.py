"""Network-free regression checks for the production OCR clients."""
import io
import json
from pathlib import Path
import sys
import unittest
import tempfile
from urllib.error import HTTPError
from unittest import mock

HERE = Path(__file__).resolve().parent
for directory in (HERE.parent / "skills/pdf/scripts", HERE.parent / "skills/cybercrime-investigation/scripts",
                  HERE.parent / "production_harness"):
    if directory.is_dir():
        sys.path.insert(0, str(directory))

import extract_pdf as pdf
import ocr_runtime as rt
import parse_records as records


def response(obj):
    return io.BytesIO(json.dumps(obj).encode())


class TestTransport(unittest.TestCase):
    def setUp(self):
        rt.reset()
        rt._health.clear()

    def test_endpoint(self):
        for suffix in ("", "/", "/v1", "/v1/", "/v1/chat/completions", "/v1/chat/completions/"):
            self.assertEqual(rt.chat_url("http://localhost:9000" + suffix),
                             "http://localhost:9000/v1/chat/completions")
        for address in ("", "file:///data", "http://u@server/v1", "http://server:0"):
            with self.assertRaises(ValueError):
                rt.chat_url(address)

    def test_chat_responses(self):
        for message, reason in (({}, "stop"), ({"content": "  "}, "stop"), ({"content": "partial"}, "length")):
            with mock.patch.object(rt.urllib.request, "urlopen",
                                   return_value=response({"choices": [{"message": message, "finish_reason": reason}]})):
                with self.assertRaises(rt.InvalidResponse):
                    rt.chat("http://localhost/v1", {"model": "local"}, {}, 10)
        with mock.patch.object(rt.urllib.request, "urlopen",
                               return_value=response({"choices": [{"message": {"content": "ok"}}]})) as call:
            self.assertEqual(rt.chat("http://localhost/v1", {"model": "local"}, {}, 10), "ok")
            self.assertEqual(call.call_args.args[0].full_url, "http://localhost/v1/chat/completions")

    def test_bad_paddle_payloads(self):
        for payload in ({"ok": False}, {"ok": True, "pages": []}, {"ok": True, "pages": [{}]}):
            with mock.patch.object(rt.urllib.request, "urlopen", return_value=response(payload)):
                with self.assertRaises(rt.InvalidResponse):
                    rt.predict("http://localhost", {}, 1)
        self.assertEqual(rt.snapshot()["counts"]["paddle.error"], 3)

    def test_timeout_is_not_cached(self):
        ok = response({"status": "ok"})
        ok.status = 200
        with mock.patch.object(rt.urllib.request, "urlopen", side_effect=[TimeoutError("secret"), ok]) as call:
            self.assertEqual(rt.service_url("http://localhost"), "")
            self.assertEqual(rt.service_url("http://localhost"), "http://localhost")
            self.assertEqual(rt.service_url("http://localhost"), "http://localhost")
            self.assertEqual(call.call_count, 2)
        self.assertNotIn("secret", json.dumps(rt.snapshot()))

    def test_bounded_telemetry(self):
        for n in range(150):
            rt.page(n)
            rt.event("page", "selected")
        log = rt.snapshot()
        self.assertEqual((log["counts"]["page.selected"], log["omitted"]), (150, 22))
        self.assertEqual(log["events"][-1]["page"], 149)


class TestRouting(unittest.TestCase):
    def test_not_all_native_pictures_are_plots(self):
        pg = mock.Mock(rotation=0)
        pg.get_text.return_value = [(20, 30, 24, 34, "2"), (40, 40, 46, 45, "8%")]
        box = [{"class": "picture", "bbox": (10, 20, 80, 120)}]
        check = pdf._picture_may_be_plot
        self.assertTrue(check(pg, box, []))
        self.assertFalse(check(pg, box + [{"class":"table"}], []))
        pg.get_text.return_value[1] = (110, 110, 130, 140, "8%")
        self.assertFalse(check(pg, box, []))
        grid = {"extraction_strategy":"lines", "table_bbox":[20, 35, 51, 100]}
        self.assertFalse(check(pg, box, [grid]))
        captioned = box + [{"class":"caption"}]
        self.assertTrue(check(pg, captioned, [grid]))
        outside = dict(grid, table_bbox=[20, 35, 200, 250])
        self.assertFalse(check(pg, captioned, [grid, outside]))
        pg.rotation = 90
        self.assertFalse(check(pg, captioned, [grid]))

    def test_plot_needs_chart_and_table_and_complete_text(self):
        def infer(*args, **kwargs):
            if chart:
                kwargs["confirmed_charts"].add(3)
            return {3:"## Page 3\nadequate text"}, tables, {}, {}, 0, {}
        with mock.patch.object(pdf, "_extract_scanned_paddleocr_vl_pages", side_effect=infer):
            for chart,tables,chars,expected in (
                (False,[{}],5,False), (True,[],5,False), (True,[{}],500,False), (True,[{}],5,True)):
                self.assertIs(bool(pdf._probe_native_plot("path",3,None,{"readable_chars":chars})),expected)

    def test_structured_repetitions_do_not_hide_real_loops(self):
        check = records._pr_layout_has_vlm_degeneration
        units = "<tr><td>unit</td>" + "<td>ppm</td>"*10 + "</tr>"
        data = "<tr><td>Sample</td>" + "".join("<td>%s</td>"%n for n in range(10)) + "</tr>"
        table = "<table>" + units + data + "</table>"
        self.assertTrue(records._pr_text_has_vlm_degeneration(table))
        self.assertFalse(check(table))
        self.assertTrue(check("<table>" + units*9 + "</table>"))
        self.assertTrue(check(table.replace("Sample", "unbounded "*8)))
        self.assertTrue(check(table + " " + " ".join(map(str,range(50)))))
        self.assertTrue(check(table + " unbounded"*9))
        self.assertTrue(check("unbounded "*8))
        self.assertTrue(check(""))
        self.assertFalse(check("$$ x + y " + r"\qquad"*10 + "= 0 $$"))
        self.assertTrue(check("$$ " + r"\qquad"*10 + " $$"))
        self.assertTrue(check(r"\qquad"*10))
        self.assertTrue(check("$$ x " + r"\alpha"*10 + " $$"))

    def test_script_evidence_must_be_independent_and_structured(self):
        check = records._pr_script_corroborated
        txt = "<table><tr><td>日月火水木金土</td></tr></table>"
        self.assertTrue(check(txt, "日月火水木", {"Latn":.85}))
        self.assertFalse(check(txt, "日月火", {"Latn":.85}))
        self.assertFalse(check(txt, "Independently unrelated", {}))
        self.assertFalse(check("日月火水木金土", "日月火水木金土", {}))

    def test_chartless_retry_only_after_rejected_math_table(self):
        info = {"reason": "embedded_math_formulas", "readable_chars": 60}
        bad = "equation $x$ <table>" + "repeated " * 10 + "</table>"
        check = pdf._retry_chartless_math
        def candidate(s):
            return {2: "## Page 2\n" + s}, [], {2:"header"}, {2:.92}, 0, {}
        with mock.patch.object(pdf, "_extract_scanned_paddleocr_vl_pages") as call:
            self.assertIsNone(check("path", 2, None, bad, info, None))
            self.assertIsNone(check("path", 2, None, bad, info, "severe_drop"))
            self.assertIsNone(check("path", 2, None, bad, {}, "degeneration"))
            self.assertIsNone(check("path", 2, None, "$x$ repeated", info, "degeneration"))
            call.assert_not_called()
            for s in ["", "plain text", bad]:
                call.return_value = candidate(s)
                self.assertIsNone(check("path", 2, None, bad, info, "degeneration"))
            call.return_value = candidate("The solution is $x = 1$.")
            self.assertIsNone(check("path", 2, None, bad, dict(info,readable_chars=800), "degeneration"))
            self.assertEqual(check("path", 2, None, bad, info, "degeneration"), call.return_value[:4])
            call.assert_called_with("path", [2], None, "never", preprocess_scanned=False, use_chart_recognition=False)
            call.side_effect = TimeoutError("sensitive")
            self.assertIsNone(check("path", 2, None, bad, info, "degeneration"))
            self.assertNotIn("sensitive", json.dumps(rt.snapshot()))

    def test_pdfminer_page_error_preserves_neighbors(self):
        import pymupdf
        from pdfplumber.utils.exceptions import PdfminerException
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "input.pdf"
            with pymupdf.open() as doc:
                for word in ("before", "middle", "after"):
                    p = doc.new_page()
                    for y in (70, 110, 150):
                        p.draw_line((50, y), (350, y))
                    for x in (50, 200, 350):
                        p.draw_line((x, 70), (x, 150))
                    for x, y, value in ((70, 95, word), (225, 95, "Units"),
                                        (70, 135, "items"), (225, 135, "3")):
                        p.insert_text((x, y), value)
                doc.save(path)
            rt.reset()
            with mock.patch.object(pdf, "_needs_dedupe",
                                   side_effect=[False, PdfminerException("sensitive detail"), False]):
                md, hdr, tables = pdf._extract_digital_pages(path, [1, 2, 3], None)
            for i, word in enumerate(("before", "middle", "after"), 1):
                self.assertIn(word, md[i])
            self.assertIn("middle", hdr[2])
            self.assertEqual([t["page"] for t in tables], [1, 3])
            self.assertEqual(rt.snapshot()["counts"]["pdfplumber_layout.error"], 1)
            self.assertNotIn("sensitive detail", json.dumps(rt.snapshot()))
            self.assertEqual(rt.snapshot()["counts"]["page.selected"], 1)
            rt.reset()
            recovered = set()
            with mock.patch.object(pdf, "_needs_dedupe",
                                   side_effect=[False, PdfminerException("sensitive detail"), False]):
                result = pdf._extract_digital_pages(path, [1, 2, 3], None, recovered_pages=recovered)
            self.assertEqual((md, hdr, tables), result)
            self.assertEqual(recovered, {2})
            self.assertNotIn("page.selected", rt.snapshot()["counts"])

    def test_isolate_failed_read_only_batch(self):
        import pymupdf
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "input.pdf"
            with pymupdf.open() as doc:
                for text in ["first", "second", "third", "fourth"]:
                    doc.new_page().insert_text((70, 90), text)
                doc.save(path)
            calls = []

            def infer(**kwargs):
                with pymupdf.open(kwargs["file_path"]) as sub:
                    calls.append(len(sub))
                    if len(sub) > 1:
                        raise HTTPError("http://localhost", 500, "hidden", {}, io.BytesIO())
                    return [sub[0].get_text().strip()]

            rt.reset()
            with mock.patch.object(pdf, "_paddleocr_vl_predict", side_effect=infer):
                md = pdf._extract_scanned_paddleocr_vl_pages(path, [1, 3, 4], None, "never", False)[0]
            self.assertEqual(calls, [1, 2, 1, 1])
            self.assertEqual([md[k].splitlines()[-1] for k in (1, 3, 4)], ["first", "third", "fourth"])
            self.assertEqual(rt.snapshot()["counts"]["paddle.batch_isolated"], 1)
            self.assertEqual(rt.snapshot()["counts"]["page.candidate"], 3)
            self.assertNotIn("page.selected", rt.snapshot()["counts"])
            self.assertNotIn("hidden", json.dumps(rt.snapshot()))
            for code, pages, n in [(400, [1, 2], 1), (500, [1], 1), (500, [1, 2], 2)]:
                with mock.patch.object(pdf, "_paddleocr_vl_predict",
                                       side_effect=HTTPError("http://localhost", code, "", {}, io.BytesIO())) as call:
                    with self.assertRaises(HTTPError) as raised:
                        pdf._extract_scanned_paddleocr_vl_pages(path, pages, None, "never", False)
                    raised.exception.close()
                    self.assertEqual(call.call_count, n)

    def test_layout_rejection_reasons(self):
        check = pdf._layout_rejection
        self.assertEqual(check("", 0, False, False), "empty")
        self.assertEqual(check("short", 500, False, False), "severe_drop")
        self.assertIsNone(check("short", 500, True, False))
        self.assertEqual(check("repeated " * 10, 0, False, True), "degeneration")
        self.assertEqual(check("ordinary", 0, False, True), "missing_structure")
        self.assertIsNone(check("ordinary", 0, False, False))

    def test_redlines_only_on_exact_unambiguous_prose(self):
        apply = pdf._restore_native_decorations
        self.assertEqual(apply("Remove old and add new", [(1, "old"), (2, "new")]),
                         "Remove <s>old</s> and add <u>new</u>")
        for body, marks in [("plain prose", [(2, "plain")]), ("bold", [(1, "old")]),
                            ("old old", [(1, "old")]), ("| old |", [(1, "old")]),
                            ("<table><tr><td>old</td></tr></table>", [(1, "old")]),
                            ("$old$", [(1, "old")]), ("<s>old</s>", [(1, "old")])]:
            self.assertEqual(apply(body, marks), body)

    def test_grouped_subrows(self):
        grouped = [["Name", "Count"], ["A\nB", "1\n2"], ["C\nD", "3\n4"]]
        self.assertTrue(pdf._has_grouped_subrows(grouped))
        self.assertFalse(pdf._has_grouped_subrows(grouped[:2]))
        self.assertFalse(pdf._has_grouped_subrows([["A\nB", None], ["C\nD", "3"]]))

    def test_header_grid_geometry(self):
        table = mock.Mock()
        table.cells = [(0,0,1,2), (1,0,3,1), (1,1,2,2), (2,1,3,2),
                       (0,2,1,3), (1,2,2,3), (2,2,3,3)]
        rows = [["A&B", "Years", ""], ["", "Y1", "Y2"], ["x", "3", "4"]]
        body = pdf._multirow_header_html(table, rows)
        self.assertIn('<th rowspan="2">A&amp;B</th>', body)
        self.assertIn('<th colspan="2">Years</th>', body)
        unsplit = mock.Mock()
        unsplit.cells = [(0,0,1,2), (1,0,2,1), (1,1,2,2), (0,2,1,3), (1,2,2,3)]
        self.assertIsNone(pdf._multirow_header_html(
            unsplit, [["ID", "Annual"], ["", "rates"], ["x", "3 4"]]))
        rows[0][2] = "would be lost"
        self.assertIsNone(pdf._multirow_header_html(table, rows))
        rows[0][2] = ""
        table.cells.pop()
        self.assertIsNone(pdf._multirow_header_html(table, rows))
        table.cells[-1] = (1,2,3,3)
        rows[2][2] = ""
        self.assertIsNone(pdf._multirow_header_html(table, rows))

    def test_composite_japanese_script(self):
        check = records._pr_has_unexpected_script_hallucination
        self.assertFalse(check("漢字文章", {"Jpan": .93, "Hani": .39}, ""))
        self.assertTrue(check("漢字文章", {"Jpan": .02, "Hani": .03, "Latn": .93}, "Latin"))
        self.assertTrue(check("ภาษาไทย", {"Jpan": .93, "Thai": .02}, ""))

    def test_table_markup_does_not_change_script_gate(self):
        from PIL import Image
        body = '<table><tr><td style="text-align:center;word-wrap:break-word;">தமிழ்</td></tr></table>'
        with mock.patch.multiple(records,
                _detect_neural_rotation_cw=mock.Mock(return_value=0),
                _detect_page_scripts_pil=mock.Mock(return_value={"Latn": .63, "Taml": .79}),
                _pr_paddleocr_vl_service_url=mock.Mock(return_value="http://localhost"),
                _pr_paddleocr_vl_predict_pil=mock.Mock(return_value=body),
                _vlm_fallback_ocr_pil=mock.Mock(side_effect=AssertionError)):
            text, _, lang, engine = records._ocr_pil_image_auto(Image.new("RGB", (500, 500)))
            self.assertEqual((text, lang, engine), (body, "ta", "paddleocr_vl18"))
            self.assertNotIn("paddle.rescue", rt.snapshot()["counts"])

    def test_typography(self):
        self.assertEqual(pdf._literal_inline_typography(r"$21^{st}$ 5 $\pm$ 2 $1\frac{1}{2}$"),
                         "21st 5±2 1½")
        for md in (r"$$21^{st}$$", r"$x+2\frac{1}{2}$", r"\$21^{st}$", chr(96)+"$21^{st}$"+chr(96)):
            self.assertEqual(pdf._literal_inline_typography(md), md)

    def test_rotated_writing(self):
        page = mock.Mock(rotation=0)
        page.rect.width, page.rect.height = 612, 792
        for direction, mode, expected in [((0, -1), 0, "rotated_native_90"),
                                           ((-1, 0), 0, "rotated_native_180"),
                                           ((0, 1), 0, "rotated_native_270"),
                                           ((0, 1), 1, None), ((1, 0), 0, None)]:
            page.get_text.return_value = {"blocks": [{"type": 0, "lines": [{"dir": direction, "wmode": mode}]}]}
            self.assertEqual(pdf._detect_hard_digital_layout(page, 160, 0, 500), expected)

    def test_sorted_empty_needs_orientation_evidence(self):
        page = mock.Mock(rotation=0)
        lines = [{"dir": (1, 0)}, {"dir": (0, 1)}]
        page.get_text.return_value = {"blocks": [{"type": 0, "lines": lines}]}
        self.assertFalse(pdf._majority_turned_text(page))
        lines.append({"dir": (0, 1), "wmode": 1})
        self.assertFalse(pdf._majority_turned_text(page))
        lines.append({"dir": (0, 1)})
        self.assertTrue(pdf._majority_turned_text(page))
        page.rotation = 90
        self.assertFalse(pdf._majority_turned_text(page))

    def test_tiny_type_grid_settings(self):
        page = mock.Mock(chars=[{"upright": True, "height": n} for n in (2.4, 2.4, 11)])
        self.assertEqual(pdf._small_type_y_settings(page),
                         {"snap_y_tolerance": 1.2, "text_y_tolerance": 1.2})
        page.chars = [{"height": 2, "upright": False}, {"height": 10, "upright": True}]
        self.assertEqual(pdf._small_type_y_settings(page), {})

    def test_structured_secondary_script(self):
        from PIL import Image
        body = "Example\n$$x^2+y^2=z^2$$"
        with mock.patch.multiple(records,
                _detect_neural_rotation_cw=mock.Mock(return_value=0),
                _detect_page_scripts_pil=mock.Mock(return_value={"Latn": .93, "Taml": .62}),
                _pr_paddleocr_vl_service_url=mock.Mock(return_value="http://localhost"),
                _pr_paddleocr_vl_predict_pil=mock.Mock(return_value=body),
                _vlm_fallback_ocr_pil=mock.Mock(side_effect=AssertionError)):
            text, _, lang, engine = records._ocr_pil_image_auto(Image.new("RGB", (500, 500)))
            self.assertEqual((text, lang, engine), (body, "en", "paddleocr_vl18"))
            self.assertEqual(rt.snapshot()["counts"]["script.structured_primary"], 1)

    def test_legacy_tamil_font_never_flags_modern_unicode_tamil(self):
        modern_fonts = [
            (1, "ttf", "TrueType", "Noto Sans Tamil Regular", "F1", "Identity-H"),
            (2, "ttf", "TrueType", "ABCDEF+TamilSangamMN", "F2", "Identity-H"),
            (3, "ttf", "TrueType", "Latha", "F3", "Identity-H"),
            (4, "ttf", "TrueType", "NirmalaUI-Bold", "F4", "Identity-H"),
            (5, "ttf", "TrueType", "Tahoma", "F5", "WinAnsiEncoding"),
            (6, "ttf", "TrueType", "StampGothic", "F6", "WinAnsiEncoding"),
        ]
        self.assertEqual(pdf._has_legacy_tamil_font(modern_fonts), [])

        legacy_fonts = [
            (10, "ttf", "TrueType", "ABCDEF+Bamini", "F10", "WinAnsiEncoding"),
            (11, "ttf", "TrueType", "TAB-Anna", "F11", "WinAnsiEncoding"),
            (12, "ttf", "TrueType", "TAM-Elango", "F12", "WinAnsiEncoding"),
            (13, "ttf", "TrueType", "SHREE-TAM-0001", "F13", "WinAnsiEncoding"),
            (14, "ttf", "TrueType", "Vanavil-Avvaiyar", "F14", "WinAnsiEncoding"),
            (15, "ttf", "TrueType", "TSC_Times", "F15", "WinAnsiEncoding"),
        ]
        self.assertEqual(len(pdf._has_legacy_tamil_font(legacy_fonts)), 6)

        # Page-level span check: Unicode Tamil spans or unused declared font -> NOT legacy
        pg = mock.Mock()
        pg.get_text.return_value = {
            "blocks": [{
                "type": 0,
                "lines": [
                    {"spans": [{"font": "TAM-UnicodeTest", "text": "தமிழ்நாடு காவல்துறை"}]},
                    {"spans": [{"font": "Bamini", "text": "fhiy tzf;fk;"}]},
                ],
            }]
        }
        mixed_fonts = [
            (20, "ttf", "TrueType", "TAM-UnicodeTest", "F20", "Identity-H"),
            (21, "ttf", "TrueType", "ABCDEF+Bamini", "F21", "WinAnsiEncoding"),
            (22, "ttf", "TrueType", "Vanavil-Unused", "F22", "WinAnsiEncoding"),
        ]
        self.assertEqual(pdf._has_legacy_tamil_font(mixed_fonts, page=pg), ["ABCDEF+Bamini"])

    def test_paddleocr_vl_default_endpoint_and_disable_flag(self):
        import os
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(rt, "service_url", side_effect=lambda u: u) as probe:
                self.assertEqual(pdf._paddleocr_vl_service_url(), "http://127.0.0.1:8119")
                self.assertEqual(records._pr_paddleocr_vl_service_url(), "http://127.0.0.1:8119")
                self.assertEqual(probe.call_count, 2)
        with mock.patch.dict(os.environ, {"CYBERARC_DISABLE_PADDLEOCRVL": "1"}, clear=True):
            self.assertEqual(pdf._paddleocr_vl_service_url(), "")
            self.assertEqual(records._pr_paddleocr_vl_service_url(), "")


if __name__ == "__main__":
    unittest.main()
