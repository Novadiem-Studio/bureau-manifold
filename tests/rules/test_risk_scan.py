"""Pure tests for the risk tag parser and the per-commit scan (run-local AC-1, AC-2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.rules.risk_surfaces import (
    MAX_RISK_TAGS,
    MAX_RISK_TAGS_BYTES,
    MAX_TAG_PATHS,
    RISK_TAGS_INFO,
    RISK_TAGS_PATH,
    RiskTag,
    classify_risk_surfaces,
    match_risk_tags,
    parse_risk_tags,
    scan_commit,
)

SHA_A = "a" * 40
SHA_B = "b" * 40

ATLAS_TAG = {"id": "atlas-reports", "level": "review", "paths": ["src/atlas/reports/**"]}


def _doc(block: str, *, info: str = RISK_TAGS_INFO) -> str:
    return f"# Project Context\n\n## Risk tags\n\n```{info}\n{block}\n```\n\n## References\n"


def _tags_doc(tags: object) -> str:
    return _doc(json.dumps({"tags": tags}))


def test_constants() -> None:
    assert RISK_TAGS_PATH == "project-context.md"
    assert RISK_TAGS_INFO == "json risk_tags"
    assert (MAX_RISK_TAGS_BYTES, MAX_RISK_TAGS, MAX_TAG_PATHS) == (262_144, 64, 64)


def test_well_formed_block_returns_tags_in_file_order() -> None:
    text = _tags_doc(
        [
            {"id": "zeta-ledger", "level": "review", "paths": ["src/atlas/ledger/**"]},
            ATLAS_TAG,
            {"id": "a_1", "level": "review", "paths": ["ops/*.sql", "web/app/**"]},
        ]
    )
    assert parse_risk_tags(text) == (
        RiskTag("zeta-ledger", ("src/atlas/ledger/**",)),
        RiskTag("atlas-reports", ("src/atlas/reports/**",)),
        RiskTag("a_1", ("ops/*.sql", "web/app/**")),
    )


def test_info_string_is_stripped_before_matching() -> None:
    text = _doc(json.dumps({"tags": [ATLAS_TAG]}), info="  json risk_tags  ")
    assert parse_risk_tags(text) == (RiskTag("atlas-reports", ("src/atlas/reports/**",)),)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "# Project Context\n\nNo tags here.\n",
        _doc(json.dumps({"tags": [ATLAS_TAG]}), info="json"),
        _doc(json.dumps({"tags": [ATLAS_TAG]}), info="json integration_gate"),
        # Indented code, not a fence: no info string, so not a tag block.
        "Text\n\n    {\"tags\": []}\n",
    ],
)
def test_no_block_returns_empty(text: str) -> None:
    assert parse_risk_tags(text) == ()


def test_empty_tag_list_returns_empty() -> None:
    assert parse_risk_tags(_tags_doc([])) == ()


def test_size_cap_counts_utf8_bytes() -> None:
    block = _tags_doc([ATLAS_TAG])
    filler = MAX_RISK_TAGS_BYTES - len(block.encode("utf-8"))
    at_cap = block + "x" * filler
    assert len(at_cap.encode("utf-8")) == MAX_RISK_TAGS_BYTES
    assert parse_risk_tags(at_cap) == (RiskTag("atlas-reports", ("src/atlas/reports/**",)),)
    with pytest.raises(InvalidRequestError):
        parse_risk_tags(at_cap + "x")
    # Under the cap in characters, over it in bytes.
    multibyte = block + "\u00e9" * ((filler // 2) + 1)
    assert len(multibyte) <= MAX_RISK_TAGS_BYTES
    with pytest.raises(InvalidRequestError):
        parse_risk_tags(multibyte)


def test_tag_and_path_count_limits_accept_the_maximum() -> None:
    many_tags = [
        {"id": f"tag-{n}", "level": "review", "paths": ["src/x/**"]} for n in range(MAX_RISK_TAGS)
    ]
    assert len(parse_risk_tags(_tags_doc(many_tags))) == MAX_RISK_TAGS
    many_paths = [{"id": "wide", "level": "review", "paths": [f"p{n}/**" for n in range(64)]}]
    assert len(parse_risk_tags(_tags_doc(many_paths))[0].paths) == MAX_TAG_PATHS


def test_longest_valid_id_is_accepted() -> None:
    tag_id = "a" + "b" * 62
    tags = parse_risk_tags(_tags_doc([{"id": tag_id, "level": "review", "paths": ["x"]}]))
    assert tags[0].id == tag_id


def _tag(**overrides: object) -> dict[str, object]:
    return {**ATLAS_TAG, **overrides}


MALFORMED: dict[str, str] = {
    "invalid_json": _doc('{"tags": [}'),
    "json_trailing_garbage": _doc('{"tags": []} x'),
    "deep_nesting": _doc("[" * 100_000 + "]" * 100_000),
    "two_blocks": _tags_doc([ATLAS_TAG]) + "\n" + _tags_doc([]),
    "top_level_not_object": _doc(json.dumps([ATLAS_TAG])),
    "missing_tags_key": _doc(json.dumps({"tag": [ATLAS_TAG]})),
    "extra_top_level_key": _doc(json.dumps({"tags": [ATLAS_TAG], "note": "x"})),
    "tags_not_list": _doc(json.dumps({"tags": ATLAS_TAG})),
    "tag_not_object": _tags_doc(["atlas-reports"]),
    "tag_missing_level": _tags_doc([{"id": "atlas-reports", "paths": ["x"]}]),
    "tag_extra_key": _tags_doc([_tag(note="x")]),
    "id_uppercase": _tags_doc([_tag(id="Atlas")]),
    "id_leading_dash": _tags_doc([_tag(id="-atlas")]),
    "id_too_long": _tags_doc([_tag(id="a" * 64)]),
    "id_trailing_newline": _tags_doc([_tag(id="atlas\n")]),
    "id_empty": _tags_doc([_tag(id="")]),
    "id_not_string": _tags_doc([_tag(id=7)]),
    "duplicate_id": _tags_doc([ATLAS_TAG, _tag(paths=["other/**"])]),
    "level_block": _tags_doc([_tag(level="block")]),
    "level_missing_value": _tags_doc([_tag(level=None)]),
    "paths_empty_entry": _tags_doc([_tag(paths=["src/**", ""])]),
    "paths_non_string_entry": _tags_doc([_tag(paths=["src/**", 3])]),
    "paths_not_list": _tags_doc([_tag(paths="src/**")]),
    "paths_empty_list": _tags_doc([_tag(paths=[])]),
    "too_many_tags": _tags_doc(
        [{"id": f"tag-{n}", "level": "review", "paths": ["x"]} for n in range(MAX_RISK_TAGS + 1)]
    ),
    "too_many_paths": _tags_doc([_tag(paths=[f"p{n}" for n in range(MAX_TAG_PATHS + 1)])]),
    "over_size": _tags_doc([ATLAS_TAG]) + "x" * MAX_RISK_TAGS_BYTES,
    "lone_surrogate": _tags_doc([ATLAS_TAG]) + "\ud800",
    # Duplicate JSON keys: each value is valid alone, so only the duplicate refuses.
    "duplicate_top_level_key": _doc('{"tags": [' + json.dumps(ATLAS_TAG) + '], "tags": []}'),
    "duplicate_top_level_key_reversed": _doc(
        '{"tags": [], "tags": [' + json.dumps(ATLAS_TAG) + "]}"
    ),
    "duplicate_tag_paths": _doc(
        '{"tags": [{"id": "atlas-reports", "level": "review",'
        ' "paths": ["src/atlas/reports/**"], "paths": ["src/atlas/other/**"]}]}'
    ),
    "duplicate_tag_id_key": _doc(
        '{"tags": [{"id": "atlas-reports", "id": "atlas-other", "level": "review",'
        ' "paths": ["src/atlas/reports/**"]}]}'
    ),
    # Near-miss fence info strings: refused, never read as "no block".
    "info_double_space": _doc(json.dumps({"tags": [ATLAS_TAG]}), info="json  risk_tags"),
    "info_tab": _doc(json.dumps({"tags": [ATLAS_TAG]}), info="json\trisk_tags"),
    "info_upper_json": _doc(json.dumps({"tags": [ATLAS_TAG]}), info="JSON risk_tags"),
    "info_upper_tags": _doc(json.dumps({"tags": [ATLAS_TAG]}), info="json RISK_TAGS"),
    "info_hyphen": _doc(json.dumps({"tags": [ATLAS_TAG]}), info="json risk-tags"),
    "info_no_separator": _doc(json.dumps({"tags": [ATLAS_TAG]}), info="json risktags"),
    "info_singular": _doc(json.dumps({"tags": [ATLAS_TAG]}), info="json risk_tag"),
    "info_no_language": _doc(json.dumps({"tags": [ATLAS_TAG]}), info="risk_tags"),
    "info_trailing_word": _doc(json.dumps({"tags": [ATLAS_TAG]}), info="json risk_tags extra"),
    "exact_block_plus_near_miss": _tags_doc([ATLAS_TAG])
    + "\n"
    + _doc(json.dumps({"tags": [_tag(id="atlas-other")]}), info="json risk-tags"),
    "near_miss_before_exact_block": _doc(json.dumps({"tags": []}), info="JSON risk_tags")
    + "\n"
    + _tags_doc([ATLAS_TAG]),
    # Paths fnmatch cannot match as written.
    "path_dot_slash": _tags_doc([_tag(paths=["src/**", "./src/atlas/reports/**"])]),
    "path_brackets": _tags_doc([_tag(paths=["web/app/[id]/**"])]),
    "path_open_bracket_only": _tags_doc([_tag(paths=["web/app/[id/**"])]),
    "path_close_bracket_only": _tags_doc([_tag(paths=["web/app/id]/**"])]),
}


@pytest.mark.parametrize("name", sorted(MALFORMED))
def test_malformed_block_is_refused(name: str) -> None:
    with pytest.raises(InvalidRequestError) as caught:
        parse_risk_tags(MALFORMED[name])
    # Fixed text: the block's own content is never echoed.
    assert "atlas" not in str(caught.value)


def test_repository_project_context_parses_to_its_three_tags() -> None:
    root = Path(__file__).resolve().parents[2]
    text = (root / RISK_TAGS_PATH).read_text(encoding="utf-8")
    assert [tag.id for tag in parse_risk_tags(text)] == [
        "db-migrations",
        "cleanroom-stager",
        "mcp-and-auth-gate",
    ]


def test_dot_inside_a_path_is_accepted() -> None:
    tags = parse_risk_tags(_tags_doc([_tag(paths=["src/.config/**", "a./b"])]))
    assert tags[0].paths == ("src/.config/**", "a./b")


def test_match_risk_tags_is_sorted_and_deduplicated() -> None:
    tags = (
        RiskTag("zeta", ("src/atlas/**",)),
        RiskTag("alpha", ("src/atlas/reports/*.py", "docs/**")),
        RiskTag("unused", ("web/**",)),
    )
    paths = ["src/atlas/reports/summary.py", "src/atlas/reports/detail.py"]
    assert match_risk_tags(paths, tags) == ("alpha", "zeta")
    assert match_risk_tags(list(reversed(paths)), tuple(reversed(tags))) == ("alpha", "zeta")
    assert match_risk_tags([], tags) == ()


def test_match_is_case_sensitive() -> None:
    assert match_risk_tags(["SRC/ATLAS/x.py"], (RiskTag("t", ("src/atlas/**",)),)) == ()


def test_surface_commit_is_flagged() -> None:
    by_path = scan_commit(SHA_A, ["migrations/0007_atlas.sql"], "", ())
    assert by_path.surfaces == ("S1",)
    assert by_path.risk_tags == ()
    assert by_path.flagged
    by_diff = scan_commit(SHA_B, ["src/atlas/report.py"], "+    stripe.Charge.create()\n", ())
    assert by_diff.surfaces == ("S2",)
    assert by_diff.flagged


def test_tag_only_commit_is_flagged() -> None:
    tags = parse_risk_tags(_tags_doc([ATLAS_TAG]))
    paths = ["src/atlas/reports/summary.py"]
    diff = "+def total(rows):\n+    return len(rows)\n"
    assert classify_risk_surfaces(paths, diff) == ()
    scan = scan_commit(SHA_A, paths, diff, tags)
    assert scan.commit_sha == SHA_A
    assert scan.surfaces == ()
    assert scan.risk_tags == ("atlas-reports",)
    assert scan.flagged


def test_rename_is_matched_through_its_old_path() -> None:
    tags = (RiskTag("atlas-reports", ("src/atlas/reports/**",)),)
    # `--no-renames` lists a rename as a delete of the old path plus an add of the new one.
    paths = ["src/atlas/reports/summary.py", "src/atlas/archive/summary.py"]
    assert classify_risk_surfaces(paths, "") == ()
    scan = scan_commit(SHA_A, paths, "", tags)
    assert scan.risk_tags == ("atlas-reports",)
    assert scan.flagged


def test_rename_is_matched_through_its_new_path() -> None:
    tags = (RiskTag("atlas-reports", ("src/atlas/reports/**",)),)
    paths = ["src/atlas/archive/summary.py", "src/atlas/reports/summary.py"]
    assert scan_commit(SHA_A, paths, "", tags).risk_tags == ("atlas-reports",)


def test_empty_commit_is_unflagged() -> None:
    tags = (RiskTag("atlas-reports", ("src/atlas/reports/**",)),)
    scan = scan_commit(SHA_A, [], "", tags)
    assert scan.surfaces == ()
    assert scan.risk_tags == ()
    assert not scan.flagged


def test_unmatched_commit_is_unflagged() -> None:
    tags = (RiskTag("atlas-reports", ("src/atlas/reports/**",)),)
    assert not scan_commit(SHA_A, ["README.md"], "+atlas notes\n", tags).flagged


def test_scan_output_is_sorted_and_repeatable() -> None:
    tags = (RiskTag("zeta", ("src/atlas/**",)), RiskTag("alpha", ("src/**",)))
    paths = ["src/atlas/worker/auth.py", "migrations/0007.sql"]
    first = scan_commit(SHA_A, paths, "+refund\n", tags)
    assert first.surfaces == ("S1", "S2", "S3", "S5")
    assert first.risk_tags == ("alpha", "zeta")
    assert scan_commit(SHA_A, list(reversed(paths)), "+refund\n", tuple(reversed(tags))) == first


@pytest.mark.parametrize("sha", ["", "a" * 39, "a" * 41, "A" * 40, "g" * 40, "a" * 39 + "\n"])
def test_bad_commit_sha_is_refused(sha: str) -> None:
    with pytest.raises(InvalidRequestError):
        scan_commit(sha, [], "", ())
