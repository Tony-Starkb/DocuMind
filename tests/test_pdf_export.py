import unittest

from helpers.pdf_export import build_analysis_pdf


class PDFExportTests(unittest.TestCase):
    def test_build_analysis_pdf_creates_pdf_bytes(self):
        pdf_bytes = build_analysis_pdf("Sample analysis content for export.")

        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertGreater(len(pdf_bytes), 100)


if __name__ == "__main__":
    unittest.main()
