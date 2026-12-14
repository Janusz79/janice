# Janice · codice

Il software di Janice, l'assistente AI di casa. Licenza Apache-2.0.

Il codice è pubblico; tutto ciò che è privato (chi vive in casa, personalità, memoria, configurazione, registri,
impronte della voce) sta nella **cartella di casa**, indicata da `JANICE_CASA` (predefinita `C:\Janice-casa`).
Vedi `janice/casa.py`. Nel codice non ci sono nomi di persone vere: quelli che compaiono negli esempi e nel collaudo
sono di fantasia.

## La cartella di casa

Il minimo per partire:

| File | Cosa contiene |
|---|---|
| `personalita.txt` | le istruzioni di carattere e di stile di Janice (obbligatorio) |
| `persone.json` | chi vive in casa; ogni persona ha uno spazio di dati suo |
| `identita.json` | quale utente Windows è quale persona (riconoscimento della macchina) |

```json
{"persone": {"anna":  {"nome": "Anna",  "spazio_attivo": true},
             "bruno": {"nome": "Bruno", "spazio_attivo": false}}}
```

`spazio_attivo` dice se quella persona ha già deciso le regole dei suoi dati. Finché è `false` entra come ospite, il
suo spazio non si rilegge di notte e non esce di casa (né verso internet né verso il System 3), e la sua voce si iscrive
solo con lei presente. Senza `persone.json` tutti sono ospiti.

```json
{"windows": {"Anna": "anna"}}
```

Facoltativi: `capacita.json` (quale motore serve ogni capacità; se manca, `janice/modelli/capacita.json`),
`livelli.json`, `uscita.json`, `dizionario.txt`, `esempi_rivolta.json` (frasi vere per il System One; se manca,
quelle d'esempio del codice). Memoria, registri e impronte della voce Janice li crea da sola dentro la casa.

## Regola di base: un'architettura sola

Janice ha un solo punto d'ingresso (`python -m janice`) e un solo ambiente Python. Ogni funzione nuova entra come
parte di un blocco: uno strumento nel registro (`janice/strumenti`), un comando del nucleo (`janice/nucleo.py`), una
capacità dello strato dei modelli o un modo d'avvio (`janice/__main__.py`). Passa dal nucleo e non diventa uno script
separato con logica propria. Le prove si possono fare a parte, ma prima di usarle davvero si portano nel codice e la
prova si chiude. Nessun file del codice dipende da percorsi fuori da quelli scritti in `janice/casa.py`.

Cosa vuol dire in pratica:

- **Le interfacce fanno solo ingresso e uscita.** Chi parla, la conversazione, la memoria, i comandi e la chiusura
  stanno nel nucleo (`Sessione`), uguali per il terminale, la voce e quelle che verranno.
- **Uno strumento si descrive del tutto** nel registro: cosa fa, rischio, spazio, cosa dice di saper fare, domanda di
  conferma, frase d'esito, domanda se manca un parametro. L'orchestratore non si tocca.
- **Ginevra ha un solo collegamento** (`janice/interfacce/voce/ginevra.py`), per chiunque debba far parlare Janice.
- **Tre cartelle:** il codice (pubblico), `C:\Janice-casa` (privato), `C:\Janice-programmi` (ambiente Python, Ginevra,
  modelli grandi: si possono riscaricare).

## Com'è fatto

Un pacchetto per blocco dell'architettura logica (i documenti di progetto sono privati e non stanno qui):

| Blocco | Pacchetto | Oggi |
|---|---|---|
| 1 Interfacce | `janice.interfacce` | terminale; voce con Ginevra (`janice.interfacce.voce`) |
| 2 Identità | `janice.identita` | riconoscimento della macchina (utente Windows → persona, certo); alla voce, chi parla dalla voce (`voce.py`, sul processore) |
| 3 Orchestratore | `janice.orchestratore` | una sola richiesta al modello; frasi sulle azioni scritte dal programma |
| 4 Strato dei modelli | `janice.modelli` | capacità → motori (Ollama in locale), turni della scheda video |
| 5 Memoria | `janice.memoria` | episodi e testimonianze (SQLite + ricerca per significato) |
| 6 Strumenti | `janice.strumenti` | spesa, promemoria, cose da migliorare; solo strumenti veri |
| 7 Azioni | `janice.azioni` | livelli, conferme, registri per spazio |
| 8 Punto d'uscita | `janice.uscita` | primo passo: sola lettura verso Wikipedia e Open-Meteo, elenco ammessi in `uscita.json`, registro `uscite.jsonl` |

I blocchi si parlano con i tre messaggi del contratto 1.0 (`janice/messaggi.py`). Per ora girano tutti nello stesso processo. Sopra i blocchi c'è il nucleo (`janice/nucleo.py`): la
sessione che ogni interfaccia usa.

## Avvio

Un solo avvio: `Janice.bat [modo]`, cioè `python -m janice [modo]` con l'ambiente di `C:\Janice-programmi\ambiente`.
Le icone «Parla con Janice (terminale)», «(voce)» e «Janice presenta il piano» sono scorciatoie verso `Janice.bat`.

| Modo | Cosa fa |
|---|---|
| `terminale` (predefinito) | parla con Janice scrivendo. Comandi: `/nuova`, `/spesa`, `/promemoria`, `/eventi`, `/aiuto`, `/esci` |
| `voce` | parla con Janice a voce, con Ginevra. Alla tastiera valgono gli stessi comandi, senza `/` |
| `piano` | Janice presenta a voce l'ultimo piano del System 3 |
| `approva`, `esporta` | il System 3: approvazione dei piani, esportazione notturna |
| `memoria`, `strato` | memoria e strato dei modelli come servizi locali |
| `importa-memoria <file>` | porta nella memoria i ricordi di un'altra memoria (senza doppioni) |
| `impronta` | le impronte della voce: `iscrivi <persona> --microfono` o `--file`, `prova`, `cancella <persona>` |
| `collaudo` | il giro intero senza scheda video |

Serve Ollama acceso con il modello indicato in `capacita.json` della casa. Al terminale chi scrive è l'utente Windows
(riconoscimento della macchina). Alla voce, se ci sono le impronte (`impronta`), chi parla lo dice la voce, turno per
turno, e chi non è riconosciuto con certezza è un ospite; senza impronte è la stessa persona del PC, ma non verificata.
Il modello della voce sta in `C:\Janice-programmi\modelli\parlatore` (si riscarica: vedi `janice/identita/voce.py`).

L'ambiente si ricrea con `python -m venv C:\Janice-programmi\ambiente` e
`C:\Janice-programmi\ambiente\Scripts\python.exe -m pip install -r requirements.txt`.
