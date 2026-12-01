from migrator.impact import ImpactMap

FILES = {
    "shop/__init__.py": "",
    "shop/pricing.py": "def price():\n    return 1\n",
    "shop/sales.py": "def total():\n    return 2\n",
    "shop/reports.py": "from .pricing import price\n",
    "tests/test_pricing.py": "from shop.pricing import price\n",
    "tests/test_sales.py": "from shop.sales import total\n",
    "tests/test_reports.py": "import shop.reports\n",
}


def project(tmp_path, files):
    for rel, src in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(src, encoding="utf-8")
    return tmp_path


def test_direct_and_indirect_users_are_selected(tmp_path):
    impact = ImpactMap(project(tmp_path, FILES))
    assert impact.affected_tests("shop/pricing.py") == {"tests/test_pricing.py", "tests/test_reports.py"}
    assert impact.affected_tests("shop/sales.py") == {"tests/test_sales.py"}


def test_a_conftest_that_uses_the_change_forces_the_full_suite(tmp_path):
    impact = ImpactMap(project(tmp_path, {**FILES, "tests/conftest.py": "from shop.sales import total\n"}))
    assert impact.affected_tests("shop/sales.py") is None
    assert impact.affected_tests("shop/pricing.py") == {"tests/test_pricing.py", "tests/test_reports.py"}


def test_an_unparseable_source_file_forces_the_full_suite(tmp_path):
    impact = ImpactMap(project(tmp_path, {**FILES, "shop/broken.py": "def (:\n"}))
    assert impact.affected_tests("shop/sales.py") is None
