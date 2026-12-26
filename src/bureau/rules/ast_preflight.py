"""Pure Markdown AST preflight for planning artifacts (project AC-9).

Reads `spec.md`, `plan.md` and `prompts.md` as text, parses them with markdown-it-py and reports
missing required headings, acceptance-criterion coverage gaps and ungated external actions. No
I/O. The same constants feed `contract_text()`, the rules every producer prompt embeds, so a
producer is never sent back for a rule it was not told.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from markdown_it import MarkdownIt
from markdown_it.token import Token

PreflightCode = Literal[
    "missing_heading",
    "ac_none_defined",
    "ac_unplanned",
    "ac_unprompted",
    "ac_undefined",
    "external_action_ungated",
]

SPEC_ARTIFACT = "spec.md"
PLAN_ARTIFACT = "plan.md"
PROMPTS_ARTIFACT = "prompts.md"

REQUIRED_SPEC_HEADINGS: tuple[str, ...] = (
    "Requirements",
    "Acceptance criteria",
    "Architecture",
    "Design-model summary",
)
# The spec section that holds the criterion definitions (one of the required headings).
ACCEPTANCE_HEADING = REQUIRED_SPEC_HEADINGS[1]

EXTERNAL_ACTION_MARKER = "[EXTERNAL-ACTION]"
# The Markdown-escaped spelling; it renders as the marker, so a producer escaping it is not bounced.
ESCAPED_EXTERNAL_ACTION_MARKER = "\\[EXTERNAL-ACTION\\]"
EXTERNAL_ACTION_WORDS: tuple[str, ...] = (
    "deploy",
    "deploys",
    "deployed",
    "deployment",
    "publish",
    "publishes",
    "published",
    "merge",
    "merges",
    "merged",
    "push",
    "pushes",
    "pushed",
    "production",
)
EXTERNAL_ACTION_PHRASES: tuple[str, ...] = (
    "send an email",
    "send the email",
    "send email",
    "email the",
    "post to slack",
    "send a slack message",
    "post to the channel",
    "send a message to",
    "fire the webhook",
    "call the webhook",
    "post to the webhook",
    "dns record",
    "update dns",
    "change dns",
    "charge the card",
    "issue a refund",
    "make a payment",
    "send payment",
    "open a pr",
    "open the pr",
    "open a pull request",
    "create a pull request",
    "create a pr",
    "open an issue",
    "create an issue",
    "file an issue",
    "comment on the pr",
    "comment on the issue",
)
NEGATIONS: tuple[str, ...] = ("not", "never", "no", "without", "don't", "do not", "must not")
NEGATION_WINDOW_WORDS = 3
# shortcut: the lexicon is closed on purpose. "release", "send", "delete" and "webhook" alone stay
# out because internal steps use them ("release the lease"), so an external step phrased outside
# the lexicon passes here and is left to the cold review's unmarked-external-step check. Extend the
# lexicon only when a cold review keeps catching the same missed phrasing.

# Label edges are alphanumerics only, not `\b`: `_` is a word character, so `\b` would miss the
# label in `__AC-3__`.
_AC_DEFINITION = re.compile(r"^(?:\*\*|__)?`*(AC-\d+)(?![0-9A-Za-z])")
_AC_TOKEN = re.compile(r"(?<![0-9A-Za-z])AC-\d+(?![0-9A-Za-z])")
_PROJECT_BEFORE = re.compile(r"\bproject\s*`?$", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?;](?:\s|$)")
_WORD = re.compile(r"[a-z0-9']+")
_TERM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (term, re.compile(rf"\b{re.escape(term)}\b"))
    for term in (*EXTERNAL_ACTION_WORDS, *EXTERNAL_ACTION_PHRASES)
)
_NEGATION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(rf"(?<![a-z0-9']){re.escape(neg)}(?![a-z0-9'])") for neg in NEGATIONS
)

_PARSER = MarkdownIt("commonmark").enable("table")


@dataclass(frozen=True, order=True)
class PreflightError:
    code: PreflightCode
    artifact: str
    unit: str
    detail: str


# Always built by `_report`: deduplicated and sorted, so equal inputs give equal reports.
PreflightReport = tuple[PreflightError, ...]


@dataclass(frozen=True)
class _Chunk:
    heading_level: int  # 0 when the chunk is not a heading's text
    text: str  # raw inline source, or a code block's content
    item_lead: bool  # the first paragraph of a list item
    rendered: str  # text a reader sees: no emphasis markers or link targets; code blocks verbatim


@dataclass(frozen=True)
class _Section:
    name: str
    chunks: tuple[_Chunk, ...]


def _rendered(children: Sequence[Token] | None) -> str:
    """Inline text as read: text and inline code kept, breaks as spaces, link and image targets
    dropped. Autolink text is its own URL, so it is dropped too; image alt text is dropped."""
    parts: list[str] = []
    in_autolink = False
    for child in children or ():
        if child.type == "link_open":
            in_autolink = child.markup == "autolink"
        elif child.type == "link_close":
            in_autolink = False
        elif child.type in ("text", "code_inline") and not in_autolink:
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
    return "".join(parts)


def _chunks(markdown: str) -> list[_Chunk]:
    tokens = _PARSER.parse(markdown)
    out: list[_Chunk] = []
    for idx, tok in enumerate(tokens):
        if tok.type == "inline":
            prev = tokens[idx - 1] if idx >= 1 else None
            level = int(prev.tag[1]) if prev is not None and prev.type == "heading_open" else 0
            # Tight lists still emit a (hidden) paragraph_open inside each item.
            lead = (
                idx >= 2
                and tokens[idx - 1].type == "paragraph_open"
                and tokens[idx - 2].type == "list_item_open"
            )
            out.append(_Chunk(level, tok.content, lead, _rendered(tok.children)))
        elif tok.type in ("fence", "code_block"):
            out.append(_Chunk(0, tok.content, False, tok.content))
    return out


def _sections(chunks: Sequence[_Chunk], levels: frozenset[int]) -> list[_Section]:
    """Split at every heading of `levels`; text before the first one belongs to no section."""
    sections: list[_Section] = []
    name: str | None = None
    current: list[_Chunk] = []
    seen: dict[str, int] = {}
    for chunk in chunks:
        if chunk.heading_level in levels:
            if name is not None:
                sections.append(_Section(name, tuple(current)))
            label = chunk.text.strip()
            seen[label] = seen.get(label, 0) + 1
            name = label if seen[label] == 1 else f"{label} [{seen[label]}]"
            current = [chunk]
        elif name is not None:
            current.append(chunk)
    if name is not None:
        sections.append(_Section(name, tuple(current)))
    return sections


def _heading_matches(text: str, required: str) -> bool:
    got = text.strip().lower()
    want = required.lower()
    return got == want or (got.startswith(want) and got[len(want)] in " :(")


def _h2_texts(chunks: Iterable[_Chunk]) -> list[str]:
    return [chunk.text for chunk in chunks if chunk.heading_level == 2]


def _report(errors: Iterable[PreflightError]) -> PreflightReport:
    return tuple(sorted(set(errors)))


def _spec_definitions(spec_chunks: Sequence[_Chunk]) -> set[str] | None:
    """Criteria defined in the spec's acceptance section; None when the section is missing."""
    sections = [
        section
        for section in _sections(spec_chunks, frozenset({2}))
        if _heading_matches(section.chunks[0].text, ACCEPTANCE_HEADING)
    ]
    if not sections:
        return None
    defined: set[str] = set()
    for section in sections:
        for chunk in section.chunks[1:]:
            if chunk.item_lead or chunk.heading_level >= 3:
                match = _AC_DEFINITION.match(chunk.text.strip())
                if match is not None:
                    defined.add(match.group(1))
    return defined


def _references(section: _Section) -> set[str]:
    refs: set[str] = set()
    for chunk in section.chunks:
        for match in _AC_TOKEN.finditer(chunk.text):
            if _PROJECT_BEFORE.search(chunk.text[: match.start()]) is None:
                refs.add(match.group(0))
    return refs


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\u2019", "'").lower()).strip()


def _is_negated(before: str) -> bool:
    window = " ".join(_WORD.findall(before)[-NEGATION_WINDOW_WORDS:])
    return any(pattern.search(window) is not None for pattern in _NEGATION_PATTERNS)


def _external_terms(section: _Section) -> set[str]:
    """Lexicon entries with at least one non-negated match, checked one block at a time."""
    found: set[str] = set()
    for chunk in section.chunks:
        for sentence in _SENTENCE_END.split(_normalize(chunk.rendered)):
            for term, pattern in _TERM_PATTERNS:
                if term in found:
                    continue
                for match in pattern.finditer(sentence):
                    if not _is_negated(sentence[: match.start()]):
                        found.add(term)
                        break
    return found


def _has_marker(chunk: _Chunk) -> bool:
    return (
        EXTERNAL_ACTION_MARKER in chunk.rendered
        or EXTERNAL_ACTION_MARKER in chunk.text
        or ESCAPED_EXTERNAL_ACTION_MARKER in chunk.text
    )


def _unit_errors(
    artifact: str, units: Sequence[_Section], defined: set[str] | None
) -> list[PreflightError]:
    errors: list[PreflightError] = []
    known = defined or set()
    for unit in units:
        for ref in _references(unit):
            if ref not in known:
                errors.append(PreflightError("ac_undefined", artifact, unit.name, ref))
        if any(_has_marker(chunk) for chunk in unit.chunks):
            continue
        for term in _external_terms(unit):
            errors.append(PreflightError("external_action_ungated", artifact, unit.name, term))
    return errors


def _coverage_errors(
    code: PreflightCode, artifact: str, units: Sequence[_Section], defined: set[str] | None
) -> list[PreflightError]:
    referenced: set[str] = set()
    for unit in units:
        referenced |= _references(unit)
    return [PreflightError(code, artifact, "", ac) for ac in (defined or set()) - referenced]


def _spec_errors(spec_chunks: Sequence[_Chunk], defined: set[str] | None) -> list[PreflightError]:
    h2s = _h2_texts(spec_chunks)
    errors = [
        PreflightError("missing_heading", SPEC_ARTIFACT, "", required)
        for required in REQUIRED_SPEC_HEADINGS
        if not any(_heading_matches(text, required) for text in h2s)
    ]
    if defined is not None and not defined:
        errors.append(PreflightError("ac_none_defined", SPEC_ARTIFACT, ACCEPTANCE_HEADING, ""))
    return errors


def _any_h2_error(artifact: str, chunks: Sequence[_Chunk]) -> list[PreflightError]:
    if _h2_texts(chunks):
        return []
    return [PreflightError("missing_heading", artifact, "", "at least one H2")]


def check_spec_plan(spec_md: str, plan_md: str) -> PreflightReport:
    """Spec headings and definitions, plan headings, plan coverage and plan unit rules."""
    spec_chunks = _chunks(spec_md)
    plan_chunks = _chunks(plan_md)
    defined = _spec_definitions(spec_chunks)
    plan_units = _sections(plan_chunks, frozenset({2, 3}))
    return _report(
        [
            *_spec_errors(spec_chunks, defined),
            *_any_h2_error(PLAN_ARTIFACT, plan_chunks),
            *_coverage_errors("ac_unplanned", PLAN_ARTIFACT, plan_units, defined),
            *_unit_errors(PLAN_ARTIFACT, plan_units, defined),
        ]
    )


def check_prompts(spec_md: str, plan_md: str, prompts_md: str) -> PreflightReport:
    """Rules on prompts.md only, against the spec's definitions.

    Precondition: the caller has already run `check_spec_plan` on this same `spec_md` version and
    it passed. This function trusts that gate: it reads the spec only for its criterion
    definitions, never reports a missing spec heading or `ac_none_defined`, and ignores `plan_md`
    entirely (accepted so every stage calls the preflight with the full artifact set). Called on an
    ungated spec, it can return a clean report for a spec that would fail.
    """
    del plan_md
    prompt_chunks = _chunks(prompts_md)
    defined = _spec_definitions(_chunks(spec_md))
    prompt_units = _sections(prompt_chunks, frozenset({2}))
    return _report(
        [
            *_any_h2_error(PROMPTS_ARTIFACT, prompt_chunks),
            *_coverage_errors("ac_unprompted", PROMPTS_ARTIFACT, prompt_units, defined),
            *_unit_errors(PROMPTS_ARTIFACT, prompt_units, defined),
        ]
    )


def _describe(error: PreflightError) -> str:
    where = error.artifact if not error.unit else f'{error.artifact}, unit "{error.unit}"'
    if error.code == "missing_heading":
        return f'{where}: missing required H2 heading "{error.detail}".'
    if error.code == "ac_none_defined":
        return f'{where}: the "{ACCEPTANCE_HEADING}" section defines no AC-N criterion.'
    if error.code == "ac_unplanned":
        return f"{where}: {error.detail} is defined in {SPEC_ARTIFACT} but no plan unit cites it."
    if error.code == "ac_unprompted":
        return f"{where}: {error.detail} is defined in {SPEC_ARTIFACT} but no prompt unit cites it."
    if error.code == "ac_undefined":
        return f"{where}: {error.detail} is referenced but {SPEC_ARTIFACT} does not define it."
    return (
        f'{where}: contains "{error.detail}" but no {EXTERNAL_ACTION_MARKER} marker;'
        " add the marker if the step acts outside the repository, otherwise negate or rephrase."
    )


def format_report(report: PreflightReport) -> str:
    """Rework notes for a producer: one line per error, naming artifact, unit and term or AC."""
    if not report:
        return "AST preflight passed: no problems found."
    lines = [f"AST preflight found {len(report)} problem(s). Fix each one:"]
    lines.extend(f"- {_describe(error)}" for error in report)
    return "\n".join(lines)


def _code_list(entries: Iterable[str]) -> str:
    return ", ".join(f"`{entry}`" for entry in entries)


def contract_text() -> str:
    """The preflight rules as a producer reads them, rendered from the constants above."""
    sentences = [
        "AST preflight contract: a deterministic check reads your Markdown before any reviewer"
        " does, and output that breaks a rule below comes back to you with the report.",
        f"{SPEC_ARTIFACT} must have these H2 headings: {_code_list(REQUIRED_SPEC_HEADINGS)};"
        f" {PLAN_ARTIFACT} and {PROMPTS_ARTIFACT} must each have at least one H2 heading.",
        "A heading meets a required name when its text, trimmed and lowercased, equals the name"
        " or starts with the name followed by a space, a colon or an opening parenthesis, so"
        f" `## {ACCEPTANCE_HEADING} (run-local)` counts and `## Acceptance` does not.",
        f"Criteria are defined only in the {SPEC_ARTIFACT} section under the"
        f' "{ACCEPTANCE_HEADING}" H2, up to the next H2, and that section must define at least'
        " one.",
        "A criterion is defined when its label, such as `AC-1`, is the first content of a list"
        " item or of an H3 to H6 heading in that section, optionally after an opening `**` or"
        " `__` and backticks; any other label there, such as a cross-reference in a criterion's"
        " body, neither defines nor references a criterion.",
        f"Units: each H2 or H3 section of {PLAN_ARTIFACT} is one unit.",
        f"Each H2 section of {PROMPTS_ARTIFACT} is one unit; a unit runs from its heading to the"
        " next heading of those levels, heading text included, and text before the first such"
        " heading belongs to no unit.",
        f"Every defined criterion must be cited by at least one {PLAN_ARTIFACT} unit and at"
        f" least one {PROMPTS_ARTIFACT} unit; a citation is any `AC-N` label in a unit's text"
        f" or code blocks, fenced code included, and every cited label must be defined in"
        f" {SPEC_ARTIFACT}.",
        "A label directly preceded by the word project (a backtick may sit between them, as in"
        " project `AC-12`) names another document's criterion and is ignored.",
        "A unit takes an external action when its text as a reader sees it (emphasis markers"
        " dropped, inline code kept, link text kept but link and image addresses ignored) or its"
        " code blocks, lowercased with whitespace runs collapsed, contain one of these words:"
        f" {_code_list(EXTERNAL_ACTION_WORDS)}; or one of these phrases:"
        f" {_code_list(EXTERNAL_ACTION_PHRASES)}.",
        "An entry matches only where the characters on both sides of it are not letters, digits"
        " or underscores, so a hyphen, dot or slash is a break (`pre-deploy` and `deploy.sh`"
        " match `deploy`) while `redeploy` and `deploy_key` do not.",
        f"Such a unit must contain the marker `{EXTERNAL_ACTION_MARKER}`; a marker inside a"
        f" code block counts, and so does the escaped form `{ESCAPED_EXTERNAL_ACTION_MARKER}`.",
        f"A match is ignored when one of these negations appears within the"
        f" {NEGATION_WINDOW_WORDS} words before it in the same sentence:"
        f" {_code_list(NEGATIONS)}; a sentence ends at a period, exclamation mark, question"
        " mark or semicolon followed by a space or the end of the block.",
    ]
    return "\n".join(sentences) + "\n"
