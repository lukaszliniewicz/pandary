plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.ksp)
    alias(libs.plugins.room)
    alias(libs.plugins.kotlin.serialization)
}

android {
    namespace = "io.github.lukaszliniewicz.pandary"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.lukaszliniewicz.pandary"
        minSdk = 30
        targetSdk = 36
        versionCode = 2
        versionName = "0.2.0-alpha.1"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    testOptions {
        unitTests.all { test ->
            // ApiContractTest compares the wire classes with the server's contract.
            val contract = rootProject.file("../../packages/contracts/openapi.json")
            test.inputs.file(contract)
            test.systemProperty("pandary.openapi", contract.absolutePath)
        }
    }

    // Only the person who holds the key can sign a release; anyone else's build is unsigned.
    val keystore = providers.environmentVariable("PANDARY_KEYSTORE").orNull
    if (keystore != null) {
        signingConfigs.create("release") {
            storeFile = file(keystore)
            storePassword = providers.environmentVariable("PANDARY_KEYSTORE_PASSWORD").get()
            keyAlias = "pandary"
            keyPassword = storePassword
        }
    }

    buildTypes {
        getByName("release") {
            signingConfig = signingConfigs.findByName("release")
            // Leaves out what nothing uses, above all most of the Material icons.
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
            // F-Droid builds the app again from the source and compares: nothing about the
            // checkout, and no encrypted list of dependencies, may go into the package.
            vcsInfo.include = false
        }
        create("audit") {
            initWith(getByName("debug"))
            applicationIdSuffix = ".audit"
            matchingFallbacks += "debug"
        }
    }
    // The audit variant owns disposable app storage and Keystore entries on a retained phone.
    testBuildType = if (providers.gradleProperty("pandaryDisposableTests").orNull == "true") {
        "audit"
    } else {
        "debug"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    sourceSets {
        getByName("audit").manifest.srcFile("src/debug/AndroidManifest.xml")
        getByName("main").assets.directories.add(
            rootProject.projectDir.resolve("translations").absolutePath,
        )
        getByName("main").assets.directories.add(
            rootProject.projectDir.resolve(
                "../../packages/printer-catalog/src/pandary_printer_catalog/data",
            ).absolutePath,
        )
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    dependenciesInfo {
        includeInApk = false
        includeInBundle = false
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

room {
    schemaDirectory("$projectDir/schemas")
}

ksp {
    arg("room.generateKotlin", "true")
}

dependencies {
    constraints {
        implementation(libs.guava) {
            because("CameraX brings in 33.3.1, which has a known deserialisation flaw")
        }
    }
    implementation(platform(libs.kotlinx.serialization.bom))
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.room.runtime)
    implementation(libs.androidx.room.ktx)
    implementation(libs.androidx.work.runtime)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.zxing.core)
    implementation(libs.okhttp)

    implementation(libs.androidx.camera.camera2)
    implementation(libs.androidx.camera.lifecycle)
    implementation(libs.androidx.camera.view)
    implementation(libs.androidx.exifinterface)

    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.foundation)
    implementation(libs.androidx.compose.ui.graphics)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.material.icons)

    ksp(libs.androidx.room.compiler)

    testImplementation(libs.junit)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(libs.okhttp.tls)

    androidTestImplementation(platform(libs.androidx.compose.bom))
    androidTestImplementation(libs.androidx.junit)
    androidTestImplementation(libs.androidx.espresso.core)
    androidTestImplementation(libs.androidx.compose.ui.test.junit4)
    androidTestImplementation(libs.androidx.room.testing)
    androidTestImplementation(libs.okhttp.mockwebserver)
    androidTestImplementation(libs.okhttp.tls)

    debugImplementation(libs.androidx.compose.ui.tooling)
    debugImplementation(libs.androidx.compose.ui.test.manifest)
    "auditImplementation"(libs.androidx.compose.ui.tooling)
    "auditImplementation"(libs.androidx.compose.ui.test.manifest)
}
