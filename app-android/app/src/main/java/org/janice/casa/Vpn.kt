// Copyright 2026 gli autori di Janice
// SPDX-License-Identifier: Apache-2.0
package org.janice.casa

import android.content.Context
import com.wireguard.android.backend.GoBackend
import com.wireguard.android.backend.Tunnel
import com.wireguard.config.Config
import com.wireguard.config.Interface
import com.wireguard.config.Peer

/**
 * WireGuard dentro l'app (libreria ufficiale com.wireguard.android:tunnel). Il telefono parla a Janice sempre dentro
 * la VPN, anche sul Wi-Fi di casa. Nel tunnel passa solo il traffico verso Janice
 * (AllowedIPs = l'indirizzo di Janice): il resto del telefono va su internet come sempre.
 */
object Vpn {
    private class TunnelJanice : Tunnel {
        override fun getName() = "janice"
        override fun onStateChange(newState: Tunnel.State) {}
    }

    private val tunnel = TunnelJanice()
    @Volatile private var backend: GoBackend? = null

    private fun backend(ctx: Context): GoBackend =
        backend ?: synchronized(this) { backend ?: GoBackend(ctx.applicationContext).also { backend = it } }

    private fun config(c: Configurazione, dove: String): Config {
        val interfaccia = Interface.Builder()
            .parsePrivateKey(Chiavi.decifra(c.privataCifrata))
            .parseAddresses("${c.ip}/32")
            .build()
        val janice = Peer.Builder()
            .parsePublicKey(c.chiaveJanice)
            .parseEndpoint("$dove:${c.porta}")
            .parseAllowedIPs("${c.janice}/32")
            .setPersistentKeepalive(25)
            .build()
        return Config.Builder().setInterface(interfaccia).addPeer(janice).build()
    }

    @Volatile private var doveAcceso: String? = null

    /** Accende il tunnel verso Janice, bussando a «dove» (l'indirizzo di casa o quello esterno). Se era acceso verso
     *  un altro indirizzo, prima lo spegne: così il tunnel riparte da capo con la configurazione nuova. */
    fun accendi(ctx: Context, c: Configurazione, dove: String) {
        val b = backend(ctx)
        if (doveAcceso != null && doveAcceso != dove) runCatching { b.setState(tunnel, Tunnel.State.DOWN, null) }
        b.setState(tunnel, Tunnel.State.UP, config(c, dove))
        doveAcceso = dove
    }

    /** Aspetta la stretta di mano con Janice (fino a «ms»): vero se c'è stata. Senza, nessuna richiesta può passare. */
    fun aspettaStretta(ctx: Context, c: Configurazione, ms: Long): Boolean {
        val chiave = com.wireguard.crypto.Key.fromBase64(c.chiaveJanice)
        val fine = System.currentTimeMillis() + ms
        while (System.currentTimeMillis() < fine) {
            val s = runCatching { backend(ctx).getStatistics(tunnel).peer(chiave) }.getOrNull()
            if (s != null && s.latestHandshakeEpochMillis > 0) return true
            Thread.sleep(250)
        }
        return false
    }

    fun spegni(ctx: Context) {
        runCatching { backend(ctx).setState(tunnel, Tunnel.State.DOWN, null) }
        doveAcceso = null
    }
}
