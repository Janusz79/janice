// Copyright 2026 gli autori di Janice
// SPDX-License-Identifier: Apache-2.0
package org.janice.casa

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Le chiavi del telefono, tutte nel Keystore di Android:
 *  - «janice-telefono»: la chiave che dice a Janice «sono questo telefono». È legata al telefono, non si sincronizza
 *    su Google e si sblocca a ogni uso con impronta, volto o PIN. Firma l'abbinamento, gli accessi e (più avanti)
 *    le conferme «solo app». Janice ne conosce solo la parte pubblica.
 *  - «janice-cassaforte»: una chiave AES che cifra, sul telefono, la chiave privata WireGuard. Non chiede l'impronta,
 *    perché il tunnel deve potersi riaccendere da solo (notifiche, passo 5).
 */
object Chiavi {
    private const val KEYSTORE = "AndroidKeyStore"
    private const val FIRMA = "janice-telefono"
    private const val CASSAFORTE = "janice-cassaforte"

    private fun keystore() = KeyStore.getInstance(KEYSTORE).apply { load(null) }

    fun esiste(): Boolean = keystore().containsAlias(FIRMA)

    /** Crea la chiave del telefono (all'abbinamento) e ne restituisce la parte pubblica, in base64 (SPKI DER). */
    fun crea(): String {
        val ks = keystore()
        if (ks.containsAlias(FIRMA)) ks.deleteEntry(FIRMA)
        val gen = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, KEYSTORE)
        gen.initialize(
            KeyGenParameterSpec.Builder(FIRMA, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(true)
                // 0 secondi: ogni firma vuole il suo sblocco
                .setUserAuthenticationParameters(
                    0, KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL
                )
                .setInvalidatedByBiometricEnrollment(false)
                .build()
        )
        return Base64.encodeToString(gen.generateKeyPair().public.encoded, Base64.NO_WRAP)
    }

    fun pubblica(): String =
        Base64.encodeToString(keystore().getCertificate(FIRMA).publicKey.encoded, Base64.NO_WRAP)

    /** Una firma pronta da sbloccare con BiometricPrompt (CryptoObject). */
    fun firma(): Signature = Signature.getInstance("SHA256withECDSA").apply {
        initSign(keystore().getKey(FIRMA, null) as PrivateKey)
    }

    fun dimentica() {
        val ks = keystore()
        for (a in listOf(FIRMA, CASSAFORTE)) if (ks.containsAlias(a)) ks.deleteEntry(a)
    }

    // ------------------------------------------------------------ cassaforte

    private fun cassaforte(): SecretKey {
        val ks = keystore()
        (ks.getKey(CASSAFORTE, null) as? SecretKey)?.let { return it }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        gen.init(
            KeyGenParameterSpec.Builder(CASSAFORTE, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build()
        )
        return gen.generateKey()
    }

    fun cifra(testo: String): String {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, cassaforte())
        val dati = c.doFinal(testo.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(c.iv + dati, Base64.NO_WRAP)
    }

    fun decifra(b64: String): String {
        val tutto = Base64.decode(b64, Base64.NO_WRAP)
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, cassaforte(), GCMParameterSpec(128, tutto, 0, 12))
        return String(c.doFinal(tutto, 12, tutto.size - 12), Charsets.UTF_8)
    }
}
