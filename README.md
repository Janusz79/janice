# Janice

**A local-first home AI assistant, with voice and text, persistent memory and speaker identification. The household
decides how much it can do on its own and what it can reach outside, and everything is logged.**

*[Leggi in italiano](README.it.md)*

Janice runs on a single Windows PC. The language model runs locally through Ollama. Speech recognition, speaker
identification and memory search run on the same machine. The design rests on three principles:

- **Private by default.** Code and data are kept apart. Everything personal (household members, personality, memory,
  logs, voice prints) lives in a home folder outside the repository. Data leaves the machine only through a single exit
  point, with an allow-list, and every exit is logged.
- **Identity-aware.** Every request carries who is speaking and how certain that is. A speaker who isn't verified is
  treated as a guest and can't act on personal data.
- **Three systems for judgment.** A fast classifier on the CPU (System One) answers simple questions like "is this
  meant for me?" in a fraction of a second, and hands over to the local language model (System Two) when it isn't sure.
  An external model (System 3) works outside the conversation, on improving Janice, and only with a person's approval.

> **Status: experimental.** Developed and tested in one household, on Windows with a 12 GB NVIDIA GPU. Code comments,
> identifiers and the assistant's replies are in Italian. Design documents are not public.

## Features

- **Text and voice interfaces.** The voice pipeline covers speech detection, transcription (faster-whisper),
  end-of-turn detection and acoustic echo cancellation, so it works with open speakers. Speech synthesis is local.
- **Speaker identification.** At the keyboard, the Windows user maps to a person. By voice, a speaker embedding is
  compared with the household's enrolled voice prints, on the CPU. Raw audio is never stored.
- **Persistent memory.** Each conversation is stored as an episode. The model extracts the facts worth keeping, and
  relevant facts are retrieved in later conversations. Hybrid search (semantic and keyword) uses PostgreSQL with
  pgvector and multilingual-e5-small. Guests' memories live in a separate database. Conversations where too much was
  left out are reprocessed overnight.
- **Graduated autonomy.** Every tool that changes something (shopping list, reminders, improvement notes) goes through
  a single block, with three levels per action: propose, act after confirmation, act on its own. Each action starts at
  "propose", and the household raises the level one action at a time. Every proposal, confirmation and execution is
  logged in the data space of the person it belongs to.
- **Controlled web access.** Read-only HTTPS requests, currently to Wikipedia and Open-Meteo, limited to an allow-list.
  A request that contains a household member's name is never sent.
  - *Weather:* hour-by-hour forecasts from ICON-2I (Italy, 2 km) and ECMWF IFS (worldwide). Ensemble runs give the
    chance of rain and how confident the forecast is, and for today there's rain in 15-minute steps for the next hours.
  - *Wikipedia:* whole articles are saved at home, split into chunks, and Janice picks the passage that answers the
    question by keywords and by meaning, not just the opening of the article.
  - *Waiting:* when a tool is slow, Janice says what she's doing.
- **Phone app and web interface.** A browser page on the PC, and a thin Android app that shows the same page from
  anywhere, always inside Janice's own WireGuard VPN. The phone pairs once with a QR code, signs every login with a key
  in the Android Keystore, and only records audio: transcription, speaker identification and speech stay at home.
  Notifications arrive over the VPN, without Google or any push service. See [`app-android/README.md`](app-android/README.md).
- **Google Calendar, kept at home.** Read and write access through OAuth on the PC, with the token encrypted by Windows.
  Calendars are copied into the home folder, each into the data space it belongs to; new appointments need a
  confirmation. Only people enabled in `persone.json` can connect an account.
- **Gmail, read-only, kept at home.** Mail is copied into the owner's data space and searched there; attachments are
  downloaded only when asked for. Personal data asked for by an unrecognized voice needs the owner's confirmation.
- **Janice's own mailbox.** IMAP/SMTP, copied into the shared space. Automated mail is filed on its own; Janice
  answers by herself only in a closed list of cases, with fixed wording written by the program, and with limits per
  sender and per day. Mail from outside is first read by a quarantined model with no tools, which returns a fixed
  summary. Writing to a new address needs approval from the app.
- **Defenses against text written by others.** Mail, calendar entries and Wikipedia reach the model only inside a
  fixed frame with their source. A rule-based detector flags instruction-like text and logs it, and an action whose
  parameters come only from outside text never runs on its own.
- **Supervised self-improvement.** Improvement notes are exported overnight with names pseudonymized. An external model
  drafts a plan, and nothing runs until a person approves it.

## How it's built

Nine blocks, one package each. They talk through three messages (request, event, action proposal), defined in
[`janice/messaggi.py`](janice/messaggi.py). Above them sits the core ([`janice/nucleo.py`](janice/nucleo.py)): the
session every interface uses.

| Block | Package | Today |
|---|---|---|
| 1 Interfaces | `janice.interfacce` | Terminal; voice (`janice.interfacce.voce`); web page on the PC and in the phone app (`janice.interfacce.web`), with voice from the phone; notifications per person |
| 2 Identity | `janice.identita` | Windows user → person (certain); voice → person (`voce.py`, on the CPU); paired phones, with signatures checked against public keys only (`telefoni.py`, `firma.py`) |
| 3 Orchestrator | `janice.orchestratore` | One request to the model; the program writes the sentences about actions |
| 4 Model layer | `janice.modelli` | Capabilities → engines (Ollama), GPU turns with priority to conversation |
| 5 Memory | `janice.memoria` | Episodes and testimonies in PostgreSQL + pgvector (meaning and keyword search); guests in a separate database |
| 6 Tools | `janice.strumenti` | Shopping list, reminders (sent to the phone when they're due), notes on what to improve, weather, encyclopedia, Google Calendar, Gmail (read-only), Janice's own mailbox (`casella.py`, `quarantena.py`) |
| 7 Actions | `janice.azioni` | Levels, confirmations, a log for each person's space; the "To approve" list, decided only from the app (`proposte.py`) |
| 8 Way out | `janice.uscita` | The only road out of the house: allow-list, limits, log; Google OAuth and API calls (`google.py`) |
| 9 Infrastructure | `janice.infrastruttura` | Janice's VPN for the phones, with WireGuard for Windows (`vpn.py`); the home's name on the internet, with DuckDNS (`ddns.py`) |

### Three systems for judgment

- **System One** ([`janice/modelli/sistema_uno.py`](janice/modelli/sistema_uno.py)) answers fast questions without a
  language model, such as "is this sentence meant for Janice?". It uses multilingual-e5-small plus logistic regression,
  on the CPU, in a fraction of a second. When it isn't sure, it passes the question on.
- **System Two** is the local language model in Ollama. It handles conversation, tools and memory.
- **System 3** ([`janice/sistema_tre`](janice/sistema_tre)) improves Janice outside the conversation, with an external
  model. Today that's Claude Code, but the provider can be swapped. Its plans run only after a person approves them,
  and only if not a single character has changed since.

### One architecture

Janice has one entry point (`python -m janice`) and one Python environment. A new feature goes into one of these:
- a tool in the registry (`janice/strumenti`);
- a core command (`janice/nucleo.py`);
- a capability of the model layer;
- a start-up mode (`janice/__main__.py`).

It never becomes a separate script with its own logic. In practice:

- **Interfaces only handle input and output.** Who's speaking, the conversation, memory, commands and shutdown live in
  the core, the same for every interface.
- **A tool describes itself completely** in the registry: what it does, its risk, its space, the confirmation question,
  the result sentence. Adding one doesn't touch the orchestrator.
- **Three folders:** the code (this repository), the home folder (private) and the programs folder (Python
  environment, voice, large models). Everything in the programs folder can be downloaded again.

## What you need

- Windows 10 or 11 and Python 3.11.
- [Ollama](https://ollama.com), running, with a model that supports tool calling. The example configuration
  ([`janice/modelli/capacita.json`](janice/modelli/capacita.json)) uses `gemma4-prova`, a local name. Replace it with
  a model you have in Ollama, in your own `capacita.json` in the home folder.
- For voice: an NVIDIA graphics card with CUDA (transcription), a microphone, and a local build of the
  **ZONOS3-Mini** text-to-speech server, which is not included. Ginevra is the voice Janice uses with it.
- [Docker Desktop](https://www.docker.com/products/docker-desktop/), for the memory database: Janice runs PostgreSQL
  with pgvector in her own container, reachable only from the PC.

The terminal and the self-test don't need the voice parts.

## Getting started

In a terminal (PowerShell or Command Prompt), from the repository folder:

```
python -m venv C:\Janice-programmi\ambiente
C:\Janice-programmi\ambiente\Scripts\python.exe -m pip install -r requirements.txt
```

`requirements.txt` pins the versions tested on 13 December 2026, including the NVIDIA libraries for voice.

Then create the home folder, `C:\Janice-casa`, with at least these files:

| File | What it holds |
|---|---|
| `personalita.txt` | Janice's character and style instructions (required) |
| `persone.json` | Who lives in the house. Each person has their own data space |
| `identita.json` | Which Windows user is which person |

```json
{"persone": {"anna":  {"nome": "Anna",  "spazio_attivo": true},
             "bruno": {"nome": "Bruno", "spazio_attivo": false}}}
```

```json
{"windows": {"Anna": "anna"}}
```

`spazio_attivo` says whether that person has already decided the rules for their data. Until it's `true` they come in
as a guest: their space isn't reread at night, nothing from it leaves the house, and their voice print can be enrolled
only with them present. Without `persone.json`, everyone is a guest.

Optional files: `capacita.json` (which engine serves each capability), `livelli.json` (how much Janice can do on her
own), `uscita.json` (the addresses she may read from), `dizionario.txt` (pronunciation), `esempi_rivolta.json`
(example sentences for System One). Janice creates her memory, logs and voice prints inside the home folder herself.

Prepare the memory database once with `python -m janice postgres prepara`: it creates the container, the users and the
two databases. The passwords are generated and kept in the home folder (`credenziali\postgres.json`).

Then start her with `Janice.bat`, or `python -m janice terminale`.

### Self-test without a graphics card

```
python collaudo/senza_gpu.py
```

This runs the whole loop with a fake model and a temporary home folder: messages, confirmations, refusals, logs, the
way out, memory. The first time it downloads the memory model (multilingual-e5-small) from Hugging Face. Memory runs on
the same PostgreSQL, in throwaway databases of its own (`janice_collaudo*`), so run `postgres prepara` first.

## Modes

`Janice.bat [mode]` is the same as `python -m janice [mode]`. The `.bat` files with "Janice" in the name are
shortcuts to it.

| Mode | What it does |
|---|---|
| `terminale` (default) | Talk to Janice by typing. Commands: `/nuova`, `/spesa`, `/promemoria`, `/eventi`, `/aiuto`, `/esci` |
| `voce` | Talk to Janice by voice |
| `web` | Talk to Janice from the browser at `http://127.0.0.1:8765`; also serves the phone app inside the VPN. Phones are paired and revoked from here |
| `google` | Google account: `collega`, `calendari`, `sincronizza`, `stato`, `scollega` (first-time steps at the top of `janice/uscita/google.py`) |
| `posta-janice` | Janice's own mailbox: `collega`, `stato`, `sincronizza`, `scollega` |
| `vpn` | The phones' VPN: `prepara --casa <PC address>`, `installa` (once, as administrator), `stato` |
| `ddns` | The home's name on the internet: `configura <name>`, `aggiorna`, `stato` |
| `avvisa` | Sends a test notification: `avvisa <person> "text"` |
| `piano` | Janice reads out the latest System 3 plan |
| `approva`, `esporta` | System 3: approving plans, the nightly export |
| `memoria`, `strato` | Memory and the model layer as local services |
| `rileggi` | Rereads the conversations set aside (she does it on her own at night) |
| `importa-memoria <file>` | Brings memories in from an older SQLite memory, without duplicates |
| `postgres` | The memory database: `prepara` (once), `avvia`, `ferma`, `stato`, `copia` (backup with pg_dump), `migra` (from the SQLite memory used before) |
| `impronta` | Voice prints: `iscrivi <person> --microfono` or `--file`, `prova`, `cancella <person>` |
| `collaudo` | The whole loop without a graphics card |
| `collaudo-quarantena`, `collaudo-difese` | Self-tests of the quarantined mail reader and of the defenses against text written by others |

## Folders and settings

| Variable | Default | What it is |
|---|---|---|
| `JANICE_CASA` | `C:\Janice-casa` | The home folder: everything private |
| `JANICE_PROGRAMMI` | `C:\Janice-programmi` | Python environment, voice server, large models |
| `JANICE_ZONOS` | `%JANICE_PROGRAMMI%\zonos3` | The ZONOS3 server |
| `JANICE_MODELLI_ORECCHIO` | `%JANICE_PROGRAMMI%\modelli` | The transcription models |
| `JANICE_CUFFIE` | `0` | `1` with headphones: any voice interrupts Janice |

Other `JANICE_*` variables tune the voice and the services. They're described in the files that read them.

## Privacy

- **The code holds no real names.** Names in the examples and in the self-test are made up.
- **Audio is never written to disk.** A voice print is a vector, but it's still biometric data, and
  `python -m janice impronta cancella <person>` deletes it.
- **Everything that leaves the house goes through block 8**, and every exit, allowed or refused, is logged in that
  person's space.

## Built on

multilingual-e5-small (MIT), Smart Turn v3.2 by pipecat-ai (BSD-2), ERes2Net from 3D-Speaker in the sherpa-onnx ONNX
version (Apache-2.0), faster-whisper, PostgreSQL, pgvector, Ollama. The idea of GPU turns with priority to conversation comes from
GLaDOS (an idea only, no code).

Third-party code: `janice/interfacce/web/pagina/qrcode.js` is QR Code Generator for JavaScript 2.0.4 by Kazuhiko
Arase, MIT license (header in the file). The Android app uses the official WireGuard tunnel library.

## License

[Apache License 2.0](LICENSE).

---

Davide Simoncini, Italian-American developer based in Tuscany. [vcloudz.it](https://vcloudz.it)
