// Copyright 2026 gli autori di Janice
// SPDX-License-Identifier: Apache-2.0
package org.janice.casa

import android.content.Context
import org.json.JSONObject

/**
 * Ciò che il telefono sa di Janice dopo l'abbinamento. Tutto pubblico, tranne la chiave privata WireGuard, che sta
 * cifrata con la cassaforte del Keystore (Chiavi.cifra). Niente backup su Google (manifest, niente_backup.xml).
 */
data class Configurazione(
    val telefono: String,        // l'identificativo che Janice ha dato a questo telefono
    val ip: String,              // l'indirizzo del telefono nella VPN
    val janice: String,          // l'indirizzo di Janice nella VPN (10.99.0.1)
    val porta: Int,              // la porta UDP di WireGuard
    val chiaveJanice: String,    // la chiave pubblica WireGuard di Janice
    val casa: String?,           // l'indirizzo del PC nella rete di casa
    val esterno: String?,        // l'indirizzo per quando si è fuori casa
    val privataCifrata: String,  // la chiave privata WireGuard del telefono, cifrata
) {
    val indirizzoWeb get() = "http://$janice:8765"

    fun salva(ctx: Context) {
        val j = JSONObject()
            .put("telefono", telefono).put("ip", ip).put("janice", janice).put("porta", porta)
            .put("chiaveJanice", chiaveJanice).put("casa", casa).put("esterno", esterno)
            .put("privataCifrata", privataCifrata)
        preferenze(ctx).edit().putString(CHIAVE, j.toString()).apply()
    }

    companion object {
        private const val CHIAVE = "configurazione"
        private fun preferenze(ctx: Context) = ctx.getSharedPreferences("janice", Context.MODE_PRIVATE)

        fun leggi(ctx: Context): Configurazione? {
            val s = preferenze(ctx).getString(CHIAVE, null) ?: return null
            val j = JSONObject(s)
            return Configurazione(
                j.getString("telefono"), j.getString("ip"), j.getString("janice"), j.getInt("porta"),
                j.getString("chiaveJanice"), j.optString("casa").ifBlank { null },
                j.optString("esterno").ifBlank { null }, j.getString("privataCifrata"),
            )
        }

        fun dimentica(ctx: Context) = preferenze(ctx).edit().clear().apply()
    }
}
