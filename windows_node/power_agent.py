"""Agent d'alimentation du PC fixe Windows (service NSSM « NovaPowerAgent »).

Écoute UNIQUEMENT sur l'IP Tailscale (port 8421), protégé par jeton Bearer.
POST /sleep : veille standard S3 (compatible Wake-on-LAN), refusée si Ollama est en train de générer.

Variables : NOVA_TAILSCALE_IP (obligatoire), NOVA_POWER_TOKEN_FILE ou NOVA_POWER_TOKEN,
NOVA_POWER_PORT (8421), NOVA_OLLAMA_URL (http://<ip tailscale>:11434).
"""

from __future__ import annotations

import ctypes
import hmac
import logging
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

import httpx
import psutil
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

DATA_DIR = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "NovaPowerAgent"
DATA_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(DATA_DIR / "power_agent.log", encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("power_agent")

TAILSCALE_IP = os.environ.get("NOVA_TAILSCALE_IP", "").strip()
PORT = int(os.environ.get("NOVA_POWER_PORT", "8421"))
OLLAMA_URL = os.environ.get("NOVA_OLLAMA_URL", f"http://{TAILSCALE_IP}:11434").rstrip("/")
BUSY_CPU_PERCENT = float(os.environ.get("NOVA_BUSY_CPU_PERCENT", "20"))
BUSY_GPU_PERCENT = float(os.environ.get("NOVA_BUSY_GPU_PERCENT", "15"))
STARTED_AT = time.time()


def load_token() -> str:
    path = os.environ.get("NOVA_POWER_TOKEN_FILE", "")
    if path and Path(path).is_file():
        return Path(path).read_text(encoding="utf-8").strip()
    return os.environ.get("NOVA_POWER_TOKEN", "").strip()


TOKEN = load_token()


def require_token(authorization: str = Header(default="")) -> None:
    scheme, _, value = authorization.partition(" ")
    if not TOKEN or scheme.lower() != "bearer" or not hmac.compare_digest(value.strip(), TOKEN):
        raise HTTPException(401, "Jeton invalide")


# ---------------------------------------------------------------- détection d'activité d'Ollama
def ollama_runner_processes() -> list[psutil.Process]:
    """Processus qui font tourner un modèle : « ollama runner … » (Ollama récent) ou ollama_llama_server /
    llama-server (anciens). Ni « ollama serve » ni l'icône de la barre des tâches (ollama app.exe) : ils
    tournent même sans modèle chargé."""
    found = []
    for proc in psutil.process_iter(["name", "cmdline"]):
        name = (proc.info.get("name") or "").lower()
        args = [str(a).lower() for a in (proc.info.get("cmdline") or [])[1:]]
        if name.startswith(("ollama_llama_server", "llama-server")) or (name.startswith("ollama") and "runner" in args):
            found.append(proc)
    return found


def gpu_utilization(pids: list[int]) -> float:
    """Somme de l'utilisation GPU (compteurs « GPU Engine ») des processus du runner."""
    if not pids:
        return 0.0
    filters = ",".join(f'"\\GPU Engine(pid_{pid}_*)\\Utilization Percentage"' for pid in pids)
    cmd = (f"$s=(Get-Counter -Counter {filters} -ErrorAction SilentlyContinue).CounterSamples;"
           "if($s){($s|Measure-Object CookedValue -Sum).Sum}else{0}")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                             capture_output=True, text=True, timeout=10, creationflags=0x08000000)
        return float((out.stdout or "0").strip().replace(",", ".") or 0)
    except Exception:  # noqa: BLE001 - compteur indisponible = on s'appuie sur le CPU
        return 0.0


def ollama_activity() -> dict[str, Any]:
    runners = ollama_runner_processes()
    for proc in runners:
        try:
            proc.cpu_percent(None)
        except psutil.Error:
            pass
    time.sleep(1.0)
    cpu = 0.0
    for proc in runners:
        try:
            cpu += proc.cpu_percent(None)
        except psutil.Error:
            pass
    gpu = gpu_utilization([p.pid for p in runners])
    loaded: list[str] = []
    try:
        loaded = [m["name"] for m in httpx.get(f"{OLLAMA_URL}/api/ps", timeout=2).json().get("models", [])]
    except Exception:  # noqa: BLE001
        pass
    busy = bool(runners) and (cpu >= BUSY_CPU_PERCENT or gpu >= BUSY_GPU_PERCENT)
    return {"busy": busy, "runner_cpu_percent": round(cpu, 1), "gpu_percent": round(gpu, 1), "loaded_models": loaded}


# ---------------------------------------------------------------- mise en veille
def enable_shutdown_privilege() -> None:
    """SetSuspendState exige SeShutdownPrivilege ACTIVÉ dans le jeton du processus."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class LUID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]

    TOKEN_ADJUST_PRIVILEGES, TOKEN_QUERY, SE_PRIVILEGE_ENABLED = 0x20, 0x8, 0x2
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    luid = LUID()
    if not advapi32.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(luid)):
        raise ctypes.WinError(ctypes.get_last_error())
    privileges = TOKEN_PRIVILEGES(1, (LUID_AND_ATTRIBUTES * 1)(LUID_AND_ATTRIBUTES(luid, SE_PRIVILEGE_ENABLED)))
    advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(privileges), 0, None, None)
    kernel32.CloseHandle(token)


def suspend_later(delay_s: float = 1.5) -> None:
    def run() -> None:
        time.sleep(delay_s)
        try:
            enable_shutdown_privilege()
        except OSError as exc:
            log.warning("Privilège d'arrêt non activé : %s", exc)
        log.info("Mise en veille (SetSuspendState S3)")
        # bHibernate=0 (veille, pas hibernation), bForce=0, bWakeupEventsDisabled=0 (le WoL reste actif).
        if not ctypes.windll.powrprof.SetSuspendState(0, 0, 0):
            log.error("SetSuspendState a échoué : %s", ctypes.WinError())

    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------- API
app = FastAPI(title="Nova Power Agent", docs_url=None, redoc_url=None, openapi_url=None)


class SleepBody(BaseModel):
    force: bool = False


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True}


@app.get("/status", dependencies=[Depends(require_token)])
def status() -> dict[str, Any]:
    return {"ok": True, "uptime_s": int(time.time() - STARTED_AT), "boot_time": psutil.boot_time(), **ollama_activity()}


@app.post("/sleep", dependencies=[Depends(require_token)])
def sleep(body: SleepBody) -> dict[str, Any]:
    activity = ollama_activity()
    if activity["busy"] and not body.force:
        raise HTTPException(409, f"Ollama génère encore (CPU {activity['runner_cpu_percent']} %, GPU {activity['gpu_percent']} %)")
    suspend_later()
    return {"sleeping": True, "in_s": 1.5, **activity}


if __name__ == "__main__":
    if not TAILSCALE_IP.startswith("100."):
        sys.exit("NOVA_TAILSCALE_IP doit être l'IP Tailscale (100.x.y.z) : l'agent n'écoute jamais sur le LAN.")
    if len(TOKEN) < 32:
        sys.exit("Jeton absent ou trop court (NOVA_POWER_TOKEN_FILE).")
    # Au démarrage, l'interface Tailscale peut ne pas encore avoir son IP : on attend plutôt que de planter.
    for _ in range(60):
        if any(a.address == TAILSCALE_IP for addrs in psutil.net_if_addrs().values() for a in addrs):
            break
        log.info("En attente de l'IP Tailscale %s…", TAILSCALE_IP)
        time.sleep(5)
    log.info("Écoute sur %s:%s", TAILSCALE_IP, PORT)
    uvicorn.run(app, host=TAILSCALE_IP, port=PORT, log_level="warning")
