// Copyright 2026 gli autori di Janice
// SPDX-License-Identifier: Apache-2.0
package org.janice.casa

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** Le poche chiamate che il guscio fa da sé, fuori dalla pagina web: abbinamento e accesso. Solo la libreria
 *  standard di Android. Le stesse intestazioni che il server chiede alla pagina (X-Janice, JSON). */
object Rete {
    class Risposta(val codice: Int, val corpo: JSONObject, val biscotto: String?)

    @Throws(IOException::class)
    fun post(indirizzo: String, dati: JSONObject, attesaMs: Int = 8000): Risposta {
        val c = URL(indirizzo).openConnection() as HttpURLConnection
        try {
            c.requestMethod = "POST"
            c.connectTimeout = attesaMs
            c.readTimeout = attesaMs
            c.doOutput = true
            c.setRequestProperty("Content-Type", "application/json")
            c.setRequestProperty("X-Janice", "1")
            c.outputStream.use { it.write(dati.toString().toByteArray(Charsets.UTF_8)) }
            val codice = c.responseCode
            val flusso = if (codice in 200..299) c.inputStream else c.errorStream
            val testo = flusso?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: "{}"
            val corpo = runCatching { JSONObject(testo) }.getOrElse { JSONObject().put("errore", testo) }
            return Risposta(codice, corpo, c.getHeaderField("Set-Cookie"))
        } finally {
            c.disconnect()
        }
    }
}
