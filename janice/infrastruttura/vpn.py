# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 9 · Infrastruttura: la VPN di Janice, con WireGuard per Windows.

Regole (principio 6: da fuori casa solo via VPN):
  * da fuori casa si entra solo dalla VPN; l'unica porta ammessa verso internet è quella di WireGuard, che non risponde
    a chi non ha una chiave;
  * la VPN è gestita in casa, senza coordinatori esterni: WireGuard puro;
  * il telefono parla a Janice sempre dentro la VPN, anche sul Wi-Fi di casa.

Uso: python -m janice vpn <comando>
  prepara --casa 192.168.1.10 [--esterno nome.o.ip] [--porta 51820]
          crea le chiavi di Janice, la configurazione del tunnel e vpn.json nella casa, e prepara lo script da
          lanciare una volta come amministratore (installa il tunnel e le regole del firewall)
  installa   lancia quello script, con la richiesta di Windows per l'amministratore (si può rilanciare)
  stato      com'è il tunnel adesso (wg show)
  esterno <nome.o.ip>   cambia l'indirizzo esterno che l'app usa fuori casa (per i telefoni nuovi)

Cosa sta dove:
  * C:\\Janice-casa\\credenziali\\vpn\\janice.conf: la configurazione del tunnel, con la chiave privata di Janice.
    Resta lì: il servizio di WireGuard la rilegge a ogni avvio. La cartella credenziali non va mai nel codice né nei
    backup non cifrati;
  * janice-wg.conf, accanto: la stessa cosa nel formato di «wg syncconf» (senza Address). Il tunnel acceso si cambia
    solo da amministratore, e Janice non lo è: per questo «installa» mette anche un'attività di Windows (SYSTEM,
    all'avvio) che guarda questo file e, quando cambia, lo passa al tunnel acceso. L'attività non esegue niente di
    ciò che c'è nel file: wg lo legge solo come configurazione;
  * vpn.json nella casa: solo le parti pubbliche (rete, indirizzo di Janice, porta, chiave pubblica, indirizzo del PC
    in casa, indirizzo esterno). Lo legge identita/telefoni.py.

Rete: 10.99.0.0/24, Janice è 10.99.0.1, i telefoni da 10.99.0.2 in su (uno per telefono, mai riusato).
Solo la libreria standard; i comandi sono wg.exe e wireguard.exe di WireGuard per Windows (licenza MIT/GPL-2.0, ma
come programma separato, non dentro Janice: README, sezione Licenza).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading

from .. import casa

RETE = "10.99.0.0/24"
JANICE = "10.99.0.1"
PORTA = 51820
TUNNEL = "janice"                     # il nome del tunnel è il nome del file .conf
PORTA_WEB, PORTA_ABBINAMENTO = 8765, 8766
WIREGUARD = os.environ.get("JANICE_WIREGUARD", r"C:\Program Files\WireGuard")

_lock = threading.Lock()


class ErroreVPN(RuntimeError):
    pass


def _cartella() -> str:
    return os.path.dirname(casa.percorso("credenziali", "vpn", TUNNEL + ".conf"))


def file_conf() -> str:
    return os.path.join(_cartella(), TUNNEL + ".conf")


def file_sync() -> str:
    return os.path.join(_cartella(), TUNNEL + "-wg.conf")


def _scrivi_sync(testo_conf: str):
    """Da janice.conf al formato di «wg syncconf»: via Address, DNS, MTU e commenti (wg non li conosce)."""
    righe = [r for r in testo_conf.splitlines()
             if r.strip() and not r.lstrip().startswith("#")
             and not re.match(r"\s*(Address|DNS|MTU|Table|PreUp|PostUp|PreDown|PostDown)\s*=", r, re.I)]
    _scrivi(file_sync(), "\n".join(righe).replace("\n[Peer]", "\n\n[Peer]") + "\n")


TASK = "Janice VPN"


def _vigile() -> str:
    """Il comando dell'attività di Windows: ogni 5 secondi, se janice-wg.conf è cambiato, lo passa al tunnel acceso.
    In base64 (-EncodedCommand) per non dover pensare alle virgolette."""
    import base64
    wg = os.path.join(WIREGUARD, "wg.exe")
    giro = (f"$f = '{file_sync()}'; $visto = 0; while ($true) {{ "
            f"$m = (Get-Item -LiteralPath $f -ErrorAction SilentlyContinue).LastWriteTimeUtc.Ticks; "
            f"if ($m -and $m -ne $visto) {{ & '{wg}' syncconf {TUNNEL} $f; if ($LASTEXITCODE -eq 0) {{ $visto = $m }} }}; "
            f"Start-Sleep -Seconds 5 }}")
    return base64.b64encode(giro.encode("utf-16-le")).decode("ascii")


def file_script() -> str:
    return os.path.join(_cartella(), "installa-vpn.ps1")


def _wg(*argomenti: str, ingresso: str | None = None) -> str:
    exe = os.path.join(WIREGUARD, "wg.exe")
    if not os.path.exists(exe):
        raise ErroreVPN(f"manca {exe}: installa WireGuard per Windows da https://www.wireguard.com/install/")
    r = subprocess.run([exe, *argomenti], input=ingresso, capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        raise ErroreVPN((r.stderr or r.stdout).strip() or f"wg {' '.join(argomenti)} non è riuscito")
    return r.stdout.strip()


def _scrivi(p: str, testo: str):
    tmp = p + ".nuovo"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(testo)
    os.replace(tmp, p)


# ------------------------------------------------------------------ preparazione (una volta)

def prepara(casa_ip: str, esterno: str | None, porta: int = PORTA, rifai: bool = False) -> dict:
    conf = file_conf()
    if os.path.exists(conf) and not rifai:
        raise ErroreVPN(f"la VPN è già preparata ({conf}). Con --rifai si ricomincia da capo, e i telefoni "
                        "abbinati vanno abbinati di nuovo")
    privata = _wg("genkey")
    pubblica = _wg("pubkey", ingresso=privata + "\n")
    _scrivi(conf, f"# Il tunnel di Janice (python -m janice vpn). Contiene la chiave privata: non copiarlo altrove.\n"
                  f"[Interface]\nPrivateKey = {privata}\nAddress = {JANICE}/24\nListenPort = {porta}\n")
    with open(conf, encoding="utf-8") as f:
        _scrivi_sync(f.read())
    v = {"rete": RETE, "janice": JANICE, "porta": porta, "chiave_pubblica": pubblica, "casa": casa_ip,
         "esterno": esterno or None}
    _scrivi(os.path.join(casa.CASA, "vpn.json"), json.dumps(v, ensure_ascii=False, indent=2) + "\n")
    _scrivi(file_script(), _script(conf, porta))
    return v


def _script(conf: str, porta: int) -> str:
    """Lo script da lanciare come amministratore. Si può leggere prima: fa solo le cose elencate in cima."""
    import base64
    wg = os.path.join(WIREGUARD, "wireguard.exe")

    def base64_in_chiaro() -> str:
        return base64.b64decode(_vigile()).decode("utf-16-le")
    return f"""# Janice · installazione della VPN (da lanciare come amministratore).
# Fa cinque cose, e nient'altro (si può rilanciare: rifà solo ciò che manca):
#   1. installa il tunnel «{TUNNEL}» di WireGuard come servizio di Windows, dalla configurazione di Janice
#      (se c'è già, lo riavvia, così rilegge i telefoni);
#   2. apre nel firewall la porta UDP {porta} di WireGuard (l'unica porta verso internet, principio 6 rev. 9);
#   3. lascia entrare l'interfaccia web di Janice (TCP {PORTA_WEB}) solo dai telefoni nella VPN ({RETE});
#   4. lascia entrare l'abbinamento (TCP {PORTA_ABBINAMENTO}) solo dalla rete di casa;
#   5. mette l'attività «{TASK}» (SYSTEM, all'avvio): quando Janice abbina o revoca un telefono e riscrive
#      {file_sync()}, la passa al tunnel acceso con «wg syncconf». Il comando, decodificato:
#      {base64_in_chiaro()}
$ErrorActionPreference = "Stop"
if (Get-Service "WireGuardTunnel`${TUNNEL}" -ErrorAction SilentlyContinue) {{
    Restart-Service "WireGuardTunnel`${TUNNEL}"
}} else {{
    & "{wg}" /installtunnelservice "{conf}"
}}
Get-NetFirewallRule -Group "Janice" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -Group "Janice" -DisplayName "Janice - WireGuard" -Direction Inbound -Protocol UDP -LocalPort {porta} -Action Allow | Out-Null
New-NetFirewallRule -Group "Janice" -DisplayName "Janice - interfaccia web dalla VPN" -Direction Inbound -Protocol TCP -LocalPort {PORTA_WEB} -LocalAddress {JANICE} -RemoteAddress {RETE} -Action Allow | Out-Null
New-NetFirewallRule -Group "Janice" -DisplayName "Janice - abbinamento dei telefoni" -Direction Inbound -Protocol TCP -LocalPort {PORTA_ABBINAMENTO} -RemoteAddress LocalSubnet -Action Allow | Out-Null
$azione = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand {_vigile()}"
$quando = New-ScheduledTaskTrigger -AtStartup
$chi = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$come = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "{TASK}" -Action $azione -Trigger $quando -Principal $chi -Settings $come -Force | Out-Null
Stop-ScheduledTask -TaskName "{TASK}" -ErrorAction SilentlyContinue
Start-ScheduledTask -TaskName "{TASK}"
Write-Host ""
Write-Host "Fatto: tunnel {TUNNEL} acceso, firewall pronto, telefoni aggiornati da soli." -ForegroundColor Green
Read-Host "Invio per chiudere"
"""


def installa():
    """Lancia lo script come amministratore: Windows chiede conferma (UAC). Lo riscrive prima, così è sempre quello
    di questa versione di Janice (si può rilanciare)."""
    p, conf = file_script(), file_conf()
    if not os.path.exists(conf):
        raise ErroreVPN("prima: python -m janice vpn prepara --casa <indirizzo del PC in casa>")
    v = casa.leggi_json("vpn.json", {}) or {}
    with open(conf, encoding="utf-8") as f:
        _scrivi_sync(f.read())
    _scrivi(p, _script(conf, v.get("porta", PORTA)))
    if sys.platform != "win32":
        raise ErroreVPN("serve Windows")
    argomenti = f"-NoProfile -ExecutionPolicy Bypass -File \"{p}\""
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Start-Process powershell -Verb RunAs -ArgumentList '{argomenti}'"], check=True)


# ------------------------------------------------------------------ i telefoni (li chiama l'interfaccia web)

def _togli_dal_file(testo: str, wg: str) -> str:
    blocchi = re.split(r"(?=^\[Peer\]$)", testo, flags=re.MULTILINE)
    return "".join(b for b in blocchi if f"PublicKey = {wg}\n" not in b + "\n")


def aggiungi(wg: str, ip: str):
    """Un telefono appena abbinato entra nella VPN: nel file (vale dal prossimo avvio del tunnel) e subito nel tunnel
    acceso. Se il tunnel non è acceso basta il file."""
    with _lock:
        conf = file_conf()
        if not os.path.exists(conf):
            raise ErroreVPN("la VPN non è preparata: python -m janice vpn prepara")
        with open(conf, encoding="utf-8") as f:
            testo = _togli_dal_file(f.read(), wg).rstrip("\n") + "\n"
        testo += f"\n[Peer]\n# abbinato da Janice\nPublicKey = {wg}\nAllowedIPs = {ip}/32\n"
        _scrivi(conf, testo)
        _scrivi_sync(testo)              # l'attività «Janice VPN» lo passa al tunnel acceso entro 5 secondi
    try:
        _wg("set", TUNNEL, "peer", wg, "allowed-ips", f"{ip}/32")
    except ErroreVPN:
        pass                             # senza amministratore è normale: ci pensa l'attività


def togli(wg: str):
    """Un telefono revocato esce dalla VPN, nel file e subito."""
    with _lock:
        conf = file_conf()
        if os.path.exists(conf):
            with open(conf, encoding="utf-8") as f:
                testo = _togli_dal_file(f.read(), wg)
            _scrivi(conf, testo)
            _scrivi_sync(testo)
    try:
        _wg("set", TUNNEL, "peer", wg, "remove")
    except ErroreVPN:
        pass


def stato() -> str:
    return _wg("show", TUNNEL)


def cambia_esterno(esterno: str):
    v = casa.leggi_json("vpn.json", None)
    if not v:
        raise ErroreVPN("la VPN non è preparata")
    v["esterno"] = esterno or None
    _scrivi(os.path.join(casa.CASA, "vpn.json"), json.dumps(v, ensure_ascii=False, indent=2) + "\n")


# ------------------------------------------------------------------ dalla riga di comando

def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="janice vpn", description="La VPN di Janice (WireGuard)")
    sub = ap.add_subparsers(dest="comando", required=True)
    p = sub.add_parser("prepara", help="chiavi, configurazione e script d'installazione")
    p.add_argument("--casa", required=True, help="l'indirizzo del PC nella rete di casa, per esempio 192.168.1.10")
    p.add_argument("--esterno", help="l'indirizzo per i telefoni fuori casa (nome DNS dinamico o IP pubblico)")
    p.add_argument("--porta", type=int, default=PORTA)
    p.add_argument("--rifai", action="store_true", help="ricomincia da capo (chiavi nuove)")
    sub.add_parser("installa", help="lancia lo script d'installazione come amministratore (si può rilanciare)")
    sub.add_parser("stato", help="com'è il tunnel adesso")
    e = sub.add_parser("esterno", help="cambia l'indirizzo esterno")
    e.add_argument("indirizzo")
    a = ap.parse_args(argv)
    try:
        if a.comando == "prepara":
            v = prepara(a.casa, a.esterno, a.porta, a.rifai)
            print(f"\n  ◆ VPN preparata: Janice è {v['janice']} nella rete {v['rete']}, porta UDP {v['porta']}.")
            print(f"    Configurazione: {file_conf()}")
            print(f"    Script da lanciare una volta come amministratore: {file_script()}")
            print("    Leggilo pure prima; poi: python -m janice vpn installa\n")
            print(f"  · Sul modem: inoltra la porta UDP {v['porta']} verso {v['casa']} (solo quella).\n")
        elif a.comando == "installa":
            installa()
            print("  · Windows chiede il permesso dell'amministratore: lo script si apre in un'altra finestra.")
        elif a.comando == "stato":
            try:
                print(stato() or "  · il tunnel è acceso ma nessun telefono si è ancora collegato")
            except ErroreVPN as err:
                print(f"  · {err}\n    (wg show vuole un PowerShell da amministratore)")
        elif a.comando == "esterno":
            cambia_esterno(a.indirizzo)
            print("  · indirizzo esterno cambiato: vale per i telefoni abbinati da ora")
    except ErroreVPN as err:
        print(f"  ✗ {err}")
        sys.exit(1)


if __name__ == "__main__":
    main()
