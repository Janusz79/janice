// Copyright 2026 gli autori di Janice · SPDX-License-Identifier: Apache-2.0
// L'interfaccia web: solo ingresso e uscita, come il terminale. Tutto il resto lo fa il nucleo sul PC.
// Il testo di Janice si mostra sempre come testo (textContent), mai come HTML.
"use strict";

const $ = (id) => document.getElementById(id);
const conv = $("conversazione");
const campo = $("testo");
const manda = $("manda");
let stato = null;
let occupata = false;

const ETICHETTE = { nuova: "Nuova conversazione", spesa: "Spesa", promemoria: "Promemoria", eventi: "Eventi", aiuto: "Cosa sai fare" };

// ------------------------------------------------------------------ chiamate al PC

// Nell'app, un 401 vuol dire che l'accesso è scaduto (30 minuti fermi, o Janice riavviata): l'app lo rifà da sola,
// con impronta, volto o PIN, e ricarica la pagina.
function accessoScaduto(r) {
  if (r.status === 401 && window.JaniceApp?.riaccedi) {
    window.JaniceApp.riaccedi();
    return true;
  }
  return false;
}

async function chiama(percorso, dati) {
  const r = await fetch(percorso, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Janice": "1" },
    body: JSON.stringify(dati),
  });
  accessoScaduto(r);
  return r;
}

async function leggiStato() {
  try {
    const r = await fetch("/api/stato", { cache: "no-store" });
    if (accessoScaduto(r)) return;
    stato = await r.json();
    mostraChi(stato);
    mostraAvvisi(stato);
    mostraNotifiche(stato.notifiche || []);
    mostraProposte(stato.proposte || []);
    mostraComandi(stato.comandi || []);
    $("apri-telefoni").hidden = stato.dove !== "pc" || stato.certezza !== "certo";
  } catch {
    mostraChi(null);
  }
}

// ------------------------------------------------------------------ testata e avvisi

function mostraChi(s) {
  const punto = $("chi-punto");
  const testo = $("chi-testo");
  testo.replaceChildren();
  if (!s) {
    punto.className = "punto spento";
    testo.textContent = "Janice non risponde";
    return;
  }
  punto.className = "punto " + (s.certezza === "certo" ? "certo" : "incerto");
  const nome = document.createElement("strong");
  nome.textContent = s.nome;
  const spazio = document.createElement("span");
  spazio.className = "spazio";
  spazio.textContent = ` · spazio ${s.spazio}`;
  testo.append(nome, spazio);
  $("chi").title = s.certezza === "certo" ? "riconosciuto con certezza" : `identità: ${s.certezza}`;
}

function mostraAvvisi(s) {
  const box = $("avvisi");
  box.replaceChildren();
  const righe = [];
  if (s.avviso) righe.push(["info", "Nota", s.avviso, ""]);
  if (s.persona !== "ospite" && s.certezza !== "certo")
    righe.push(["info", "Identità", "non verificata: niente azioni nel tuo spazio personale", ""]);
  if (!s.memoria) righe.push(["info", "Memoria", "Janice lavora senza memoria in questa sessione", ""]);
  for (const p of s.promemoria || []) righe.push(["", "Promemoria", p.cosa, p.quando]);
  for (const [tipo, etichetta, cosa, quando] of righe) {
    const d = document.createElement("div");
    d.className = "avviso " + tipo;
    const e = document.createElement("span");
    e.className = "etichetta";
    e.textContent = etichetta;
    const c = document.createElement("span");
    c.textContent = cosa;
    d.append(e, c);
    if (quando) {
      const q = document.createElement("span");
      q.className = "quando";
      q.textContent = quando;
      d.append(q);
    }
    box.append(d);
  }
  box.hidden = righe.length === 0;
}

// Le notifiche (passo 5): ciò che Janice aveva per te mentre non c'eri. Sul telefono bloccato si vede solo
// «Janice ha qualcosa per te»; il contenuto arriva qui, dopo lo sblocco. Mostrate una volta, si segnano lette.
let notificheViste = 0;
function mostraNotifiche(voci) {
  const nuove = voci.filter((v) => v.n > notificheViste);
  if (!nuove.length) return;
  for (const v of nuove) {
    const corpo = messaggio("janice", "Janice");
    const m = corpo.closest(".messaggio");
    m.classList.add("notifica");
    m.querySelector("time").textContent = v.ora.slice(11, 16);
    const t = document.createElement("span");
    t.className = "da-confermare";
    t.textContent = "mentre non c'eri";
    m.querySelector("header").append(t);
    corpo.textContent = v.testo;
  }
  notificheViste = nuove[nuove.length - 1].n;
  inFondo();
  chiama("/api/notifiche/lette", { fino: notificheViste }).catch(() => {});
}

// Le proposte da approvare (blocco 7, «propone»): Janice le ha preparate, ma partono solo se le approvi da qui.
// A voce non si approvano. Il testo della proposta l'ha scritto il programma, ma può contenere parole di altri:
// si mostra sempre come testo.
function mostraProposte(voci) {
  const sezione = $("approvare");
  const ul = $("elenco-approvare");
  ul.replaceChildren();
  sezione.hidden = voci.length === 0;
  for (const v of voci) {
    const li = document.createElement("li");
    const testo = document.createElement("div");
    testo.className = "cosa";
    testo.textContent = v.descrizione;
    const det = document.createElement("div");
    det.className = "dettaglio";
    det.textContent = `${v.ora.slice(8, 10)}/${v.ora.slice(5, 7)} alle ${v.ora.slice(11, 16)}` +
      (v.spazio === "comune" ? " · spazio comune" : "") + (v.motivo ? ` · ${v.motivo}` : "");
    const tasti = document.createElement("div");
    tasti.className = "tasti";
    const si = document.createElement("button");
    si.type = "button";
    si.className = "tasto";
    si.textContent = "Approva";
    const no = document.createElement("button");
    no.type = "button";
    no.className = "tasto secondario";
    no.textContent = "Scarta";
    si.addEventListener("click", () => decidi(v, true, si, no));
    no.addEventListener("click", () => decidi(v, false, si, no));
    tasti.append(no, si);
    li.append(testo, det, tasti);
    ul.append(li);
  }
}

async function decidi(v, approva, si, no) {
  si.disabled = no.disabled = true;
  try {
    const r = await chiama("/api/proposte/decidi", { id: v.id, approva });
    const d = await r.json();
    const corpo = messaggio("janice", "Janice");
    if (d.errore) {
      corpo.textContent = `Non ho potuto: ${d.errore}.`;
    } else {
      corpo.textContent = approva ? `Approvata: ${v.descrizione}. ${d.esito}` : `Scartata: ${v.descrizione}.`;
    }
    inFondo();
    mostraProposte(d.proposte || (stato?.proposte || []).filter((x) => x.id !== v.id));
  } catch {
    errore("Janice non risponde: la proposta resta da approvare.");
    si.disabled = no.disabled = false;
  }
}

function mostraComandi(comandi) {
  const nav = $("comandi");
  nav.replaceChildren();
  for (const c of comandi) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = ETICHETTE[c.nome] || c.nome;
    b.title = c.cosa;
    b.addEventListener("click", () => comando(c.nome));
    nav.append(b);
  }
}

// ------------------------------------------------------------------ messaggi

function ora() {
  return new Date().toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
}

function messaggio(tipo, autore) {
  $("vuota")?.remove();
  const m = $("t-messaggio").content.firstElementChild.cloneNode(true);
  m.classList.add(tipo);
  m.querySelector(".autore").textContent = autore;
  m.querySelector("time").textContent = ora();
  conv.append(m);
  return m.querySelector(".corpo");
}

function inFondo() {
  conv.scrollTop = conv.scrollHeight;
}

function elenco(titolo, voci, vuoto, riga) {
  const corpo = messaggio("sistema", titolo);
  if (!voci || voci.length === 0) {
    corpo.textContent = vuoto;
  } else {
    const ul = document.createElement("ul");
    for (const v of voci) {
      const li = document.createElement("li");
      riga(li, v);
      ul.append(li);
    }
    corpo.append(ul);
  }
  inFondo();
}

function errore(testo) {
  const corpo = messaggio("sistema", "Errore");
  corpo.parentElement.classList.add("errore");
  corpo.textContent = testo;
  inFondo();
}

// ------------------------------------------------------------------ scrivere a Janice

// Le risposte arrivano una riga JSON alla volta (frasi, audio, avvisi): ogni riga va a chi la sa mostrare.
async function righe(r, ogni) {
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).errore || `errore ${r.status}`);
  const lettore = r.body.getReader();
  const dec = new TextDecoder();
  let resto = "";
  for (;;) {
    const { value, done } = await lettore.read();
    if (done) break;
    resto += dec.decode(value, { stream: true });
    let a;
    while ((a = resto.indexOf("\n")) >= 0) {
      const riga = resto.slice(0, a).trim();
      resto = resto.slice(a + 1);
      if (riga) ogni(JSON.parse(riga));
    }
  }
}

// La risposta di Janice dentro un messaggio: i puntini finché non arriva la prima frase.
function rispostaJanice() {
  const corpo = messaggio("janice", "Janice");
  const pensa = document.createElement("span");
  pensa.className = "pensa";
  pensa.innerHTML = "<i></i><i></i><i></i>";
  corpo.append(pensa);
  inFondo();
  let frasi = 0;
  return {
    corpo,
    frase(f) {
      pensa.remove();
      corpo.append((frasi++ ? " " : "") + f);
      inFondo();
    },
    fallita(testo) {
      pensa.remove();
      if (!frasi) corpo.closest(".messaggio").remove();
      errore(testo || "Janice non risponde");
    },
    chiudi() {
      pensa.remove();
    },
  };
}

function finito() {
  occupata = false;
  aggiornaTasto();
  if (!window.JaniceApp) campo.focus();       // sul telefono la tastiera non si apre da sola
  leggiStato();                               // chi parla, promemoria: possono essere cambiati
}

async function scrivi(testo) {
  occupata = true;
  aggiornaTasto();
  messaggio("persona", stato?.nome || "Tu").textContent = testo;
  const j = rispostaJanice();
  try {
    await righe(await chiama("/api/scrivi", { testo }), (d) => {
      if (d.frase) j.frase(d.frase);
      else if (d.errore) throw new Error(d.errore);
    });
  } catch (e) {
    j.fallita(e.message);
  } finally {
    j.chiudi();
    finito();
  }
}

// ------------------------------------------------------------------ voce (solo nell'app del telefono)
// Si parla tenendo premuto. L'app registra (JaniceApp, il ponte del guscio Android),
// la pagina manda l'audio a Janice e suona la voce di Ginevra che torna. Trascrizione e voce sono tutte in casa.

const microfono = $("microfono");
let ascolto = false;
let suono = null;                 // AudioContext, creato al primo tocco (i browser lo vogliono da un gesto)
let prossimo = 0;                 // quando può partire il prossimo pezzo d'audio, per suonarli uno dopo l'altro

function suona(b64, freq) {
  const byte = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  const n = byte.length >> 1;
  if (!n || !suono) return;
  const v = new DataView(byte.buffer);
  const buf = suono.createBuffer(1, n, freq);
  const ch = buf.getChannelData(0);
  for (let i = 0; i < n; i++) ch[i] = v.getInt16(i * 2, true) / 32768;
  const s = suono.createBufferSource();
  s.buffer = buf;
  s.connect(suono.destination);
  prossimo = Math.max(prossimo, suono.currentTime + 0.05);
  s.start(prossimo);
  prossimo += buf.duration;
}

function zitta() {
  if (suono) {
    suono.close();
    suono = null;
  }
}

function inizioAscolto(e) {
  e.preventDefault();
  if (occupata || ascolto) return;
  zitta();                                    // se Janice stava parlando, smette: ora parli tu
  suono = new AudioContext();
  prossimo = 0;
  const r = window.JaniceApp.inizia();
  if (r !== "ok") {
    if (r === "permesso") errore("Serve il permesso del microfono: concedilo e riprova.");
    else errore("Il microfono non parte.");
    return;
  }
  ascolto = true;
  microfono.classList.add("ascolta");
  navigator.vibrate?.(15);
  statoVoce();
  microfono.setPointerCapture?.(e.pointerId);
}

function fineAscolto(e) {
  e?.preventDefault();
  if (!ascolto) return;
  ascolto = false;
  microfono.classList.remove("ascolta");
  statoVoce();
  const b64 = window.JaniceApp.ferma();
  if (e?.type === "pointercancel" || !b64) return;
  parla(Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)));
}

async function parla(pcm) {
  occupata = true;
  aggiornaTasto();
  const mio = messaggio("persona", stato?.nome || "Tu");
  mio.classList.add("tenue");
  mio.textContent = "…";
  inFondo();
  let j = null;
  try {
    const r = await fetch("/api/voce", {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream", "X-Janice": "1" },
      body: pcm,
    });
    accessoScaduto(r);
    await righe(r, (d) => {
      if ("sentito" in d) {
        if (!d.sentito) {
          mio.closest(".messaggio").remove();
          if (d.avviso) errore(d.avviso[0].toUpperCase() + d.avviso.slice(1) + ".");
          return;
        }
        mio.classList.remove("tenue");
        mio.textContent = d.sentito;
        const m = mio.closest(".messaggio");
        m.querySelector(".autore").textContent = d.chi || "Tu";
        if (d.certezza === "non_verificata") {
          const t = document.createElement("span");
          t.className = "da-confermare";
          t.textContent = "voce da confermare";
          t.title = "La voce non è stata riconosciuta con certezza: per le azioni delicate Janice ti chiederà di confermare.";
          m.querySelector("header").append(t);
        }
        j = rispostaJanice();
      } else if (d.avviso && j) {
        const n = messaggio("sistema", "Nota");
        n.textContent = d.avviso[0].toUpperCase() + d.avviso.slice(1) + ".";
        inFondo();
      } else if (d.frase) {
        j?.frase(d.frase);
      } else if (d.audio) {
        suona(d.audio, d.freq);
      } else if (d.errore) {
        throw new Error(d.errore);
      }
    });
  } catch (e) {
    if (!j) mio.closest(".messaggio")?.remove();
    (j || rispostaJanice()).fallita(e.message);
  } finally {
    j?.chiudi();
    finito();
  }
}

// Cosa dice la scritta sotto il pulsante, e il suo aspetto: ascolta, pensa, parla, oppure pronta.
function statoVoce() {
  const s = $("parla-stato");
  const parlaJanice = !!suono && prossimo > suono.currentTime;
  microfono.classList.toggle("pensa", occupata && !ascolto);
  microfono.classList.toggle("parla-janice", parlaJanice && !ascolto && !occupata);
  s.classList.toggle("vivo", ascolto || parlaJanice);
  s.textContent = ascolto ? "Ti ascolto… lascia quando hai finito"
    : occupata ? "Janice ci pensa…"
    : parlaJanice ? "Janice parla · premi per interromperla"
    : "Tieni premuto e parla";
}

// Voce o chat: si ricorda la scelta. Nell'app si parte dalla voce.
function modo(m) {
  const voce = m !== "chat";
  $("parla").hidden = !voce;
  $("scrittura").hidden = voce;
  $("apri-voce").hidden = voce;
  try { localStorage.setItem("janice-modo", voce ? "voce" : "chat"); } catch {}
  if (!voce) campo.focus();
  inFondo();
}

if (window.JaniceApp) {
  const vuota = $("vuota");
  if (vuota) {
    vuota.querySelector("p").textContent = "Tieni premuto il pulsante e parla con Janice.";
    vuota.querySelector(".tenue").textContent = "Per scrivere, tocca la tastiera.";
  }
  $("apri-chat").addEventListener("click", () => modo("chat"));
  $("apri-voce").addEventListener("click", () => modo("voce"));
  let ricordato = "voce";
  try { ricordato = localStorage.getItem("janice-modo") || "voce"; } catch {}
  modo(ricordato);
  setInterval(statoVoce, 300);
  microfono.addEventListener("pointerdown", inizioAscolto);
  microfono.addEventListener("pointerup", fineAscolto);
  microfono.addEventListener("pointercancel", fineAscolto);
  microfono.addEventListener("contextmenu", (e) => e.preventDefault());
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      fineAscolto({ type: "pointercancel", preventDefault() {} });
      zitta();
    }
  });
}

async function comando(nome) {
  if (occupata) return;
  try {
    const d = await (await chiama("/api/comando", { nome })).json();
    if (d.errore) return errore(d.errore);
    if (nome === "nuova") {
      const s = document.createElement("div");
      s.className = "separatore";
      s.textContent = "nuova conversazione";
      $("vuota")?.remove();
      conv.append(s);
      inFondo();
    } else if (nome === "spesa") {
      elenco("Lista della spesa", d.voci, "Vuota.", (li, v) => (li.textContent = v));
    } else if (nome === "promemoria") {
      elenco("Promemoria", d.voci, "Nessuno.", (li, v) => {
        li.textContent = v.cosa + (v.quando ? ` · ${v.quando}` : "");
      });
    } else if (nome === "eventi") {
      elenco("Eventi di questa sessione", d.voci, "Nessuno.", (li, v) => {
        const o = document.createElement("span");
        o.className = "ora";
        o.textContent = v.ora;
        li.append(o, `${v.tipo} · ${v.fatto}`);
      });
    } else if (nome === "aiuto") {
      messaggio("sistema", "Cosa sa fare Janice").textContent = d.testo;
      inFondo();
    }
  } catch {
    errore("Janice non risponde");
  }
}

// ------------------------------------------------------------------ casella di testo

function aggiornaTasto() {
  manda.disabled = occupata || campo.value.trim() === "";
}

function adatta() {
  campo.style.height = "auto";
  campo.style.height = Math.min(campo.scrollHeight, 180) + "px";
}

campo.addEventListener("input", () => {
  adatta();
  aggiornaTasto();
});

campo.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("scrittura").requestSubmit();
  }
});

$("scrittura").addEventListener("submit", (e) => {
  e.preventDefault();
  const testo = campo.value.trim();
  if (!testo || occupata) return;
  campo.value = "";
  adatta();
  scrivi(testo);
});

// ------------------------------------------------------------------ telefoni (solo dal PC)

const pannello = $("telefoni");
let attesaAbbina = null;

function erroreTelefoni(testo) {
  const p = $("telefoni-errore");
  p.textContent = testo || "";
  p.hidden = !testo;
}

async function leggiTelefoni() {
  const d = await (await fetch("/api/telefoni", { cache: "no-store" })).json();
  const ul = $("elenco-telefoni");
  ul.replaceChildren();
  for (const t of d.telefoni || []) {
    const li = document.createElement("li");
    const info = document.createElement("div");
    const nome = document.createElement("div");
    nome.className = "nome";
    nome.textContent = t.nome;
    const det = document.createElement("div");
    det.className = "dettaglio";
    det.textContent = `${t.ip} · abbinato il ${new Date(t.creato).toLocaleDateString("it-IT")}`;
    info.append(nome, det);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "tasto pericolo";
    b.textContent = "Revoca";
    b.addEventListener("click", () => revoca(t, b));
    li.append(info, b);
    ul.append(li);
  }
  if (!d.telefoni || d.telefoni.length === 0) {
    const li = document.createElement("li");
    li.className = "vuoto";
    li.textContent = "Nessun telefono abbinato.";
    ul.append(li);
  }
  $("nuovo-telefono").disabled = !d.vpn;
  if (!d.vpn) erroreTelefoni("Prima va configurata la VPN di Janice: poi qui si potranno abbinare i telefoni.");
  return d.telefoni || [];
}

async function revoca(t, b) {
  // niente confirm() del browser: il tasto chiede conferma cambiando scritta
  if (b.dataset.sicuro !== "1") {
    b.dataset.sicuro = "1";
    b.textContent = "Sicuro? Revoca";
    setTimeout(() => { b.dataset.sicuro = ""; b.textContent = "Revoca"; }, 4000);
    return;
  }
  const d = await (await chiama("/api/telefoni/revoca", { id: t.id })).json();
  if (d.errore) erroreTelefoni(d.errore);
  leggiTelefoni();
}

function fermaAbbina() {
  clearInterval(attesaAbbina);
  attesaAbbina = null;
  $("abbina").hidden = true;
  $("qr").replaceChildren();
  $("nuovo-telefono").hidden = false;
}

async function nuovoTelefono() {
  erroreTelefoni("");
  const prima = (await leggiTelefoni()).length;
  const d = await (await chiama("/api/telefoni/nuovo", {})).json();
  if (d.errore) return erroreTelefoni(d.errore);
  const q = qrcode(0, "M");
  q.addData(JSON.stringify(d.qr), "Byte");
  q.make();
  $("qr").innerHTML = q.createSvgTag({ cellSize: 4, margin: 0, scalable: true });
  $("abbina").hidden = false;
  $("nuovo-telefono").hidden = true;
  const fine = Date.now() + d.qr.scade_tra * 1000;
  attesaAbbina = setInterval(async () => {
    const resta = Math.max(0, Math.round((fine - Date.now()) / 1000));
    $("qr-tempo").textContent = `${Math.floor(resta / 60)}:${String(resta % 60).padStart(2, "0")}`;
    if (resta === 0) {
      fermaAbbina();
      return erroreTelefoni("Il codice è scaduto. Puoi farne uno nuovo.");
    }
    if (resta % 2 === 0 && (await leggiTelefoni()).length > prima) {
      fermaAbbina();
      const p = $("telefoni-errore");
      p.hidden = false;
      p.className = "nota-errore fatto";
      p.textContent = "Telefono abbinato.";
      setTimeout(() => (p.className = "nota-errore"), 5000);
    }
  }, 1000);
}

$("apri-telefoni").addEventListener("click", () => {
  erroreTelefoni("");
  leggiTelefoni();
  pannello.showModal();
});
$("chiudi-telefoni").addEventListener("click", () => pannello.close());
pannello.addEventListener("close", async () => {
  if (attesaAbbina) {
    fermaAbbina();
    await chiama("/api/telefoni/annulla", {});
  }
});
$("nuovo-telefono").addEventListener("click", nuovoTelefono);
$("annulla-abbina").addEventListener("click", async () => {
  fermaAbbina();
  await chiama("/api/telefoni/annulla", {});
});

leggiStato();
campo.focus();
setInterval(() => { if (!occupata) leggiStato(); }, 30000);   // le proposte nuove compaiono da sole
