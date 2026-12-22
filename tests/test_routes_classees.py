"""Chaque route du backend est classée : une route ajoutée (par toi ou par une IA) sans y penser fait échouer ce test.

Lecture (GET) : protégée par l'appairage, sauf les routes ouvertes, dont la liste ne change pas sans le dire ici.
Écriture : un navigateur peut envoyer un POST « simple » (formulaire, texte) depuis n'importe quelle page sans
demander la permission. Une route POST doit donc soit lire du JSON (FastAPI refuse un autre type de contenu), soit
exiger l'en-tête X-Nova (_GUARDED_POST), soit figurer ci-dessous avec la raison de son exception. PATCH, PUT et
DELETE ne sont jamais « simples » : le navigateur demande d'abord la permission, que Nova ne donne pas.
"""

from fastapi.params import File, Form
from fastapi.routing import APIRoute, APIWebSocketRoute

from backend import main

# Routes ouvertes sans appareil appairé : ce qu'il faut pour savoir s'il faut s'appairer, et s'appairer.
# Retour de Spotify : arrive dans un navigateur que Nova ne connaît pas ; sans effet sans l'état à usage unique et le
# secret PKCE (backend/spotify.py).
OPEN = {"/", "/api/health", "/api/pair/status", "/api/pair/claim", "/api/pair/local", "/api/spotify/callback"}

# POST sans X-Nova ni corps JSON déclaré, et pourquoi c'est voulu.
EXEMPT_POST = {
    "/ollama/api/show": "API Ollama pour clients tiers : read_json refuse tout ce qui n'est pas application/json",
    "/ollama/api/chat": "API Ollama pour clients tiers : read_json refuse tout ce qui n'est pas application/json",
    "/v1/chat/completions": "API OpenAI pour clients tiers : read_json refuse tout ce qui n'est pas application/json",
    "/v1/audio/speech": "API OpenAI pour clients tiers : read_json refuse tout ce qui n'est pas application/json",
    "/v1/audio/transcriptions": "multipart pour clients tiers ; un formulaire forgé lance une transcription "
                                "sans pouvoir en lire le résultat (voir _GUARDED_POST)",
}


def _routes() -> list[APIRoute]:
    out: list[APIRoute] = []
    for r in main.app.routes:
        inner = getattr(r, "original_router", None)   # routeur inclus (/ollama, /v1)
        if inner is not None:
            out += [x for x in inner.routes if isinstance(x, APIRoute)]
        elif isinstance(r, APIRoute):
            out.append(r)
    return out


def _form(route: APIRoute) -> bool:
    return any(isinstance(getattr(p, "field_info", None), (Form, File)) for p in route.dependant.body_params)


def test_les_routes_sont_trouvees():
    paths = {r.path for r in _routes()}
    assert {"/api/status", "/api/update", "/ollama/api/chat", "/v1/chat/completions"} <= paths
    assert any(isinstance(r, APIWebSocketRoute) for r in main.app.routes)


def test_routes_ouvertes_sans_appairage():
    assert main._OPEN_PATHS == OPEN, "liste des routes ouvertes changée : mets à jour OPEN en connaissance de cause"


def test_chaque_post_est_protege_ou_explique():
    unclassified = []
    for r in _routes():
        if "POST" not in r.methods or r.path in OPEN:
            continue
        guarded = r.path.startswith(main._GUARDED_POST)
        json_body = bool(r.dependant.body_params) and not _form(r)
        if guarded or json_body or r.path in EXEMPT_POST:
            continue
        unclassified.append(r.path)
    assert not unclassified, (
        f"POST sans protection : {unclassified}. Ajoute le préfixe à _GUARDED_POST (backend/main.py), lis un "
        "corps JSON, ou explique l'exception dans EXEMPT_POST")


def test_formulaire_toujours_garde():
    """Un formulaire (multipart) passe sans demande de permission : il doit exiger X-Nova, sauf exception écrite."""
    loose = [r.path for r in _routes() if "POST" in r.methods and _form(r)
             and not r.path.startswith(main._GUARDED_POST) and r.path not in EXEMPT_POST]
    assert not loose, f"formulaire sans X-Nova : {loose}"


def test_exceptions_encore_utiles():
    """Une exception dont la route a disparu ou est devenue protégée est à retirer."""
    posts = {r.path: r for r in _routes() if "POST" in r.methods}
    for path in EXEMPT_POST:
        assert path in posts, f"{path} n'existe plus : retire-la d'EXEMPT_POST"
        r = posts[path]
        assert not path.startswith(main._GUARDED_POST), f"{path} est gardée : retire-la d'EXEMPT_POST"
        assert not (r.dependant.body_params and not _form(r)), f"{path} lit du JSON : retire-la d'EXEMPT_POST"
