import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]


class ProposalGuidanceTests(unittest.TestCase):
    def test_authoring_template_starts_with_requested_sections_and_uses_bullets(self):
        app = (ROOT / "workbench/static/app.js").read_text()
        match = re.search(r"const proposalPlaceholder='([^']*)';", app)
        self.assertIsNotNone(match)
        template = match.group(1).replace("\\n", "\n")
        headings = ["# Executive summary", "# Key decision summary", "# Supporting detail"]
        positions = [template.index(heading) for heading in headings]
        self.assertEqual(positions, sorted(positions))
        self.assertGreaterEqual(template.count("\n- "), 8)
        self.assertIn("placeholder=proposal?proposalPlaceholder", app)
        self.assertIn("form.elements.content.value=doc?.content||''", app)

    def test_proposal_guidance_and_reader_styles_are_present(self):
        docs = (ROOT / "docs/documents.md").read_text()
        html = (ROOT / "workbench/static/index.html").read_text()
        css = (ROOT / "workbench/static/style.css").read_text()
        for heading in ("Executive summary", "Key decision summary", "Supporting detail"):
            self.assertIn(heading, docs)
        self.assertIn("Executive summary", html)
        self.assertIn("Key decision summary", html)
        self.assertIn("then supporting detail", html)
        self.assertIn("concise, plain-language bullets", docs)
        self.assertIn(".markdown li{padding:5px 0;line-height:1.65}", css)
        self.assertIn(".authoring-hint", css)


if __name__ == "__main__":
    unittest.main()
