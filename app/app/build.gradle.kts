import java.text.SimpleDateFormat
import java.util.Date

import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.google.devtools.ksp")
}

// Room schema files commit to the repo so migrations are reviewable.  Each module/db version
// gets a JSON file under app/schemas/ on every build; exportSchema=true forces them to land.
ksp {
    arg("room.schemaLocation", "$projectDir/schemas")
    arg("room.incremental", "true")
    arg("room.generateKotlin", "true")
}

// Release signing material lives in local.properties (gitignored): storeFile/storePassword/
// keyAlias/keyPassword under the "hermeslink." prefix. Never commit a keystore or its password.
val signingProps = Properties()
val signingPropsFile = rootProject.file("local.properties")
if (signingPropsFile.exists()) {
    signingPropsFile.inputStream().use { stream -> signingProps.load(stream) }
}
val releaseStore = signingProps.getProperty("hermeslink.storeFile")
val hasReleaseKey = releaseStore != null && rootProject.file(releaseStore).exists()
if (!hasReleaseKey) {
    // M-1277: no release keystore here. Keep the build working AND installable by signing the
    // release APK with the debug keystore (see the `release { }` block). Loud on purpose: this
    // artifact is for device gates only and must not be published (the release machine signs it
    // with the real key).
    logger.warn(
        "hermeslink: no release keystore in local.properties — release APK will be signed with " +
            "the DEBUG keystore so device gates can install it (M-1277). Do NOT publish it."
    )
}

/** 当前提交短 sha。没有 .git（例如从 tarball 构建）时回落 "nogit"。 */
fun gitSha(): String = try {
    val p = ProcessBuilder("git", "rev-parse", "--short", "HEAD")
        .directory(rootProject.projectDir)
        .redirectErrorStream(true)
        .start()
    val out = p.inputStream.bufferedReader().readText().trim()
    p.waitFor()
    out.ifBlank { "nogit" }
} catch (e: Exception) {
    "nogit"
}

android {
    namespace = "cd.hermes.hermeslink"
    compileSdk = 37

    defaultConfig {
        applicationId = "cd.hermes.hermeslink"
        minSdk = 26
        targetSdk = 37
        // Version comes from -PversionCode / -PversionName so a release never edits this file.
        // Android only accepts an in-place upgrade when versionCode does not go backwards and the
        // signing key is unchanged, so app/tools/release.sh always bumps the code.
        versionCode = (project.findProperty("versionCode") as String?)?.toInt() ?: 1
        versionName = (project.findProperty("versionName") as String?) ?: "0.1.0"
        // UI diagnostics overlay (DebugHud): a COMPILE-TIME switch, never on in a published build.
        //   app/tools/release.sh <ver> --debug-ui   -> -PuiDebug=true -> this is true
        buildConfigField(
            "boolean", "UI_DEBUG",
            (project.findProperty("uiDebug") as String? ?: "false").lowercase(),
        )
        // 支持用的构建标识：版本号只说"哪一版"，说不清"哪个构建"。
        // 时间取构建时刻，sha 取当前提交；排查问题时要的就是这两个。
        //
        // 这两个值以前是**手写字面量**，于是每个包都显示同一个 sha 和同一分钟（"2026-10-29 08:45"），
        // 拿截图排查时无法判断到底是哪次构建。原因：Kotlin DSL 里 `java` 指向 Gradle 的 java 扩展，
        // `java.text.SimpleDateFormat` 解析不了 —— 所以改成文件顶部的 import。
        buildConfigField("String", "GIT_SHA", "\"${gitSha()}\"")
        buildConfigField("String", "BUILD_TIME", "\"${SimpleDateFormat("yyyy-MM-dd HH:mm").format(Date())}\"")
    }

    // Android framework stubs (Log.*, Bundle, etc.) return default values instead of throwing
    // RuntimeException("not mocked") under unit tests. Needed so OutboxManager's Log.w on the
    // failure path stays testable on the JVM.
    testOptions {
        unitTests {
            isReturnDefaultValues = true
        }
    }

    signingConfigs {
        if (hasReleaseKey) {
            create("release") {
                storeFile = rootProject.file(releaseStore!!)
                storePassword = signingProps.getProperty("hermeslink.storePassword")
                keyAlias = signingProps.getProperty("hermeslink.keyAlias")
                keyPassword = signingProps.getProperty("hermeslink.keyPassword")
            }
        }
    }

    buildTypes {
        debug {
            // M-781: the logcat mirror of HlLog is a COMPILE-TIME switch — on in debug. The in-app
            // ring buffer stays on in every build; only this flag decides whether HlLog also writes
            // to logcat. See HlLog.kt.
            buildConfigField("boolean", "HL_LOG", "true")
        }
        release {
            // M-781: off in release. `BuildConfig.HL_LOG` is then a `false` constant, R8 folds the
            // mirror branch away, and the Log calls (plus tag/message literals used only for logcat)
            // are stripped from the APK.
            buildConfigField("boolean", "HL_LOG", "false")
            // R8 shrinking ON: unshrunk dex was 59 MB uncompressed — the single biggest
            // weight in the APK (measured 0.1.101: 34.35 MB shipped). Kept rules live in
            // app/proguard-rules.pro; smoke gate before any publish: device_typewriter 7/7.
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro")
            // M-1277: always produce a SIGNED release APK. Use the release keystore when present;
            // when it is absent (lane / device-gate build machine without local.properties) fall
            // back to the **debug** keystore. An unsigned release APK cannot be installed at all
            // (`adb install` → INSTALL_PARSE_FAILED_NO_CERTIFICATES), which is exactly what blocked
            // the device gates from installing the build under test and made before/after
            // comparisons impossible without a release keystore (M-1180 §5 BLOCKED).
            // The publish machine has the release key, so shipped artifacts stay release-signed;
            // only machines without the key get a debug-signed, non-publishable build.
            signingConfig = if (hasReleaseKey) signingConfigs.getByName("release")
                            else signingConfigs.getByName("debug")
            // Lynx 的原生库很大：四种 ABI 全打，.so 就占 51 MB，APK 从 18.6 MB 涨到 60.8 MB
            // （实测 0.4.41）。手机是 arm64，其余三种 ABI 只是白白占用下载和存储。
            // 调试包保留全部 ABI：模拟器是 x86_64，砍掉就没法在上面验证。
            ndk {
                abiFilters += listOf("arm64-v8a")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    // AGP 9 ships Kotlin support itself; the DSL lives inside android { }.
    kotlin {
        jvmToolchain(17)
    }
    buildFeatures {
        compose = true
        buildConfig = true // MainActivity reads debug-only Intent extras via BuildConfig.DEBUG
    }
    packaging {
        resources.excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2026.09.00")
    implementation(composeBom)
    androidTestImplementation(composeBom)

    // Wire + Markdown, shared with the desktop client (../shared).
    implementation(project(":shared"))

    implementation("androidx.core:core-ktx:1.19.1")
    // Per-app language switching on every supported API level (33+ natively, below via
    // AppCompatDelegate). Requires an AppCompat-descended activity + theme.
    implementation("androidx.appcompat:appcompat:1.8.0")
    implementation("androidx.activity:activity-compose:1.13.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.11.0")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    // 导航形态（底栏 / 侧栏 / 抽屉）交给官方套件：手写 rail↔bottom 二选一时漏了横向 inset 的
    // 归属，代价是 OnePlus 横屏那条黑边 + 导航栏二次留白（2026-11-02）。NavigationSuiteScaffold
    // 自带形态切换与 inset 处理，样式仍走我们的 Ux token。
    implementation("androidx.compose.material3:material3-adaptive-navigation-suite:1.4.0")
    // 两栏/三栏骨架与窗口尺寸分档的官方实现，供后续替换 LayoutPlan 里手写的 600dp 判据。
    implementation("androidx.compose.material3.adaptive:adaptive:1.3.0")
    implementation("androidx.window:window-core:1.5.1")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.navigation:navigation-compose:2.10.2")

    // Token storage: Android Keystore-backed encrypted preferences.
    implementation("androidx.security:security-crypto:1.1.0")

    // bzip2 解压：增量升级（bsdiff/bspatch）的控制块与差异块都是 bzip2，Android 没有内置解码器。
    // Apache-2.0，与项目其余依赖一致。
    implementation("org.apache.commons:commons-compress:1.27.1")

    // 小程序 SDK 要在**页面自己的脚本之前**注入：androidx.webkit 的 document-start 脚本是唯一
    // 可靠的位置（onPageStarted 注入会被随后创建的新文档冲掉，实测页面里 window.hermeslink 是 undefined）。
    implementation("androidx.webkit:webkit:1.14.0")

    // REST + (later) the single WebSocket. No analytics, no FCM, no third-party SDKs.
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    // Image loading for relayed media (one library, no analytics, no network of its own).
    implementation("io.coil-kt:coil-compose:2.7.0")
    // SSH runs on the client; the private key never leaves the device (see Ssh.kt).
    implementation("com.hierynomus:sshj:0.38.0")
    // ConnectBot's VT emulator + Compose terminal widget (Apache-2.0). Battle-tested: colour,
    // selection, scrollback, IME. Replaces the hand-written parser.
    implementation("org.connectbot:termlib:0.3.13")
    // sshj needs a full BouncyCastle for X25519/EdDSA; Android's "BC" provider is stripped.
    // Declared explicitly because sshj brings it in as a runtime-only dependency.
    implementation("org.bouncycastle:bcprov-jdk18on:1.75")

    // The terminal parser is pure Kotlin, so its tricky cases (line-editor repaints) are tested
    // on the JVM against a captured PTY stream instead of by hand on the emulator.
    testImplementation("junit:junit:4.13.2")
    // The Android org.json is a stub on the JVM ("Method put ... not mocked"); the real library
    // lets OutboxManager's attachment JSON round-trip in plain unit tests.
    testImplementation("org.json:json:20231013")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")

    debugImplementation("androidx.compose.ui:ui-tooling")

    // Local persistence: messages, drafts, and the outbox (#14, the 60s send-throttle).
    // Room is single-source-of-truth for the chat; the in-memory SnapshotStateList is gone.
    // Pinned to 2.7.2 because 2.8.x targets KMP/iOS surface we don't use, and the 2.7 series
    // was the first to support compileSdk 35+ cleanly.
    // Paging 3 for the chat timeline: the history is immutable and paged, the tail (pending /
    // streaming / draft) stays a small live overlay. Hand-rolled merging of a full 200-row list is
    // what produced the cold-start reflow and the clock-ordering bugs.
    implementation("androidx.paging:paging-runtime:3.3.6")
    implementation("androidx.paging:paging-compose:3.3.6")
    implementation("androidx.room:room-paging:2.7.2")
    implementation("androidx.room:room-runtime:2.7.2")
    implementation("androidx.room:room-ktx:2.7.2")
    ksp("androidx.room:room-compiler:2.7.2")
}
