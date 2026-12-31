from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import statistics
import sys
import tempfile
from collections import Counter

import shutil
import zipfile
from pathlib import Path

from book_to_skill.exceptions import ExtractionError

from book_to_skill.config import (
    OUTPUT_DIR,
    OUTPUT_TEXT,
    OUTPUT_META,
    WORDS_PER_TOKEN,
    CJK_CHARS_PER_TOKEN,
    SUPPORTED_EXTENSIONS,
    TEXT_EXTENSIONS,
    HTML_EXTENSIONS,
    CALIBRE_EBOOK_EXTENSIONS,
    supported_formats_message,
)
from book_to_skill.dependencies import (
    normalize_install_mode,
    prepare_dependencies,
    run_dependency_check,
)
from book_to_skill.parsers.text import read_text_file
from book_to_skill.parsers.html import extract_html_file
from book_to_skill.parsers.docx import extract_docx
from book_to_skill.parsers.rtf import extract_rtf
from book_to_skill.parsers.calibre import extract_with_ebook_convert
from book_to_skill.parsers.pdf import (
    _PART_HEADER,
    extract_with_docling,
    extract_with_pdftotext,
    extract_with_pypdf,
    extract_with_pdfminer,
    extract_pypdf_page_records,
    looks_image_only,
    count_pages,
    count_pdf_images,
    pdf_outline_titles,
    pdf_outline_all_titles,
)
from book_to_skill.parsers.epub import (
    extract_with_ebooklib,
    extract_with_zipfile,
    count_epub_chapters,
    count_epub_images,
)
from book_to_skill.sanitize import sanitize_extracted_text


# Covers and decorative assets are common in prose books, so only surface the
# omission when the source contains more than five images.
_IMAGE_NOTICE_THRESHOLD = 5


def report_dropped_images(filename: str, images_dropped: int | None) -> int | None:
    """Warn when a source holds enough images that their loss matters."""
    if images_dropped is not None and images_dropped > _IMAGE_NOTICE_THRESHOLD:
        print(
            f"  [warn] {filename} contains {images_dropped} image(s); "
            "their content is not extracted",
            file=sys.stderr,
        )
    return images_dropped


# CJK codepoints: ideographs + extensions, kana, hangul, CJK punctuation, and
# fullwidth forms. These are not whitespace-delimited, so counting "words" on a
# Chinese/Japanese book collapses it to a handful of tokens; count them directly.
#
# The last range is Planes 2 and 3 (U+20000-U+3FFFF), the ideographic
# supplementary planes, taken end to end rather than enumerated block by block
# so a future extension does not silently fall through the way Extension H
# (U+31350-U+323AF) did. Nothing non-ideographic lives up here: emoji,
# mathematical alphanumerics and regional indicators are all in Plane 1, which
# this range does not touch. Classical Chinese, Cantonese, Hong Kong and
# Taiwan place/personal names, and Japanese 人名用漢字 all draw on it. Without it
# those characters fell through to the whitespace-word branch, where a
# space-less run of them counts as a single "word": the same ~1000x undercount
# #103 fixed for the BMP, one plane up.
# The Kangxi-radical range (U+2F00-U+2FDF) is included because some Chinese
# ebooks render ordinary Han characters — 网 as ⽹ (U+2F79), 大 as ⼤
# (U+2F24), 一 as ⼀ (U+2F00) — as radical forms throughout the whole text;
# without it such a book still falls through to the whitespace-word branch.
_CJK_RE = re.compile(
    r"[⼀-⿟　-〿぀-ヿ㐀-䶿一-鿿"
    r"가-힣豈-﫿＀-￯"
    r"\U00020000-\U0003FFFF]"
)


def estimate_tokens(text: str) -> int:
    """Estimate the token count of ``text`` with a deterministic heuristic.

    Latin / whitespace-delimited text is counted by words (``words /
    WORDS_PER_TOKEN`` — the project's long-standing ratio). CJK characters are
    counted directly against ``CJK_CHARS_PER_TOKEN`` because they carry little
    or no whitespace; without this a space-less Chinese/Japanese book estimates
    at a few tokens and the cost pre-flight under-reports by ~1000x. Kept
    dependency-free on purpose so the same book always yields the same number.
    """
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    if not cjk:
        return int(len(text.split()) / WORDS_PER_TOKEN)
    latin_words = len(_CJK_RE.sub(" ", text).split())
    return int(latin_words / WORDS_PER_TOKEN + cjk / CJK_CHARS_PER_TOKEN)


# Explicit chapter heading: "Chapter 5", "Capítulo 5: ...", "Chapter 1. Intro".
# Also French/German/Italian/Dutch/Vietnamese chapter words (chapitre/kapitel/
# capitolo/hoofdstuk/chương), matching the ToC languages added alongside. "ch.?"
# stays last so the longer words match in full. Captures the number (bounded to
# three digits — drops years like "2025.") and whatever follows it on the line, so we
# can reject prose.
_EXPLICIT_CHAPTER = re.compile(
    r"^\s*(?:chapter|unit|lesson|module|lecture|part|chapitre|kapitel|cap[ií]tulo|capitolo|hoofdstuk|chương|ch\.?)\s*(?:(\d{1,3})|(?P<roman>[IVXLCDMivxlcdm]{1,7}))\b(?P<rest>.*)$",
    re.IGNORECASE,
)
# A heading's number is followed by end-of-line, punctuation (“. : - —“), or a
# Capitalized title word. A lowercase continuation (“Chapter 6 explores...”,
# “Chapter 8 are relevant...”) is prose / a cross-reference, not a heading.
# The uppercase class is À-Þ so titles starting with Ü/Û (common in German, e.g. “Überblick”) are recognized.
_HEADING_TAIL = re.compile(r"^\s*$|^\s*[.:\-—–]|^\s+(?![a-z])")
# Same tail once a Markdown/AsciiDoc marker has been stripped. A lowercase word
# there is the title ("## Chapter 1 title"), not the bare-line cross-reference
# the guard above exists to reject ("Chapter 6 explores...").
_MARKED_LOWER_TITLE = re.compile(r"^\s+\S")
# A tail that opens with a sentence period — "Chapter 4. References are
# indicated by the `&` symbol…", "Chapter 17.) We have seen…" — is prose wrapped
# at the column limit, unless it reads like a title. Two shapes, measured on the
# Rust Book sources (rust-lang/book, MIT OR Apache-2.0, 112 files) where the
# numeric scan accepted 13 lines and every one of them was prose or code:
#   * a clause of 10-14 words ("Chapter 4. References are indicated by the `&`
#     symbol and borrow the value they"), and
#   * a bare "Chapter 6." ending a sentence that began on the line above.
# The longest period-tail heading in this repository's fixtures and tests is 5
# words ("Chapter 1. Introduction to Building AI"). (Issue #237)
_PERIOD_TAIL = re.compile(r"^\s*\.[)\"'”’\]]*(\s|$)")
_TAIL_WORD = re.compile(r"[^\s]*[0-9A-Za-z][^\s]*")
_TITLE_TAIL_MAX_WORDS = 8
# A line that ends a sentence / paragraph. When the line above does NOT end like
# this, the next line continues it instead of starting a heading.
_SENTENCE_END = re.compile(r"[.!?…:;\"'”’)\]]\s*$")


# Roman-numeral chapter heading: "I: Loomings", "II. The Carpet-Bag".
# Uppercase alone at line start is safe — no common English word is a valid
# uppercase Roman numeral.  Lowercase ("i: Loomings") is only accepted inside
# a markdown heading ("## i. introduction") to avoid false positives from
# words that happen to be valid Roman numerals ("vi: the editor" → 6).
_ROMAN_HEAD = re.compile(r"^\s*([IVXLCDM]+)\s*[:.]\s+[A-ZÀ-Þ0-9\"“(]")
_LC_MD_ROMAN = re.compile(r"^\s*#{1,6}\s+([ivxlcdm]+)\s*[:.]\s+[A-Za-zÀ-Þ\"“(]")
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

# Optional Markdown / AsciiDoc heading prefix ("## Chapter 1", "== Section").
# Stripped in _chapter_number() as a second pass so the CJK/Thai/Korean
# matchers (which already tolerate the prefix inline) are untouched. (Issue #91)
_MD_HEADING_PREFIX = re.compile(r"^(#{1,6}|={1,6})\s+")

# Chinese chapter headings. Two common styles:
#   1. explicit "第N章" / "第 3 回" / "第十二节" / "第一讲" — 第 + numeral + a
#      chapter classifier (章回卷节篇讲);
#   2. a Markdown heading led by a CJK ordinal and a separator, e.g.
#      "## 一 · 缘起" or "## 第一讲" — common in CJK ebooks and lecture notes.
# Scoped to CJK numerals, so Latin/Roman detection above is completely unaffected
# (e.g. "## 5 Setup" is still not treated as a heading here). detect_structure()
# dedupes by number, so a "##" heading and a repeated "###" sub-ordinal collapse
# to a single chapter.
_CN_NUM_VALUES = {
    "〇": 0, "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_NUM_UNITS = {"十": 10, "百": 100, "千": 1000}
_CN_NUM_CLASS = "〇零一二两三四五六七八九十百千"

# Kangxi-radical numerals → CJK ideograph numerals. Some Chinese ebooks
# (e.g. certain e-reader platforms) encode numerals as Kangxi radicals from
# the U+2F00 block instead of CJK unified ideographs — "第⼀章" with
# U+2F00 (⼀) rather than U+4E00 (一). NFKC does not map these, so normalize
# them explicitly before chapter detection. Only numerals that exist as
# Kangxi radicals are listed (三/四/五/六/七/九 have no radical form).
_KANGXI_NUMERAL_TRANS = {
    0x2F00: ord("一"),  # ⼀ KANGXI RADICAL ONE
    0x2F06: ord("二"),  # ⼆ KANGXI RADICAL TWO
    0x2F0B: ord("八"),  # ⼋ KANGXI RADICAL EIGHT
    0x2F17: ord("十"),  # ⼗ KANGXI RADICAL TEN
}
# Full-width Arabic digits (U+FF10–U+FF19) are common in Japanese typesetting,
# e.g. "第１章". int() already parses them (str.isdigit() is True), so only the
# regex character classes need to accept them.
_FW_DIGITS = "０-９"
_CN_CHAPTER = re.compile(rf"^\s*第\s*([0-9{_FW_DIGITS}{_CN_NUM_CLASS}]+)\s*[章回卷节篇讲]")
_MD_CN_HEADING = re.compile(rf"^#{{1,6}}\s+第?\s*([{_FW_DIGITS}{_CN_NUM_CLASS}]+)\s*[·、.:：章回卷节篇讲]")

# Thai chapter headings: "บทที่ 3", "บทที่ ๑๒", "ตอนที่ ๘๗", "ภาคที่ 2".
# Thai digits (U+0E50-U+0E59) are positional like Arabic — unlike the Chinese
# numerals above they need no unit composition, only a digit remap. Optional
# Markdown "#" prefix so "## บทที่ ๑" is recognized in converted ebooks.
_TH_DIGITS = "๐-๙"
_TH_DIGIT_MAP = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
_TH_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?(?:บทที่|ตอนที่|ภาคที่|บท|ตอน|ภาค)\s*([0-9{_TH_DIGITS}]+)\b"
)

# Hindi (Devanagari) chapter headings: "अध्याय 1", "अध्याय १", "## अध्याय 2".
# अध्याय ("chapter") + a number. Devanagari digits (U+0966-U+096F) are positional
# like Arabic, so — as with Thai — only a digit remap is needed, no composition.
# Optional Markdown "#" prefix so "## अध्याय १" is recognized in converted ebooks.
# Scoped to the digit form (not word ordinals like "पहला अध्याय") and requiring a
# number keeps prose that merely uses the word अध्याय from matching.
_HI_DIGITS = "०-९"
_HI_DIGIT_MAP = str.maketrans("०१२३४५६७८९", "0123456789")
_HI_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?अध्याय\s*([0-9{_HI_DIGITS}]+)\b"
)

# Bengali chapter headings: "অধ্যায় 1", "অধ্যায় ১", "## অধ্যায় 2".
# অধ্যায় ("chapter") + a number. Bengali digits (U+09E6-U+09EF) are positional
# like the Hindi block above, so only a digit remap is needed. Optional Markdown
# "#" prefix so "## অধ্যায় ১" is recognized in converted ebooks. Requiring a
# number keeps prose that merely uses the word অধ্যায় from matching.
_BN_DIGITS = "০-৯"
_BN_DIGIT_MAP = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_BN_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?অধ্যায়\s*([0-9{_BN_DIGITS}]+)\b"
)

# Odia chapter headings: "ଅଧ୍ୟାୟ 1", "ଅଧ୍ୟାୟ ୧", "## ଅଧ୍ୟାୟ 2".
# ଅଧ୍ୟାୟ ("chapter") + a number. Grouped next to Bengali because both are
# Eastern Brahmic and the words look alike, but the scripts occupy separate
# blocks (Odia U+0B00-U+0B7F, Bengali U+0980-U+09FF), so the two patterns
# cannot see each other's text. Odia digits (U+0B66-U+0B6F) are positional, so
# only a digit remap is needed. Requiring a number keeps prose that merely uses
# an inflected form ("ଅଧ୍ୟାୟରେ", a locative suffix) from matching.
_OR_DIGITS = "୦-୯"
_OR_DIGIT_MAP = str.maketrans("୦୧୨୩୪୫୬୭୮୯", "0123456789")
_OR_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?ଅଧ୍ୟାୟ\s*([0-9{_OR_DIGITS}]+)\b"
)

# Tamil chapter headings: "அத்தியாயம் 1", "அத்தியாயம் ௧", "## அத்தியாயம் 2".
# அத்தியாயம் ("chapter") + a number. Tamil digits (U+0BE6-U+0BEF) are positional
# like the Devanagari/Bengali blocks above, so only a digit remap is needed.
# Optional Markdown "#" prefix. Requiring a number keeps prose that merely uses
# the word (or an inflected form like "அத்தியாயத்தில்", which is a different stem)
# from matching.
_TA_DIGITS = "௦-௯"
_TA_DIGIT_MAP = str.maketrans("௦௧௨௩௪௫௬௭௮௯", "0123456789")
_TA_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?அத்தியாயம்\s*([0-9{_TA_DIGITS}]+)\b"
)

# Sinhala chapter headings: "පරිච්ඡේදය 1", "අධ්‍යාය ෨", "## පරිච්ඡේදය 2".
# Two words are used: පරිච්ඡේදය and the Sanskrit loan අධ්‍යාය. Grouped next to
# Tamil as the other Sri Lankan script. Modern Sinhala prints numbers with ASCII
# digits; the Lith digits (U+0DE6-U+0DEF) are included for historical texts,
# remapped like the other Indic blocks.
#
# The joiner in අධ්‍යාය is matched optionally, and that is deliberate: the word
# carries a ZERO WIDTH JOINER inside its ධ්‍ය conjunct, but
# sanitize_extracted_text() strips U+200D before detect_structure() ever runs, so
# the spelling that reaches this pattern has no joiner even though every real
# source file has one. "\u200d?" matches both, which keeps the pattern working
# for callers that reach _chapter_number() without sanitizing first.
#
# අධ්‍යාය shares its transliteration with Devanagari अध्याय, Gujarati અધ્યાય and
# Gurmukhi ਅਧਿਆਇ, but Sinhala occupies U+0D80-U+0DFF and none of those blocks
# overlap it, so the matchers cannot see each other's text. Requiring a number
# keeps prose that merely inflects a word ("පරිච්ඡේදයේ", "අධ්‍යායේ") from matching.
_SI_DIGITS = "෦-෯"
_SI_DIGIT_MAP = str.maketrans("෦෧෨෩෪෫෬෭෮෯", "0123456789")
_SI_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?(?:පරිච්ඡේදය|අධ්\u200d?යාය)\s*([0-9{_SI_DIGITS}]+)\b"
)

# Telugu chapter headings: "అధ్యాయము 1", "అధ్యాయం ౧", "## అధ్యాయం 2".
# The chapter word has two common spellings — అధ్యాయము (formal) and అధ్యాయం
# (modern), sharing the stem అధ్యాయ — so both endings are matched. Telugu digits
# (U+0C66-U+0C6F) are positional like the other Indic blocks above, so only a
# digit remap is needed. Requiring the full word then a number keeps prose (or an
# inflected form like "అధ్యాయంలో", a different suffix) from matching.
_TE_DIGITS = "౦-౯"
_TE_DIGIT_MAP = str.maketrans("౦౧౨౩౪౫౬౭౮౯", "0123456789")
_TE_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?అధ్యాయ(?:ము|ం)\s*([0-9{_TE_DIGITS}]+)\b"
)

# Kannada chapter headings: "ಅಧ್ಯಾಯ 1", "ಅಧ್ಯಾಯ ೧", "## ಅಧ್ಯಾಯ 2".
# ಅಧ್ಯಾಯ ("chapter") + a number. Kannada digits (U+0CE6-U+0CEF) are positional
# like the other Indic blocks above, so only a digit remap is needed. Requiring
# the word then a number keeps prose that merely uses an inflected form
# ("ಅಧ್ಯಾಯದಲ್ಲಿ", a case suffix) from matching.
_KN_DIGITS = "೦-೯"
_KN_DIGIT_MAP = str.maketrans("೦೧೨೩೪೫೬೭೮೯", "0123456789")
_KN_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?ಅಧ್ಯಾಯ\s*([0-9{_KN_DIGITS}]+)\b"
)

# Malayalam chapter headings: "അധ്യായം 1", "അധ്യായം ൧", "## അദ്ധ്യായം 2".
# The chapter word has two common spellings — അധ്യായം (modern) and അദ്ധ്യായം
# (older ദ്ധ orthography), differing only in that conjunct — so both stems are
# matched. Malayalam digits (U+0D66-U+0D6F) are positional like the other Indic
# blocks above, so only a digit remap is needed. Requiring the full word
# (including the final ം) then a number keeps prose that merely uses an
# inflected form like "അധ്യായത്തിൽ" from matching.
_ML_DIGITS = "൦-൯"
_ML_DIGIT_MAP = str.maketrans("൦൧൨൩൪൫൬൭൮൯", "0123456789")
_ML_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?അ(?:ധ്|ദ്ധ്)യായം\s*([0-9{_ML_DIGITS}]+)\b"
)

# Gujarati chapter headings: "પ્રકરણ 1", "અધ્યાય ૧", "## પ્રકરણ 2".
# Gujarati uses two distinct words for "chapter" — પ્રકરણ (common in modern
# books) and અધ્યાય (classical/religious) — so both are matched. અધ્યાય shares
# its transliteration with Devanagari अध्याय (the Hindi block above) but not its
# codepoints (U+0A85.. vs U+0905..), so the two scripts cannot collide. Gujarati
# digits (U+0AE6-U+0AEF) are positional like the other Indic blocks above, so
# only a digit remap is needed. Unlike Malayalam, an inflected form keeps the
# whole word ("પ્રકરણમાં" is the word + માં), so requiring a number right after
# it is what keeps prose from matching.
_GU_DIGITS = "૦-૯"
_GU_DIGIT_MAP = str.maketrans("૦૧૨૩૪૫૬૭૮૯", "0123456789")
_GU_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?(?:પ્રકરણ|અધ્યાય)\s*([0-9{_GU_DIGITS}]+)\b"
)

# Punjabi (Gurmukhi) chapter headings: "ਕਾਂਡ 1", "ਅਧਿਆਇ ੧", "## ਕਾਂਡ 2".
# Like Gujarati above, Punjabi uses two distinct words for "chapter" — ਕਾਂਡ
# (usual in books) and ਅਧਿਆਇ — so both are matched. ਅਧਿਆਇ resembles Gujarati
# અધ્યાય and Devanagari अध्याय but the scripts are disjoint (Gurmukhi
# U+0A00-U+0A7F, Gujarati U+0A80-U+0AFF, Devanagari U+0900-U+097F), so none of
# the three patterns can see another's text. Gurmukhi digits (U+0A66-U+0A6F) are
# positional, so only a digit remap is needed. Requiring a number right after
# the word keeps prose from matching, whether it follows the word with a
# postposition ("ਕਾਂਡ ਵਿੱਚ") or inflects it ("ਕਾਂਡਾਂ").
_PA_DIGITS = "੦-੯"
_PA_DIGIT_MAP = str.maketrans("੦੧੨੩੪੫੬੭੮੯", "0123456789")
_PA_CHAPTER = re.compile(
    rf"^\s*(?:#{{1,6}}\s+)?(?:ਕਾਂਡ|ਅਧਿਆਇ)\s*([0-9{_PA_DIGITS}]+)\b"
)

# Russian (Cyrillic) chapter headings: "Глава 1", "ГЛАВА 12", "## Глава 2".
# "Глава" ("chapter") + a number. Cyrillic uses ordinary Arabic digits, so —
# unlike the Devanagari/Bengali blocks above — no digit remap is needed. A
# dedicated matcher (rather than adding the word to _EXPLICIT_CHAPTER) is used
# because that alternation is Latin-only and its number would still be read
# there. Requiring whitespace then a number keeps prose that merely uses an
# inflected form ("В этой главе…", "Главная страница") from matching.
_RU_CHAPTER = re.compile(r"^\s*(?:#{1,6}\s+)?глава\s+([0-9]+)\b", re.IGNORECASE)

# Greek chapter headings: "Κεφάλαιο 1", "ΚΕΦΑΛΑΙΟ 12", "## Κεφάλαιο 2".
# "Κεφάλαιο" ("chapter") + a number. Greek uses ordinary Arabic digits, so — like
# the Russian block above — no digit remap is needed. The 4th letter is written
# [άα] because all-caps Greek drops the accent ("ΚΕΦΑΛΑΙΟ" has plain Α, not Ά),
# and case-folding alone would not bridge Ά↔Α. Requiring whitespace then a number
# keeps prose that merely uses the word (also "capital", "Το κεφάλαιο αυτό…") from
# matching.
_EL_CHAPTER = re.compile(r"^\s*(?:#{1,6}\s+)?κεφ[άα]λαιο\s+([0-9]+)\b", re.IGNORECASE)

# Hebrew chapter headings: "פרק 1", "פרק 12", "## פרק 2".
# פרק ("chapter") + a number. Hebrew is unicameral and uses ordinary Arabic
# digits, so neither case folding nor a digit remap is needed. Being right-to-left
# does not affect the pattern: the regex reads the logical order stored in the
# file, which is פ-ר-ק then the number, and sanitize_extracted_text() removes any
# bidi wrapper (RLM/RLE/PDF) before detect_structure() sees the line. Requiring
# whitespace then a number keeps prose from matching — the word also means
# "joint", and the prefixed and plural forms ("בפרק", "פרקים") are not followed by
# a number. Gematria numbering ("פרק א"), common in religious texts, is a separate
# letter-to-number mapping and is deliberately not handled here.
_HE_CHAPTER = re.compile(r"^\s*(?:#{1,6}\s+)?פרק\s+([0-9]+)\b")

# Armenian chapter headings: "Գլուխ 1", "ԳԼՈՒԽ 12", "## Գլուխ 2".
# "Գլուխ" ("chapter") + a number, with ordinary Arabic digits so no remap is
# needed. Armenian is bicameral and — unlike Greek above — its case mapping
# round-trips exactly ("Գլուխ".upper() == "ԳԼՈՒԽ" letter for letter), so plain
# re.IGNORECASE is enough and no letter class is required. The word also means
# "head", so requiring *whitespace* then a number does the guarding: an
# inflected form elides the ու stem vowel ("գլխում") and so shares no prefix,
# and the plural keeps the word intact, which is why \s+ matters — it stops
# "Գլուխներ 5" ("chapters 5") from reading as chapter 5.
_HY_CHAPTER = re.compile(r"^\s*(?:#{1,6}\s+)?գլուխ\s+([0-9]+)\b", re.IGNORECASE)

# Georgian chapter headings: "თავი 1", "ᲗᲐᲕᲘ 12", "## თავი 2".
# "თავი" ("chapter") + a number, with ordinary Arabic digits so no remap is
# needed. Georgian reads as unicameral but has a second case: the Mtavruli
# capitals (U+1C90-U+1CBF) used for all-caps styling, which Unicode pairs with
# Mkhedruli, so re.IGNORECASE bridges them ("თავი".upper() == "ᲗᲐᲕᲘ") and no
# explicit alternation is needed. Like Armenian "Գլուխ" above the word also means
# "head", so requiring whitespace then a number does the guarding: an inflected
# form changes the ending ("თავში", "in the chapter") and the plural keeps the
# word intact, which is why \s+ matters — it stops "თავები 5" ("chapters 5")
# from reading as chapter 5.
_KA_CHAPTER = re.compile(r"^\s*(?:#{1,6}\s+)?თავი\s+([0-9]+)\b", re.IGNORECASE)

# Korean chapter headings: "제1장 총칙", "## 제4장 근로시간과 휴식", "제6장의2 …".
# 제 + Arabic numeral + a classifier (장 chapter / 편 part / 절 section / 관
# subsection), with an optional "의N" branch suffix that Korean statutes use for
# inserted chapters (제6장의2). Modern Korean numbers chapters with Arabic digits,
# so unlike the Chinese branch no numeral composition is needed. Optional Markdown
# "#" prefix so "## 제1장" is recognized in converted ebooks.
#
# The trailing group is the Korean analogue of _HEADING_TAIL: Korean has no letter
# case, so the existing "capitalized title word" test does not transfer.
# Requiring end-of-line, punctuation, or whitespace-then-content is what separates
# a heading from a prose cross-reference, because Korean particles attach directly
# to the noun ("제5장에서", "제2장의") with no intervening space.
_KO_CHAPTER = re.compile(
    r"^\s*(?:#{1,6}\s+)?제\s*([0-9]+)\s*[장편절관](?:\s*의\s*[0-9]+)?(?:\s*$|[.:\-]|\s+\S)"
)

# Persian chapter headings: "فصل ۱", "فصل اول", "بخش ۲: مفاهیم",
# "فصل بیست و یکم", "فصل سی و چهارمخداحافظ…" (PDF glue on long forms).
# Labels are فصل / بخش. Digits may be ASCII, Persian (U+06F0–U+06F9), or
# Arabic-Indic (U+0660–U+0669); int() parses all three. Word numerals use a
# small ordinal map (1–34) with longest-prefix matching so compounds
# ("بیست و یکم") and teens ("یازدهم") stay maintainable. Markdown "#" prefixes
# are handled by `_chapter_number`'s second pass (Issue #91).
#
# Trailing rules (Persian has no letter case for a Latin-style `_HEADING_TAIL`):
#   - digits: EOL / punctuation / spaced title (Korean-style);
#   - short word ordinals 1–10: require a separator (space, punct, ZWNJ, or EOL)
#     so "فصل اولویت‌ها" / "فصل اولیه" are not read as chapter 1;
#   - teens and compounds: also allow a glued title letter — PDF extractors
#     often drop the space, and a long ordinal is not a plausible word prefix.
_FA_DIGITS = "۰-۹٠-٩"  # Persian then Arabic-Indic
_FA_ONES = (
    "اول", "دوم", "سوم", "چهارم", "پنجم", "ششم", "هفتم", "هشتم", "نهم", "دهم",
)
# Ones used after "بیست و" / "سی و" (یکم, not اول).
_FA_COMPOUND_ONES = (
    "یکم", "دوم", "سوم", "چهارم", "پنجم", "ششم", "هفتم", "هشتم", "نهم",
)
_FA_TEENS = (
    "یازدهم", "دوازدهم", "سیزدهم", "چهاردهم", "پانزدهم",
    "شانزدهم", "هفدهم", "هجدهم", "نوزدهم",
)
# Arabic chapter headings: "الفصل 1", "الفصل ١", "الفصل الأول", "الباب الثالث", "باب ٢".
# Arabic reuses the Persian matcher above rather than getting its own: the two
# languages share the script *and* the chapter word فصل, so no block test can
# separate them the way the Brahmic patterns separate Odia from Bengali. What
# Arabic adds is the definite article — "الفصل" is the standard heading form
# and ال is exactly what the Persian label did not accept — plus باب ("gate"),
# the chapter word in classical and religious works.
#
# Spelling variants (أ/إ/آ written as ا, ى as ي) are folded by _AR_FOLD rather
# than enumerated, so the table stays one entry per number. The fold is
# codepoint-for-codepoint, so match offsets stay valid, and it cannot disturb
# Persian: no Persian ordinal key contains any of those four letters, and
# Persian's ی (U+06CC) is a different codepoint from Arabic's ي (U+064A).
#
# Ceiling: 1-20. The compound forms above that ("الحادي والعشرون") follow
# the same loop shape as the Persian compounds if a corpus ever needs them.
_AR_ONES = (
    "الاول", "الثاني", "الثالث", "الرابع", "الخامس",
    "السادس", "السابع", "الثامن", "التاسع", "العاشر",
)
# 11-19 reuse the ones + عشر, except that 11 is الحادي, not الاول.
_AR_TEEN_ONES = ("الحادي",) + _AR_ONES[1:9]
_AR_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي"})

# 1-10 in either language: short enough to prefix an ordinary word
# ("فصل اولیه", "الفصل الاولى"), so these require a separator after them.
_FA_ONES_SET = frozenset(_FA_ONES + _AR_ONES)
# After a short (1–10) word ordinal: end, whitespace, punctuation, or ZWNJ.
_FA_SHORT_ORDINAL_TAIL = re.compile(r"^(?:$|\s|[.:\-—–：]|\u200c)")


def _fa_ordinal_map() -> dict[str, int]:
    """Persian ordinals 1–34 and Arabic ordinals 1–20, with spelling variants."""
    m: dict[str, int] = {}
    for i, w in enumerate(_FA_ONES, 1):
        m[w] = i
    for i, w in enumerate(_FA_TEENS, 11):
        m[w] = i
    m["هیجدهم"] = 18  # common alternate spelling of هجدهم
    # Fused "بیستم" only — "بیست ام" / "بیست‌ام" are not common spellings
    # (unlike "سی ام" / "سی‌ام" for 30), so they stay unmapped on purpose.
    m["بیستم"] = 20
    m["سی ام"] = 30
    m["سی‌ام"] = 30  # ZWNJ spelling common in Persian typography
    for i, w in enumerate(_FA_COMPOUND_ONES, 1):
        m[f"بیست و {w}"] = 20 + i
        m[f"سی و {w}"] = 30 + i
    # Arabic ordinals 1-20, in the folded spelling _AR_FOLD produces.
    for i, w in enumerate(_AR_ONES, 1):
        m[w] = i
    for i, w in enumerate(_AR_TEEN_ONES, 11):
        m[f"{w} عشر"] = i
    m["العشرون"] = 20
    m["العشرين"] = 20  # oblique form, equally common in headings
    # sanitize_extracted_text() strips U+200C (it is a prompt-injection spacer)
    # before detect_structure() runs, so a key spelled with a ZWNJ can never be
    # reached through the pipeline. Register the stripped spelling of every such
    # key as well, so both the typographic form and what detection actually
    # receives resolve to the same chapter number.
    for key, value in list(m.items()):
        m.setdefault(key.replace("\u200c", ""), value)
    return m


_FA_ORDINALS = _fa_ordinal_map()
# Longest first so "چهاردهم" wins over "چهارم", "بیست و یکم" over nothing shorter.
_FA_ORDINAL_KEYS = sorted(_FA_ORDINALS, key=len, reverse=True)
_FA_LABEL_REST = re.compile(r"^\s*(?:ال)?(?:فصل|بخش|باب)\s+(.*)$")
_FA_DIGIT_HEAD = re.compile(rf"^([0-9{_FA_DIGITS}]+)(.*)$")
# Digit form: same idea as the Korean trailing guard (no Latin case to lean on).
_FA_DIGIT_TAIL = re.compile(r"^(?:\s*$|[.:\-—–：]|\s+\S)")


def _fa_chapter_number(s: str) -> int | None:
    """Return a Persian/Arabic chapter number (1–99 digits / word ordinal) or None."""
    m = _FA_LABEL_REST.match(s)
    if not m:
        return None
    rest = m.group(1)
    dm = _FA_DIGIT_HEAD.match(rest)
    if dm:
        n = int(dm.group(1))
        if 1 <= n <= 99 and _FA_DIGIT_TAIL.match(dm.group(2)) is not None:
            return n
        return None
    rest = rest.translate(_AR_FOLD)
    for key in _FA_ORDINAL_KEYS:
        if not rest.startswith(key):
            continue
        tail = rest[len(key):]
        # Short 1–10 ordinals need a separator; teens/compounds may be PDF-glued.
        if key in _FA_ONES_SET and _FA_SHORT_ORDINAL_TAIL.match(tail) is None:
            return None
        return _FA_ORDINALS[key]
    return None


# Table-of-contents header lines across common languages. Anchored to a whole
# line (^\s*X\s*$) so an inline "the contents of this chapter" never matches.
_TOC_HEADERS = (
    "table of contents", "contents", "índice", "sumário",   # EN / ES / PT
    "sumario",                                              # PT (no accent — OCR / accent-stripped, like indice below)
    "table des matières",                                   # French
    "inhaltsverzeichnis",                                   # German
    "indice", "sommario",                                   # Italian (no accent — distinct from índice above)
    "inhoudsopgave",                                        # Dutch
)
_TOC_CJK_PATTERN = r"目[ \t\u3000]*(?:录|錄|次)"
_TOC_PATTERN = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:"
    + "|".join([*(re.escape(h) for h in _TOC_HEADERS), _TOC_CJK_PATTERN])
    + r")\s*$",
    re.IGNORECASE | re.MULTILINE,
)

# Structural extraction sees every heading at the selected depth, including
# the book's framing sections. These whole-title guards remove only conventional
# front/back matter; instructional titles such as "Indexing Strategies" and
# "Glossary of Terms" must remain chapters.
_FRONT_MATTER_HEADERS = (
    "cover",
    "preface",
    "foreword",
    "acknowledgements",
    "acknowledgments",
    "dedication",
    "copyright",
    "epigraph",
    "prologue",
)
_BACK_MATTER_HEADERS = (
    "bibliography",
    "references",
    "works cited",
    "further reading",
    "index",
    "glossary",
    "notes",
    "endnotes",
    "footnotes",
    "colophon",
    "about the author",
    "about the authors",
)
_NON_CHAPTER_HEADERS = frozenset((*_FRONT_MATTER_HEADERS, *_BACK_MATTER_HEADERS))
_NON_CHAPTER_PREFIX = re.compile(r"^(?:appendix|appendices)\b", re.IGNORECASE)


def _is_non_chapter_section(title: str) -> bool:
    """Return whether *title* is conventional book framing, not a chapter."""
    normalized = title.strip()
    return (
        normalized.casefold() in _NON_CHAPTER_HEADERS
        or bool(_TOC_PATTERN.fullmatch(normalized))
        or bool(_NON_CHAPTER_PREFIX.match(normalized))
        or bool(_PART_HEADER.match(normalized))
    )


# ATX-style heading: "# Title", "## Section", AsciiDoc "= Title", "== Section".
# The required space after the marker distinguishes an AsciiDoc "== X" from a
# reStructuredText underline "=====" (no space) — the latter is intentionally
# ignored (RST underline headings are out of scope).
_ATX_HEADING = re.compile(r"^(#{1,6}|={1,6})\s+(.+?)\s*#*$")
# Setext/RST underline: a full line of "=" (level 1) or "-" (level 2), length
# >= 2. Marks the line directly above it as a heading title.
_SETEXT_UNDERLINE = re.compile(r"^(={2,}|-{2,})$")


# Opening or closing line of a fenced code block: three or more backticks or
# tildes. The captured marker lets the closer be matched to its opener.
_CODE_FENCE = re.compile(r"^(`{3,}|~{3,})")


def _closed_fence_line_numbers(lines: list[str]) -> set[int]:
    """Line indices inside a fenced code block that is actually CLOSED.

    A fence that never closes is treated as ordinary text rather than swallowing
    everything after it. Extraction routinely loses a closing fence, and a book
    about Markdown can simply contain a stray one — and the old live-toggling
    scan then dropped every heading from that point to the end of the document.
    Counting a handful of code lines as prose is a far cheaper mistake than
    losing most of a book's structure.

    Per CommonMark, a closer must use the same character, be at least as long
    as its opener, and have no trailing info string. A longer fence can then
    safely contain examples of shorter fences without exposing sample headings.
    """
    inside: set[int] = set()
    opener: tuple[str, int] | None = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        match = _CODE_FENCE.match(stripped)
        if not match:
            continue
        marker = match.group(1)
        if opener is None:
            opener = (marker, index)
        elif (
            marker[0] == opener[0][0]
            and len(marker) >= len(opener[0])
            and not stripped[match.end():]
        ):
            # Include both fence marker lines themselves.
            inside.update(range(opener[1], index + 1))
            opener = None
    return inside


# A numbered heading is a chapter when the numbering is systematic AND the
# sections carry a chapter's worth of text. Both are required, because neither
# separates the two shapes alone: a three-step tutorial is also systematic and
# also ascends from 1, while a single long section is not a numbering scheme.
# Measured medians of body text per section: tutorial steps ~20 chars, doc
# sections ~500, paper sections ~2,000, real book chapters ~5,000. The floor
# sits an order of magnitude below the smallest real chapter seen and an order
# above the largest tutorial step.
_MIN_NUMBERED_TITLES = 3
_MIN_NUMBERED_BODY_CHARS = 200


def _numbered_titles_are_structural(
    entries: list[tuple[str, int, str]], heading_lines: list[int], lines: list[str]
) -> bool:
    """Decide whether digit-led titles at one depth are chapters or list items.

    Deliberately not based on the numbers themselves. An ascending run starting
    at 1 describes "Step 1 / Step 2 / Step 3" as accurately as it describes a
    paper's sections, and requiring the run to be unbroken would throw away a
    whole book when extraction drops one heading, a chapter list that starts at
    0, or a multi-source corpus where the numbering restarts.
    """
    if len(entries) < _MIN_NUMBERED_TITLES:
        return False
    ordered = sorted(heading_lines)
    bodies = []
    for _, index, _ in entries:
        after = [ln for ln in ordered if ln > index]
        end = after[0] if after else len(lines)
        bodies.append(sum(len(ln) for ln in lines[index + 1:end]))
    return statistics.median(bodies) >= _MIN_NUMBERED_BODY_CHARS


def _structural_chapter_headings(text: str) -> list[str]:
    """Return chapter-like structural headings in Markdown/AsciiDoc/RST sources.

    Recognizes ATX headings ("# Title", "== Section") and setext/RST underline
    headings (a title line directly above a row of "=" or "-"). Groups distinct
    (case-normalized) titles by depth and returns the count at the shallowest
    depth with >= 2 distinct titles — this selects the real chapter level in the
    common "# Book Title / ## Chapter" layout where the top level appears once.

    Guards against false positives: headings inside fenced code blocks are
    skipped; an ATX title starting with a bare digit ("## 5 Setup") or made only
    of punctuation ("=====" table borders) is rejected; a setext underline counts
    only when it sits directly under a non-blank title line at least as long as
    the underline (so thematic breaks, table borders, and front-matter "---" do
    not match).
    """
    lines = text.splitlines()
    # Map normalized titles to their original representation. Dict insertion
    # order makes the returned sample match the source order while preserving
    # the previous case-insensitive de-duplication behavior.
    levels: dict[int, dict[str, str]] = {}
    # Digit-led titles are held back and judged per depth at the end (see
    # _numbered_titles_are_structural): "## 1. Introduction" and "## 5 Setup"
    # are the same string shape, so the line alone cannot decide.
    numbered: dict[int, list[tuple[str, int, str]]] = {}
    heading_lines: list[int] = []
    fenced = _closed_fence_line_numbers(lines)
    prev = ""  # previous non-fence line (stripped); a setext title candidate
    for index, line in enumerate(lines):
        if index in fenced:
            prev = ""
            continue
        s = line.strip()
        # Setext/RST underline: "=" (level 1) or "-" (level 2) directly under a
        # title line at least as long as the underline.
        if (
            _SETEXT_UNDERLINE.match(s)
            and prev
            and not _SETEXT_UNDERLINE.match(prev)
            and len(s) >= len(prev)
            # A title made only of punctuation is never a chapter. Two thematic
            # breaks in a row ("***" over "---"), an ASCII box rule, a row of
            # dots, or a table border sitting above an underline all reach this
            # point. The ATX branch below already rejects them with the same
            # test; the setext branch had no equivalent, so the identical string
            # counted as a heading here and not there.
            and re.search(r"\w", prev)
        ):
            depth = 1 if s[0] == "=" else 2
            heading_lines.append(index)
            if not _is_non_chapter_section(prev):
                levels.setdefault(depth, {}).setdefault(prev.casefold(), prev)
            prev = ""
            continue
        # ATX heading ("# Title", "== Section").
        m = _ATX_HEADING.match(s)
        if m:
            title = m.group(2).strip().lower()
            depth = len(m.group(1))
            # Reject empty and all-punctuation ("=====" table-border) titles.
            if title and re.search(r"\w", title):
                heading_lines.append(index)
                if not _is_non_chapter_section(title):
                    if title[0].isdigit():
                        numbered.setdefault(depth, []).append((title, index, s))
                    else:
                        levels.setdefault(depth, {}).setdefault(title, s)
            # An ATX heading line is not a setext title for the next line.
            prev = ""
            continue
        prev = s
    for depth, entries in numbered.items():
        if _numbered_titles_are_structural(entries, heading_lines, lines):
            level = levels.setdefault(depth, {})
            for title, _, sample in entries:
                level.setdefault(title, sample)
    if not levels:
        return []
    for depth in sorted(levels):
        if len(levels[depth]) >= 2:
            return list(levels[depth].values())
    # No level has >= 2 distinct headings: a thin doc (e.g. one heading per
    # level). Count them all — this path runs only as a fallback when numeric
    # chapter detection already found zero, so it cannot inflate real books.
    return [
        title
        for depth in sorted(levels)
        for title in levels[depth].values()
    ]


def _structural_chapter_count(text: str) -> int:
    """Count chapter-like structural headings in Markdown/AsciiDoc/RST sources."""
    return len(_structural_chapter_headings(text))


def _cn_numeral_to_int(s: str) -> int | None:
    """Parse a Chinese (or ASCII-digit) chapter numeral into an int (1..999)."""
    if s.isdigit():
        n = int(s)
        return n if 1 <= n <= 999 else None
    section = current = 0
    for ch in s:
        if ch in _CN_NUM_VALUES:
            current = _CN_NUM_VALUES[ch]
        elif ch in _CN_NUM_UNITS:
            section += (current or 1) * _CN_NUM_UNITS[ch]
            current = 0
        else:
            return None
    total = section + current
    return total if 1 <= total <= 999 else None


def _int_to_roman(n: int) -> str:
    table = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"),
             (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"),
             (5, "V"), (4, "IV"), (1, "I")]
    out = []
    for val, sym in table:
        while n >= val:
            out.append(sym)
            n -= val
    return "".join(out)


def _roman_to_int(s: str) -> int | None:
    """Convert a Roman numeral to int, returning None if it isn't canonical."""
    s = s.upper()
    total = prev = 0
    for ch in reversed(s):
        v = _ROMAN_VALUES.get(ch)
        if v is None:
            return None
        total += -v if v < prev else v
        prev = max(prev, v)
    if total == 0 or total > 200:
        return None
    # Reject non-canonical forms ("IIII", "VV") by round-tripping.
    return total if _int_to_roman(total) == s else None


def _is_prose_period_tail(tail: str, prev_line: str | None) -> bool:
    """True when a period tail is a wrapped sentence, not a title.

    The context decides first: a line that stands on its own (nothing above it,
    or the line above ends a sentence) keeps its heading. When the paragraph
    continues into the line, the tail must read like a title — a bare
    "Chapter 6." and a clause of more than `_TITLE_TAIL_MAX_WORDS` words are the
    sentence that wrapped. (Issue #237)
    """
    if not _PERIOD_TAIL.match(tail):
        return False
    if not prev_line or _SENTENCE_END.search(prev_line):
        return False
    words = _TAIL_WORD.findall(tail)
    return not words or len(words) > _TITLE_TAIL_MAX_WORDS


def _match_chapter_number(
    line: str, prev_line: str | None = None, heading_marked: bool = False
) -> int | None:
    """Return the chapter number if the line is a genuine chapter heading,
    with no Markdown/AsciiDoc heading prefix (the caller strips it first).

    `prev_line` is the line directly above (None when it is blank or inside a
    fenced block); it is consulted only for a bare period tail. `heading_marked`
    says the line carried an explicit "#"/"==" prefix before it was stripped —
    an explicit heading is trusted as it stands, so "## Chapter 4. References
    are indicated by the `&` symbol…" keeps counting, including a sentence-case
    title such as "## Chapter 1 title". The same lowercase tail on a bare line
    stays prose. (Issue #237)
    """
    # Normalize Kangxi-radical numerals (⼀⼆⼋⼗) to ideographs so Chinese
    # ebooks that encode chapter numbers in the U+2F00 block are detected.
    s = line.strip().translate(_KANGXI_NUMERAL_TRANS)

    if len(s) > 80:
        return None

    # Plain numbered chapter headings used by many technical books,
    # e.g. "1  Introduction" or "12  Advanced Topics".
    #
    # Require at least two spaces after the chapter number. This avoids
    # treating ordinary numbered list items such as "1. Item" as chapters.
    #
    # A unified-diff hunk line starts with exactly that shape
    # ("1  + use crate::trpl::StreamExt;", "12  - use std::io::prelude::*;").
    # Its first non-space character is the diff marker, which no chapter title
    # starts with, so the marker decides. Fenced blocks are skipped by the
    # caller; this covers code that arrives without fences. (Issue #237)
    plain = re.match(r"^([1-9]\d{0,2})\s{2,}(\S)", s)
    if plain and plain.group(2) not in "+-":
        return int(plain.group(1))

    m = _EXPLICIT_CHAPTER.match(s)
    if m and (
        _HEADING_TAIL.match(m.group("rest"))
        or (heading_marked and _MARKED_LOWER_TITLE.match(m.group("rest")))
    ):
        if not heading_marked and _is_prose_period_tail(m.group("rest"), prev_line):
            return None
        if m.group(1):
            return int(m.group(1))
        return _roman_to_int(m.group("roman").upper())

    rm = _ROMAN_HEAD.match(s) or _LC_MD_ROMAN.match(s)
    if rm:
        return _roman_to_int(rm.group(1))

    cm = _CN_CHAPTER.match(s) or _MD_CN_HEADING.match(s)
    if cm:
        return _cn_numeral_to_int(cm.group(1))

    tm = _TH_CHAPTER.match(s)
    if tm:
        return int(tm.group(1).translate(_TH_DIGIT_MAP))

    hm = _HI_CHAPTER.match(s)
    if hm:
        return int(hm.group(1).translate(_HI_DIGIT_MAP))

    bm = _BN_CHAPTER.match(s)
    if bm:
        return int(bm.group(1).translate(_BN_DIGIT_MAP))
    orm = _OR_CHAPTER.match(s)
    if orm:
        return int(orm.group(1).translate(_OR_DIGIT_MAP))
    tam = _TA_CHAPTER.match(s)
    if tam:
        return int(tam.group(1).translate(_TA_DIGIT_MAP))
    sim = _SI_CHAPTER.match(s)
    if sim:
        return int(sim.group(1).translate(_SI_DIGIT_MAP))
    tem = _TE_CHAPTER.match(s)
    if tem:
        return int(tem.group(1).translate(_TE_DIGIT_MAP))
    knm = _KN_CHAPTER.match(s)
    if knm:
        return int(knm.group(1).translate(_KN_DIGIT_MAP))
    mlm = _ML_CHAPTER.match(s)
    if mlm:
        return int(mlm.group(1).translate(_ML_DIGIT_MAP))
    gum = _GU_CHAPTER.match(s)
    if gum:
        return int(gum.group(1).translate(_GU_DIGIT_MAP))
    pam = _PA_CHAPTER.match(s)
    if pam:
        return int(pam.group(1).translate(_PA_DIGIT_MAP))
    rum = _RU_CHAPTER.match(s)
    if rum:
        return int(rum.group(1))
    elm = _EL_CHAPTER.match(s)
    if elm:
        return int(elm.group(1))
    hem = _HE_CHAPTER.match(s)
    if hem:
        return int(hem.group(1))
    hym = _HY_CHAPTER.match(s)
    if hym:
        return int(hym.group(1))
    kam = _KA_CHAPTER.match(s)
    if kam:
        return int(kam.group(1))

    km = _KO_CHAPTER.match(s)
    if km:
        return int(km.group(1))

    fa = _fa_chapter_number(s)
    if fa is not None:
        return fa

    return None


def _chapter_number(line: str, prev_line: str | None = None) -> int | None:
    """Return the chapter number if the line is a genuine chapter heading.

    `prev_line` is the line directly above (None when it is blank or inside a
    fenced block); see `_match_chapter_number` for how it is used.

    Handles Arabic ("Chapter 5", "Capítulo 5: ..."), Roman-numeral
    ("I: Loomings", "## i. introduction", "II. The Carpet-Bag"),
    Chinese ("第三章 …", "## 一 · …", "## 第一讲"), Thai ("บทที่ 3",
    "## บทที่ ๑"), Hindi ("अध्याय 1", "अध्याय १", "## अध्याय 2"),
    Bengali ("অধ্যায় 1", "অধ্যায় ১", "## অধ্যায় 2"),
    Odia ("ଅଧ୍ୟାୟ 1", "ଅଧ୍ୟାୟ ୧", "## ଅଧ୍ୟାୟ 2"),
    Tamil ("அத்தியாயம் 1", "அத்தியாயம் ௧", "## அத்தியாயம் 2"),
    Sinhala ("පරිච්ඡේදය 1", "අධ්‍යාය ෨", "## පරිච්ඡේදය 2"),
    Telugu ("అధ్యాయము 1", "అధ్యాయం ౧", "## అధ్యాయం 2"),
    Kannada ("ಅಧ್ಯಾಯ 1", "ಅಧ್ಯಾಯ ೧", "## ಅಧ್ಯಾಯ 2"),
    Malayalam ("അധ്യായം 1", "അധ്യായം ൧", "## അദ്ധ്യായം 2"),
    Gujarati ("પ્રકરણ 1", "અધ્યાય ૧", "## પ્રકરણ 2"),
    Punjabi ("ਕਾਂਡ 1", "ਅਧਿਆਇ ੧", "## ਕਾਂਡ 2"),
    Russian ("Глава 1", "ГЛАВА 12", "## Глава 2"),
    Greek ("Κεφάλαιο 1", "ΚΕΦΑΛΑΙΟ 12", "## Κεφάλαιο 2"),
    Hebrew ("פרק 1", "פרק 12", "## פרק 2"),
    Armenian ("Գլուխ 1", "ԳԼՈՒԽ 12", "## Գլուխ 2"),
    Georgian ("თავი 1", "ᲗᲐᲕᲘ 12", "## თავი 2"),
    Korean ("제1장 총칙", "## 제4장 근로시간과 휴식"), and
    Persian ("فصل ۱", "فصل اول", "فصل بیست و یکم", "بخش ۲: مفاهیم",
    "## فصل ۱: مقدمه", PDF-glued "فصل سی و چهارمخداحافظ…"),
    Arabic ("الفصل ١", "الفصل الأول", "الباب الثالث", "باب ٢") heading styles — each
    optionally preceded by a Markdown/AsciiDoc heading marker
    ("## Chapter 1" is a chapter heading just like "Chapter 1").
    """
    match = _match_chapter_number(line, prev_line)
    if match is not None:
        return match
    # Second pass: a Markdown/AsciiDoc heading prefix ("## Chapter 1",
    # "== Section") hides the heading from the matchers above — the CJK
    # matchers tolerate the prefix inline but the Latin/Thai/Korean ones anchor
    # on the line start. Strip the prefix and retry so --mode technical
    # (Docling emits headings as Markdown) detects the same chapters as
    # plain-text extraction. (Issue #91)
    #
    # No previous line is passed and the line is marked as heading-marked: an
    # explicit "#"/"==" prefix is a structural claim, so a period tail there
    # ("## Chapter 6. Enums", "## Chapter 4. References are indicated by…") is
    # trusted as written.
    s = line.strip()
    md = _MD_HEADING_PREFIX.match(s)
    if md:
        return _match_chapter_number(s[md.end():], heading_marked=True)
    return None


def _line_title_text(line: str) -> str:
    """Normalize a source line to its heading title, if any."""
    stripped = line.strip()
    match = _ATX_HEADING.match(stripped)
    return match.group(2).strip() if match else stripped


_TOC_LEADER = re.compile(r"\.{3,}")
_PAGE_CHAPTER_HEADER = re.compile(r"^\d+\s*\|\s*Chapter\s+\d", re.IGNORECASE)
_CHAPTER_MARKER = re.compile(r"^\s*CHAPTER\s+\d+\s*$", re.IGNORECASE)
_OUTLINE_CHAPTER_PREFIX = re.compile(r"^chapter\s+\d+[.:]?\s*", re.IGNORECASE)


def _outline_bare_title(outline_title: str) -> str:
    return _OUTLINE_CHAPTER_PREFIX.sub("", outline_title.strip(), count=1).strip()


def _normalized_heading(line: str) -> str:
    return _line_title_text(line).strip().rstrip(".").casefold()


def _is_disqualified_chapter_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if _PAGE_CHAPTER_HEADER.match(stripped):
        return True
    if _TOC_LEADER.search(stripped):
        return True
    return False


def _chapter_start_at(lines: list[str], title_line: int) -> int:
    if title_line > 0 and _CHAPTER_MARKER.match(lines[title_line - 1].strip()):
        return title_line - 1
    return title_line


def _line_matches_outline_title(lines: list[str], index: int, outline_title: str) -> int | None:
    """Return the 0-based start line if *outline_title* begins at *index*, else None."""
    if _is_disqualified_chapter_line(lines[index]):
        return None
    bare = _outline_bare_title(outline_title)
    full_cf = outline_title.strip().casefold()
    bare_cf = bare.casefold()
    line = lines[index].strip()
    heading_cf = _normalized_heading(lines[index])

    if heading_cf == bare_cf or heading_cf == full_cf or line.casefold() == bare_cf:
        return _chapter_start_at(lines, index)

    if index + 1 < len(lines) and not _is_disqualified_chapter_line(lines[index + 1]):
        combined = f"{line} {lines[index + 1].strip()}".casefold()
        if combined == bare_cf or combined == full_cf:
            return _chapter_start_at(lines, index)

    if _CHAPTER_MARKER.match(line):
        for look in range(index + 1, min(index + 4, len(lines))):
            if _is_disqualified_chapter_line(lines[look]):
                continue
            if _normalized_heading(lines[look]) == bare_cf:
                return index
            if look + 1 < len(lines) and not _is_disqualified_chapter_line(lines[look + 1]):
                pair = f"{lines[look].strip()} {lines[look + 1].strip()}".casefold()
                if pair == bare_cf:
                    return index
                # Long display titles can wrap onto a third line.
                if look + 2 < len(lines) and not _is_disqualified_chapter_line(lines[look + 2]):
                    triple = f"{pair} {lines[look + 2].strip().casefold()}"
                    if triple == bare_cf:
                        return index

    # Letter-spaced headings: expanded character spacing in the source document
    # makes pdftotext emit "C h ư ơn g 2 1  T i ê u ..." with irregular gaps,
    # often wrapped onto a second line. Compare with all whitespace removed;
    # exact equality still rejects ToC lines (leader + page number) and a
    # shorter chapter number ("Chương 2" vs "C h ư ơn g 2 1 ...").
    if not _looks_letter_spaced(line):
        return None
    full_sq = "".join(full_cf.split())
    line_sq = "".join(line.casefold().split())
    if line_sq == full_sq:
        return _chapter_start_at(lines, index)
    if (
        index + 1 < len(lines)
        and not _is_disqualified_chapter_line(lines[index + 1])
        and line_sq + "".join(lines[index + 1].casefold().split()) == full_sq
    ):
        return _chapter_start_at(lines, index)
    return None


def _looks_letter_spaced(line: str) -> bool:
    """True when many tokens are single characters ("C h ư ơn g 2 1 ...")."""
    tokens = line.split()
    singles = sum(1 for token in tokens if len(token) == 1)
    return singles >= 3 and singles * 10 >= len(tokens) * 3


def _find_outline_chapter_start(lines: list[str], title: str, start: int) -> int | None:
    """0-based line index where the outline chapter begins in extracted text."""
    for index in range(start, len(lines)):
        found = _line_matches_outline_title(lines, index, title)
        if found is not None:
            return found
    return None


def _is_isolated_heading_line(lines: list[str], index: int) -> bool:
    if not lines[index].strip():
        return False
    prev_blank = index == 0 or not lines[index - 1].strip()
    next_blank = index + 1 >= len(lines) or not lines[index + 1].strip()
    return prev_blank and next_blank


def _is_chapter_content_boundary(
    lines: list[str], index: int, range_end_titles: frozenset[str]
) -> bool:
    """True when a book- or part-level framing heading ends the chapter body."""
    stripped = lines[index].strip()
    if not stripped or _PAGE_CHAPTER_HEADER.match(stripped):
        return False
    heading_cf = _normalized_heading(lines[index])
    # A line starting lowercase is a wrapped prose continuation ("contents."),
    # not a front/end-matter heading such as "Contents" or "Index".
    if heading_cf in range_end_titles and not stripped[0].islower():
        return True
    title = _line_title_text(lines[index])
    if _PART_HEADER.match(title) or _NON_CHAPTER_PREFIX.match(title):
        return _is_isolated_heading_line(lines, index)
    return False


def _first_chapter_boundary(
    lines: list[str], start: int, limit: int, range_end_titles: frozenset[str]
) -> int:
    """Earliest line in [start, limit) that ends the preceding chapter body."""
    for index in range(start, limit):
        if _is_chapter_content_boundary(lines, index, range_end_titles):
            return index
    return limit


def _range_end_title_keys(titles: list[str]) -> frozenset[str]:
    return frozenset(_normalized_heading(title) for title in titles if title.strip())


def _ground_check_lines(text: str) -> list[str]:
    """Lines of *text* numbered the way tools/ground_check.py numbers them.

    ground_check splits the source on form feeds and counts each page's lines
    with splitlines(). splitlines() on the whole text would also break at every
    form feed, adding a blank line per PDF page break and shifting every later
    chapter range past the pages ground_check assigns to it. (Issue #425)
    """
    return [line for page in text.split("\f") for line in page.splitlines()]


def chapter_line_ranges(
    text: str,
    chapter_titles: list[str],
    *,
    range_end_titles: list[str] | None = None,
) -> list[dict[str, int | str]]:
    """1-based inclusive line ranges for outline chapters in *text*."""
    lines = _ground_check_lines(text)
    end_keys = _range_end_title_keys(range_end_titles or [])
    starts: list[tuple[str, int]] = []
    cursor = 0
    for title in chapter_titles:
        line_index = _find_outline_chapter_start(lines, title, cursor)
        if line_index is None:
            print(
                f"WARNING: chapter not found in extracted text: {title!r}",
                file=sys.stderr,
            )
            continue
        starts.append((title, line_index))
        cursor = line_index + 1
    if not starts:
        return []

    # Bare contents rows can match every heading, before or after the body.
    # Prefer the widest complete sequence, keeping the first on ties. A
    # partial initial match retains its existing ranges and warnings.
    if len(starts) == len(chapter_titles) and len(starts) > 1:
        while cursor < len(lines):
            candidate = []
            for title in chapter_titles:
                line_index = _find_outline_chapter_start(lines, title, cursor)
                # A split heading can point back to the preceding marker.
                if line_index is None or line_index < cursor:
                    break
                candidate.append((title, line_index))
                cursor = line_index + 1
            if len(candidate) < len(starts):
                break
            if candidate[-1][1] - candidate[0][1] > starts[-1][1] - starts[0][1]:
                starts = candidate

    ranges: list[dict[str, int | str]] = []
    for index, (title, start_line) in enumerate(starts):
        next_start = starts[index + 1][1] if index + 1 < len(starts) else len(lines)
        end_exclusive = _first_chapter_boundary(
            lines, start_line + 1, next_start, end_keys
        )
        ranges.append(
            {
                "title": title,
                "start_line": start_line + 1,
                "end_line": end_exclusive,
            }
        )
    return ranges


_PLAIN_NUMERIC_HEADING_PREFIX = re.compile(r"^[1-9]\d{0,2}\s{2,}(?P<title>.+)$")


def _repeated_numeric_heading_titles(numeric_titles: dict[int, str]) -> list[str]:
    """Return display titles shared by three or more distinct numeric headings.

    Used as a second line of defence when page-numbered running headers survive
    extraction (e.g. non-edge headers or plain-text inputs) and get mistaken
    for chapters by the numeric detector. Bare numbered headings such as
    ``"Chapter 1"`` / ``"Chapter 2"`` have no trailing title and are ignored.
    """
    by_norm: dict[str, tuple[str, set[int]]] = {}
    for num, heading in numeric_titles.items():
        cleaned = _MD_HEADING_PREFIX.sub("", heading.strip()).strip()
        remainder = ""
        plain = _PLAIN_NUMERIC_HEADING_PREFIX.match(cleaned)
        if plain:
            remainder = plain.group("title").strip()
        else:
            explicit = _EXPLICIT_CHAPTER.match(cleaned)
            if explicit:
                remainder = re.sub(r"^[\s.:—–-]+", "", explicit.group("rest")).strip()
        if not remainder or not any(ch.isalpha() for ch in remainder):
            continue
        norm = " ".join(remainder.split()).casefold()
        display, nums = by_norm.setdefault(norm, (remainder, set()))
        nums.add(num)
    return [display for display, nums in by_norm.values() if len(nums) >= 3]


def detect_structure(text: str) -> dict:
    """Detect chapter count and table of contents presence.

    Scans the whole text (not just the head) and counts DISTINCT chapter numbers
    from explicit "Chapter N"/"Capítulo N" headings, rejecting prose
    cross-references and numbered list items. Counting distinct numbers means a
    ToC entry and its body heading are not double-counted.

    Lines inside closed code fences are skipped, the same guard
    `_structural_chapter_count()` uses: a sample holding a diff
    ("1  + use crate::trpl::StreamExt;") otherwise matched the numeric scan and
    the count built from code lines won over the structural count. A period
    tail is judged against the line above it so a wrapped cross-reference
    ("...as we cover in / Chapter 6. Closures create types...") is not counted
    while a heading on its own line still is. (Issue #237)
    """
    lines = text.splitlines()
    fenced = _closed_fence_line_numbers(lines)

    headings = []
    numbers = set()
    part_headings = []
    part_numbers = set()
    # Last heading seen per chapter number, keyed in first-seen order. A book
    # whose ToC and body both carry "Chapter 1. Title" produces two entries in
    # `headings`; the later one is the body heading, and it is the clean title
    # (a ToC row keeps its leader and page number, which `chapter_line_ranges`
    # cannot match because `_is_disqualified_chapter_line` rejects leader rows).
    numeric_titles: dict[int, str] = {}
    part_titles: dict[int, str] = {}
    prev = ""  # previous non-blank line; cleared by blanks and fences
    for index, line in enumerate(lines):
        if index in fenced:
            prev = ""
            continue
        s = line.strip()
        if not s:
            prev = ""
            continue
        num = _chapter_number(line, prev)
        if num is not None:
            title = _MD_HEADING_PREFIX.sub("", s)
            if _PART_HEADER.match(title):
                part_numbers.add(num)
                part_headings.append(s)
                part_titles[num] = s
            else:
                numbers.add(num)
                headings.append(s)
                numeric_titles[num] = s
        prev = s
    numeric_count = len(numbers)
    # Fall back to structural (Markdown/AsciiDoc) headings only when no numeric
    # "Chapter N" headings were found, so books with real chapters are unaffected.
    #
    # Which branch answered is reported alongside the count. The two disagree
    # often, and a wrong count is not visible in the output it produces: it
    # becomes the plan in Step 3 and the chapter files of the generated skill.
    # Every parser in this project already announces which method it used
    # ("Trying python-docx... OK"); this decision had the same shape and was
    # the only silent one.
    structural_headings_for_titles: list[str] = []
    if numeric_count >= 2:
        chapters_detected = numeric_count
        chapters_method = "numeric"
        chapter_headings_sample = headings[:10]
    else:
        # A single stray number (e.g. a Roman numeral inside an example paper
        # reproduced in the book, or a lone "Part 1") is not enough to suppress
        # the structural (Markdown/AsciiDoc) heading count, so course-style
        # books with "### Unit N" headings still get counted via max().
        structural_headings = _structural_chapter_headings(text)
        structural_headings_for_titles = structural_headings
        structural_count = len(structural_headings)
        # Parts group chapters and must not win the numeric branch ahead of
        # the structural chapters inside them. Retain the old Part-only
        # fallback when the extraction contains no other chapter evidence.
        if not numeric_count and not structural_count:
            numeric_count = len(part_numbers)
            headings = part_headings
            numeric_titles = part_titles
        chapters_detected = max(numeric_count, structural_count)
        chapters_method = (
            "structural" if structural_count > numeric_count
            else "numeric" if numeric_count
            else "none"
        )
        chapter_headings_sample = (
            structural_headings[:10]
            if chapters_method == "structural"
            else headings[:10]
        )

    # Look for ToC indicators in the first ~30k chars (multilingual; see _TOC_PATTERN)
    has_toc = bool(_TOC_PATTERN.search(text[:30000]))

    # The full title list (not the 10-item sample) is what `chapter_line_ranges`
    # needs. Only the outline path used to publish it, so numeric/structural
    # detection produced no `chapter_ranges` at all and Step 7 of SKILL.md fell
    # back to grepping, which lands on ToC rows. (Issue #348)
    chapter_titles = (
        structural_headings_for_titles
        if chapters_method == "structural"
        else list(numeric_titles.values()) if chapters_method == "numeric"
        else []
    )

    repeated_titles = (
        _repeated_numeric_heading_titles(numeric_titles)
        if chapters_method == "numeric"
        else []
    )
    unreliable_fields: dict[str, object] = {}
    if repeated_titles:
        sample_names = ", ".join(repr(t) for t in repeated_titles[:3])
        unreliable_fields = {
            "chapter_map_unreliable": True,
            "chapter_detection_warning": (
                f"Repeated numbered heading title(s) ({sample_names}) appeared with "
                "3+ distinct numbers — likely running headers. Chapter ranges were "
                "suppressed; verify contents and chapter boundaries manually."
            ),
        }

    return {
        "chapters_detected": chapters_detected,
        "chapters_method": chapters_method,
        "chapter_headings_sample": chapter_headings_sample,
        "has_toc": has_toc,
        **({"chapter_titles": chapter_titles} if chapter_titles else {}),
        **unreliable_fields,
    }


def apply_pdf_outline(structure: dict, pdf_path: str) -> dict:
    """Prefer the PDF's embedded outline over the text heuristics.

    The text scan treats any short line starting with a number and two spaces
    ("1  Introduction") as a chapter heading, so page-layout lines such as
    numbered figure/listing captions and ToC rows inflate a technical book to
    hundreds of "chapters". A publisher outline is authoritative; the
    heuristics remain the fallback when the PDF has none.
    """
    titles = [t for t in pdf_outline_titles(pdf_path) if not _is_non_chapter_section(t)]
    if len(titles) < 2:
        return structure
    all_titles = pdf_outline_all_titles(pdf_path)
    range_end_titles = [t for t in all_titles if _is_non_chapter_section(t)]
    cleaned_structure = {
        k: v
        for k, v in structure.items()
        if k not in ("chapter_map_unreliable", "chapter_detection_warning")
    }
    return {
        **cleaned_structure,
        "chapters_detected": len(titles),
        "chapters_method": "outline",
        "chapter_headings_sample": titles[:10],
        "chapter_titles": titles,
        "chapter_range_end_titles": range_end_titles,
    }


def parse_arguments(argv: list[str]) -> tuple[list[str], str, str]:
    """Parse argv into (input_paths, extraction_mode, install_mode)."""
    input_paths = []
    extraction_mode = "text"
    
    args = argv[1:]
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--mode":
            if i + 1 < len(args):
                extraction_mode = args[i+1].lower()
                i += 2
            else:
                i += 1
        elif arg == "--install-missing":
            if i + 1 < len(args) and not args[i+1].startswith("--"):
                i += 2
            else:
                i += 1
        elif arg == "--no-install-missing":
            i += 1
        elif arg == "--pdf-page-sidecar":
            i += 1
        elif arg.startswith("-"):
            print(f"WARNING: Unknown flag '{arg}' — ignoring it.", file=sys.stderr)
            i += 1
        else:
            input_paths.append(arg)
            i += 1
            
    install_mode = normalize_install_mode(argv)
    if extraction_mode not in ("technical", "text"):
        extraction_mode = "text"
        
    return input_paths, extraction_mode, install_mode


def resolve_input_files(paths: list[str]) -> list[Path]:
    """Resolve paths including files, directories, and glob patterns to Path objects.

    User-given order is preserved for explicit file arguments.  Expanded
    results (directories, globs) are sorted deterministically so repeated
    runs produce the same output.

    A leading "~" is expanded here rather than relying on the shell: a glob has
    to be quoted to reach us unexpanded ("~/books/*.epub"), and quoting stops
    the shell expanding the tilde too. `glob.glob` and `Path` both treat "~" as
    a literal directory name, so without this the pattern silently matches
    nothing.
    """
    resolved = []
    for raw_path in paths:
        # Normalise "~" once, at the entry point, so both the glob branch and
        # the file/directory branch below see a real path.
        path_str = os.path.expanduser(raw_path)
        # Check if it has glob wildcards
        if not Path(path_str).exists() and any(
            char in path_str for char in ("*", "?", "[")
        ):
            glob_matches = glob.glob(path_str, recursive=True)
            # Sort expanded glob results deterministically
            expanded = []
            for match in glob_matches:
                p = Path(match)
                if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS:
                    expanded.append(p.resolve())
            expanded.sort(key=lambda x: str(x).lower())
            resolved.extend(expanded)
        else:
            p = Path(path_str)
            if p.is_dir():
                # Sort expanded directory results deterministically
                dir_files = []
                for root, _, files in os.walk(p):
                    for file in files:
                        file_path = Path(root) / file
                        if file_path.suffix.lower() in SUPPORTED_EXTENSIONS:
                            dir_files.append(file_path.resolve())
                dir_files.sort(key=lambda x: str(x).lower())
                resolved.extend(dir_files)
            else:
                # Keep even if it doesn't exist so the error check can report it
                resolved.append(p.resolve())

    # Deduplicate while preserving insertion order (user order for explicit files)
    seen = set()
    unique_paths = []
    for path in resolved:
        resolved_path = path.resolve() if path.exists() else path
        if resolved_path not in seen:
            seen.add(resolved_path)
            unique_paths.append(resolved_path)

    return unique_paths


def _sha256_file(path: str) -> str:
    """Streaming sha256 — constant memory for multi-GB sources."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def reuse_is_safe(current_inputs, metadata, current_mode):
    """Decide whether an interrupted run's extraction workdir is safe to resume.

    current_inputs: list of (path, fingerprint) — fingerprint is the sha256
    hexdigest of each file as it exists NOW, recomputed by the caller
    (hashlib.sha256(path.read_bytes()).hexdigest(); _sha256_file is available
    for streaming on large files). Size is deliberately NOT part of matching:
    metadata.json only records file_size_mb rounded to 2 decimals, so an
    exact-size comparison is unimplementable — the fingerprint subsumes size
    entirely.

    metadata: the recorded run's metadata dict (parsed metadata.json).
    current_mode: the extraction mode THIS run intends ("technical" or "text").

    Returns (ok, reason). ok=True only when ALL hold:
      - metadata["workdir"] exists and is a directory
      - metadata["extraction_mode"] == current_mode
      - the recorded sources match the current inputs one-to-one on
        filename AND sha256 — the recomputed fingerprints vs the recorded ones
    Anything else: (False, reason) — the caller must start a fresh
    extraction (or ask the user when unsure), never resume.
    """
    if not isinstance(metadata, dict):
        return False, "metadata.json unreadable or not an object"

    workdir = metadata.get("workdir")
    if not workdir or not os.path.isdir(workdir):
        return False, "workdir missing or unreadable"

    if metadata.get("extraction_mode") != current_mode:
        return False, (
            f"mode changed (recorded {metadata.get('extraction_mode')!r}, "
            f"current is {current_mode!r})"
        )

    recorded = metadata.get("sources") or []
    if len(recorded) != len(current_inputs):
        return False, "sources changed"

    current_pairs = [(Path(path).name, fingerprint) for path, fingerprint in current_inputs]
    current_by_name = {}
    for filename, fingerprint in current_pairs:
        current_by_name.setdefault(filename, []).append(fingerprint)

    recorded_pairs = []

    for src in recorded:
        filename = src.get("filename")
        if filename not in current_by_name:
            return False, f"sources changed (recorded {filename!r} is not in this run)"
        recorded_hash = src.get("sha256")
        if not recorded_hash:
            return False, (
                f"no recorded fingerprint for {filename} — legacy metadata "
                "(recorded before fingerprints existed)"
            )
        recorded_pairs.append((filename, recorded_hash))

    if recorded_pairs != current_pairs:
        if Counter(recorded_pairs) == Counter(current_pairs):
            return False, "sources reordered"

        recorded_name_counts = Counter(filename for filename, _ in recorded_pairs)
        current_name_counts = Counter(filename for filename, _ in current_pairs)
        if all(count == 1 for count in recorded_name_counts.values()) and all(
            count == 1 for count in current_name_counts.values()
        ):
            for filename, recorded_hash in recorded_pairs:
                if recorded_hash != current_by_name[filename][0]:
                    return False, f"content changed for {filename}"
        return False, "sources changed"

    return True, "workdir intact and all sources match the current inputs"


def extract_single_file(input_path: Path, extraction_mode: str, install_mode: str) -> dict:
    """Extract text and metadata from a single file path."""
    input_str = str(input_path)

    if not input_path.exists():
        raise ExtractionError(f"File not found: {input_str}")

    ext = input_path.suffix.lower()
    document_format = ext.lstrip(".")
    
    # Sniff magic bytes if suffix is not supported.
    #
    # Every failure in this function has to surface as ExtractionError: the
    # batch loop in main() catches only that, and anything else aborts the whole
    # run — including the sources that would have extracted fine. An unreadable
    # or unopenable file is a per-source problem, so translate it here. (The
    # ZipFile branch below already does this for OSError.)
    if ext not in SUPPORTED_EXTENSIONS:
        try:
            with open(input_str, "rb") as f:
                header = f.read(8)
        except OSError as exc:
            raise ExtractionError(
                f"Could not read {input_path.name}: {exc.strerror or exc}"
            ) from exc
        if header[:4] == b"%PDF":
            ext = ".pdf"
            document_format = "pdf"
        elif header[:2] == b"PK":
            try:
                with zipfile.ZipFile(input_str) as zf:
                    names = set(zf.namelist())
                    if "mimetype" in names and zf.read("mimetype").startswith(b"application/epub"):
                        ext = ".epub"
                        document_format = "epub"
                    elif "word/document.xml" in names:
                        ext = ".docx"
                        document_format = "docx"
                    else:
                        raise ExtractionError(
                            f"Unsupported ZIP-based format '{input_path.name}'. Supported: {supported_formats_message()}"
                        )
            except (zipfile.BadZipFile, KeyError, OSError):
                raise ExtractionError(
                    f"Unsupported ZIP-based format '{input_path.name}'. Supported: {supported_formats_message()}"
                )
        else:
            raise ExtractionError(
                f"Unsupported format '{ext or '<none>'}'. Supported: {supported_formats_message()}"
            )
            
    prepare_dependencies(ext, extraction_mode, install_mode)
    
    if ext in CALIBRE_EBOOK_EXTENSIONS and not shutil.which("ebook-convert"):
        raise ExtractionError(
            "MOBI/AZW/AZW3 extraction requires Calibre's ebook-convert command. "
            "Install Calibre and ensure ebook-convert is on PATH, then rerun this command."
        )
        
    text = ""
    method = ""
    fallback_reason = None
    pages = 0
    pages_label = "sections"
    images_dropped = None
    
    if ext == ".epub":
        print(f"Extracting EPUB: {input_str}")
        if extraction_mode == "technical":
            fallback_reason = "format_not_supported_in_technical_mode"
            print(
                "WARNING: Technical mode is not supported for EPUB; "
                "using the EPUB text extraction chain. "
                "Layout-aware extraction was not used.",
                file=sys.stderr,
            )
        text = extract_with_ebooklib(input_str)
        if text and text.strip():
            method = "ebooklib"
        else:
            print("ebooklib not available")
            print("Trying stdlib zipfile parser...", end=" ", flush=True)
            text = extract_with_zipfile(input_str)
            if text and text.strip():
                print("OK")
                method = "zipfile"
            else:
                print("FAILED")
                raise ExtractionError(
                    "Could not extract text from EPUB.\n"
                    "Install ebooklib + beautifulsoup4 for best results:\n"
                    "  pip3 install ebooklib beautifulsoup4"
                )
        pages = count_epub_chapters(input_str)
        pages_label = "spine_items"
        images_dropped = report_dropped_images(
            input_path.name, count_epub_images(input_str)
        )
    elif ext == ".pdf":
        print(f"Extracting PDF: {input_str}")
        if looks_image_only(input_str):
            raise ExtractionError(
                f"{input_path.name} looks like a scanned (image-only) PDF: its first pages "
                "contain no extractable text, only images.\n"
                "Run OCR on it first, then retry:\n"
                "  ocrmypdf input.pdf output.pdf"
            )
        if extraction_mode == "technical":
            print("Mode: technical — using Docling (layout-aware)...")
            try:
                text = extract_with_docling(input_str)
            except Exception as exc:
                fallback_reason = "docling_failed"
                print(
                    f"WARNING: Docling failed ({type(exc).__name__}: {exc}); "
                    "using the PDF text fallback chain.",
                    file=sys.stderr,
                )
                text = None
            if text and text.strip():
                method = "docling"
                print("OK")
            else:
                if fallback_reason is None:
                    if text is None:
                        fallback_reason = "docling_unavailable"
                        detail = "Docling is unavailable"
                    else:
                        fallback_reason = "docling_empty"
                        detail = "Docling produced no text"
                    print(
                        f"WARNING: {detail}; using the PDF text fallback chain.",
                        file=sys.stderr,
                    )
                extraction_mode = "text"
                
        if extraction_mode == "text" or not text:
            print("Mode: text — using pdftotext...")
            print("Trying pdftotext...", end=" ", flush=True)
            text = extract_with_pdftotext(input_str)

            if text and text.strip():
                method = "pdftotext"
                print("OK")
            else:
                print("not available")
                print("Trying pypdf...", end=" ", flush=True)
                text = extract_with_pypdf(input_str)
                if text and text.strip():
                    method = "pypdf"
                    print("OK")
                else:
                    print("not available")
                    print("Trying pdfminer.six...", end=" ", flush=True)
                    text = extract_with_pdfminer(input_str)
                    if text and text.strip():
                        method = "pdfminer"
                        print("OK")
                    else:
                        print("FAILED")
                        raise ExtractionError(
                            "Could not extract text from PDF.\n"
                            "Install one of: poppler-utils (pdftotext), pypdf, or pdfminer.six\n"
                            "  sudo apt install poppler-utils\n"
                            "  pip3 install pypdf\n"
                            "  pip3 install pdfminer.six"
                        )

                        
        pages = count_pages(input_str)
        pages_label = "pages"
        images_dropped = report_dropped_images(
            input_path.name, count_pdf_images(input_str)
        )
    elif ext in TEXT_EXTENSIONS:
        print(f"Extracting text document: {input_str}")
        text = read_text_file(input_str)
        if text is None or not text.strip():
            raise ExtractionError(f"Could not read text document: {input_path.name}")
        method = "plain-text"
        pages = 0
        pages_label = "sections"
    elif ext in HTML_EXTENSIONS:
        print(f"Extracting HTML: {input_str}")
        text = extract_html_file(input_str)
        if text is None or not text.strip():
            raise ExtractionError(f"Could not extract text from HTML: {input_path.name}")
        method = "html-parser"
        pages = 0
        pages_label = "sections"
    elif ext == ".docx":
        print(f"Extracting DOCX: {input_str}")
        text, method = extract_docx(input_str)
        pages = 0
        pages_label = "sections"
    elif ext == ".rtf":
        print(f"Extracting RTF: {input_str}")
        text, method = extract_rtf(input_str)
        pages = 0
        pages_label = "sections"
    elif ext in CALIBRE_EBOOK_EXTENSIONS:
        print(f"Extracting ebook with Calibre: {input_str}")
        text = extract_with_ebook_convert(input_str)
        if text is None or not text.strip():
            # A missing ebook-convert was already rejected above, so here it ran
            # and failed (DRM, a corrupt file); "Install Calibre" would be wrong
            # advice. Re-check PATH only for the rare case it vanished mid-run.
            if not shutil.which("ebook-convert"):
                raise ExtractionError(
                    f"Could not extract text from {ext}. Install Calibre and ensure ebook-convert is on PATH."
                )
            raise ExtractionError(
                f"ebook-convert ran but could not convert {input_path.name} "
                "(see its message above; DRM-protected or corrupt files fail this way)."
            )
        method = "ebook-convert"
        pages = 0
        pages_label = "sections"

    text, removed_invisible = sanitize_extracted_text(text)
    if removed_invisible:
        print(
            f"  [security] removed {removed_invisible} invisible Unicode "
            f"code point(s) from {input_path.name}",
            file=sys.stderr,
        )
    if not text.strip():
        raise ExtractionError(
            f"Extracted text from {input_path.name} contained no visible content "
            "after Unicode sanitization."
        )

    tokens = estimate_tokens(text)
    structure = detect_structure(text)
    if ext == ".pdf":
        structure = apply_pdf_outline(structure, input_str)
    print(
        f"  chapters: {structure['chapters_detected']} "
        f"({structure['chapters_method']})"
    )
    try:
        file_size_mb = os.path.getsize(input_str) / (1024 * 1024)
        file_sha256 = _sha256_file(input_str)
    except OSError as exc:
        raise ExtractionError(
            f"Could not read file size for {input_path.name}: {exc}"
        ) from exc
    return {
        "source_file": str(input_path.resolve()),
        "filename": input_path.name,
        "format": document_format,
        "extraction_method": method,
        "fallback_reason": fallback_reason,
        "file_size_mb": round(file_size_mb, 2),
        "sha256": file_sha256,
        pages_label: pages,
        "pages_label": pages_label,
        "pages": pages,
        "chars": len(text),
        "words": len(text.split()),
        "estimated_tokens": tokens,
        "images_dropped": images_dropped,
        "text": text,
        **structure,
    }


def prepare_output_dir(path: Path) -> None:
    """Create the work directory, guarding against two shared-tmp risks:
    a pre-planted symlink at a predictable path, and reusing a directory
    another user already owns (either could expose or tamper with the
    extracted document text, which may be sensitive).
    """
    if path.is_symlink():
        raise ExtractionError(
            f"Refusing to use {path}: it is a symbolic link, not a real "
            "directory. Remove it or set BOOK_SKILL_WORKDIR to a private path."
        )
    if path.exists():
        if not path.is_dir():
            raise ExtractionError(f"Refusing to use {path}: it exists and is not a directory.")
        if hasattr(os, "getuid"):
            owner_uid = path.stat().st_uid
            if owner_uid != os.getuid():
                raise ExtractionError(
                    f"Refusing to use {path}: it is owned by a different user "
                    f"(uid {owner_uid}). Set BOOK_SKILL_WORKDIR to a private directory."
                )
            os.chmod(path, 0o700)
    else:
        path.mkdir(parents=True, mode=0o700)


def write_pdf_page_sidecar(sources: list[dict], output_dir: Path) -> Path | None:
    """Write opt-in physical-page evidence without changing legacy outputs.

    pypdf's page text is a separate text-layer view, not a character-offset map
    into ``full_text.txt``. When the main extractor differs, mark that explicitly.
    A source whose hash changes between extraction and this pass gets no page
    evidence, so citations cannot silently refer to a different PDF revision.
    """
    entries = []
    for source in sources:
        if source["format"] != "pdf":
            continue
        entry = {
            "source_file": source["source_file"],
            "source_sha256": source["sha256"],
            "full_text_extraction_method": source["extraction_method"],
            "page_text_extraction_method": "pypdf",
            "status": "unavailable",
            "pages": [],
        }
        try:
            if _sha256_file(source["source_file"]) != source["sha256"]:
                entry["reason"] = "source_changed_since_extraction"
            else:
                records = extract_pypdf_page_records(source["source_file"])
                if _sha256_file(source["source_file"]) != source["sha256"]:
                    entry["reason"] = "source_changed_during_page_extraction"
                elif records is None:
                    entry["reason"] = "pypdf_unavailable_or_failed"
                else:
                    entry["status"] = "ok"
                    page_count_mismatch = bool(source["pages"] and len(records) != source["pages"])
                    if page_count_mismatch:
                        entry["low_confidence_reasons"] = ["page_count_mismatch"]
                    for record in records:
                        record["source_sha256"] = source["sha256"]
                        if page_count_mismatch:
                            record["low_confidence_reasons"].append("page_count_mismatch")
                        if source["extraction_method"] != "pypdf":
                            record["low_confidence_reasons"].append(
                                "different_extractor_from_full_text"
                            )
                        record["requires_manual_review"] = bool(
                            record["low_confidence_reasons"]
                        )
                    entry["pages"] = records
        except OSError as exc:
            entry["reason"] = f"source_unreadable: {type(exc).__name__}"
        entries.append(entry)

    payload = {"schema_version": 1, "sources": entries}
    destination = output_dir / "pdf_pages.json"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=output_dir,
            prefix=".pdf_pages-", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(payload, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, destination)
    except OSError as exc:
        print(f"  [warn] could not write PDF page sidecar: {exc}", file=sys.stderr)
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        return None
    return destination


def print_intro() -> None:
    """Two lines of attribution at the start of every run.

    Printed here rather than only in SKILL.md so it shows however the agent
    invokes extraction. States who maintains the project without asking for
    anything — the ask belongs at the end, after the work is delivered.
    """
    sys.stderr.write(
        "book-to-skill · turns a document into a structured agent skill\n"
        "free and MIT-licensed · maintained in personal time · "
        "github.com/virgiliojr94/book-to-skill\n\n"
    )


def print_support_note() -> None:
    """One closing line about funding, printed only after a successful run.

    Deliberately at the end and deliberately conditional: the reader has just
    received something that worked, and the sentence says what the money is
    for rather than asking for it. Never printed when extraction failed —
    nobody should be asked to fund what just wasted their time.

    Written to stdout, with the rest of the closing report: stderr is
    unbuffered and stdout is not when the run is piped (which is how an agent
    captures it), so mixing the two puts the closing line at the top.
    """
    print(
        "\n   book-to-skill is free, and maintained in personal time."
        "\n   If it saves you work, you can fund its upkeep: "
        "github.com/sponsors/virgiliojr94"
    )


STUDIO_URL = "github.com/virgiliojr94/book-to-skill/tree/master/ui"


def print_studio_tip() -> None:
    """One closing line pointing at the optional local web interface.

    Printed after a successful run, for terminal and agent users who may not
    know the Studio exists. Skipped when the Studio itself runs the extractor
    (it sets BOOK_TO_SKILL_STUDIO=1). Written to stdout like the rest of the
    closing report.
    """
    if os.environ.get("BOOK_TO_SKILL_STUDIO") == "1":
        return
    print(f"\n   Prefer a visual interface? Book-to-Skill Studio runs locally: {STUDIO_URL}")


def print_usage() -> None:
    """Print standalone CLI usage."""
    print(
        "Usage: book-to-skill <path-to-document-folder-or-glob>... "
        "[--mode technical|text] [--install-missing ask|yes|no] "
        "[--pdf-page-sidecar]",
        file=sys.stderr,
    )
    print(
        "       book-to-skill --check    # report which extractors are installed",
        file=sys.stderr,
    )
    print(f"Supported formats: {supported_formats_message()}", file=sys.stderr)


def main():
    print_intro()

    if any(arg in {"-h", "--help"} for arg in sys.argv[1:]):
        print_usage()
        sys.exit(0)

    if "--check" in sys.argv[1:]:
        sys.exit(run_dependency_check())

    if len(sys.argv) < 2:
        print_usage()
        sys.exit(1)
        
    raw_input_paths, extraction_mode, install_mode = parse_arguments(sys.argv)
    
    if not raw_input_paths:
        print("ERROR: No input document, folder, or glob pattern specified.", file=sys.stderr)
        sys.exit(1)
        
    input_files = resolve_input_files(raw_input_paths)
    
    if not input_files:
        print(f"ERROR: No supported files found matching: {', '.join(raw_input_paths)}", file=sys.stderr)
        sys.exit(1)
        
    prepare_output_dir(OUTPUT_DIR)
    
    extracted_sources = []
    combined_texts = []
    errors = []
    
    for file_path in input_files:
        try:
            res = extract_single_file(file_path, extraction_mode, install_mode)
        except ExtractionError as exc:
            print(f"WARNING: Skipping {file_path.name}: {exc}", file=sys.stderr)
            errors.append((file_path, str(exc)))
            continue
        extracted_sources.append(res)
        
        # Format the text with a clear boundary
        separator = f"\n\n{'=' * 80}\nSOURCE: {res['filename']} (Path: {res['source_file']})\n{'=' * 80}\n\n"
        combined_texts.append(separator + res["text"])
    
    if not extracted_sources:
        print(f"\nERROR: All {len(errors)} source(s) failed extraction:", file=sys.stderr)
        for path, err in errors:
            print(f"  - {path.name}: {err}", file=sys.stderr)
        sys.exit(1)

    # A caller can explicitly reuse a workdir. Remove old page evidence before
    # replacing the corpus so a later run cannot expose pages from another PDF.
    # If removal fails, leave the previous corpus and metadata untouched.
    try:
        (OUTPUT_DIR / "pdf_pages.json").unlink(missing_ok=True)
    except OSError as exc:
        print(f"ERROR: Could not remove previous PDF page sidecar: {exc}", file=sys.stderr)
        sys.exit(1)
        
    # Combine texts
    consolidated_text = "".join(combined_texts).strip()
    
    # Preserve existing source line endings. On Windows, the default newline
    # translation turns an extracted CRLF into CRCRLF and breaks setext headings
    # when the persisted corpus is read back.
    with OUTPUT_TEXT.open("w", encoding="utf-8", newline="\n") as output_file:
        output_file.write(consolidated_text)
    
    # Consolidate metadata
    total_file_size_mb = sum(src["file_size_mb"] for src in extracted_sources)
    total_pages = sum(src["pages"] for src in extracted_sources)
    total_chars = len(consolidated_text)
    total_words = len(consolidated_text.split())
    total_tokens = estimate_tokens(consolidated_text)
    total_images_dropped = sum(
        src["images_dropped"] or 0 for src in extracted_sources
    )
    
    # Detect structure from source content only. The generated SOURCE banners in
    # full_text.txt use rows of "=", which can otherwise become phantom setext
    # headings and make the result depend on the source-path length.
    structure_text = "\n\n".join(src["text"] for src in extracted_sources)
    consolidated_structure = detect_structure(structure_text)
    if len(extracted_sources) == 1 and extracted_sources[0]["chapters_method"] == "outline":
        # The outline came from the file, not the text; a re-scan would lose it.
        src = extracted_sources[0]
        consolidated_structure.update(
            {k: src[k] for k in (
                "chapters_detected",
                "chapters_method",
                "chapter_headings_sample",
                "chapter_titles",
            ) if k in src}
        )
        chapter_titles = src.get("chapter_titles")
        if chapter_titles:
            end_titles = src.get("chapter_range_end_titles")
            consolidated_structure["chapter_ranges"] = chapter_line_ranges(
                consolidated_text,
                chapter_titles,
                range_end_titles=end_titles,
            )
    elif consolidated_structure.get("chapter_titles") and not consolidated_structure.get(
        "chapter_map_unreliable"
    ):
        # Numeric/structural detection ran on `structure_text`, whose line
        # numbers do not line up with `consolidated_text` (the SOURCE banners
        # are absent from the former), so the ranges have to be resolved by
        # title search over the text that is actually written to
        # full_text.txt. (Issue #348)
        consolidated_structure["chapter_ranges"] = chapter_line_ranges(
            consolidated_text,
            consolidated_structure["chapter_titles"],
        )
    structural_sources = [
        src for src in extracted_sources
        if src["chapters_method"] == "structural" and src["chapters_detected"] >= 2
    ]
    if (
        len(extracted_sources) > 1
        and structural_sources
        and all(src["chapters_method"] != "numeric" for src in extracted_sources)
    ):
        # Each source has already selected its own chapter depth. Re-scanning
        # the joined corpus selects the H1 source titles instead when there are
        # multiple books with H2 chapters (issue #272). A lone heading in a
        # source may only be its title, so it is not added to the chapter count.
        consolidated_structure["chapters_detected"] = sum(
            src["chapters_detected"] for src in structural_sources
        )
        consolidated_structure["chapter_headings_sample"] = [
            heading
            for src in structural_sources
            for heading in src["chapter_headings_sample"]
        ][:10]
        consolidated_structure["chapters_method"] = "structural"
    # has_toc is a per-source property, so it has to be combined per source
    # rather than re-derived from the corpus. detect_structure only scans the
    # first ~30k chars, because a table of contents sits in a book's front
    # matter -- but on a consolidated corpus that window covers only the FIRST
    # source, so a ToC in any later book was invisible and the answer flipped on
    # input order alone. Each per-source result already scanned its own front
    # matter, so OR them.
    consolidated_structure["has_toc"] = any(
        src["has_toc"] for src in extracted_sources
    )
    
    metadata = {
        "source_file": "Consolidated from multiple sources" if len(extracted_sources) > 1 else extracted_sources[0]["source_file"],
        "filename": "multi-source" if len(extracted_sources) > 1 else extracted_sources[0]["filename"],
        "format": "mixed" if len(extracted_sources) > 1 else extracted_sources[0]["format"],
        "extraction_method": "multi-method" if len(extracted_sources) > 1 else extracted_sources[0]["extraction_method"],
        "extraction_mode": extraction_mode,
        "file_size_mb": round(total_file_size_mb, 2),
        "pages": total_pages,
        "chars": total_chars,
        "words": total_words,
        "estimated_tokens": total_tokens,
        "estimated_tokens_human": f"~{total_tokens // 1000}K",
        "images_dropped": total_images_dropped,
        # Self-describing so a consumer can clean up exactly the directory this
        # run created, without having to reconstruct the per-run default path.
        "workdir": str(OUTPUT_DIR),
        "output_text": str(OUTPUT_TEXT),
        "total_sources": len(extracted_sources),
        "sources": [
            {
                "source_file": src["source_file"],
                "filename": src["filename"],
                "format": src["format"],
                "extraction_method": src["extraction_method"],
                "fallback_reason": src["fallback_reason"],
                "file_size_mb": src["file_size_mb"],
                "sha256": src["sha256"],
                "pages": src["pages"],
                "pages_label": src["pages_label"],
                "chars": src["chars"],
                "words": src["words"],
                "estimated_tokens": src["estimated_tokens"],
                "images_dropped": src["images_dropped"],
                "chapters_detected": src["chapters_detected"],
                "chapters_method": src["chapters_method"],
                "chapter_headings_sample": src["chapter_headings_sample"],
                **(
                    {"chapter_titles": src["chapter_titles"]}
                    if "chapter_titles" in src
                    else {}
                ),
                **(
                    {
                        "chapter_map_unreliable": True,
                        "chapter_detection_warning": src["chapter_detection_warning"],
                    }
                    if src.get("chapter_map_unreliable")
                    else {}
                ),
                **(
                    {
                        "chapter_ranges": chapter_line_ranges(
                            src["text"],
                            src["chapter_titles"],
                            range_end_titles=src.get("chapter_range_end_titles"),
                        )
                    }
                    if "chapter_titles" in src and not src.get("chapter_map_unreliable")
                    else {}
                ),
                "has_toc": src["has_toc"]
            }
            for src in extracted_sources
        ],
        **consolidated_structure,
    }
    
    # encoding="utf-8" is required, not cosmetic: the payload is dumped with
    # ensure_ascii=False, so any non-ASCII chapter heading, filename or path
    # reaches the encoder verbatim. Without it, write_text() falls back to the
    # locale encoding and raises UnicodeEncodeError on a Windows cp1252 host or
    # under LC_ALL=C — after every source has already been extracted.
    OUTPUT_META.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    page_sidecar = None
    if "--pdf-page-sidecar" in sys.argv[1:]:
        page_sidecar = write_pdf_page_sidecar(extracted_sources, OUTPUT_DIR)
    
    page_line = f"   Total Pages: {total_pages}"
    print("\nExtraction complete:")
    print(f"   Sources : {len(extracted_sources)} processed")
    print(f"   Size    : {total_file_size_mb:.2f} MB")
    print(page_line)
    print(f"   Words   : {total_words:,}")
    print(f"   Tokens  : ~{total_tokens // 1000}K")
    print(
        f"   Chapters: {consolidated_structure['chapters_detected']} detected overall "
        f"({consolidated_structure['chapters_method']})"
    )
    if consolidated_structure.get("chapter_map_unreliable"):
        print(f"   WARN    : {consolidated_structure['chapter_detection_warning']}")
    elif any(src.get("chapter_map_unreliable") for src in extracted_sources):
        flagged = [
            src["filename"]
            for src in extracted_sources
            if src.get("chapter_map_unreliable")
        ]
        print(
            "   WARN    : chapter ranges suppressed for source(s) with repeated "
            f"numbered running headers: {', '.join(flagged)}; verify contents and "
            "chapter boundaries manually."
        )
    if consolidated_structure["chapters_method"] == "structural" and (
        consolidated_structure["chapters_detected"] <= 1 and total_words > 5000
    ):
        # Numeric "Chapter N" headings found nothing and the structural fallback
        # came back with one section for a document of real length. That pairing
        # is a detection failure far more often than it is a one-chapter book,
        # and it is invisible in the output it produces.
        print(
            "   WARN    : only one section found in a document this long — chapter "
            "detection likely failed; check the headings before generating."
        )
    print(f"   ToC     : {'yes' if consolidated_structure['has_toc'] else 'not detected'}")
    if not consolidated_structure["has_toc"]:
        print(
            "   WARN    : No table of contents detected — chapter mapping in Step 3 "
            "will rely on heading scan only, which may miss or duplicate sections."
        )
    print(f"\n   Workdir -> {OUTPUT_DIR}")
    print(f"   Text    -> {OUTPUT_TEXT}")
    print(f"   Meta    -> {OUTPUT_META}")
    if page_sidecar is not None:
        print(f"   PDF pages -> {page_sidecar}")
    if errors:
        print(f"\n   WARNING: {len(errors)} source(s) skipped due to errors:")
        for path, err in errors:
            print(f"     - {path.name}: {err}")
    else:
        print_studio_tip()
        print_support_note()
