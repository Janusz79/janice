# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Il solo punto d'ingresso di Janice: python -m janice <modo> [opzioni del modo].

Architettura unica: ogni modo d'avvio sta qui, ogni modo usa lo stesso ambiente
Python e gli stessi blocchi. Una funzione nuova non diventa uno script a parte: diventa uno strumento nel registro,
un comando del nucleo, una capacità dello strato dei modelli o, se serve davvero, un modo in questo elenco.
"""
import os
import runpy
import sys

CODICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# modo -> (modulo da eseguire, cosa fa)
MODI = {
    "terminale": ("janice.interfacce.terminale", "parla con Janice scrivendo (predefinito)"),
    "voce": ("janice.interfacce.voce", "parla con Janice a voce, con Ginevra"),
    "web": ("janice.interfacce.web", "parla con Janice dal browser del PC e dall'app del telefono"),
    "vpn": ("janice.infrastruttura.vpn", "la VPN di Janice (WireGuard): prepara, installa, stato"),
    "ddns": ("janice.infrastruttura.ddns", "il nome di casa su internet (DuckDNS): configura, aggiorna, stato"),
    "avvisa": ("janice.interfacce.notifiche", "manda una notifica di prova: avvisa <persona> <testo>"),
    "piano": ("janice.sistema_tre.leggi_piano", "Janice presenta a voce l'ultimo piano del System 3"),
    "approva": ("janice.sistema_tre.approva", "mostra o installa un piano del System 3 approvato"),
    "esporta": ("janice.sistema_tre.esporta", "esporta le cose da migliorare per il System 3"),
    "impronta": ("janice.identita.impronta", "le impronte della voce: iscrivi, prova, cancella"),
    "memoria": ("janice.memoria.memoria", "la memoria come servizio locale"),
    "rileggi": ("janice.memoria.rileggi", "rilegge con calma le conversazioni messe da parte (di notte)"),
    "importa-memoria": ("janice.memoria.importa", "porta nella memoria i ricordi di un'altra memoria"),
    "postgres": ("janice.memoria.postgres", "il database della memoria: prepara, avvia, ferma, stato, copia, migra"),
    "google": ("janice.uscita.google", "l'account Google: collega, stato, sincronizza, scollega"),
    "posta-janice": ("janice.uscita.posta_janice", "la casella email di Janice: collega, stato, sincronizza, scollega"),
    "strato": ("janice.modelli.strato", "lo strato dei modelli come servizio locale"),
    "collaudo": (os.path.join(CODICE, "collaudo", "senza_gpu.py"), "collaudo del giro intero senza scheda video"),
    "collaudo-quarantena": (os.path.join(CODICE, "collaudo", "quarantena.py"), "collaudo del lettore in quarantena delle mail"),
    "collaudo-difese": (os.path.join(CODICE, "collaudo", "difese.py"), "collaudo delle difese contro il testo scritto da altri"),
}


def aiuto():
    print("Uso: python -m janice <modo> [opzioni]\n\nModi:")
    for m, (_, cosa) in MODI.items():
        print(f"  {m:<16} {cosa}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    modo = argv[0] if argv and not argv[0].startswith("-") else "terminale"
    resto = argv[1:] if argv and argv[0] == modo else argv
    if modo in ("aiuto", "help"):
        return aiuto()
    if modo not in MODI:
        print(f"Modo sconosciuto: {modo}\n")
        aiuto()
        sys.exit(2)
    if modo == "terminale":                       # il predefinito, senza passare da runpy
        from .interfacce.terminale import main as terminale
        return terminale(resto)
    destinazione = MODI[modo][0]
    sys.argv = [f"janice {modo}", *resto]
    if destinazione.endswith(".py"):
        runpy.run_path(destinazione, run_name="__main__")
    else:
        runpy.run_module(destinazione, run_name="__main__", alter_sys=True)


main()
