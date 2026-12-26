plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

// The version is kept in one place, for all systems.
val appVersion = Regex("^version = \"(.+)\"", RegexOption.MULTILINE)
    .find(rootDir.resolve("../pyproject.toml").readText())!!.groupValues[1]

android {
    namespace = "io.github.stilllearner.readaloud"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.stilllearner.readaloud"
        minSdk = 26
        targetSdk = 36
        versionName = appVersion
        versionCode = appVersion.split(".").fold(0) { sum, part -> sum * 100 + part.toInt() }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk { abiFilters += "arm64-v8a" }
    }

    val keystore = System.getenv("READ_ALOUD_KEYSTORE")
    if (keystore != null) {
        signingConfigs.create("release") {
            storeFile = file(keystore)
            storePassword = System.getenv("READ_ALOUD_KEYSTORE_PASSWORD")
            keyAlias = "read-aloud"
            keyPassword = System.getenv("READ_ALOUD_KEYSTORE_PASSWORD")
        }
    }
    buildTypes {
        release {
            // Code shrinking would remove classes that Python reaches by name.
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { compose = true }
    lint { abortOnError = true }
}

kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

// The reading engine is the same Python code that the desktop program uses.
val sharedPython = layout.buildDirectory.dir("sharedPython")
val copySharedPython by tasks.registering(Sync::class) {
    from(rootDir.resolve("../src")) {
        include(
            "read_aloud/__init__.py", "read_aloud/geometry.py", "read_aloud/layout.py",
            "read_aloud/pdf.py", "read_aloud/book.py", "read_aloud/library.py",
            "read_aloud/convert.py", "read_aloud/speech/__init__.py", "read_aloud/speech/text.py",
        )
    }
    into(sharedPython)
}
tasks.configureEach {
    if (name.endsWith("PythonSources")) dependsOn(copySharedPython)
}

chaquopy {
    defaultConfig {
        version = "3.13"
        pip {
            install("pypdfium2==5.16.0")
            install("mammoth==1.13.1")
            install("markdown")
            install("striprtf==0.0.35")
        }
        extractPackages("pypdfium2_raw")
    }
    sourceSets { getByName("main") { srcDir(sharedPython) } }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.09.00"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.activity:activity-compose:1.11.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
    androidTestImplementation("androidx.test:runner:1.7.0")
}
