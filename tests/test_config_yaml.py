"""config.yaml et config.example.yaml décrivent bien les réglages de config.py : pydantic ignore en silence une
clé inconnue, donc une faute de frappe (ou un réglage renommé) n'y aurait plus aucun effet sans que personne le
voie."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import BaseModel

from backend.config import Settings

ROOT = Path(__file__).resolve().parents[1]


def _unknown(model: type[BaseModel], data: dict, path: str = "") -> list[str]:
    out = []
    for key, value in (data or {}).items():
        field = model.model_fields.get(key)
        if field is None:
            out.append(path + key)
            continue
        ann = field.annotation
        if isinstance(value, dict) and isinstance(ann, type) and issubclass(ann, BaseModel):
            out += _unknown(ann, value, f"{path}{key}.")
    return out


@pytest.mark.parametrize("name", ["config.yaml", "config.example.yaml"])
def test_chaque_cle_du_yaml_existe_dans_config_py(name):
    data = yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))
    assert _unknown(Settings, data) == []


def test_chaque_section_de_config_py_est_dans_config_yaml():
    data = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert sorted(set(Settings.model_fields) - set(data)) == []
