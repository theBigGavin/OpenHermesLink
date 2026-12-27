// Root build file: plugin versions only. App config lives in app/build.gradle.kts.
//
// The jump to AGP 9 / Kotlin 2.4 / compileSdk 37 is what ConnectBot's termlib requires
// (minCompileSdk=37, Kotlin 2.4 metadata). Keeping the app on the 2024 toolchain would mean
// either a hand-written VT parser forever or vendoring an older Java terminal view.
plugins {
    id("com.android.application") version "9.4.1" apply false
    // Compose compiler is a Kotlin plugin from 2.0 on; kotlinCompilerExtensionVersion is gone.
    id("org.jetbrains.kotlin.plugin.compose") version "2.4.20" apply false
    // KSP tracks Kotlin closely. 2.3.x is the latest stable; KSP doesn't publish 2.4.x yet,
    // and 2.3.12 is API-compatible with the 2.4 compiler for the annotation processors we use
    // (Room). If Room flags the version later, we drop the Kotlin pin to 2.3.x.
    id("com.google.devtools.ksp") version "2.3.12" apply false
    // Desktop client (:desktop). Versions live here, not in the module, because Gradle refuses a
    // second versioned declaration once the plugin is already on the build classpath.
    id("org.jetbrains.kotlin.jvm") version "2.4.20" apply false
    id("org.jetbrains.compose") version "1.12.2" apply false
}
