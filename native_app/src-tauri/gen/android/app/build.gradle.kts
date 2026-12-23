import java.util.Properties
import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("rust")
}

val tauriProperties = Properties().apply {
    val propFile = file("tauri.properties")
    if (propFile.exists()) {
        propFile.inputStream().use { load(it) }
    }
}

android {
    compileSdk = 37
    namespace = "com.nova.studio"
    defaultConfig {
        // Notifications par Firebase Cloud Messaging : facultatives, propres à chaque installation de Nova. Le
        // fichier google-services.json de SON projet Firebase est copié ici par scripts/build_native.sh (jamais
        // versionné) ; ses identifiants deviennent les ressources que Firebase lit au démarrage (ce que ferait le
        // plugin google-services). Sans lui, l'appli se construit et marche, sans notifications.
        val googleServices = file("google-services.json")
        if (googleServices.exists()) {
            @Suppress("UNCHECKED_CAST")
            val json = groovy.json.JsonSlurper().parse(googleServices) as Map<String, Any?>
            val project = json["project_info"] as Map<String, Any?>
            val clients = json["client"] as List<Map<String, Any?>>
            val client = clients.first {
                ((it["client_info"] as Map<String, Any?>)["android_client_info"] as Map<String, Any?>)["package_name"] ==
                    "com.nova.studio"
            }
            val appId = (client["client_info"] as Map<String, Any?>)["mobilesdk_app_id"] as String
            val apiKey = ((client["api_key"] as List<Map<String, Any?>>).first())["current_key"] as String
            resValue("string", "google_app_id", appId)
            resValue("string", "google_api_key", apiKey)
            resValue("string", "gcm_defaultSenderId", project["project_number"] as String)
            resValue("string", "project_id", project["project_id"] as String)
        }
        manifestPlaceholders["usesCleartextTraffic"] = "false"
        applicationId = "com.nova.studio"
        minSdk = 24
        targetSdk = 37
        versionCode = tauriProperties.getProperty("tauri.android.versionCode", "1").toInt()
        versionName = tauriProperties.getProperty("tauri.android.versionName", "1.0")
    }
    // Signature de la version finale, hors du dépôt : NOVA_ANDROID_KEYSTORE (avec NOVA_ANDROID_KEYSTORE_PASSWORD,
    // NOVA_ANDROID_KEY_ALIAS, NOVA_ANDROID_KEY_PASSWORD), sinon la clé de développement de cette machine
    // (~/.android/debug.keystore). Une mise à jour ne s'installe que signée par la même clé que l'appli en place.
    val releaseKeystore = file(System.getenv("NOVA_ANDROID_KEYSTORE")
        ?: "${System.getProperty("user.home")}/.android/debug.keystore")
    signingConfigs {
        create("release") {
            storeFile = releaseKeystore
            storePassword = System.getenv("NOVA_ANDROID_KEYSTORE_PASSWORD") ?: "android"
            keyAlias = System.getenv("NOVA_ANDROID_KEY_ALIAS") ?: "androiddebugkey"
            keyPassword = System.getenv("NOVA_ANDROID_KEY_PASSWORD") ?: "android"
        }
    }
    buildTypes {
        getByName("debug") {
            manifestPlaceholders["usesCleartextTraffic"] = "true"
            isDebuggable = true
            isJniDebuggable = true
            isMinifyEnabled = false
            packaging {
                jniLibs.keepDebugSymbols.add("*/arm64-v8a/*.so")
                jniLibs.keepDebugSymbols.add("*/armeabi-v7a/*.so")
                jniLibs.keepDebugSymbols.add("*/x86/*.so")
                jniLibs.keepDebugSymbols.add("*/x86_64/*.so")
            }
        }
        getByName("release") {
            if (releaseKeystore.exists()) signingConfig = signingConfigs.getByName("release")
            optimization {
               enable = true
            }
            proguardFiles(
                *fileTree(".") {
                  include("**/*.pro")
                  exclude("build/**")
                }.files.toTypedArray()
            )
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_1_8
        targetCompatibility = JavaVersion.VERSION_1_8
    }
    buildFeatures {
        buildConfig = true
        resValues = true   // identifiants Firebase (google-services.json) passés en ressources
    }
}

kotlin {
    compilerOptions {
        jvmTarget = JvmTarget.JVM_1_8
    }
}

rust {
    rootDirRel = "../../../"
}

dependencies {
    implementation("androidx.webkit:webkit:1.14.0")
    implementation("androidx.appcompat:appcompat:1.7.1")
    implementation("androidx.activity:activity-ktx:1.10.1")
    implementation("com.google.android.material:material:1.12.0")
    implementation("androidx.lifecycle:lifecycle-process:2.10.0")
    // Notifications (sans google-services.json, Firebase ne démarre pas et l'appli s'en passe).
    implementation("com.google.firebase:firebase-messaging:26.0.3")
    // Relève des notifications sans Firebase (NovaPoll.kt).
    implementation("androidx.work:work-runtime:2.12.0")
    // Flash info parlé joué par l'appli (FlashService.kt) : écran verrouillé, notifications, écouteurs.
    implementation("androidx.media3:media3-exoplayer:1.11.2")
    implementation("androidx.media3:media3-session:1.11.2")
    // Dictée du chat par la reconnaissance vocale du téléphone (PhoneSpeech.kt), Android 12 et plus.
    implementation("com.google.mlkit:genai-speech-recognition:1.0.0-beta1")
    testImplementation("junit:junit:4.13.2")
    // Tests sur la JVM (src/test, ./gradlew :app:testArm64DebugUnitTest) : l'org.json d'Android n'y est qu'une coquille.
    testImplementation("org.json:json:20250517")
    androidTestImplementation("androidx.test.ext:junit:1.1.4")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.5.0")
}

apply(from = file("tauri.build.gradle.kts"))
