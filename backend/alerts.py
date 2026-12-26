"""Alertes : ce qui mérite une notification sans que tu regardes le Studio.

- Fin d'une session « Confier à Claude » (finie, échouée, ou qui attend ta réponse : question ou demande d'accord
  à la fin, voir awaiting.py), ou d'une tâche de plus de 3 minutes. Une session arrêtée (bouton « Arrêter »,
  relance du backend) ne notifie pas.
- Un agent (Claude, Gemini, outil) passe un ticket à « bloqué » ; quand c'est toi, pas d'alerte.
- Le PC à GPU cesse de répondre sans que Nova l'ait endormi, puis répond de nouveau (presence.py).
- Résumé du matin à l'heure choisie : tâches du jour ou en retard, tickets, ce que les agents ont fait cette nuit.
- Flash info parlé à l'heure choisie (flash.py) : la notification l'ouvre dans le Studio, qui le lit.
- Nouvelle version de Nova (vérification horaire, une alerte par version, seulement si « Mettre à jour » marche).

Les réglages vivent dans la base (Réglages > Notifications), sans redémarrage : `notify_agents` (vrai par
défaut), `morning_time` (« 08:00 », vide = pas de résumé) et `flash_time` (vide par défaut = pas de flash).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from . import feries, flash, morning_extras, oskit, push, work
from .config import settings
from .presence import Presence, when

log = logging.getLogger("nova.alerts")

LONG_TASK_S = 180
_memory: Any = None


def setup(memory: Any) -> None:
    global _memory
    _memory = memory


def get_settings() -> dict[str, Any]:
    return {
        "agents": bool(_memory.kv_get("notify_agents", True)) if _memory else True,
        "morning_time": str(_memory.kv_get("morning_time", "08:00") or "") if _memory else "",
        "flash_time": str(_memory.kv_get("flash_time", "") or "") if _memory else "",
        # « En semaine seulement » : rien le samedi ni le dimanche (par défaut, tous les jours).
        "morning_weekdays": bool(_memory.kv_get("morning_weekdays", False)) if _memory else False,
        "flash_weekdays": bool(_memory.kv_get("flash_weekdays", False)) if _memory else False,
        "flash_voice": flash.available(),
        # PC à GPU qui disparaît ou revient (null : aucun PC configuré, rien à régler).
        "desktop": (bool(_memory.kv_get("notify_desktop", True)) if _memory else True) if settings.desktop.enabled
        else None,
    }


def save_settings(agents: bool | None = None, morning_time: str | None = None,
                  flash_time: str | None = None, morning_weekdays: bool | None = None,
                  flash_weekdays: bool | None = None, desktop: bool | None = None) -> dict[str, Any]:
    if agents is not None:
        _memory.kv_set("notify_agents", bool(agents))
    for key, on in (("morning_weekdays", morning_weekdays), ("flash_weekdays", flash_weekdays),
                    ("notify_desktop", desktop)):
        if on is not None:
            _memory.kv_set(key, bool(on))
    for key, raw in (("morning_time", morning_time), ("flash_time", flash_time)):
        if raw is not None:
            value = raw.strip()
            if value:
                datetime.strptime(value, "%H:%M")   # ValueError si l'heure est mal écrite
            _memory.kv_set(key, value)
    return get_settings()


async def _notify(title: str, body: str, url: str, tag: str, reply: str | None = None,
                  skip: frozenset[str] | set[str] = frozenset(), done: set[str] | None = None) -> bool:
    """Téléphone (push) et machine maison ; un canal qui échoue n'empêche pas l'autre. `reply` : conversation qui
    attend ta réponse (l'appli Android propose d'y répondre depuis la notification). Vrai si elle est arrivée : sur un
    téléphone, ou sur la machine quand il n'y a aucun téléphone (sa bannière seule, Wi-Fi coupé, ne suffit pas).
    Nouvel essai : `skip` saute les canaux déjà réussis (pas de seconde bannière), `done` reçoit ceux qui réussissent."""
    got: dict[str, Any] = {}
    for name, make in (("push", lambda: push.send_all(title, body, url=url, tag=tag, reply=reply)),
                       ("machine", lambda: oskit.notify(title, body, url=url))):
        if name in skip:
            continue
        try:
            got[name] = await asyncio.wait_for(make(), 20)
        except Exception:  # noqa: BLE001
            log.exception("alerte %s", tag)
    if done is not None:
        done.update(name for name, ok in got.items() if ok)
    machine = "machine" in skip or bool(got.get("machine"))
    return bool(got.get("push")) or (machine and push.active_count() == 0)


async def note_ready(note_id: str, title: str, ok: bool, error: str = "") -> None:
    """Prise de notes finie (ou interrompue) : on l'a lancée soi-même et souvent fermé la page entre-temps (un
    cours d'1 h 30 se traite en ~10 min), l'alerte part quel que soit le réglage des alertes des agents."""
    url = f"/?view=notes&note={note_id}"
    if ok:
        await _notify("Notes prêtes", title, url, f"note-{note_id}")
    else:
        await _notify("Prise de notes interrompue", f"{title} : {error[:120]}", url, f"note-{note_id}")


async def notify_now(title: str, body: str, url: str, tag: str) -> None:
    """Alerte demandée par l'utilisateur lui-même (relance d'une session) : envoyée quel que soit le réglage."""
    await _notify(title, body, url, tag)


async def turn_finished(cid: str, title: str, ticket: int | None, state: str, duration_s: float,
                        question: str = "") -> None:
    """Fin d'un tour : alerte pour une session de ticket, ou pour une tâche longue. `state` « awaiting » : la
    réponse finit sur une question ou une demande d'accord (`question`), la session attend ta réponse ; « limit »
    et « limit_again » : la session s'est arrêtée sur sa limite d'utilisation (de nouveau, après une relance)."""
    if not get_settings()["agents"] or state == "cancelled":
        return
    # Tour lancé par une réponse écrite dans une notification : personne ne regarde le Studio, sa fin est
    # notifiée quelle que soit sa durée (une fois).
    meta = _memory.get_meta(cid) if _memory else {}
    followed = bool(meta.get("notify_next"))
    if followed:
        _memory.set_meta(cid, notify_next=None)
    if meta.get("private"):
        # Conversation du mode Privé : ni la demande ni la réponse ne partent dans une notification (serveurs de
        # push, écran verrouillé).
        title, question = "Conversation privée", "Nova attend ta réponse en mode Privé."
    if ticket is not None:
        if state == "awaiting":
            # La conversation s'ouvre directement : c'est là qu'on répond.
            await _notify(f"Claude attend ta réponse sur le ticket #{ticket}", _short(question or title, 140),
                          f"/?c={cid}", f"ticket-{ticket}", reply=cid)
            return
        what = {"done": "a fini", "failed": "a échoué sur", "interrupted": "s'est arrêté sur",
                "limit": "a atteint sa limite sur",
                "limit_again": "a de nouveau atteint sa limite sur"}.get(state, "a fini")
        await _notify(f"Claude {what} le ticket #{ticket}", _short(title, 120), f"/?ticket={ticket}", f"ticket-{ticket}")
    elif duration_s >= LONG_TASK_S or followed:
        if state == "awaiting":
            await _notify("Tâche en attente de ta réponse", _short(question or title, 140), f"/?c={cid}",
                          f"conv-{cid}", reply=cid)
            return
        verdict = {"done": "Tâche finie", "limit": "Tâche arrêtée par une limite d'utilisation",
                   "limit_again": "Tâche de nouveau arrêtée par une limite d'utilisation"}.get(state, "Tâche en échec")
        await _notify(verdict, f"{_short(title, 100)} ({int(duration_s // 60)} min)", f"/?c={cid}", f"conv-{cid}")


async def update_available(info: dict[str, Any]) -> None:
    """Nouvelle version de Nova (vérification horaire de updater.py) : une seule alerte par version."""
    n = int(info.get("behind") or 0)
    commits = [c.split(" ", 1)[-1] for c in info.get("commits") or []]
    first = f" : {_short(commits[0], 90)}" if commits else ""
    await _notify("Mise à jour de Nova disponible", f"{n} nouveauté{'s' if n > 1 else ''}{first}",
                  "/?settings=maintenance", "nova-update")


async def update_blocked(action: str, message: str) -> None:
    """Mise à jour (ou retour) attendue (« Attendre la fin ») qui n'a pas pu partir, ou partie seule, qui a échoué :
    la raison, Entretien la garde aussi."""
    title = "Retour à la version précédente en échec" if action == "rollback" else "Mise à jour de Nova en échec"
    await _notify(title, _short(message, 160), "/?settings=maintenance", "nova-update")


async def ticket_status(number: int, status: str, actor: str, previous: str | None = None) -> None:
    """Un agent a changé le statut d'un ticket : seul « bloqué » mérite une alerte, et pas pour un ticket qui
    l'était déjà (`previous` : statut d'avant, quand l'outil le connaît)."""
    if status != "bloqué" or previous == "bloqué" or actor == "studio" or not get_settings()["agents"]:
        return
    who = work.ACTOR_LABELS.get(actor, actor)
    await _notify(f"Ticket #{number} bloqué", f"{who} a passé le ticket à « bloqué » : il attend quelque chose.",
                  f"/?ticket={number}", f"ticket-{number}")


async def morning_summary() -> dict[str, str]:
    """Texte du résumé du matin (météo, agenda du jour, rappels, tickets, nuit des agents, grands titres)."""
    # Même règle que la vue Aujourd'hui et la pastille (work.todo_bucket) : en retard ou du jour.
    due = work.todos_urgent()
    parts: list[str] = []
    weather, agenda, news = await asyncio.gather(morning_extras.weather_line(_memory), morning_extras.agenda_line(),
                                                 morning_extras.news_line())
    parts += [x for x in (weather, agenda) if x]
    if due:
        late = sum(1 for t in due if work.todo_bucket(t) == "retard")
        today = len(due) - late
        counts = " et ".join(x for x in (f"{late} en retard" if late else "",
                                          f"{today} aujourd'hui" if today else "") if x)
        titles = ", ".join(_short(t["title"], 38) for t in due[:3])
        parts.append(f"{counts} ({titles}{', …' if len(due) > 3 else ''})")
    else:
        parts.append("rien à faire aujourd'hui ni en retard")
    if settings.work.enabled:
        try:
            board = [t for t in await work.ticket_board() if t["status"] != "fait"]
            # Un ticket en cours qui attend un autre ticket compte parmi les bloqués, pas deux fois.
            blocked = sum(1 for t in board if t["blocked"])
            running = sum(1 for t in board if t["status"] == "en cours" and not t["blocked"])
            parts.append((f"{running} ticket{'s' if running > 1 else ''} en cours" if running
                          else "aucun ticket en cours")
                         + (f", {blocked} bloqué{'s' if blocked > 1 else ''}" if blocked else ""))
        except Exception:  # noqa: BLE001 - GitHub injoignable : le résumé part sans les tickets
            pass
        night = _night_activity()
        if night:
            parts.append(night)
    if news:   # en dernier : ce qui te concerne d'abord
        parts.append(news)
    name = settings.user.name.strip()
    return {"title": f"Bonjour {name}" if name else "Bonjour", "body": " · ".join(parts)}


def _short(text: str, n: int) -> str:
    """Coupe à une limite de mot, avec « … »."""
    text = " ".join(text.split())
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0]
    return (cut or text[:n]).rstrip(" ,;:") + "…"


def _night_activity() -> str:
    """« Cette nuit : Claude Code a avancé #988, #991 » (actions des agents depuis 20 h la veille)."""
    since = (datetime.now() - timedelta(days=1)).replace(hour=20, minute=0, second=0).timestamp()
    try:
        with work._activity_db() as con:
            rows = con.execute(
                "SELECT ticket, actor FROM ticket_activity WHERE at >= ? AND actor NOT IN ('studio', 'nova') "
                "AND repo = ? COLLATE NOCASE ORDER BY at", (since, work.REPO.strip())).fetchall()
    except Exception:  # noqa: BLE001
        return ""
    if not rows:
        return ""
    by_actor: dict[str, list[int]] = {}
    for r in rows:
        tickets = by_actor.setdefault(work.ACTOR_LABELS.get(r["actor"], r["actor"]), [])
        if r["ticket"] not in tickets:
            tickets.append(r["ticket"])
    said = [f"{who} a avancé {', '.join(f'#{n}' for n in ns[:4])}" for who, ns in by_actor.items()]
    return "cette nuit : " + " ; ".join(said)


# Jour où le flash info est vraiment parti (notification envoyée) : le résumé du matin ne repart pas ce jour-là.
FLASH_DELIVERED = "flash_delivered"


# Attente du flash par le résumé du matin : 36 × 10 s, six minutes au plus (Voxtral prépare en 2 à 3 min).
FLASH_WAIT_ROUNDS = 36
# Canaux du résumé du matin déjà réussis aujourd'hui (jour → {"machine", "push"}), pour ses nouveaux essais.
_morning_done: dict[str, set[str]] = {}


def _flash_pending(now: datetime) -> bool:
    """Le flash du jour doit partir avant le résumé : réglé, voix installée, dans sa fenêtre d'envoi (ce jour-là
    s'il n'est pas sauté), et ni parti ni abandonné aujourd'hui."""
    conf = get_settings()
    at = conf.get("flash_time") or ""
    if not at or not conf.get("flash_voice") or not _memory:
        return False
    if weekend_off(bool(conf.get("flash_weekdays")), now):
        return False
    today = now.strftime("%Y-%m-%d")
    if _memory.kv_get("flash_sent") == today or _memory.kv_get(FLASH_DELIVERED) == today:
        return False
    hh, mm = (int(x) for x in at.split(":"))
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    # Dans sa fenêtre de rattrapage (une heure, comme _daily_forever) : passée, il ne partira plus ce jour-là.
    return target <= now < target + timedelta(hours=1)


async def send_morning_unless_flash() -> dict[str, str] | bool | None:
    """Résumé du matin programmé : sauté si le flash du jour est déjà parti, qui redit déjà la météo, l'agenda et les
    rappels (une seule notification le matin). « Essayer maintenant » passe par send_morning, sans ce filtre.
    Faux s'il n'est arrivé nulle part : la boucle le retente au lieu de le marquer envoyé.
    Flash du jour dû mais pas encore parti (sa préparation dure de 30 s à 3 min ; rattrapage au réveil du Mac, ou
    mêmes heures) : on l'attend d'abord, sinon les deux notifications partaient."""
    # Décidé une fois : si sa fenêtre d'une heure se ferme pendant sa préparation, on l'attend quand même.
    if _flash_pending(datetime.now()):
        for _ in range(FLASH_WAIT_ROUNDS):
            today = datetime.now().strftime("%Y-%m-%d")
            if not _memory or today in (_memory.kv_get("flash_sent"), _memory.kv_get(FLASH_DELIVERED)):
                break
            await asyncio.sleep(10)
    today = datetime.now().strftime("%Y-%m-%d")
    if _memory and _memory.kv_get(FLASH_DELIVERED) == today:
        log.info("Résumé du matin non envoyé : le flash info du jour est parti")
        return None
    summary = await morning_summary()
    # Canaux déjà réussis ce matin (essai précédent : bannière affichée, téléphone injoignable) : sautés.
    done = _morning_done.setdefault(today, set())
    for day in [d for d in _morning_done if d != today]:
        del _morning_done[day]
    if await _notify(summary["title"], summary["body"], "/?view=today", "morning", skip=set(done),
                     done=done) is False:
        log.warning("Résumé du matin arrivé sur aucun appareil : nouvel essai")
        return False
    return summary


async def send_morning() -> dict[str, str]:
    summary = await morning_summary()
    await _notify(summary["title"], summary["body"], "/?view=today", "morning")
    return summary


async def send_flash() -> dict[str, Any]:
    """Prépare le flash info parlé (environ une minute de lecture pour Kokoro), puis l'annonce : la notification
    ne dit que ce qu'il contient, rien de personnel sur l'écran verrouillé."""
    meta = await flash.build()
    title = "Ton flash info du matin" if datetime.fromisoformat(meta["at"]).hour < 12 else "Ton flash info"
    arrived = await _notify(title, f"À écouter ({flash.duration_words(meta['seconds'])}) : {meta['contains']}",
                            f"/?flash={meta['id']}", "flash")
    # Arrivé nulle part (téléphone injoignable) : le résumé du matin n'est pas supprimé, il reste la seule chance.
    if _memory and arrived is not False:
        _memory.kv_set(FLASH_DELIVERED, datetime.now().strftime("%Y-%m-%d"))
    return meta


MORNING_TRIES = 3


def weekend_off(weekdays_only: bool, now: datetime) -> bool:
    """Vrai le samedi, le dimanche et les jours fériés quand « En semaine seulement » est coché."""
    return weekdays_only and not feries.is_working_day(now.date())


async def _daily_forever(time_key: str, sent_key: str, send: Any, what: str) -> None:
    """Toutes les 30 s : `send` part une fois par jour, à l'heure réglée sous `time_key` (rattrapé dans l'heure qui
    suit si la machine dormait), sauf le week-end si `<nom>_weekdays` est coché."""
    tries: dict[str, int] = {}
    weekdays_key = time_key.replace("_time", "_weekdays")
    while True:
        try:
            conf = get_settings()
            at = conf[time_key]
            now = datetime.now()
            if at and not weekend_off(bool(conf.get(weekdays_key)), now):
                hh, mm = (int(x) for x in at.split(":"))
                target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                today = now.strftime("%Y-%m-%d")
                if target <= now < target + timedelta(hours=1) and _memory.kv_get(sent_key) != today:
                    # Marqué une fois parti. Un échec (base occupée…) est retenté au tour suivant, trois fois au plus
                    # (une partie a pu partir : pas un envoi toutes les 30 s pendant une heure).
                    tries[today] = tries.get(today, 0) + 1
                    if tries[today] >= MORNING_TRIES:
                        _memory.kv_set(sent_key, today)
                    # Faux : arrivé sur aucun appareil, retenté au tour suivant (trois fois au plus, ci-dessus).
                    if await send() is not False:
                        _memory.kv_set(sent_key, today)
        except Exception:  # noqa: BLE001 - un envoi raté ne doit pas tuer la boucle
            log.exception(what)
        await asyncio.sleep(30)


async def watch_desktop(presence: Presence) -> None:
    """Une alerte quand le PC à GPU cesse de répondre sans que Nova l'ait endormi, une autre quand il revient. Jamais
    parce que cette machine-ci a perdu le réseau : Tailscale doit la dire en ligne, et le PC absent."""
    on, label, ip = get_settings()["desktop"], settings.desktop.label, settings.desktop.tailscale_ip.strip()
    presence.here = await oskit.tailscale_problem(ip) if presence.silent_since is not None and ip else ""
    if presence.take_return() and on:
        await _notify(f"{label} répond de nouveau", "Nova peut s'en servir.", "/", "desktop")
    if on and presence.lost() and await oskit.tailscale_peer_online(ip) is False \
            and presence.lost():   # revenu pendant la question
        presence.tell()
        await _notify(f"{label} ne répond plus", f"Vu pour la dernière fois {when(presence.seen or 0)}. Nova ne l'a pas "
                      "mis en veille : il s'est éteint, endormi, ou n'a plus de réseau.", "/", "desktop")


async def watch_desktop_forever(presence: Presence) -> None:
    while True:
        try:
            await watch_desktop(presence)
        except Exception:  # noqa: BLE001 - la boucle continue
            log.exception("surveillance du PC")
        await asyncio.sleep(30)


async def morning_forever() -> None:
    await _daily_forever("morning_time", "morning_sent", send_morning_unless_flash, "résumé du matin")


async def flash_forever() -> None:
    await _daily_forever("flash_time", "flash_sent", send_flash, "flash info")


def schedule(coro: Any) -> None:
    """Lance une alerte sans retarder ce qui l'a déclenchée."""
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


_tasks: set[asyncio.Task[Any]] = set()
