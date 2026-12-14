# Janice

**Un assistente AI di casa che gira in locale, a voce e per iscritto, con una memoria che dura e il riconoscimento di
chi parla. Quanto può fare da solo e cosa può raggiungere fuori lo decidono le persone di casa, e tutto si registra.**

*[Read in English](README.md)*

Janice gira su un solo PC Windows. Il modello linguistico gira in locale con Ollama. Trascrizione, riconoscimento di
chi parla e ricerca nella memoria girano sulla stessa macchina. Il progetto si regge su tre principi:

- **Privato per impostazione.** Codice e dati restano separati. Tutto ciò che è personale (chi vive in casa,
  personalità, memoria, registri, impronte della voce) sta in una cartella di casa fuori dal repository. I dati escono
  dalla macchina solo da un unico punto d'uscita, con un elenco di indirizzi ammessi, e ogni uscita si registra.
- **Sa chi parla.** Ogni richiesta porta con sé chi parla e con quale certezza. Chi non è verificato è trattato come
  ospite e non può agire sui dati personali.
- **Tre sistemi per giudicare.** Un classificatore veloce sul processore (System One) risponde in una frazione di
  secondo alle domande semplici, come «questa frase è rivolta a me?», e quando non è sicuro passa la mano al modello
  linguistico locale (System Two). Un modello esterno (System 3) lavora fuori dalla conversazione, per migliorare
  Janice, e solo con l'approvazione di una persona.

> **Stato: sperimentale.** Sviluppato e provato in una sola casa, su Windows con una scheda video NVIDIA da 12 GB.
> Commenti, nomi nel codice e risposte dell'assistente sono in italiano. I documenti di progetto non sono pubblici.

## Funzioni

- **Interfacce scritta e vocale.** La parte vocale comprende rilevamento del parlato, trascrizione (faster-whisper),
  riconoscimento della fine del turno e cancellazione dell'eco, così funziona anche con le casse accese. Anche la
  sintesi vocale è in locale.
- **Riconoscimento di chi parla.** Alla tastiera, l'utente Windows corrisponde a una persona. A voce, l'impronta di
  chi parla si confronta, sul processore, con quelle registrate delle persone di casa. L'audio non si conserva mai.
- **Memoria che dura.** Ogni conversazione si salva come episodio. Il modello ne ricava i fatti da tenere, e nelle
  conversazioni dopo si ripescano quelli che servono. La ricerca è mista, per significato e per parole, con PostgreSQL,
  pgvector e multilingual-e5-small. I ricordi degli ospiti stanno in una base a parte. Le conversazioni da cui è
  rimasto fuori troppo si rileggono di notte.
- **Autonomia a livelli.** Ogni strumento che cambia qualcosa (lista della spesa, promemoria, appunti su cosa
  migliorare) passa da un unico blocco, con tre livelli per ogni azione: propone, agisce con conferma, agisce da sola.
  Ogni azione parte da «propone», e le persone di casa alzano il livello un'azione alla volta. Ogni proposta, conferma
  ed esecuzione si registra nello spazio di dati della persona a cui appartiene.
- **Accesso al web controllato.** Solo lettura in https, per ora verso Wikipedia e Open-Meteo, limitata a un elenco di
  indirizzi ammessi. Una richiesta che contiene il nome di una persona di casa non parte mai.
  - *Meteo:* previsioni ora per ora da ICON-2I (Italia, 2 km) ed ECMWF IFS (tutto il mondo). Gli ensemble danno la
    probabilità di pioggia e quanto è sicura la previsione, e per oggi c'è la pioggia a passi di 15 minuti delle
    prossime ore.
  - *Wikipedia:* le voci si salvano intere in casa, divise in pezzi, e Janice sceglie il passaggio che risponde alla
    domanda per parole e per significato, non solo l'inizio della voce.
  - *Attese:* quando uno strumento tarda, Janice dice cosa sta facendo.
- **App per il telefono e interfaccia web.** Una pagina nel browser del PC, e un'app Android sottile che mostra la
  stessa pagina da ovunque, sempre dentro la VPN WireGuard di Janice. Il telefono si abbina una volta con un QR, firma
  ogni accesso con una chiave nel Keystore di Android e registra soltanto l'audio: trascrizione, riconoscimento di chi
  parla e voce restano in casa. Le notifiche arrivano dentro la VPN, senza Google né altri servizi push. Vedi
  [`app-android/README.md`](app-android/README.md).
- **Calendario Google, tenuto in casa.** Lettura e scrittura con OAuth sul PC, e il token cifrato da Windows. I
  calendari si copiano nella cartella di casa, ognuno nello spazio a cui appartiene; gli appuntamenti nuovi chiedono
  conferma. Possono collegare un account solo le persone abilitate in `persone.json`.
- **Gmail, in sola lettura, tenuta in casa.** La posta si copia nello spazio di chi la collega e si cerca lì; gli
  allegati si scaricano solo quando servono. Se a chiedere dati personali è una voce non riconosciuta, serve la
  conferma del proprietario.
- **La casella email di Janice.** IMAP/SMTP, con la copia nello spazio comune. Le mail automatiche finiscono in una
  cartella a parte; Janice risponde da sola solo in un elenco chiuso di casi, con un testo fisso scritto dal
  programma e con dei limiti per mittente e per giorno. Le mail di fuori le legge prima un modello in quarantena,
  senza strumenti, che restituisce un riassunto a campi fissi. Scrivere a un indirizzo nuovo si approva dall'app.
- **Difese contro il testo scritto da altri.** Posta, calendario e Wikipedia arrivano al modello solo dentro una
  cornice fissa, con la fonte. Un rilevatore a regole segnala e registra il testo che sembra un'istruzione, e
  un'azione i cui parametri vengono solo da un testo di fuori non parte mai da sola.
- **Miglioramento sotto supervisione.** Di notte si esportano gli appunti su cosa migliorare, con i nomi resi anonimi.
  Un modello esterno prepara un piano, e non parte niente finché una persona non lo approva.

## Com'è fatta

Nove blocchi, un pacchetto per blocco. Si parlano con tre messaggi (richiesta, evento, proposta d'azione), definiti in
[`janice/messaggi.py`](janice/messaggi.py). Sopra i blocchi c'è il nucleo ([`janice/nucleo.py`](janice/nucleo.py)): la
sessione che ogni interfaccia usa.

| Blocco | Pacchetto | Oggi |
|---|---|---|
| 1 Interfacce | `janice.interfacce` | Terminale; voce (`janice.interfacce.voce`); pagina web sul PC e nell'app del telefono (`janice.interfacce.web`), con la voce dal telefono; notifiche per persona |
| 2 Identità | `janice.identita` | Utente Windows → persona (certo); voce → persona (`voce.py`, sul processore); telefoni abbinati, con firme verificate solo su chiavi pubbliche (`telefoni.py`, `firma.py`) |
| 3 Orchestratore | `janice.orchestratore` | Una sola richiesta al modello; le frasi sulle azioni le scrive il programma |
| 4 Strato dei modelli | `janice.modelli` | Capacità → motori (Ollama), turni della scheda video con precedenza alla conversazione |
| 5 Memoria | `janice.memoria` | Episodi e testimonianze in PostgreSQL + pgvector (ricerca per significato e per parole); gli ospiti in una base a parte |
| 6 Strumenti | `janice.strumenti` | Spesa, promemoria (arrivano sul telefono all'ora giusta), cose da migliorare, meteo, enciclopedia, calendario Google, Gmail (in sola lettura), la casella di Janice (`casella.py`, `quarantena.py`) |
| 7 Azioni | `janice.azioni` | Livelli, conferme, un registro per lo spazio di ogni persona; l'elenco «Da approvare», che si decide solo dall'app (`proposte.py`) |
| 8 Punto d'uscita | `janice.uscita` | L'unica strada per uscire di casa: elenco degli indirizzi ammessi, limiti, registro; OAuth e chiamate a Google (`google.py`) |
| 9 Infrastruttura | `janice.infrastruttura` | La VPN di Janice per i telefoni, con WireGuard per Windows (`vpn.py`); il nome di casa su internet, con DuckDNS (`ddns.py`) |

### Tre sistemi per giudicare

- **Il System One** ([`janice/modelli/sistema_uno.py`](janice/modelli/sistema_uno.py)) risponde alle domande veloci
  senza un modello linguistico, per esempio «questa frase è rivolta a Janice?». Usa multilingual-e5-small più una
  regressione logistica, sul processore, in una frazione di secondo. Quando non è sicuro passa la domanda al System Two.
- **Il System Two** è il modello linguistico locale in Ollama. Si occupa della conversazione, degli strumenti e della
  memoria.
- **Il System 3** ([`janice/sistema_tre`](janice/sistema_tre)) migliora Janice fuori dalla conversazione, con un
  modello esterno. Oggi è Claude Code, ma il fornitore si può cambiare. I suoi piani partono solo dopo l'approvazione
  di una persona, e solo se da allora non è cambiato neanche un carattere.

### Un'architettura sola

Janice ha un solo punto d'ingresso (`python -m janice`) e un solo ambiente Python. Una funzione nuova entra in uno di
questi posti:
- uno strumento nel registro (`janice/strumenti`);
- un comando del nucleo (`janice/nucleo.py`);
- una capacità dello strato dei modelli;
- un modo d'avvio (`janice/__main__.py`).

Non diventa mai uno script a parte con una logica sua. In pratica:

- **Le interfacce fanno solo ingresso e uscita.** Chi parla, la conversazione, la memoria, i comandi e la chiusura
  stanno nel nucleo, uguali per tutte le interfacce.
- **Uno strumento si descrive del tutto** nel registro: cosa fa, il rischio, lo spazio, la domanda di conferma, la
  frase d'esito. Aggiungerne uno non tocca l'orchestratore.
- **Tre cartelle:** il codice (questo repository), la cartella di casa (privata) e la cartella dei programmi (ambiente
  Python, voce, modelli grandi). Tutto quello che sta nella cartella dei programmi si può riscaricare.

## Cosa serve

- Windows 10 o 11 e Python 3.11.
- [Ollama](https://ollama.com) acceso, con un modello che sappia chiamare gli strumenti. La configurazione d'esempio
  ([`janice/modelli/capacita.json`](janice/modelli/capacita.json)) usa `gemma4-prova`, un nome dato in locale: va
  sostituito con un modello che hai in Ollama, nel tuo `capacita.json` dentro la cartella di casa.
- Per la voce: una scheda video NVIDIA con CUDA (per la trascrizione), un microfono, e una versione locale del server di
  sintesi vocale **ZONOS3-Mini**, che qui non c'è. Ginevra è la voce che Janice usa con quel server.
- [Docker Desktop](https://www.docker.com/products/docker-desktop/), per il database della memoria: Janice tiene
  PostgreSQL con pgvector in un contenitore suo, raggiungibile solo dal PC.

Il terminale e il collaudo non hanno bisogno della parte vocale.

## Per partire

In un terminale (PowerShell o Prompt dei comandi), dalla cartella del repository:

```
python -m venv C:\Janice-programmi\ambiente
C:\Janice-programmi\ambiente\Scripts\python.exe -m pip install -r requirements.txt
```

`requirements.txt` fissa le versioni provate il 13 dicembre 2026, comprese le librerie NVIDIA per la voce.

Poi crea la cartella di casa, `C:\Janice-casa`, con almeno questi file:

| File | Cosa contiene |
|---|---|
| `personalita.txt` | Le istruzioni di carattere e di stile di Janice (obbligatorio) |
| `persone.json` | Chi vive in casa. Ogni persona ha uno spazio di dati suo |
| `identita.json` | Quale utente Windows è quale persona |

```json
{"persone": {"anna":  {"nome": "Anna",  "spazio_attivo": true},
             "bruno": {"nome": "Bruno", "spazio_attivo": false}}}
```

```json
{"windows": {"Anna": "anna"}}
```

`spazio_attivo` dice se quella persona ha già deciso le regole dei suoi dati. Finché è `false` entra come ospite: il
suo spazio non si rilegge di notte, da lì non esce niente di casa, e la sua impronta della voce si registra solo con
lei presente. Senza `persone.json` tutti sono ospiti.

File facoltativi: `capacita.json` (quale motore serve ogni capacità), `livelli.json` (quanto può fare Janice da
sola), `uscita.json` (gli indirizzi da cui può leggere), `dizionario.txt` (la pronuncia), `esempi_rivolta.json`
(frasi d'esempio per il System One). Memoria, registri e impronte della voce Janice li crea da sola nella cartella di
casa.

Il database della memoria si prepara una volta con `python -m janice postgres prepara`: crea il contenitore, gli
utenti e le due basi. Le password le genera lui e restano nella cartella di casa (`credenziali\postgres.json`).

Poi si avvia con `Janice.bat`, oppure con `python -m janice terminale`.

### Collaudo senza scheda video

```
python collaudo/senza_gpu.py
```

Fa il giro intero con un modello finto e una cartella di casa temporanea: messaggi, conferme, rifiuti, registri,
punto d'uscita, memoria. La prima volta scarica da Hugging Face il modello della memoria (multilingual-e5-small). La
memoria usa lo stesso PostgreSQL, con basi sue che rifà a ogni giro (`janice_collaudo*`): prima serve `postgres prepara`.

## Modi d'avvio

`Janice.bat [modo]` equivale a `python -m janice [modo]`. I file `.bat` con «Janice» nel nome sono scorciatoie verso
`Janice.bat`.

| Modo | Cosa fa |
|---|---|
| `terminale` (predefinito) | Parli con Janice scrivendo. Comandi: `/nuova`, `/spesa`, `/promemoria`, `/eventi`, `/aiuto`, `/esci` |
| `voce` | Parli con Janice a voce |
| `web` | Parli con Janice dal browser, su `http://127.0.0.1:8765`; serve anche l'app del telefono dentro la VPN. Da qui si abbinano e si revocano i telefoni |
| `google` | L'account Google: `collega`, `calendari`, `sincronizza`, `stato`, `scollega` (la prima volta: passi in cima a `janice/uscita/google.py`) |
| `posta-janice` | La casella email di Janice: `collega`, `stato`, `sincronizza`, `scollega` |
| `vpn` | La VPN dei telefoni: `prepara --casa <indirizzo del PC>`, `installa` (una volta, da amministratore), `stato` |
| `ddns` | Il nome di casa su internet: `configura <nome>`, `aggiorna`, `stato` |
| `avvisa` | Manda una notifica di prova: `avvisa <persona> "testo"` |
| `piano` | Janice presenta a voce l'ultimo piano del System 3 |
| `approva`, `esporta` | Il System 3: approvazione dei piani, esportazione notturna |
| `memoria`, `strato` | La memoria e lo strato dei modelli come servizi locali |
| `rileggi` | Rilegge le conversazioni messe da parte (di notte lo fa da sola) |
| `importa-memoria <file>` | Porta nella memoria i ricordi di una memoria SQLite di prima, senza doppioni |
| `postgres` | Il database della memoria: `prepara` (una volta), `avvia`, `ferma`, `stato`, `copia` (copia di sicurezza con pg_dump), `migra` (dalla memoria SQLite di prima) |
| `impronta` | Le impronte della voce: `iscrivi <persona> --microfono` o `--file`, `prova`, `cancella <persona>` |
| `collaudo` | Il giro intero senza scheda video |
| `collaudo-quarantena`, `collaudo-difese` | I collaudi del lettore in quarantena delle mail e delle difese contro il testo scritto da altri |

## Cartelle e impostazioni

| Variabile | Predefinita | Che cos'è |
|---|---|---|
| `JANICE_CASA` | `C:\Janice-casa` | La cartella di casa: tutto ciò che è privato |
| `JANICE_PROGRAMMI` | `C:\Janice-programmi` | Ambiente Python, server della voce, modelli grandi |
| `JANICE_ZONOS` | `%JANICE_PROGRAMMI%\zonos3` | Il server ZONOS3 |
| `JANICE_MODELLI_ORECCHIO` | `%JANICE_PROGRAMMI%\modelli` | I modelli della trascrizione |
| `JANICE_CUFFIE` | `0` | `1` con le cuffie: ogni voce interrompe Janice |

Le altre variabili `JANICE_*` regolano la voce e i servizi, e sono descritte nei file che le leggono.

## Privacy

- **Nel codice non ci sono nomi di persone vere.** Quelli negli esempi e nel collaudo sono di fantasia.
- **L'audio non si scrive mai su disco.** L'impronta della voce è un vettore, ma resta un dato biometrico:
  `python -m janice impronta cancella <persona>` la cancella.
- **Tutto ciò che esce di casa passa dal blocco 8**, e ogni uscita, riuscita o rifiutata, si scrive nello spazio di
  quella persona.

## Costruita con

multilingual-e5-small (MIT), Smart Turn v3.2 di pipecat-ai (BSD-2), ERes2Net di 3D-Speaker nella versione ONNX di
sherpa-onnx (Apache-2.0), faster-whisper, PostgreSQL, pgvector, Ollama. L'idea dei turni alla scheda video con precedenza alla
conversazione viene da GLaDOS (solo l'idea, nessun codice).

Codice di terzi: `janice/interfacce/web/pagina/qrcode.js` è QR Code Generator for JavaScript 2.0.4 di Kazuhiko
Arase, licenza MIT (intestazione nel file). L'app Android usa la libreria ufficiale di WireGuard per il tunnel.

## Licenza

[Apache License 2.0](LICENSE).

---

Davide Simoncini, sviluppatore freelance a Viareggio. [vcloudz.it](https://vcloudz.it)
