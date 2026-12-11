import pytest

from backend import devices


def test_jeton_et_verification():
    token, dev = devices.register("Téléphone de test")
    assert devices.verify(token)["id"] == dev["id"]
    assert devices.verify("faux") is None
    assert devices.rename(dev["id"], "Pixel")["label"] == "Pixel"
    assert devices.revoke(dev["id"]) and devices.verify(token) is None


def test_code_usage_unique_et_limites():
    code = devices.new_code()["code"]
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert devices.claim(wrong, "x", "attaquant") is None
    assert devices.claim(code, "x", "attaquant") is None          # client bloqué après 5 erreurs
    assert devices.claim("١٢٣٤٥٦", "x", "autre") is None            # chiffres non ASCII : refus, pas d'erreur
    got = devices.claim(code, "Téléphone", "telephone")
    assert got is not None
    assert devices.claim(code, "x", "encore") is None               # usage unique


def test_fichier_illisible_jamais_ecrase(data_dir):
    token, _ = devices.register("A")
    path = data_dir / "devices.json"
    saved = path.read_text(encoding="utf-8")
    path.write_text("{corrompu", encoding="utf-8")
    try:
        assert devices.verify(token) is None
        with pytest.raises(devices.DevicesUnreadable):
            devices.register("B")
        assert path.read_text(encoding="utf-8") == "{corrompu"
    finally:
        path.write_text(saved, encoding="utf-8")
