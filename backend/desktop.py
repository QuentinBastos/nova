"""Pilotage de l'alimentation du PC fixe : Wake-on-LAN (local ou relais SSH), veille, warm-up."""

from __future__ import annotations

import asyncio
import logging
import re
import shlex
import shutil
import socket
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import httpx

from . import llm, oskit
from .events import report_progress

if TYPE_CHECKING:
    from .router import Router

log = logging.getLogger("nova.desktop")

_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")


def magic_packet(mac: str) -> bytes:
    if not _MAC_RE.match(mac):
        raise ValueError(f"Adresse MAC invalide : {mac!r}")
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    return b"\xff" * 6 + raw * 16


def send_local(mac: str, addresses: list[str], port: int) -> list[str]:
    packet = magic_packet(mac)
    sent = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for addr in addresses:
            for _ in range(3):
                try:
                    sock.sendto(packet, (addr, port))
                except OSError as exc:
                    log.warning("WoL vers %s : %s", addr, exc)
                    break
            else:
                sent.append(addr)
    return sent


async def send_via_ssh_relay(relay: str, mac: str, port: int, addresses: list[str] | None = None) -> tuple[bool, str]:
    """Le relais (machine allumée sur le LAN du PC, joignable par Tailscale) émet le paquet.

    Vers chaque adresse de diffusion configurée (ex. 192.168.1.255) en plus de 255.255.255.255 : sur un relais
    à plusieurs interfaces (Wi-Fi et Ethernet, ponts Docker ou de machines virtuelles), 255.255.255.255 ne part
    que par une seule interface, pas forcément celle du réseau du PC."""
    magic_packet(mac)  # validation avant toute exécution distante
    targets = []
    for addr in [*(addresses or []), "255.255.255.255"]:
        try:
            socket.inet_aton(addr)   # seulement des adresses IPv4 : rien d'autre n'entre dans le script distant
        except OSError:
            continue
        if addr not in targets:
            targets.append(addr)
    script = (
        "import socket;"
        f"p=b'\\xff'*6+bytes.fromhex('{mac.replace(':', '').replace('-', '')}')*16;"
        "s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);"
        "s.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1);"
        f"[s.sendto(p,(a,{int(port)})) for a in {targets!r} for _ in range(3)]"
    )
    proc = await asyncio.create_subprocess_exec(
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", relay, f"python3 -c {shlex.quote(script)}",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 15)
    except TimeoutError:
        proc.kill()
        return False, "relais SSH : délai dépassé"
    return proc.returncode == 0, (err or out).decode(errors="replace").strip()


# Lancé par python3 sur le relais : Linux (ip neigh) ou macOS / BSD (arp -an, qui écrit les octets sans zéro de
# tête). Un ping (permis depuis le réseau local par setup_windows.ps1) sert de dernier signe de vie : le pare-feu
# de Windows jette sans répondre les connexions vers les ports fermés.
_PRESENCE = r"""
import re, socket, subprocess, sys
mac = %r
norm = lambda m: ':'.join(p.zfill(2) for p in re.split('[:-]', m.lower()))
ips = set()
for cmd in (['ip', 'neigh'], ['arp', '-an']):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True).stdout
    except OSError:
        continue
    for l in out.splitlines():
        ip = re.search(r'\b(\d+\.\d+\.\d+\.\d+)\b', l)
        if ip and any(norm(m) == mac for m in re.findall(r'\b(?:[0-9a-fA-F]{1,2}[:-]){5}[0-9a-fA-F]{1,2}\b', l)):
            ips.add(ip.group(1))
    if ips:
        break
up = False
for ip in ips:
    for port in (22, 135, 445, 3389, 5357):
        s = socket.socket(); s.settimeout(1.5)
        try:
            s.connect((ip, port)); up = True
        except ConnectionRefusedError:
            up = True
        except OSError:
            pass
        finally:
            s.close()
        if up: break
    if not up:
        try:
            wait = '-t' if sys.platform == 'darwin' or 'bsd' in sys.platform else '-w'
            up = subprocess.run(['ping', '-c', '1', wait, '2', ip], capture_output=True).returncode == 0
        except OSError:
            pass
    if up: break
print('on' if up else ('off' if ips else 'unknown'))
"""


async def lan_presence_via_relay(relay: str, mac: str) -> bool | None:
    """Le PC répond-il sur le réseau de la maison (vu du relais) ? Vrai : son système tourne (une connexion TCP
    aboutit ou est refusée, ou il répond au ping) ; Faux : connu du relais mais muet ; None : inconnu (relais
    injoignable, PC jamais vu).
    Sert à distinguer « éteint » de « allumé mais absent de Tailscale » (session Windows fermée après une mise
    à jour, Tailscale sans mode sans session)."""
    magic_packet(mac)  # validation : seule une adresse MAC bien formée entre dans le script distant
    script = _PRESENCE % mac.lower().replace("-", ":")
    try:
        proc = await asyncio.create_subprocess_exec(
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", relay, f"python3 -c {shlex.quote(script)}",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), 25)
    except (TimeoutError, OSError):
        return None
    return {"on": True, "off": False}.get(out.decode(errors="replace").strip())


class DesktopPower:
    def __init__(self, router: Router):
        self.router = router
        self.s = router.s.desktop
        self._wake_lock = asyncio.Lock()
        self.waking = False
        self.wake_progress = 0
        self.wake_stage = ""
        # Travail de fond à arrêter avant de rendre la carte graphique (résumé automatique, main.py).
        self.before_free: Callable[[], Awaitable[None]] | None = None
        self.awake_offline_at: float | None = None   # dernier réveil : allumé à la maison, hors Tailscale

    def status_extra(self) -> dict[str, Any]:
        return {"waking": self.waking, "wake_progress": self.wake_progress, "wake_stage": self.wake_stage,
                "wol_configured": bool(self.s.wol.mac_address), "power_configured": bool(self.s.token()),
                "awake_offline": self.awake_offline_at is not None and time.monotonic() - self.awake_offline_at < 600}

    async def _progress(self, pct: int, stage: str) -> None:
        self.wake_progress, self.wake_stage = pct, stage
        event = {"type": "wake_progress", "pct": pct, "stage": stage}
        await self.router.broadcast(event)
        await report_progress({"type": "tool_progress", "text": stage})

    async def wake(self, warmup: bool = True, for_task: bool | None = None) -> dict[str, Any]:
        """Réveille le PC. warmup : charge aussi le modèle en mémoire vidéo (réveil pour une tâche qui en a
        besoin) ; l'interrupteur du Studio et « allume le PC » réveillent seulement le PC.
        S'il dormait vraiment, le PC est noté « allumé par Nova » (veille automatique permise, l'éteindre ne demande
        pas confirmation), quel que soit l'appel. for_task (par défaut : warmup) : le réveil sert une tâche de Nova
        (outil wake_desktop_pc) ; seul ce réveil laisse Auto y charger son modèle. Un PC allumé à la main
        (interrupteur, « allume le PC ») sert peut-être à jouer."""
        for_task = warmup if for_task is None else for_task
        self.awake_offline_at = None
        if not self.s.enabled:
            return {"ok": False, "error": f"{self.s.label} non configuré (desktop.tailscale_ip vide)"}
        if (await self.router.check("desktop", force=True)).online:
            return {"ok": True, "already_online": True}
        if not self.s.wol.mac_address:
            return {"ok": False, "error": "Adresse MAC absente (desktop.wol.mac_address)"}
        if self._wake_lock.locked():
            return {"ok": False, "error": "Réveil déjà en cours"}
        if (problem := await oskit.tailscale_problem(self.s.tailscale_ip.strip())):
            # Réveillé ou non, Nova ne le verrait pas : le PC n'y est pour rien.
            self.router.presence.here = problem
            return {"ok": False, "error": f"{problem}. Rallume-le, puis réessaie" if "arrêté" in problem
                    else f"{problem}. Vérifie sa connexion, puis réessaie"}

        async with self._wake_lock:
            self.waking = self.router.presence.waking = True
            started = time.monotonic()
            try:
                # Windows répond déjà (Ollama coupé ou en train de démarrer) : le PC ne dormait pas.
                was_on = await self.router.power_agent_alive(force=True)
                channels = []
                sent = await asyncio.to_thread(send_local, self.s.wol.mac_address,
                                               self.s.wol.broadcast_addresses, self.s.wol.port)
                if sent:
                    channels.append("LAN")
                if self.s.wol.ssh_relay and not shutil.which("ssh"):
                    log.warning("Relais WoL configuré mais ssh introuvable : réveil local seulement")
                elif self.s.wol.ssh_relay:
                    ok, detail = await send_via_ssh_relay(self.s.wol.ssh_relay, self.s.wol.mac_address, self.s.wol.port,
                                                         self.s.wol.broadcast_addresses)
                    if ok:
                        channels.append("relais SSH")
                    else:
                        log.warning("Relais WoL : %s", detail)
                if not channels:
                    return {"ok": False, "error": "Aucun paquet magique n'a pu partir"}
                await self._progress(5, f"Paquet magique envoyé ({', '.join(channels)})")

                timeout = self.s.wol.boot_timeout_s
                while (elapsed := time.monotonic() - started) < timeout:
                    if (await self.router.check("desktop", force=True)).online:
                        break
                    await self._progress(min(85, 5 + int(80 * elapsed / timeout)),
                                         f"Attente du PC et d'Ollama… {int(elapsed)} s")
                    await asyncio.sleep(self.s.wol.poll_interval_s)
                else:
                    # Windows a pu démarrer entre-temps, sans Ollama.
                    if was_on or await self.router.power_agent_alive(force=True):
                        await self._progress(0, "")
                        return {"ok": False, "error": f"{self.s.label} est allumé mais Ollama n'y répond pas : lance "
                                                     "Ollama sur le PC (ou windows_node\\setup_windows.ps1)"}
                    present = False
                    if self.s.wol.ssh_relay and shutil.which("ssh"):
                        await self._progress(88, "Vérification sur le réseau de la maison…")
                        present = bool(await lan_presence_via_relay(self.s.wol.ssh_relay, self.s.wol.mac_address))
                    await self._progress(0, "")
                    if not present:
                        self.router.presence.wake_unanswered()
                    if present:
                        self.router.presence.on_elsewhere()
                        # Affiche tout de suite « Allumé, hors Tailscale » sans attendre le prochain sondage
                        self.awake_offline_at = time.monotonic()
                        self.waking = False
                        await self.router.broadcast(await self.router.status_payload())
                        return {"ok": False, "awake_offline": True, "error":
                                "Le PC est allumé (il répond sur le réseau de la maison) mais absent de Tailscale : "
                                "ouvre une session Windows dessus, ou active une fois le mode sans session "
                                "(sur le PC : tailscale set --unattended)"}
                    return {"ok": False, "error": f"il n'a pas répondu en {timeout} s. Il est sans doute éteint, débranché "
                                               "ou sans réseau : il faut l'allumer sur place. S'il ne se réveille "
                                               "jamais, vérifie le Wake-on-LAN (BIOS et carte réseau) et coupe le "
                                               "« démarrage rapide » de Windows"}

                result: dict[str, Any] = {"ok": True, "boot_s": round(time.monotonic() - started, 1)}
                self.router.presence.woken()
                if not was_on:
                    self.router.desktop_woken_by_nova = True
                    self.router.desktop_woken_for_task = for_task
                if warmup:
                    await self._progress(90, f"Chargement de {self.router.desktop_model} en mémoire vidéo…")
                    try:
                        result["warmup_s"] = await llm.warmup(self.router.desktop_engine())
                    except Exception as exc:  # noqa: BLE001
                        result["warmup_error"] = str(exc)
                    self.router.forget_desktop_loaded()
                await self._progress(100, f"{self.s.label} prêt")
                await self.router.broadcast(await self.router.status_payload(force=True))
                return result
            finally:
                self.waking = self.router.presence.waking = False
                asyncio.get_running_loop().call_later(3, self._reset_progress)

    def _reset_progress(self) -> None:
        if not self.waking:
            self.wake_progress, self.wake_stage = 0, ""

    async def sleep(self, force: bool = False) -> dict[str, Any]:
        self.awake_offline_at = None
        if not self.s.enabled:
            return {"ok": False, "error": f"{self.s.label} non configuré"}
        token = self.s.token()
        if not token:
            return {"ok": False, "error": "Jeton de veille absent (~/.nova/power_token)"}
        if self.before_free is not None:
            await self.before_free()
        try:
            resp = await llm.client().post(
                f"{self.s.power_url}/sleep", json={"force": force},
                headers={"Authorization": f"Bearer {token}"}, timeout=8,
            )
        except httpx.HTTPError as exc:
            return {"ok": False, "error": f"Agent d'alimentation injoignable ({type(exc).__name__})"}
        if resp.status_code == 409:
            return {"ok": False, "busy": True, "error": resp.json().get("detail", "Ollama est en train de générer")}
        if resp.status_code >= 400:
            return {"ok": False, "error": f"HTTP {resp.status_code} : {resp.text[:200]}"}
        self.router.mark_desktop_asleep()
        await self.router.broadcast(await self.router.status_payload())
        return {"ok": True, **resp.json()}

    async def warmup(self, model: str | None = None) -> dict[str, Any]:
        """« Charger le modèle » : en mémoire vidéo, sans rien changer à l'alimentation du PC."""
        if not (await self.router.check("desktop", force=True)).online:
            return {"ok": False, "error": f"{self.s.label} hors ligne"}
        try:
            result = {"ok": True, "seconds": await llm.warmup(self.router.desktop_engine(model))}
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": str(exc)}
        self.router.forget_desktop_loaded()
        await self.router.broadcast(await self.router.status_payload())
        return result

    async def unload(self, model: str | None = None) -> dict[str, Any]:
        """« Libérer la mémoire vidéo » : décharge le modèle (tous ceux en mémoire sans précision), Ollama et le
        PC restent allumés. Refusé pendant qu'une réponse s'écrit sur le PC."""
        if not self.s.enabled:
            return {"ok": False, "error": f"{self.s.label} non configuré"}
        if not (await self.router.check("desktop", force=True)).online:
            return {"ok": False, "error": f"{self.s.label} : Ollama ne répond pas"}
        if self.before_free is not None:
            await self.before_free()
        if self.router.desktop_busy:
            return {"ok": False, "busy": True, "error": f"Nova répond en ce moment avec {self.s.label}"}
        loaded = await self.router.desktop_loaded(force=True)
        if model:
            names = [model]
        elif loaded is None:
            names = [self.router.desktop_model]
        else:
            names = [m["name"] for m in loaded]
        unloaded = []
        try:
            for name in names:
                await llm.unload(self.s.base_url, name)
                unloaded.append(name)
        except httpx.HTTPError as exc:
            return {"ok": False, "unloaded": unloaded,
                    "error": f"Ollama a refusé le déchargement ({type(exc).__name__})"}
        finally:
            self.router.forget_desktop_loaded()
            await self.router.broadcast(await self.router.status_payload())
        return {"ok": True, "unloaded": unloaded}
