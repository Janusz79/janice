// Copyright 2026 gli autori di Janice
// SPDX-License-Identifier: Apache-2.0
package org.janice.casa

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.util.Base64
import android.webkit.JavascriptInterface
import androidx.core.content.ContextCompat
import java.io.ByteArrayOutputStream
import kotlin.concurrent.thread

/**
 * Il ponte tra la pagina di Janice e il microfono del telefono (passo 4, voce dal telefono).
 * Si parla solo tenendo premuto il pulsante; il telefono registra e basta.
 * Trascrizione, riconoscimento di chi parla e voce di Ginevra sono tutti in casa: la pagina manda l'audio a
 * /api/voce e suona ciò che torna.
 *
 * Nella pagina è window.JaniceApp: inizia() → "ok" | "permesso" | "errore"; ferma() → l'audio in base64
 * (PCM a 16 bit, 16 kHz, mono), "" se non c'è niente. Si registra al massimo per MAX_SECONDI, come vuole il server.
 */
class Microfono(private val attivita: Activity) {

    companion object {
        const val FREQ = 16000
        const val MAX_SECONDI = 60
        const val PERMESSO = 41
    }

    private var registratore: AudioRecord? = null
    private var lettore: Thread? = null
    private var audio = ByteArrayOutputStream()
    @Volatile private var acceso = false

    @SuppressLint("MissingPermission")          // controllato qui sotto
    @JavascriptInterface
    fun inizia(): String {
        if (ContextCompat.checkSelfPermission(attivita, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            attivita.runOnUiThread { attivita.requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), PERMESSO) }
            return "permesso"
        }
        synchronized(this) {
            if (acceso) return "ok"
            val minimo = AudioRecord.getMinBufferSize(FREQ, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            val r = runCatching {
                AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, FREQ, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, maxOf(minimo, FREQ))       // almeno mezzo secondo di riserva
            }.getOrNull()
            if (r == null || r.state != AudioRecord.STATE_INITIALIZED) {
                r?.release()
                return "errore"
            }
            audio = ByteArrayOutputStream()
            registratore = r
            acceso = true
            r.startRecording()
            lettore = thread(name = "microfono") {
                val pezzo = ByteArray(3200)                                   // 100 ms
                val massimo = MAX_SECONDI * FREQ * 2
                while (acceso) {
                    val n = r.read(pezzo, 0, pezzo.size)
                    if (n <= 0) continue
                    if (audio.size() + n > massimo) break                    // oltre il minuto si smette di ascoltare
                    audio.write(pezzo, 0, n)
                }
            }
            return "ok"
        }
    }

    @JavascriptInterface
    fun ferma(): String {
        synchronized(this) {
            if (!acceso && registratore == null) return ""
            acceso = false
            lettore?.join(500)
            registratore?.run { runCatching { stop() }; release() }
            registratore = null
            lettore = null
            val b = audio.toByteArray()
            audio = ByteArrayOutputStream()
            return if (b.isEmpty()) "" else Base64.encodeToString(b, Base64.NO_WRAP)
        }
    }

    /** La pagina ha ricevuto 401: l'accesso è scaduto (o Janice è stata riavviata). L'app lo rifà con lo sblocco. */
    @JavascriptInterface
    fun riaccedi() {
        attivita.runOnUiThread { (attivita as? Principale)?.ricollega() }
    }

    /** Quando l'app va in secondo piano: niente microfono acceso di nascosto. */
    fun spegni() {
        ferma()
    }
}
