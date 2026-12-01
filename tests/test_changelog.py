from migrator.changelog import parse_changelog

NOTES = """# Release notes
## Removed
- `np.product` was removed. Use `np.prod` instead.
- `np.msort` was removed. Use `np.sort(a, axis=0)` instead.
- `np.find_common_type` was removed. Use `np.promote_types` or `np.result_type` instead.
Plain prose mentioning `np.oldthing` is not an entry.
## Deprecations
- `numpy.trapz` is deprecated. Use `numpy.trapezoid` instead.
"""


def rules(tmp_path):
    path = tmp_path / "notes.md"
    path.write_text(NOTES, encoding="utf-8")
    return {r.old: r for r in parse_changelog(path, "numpy")}


def test_simple_rename_is_a_rule_fix(tmp_path):
    r = rules(tmp_path)["product"]
    assert (r.new, r.kind, r.source_line) == ("prod", "removed", 3)


def test_replacement_with_arguments_goes_to_the_llm(tmp_path):
    assert rules(tmp_path)["msort"].new is None


def test_two_alternatives_go_to_the_llm(tmp_path):
    assert rules(tmp_path)["find_common_type"].new is None


def test_prose_lines_are_ignored(tmp_path):
    assert "oldthing" not in rules(tmp_path)


def test_heading_sets_kind_and_full_module_name_works(tmp_path):
    r = rules(tmp_path)["trapz"]
    assert (r.new, r.kind) == ("trapezoid", "deprecated")
