// HermesLink — Android client
pluginManagement {
    repositories {
        maven { url = uri("https://maven.aliyun.com/repository/gradle-plugin") }
        maven { url = uri("https://maven.aliyun.com/repository/google") }
        maven { url = uri("https://maven.aliyun.com/repository/public") }
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        maven { url = uri("https://maven.aliyun.com/repository/google") }
        maven { url = uri("https://maven.aliyun.com/repository/public") }
        google()
        mavenCentral()
    }
}

rootProject.name = "HermesLink"

// `-PdesktopOnly` builds the Mac client without the Android module. Needed because AGP fails
// configuration when no Android SDK is installed, and a plain macOS build box has none — the
// desktop client itself needs only a JDK.
if (!providers.gradleProperty("desktopOnly").isPresent) {
    include(":app")
}

// Platform-free code shared with the desktop client (see ../shared/build.gradle.kts).
include(":shared")
project(":shared").projectDir = file("../shared")

// macOS 客户端已改为 SwiftUI（`../macos/`），Compose Desktop 版 2026-10-30 移出仓库。
// 这里不再 include(":desktop")：目录不存在时 Gradle 会直接配置失败。
