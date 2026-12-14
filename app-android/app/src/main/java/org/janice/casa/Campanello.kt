// Copyright 2026 gli autori di Janice
// SPDX-License-Identifier: Apache-2.0
package org.janice.casa

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.IBinder
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/**
 * Le notifiche di Janice (passo 5): una connessione propria dell'app,
 * dentro la VPN, senza Google; a schermo bloccato solo «Janice ha qualcosa per te».
 *
 * Un servizio in primo piano tiene acceso il tunnel e chiede a Janice, una volta dopo l'altra, /api/campanello:
 * la risposta arriva appena c'è una novità (o dopo 50 secondi, e si richiede). Il campanello dice solo QUANTE novità
 * ci sono, mai cosa: il contenuto si legge aprendo l'app, dopo impronta, volto o PIN. Per questo la notifica dice
 * sempre e solo «Janice ha qualcosa per te», anche a telefono sbloccato.
 */
class Campanello : Service() {

    companion object {
        private const val CANALE_SERVIZIO = "servizio"
        private const val CANALE_NOVITA = "novita"
        private const val ID_SERVIZIO = 1
        private const val ID_NOVITA = 2
        private const val SMETTI = "org.janice.casa.SMETTI"

        fun accendi(ctx: Context) {
            ctx.startForegroundService(Intent(ctx, Campanello::class.java))
        }

        /** Spegne il campanello e dimentica l'ultima novità vista (per «Dimentica questo telefono»). */
        fun spegni(ctx: Context) {
            ctx.stopService(Intent(ctx, Campanello::class.java))
            prefs(ctx).edit().clear().apply()
        }

        private fun prefs(ctx: Context) = ctx.getSharedPreferences("campanello", Context.MODE_PRIVATE)
    }

    @Volatile private var acceso = false
    private var filo: Thread? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CANALE_SERVIZIO, "Collegamento con casa",
            NotificationManager.IMPORTANCE_MIN).apply { setShowBadge(false) })
        nm.createNotificationChannel(NotificationChannel(CANALE_NOVITA, "Novità da Janice",
            NotificationManager.IMPORTANCE_HIGH).apply { lockscreenVisibility = Notification.VISIBILITY_PUBLIC })
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == SMETTI) {
            Vpn.spegni(this)
            stopSelf()
            return START_NOT_STICKY
        }
        startForeground(ID_SERVIZIO, notificaServizio(), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        if (!acceso) {
            acceso = true
            filo = thread(name = "campanello") { giro() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        acceso = false
        filo?.interrupt()
        super.onDestroy()
    }

    // ------------------------------------------------------------ il giro

    private fun giro() {
        var errori = 0
        var dove: String? = null
        while (acceso) {
            val c = Configurazione.leggi(this) ?: return stopSelf()
            if (dove == null || errori >= 3) {
                // in casa si bussa al PC, fuori all'indirizzo esterno; dopo tre giri a vuoto si prova l'altro
                val ordine = (if (suWifi()) listOf(c.casa, c.esterno) else listOf(c.esterno, c.casa)).filterNotNull()
                if (ordine.isEmpty()) return stopSelf()
                dove = if (dove == null || ordine.size == 1) ordine[0] else ordine.first { it != dove }
                runCatching { Vpn.accendi(this, c, dove) }
                errori = 0
            }
            val visto = prefs(this).getInt("visto", -1)
            val r = runCatching { chiedi(c, maxOf(visto, 0)) }.getOrNull()
            when {
                r == null -> {
                    errori++
                    pausa(minOf(60_000L, 5_000L * errori))
                }
                r.first == 403 -> {                     // revocato dal PC: niente più tunnel né campanello
                    Vpn.spegni(this)
                    stopSelf()
                    return
                }
                r.first == 200 -> {
                    errori = 0
                    val ultimo = r.second.optInt("ultimo", 0)
                    // la prima volta ci si allinea senza suonare: le novità vecchie le mostra la pagina
                    if (visto >= 0 && ultimo > visto) suona()
                    prefs(this).edit().putInt("visto", ultimo).apply()
                }
                else -> {
                    errori++
                    pausa(10_000L)
                }
            }
        }
    }

    private fun chiedi(c: Configurazione, visto: Int): Pair<Int, JSONObject> {
        val h = URL("${c.indirizzoWeb}/api/campanello?visto=$visto").openConnection() as HttpURLConnection
        try {
            h.connectTimeout = 8_000
            h.readTimeout = 70_000                       // il server aspetta fino a 50 s prima di rispondere
            h.useCaches = false
            val codice = h.responseCode
            val testo = (if (codice in 200..299) h.inputStream else h.errorStream)
                ?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: "{}"
            return codice to runCatching { JSONObject(testo) }.getOrElse { JSONObject() }
        } finally {
            h.disconnect()
        }
    }

    private fun pausa(ms: Long) {
        try {
            Thread.sleep(ms)
        } catch (_: InterruptedException) {
        }
    }

    @Suppress("DEPRECATION")
    private fun suWifi(): Boolean {
        val cm = getSystemService(ConnectivityManager::class.java)
        // la rete «vera», non la VPN di Janice (come in Principale)
        return cm.allNetworks.any {
            val n = cm.getNetworkCapabilities(it)
            n != null && n.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) && !n.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
        }
    }

    // ------------------------------------------------------------ notifiche

    private fun apri(): PendingIntent = PendingIntent.getActivity(this, 0,
        Intent(this, Principale::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE)

    private fun notificaServizio(): Notification {
        val smetti = PendingIntent.getService(this, 1, Intent(this, Campanello::class.java).setAction(SMETTI),
            PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CANALE_SERVIZIO)
            .setSmallIcon(R.drawable.icona)
            .setContentTitle("Janice")
            .setContentText("Collegata a casa, per le novità")
            .setContentIntent(apri())
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null, "Scollega", smetti).build())
            .build()
    }

    private fun suona() {
        val n = Notification.Builder(this, CANALE_NOVITA)
            .setSmallIcon(R.drawable.icona)
            .setContentTitle("Janice")
            .setContentText("Janice ha qualcosa per te")
            .setContentIntent(apri())
            .setAutoCancel(true)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .build()
        getSystemService(NotificationManager::class.java).notify(ID_NOVITA, n)
    }
}
