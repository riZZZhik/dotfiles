"""JSONC source projections retain syntax and keep entry comments attached."""

import unittest

import json5

from src.apps.jsonc import Document


class JSONCProjectionTests(unittest.TestCase):
    def test_crlf_bom_and_inline_comments_after_the_final_retained_entry(self):
        source = '\ufeff{\r\n  "keep": 1, // kept note\r\n  "remove": 2\r\n}\r\n'
        result = Document(source).render({"keep": 1})
        self.assertEqual(json5.loads(result), {"keep": 1})
        self.assertIn("// kept note\r\n}", result)
        self.assertTrue(result.startswith("\ufeff{"))
        self.assertNotIn("\n", result.replace("\r\n", ""))

    def test_identity_and_comment_ownership_for_nested_and_escaped_values(self):
        source = """// Document header
{
  // Kept leading note
  "keep": {"url": "https://example.invalid/a,//b", /* nested */ "array": [1, 2,]}, // Kept tail

  /* Removed leading note */
  'remove': "value", /* Removed tail */
  unicodeKey: "a \\"quoted\\" value"
}
// Document footer
"""
        document = Document(source)
        self.assertEqual(document.render(document.value), source)
        chosen = {"keep": document.value["keep"], "unicodeKey": document.value["unicodeKey"]}
        result = document.render(chosen)
        self.assertEqual(json5.loads(result), chosen)
        for kept in (
            "// Kept leading note",
            "/* nested */",
            "// Kept tail",
            "https://example.invalid/a,//b",
        ):
            self.assertIn(kept, result)
        for removed in ("Removed leading note", "Removed tail"):
            self.assertNotIn(removed, result)

    def test_first_middle_last_and_all_entries_with_comma_conventions(self):
        for source in ('{"a":1,"b":2,"c":3}', '{"a":1,"b":2,"c":3,}', "[1,2,3]", "[1,2,3,]"):
            doc = Document(source)
            subsets = (
                [{"a": 1}, {"b": 2}, {"c": 3}, {}, {"a": 1, "c": 3}]
                if isinstance(doc.value, dict)
                else [[1], [2], [3], [], [1, 3]]
            )
            for selected in subsets:
                with self.subTest(source=source, selected=selected):
                    projected = doc.render(selected)
                    self.assertEqual(json5.loads(projected), selected)
                    if selected:
                        self.assertEqual(projected[-2] == ",", source[-2] == ",")

    def test_nested_regions_survive_only_where_entries_remain(self):
        source = """{
  // #region Outer
  // #region Inner
  "private": 1,
  "public": 2,
  // #endregion Inner
  // #region Empty
  "onlyPrivate": 3,
  // #endregion Empty
  // #endregion Outer
}
"""
        result = Document(source).render({"public": 2})
        self.assertEqual(json5.loads(result), {"public": 2})
        self.assertEqual(result.count("// #region"), 2)
        self.assertEqual(result.count("// #endregion"), 2)
        self.assertNotIn("Empty", result)

    def test_insert_change_reorder_and_preserve_preset_comments(self):
        doc = Document('{"a": 1, "b": {"a": 1 /* nested */}}')
        values = {"a": True, "b": {"a": 2, "c": 3}, "new": ["v"]}
        output = doc.render(values)
        self.assertIs(json5.loads(output)["a"], True)
        self.assertIn("/* nested */", output)
        self.assertEqual(Document(output).render(values), output)
        result = Document("[1, /* one */ 2]").render([2, 1, 3])
        self.assertEqual(json5.loads(result), [2, 1, 3])
        self.assertIn("/* one */", result)
