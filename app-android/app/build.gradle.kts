// L'app di Janice. Kotlin integrato nel plugin Android (AGP 9). Licenza Apache-2.0, come il resto del codice.
plugins {
    id("com.android.application")
}

android {
    namespace = "org.janice.casa"
    compileSdk = 36

    defaultConfig {
        applicationId = "org.janice.casa"
        minSdk = 30            // Android 11: chiave del Keystore sbloccata a ogni uso da impronta, volto o PIN
        targetSdk = 36
        versionCode = 1
        versionName = "0.1"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    // WireGuard dentro l'app (licenza Apache-2.0): https://git.zx2c4.com/wireguard-android
    implementation("com.wireguard.android:tunnel:1.0.20260102")
    // Lettura del QR senza servizi Google (licenza Apache-2.0)
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.biometric:biometric:1.1.0")
}
