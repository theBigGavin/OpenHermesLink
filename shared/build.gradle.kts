// Shared, platform-free Kotlin: the wire-level helpers and the Markdown parser.
//
// Deliberately a plain `java-library`-style Kotlin JVM module (no Android, no Compose): both the
// Android app (`:app`) and the desktop client (`:desktop`) compile against these exact files, so a
// protocol fix or a Markdown fix lands in both clients at once instead of drifting in two copies.
// Nothing here may import `android.*` or `androidx.compose.*` — that is the whole contract.
plugins {
    id("org.jetbrains.kotlin.jvm") version "2.4.20"
}

kotlin {
    jvmToolchain(17)
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

dependencies {
    // Only the assertions: this module stays free of Android, Compose and JSON libraries, so the
    // wire helpers it holds keep compiling on both clients exactly as they are.
    testImplementation(kotlin("test"))
    // 仅测试用：fixture 是 JSON 文件，测试要把它读成 Map。生产代码不引 JSON 库（见文件头）。
    testImplementation("org.json:json:20240303")
}

tasks.test {
    useJUnitPlatform()
    testLogging { events("passed", "failed", "skipped") }
}
