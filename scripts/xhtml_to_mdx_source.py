#!/usr/bin/env python3
"""
xhtml_to_mdx_source.py
======================
Convert dictionary XHTML files (EPUB-like) into MDX source `.txt` files with
strict 3-line entries:

    headword
    content (single line, HTML allowed)
    </>

Usage
-----
    # Single file
    python scripts/xhtml_to_mdx_source.py input.xhtml -o output.txt

    # Directory of XHTML files
    python scripts/xhtml_to_mdx_source.py path/to/dir/ -o output.txt

    # Directory with custom glob
    python scripts/xhtml_to_mdx_source.py path/to/dir/ --glob "*.html" -o output.txt
"""

from __future__ import annotations

import argparse
import glob as _glob
import os
import re
import sys
from collections import OrderedDict
from typing import Generator, List, Optional, Tuple

from lxml import etree

# ---------------------------------------------------------------------------
# Constants / patterns
# ---------------------------------------------------------------------------

# Presentation attributes to strip
_STRIP_ATTRS = {
    "align", "height", "width", "cellpadding", "cellspacing",
    "border", "face", "size", "style", "valign", "bgcolor", "color",
}

# <span id="fileposXXX"> — EPUB anchor spans (no content)
_EPUB_ANCHOR_RE = re.compile(r'^filepos', re.IGNORECASE)

# Redirect patterns
_REDIRECT_RE = re.compile(
    r'\b(var(?:iant)?\s+(?:spelling\s+)?of|less\s+common\s+spelling\s+of)\b',
    re.IGNORECASE,
)

# POS keywords recognised inside <i> tags
_POS_TERMS = re.compile(
    r'^(?:n|vb?|adj|adv|prep|conj|pron|interj|abbr|'
    r'pl|sing|usu|often|chiefly|var|archaic|slang|informal|'
    r'combining\s+form|prefix|suffix|trademark)s?\.?$',
    re.IGNORECASE,
)

# Usage-label words that appear as bare italic text in entry
_USAGE_TERMS = re.compile(
    r'^(?:often|sometimes|usu(?:ally)?|chiefly|esp(?:ecially)?|'
    r'archaic|dated|informal|slang|offensive|derogatory|'
    r'US|Brit|British|Australian|South\s+African|'
    r'literary|formal|humorous|ironic|technical|dialectal|'
    r'historical|rare|now\s+rare|obsolete|trademark)$',
    re.IGNORECASE,
)

# Pronunciation: backslash-delimited IPA  e.g. \ˈkyü\
_PRON_RE = re.compile(r'\\[^\\]+\\')

# Sense-number patterns
_SN_COMBINED_RE = re.compile(   # e.g. "11 a" or "1b"  (sn1 + sn2)
    r'^(\d+)\s*([a-z])$', re.IGNORECASE
)
_SN1_RE = re.compile(r'^\d+$')                     # pure numeric
_SN2_RE = re.compile(r'^[a-z]$', re.IGNORECASE)    # single letter
_SN3_COMBINED_RE = re.compile(                      # letter + "(n)"  e.g. "d (1)"
    r'^([a-z])\s*(\(\d+\))$', re.IGNORECASE
)
_SN3_RE = re.compile(r'^\(\d+\)$')                 # standalone "(n)"


# ---------------------------------------------------------------------------
# XML helpers
# ---------------------------------------------------------------------------

_NSMAP_RE = re.compile(r'\s+xmlns(?::\w+)?="[^"]*"')


def _parse_xhtml(path: str) -> etree._Element:
    """Parse an XHTML file, stripping namespace declarations for easy XPath."""
    with open(path, "rb") as fh:
        raw = fh.read()
    # decode to str so regex substitution is consistent
    text = raw.decode("utf-8", errors="replace")
    # strip namespaces to simplify tag matching
    text = _NSMAP_RE.sub("", text)
    encoded = text.encode("utf-8")
    try:
        root = etree.fromstring(encoded)
    except etree.XMLSyntaxError:
        # fallback: use HTML parser
        root = etree.fromstring(encoded, parser=etree.HTMLParser())
    return root


def _get_body(root: etree._Element) -> etree._Element:
    """Return the <body> element (or root itself if not found)."""
    bodies = root.findall(".//body")
    return bodies[0] if bodies else root


# ---------------------------------------------------------------------------
# Cleaning helpers
# ---------------------------------------------------------------------------

def _strip_presentation_attrs(elem: etree._Element) -> None:
    """Recursively remove presentation-only attributes."""
    for node in elem.iter():
        for attr in list(node.attrib):
            if attr.lower() in _STRIP_ATTRS:
                del node.attrib[attr]


def _remove_epub_anchors(elem: etree._Element) -> None:
    """Remove <span id="fileposXXX"> empty anchors in-place."""
    for span in elem.findall(".//span[@id]"):
        id_val = span.get("id", "")
        if _EPUB_ANCHOR_RE.match(id_val):
            # splice out: move tail text to previous sibling or parent
            parent = span.getparent()
            if parent is None:
                continue
            idx = list(parent).index(span)
            tail = span.tail or ""
            if idx == 0:
                parent.text = (parent.text or "") + tail
            else:
                prev = parent[idx - 1]
                prev.tail = (prev.tail or "") + tail
            parent.remove(span)


def _remove_empty_inline(elem: etree._Element) -> None:
    """Remove <span> and <div> elements that have no text/children after cleaning."""
    changed = True
    while changed:
        changed = False
        for node in elem.findall(".//" + "*"):
            tag = node.tag if isinstance(node.tag, str) else ""
            if tag.lower() not in ("span", "div"):
                continue
            # skip if it has attributes we care about (class, id except filepos)
            has_meaningful_attr = any(
                k.lower() not in ("id",) or not _EPUB_ANCHOR_RE.match(v)
                for k, v in node.attrib.items()
                if k.lower() not in _STRIP_ATTRS
            )
            has_text = bool((node.text or "").strip())
            has_children = len(node) > 0
            if not has_text and not has_children and not has_meaningful_attr:
                parent = node.getparent()
                if parent is None:
                    continue
                idx = list(parent).index(node)
                tail = node.tail or ""
                if idx == 0:
                    parent.text = (parent.text or "") + tail
                else:
                    prev = parent[idx - 1]
                    prev.tail = (prev.tail or "") + tail
                parent.remove(node)
                changed = True


# ---------------------------------------------------------------------------
# Sense-number tagging
# ---------------------------------------------------------------------------

def _wrap_text(tag: str, cls: str, text: str) -> str:
    return f'<{tag} class="{cls}">{text}</{tag}>'


def _tag_sense_number(bold_text: str) -> Optional[str]:
    """
    Given the raw text inside a <b> element that represents a sense number,
    return the replacement HTML string with appropriate sn1/sn2/sn3 spans.

    Patterns handled:
      "11 a"  → sn1=11 + sn2=a
      "11"    → sn1=11
      "a"     → sn2=a
      "d (1)" → sn2=d + sn3=(1)
      "(2)"   → sn3=(2)
    """
    t = bold_text.strip()

    # combined sn1 + sn2  e.g. "1 a" or "1a"
    m = _SN_COMBINED_RE.match(t)
    if m:
        return (
            _wrap_text("span", "sn1", m.group(1))
            + _wrap_text("span", "sn2", m.group(2))
        )

    # sn1 only
    if _SN1_RE.match(t):
        return _wrap_text("span", "sn1", t)

    # combined sn2 + sn3  e.g. "d (1)"
    m = _SN3_COMBINED_RE.match(t)
    if m:
        return (
            _wrap_text("span", "sn2", m.group(1))
            + _wrap_text("span", "sn3", m.group(2))
        )

    # sn3 only  "(2)"
    if _SN3_RE.match(t):
        return _wrap_text("span", "sn3", t)

    # sn2 only  "b"
    if _SN2_RE.match(t):
        return _wrap_text("span", "sn2", t)

    # not a sense number
    return None


# ---------------------------------------------------------------------------
# Semantic tagging pass (on serialised HTML string)
# ---------------------------------------------------------------------------

_PRON_FRAG_RE = re.compile(r'(\\[^\\<>]+\\)')

_POS_TAG_RE = re.compile(
    r'<i>('
    r'(?:n|vb?|adj|adv|prep|conj|pron|interj|abbr|pl|sing|combining\s+form|'
    r'prefix|suffix|trademark)s?\.?'
    r')</i>',
    re.IGNORECASE,
)

_USAGE_TAG_RE = re.compile(
    r'<i>('
    r'(?:often|sometimes|usu(?:ally)?|chiefly|esp(?:ecially)?|archaic|dated|'
    r'informal|slang|offensive|derogatory|US|Brit|British|Australian|'
    r'South\s+African|literary|formal|humorous|ironic|technical|dialectal|'
    r'historical|rare|now\s+rare|obsolete|trademark)'
    r')</i>',
    re.IGNORECASE,
)


def _add_semantic_tags(html: str) -> str:
    """Post-process serialised HTML to add semantic span wrappers."""

    # pronunciation: \ˈkyü\ → <span class="pron">\ˈkyü\</span>
    html = _PRON_FRAG_RE.sub(r'<span class="pron">\1</span>', html)

    # POS labels inside <i>: <i>n</i> → <i><span class="pos">n</span></i>
    def _pos_replace(m: re.Match) -> str:
        inner = m.group(1)
        return f'<i><span class="pos">{inner}</span></i>'

    html = _POS_TAG_RE.sub(_pos_replace, html)

    # Usage labels inside <i>
    def _usage_replace(m: re.Match) -> str:
        inner = m.group(1)
        return f'<i><span class="usage">{inner}</span></i>'

    html = _USAGE_TAG_RE.sub(_usage_replace, html)

    # <blockquote> → <blockquote class="example">
    html = re.sub(
        r'<blockquote(?!\s+class=)([^>]*)>',
        r'<blockquote class="example"\1>',
        html,
    )

    return html


# ---------------------------------------------------------------------------
# Serialise an lxml element subtree to a flat HTML string
# ---------------------------------------------------------------------------

_HTML_ESCAPE = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;"})


def _escape_text(text: str) -> str:
    # Only escape bare text — not already-serialised HTML
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _emit_element(node: etree._Element, parts: list) -> None:
    """
    Emit a single element (including its own open/close tags) into *parts*.
    Recursively handles children.
    """
    tag = node.tag if isinstance(node.tag, str) else ""
    tag_lower = tag.lower()

    # --- sense-number <b> ---
    if tag_lower == "b":
        raw_text = etree.tostring(node, method="text", encoding="unicode", with_tail=False)
        sn_html = _tag_sense_number(raw_text.strip()) if raw_text.strip() else None
        if sn_html is not None:
            parts.append(f"<b>{sn_html}</b>")
            if node.tail:
                parts.append(_escape_text(node.tail))
            return
        # not a sense number — fall through to normal handling

    # --- self-closing tags ---
    if tag_lower in ("br", "hr", "img"):
        attrib = {k: v for k, v in node.attrib.items() if k.lower() not in _STRIP_ATTRS}
        attr_str = "".join(f' {k}="{v}"' for k, v in attrib.items())
        parts.append(f"<{tag}{attr_str}/>")
        if node.tail:
            parts.append(_escape_text(node.tail))
        return

    # --- general element ---
    attrib = {k: v for k, v in node.attrib.items() if k.lower() not in _STRIP_ATTRS}
    if tag:
        attr_str = "".join(f' {k}="{v}"' for k, v in attrib.items())
        parts.append(f"<{tag}{attr_str}>")

    if node.text:
        parts.append(_escape_text(node.text))

    for child in node:
        _emit_element(child, parts)

    if tag:
        parts.append(f"</{tag}>")

    if node.tail:
        parts.append(_escape_text(node.tail))


def _serialise_element(elem: etree._Element) -> str:
    """Serialise *elem* including its own outer tag to an HTML string."""
    parts: list[str] = []
    _emit_element(elem, parts)
    return "".join(parts)


# ---------------------------------------------------------------------------
# Entry extraction from one XHTML file
# ---------------------------------------------------------------------------

def _text_of(elem: etree._Element) -> str:
    """Recursive plain-text extraction, stripping tags and NOT including tail."""
    return (etree.tostring(elem, method="text", encoding="unicode", with_tail=False) or "").strip()


def _extract_headword_text(dfn_or_b: etree._Element) -> str:
    """Extract the plain-text headword, stripping <sup> homograph numbers."""
    # Remove <sup> elements that contain only a digit (homograph index)
    for sup in dfn_or_b.findall(".//sup"):
        text = (sup.text or "").strip()
        if text.isdigit():
            # promote tail to parent text
            parent = sup.getparent()
            if parent is not None:
                idx = list(parent).index(sup)
                tail = sup.tail or ""
                if idx == 0:
                    parent.text = (parent.text or "") + tail
                else:
                    prev = parent[idx - 1]
                    prev.tail = (prev.tail or "") + tail
                parent.remove(sup)
    return _text_of(dfn_or_b).strip()


def _get_homograph_index(dfn: etree._Element) -> Optional[int]:
    """Return the homograph superscript number (1, 2, …) or None."""
    for sup in dfn.findall(".//sup"):
        text = (sup.text or "").strip()
        if text.isdigit():
            return int(text)
    return None


def _is_redirect(content_html: str) -> Tuple[bool, str]:
    """
    Detect redirect entries.  Returns (True, target_headword) or (False, "").
    The entry is a redirect if its plain text contains var-of / var spelling of /
    less common spelling of.
    """
    plain = re.sub(r'<[^>]+>', '', content_html)
    m = _REDIRECT_RE.search(plain)
    if not m:
        return False, ""

    # Find the anchor text that follows the redirect phrase
    # Strategy: look for <a href="...">TARGET</a> after the redirect keyword
    after = plain[m.end():]
    # Strip leading punctuation / whitespace
    after = after.lstrip(" \t\n\r,:;—–")
    # Take first "word(s)" – up to first line-break or heavy punctuation
    target = re.split(r'[\n<]', after)[0].strip()
    # Remove any remaining tags that might be in the target
    target = re.sub(r'<[^>]+>', '', target).strip()
    # Remove trailing period or comma
    target = target.rstrip(".,;:")
    return bool(target), target


def _extract_link_target(content_html: str) -> str:
    """Extract @@@LINK target from redirect content."""
    # Look for an <a> tag first
    m = re.search(r'<a\b[^>]*>([^<]+)</a>', content_html)
    if m:
        return re.sub(r'<[^>]+>', '', m.group(1)).strip()

    # fallback: plain text after redirect phrase
    _, target = _is_redirect(content_html)
    return target


def _build_hw_span(headword: str) -> str:
    return f'<span class="hw">{headword}</span>'


def _build_hom_span(index: int) -> str:
    return f'<span class="hom">{index}</span>'


# ---------------------------------------------------------------------------
# Core per-entry processing
# ---------------------------------------------------------------------------

def _process_entry_block(
    block: etree._Element,
) -> Optional[Tuple[str, str]]:
    """
    Given a top-level entry block element, return (headword, content_html)
    or None if unable to parse.
    """
    # Apply cleaning
    _strip_presentation_attrs(block)
    _remove_epub_anchors(block)
    _remove_empty_inline(block)

    # --- find dfn (headword) ---
    dfn = block.find(".//dfn")
    if dfn is None:
        return None

    # Get homograph index BEFORE _extract_headword_text mutates the dfn
    homograph_idx = _get_homograph_index(dfn)

    headword = _extract_headword_text(dfn)
    if not headword:
        return None

    # --- build content html ---
    parts: list[str] = []

    # headword span
    parts.append(_build_hw_span(headword))

    # homograph index in content if present
    if homograph_idx is not None:
        parts.append(_build_hom_span(homograph_idx))

    # Text directly in block before the first child (block.text)
    if block.text and block.text.strip():
        parts.append(_escape_text(block.text))

    # Emit dfn tail (text between </dfn> and next sibling) then each sibling
    found_dfn = False
    for child in block:
        if not found_dfn:
            if child is dfn or child.find(".//dfn") is not None:
                # The dfn itself — emit its tail (text that comes right after </dfn>)
                if child is dfn and dfn.tail:
                    parts.append(_escape_text(dfn.tail))
                found_dfn = True
            continue
        # Subsequent siblings: serialise including their own tag
        parts.append(_serialise_element(child))

    content_html = "".join(parts)

    # --- semantic tagging pass ---
    content_html = _add_semantic_tags(content_html)

    # --- normalise whitespace: no newlines in content ---
    content_html = re.sub(r'\s*\n\s*', " ", content_html)
    content_html = re.sub(r'[ \t]{2,}', " ", content_html)
    content_html = content_html.strip()

    return headword, content_html


# ---------------------------------------------------------------------------
# File-level parsing: extract all entries from one XHTML file
# ---------------------------------------------------------------------------

def parse_xhtml_file(path: str) -> Generator[Tuple[str, int, str], None, None]:
    """
    Yield (headword, homograph_index_or_0, content_html) tuples for every
    entry block found in the XHTML file.
    """
    root = _parse_xhtml(path)
    body = _get_body(root)

    # Entry blocks: divs that contain a <dfn>
    # We look for direct children of body first; if none, try all divs.
    candidates: list[etree._Element] = []
    for div in body:
        if div.find(".//dfn") is not None:
            candidates.append(div)

    if not candidates:
        # fallback: any div anywhere that directly contains a dfn
        for div in body.iter("div"):
            if div.find("dfn") is not None:
                candidates.append(div)

    for block in candidates:
        # Determine homograph index before cleaning mutates the tree
        dfn = block.find(".//dfn")
        hom_idx = _get_homograph_index(dfn) if dfn is not None else 0

        result = _process_entry_block(block)
        if result is None:
            continue
        headword, content_html = result
        yield headword, hom_idx or 0, content_html


# ---------------------------------------------------------------------------
# Homograph merging
# ---------------------------------------------------------------------------

def merge_entries(
    raw_entries: list[Tuple[str, int, str]],
) -> list[Tuple[str, str]]:
    """
    Merge homographs: entries with the same headword are concatenated.
    Returns list of (headword, merged_content_html) with redirect entries
    already converted to @@@LINK= format.
    """
    # Use OrderedDict to preserve first-seen order
    merged: OrderedDict[str, list[str]] = OrderedDict()

    for headword, _hom, content_html in raw_entries:
        key = headword
        if key not in merged:
            merged[key] = []
        merged[key].append(content_html)

    result: list[Tuple[str, str]] = []
    for hw, contents in merged.items():
        if len(contents) == 1:
            combined = contents[0]
        else:
            # Wrap each homograph block in a div
            combined = "".join(
                f'<div class="homograph">{c}</div>' for c in contents
            )
        # Apply redirect finalisation
        combined = _finalise_content(hw, combined)
        result.append((hw, combined))

    return result


# ---------------------------------------------------------------------------
# Redirect detection and @@@LINK generation
# ---------------------------------------------------------------------------

def _finalise_content(headword: str, content_html: str) -> str:
    """
    Check if the entry is a redirect; if so, return @@@LINK=TARGET.
    Otherwise return content_html unchanged.
    """
    is_redir, _ = _is_redirect(content_html)
    if is_redir:
        target = _extract_link_target(content_html)
        if target:
            # Make sure target has no HTML tags
            target = re.sub(r'<[^>]+>', '', target).strip()
            return f"@@@LINK={target}"
    return content_html


# ---------------------------------------------------------------------------
# MDX output formatting
# ---------------------------------------------------------------------------

def format_mdx_entry(headword: str, content_html: str) -> str:
    """Return a 3-line MDX source entry."""
    # Ensure no stray newlines remain in the content line
    content_html = content_html.replace("\n", " ").replace("\r", "")
    return f"{headword}\n{content_html}\n</>"


# ---------------------------------------------------------------------------
# High-level API
# ---------------------------------------------------------------------------

def convert_file(input_path: str) -> list[Tuple[str, str]]:
    """Parse one XHTML file and return merged (headword, content) pairs."""
    raw = list(parse_xhtml_file(input_path))
    return merge_entries(raw)


def convert_directory(
    dir_path: str,
    glob_pattern: str = "*.xhtml",
) -> list[Tuple[str, str]]:
    """Parse all matching XHTML files in a directory, merge across files."""
    pattern = os.path.join(dir_path, glob_pattern)
    paths = sorted(_glob.glob(pattern))
    all_raw: list[Tuple[str, int, str]] = []
    for p in paths:
        all_raw.extend(parse_xhtml_file(p))
    return merge_entries(all_raw)


def write_output(
    entries: list[Tuple[str, str]],
    output_path: str,
) -> None:
    """Write entries to a UTF-8 .txt file in MDX source format."""
    with open(output_path, "w", encoding="utf-8") as fh:
        for headword, content_html in entries:
            fh.write(format_mdx_entry(headword, content_html))
            fh.write("\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Convert dictionary XHTML files to MDX source .txt",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument(
        "input",
        help="Path to a single .xhtml file or a directory containing .xhtml files",
    )
    p.add_argument(
        "-o", "--output",
        required=True,
        help="Output .txt file path",
    )
    p.add_argument(
        "--glob",
        default="*.xhtml",
        help="Glob pattern for directory mode (default: *.xhtml)",
    )
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    input_path = args.input

    if os.path.isdir(input_path):
        entries = convert_directory(input_path, glob_pattern=args.glob)
    elif os.path.isfile(input_path):
        entries = convert_file(input_path)
    else:
        print(f"Error: '{input_path}' is not a valid file or directory.", file=sys.stderr)
        return 1

    write_output(entries, args.output)
    print(f"Written {len(entries)} entries to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
