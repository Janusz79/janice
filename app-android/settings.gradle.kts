// Janice · l'app Android: un guscio sottile (VPN, chiave, abbinamento) con dentro l'interfaccia web di Janice.
// App nativa, solo Android, guscio + interfaccia web.
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "Janice"
include(":app")
