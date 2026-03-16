# xhtml_to_mdx_source — Usage Guide

Convert dictionary XHTML files (EPUB-like) into MDX source `.txt` files with strict 3-line entries:

```
headword
content (single line, HTML allowed)
</>
```

---

## Requirements

```bash
pip install -r requirements.txt   # installs lxml
```

---

## Usage

### Convert a single XHTML file

```bash
python scripts/xhtml_to_mdx_source.py part0051.xhtml -o dictionary.txt
```

### Convert a directory of XHTML files

All `.xhtml` files in the directory are processed and concatenated; homograph entries are merged across files.

```bash
python scripts/xhtml_to_mdx_source.py path/to/epub/OEBPS/Text/ -o dictionary.txt
```

### Use a custom file glob

```bash
python scripts/xhtml_to_mdx_source.py path/to/dir/ --glob "part*.xhtml" -o dictionary.txt
```

---

## Output format

Each dictionary entry occupies exactly **3 lines**:

```
qanat
<span class="hw">qanat</span> <i><span class="pos">n</span></i> an underground aqueduct…
</>
```

Redirect-only entries (e.g. "var of", "less common spelling of") use the `@@@LINK=` syntax:

```
qapik
@@@LINK=gepik
</>
```

---

## Semantic tags added to content

| Span class | Applied to |
|------------|-----------|
| `hw` | Headword text |
| `hom` | Homograph index (1, 2, …) |
| `pron` | IPA pronunciation surrounded by backslashes, e.g. `\ˈkyü\` |
| `pos` | Part-of-speech labels inside `<i>` (n, vb, adj, adv, abbr, …) |
| `usage` | Usage labels inside `<i>` (often, chiefly, archaic, …) |
| `sn1` | Level-1 sense numbers (1, 2, 11, …) |
| `sn2` | Level-2 sense letters (a, b, c, …) |
| `sn3` | Level-3 parenthesised numbers ((1), (2), …) |
| `example` | Example sentences via `<blockquote class="example">` |

---

## Sense-number patterns

| Input `<b>` text | Output |
|-----------------|--------|
| `11 a` | `<span class="sn1">11</span><span class="sn2">a</span>` |
| `11` | `<span class="sn1">11</span>` |
| `b` | `<span class="sn2">b</span>` |
| `d (1)` | `<span class="sn2">d</span><span class="sn3">(1)</span>` |
| `(2)` | `<span class="sn3">(2)</span>` |

---

## Running the tests

```bash
pip install pytest
pytest tests/
```

---

## Notes

* All output is UTF-8.
* Content lines contain **no newlines** (they are collapsed to a single line).
* Presentation attributes (`align`, `height`, `width`, `cellpadding`, `cellspacing`, `border`, `face`, `size`, `style`) are stripped.
* EPUB anchor spans (`<span id="fileposXXX">`) are removed.
* `<img>` tags and `<a href>` cross-references are preserved unchanged (except stripped presentation attributes).
