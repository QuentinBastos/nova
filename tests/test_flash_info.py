"""Flash info parlé : texte du bulletin (lu tel quel, sans modèle de langue), bulletins gardés, notification à l'heure
réglée. Ni Kokoro ni réseau : la voix et les sources sont simulées, les données sont celles des tests (conftest)."""

import asyncio
import json
import shutil
import sys
import time
from datetime import datetime, timedelta

import numpy as np
import pytest
from starlette.testclient import TestClient

from backend import alerts, flash, main, morning_extras, work
from backend.config import settings

NOW = datetime(2026, 12, 22, 7, 0)


class _Voice:
    """Kokoro simulé : une seconde de silence par paragraphe."""

    def __init__(self, tts=True):
        self.tts, self.read = tts, []

    def availability(self):
        return {"stt": False, "tts": self.tts}

    async def speak_parts(self, parts, pause_s=0.6):
        self.read.append(list(parts))
        return np.zeros(24000 * len(parts), dtype="float32"), 24000


@pytest.fixture
def sources(monkeypatch):
    """Météo, agenda, rappels et titres simulés ; renvoie la voix, réglable."""
    shutil.rmtree(flash.folder(), ignore_errors=True)
    voice = _Voice()
    flash.setup(voice, main.memory)
    # Encodage MP3 simulé : soundfile vient avec la voix (facultative), absent de la CI.
    monkeypatch.setattr(flash, "_encode", lambda samples, rate, stem: (stem.with_suffix(".mp3").write_bytes(b"ID3")
                                                                      and stem.with_suffix(".mp3").name))
    monkeypatch.setattr(settings.user, "name", "Alex")

    def put(weather=None, agenda=None, news=(), due=()):
        async def w(_memory):
            return weather

        async def a(_now=None):
            return agenda

        async def n(count):
            return list(news)[:count]

        monkeypatch.setattr(morning_extras, "weather_today", w)
        monkeypatch.setattr(morning_extras, "agenda_today", a)
        monkeypatch.setattr(morning_extras, "news_items", n)
        monkeypatch.setattr(work, "todos_urgent", lambda: list(due))
    put()
    yield put, voice
    shutil.rmtree(flash.folder(), ignore_errors=True)


@pytest.mark.parametrize("h,m,said", [(7, 0, "7 heures"), (1, 5, "1 heure 5"), (12, 30, "midi 30"),
                                      (0, 0, "minuit"), (18, 45, "18 heures 45")])
def test_heures_dites(h, m, said):
    assert flash.hour_words(h, m) == said


def test_texte_lisible():
    assert flash.sayable('« Il ne faut pas »\u00a0: "vide"… hausse de 30%') == \
        "Il ne faut pas : vide. hausse de 30 pour cent"


def test_chapeau_coupe_a_la_phrase():
    text = "Première phrase assez courte. " + "Deuxième phrase " * 30 + "."
    assert flash.first_sentences(text, 100) == "Première phrase assez courte."
    endless = "mot " * 200
    cut = flash.first_sentences(endless, 100)
    assert len(cut) <= 101 and cut.endswith(".")


@pytest.mark.parametrize("weather,said", [
    ({"name": "Lyon", "low": -2, "high": 4, "sky": "grand soleil", "rain": 0},
     "La météo à Lyon : grand soleil, de moins 2 à 4 degrés."),
    ({"name": "Lyon", "low": 6, "high": 8, "sky": "pluie", "rain": 70},
     "La météo à Lyon : pluie, de 6 à 8 degrés, 70 pour cent de risque."),
    ({"name": "Lyon", "low": 6, "high": 8, "sky": "pluie", "rain": 100}, "La météo à Lyon : pluie, de 6 à 8 degrés."),
    ({"name": "", "low": 5, "high": 5, "sky": "couvert", "rain": 40},
     "La météo : couvert, 5 degrés, et un risque de pluie de 40 pour cent."),
    (None, ""),
])
def test_meteo_dite(weather, said):
    assert flash.weather_words(weather) == said


def test_agenda_dit():
    assert flash.agenda_words(None) == ""                     # Thunderbird fermé : on n'en parle pas
    assert flash.agenda_words([]) == "Rien à ton agenda aujourd'hui."
    assert flash.agenda_words([{"time": "", "title": "Anniversaire de Léa"},
                               {"time": "09h30", "title": "Dentiste"}]) == \
        "À ton agenda : Anniversaire de Léa toute la journée ; à 9 heures 30, Dentiste."


def test_rappels_dits(monkeypatch):
    monkeypatch.setattr(work, "todo_bucket", lambda t: t["b"])
    due = [{"title": "Payer la cantine", "b": "retard"},
           {"title": "Appeler le garage (commande 95AILAMWE4IZY)", "b": "aujourd'hui"}]
    assert flash.todo_words(due) == \
        "Côté rappels, 1 en retard et 1 pour aujourd'hui : Payer la cantine et Appeler le garage."
    assert flash.todo_words([]) == ""


def test_article_sans_chapeau_qui_repete_le_titre():
    assert flash.article_words({"title": "Grève à la SNCF", "summary": "Grève à la SNCF demain"}) == "Grève à la SNCF."
    assert flash.article_words({"title": "Grève à la SNCF ?", "summary": "Trois lignes touchées"}) == \
        "Grève à la SNCF ? Trois lignes touchées."


def test_bulletin_dans_l_ordre(sources):
    put, _voice = sources
    put(weather={"name": "Lyon", "low": 3, "high": 9, "sky": "éclaircies", "rain": 10}, agenda=[],
        news=[{"title": "Titre un", "summary": "Chapeau un."}, {"title": "Titre deux", "summary": ""}])
    parts, has = asyncio.run(flash.script(NOW))
    assert parts == [
        "Bonjour Alex. Nous sommes le mardi 22 décembre, il est 7 heures. Voici ton flash info.",
        "La météo à Lyon : éclaircies, de 3 à 9 degrés.",
        "Rien à ton agenda aujourd'hui.",
        "Les titres de l'actualité.",
        "Titre un. Chapeau un.",
        "Titre deux.",
        "C'était ton flash info. Bonne journée !",
    ]
    assert flash.describe(has) == "la météo, ton agenda et 2 titres de l'actualité"


def test_bulletin_sans_aucune_source(sources):
    parts, has = asyncio.run(flash.script(datetime(2026, 12, 1, 19, 5)))
    assert parts == ["Bonjour Alex. Nous sommes le mardi 1er décembre, il est 19 heures 5. Voici ton flash info.",
                     "C'était ton flash info. Bonne soirée !"]
    assert flash.describe(has) == "les nouvelles"


def test_bulletin_garde_puis_retrouve(sources):
    put, voice = sources
    put(news=[{"title": "Titre un", "summary": ""}])
    meta = asyncio.run(flash.build(NOW))
    assert meta["id"] == "20261222-0700" and meta["seconds"] == 4 and meta["audio"] == "20261222-0700.mp3"
    assert flash.latest() == meta == flash.get("20261222-0700")
    assert flash.audio_file("20261222-0700").is_file()
    # Deuxième demande aussitôt (notification puis bouton) : le même bulletin, pas une seconde lecture.
    assert asyncio.run(flash.build(datetime(2026, 12, 22, 7, 1)))["id"] == "20261222-0700"
    assert len(voice.read) == 1
    for bad in ("../secret", "20261222-0700.json", ""):
        assert flash.get(bad) is None and flash.audio_file(bad) is None


def test_vieux_bulletins_effaces(sources):
    old = flash.folder()
    old.mkdir(parents=True, exist_ok=True)
    (old / "20261201-0700.json").write_text(json.dumps({"id": "20261201-0700", "made_at": 0}))
    (old / "20261201-0700.mp3").write_bytes(b"x")
    (old / "notes.txt").write_text("à garder")
    asyncio.run(flash.build(NOW))
    assert sorted(p.name for p in old.iterdir() if not p.name.startswith("20261222")) == ["notes.txt"]


def test_sans_voix_pas_de_flash(sources):
    _put, voice = sources
    voice.tts = False
    with pytest.raises(RuntimeError):
        asyncio.run(flash.build(NOW))


def test_notification_ouvre_le_flash(sources, monkeypatch):
    sent = []

    async def fake(title, body, url, tag, reply=None, **_k):
        sent.append((title, body, url, tag))

    monkeypatch.setattr(alerts, "_notify", fake)
    put, _voice = sources
    put(news=[{"title": "Titre un", "summary": ""}])
    meta = asyncio.run(alerts.send_flash())
    title, body, url, tag = sent[0]
    assert title.startswith("Ton flash info")
    assert url == f"/?flash={meta['id']}" and tag == "flash"
    assert body.startswith("À écouter (") and body.endswith(" : 1 titre de l'actualité")
    assert "Titre un" not in body                       # rien du contenu sur l'écran verrouillé


def test_reglage_et_api(sources, monkeypatch):
    alerts.setup(main.memory)
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                        headers={"X-Nova": "1"})
    assert client.get("/api/notify/settings").json()["flash_time"] == ""      # éteint par défaut
    assert client.post("/api/notify/settings", json={"flash_time": "7h"}).status_code == 400
    r = client.post("/api/notify/settings", json={"flash_time": "07:00"}).json()
    assert r["flash_time"] == "07:00" and r["flash_voice"] is True
    assert client.get("/api/flash").json() == {"voice": True, "flash": None, "building": False, "error": ""}
    # Préparé en tâche de fond (Voxtral lit en 2 à 3 min, plus que ce qu'attend le relais du Studio).
    jobs = []
    monkeypatch.setattr(flash, "start", lambda job=None: jobs.append(job) or True)
    assert client.post("/api/flash", json={}).json() == {"started": True, "voice": "kokoro"}
    assert client.post("/api/notify/flash").json()["started"] is True
    assert jobs == [None, alerts.send_flash]
    made = asyncio.run(flash.build(NOW))
    assert client.get("/api/flash").json()["flash"]["id"] == made["id"]
    assert client.get(f"/api/flash/{made['id']}").json()["parts"] == made["parts"]
    audio = client.get(f"/api/flash/{made['id']}/audio")
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mpeg"
    assert client.get("/api/flash/20200101-0700/audio").status_code == 404
    client.post("/api/notify/settings", json={"flash_time": ""})


def test_tache_de_fond_une_a_la_fois(sources):
    """start() : un seul bulletin à la fois ; l'échec reste lisible par le Studio qui l'attendait."""
    async def scenario():
        gate = asyncio.Event()

        async def slow():
            await gate.wait()
            raise RuntimeError("voix en panne")

        assert flash.start(slow) is True
        assert flash.start(slow) is False and flash.state()["building"] is True
        gate.set()
        await asyncio.sleep(0.01)
        return flash.state()

    assert asyncio.run(scenario()) == {"building": False, "error": "voix en panne"}


FAKE_MLX = """import json, sys, wave
job = json.load(sys.stdin)
if job["voice"] == "panne":
    sys.exit("modèle introuvable")
with wave.open(sys.argv[1], "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
    w.writeframes(b"\\0\\0" * 24000 * len(job["parts"]))
print(json.dumps({"seconds": len(job["parts"])}))
"""


@pytest.fixture
def mlx(monkeypatch, tmp_path):
    """Voix de mlx-audio simulée : un vrai processus (ce Python), une seconde de silence par paragraphe."""
    script = tmp_path / "tts_mlx.py"
    script.write_text(FAKE_MLX, encoding="utf-8")   # Windows : sinon cp1252, que Python refuse de lire
    monkeypatch.setattr(flash, "MLX_SCRIPT", script)
    monkeypatch.setattr(settings.voice, "flash_python", sys.executable)

    def voice(name):
        monkeypatch.setattr(settings.voice, "flash_voice", name)
    return voice


def test_voix_voxtral_choisie(sources, mlx):
    put, kokoro = sources
    put(news=[{"title": "Titre un", "summary": ""}])
    mlx("fr_female")
    assert flash.voice_name() == "fr_female"
    meta = asyncio.run(flash.build(NOW))
    assert meta["voice"] == "fr_female" and meta["seconds"] == 4 and kokoro.read == []
    assert not (flash.folder() / ".lecture.wav").exists()


def test_voxtral_en_panne_kokoro_prend_le_relais(sources, mlx):
    _put, kokoro = sources
    mlx("panne")
    meta = asyncio.run(flash.build(NOW))
    assert meta["voice"] == "kokoro" and len(kokoro.read) == 1


def test_voxtral_seule_et_en_panne(sources, mlx):
    _put, kokoro = sources
    kokoro.tts = False
    mlx("panne")
    assert flash.available()                 # une voix est réglée…
    with pytest.raises(RuntimeError, match="modèle introuvable"):
        asyncio.run(flash.build(NOW))        # …mais ne lit rien : pas de bulletin muet


def test_sans_python_de_mlx_audio_kokoro(sources, monkeypatch):
    monkeypatch.setattr(settings.voice, "flash_voice", "fr_female")
    monkeypatch.setattr(settings.voice, "flash_python", "/nulle/part/python")
    assert flash.voice_name() == "kokoro"


def test_heure_venue_une_fois_par_jour(sources, monkeypatch):
    """La boucle quotidienne : partie à l'heure, pas deux fois le même jour."""
    alerts.setup(main.memory)
    main.memory.kv_set("flash_time", time.strftime("%H:%M"))
    main.memory.kv_set("flash_sent", "")
    calls = []

    async def send():
        calls.append(1)

    async def stop(_s):
        raise asyncio.CancelledError

    monkeypatch.setattr(alerts, "send_flash", send)
    monkeypatch.setattr(alerts.asyncio, "sleep", stop)
    for _ in range(2):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(alerts._daily_forever("flash_time", "flash_sent", alerts.send_flash, "flash info"))
    assert calls == [1]
    main.memory.kv_set("flash_time", "")


def test_en_semaine_seulement(sources, monkeypatch):
    """« En semaine seulement » : ni flash ni résumé le samedi et le dimanche, rien de changé en semaine ; éteint par
    défaut (tous les jours, comme avant)."""
    from datetime import datetime as real

    alerts.setup(main.memory)
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                        headers={"X-Nova": "1"})
    got = client.get("/api/notify/settings").json()
    assert got["flash_weekdays"] is False and got["morning_weekdays"] is False
    r = client.post("/api/notify/settings", json={"flash_weekdays": True}).json()
    assert r["flash_weekdays"] is True and r["morning_weekdays"] is False
    assert alerts.weekend_off(True, real(2026, 12, 26, 7)) and alerts.weekend_off(True, real(2026, 12, 27, 7))
    assert not alerts.weekend_off(True, real(2026, 12, 28, 7)) and not alerts.weekend_off(False, real(2026, 12, 26, 7))

    main.memory.kv_set("flash_time", "07:00")
    calls = []

    async def send():
        calls.append(1)

    async def stop(_s):
        raise asyncio.CancelledError

    monkeypatch.setattr(alerts.asyncio, "sleep", stop)
    for day, expected in ((26, []), (28, [1])):      # samedi : rien ; lundi : parti
        main.memory.kv_set("flash_sent", "")

        class Fixed(real):
            at = real(2026, 12, day, 7, 5)

            @classmethod
            def now(cls, tz=None):
                return cls.at

        monkeypatch.setattr(alerts, "datetime", Fixed)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(alerts._daily_forever("flash_time", "flash_sent", send, "flash info"))
        assert calls == expected
    client.post("/api/notify/settings", json={"flash_weekdays": False, "flash_time": ""})


RADIO = {"title": "Le journal de 07h00 du mardi 22 décembre 2026", "station": "France Inter",
         "url": "https://radiofrance-podcast.net/journal.m4a", "published": NOW, "seconds": 771}


def test_vrai_journal_apres_la_partie_de_nova(sources, monkeypatch):
    put, kokoro = sources
    put(news=[{"title": "Titre lu par Nova", "summary": ""}], weather={"name": "Lyon", "low": 3, "high": 9,
                                                                         "sky": "pluie", "rain": 90})

    async def episode(_now):
        return RADIO

    async def audio(radio, rate):
        assert radio is RADIO and rate == 24000
        return np.zeros(24000 * 5, dtype="float32")

    monkeypatch.setattr(morning_extras, "radio_episode", episode)
    monkeypatch.setattr(flash, "_radio_audio", audio)
    meta = asyncio.run(flash.build(NOW))
    spoken = kokoro.read[0]
    assert spoken[-1] == "Place au journal de France Inter." and "Titre lu par Nova." not in spoken
    assert meta["parts"][-1] == "▶ Le journal de 07h00 du mardi 22 décembre 2026 (France Inter)"
    assert meta["seconds"] == len(spoken) + 5           # la voix de Nova puis le journal, d'un seul tenant
    assert meta["contains"] == "la météo et le journal de France Inter"


def test_journal_injoignable_titres_lus_par_nova(sources, monkeypatch):
    put, kokoro = sources
    put(news=[{"title": "Titre lu par Nova", "summary": ""}])

    async def episode(_now):
        return RADIO

    async def down(radio, rate):
        raise OSError("coupé")

    monkeypatch.setattr(morning_extras, "radio_episode", episode)
    monkeypatch.setattr(flash, "_radio_audio", down)
    meta = asyncio.run(flash.build(NOW))
    assert "Titre lu par Nova." in kokoro.read[0] and not meta["parts"][-1].startswith("▶")
    assert meta["parts"][-1] == "C'était ton flash info. Bonne journée !"


def _podcast(*items):
    body = "".join(f"<item><title>{t}</title><pubDate>{d}</pubDate><itunes:duration>{dur}</itunes:duration>"
                   f'<enclosure url="{u}" type="audio/mp4"/></item>' for t, d, dur, u in items)
    return ('<?xml version="1.0"?><rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" version="2.0">'
            f"<channel><title>Journal</title><itunes:author>France Inter</itunes:author>{body}</channel></rss>").encode()


def test_journal_le_plus_recent_du_jour(monkeypatch):
    from datetime import UTC

    def rfc(local):
        return datetime.fromisoformat(local).astimezone(UTC).strftime("%a, %d %b %Y %H:%M:%S +0000")

    feeds = {
        "https://r/6h30": _podcast(("Journal de 6h30", rfc("2026-12-22T06:30"), "00:12:13", "https://a/630.m4a"),
                                   ("Journal d'hier", rfc("2026-12-21T06:30"), "12:00", "https://a/hier.m4a")),
        "https://r/7h": _podcast(("Journal de 7h", rfc("2026-12-22T07:00"), "771", "https://a/7.m4a")),
        "https://r/8h": _podcast(("Journal de 8h (pas encore)", rfc("2026-12-22T08:00"), "1057", "https://a/8.m4a")),
        "https://r/panne": OSError("coupé"),
    }

    async def fetch(url):
        if isinstance(feeds[url], Exception):
            raise feeds[url]
        return feeds[url]

    monkeypatch.setattr(morning_extras, "_feed_bytes", fetch)
    monkeypatch.setattr(settings.news, "radio", list(feeds))
    # À 7 h 05 : celui de 7 h (pas celui de 8 h, à venir ; pas celui d'hier) ; à 7 h, celui de 6 h 30.
    got = asyncio.run(morning_extras.radio_episode(datetime(2026, 12, 22, 7, 5)))
    assert (got["title"], got["station"], got["url"], got["seconds"]) == \
        ("Journal de 7h", "France Inter", "https://a/7.m4a", 771)
    assert asyncio.run(morning_extras.radio_episode(datetime(2026, 12, 22, 6, 59)))["title"] == "Journal de 6h30"
    assert asyncio.run(morning_extras.radio_episode(datetime(2026, 12, 23, 7, 0))) is None
    monkeypatch.setattr(settings.news, "radio", [])
    assert asyncio.run(morning_extras.radio_episode(datetime(2026, 12, 22, 7, 5))) is None


class _Kv:
    def __init__(self):
        self.data: dict = {}

    def kv_get(self, key, default=None):
        return self.data.get(key, default)

    def kv_set(self, key, value):
        self.data[key] = value


def test_une_seule_notification_le_matin(sources, monkeypatch):
    # Le flash du jour parti, le résumé du matin programmé ne repart pas ; « Essayer maintenant » le donne toujours.
    sent = []

    async def fake(title, body, url, tag, reply=None, **_k):
        sent.append(tag)

    async def summary():
        return {"title": "Bonjour", "body": "Résumé"}

    kv = _Kv()
    monkeypatch.setattr(alerts, "_memory", kv)
    monkeypatch.setattr(alerts, "_notify", fake)
    monkeypatch.setattr(alerts, "morning_summary", summary)
    put, _voice = sources
    put(news=[{"title": "Titre un", "summary": ""}])
    assert asyncio.run(alerts.send_morning_unless_flash()) is not None       # pas encore de flash : il part
    asyncio.run(alerts.send_flash())
    assert asyncio.run(alerts.send_morning_unless_flash()) is None           # flash parti : sauté
    asyncio.run(alerts.send_morning())                                       # « Essayer maintenant »
    assert sent == ["morning", "flash", "morning"]


def test_resume_du_matin_arrive_nulle_part_retente(sources, monkeypatch):
    """Téléphone injoignable à l'heure du résumé (Wi-Fi pas revenu) : pas marqué envoyé, il repart au tour
    suivant ; et un flash arrivé nulle part ne supprime plus le résumé du jour."""
    alerts.setup(main.memory)
    main.memory.kv_set("morning_time", time.strftime("%H:%M"))
    main.memory.kv_set("morning_sent", "")
    main.memory.kv_set(alerts.FLASH_DELIVERED, "")
    arrived = iter([False, True])
    calls = []

    async def notify(*_a, **_k):
        calls.append(1)
        return next(arrived)

    async def summary():
        return {"title": "Bonjour", "body": "rien"}

    async def stop(_s):
        raise asyncio.CancelledError

    monkeypatch.setattr(alerts, "_notify", notify)
    monkeypatch.setattr(alerts, "morning_summary", summary)
    monkeypatch.setattr(alerts.asyncio, "sleep", stop)
    for _ in range(3):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(alerts._daily_forever("morning_time", "morning_sent", alerts.send_morning_unless_flash,
                                              "résumé du matin"))
    assert len(calls) == 2                                   # raté, retenté, puis plus rien (marqué)
    assert main.memory.kv_get("morning_sent") == time.strftime("%Y-%m-%d")

    async def nowhere(*_a, **_k):
        return False

    async def build(*_a, **_k):
        return {"id": "f1", "at": time.strftime("%Y-%m-%dT07:00"), "seconds": 60, "contains": "météo"}

    monkeypatch.setattr(alerts, "_notify", nowhere)
    monkeypatch.setattr(flash, "build", build)
    asyncio.run(alerts.send_flash())
    assert main.memory.kv_get(alerts.FLASH_DELIVERED) == ""   # le résumé garde sa chance
    main.memory.kv_set("morning_time", "")


def test_le_resume_attend_le_flash_en_preparation(sources, monkeypatch):
    """Flash et résumé dans la même minute (ou rattrapés ensemble au réveil) : le résumé attend que le flash parte,
    puis se tait ; un flash hors de sa fenêtre (heure passée depuis plus d'une heure) ne le fait pas attendre."""
    alerts.setup(main.memory)
    today = time.strftime("%Y-%m-%d")
    main.memory.kv_set("flash_time", time.strftime("%H:%M"))
    main.memory.kv_set("flash_sent", "")
    main.memory.kv_set(alerts.FLASH_DELIVERED, "")
    waits = []
    sent = []

    async def flash_part_pendant_l_attente(_s):
        waits.append(1)
        main.memory.kv_set(alerts.FLASH_DELIVERED, today)   # la boucle du flash finit pendant ce temps

    async def notify(*_a, **_k):
        sent.append(1)
        return True

    async def summary():
        return {"title": "Bonjour", "body": "rien"}

    monkeypatch.setattr(alerts.asyncio, "sleep", flash_part_pendant_l_attente)
    monkeypatch.setattr(alerts, "_notify", notify)
    monkeypatch.setattr(alerts, "morning_summary", summary)
    assert asyncio.run(alerts.send_morning_unless_flash()) is None    # sauté : le flash est arrivé
    assert waits == [1] and sent == []
    # Flash réglé il y a deux heures, jamais parti : sa fenêtre est passée, le résumé part sans attendre.
    main.memory.kv_set(alerts.FLASH_DELIVERED, "")
    earlier = datetime.now() - timedelta(hours=2)
    main.memory.kv_set("flash_time", earlier.strftime("%H:%M"))
    waits.clear()
    if earlier.date() == datetime.now().date():
        assert asyncio.run(alerts.send_morning_unless_flash()) == {"title": "Bonjour", "body": "rien"}
        assert waits == [] and sent == [1]
    main.memory.kv_set("flash_time", "")


def test_resume_retente_sans_seconde_banniere_et_flash_attendu_hors_fenetre(sources, monkeypatch):
    """Résumé retenté (téléphone injoignable au premier essai) : la bannière de la machine ne repart pas ; et un
    flash dû au début de l'attente est attendu même si sa fenêtre d'une heure se ferme pendant sa préparation."""
    from backend import oskit, push

    alerts.setup(main.memory)
    alerts._morning_done.clear()
    main.memory.kv_set("flash_time", "")
    main.memory.kv_set(alerts.FLASH_DELIVERED, "")
    calls = []
    phones = iter([0, 1])

    async def machine(*_a, **_k):
        calls.append("machine")
        return True

    async def phone(*_a, **_k):
        calls.append("push")
        return next(phones)

    async def summary():
        return {"title": "Bonjour", "body": "rien"}

    monkeypatch.setattr(oskit, "notify", machine)
    monkeypatch.setattr(push, "send_all", phone)
    monkeypatch.setattr(push, "active_count", lambda: 1)
    monkeypatch.setattr(alerts, "morning_summary", summary)
    assert asyncio.run(alerts.send_morning_unless_flash()) is False      # téléphone injoignable
    assert asyncio.run(alerts.send_morning_unless_flash()) == {"title": "Bonjour", "body": "rien"}
    assert calls == ["push", "machine", "push"]                           # une seule bannière

    # Flash dû au départ, fenêtre fermée pendant l'attente : on l'attend quand même, puis le résumé se tait.
    pending = iter([True])
    monkeypatch.setattr(alerts, "_flash_pending", lambda _now: next(pending, False))
    rounds = []

    async def wait(_s):
        rounds.append(1)
        if len(rounds) == 2:
            main.memory.kv_set(alerts.FLASH_DELIVERED, time.strftime("%Y-%m-%d"))

    monkeypatch.setattr(alerts.asyncio, "sleep", wait)
    assert asyncio.run(alerts.send_morning_unless_flash()) is None
    assert len(rounds) == 2
    main.memory.kv_set(alerts.FLASH_DELIVERED, "")
