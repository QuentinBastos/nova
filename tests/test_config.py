from pathlib import Path

from backend.config import deep_merge, load_settings


def test_deep_merge_fusionne_les_dictionnaires_et_remplace_le_reste():
    base = {"a": {"x": 1, "y": 2}, "l": [1, 2], "s": "base"}
    over = {"a": {"y": 3}, "l": [9], "s": "local"}
    assert deep_merge(base, over) == {"a": {"x": 1, "y": 3}, "l": [9], "s": "local"}


def test_couches_de_config(tmp_path: Path):
    (tmp_path / "base.yaml").write_text("user:\n  name: ''\nmac:\n  label: Base\n  model: m1\n", encoding="utf-8")
    (tmp_path / "local.yaml").write_text("user:\n  name: Camille\nmac:\n  model: m2\n", encoding="utf-8")
    s = load_settings(tmp_path / "base.yaml", tmp_path / "local.yaml")
    assert s.user.name == "Camille"
    assert s.mac.label == "Base" and s.mac.model == "m2"


def test_sans_depot_pas_de_tickets(tmp_path: Path):
    (tmp_path / "base.yaml").write_text("work:\n  github_repo: ''\n", encoding="utf-8")
    s = load_settings(tmp_path / "base.yaml", tmp_path / "absent.yaml")
    assert not s.work.enabled
