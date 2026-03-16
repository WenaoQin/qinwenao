"""
Tests for scripts/xhtml_to_mdx_source.py
"""

import re
import sys
import os

import pytest

# Allow importing the script from the scripts/ directory
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from xhtml_to_mdx_source import (  # noqa: E402
    convert_file,
    format_mdx_entry,
    merge_entries,
    _tag_sense_number,
    _is_redirect,
    _extract_link_target,
    _finalise_content,
)

FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "fixtures", "sample.xhtml")


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _strip_tags(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


# ---------------------------------------------------------------------------
# 3-line output format
# ---------------------------------------------------------------------------

class TestThreeLineFormat:
    def test_every_entry_is_three_lines(self):
        entries = convert_file(FIXTURE_PATH)
        assert len(entries) > 0, "Should parse at least one entry"
        for headword, content in entries:
            text = format_mdx_entry(headword, content)
            lines = text.split("\n")
            # 3 lines: headword, content, </>
            assert len(lines) == 3, (
                f"Entry '{headword}' should have 3 lines, got {len(lines)}: {text!r}"
            )
            assert lines[0] == headword
            assert lines[2] == "</>"

    def test_content_line_has_no_newlines(self):
        entries = convert_file(FIXTURE_PATH)
        for headword, content in entries:
            text = format_mdx_entry(headword, content)
            lines = text.split("\n")
            content_line = lines[1]
            assert "\n" not in content_line
            assert "\r" not in content_line


# ---------------------------------------------------------------------------
# @@@LINK redirect entries
# ---------------------------------------------------------------------------

class TestRedirectEntries:
    def test_redirect_content_starts_with_link(self):
        entries = convert_file(FIXTURE_PATH)
        redirect_entries = {
            hw: c for hw, c in entries
            if c.startswith("@@@LINK=")
        }
        assert len(redirect_entries) >= 2, (
            "Should have at least 2 redirect entries (qapik, qanat)"
        )

    def test_redirect_target_has_no_html_tags(self):
        entries = convert_file(FIXTURE_PATH)
        for headword, content in entries:
            if content.startswith("@@@LINK="):
                target = content[len("@@@LINK="):]
                assert "<" not in target, (
                    f"@@@LINK target for '{headword}' must not contain HTML: {target!r}"
                )
                assert ">" not in target, (
                    f"@@@LINK target for '{headword}' must not contain HTML: {target!r}"
                )

    def test_qapik_links_to_gepik(self):
        entries = dict(convert_file(FIXTURE_PATH))
        assert "qapik" in entries
        assert entries["qapik"] == "@@@LINK=gepik"

    def test_qanat_links_to_kanat(self):
        entries = dict(convert_file(FIXTURE_PATH))
        assert "qanat" in entries
        assert entries["qanat"] == "@@@LINK=KANAT"


# ---------------------------------------------------------------------------
# Sense-number tagging
# ---------------------------------------------------------------------------

class TestSenseNumberTagging:
    def test_sn1_only(self):
        result = _tag_sense_number("11")
        assert 'class="sn1"' in result
        assert "11" in result

    def test_sn1_sn2_combined(self):
        result = _tag_sense_number("11 a")
        assert 'class="sn1"' in result
        assert 'class="sn2"' in result
        assert "11" in result
        assert "a" in result

    def test_sn2_only(self):
        result = _tag_sense_number("b")
        assert 'class="sn2"' in result
        assert "b" in result

    def test_sn2_sn3_combined(self):
        """'d (1)' should produce sn2=d and sn3=(1)"""
        result = _tag_sense_number("d (1)")
        assert result is not None
        assert 'class="sn2"' in result, f"Expected sn2 in: {result}"
        assert 'class="sn3"' in result, f"Expected sn3 in: {result}"
        assert "d" in result
        assert "(1)" in result

    def test_sn3_standalone(self):
        """'(2)' should produce sn3=(2)"""
        result = _tag_sense_number("(2)")
        assert result is not None
        assert 'class="sn3"' in result, f"Expected sn3 in: {result}"
        assert "(2)" in result

    def test_non_sn_returns_none(self):
        """Text that is not a sense number should return None"""
        assert _tag_sense_number("quality assurance") is None
        assert _tag_sense_number("") is None

    def test_entry_content_contains_sn2_sn3(self):
        """The sample fixture 'sample' entry should have sn2 and sn3 in content."""
        entries = dict(convert_file(FIXTURE_PATH))
        assert "sample" in entries
        content = entries["sample"]
        assert 'class="sn2"' in content, f"Expected sn2 in content: {content}"
        assert 'class="sn3"' in content, f"Expected sn3 in content: {content}"


# ---------------------------------------------------------------------------
# Homograph merging
# ---------------------------------------------------------------------------

class TestHomographMerging:
    def test_q_is_merged(self):
        """The two homographs of 'q' should be merged into one entry."""
        entries = dict(convert_file(FIXTURE_PATH))
        assert "q" in entries, "Merged entry for 'q' should exist"

    def test_merged_entry_contains_both_hom_spans(self):
        entries = dict(convert_file(FIXTURE_PATH))
        content = entries.get("q", "")
        hom_count = content.count('class="hom"')
        assert hom_count == 2, (
            f"Merged 'q' entry should contain 2 hom spans, found {hom_count}"
        )


# ---------------------------------------------------------------------------
# Data cleaning
# ---------------------------------------------------------------------------

class TestDataCleaning:
    def test_no_filepos_spans(self):
        entries = convert_file(FIXTURE_PATH)
        for hw, content in entries:
            # <span id="fileposXXX"> anchors should be removed, but
            # <a href="...#fileposXXX"> cross-references are preserved as-is.
            assert 'id="filepos' not in content, (
                f"Entry '{hw}' still contains filepos anchor span: {content[:200]}"
            )

    def test_no_presentation_attributes(self):
        entries = convert_file(FIXTURE_PATH)
        for hw, content in entries:
            for attr in ("align=", "height=", "face=", "size=", "style="):
                assert attr not in content, (
                    f"Entry '{hw}' still has presentation attr '{attr}'"
                )

    def test_pronunciation_tagged(self):
        entries = dict(convert_file(FIXTURE_PATH))
        q_content = entries.get("q", "")
        assert 'class="pron"' in q_content, (
            f"'q' entry should have pron span: {q_content[:300]}"
        )

    def test_headword_tagged(self):
        entries = convert_file(FIXTURE_PATH)
        for hw, content in entries:
            if not content.startswith("@@@LINK="):
                assert 'class="hw"' in content, (
                    f"Entry '{hw}' should have hw span in content"
                )

    def test_example_blockquote_tagged(self):
        entries = dict(convert_file(FIXTURE_PATH))
        sample_content = entries.get("sample", "")
        assert 'class="example"' in sample_content, (
            f"'sample' entry should have example class on blockquote: {sample_content}"
        )
