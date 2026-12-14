# Janice per Android

L'app di Janice sul telefono. È un guscio sottile: fa solo ciò che una pagina web non può fare da sola, e per
tutto il resto mostra la stessa interfaccia web del PC di casa.

- **VPN**: WireGuard è dentro l'app (libreria ufficiale `com.wireguard.android:tunnel`). Il telefono parla con Janice
  sempre dentro la VPN, anche sul Wi-Fi di casa. Nel tunnel passa solo il traffico verso Janice; il resto del telefono
  va su internet come sempre.
- **Identità**: all'abbinamento il telefono crea una chiave nel Keystore di Android, che non esce mai dal telefono e
  si usa solo dopo impronta, volto o PIN. Ogni accesso è una sfida di Janice firmata con quella chiave.
- **Voce**: si parla tenendo premuto il pulsante grande. Il telefono registra e basta: trascrizione, riconoscimento di
  chi parla e voce di Janice sono tutti sul PC di casa.
- **Notifiche**: una connessione propria dentro la VPN, senza Google né altri servizi push. Il telefono sa solo
  *quante* novità ci sono e mostra «Janice ha qualcosa per te»; il testo si legge aprendo l'app, dopo lo sblocco.

Niente account, niente cloud, niente dati fuori casa. Solo Android (11 o più recente).

## Cosa serve sul PC di casa

Janice installata e funzionante (vedi il README principale), più:

1. **WireGuard per Windows**, da <https://www.wireguard.com/install/>. Janice usa i suoi `wg.exe` e `wireguard.exe`
   come programmi separati.
2. **La VPN di Janice**, una volta sola:
   ```
   Janice.bat vpn prepara --casa <IP del PC in casa> --esterno <nome o IP pubblico>
   Janice.bat vpn installa
   ```
   `prepara` crea le chiavi e la configurazione in `credenziali\vpn` nella cartella di casa. `installa` chiede i
   permessi di amministratore e fa queste cose: installa il tunnel come servizio di Windows, apre nel firewall la
   porta UDP di WireGuard, lascia entrare l'interfaccia web solo dalla VPN e l'abbinamento solo dalla rete di casa.
   Mette anche un'attività di Windows («Janice VPN») che passa al tunnel acceso i telefoni abbinati o revocati.
   Lo script si può leggere prima di lanciarlo, e si può rilanciare.
3. **La porta sul router**: inoltra la porta UDP di WireGuard (51820 se non l'hai cambiata) verso il PC. È l'unica
   porta aperta verso internet, e non risponde a chi non ha una chiave.
4. **Un nome per casa**, se l'IP pubblico cambia (quasi sempre, sulle linee di casa). Janice aggiorna da sola un nome
   gratuito di [DuckDNS](https://www.duckdns.org):
   ```
   Janice.bat ddns configura <nome>
   ```
   Il token lo chiede in un campo nascosto: incollalo col tasto destro, perché lì Ctrl+V non funziona. In alternativa
   usa `--token`. Il token resta in `credenziali\ddns.json`.
   Se la linea è dietro CGNAT (l'IP che vede il router non è quello pubblico), una VPN in ingresso non può funzionare.
5. **L'interfaccia web accesa**: `Janice.bat web`. Serve finché vuoi usare il telefono: tiene la VPN in ascolto,
   la voce pronta, le notifiche e i promemoria.

## Compilare l'app

Serve l'Android SDK (con Android Studio, oppure anche solo gli strumenti a riga di comando) e un JDK 17 o più
recente.

```
cd app-android
gradlew.bat assembleDebug        (su Linux/macOS: ./gradlew assembleDebug)
```

Se Gradle non trova l'SDK, crea `app-android/local.properties` con la riga `sdk.dir=<percorso dell'SDK>`. Il file
resta fuori da git.

L'APK è in `app-android/app/build/outputs/apk/debug/app-debug.apk`.

## Installare l'app

L'app non è sul Play Store: si installa l'APK direttamente.

- Copia l'APK sul telefono (cavo, cartella condivisa, quello che preferisci) e aprilo. Android chiede di consentire
  l'installazione da quell'app: consentila solo per questa volta.
- Oppure, con il debug USB attivo: `adb install -r app-debug.apk`.

Da settembre 2026, in alcuni paesi, Google chiede che le app installate a mano vengano da sviluppatori registrati, e
la regola si estende nel 2027. Il debug USB (`adb install`) resta la strada per chi compila da sé.

## Abbinare il telefono

Si fa in casa, una volta per telefono.

1. Sul PC apri Janice (`Janice.bat web`), tocca «Telefoni» e poi «Abbina un telefono». Compare un codice QR, valido
   5 minuti e per una volta sola.
2. Sul telefono, collegato al Wi-Fi di casa, apri l'app e inquadra il codice.
3. Conferma con impronta, volto o PIN. Il telefono crea le sue chiavi e manda a Janice solo quelle pubbliche.
4. L'app chiede il permesso per la VPN e poi per le notifiche.

Da «Telefoni», sul PC, vedi i telefoni abbinati e puoi revocarli. Un telefono revocato non entra più, né in VPN né in
Janice. Un telefono perso si revoca da lì.

## Usare l'app

- **Parlare**: tieni premuto il pulsante grande, parla e lascia. Sotto il pulsante vedi cosa succede: ti ascolta, ci
  pensa, parla. Mentre Janice parla, premere il pulsante la interrompe.
- **Scrivere**: il pulsante della tastiera apre la chat; il microfono piccolo nella chat riporta alla voce. L'app si
  ricorda l'ultima scelta.
- **Chi sei**: per le cose delicate Janice vuole che tu sia riconosciuto con certezza. Dal telefono lo sei quando la
  tua voce è riconosciuta *e* il telefono è il tuo. Se la voce è incerta, la frase è segnata «voce da confermare» e
  Janice ti chiede di confermare.
- **Notifiche**: l'app resta collegata a casa anche chiusa, con una notifica fissa e discreta. Il pulsante «Scollega»
  la spegne. Per provarle: `Janice.bat avvisa <persona> "prova"` dal PC.
- **Fuori casa**: l'app prova da sola l'indirizzo di casa e quello esterno. Basta che il PC sia acceso con
  `Janice.bat web`.

## Se non si collega

L'app mostra il motivo per ogni indirizzo che prova.

- **«nessuna risposta da WireGuard»**: il telefono non arriva al PC.
  - In casa: controlla che il servizio del tunnel giri (`Get-Service WireGuardTunnel*`).
  - Fuori casa: controlla l'inoltro della porta sul router e il nome DuckDNS (`Janice.bat ddns stato`).
- **Il tunnel c'è, ma Janice non risponde**: controlla che `Janice.bat web` sia acceso. Da un PowerShell come
  amministratore, `& "C:\Program Files\WireGuard\wg.exe" show` deve elencare il telefono come `peer`, con un
  `latest handshake` recente. Se il peer non c'è, rilancia `Janice.bat vpn installa`.
- **«serve l'accesso»**: l'accesso dura 30 minuti senza uso, e finisce quando Janice si riavvia. L'app lo rifà da
  sola, chiedendo di nuovo lo sblocco.
- **La voce non risponde a voce**: la prima volta Janice prepara il trascrittore e la voce, e ci vuole un po'. Se la
  voce non parte, l'app lo scrive in una nota, e i dettagli sono nei registri della casa (`voce-errori.txt`).

## Licenza

Apache-2.0, come il resto di Janice. Librerie usate:
- WireGuard tunnel per Android (Apache-2.0);
- ZXing Android Embedded (Apache-2.0);
- AndroidX AppCompat e Biometric (Apache-2.0).
