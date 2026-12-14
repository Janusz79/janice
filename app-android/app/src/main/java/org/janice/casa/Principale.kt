// Copyright 2026 gli autori di Janice
// SPDX-License-Identifier: Apache-2.0
package org.janice.casa

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.net.VpnService
import android.os.Build
import android.os.Bundle
import android.util.Base64
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import com.wireguard.crypto.KeyPair
import org.json.JSONObject
import java.security.Signature
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.concurrent.thread

/**
 * Il guscio di Janice: fa solo ciò che la pagina web non può fare da sé.
 *  1. Abbinamento: legge il QR mostrato dal PC, crea le chiavi del telefono e manda a Janice solo quelle pubbliche.
 *  2. Collegamento: accende WireGuard verso casa e firma la sfida di Janice con impronta, volto o PIN.
 *  3. Poi mostra l'interfaccia web di Janice, la stessa del PC, dentro la VPN.
 * Voce (passo 4): il microfono si presta alla pagina (Microfono.kt, window.JaniceApp), solo mentre si tiene premuto.
 * Notifiche (passo 5): dopo il primo accesso parte il Campanello (Campanello.kt), che tiene il tunnel acceso.
 */
class Principale : AppCompatActivity() {

    private lateinit var radice: FrameLayout
    private lateinit var web: WebView
    private lateinit var schermo: LinearLayout
    private lateinit var titolo: TextView
    private lateinit var stato: TextView
    private lateinit var tasto: Button
    private lateinit var secondario: Button
    private val microfono by lazy { Microfono(this) }

    // ------------------------------------------------------------ ciclo di vita

    override fun onCreate(salvato: Bundle?) {
        super.onCreate(salvato)
        costruisci()
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.visibility == View.VISIBLE && web.canGoBack()) web.goBack() else finish()
            }
        })
        avvia()
    }

    override fun onPause() {
        super.onPause()
        microfono.spegni()                       // il microfono non resta mai acceso fuori dalla vista
    }

    // Il tunnel resta acceso anche ad app chiusa: lo tiene il Campanello, per le notifiche. Lo spegne «Scollega»
    // nella sua notifica, o «Dimentica questo telefono».

    private fun avvia() {
        if (Configurazione.leggi(this) == null || !Chiavi.esiste()) mostraAbbina() else collega()
    }

    // ------------------------------------------------------------ 1. abbinamento

    private val lettoreQr = registerForActivityResult(ScanContract()) { r ->
        val testo = r.contents ?: return@registerForActivityResult mostraAbbina()
        val qr = runCatching { JSONObject(testo) }.getOrNull()
        if (qr == null || qr.optInt("janice") != 1) {
            return@registerForActivityResult mostraErrore("Questo non è un codice di Janice.", "Riprova") { mostraAbbina() }
        }
        abbina(qr)
    }

    private fun mostraAbbina() {
        mostraSchermo(
            "Abbina questo telefono",
            "Sul PC di casa apri Janice, tocca «Telefoni» e poi «Abbina un telefono». " +
                "Tieni il telefono sul Wi-Fi di casa e inquadra il codice.",
            "Inquadra il codice",
        ) {
            lettoreQr.launch(
                ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setPrompt("Inquadra il codice di Janice")
                    .setBeepEnabled(false).setOrientationLocked(false)
            )
        }
    }

    private fun abbina(qr: JSONObject) {
        mostraAttesa("Creo le chiavi di questo telefono…")
        val id = qr.getString("id")
        val nome = "${Build.MANUFACTURER.replaceFirstChar { it.uppercase() }} ${Build.MODEL}".take(40)
        val chiave = Chiavi.crea()
        val wg = KeyPair()
        val wgPubblica = wg.publicKey.toBase64()
        // lo stesso messaggio, byte per byte, di janice/identita/telefoni.py (messaggio_abbinamento)
        val messaggio = listOf("janice-abbina-v1", id, nome, wgPubblica, chiave).joinToString("\n").toByteArray()
        val hmac = Mac.getInstance("HmacSHA256").apply {
            init(SecretKeySpec(qr.getString("segreto").toByteArray(), "HmacSHA256"))
        }.doFinal(messaggio)

        firma("Abbina a Janice", "Conferma che sei tu per creare la chiave di questo telefono", messaggio) { firmata ->
            mostraAttesa("Mi presento a Janice…")
            thread {
                val esito = runCatching {
                    Rete.post(qr.getString("abbina"), JSONObject()
                        .put("id", id).put("nome", nome).put("wg", wgPubblica).put("chiave", chiave)
                        .put("mac", b64(hmac)).put("firma", b64(firmata)))
                }
                runOnUiThread {
                    val r = esito.getOrNull()
                    if (r == null || r.codice != 200) {
                        val perche = r?.corpo?.optString("errore")?.ifBlank { null }
                            ?: "Non raggiungo il PC: sei sul Wi-Fi di casa?"
                        return@runOnUiThread mostraErrore(perche, "Riprova") { mostraAbbina() }
                    }
                    val j = r.corpo
                    Configurazione(
                        telefono = j.getString("telefono"), ip = j.getString("ip"), janice = j.getString("janice"),
                        porta = j.getInt("porta"), chiaveJanice = j.getString("chiave"),
                        casa = j.optString("casa").ifBlank { null }.takeUnless { it == "null" },
                        esterno = j.optString("esterno").ifBlank { null }.takeUnless { it == "null" },
                        privataCifrata = Chiavi.cifra(wg.privateKey.toBase64()),
                    ).salva(this)
                    collega()
                }
            }
        }
    }

    // ------------------------------------------------------------ 2. collegamento

    private val permessoVpn = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        if (r.resultCode == RESULT_OK) collega()
        else mostraErrore("Senza il permesso per la VPN, Janice non è raggiungibile.", "Riprova") { collega() }
    }

    private var ricollegando = 0L

    /** Dalla pagina (Microfono.riaccedi): accesso scaduto. Una volta sola anche se arrivano più 401 insieme. */
    fun ricollega() {
        val ora = System.currentTimeMillis()
        if (ora - ricollegando < 15_000) return
        ricollegando = ora
        collega()
    }

    private fun collega() {
        val c = Configurazione.leggi(this) ?: return mostraAbbina()
        VpnService.prepare(this)?.let { return permessoVpn.launch(it) }
        mostraAttesa("Mi collego a casa…")
        thread {
            // in casa si bussa prima al PC, fuori prima all'indirizzo esterno; se non risponde, si prova l'altro
            val ordine = (if (suWifi()) listOf(c.casa, c.esterno) else listOf(c.esterno, c.casa)).filterNotNull()
            var sfida: JSONObject? = null
            var ultimo: String? = null
            val diario = mutableListOf<String>()        // cosa è successo a ogni tentativo, da mostrare se va male
            for (dove in ordine) {
                val esito = runCatching {
                    Vpn.accendi(this, c, dove)
                    if (!Vpn.aspettaStretta(this, c, 6000)) {
                        diario += "$dove: nessuna risposta da WireGuard"
                        null
                    } else {
                        Rete.post("${c.indirizzoWeb}/api/accesso/sfida", JSONObject().put("telefono", c.telefono), 8000)
                    }
                }
                val r = esito.getOrNull()
                esito.exceptionOrNull()?.let { diario += "$dove: ${it.javaClass.simpleName} ${it.message ?: ""}".trim() }
                if (r != null && r.codice != 200) diario += "$dove: Janice risponde ${r.codice} ${r.corpo.optString("errore")}"
                if (r?.codice == 200) { sfida = r.corpo; break }
                if (r?.codice == 403) { ultimo = "revocato"; break }
            }
            val dettagli = diario.joinToString("\n")
            runOnUiThread {
                when {
                    sfida != null -> accedi(c, sfida)
                    ultimo == "revocato" -> mostraErrore(
                        "Janice non riconosce più questo telefono: forse è stato revocato dal PC.",
                        "Abbina di nuovo") { dimentica() }
                    ordine.isEmpty() -> mostraErrore("Manca l'indirizzo per raggiungere casa.", "Abbina di nuovo") { dimentica() }
                    else -> mostraErrore(
                        (if (suWifi()) "Janice non risponde. Il PC è acceso, con Janice e la VPN?"
                        else "Janice non risponde da fuori casa. Il PC è acceso? La porta del modem è aperta?") +
                            "\n\n" + dettagli,
                        "Riprova") { collega() }
                }
            }
        }
    }

    private fun accedi(c: Configurazione, sfida: JSONObject) {
        // lo stesso messaggio di janice/identita/telefoni.py (messaggio_accesso)
        val messaggio = listOf("janice-accesso-v1", sfida.getString("sfida"), sfida.getString("ip"))
            .joinToString("\n").toByteArray()
        firma("Janice", "Sblocca per parlare con Janice", messaggio) { firmata ->
            thread {
                val r = runCatching {
                    Rete.post("${c.indirizzoWeb}/api/accesso", JSONObject()
                        .put("sfida", sfida.getString("sfida")).put("firma", b64(firmata)))
                }.getOrNull()
                runOnUiThread {
                    val biscotto = r?.biscotto?.substringBefore(";")
                    if (r?.codice != 200 || biscotto == null) {
                        return@runOnUiThread mostraErrore("Janice non mi ha fatto entrare.", "Riprova") { collega() }
                    }
                    val cm = CookieManager.getInstance()
                    cm.setCookie(c.indirizzoWeb, "$biscotto; Path=/; HttpOnly")
                    cm.flush()
                    mostraWeb(c)
                    accendiCampanello()
                }
            }
        }
    }

    // ------------------------------------------------------------ 3. la pagina di Janice

    @SuppressLint("SetJavaScriptEnabled")
    private fun mostraWeb(c: Configurazione) {
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            setSupportMultipleWindows(false)
            mediaPlaybackRequiresUserGesture = false   // la voce di Ginevra arriva dopo il tocco, non durante
        }
        // il microfono solo alla pagina di Janice: la navigazione verso altri indirizzi è bloccata qui sotto
        web.removeJavascriptInterface("JaniceApp")
        web.addJavascriptInterface(microfono, "JaniceApp")
        val casa = Uri.parse(c.indirizzoWeb)
        web.webViewClient = object : WebViewClient() {
            // la pagina resta su Janice: nessun altro indirizzo si apre dentro l'app
            override fun shouldOverrideUrlLoading(view: WebView, req: WebResourceRequest): Boolean =
                req.url.host != casa.host || req.url.port != casa.port

            // la pagina non si carica (tunnel che riparte, Janice riavviata): niente pagina d'errore di Android,
            // l'app mostra «Mi collego a casa…» e rifà il collegamento da sola
            override fun onReceivedError(view: WebView, req: WebResourceRequest, err: android.webkit.WebResourceError) {
                if (req.isForMainFrame) {
                    view.loadUrl("about:blank")
                    ricollega()
                }
            }
        }
        web.loadUrl("${c.indirizzoWeb}/")
        schermo.visibility = View.GONE
        web.visibility = View.VISIBLE
    }

    // ------------------------------------------------------------ firme con impronta, volto o PIN

    private fun firma(titolo: String, sottotitolo: String, messaggio: ByteArray, fatto: (ByteArray) -> Unit) {
        val s: Signature = runCatching { Chiavi.firma() }.getOrElse {
            return mostraErrore("La chiave di questo telefono non c'è più.", "Abbina di nuovo") { dimentica() }
        }
        val prompt = BiometricPrompt(this, ContextCompat.getMainExecutor(this),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(r: BiometricPrompt.AuthenticationResult) {
                    val firmatrice = r.cryptoObject?.signature ?: return
                    firmatrice.update(messaggio)
                    fatto(firmatrice.sign())
                }

                override fun onAuthenticationError(codice: Int, testo: CharSequence) {
                    mostraErrore("Sblocco annullato.", "Riprova") { avvia() }
                }
            })
        prompt.authenticate(
            BiometricPrompt.PromptInfo.Builder().setTitle(titolo).setSubtitle(sottotitolo)
                .setAllowedAuthenticators(BIOMETRIC_STRONG or DEVICE_CREDENTIAL).build(),
            BiometricPrompt.CryptoObject(s),
        )
    }

    private val permessoNotifiche = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
        Campanello.accendi(this)              // anche senza permesso: il tunnel resta pronto, le novità si vedono nell'app
    }

    private fun accendiCampanello() {
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(this,
                android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            permessoNotifiche.launch(android.Manifest.permission.POST_NOTIFICATIONS)
        } else {
            Campanello.accendi(this)
        }
    }

    private fun dimentica() {
        Campanello.spegni(this)
        Vpn.spegni(this)
        Configurazione.dimentica(this)
        Chiavi.dimentica()
        CookieManager.getInstance().removeAllCookies(null)
        mostraAbbina()
    }

    private fun suWifi(): Boolean {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        // la rete «vera», non la VPN di Janice
        return cm.allNetworks.any {
            val n = cm.getNetworkCapabilities(it)
            n != null && n.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) && !n.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
        }
    }

    private fun b64(b: ByteArray) = Base64.encodeToString(b, Base64.NO_WRAP)

    // ------------------------------------------------------------ aspetto (la tavolozza della pagina web)

    private fun colore(id: Int) = ContextCompat.getColor(this, id)
    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun costruisci() {
        radice = FrameLayout(this).apply { setBackgroundColor(colore(R.color.sfondo)) }
        web = WebView(this).apply { visibility = View.GONE; setBackgroundColor(colore(R.color.sfondo)) }
        radice.addView(web, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))

        schermo = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(32), dp(32), dp(32), dp(32))
        }
        val rombo = TextView(this).apply {
            text = "◆"; textSize = 44f; setTextColor(colore(R.color.lavanda)); gravity = Gravity.CENTER
        }
        titolo = TextView(this).apply {
            textSize = 22f; setTextColor(colore(R.color.testo)); gravity = Gravity.CENTER
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            setPadding(0, dp(16), 0, dp(8))
        }
        stato = TextView(this).apply {
            textSize = 15f; setTextColor(colore(R.color.tenue)); gravity = Gravity.CENTER
            setLineSpacing(0f, 1.25f)
        }
        tasto = Button(this).apply {
            isAllCaps = false; textSize = 16f; setTextColor(colore(R.color.sfondo))
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            background = GradientDrawable().apply { cornerRadius = dp(14).toFloat(); setColor(colore(R.color.lavanda)) }
            setPadding(dp(28), dp(14), dp(28), dp(14))
        }
        secondario = Button(this).apply {
            isAllCaps = false; textSize = 14f; setTextColor(colore(R.color.tenue)); background = null
        }
        schermo.addView(rombo)
        schermo.addView(titolo)
        schermo.addView(stato)
        schermo.addView(tasto, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = dp(28) })
        schermo.addView(secondario, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = dp(8) })
        radice.addView(schermo, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        setContentView(radice)
    }

    private fun mostraSchermo(t: String, s: String, etichetta: String?, azione: (() -> Unit)?) {
        web.visibility = View.GONE
        schermo.visibility = View.VISIBLE
        titolo.text = t
        stato.text = s
        tasto.visibility = if (etichetta != null) View.VISIBLE else View.GONE
        tasto.text = etichetta
        tasto.setOnClickListener { azione?.invoke() }
        val c = Configurazione.leggi(this)
        secondario.visibility = if (c != null && etichetta != null && t != "Abbina questo telefono") View.VISIBLE else View.GONE
        secondario.text = "Dimentica questo telefono"
        secondario.setOnClickListener { dimentica() }
    }

    private fun mostraAttesa(s: String) = mostraSchermo("Janice", s, null, null)

    private fun mostraErrore(s: String, etichetta: String, azione: () -> Unit) =
        mostraSchermo("Qualcosa non va", s, etichetta, azione)
}
