package com.nova.studio

import android.content.Context
import android.net.ConnectivityManager
import android.os.Build
import android.os.ParcelFileDescriptor
import androidx.annotation.RequiresApi
import com.google.mlkit.genai.common.FeatureStatus
import com.google.mlkit.genai.common.audio.AudioSource
import com.google.mlkit.genai.speechrecognition.SpeechRecognition
import com.google.mlkit.genai.speechrecognition.SpeechRecognizer
import com.google.mlkit.genai.speechrecognition.SpeechRecognizerOptions
import com.google.mlkit.genai.speechrecognition.SpeechRecognizerResponse
import com.google.mlkit.genai.speechrecognition.speechRecognizerOptions
import com.google.mlkit.genai.speechrecognition.speechRecognizerRequest
import kotlinx.coroutines.flow.takeWhile
import kotlinx.coroutines.withTimeoutOrNull
import java.util.Locale

/**
 * Reconnaissance vocale du téléphone (ML Kit, sur sa puce : la voix n'en sort pas). Modèle avancé sur les téléphones
 * récents (Pixel 10…), sinon celui de base d'Android 12 et plus. Seul fichier à toucher la bibliothèque de Google,
 * qui demande Android 8 : il n'est chargé qu'à partir d'Android 12.
 */
@RequiresApi(Build.VERSION_CODES.S)
class PhoneSpeech private constructor(private val recognizer: SpeechRecognizer) {
  /**
   * Écoute `audio` (son brut 16 bits, 16 kHz, mono, au rythme de la parole) jusqu'à sa fin. Rend faux si la
   * reconnaissance a échoué.
   */
  suspend fun listen(audio: ParcelFileDescriptor, onPartial: (String) -> Unit, onFinal: (String) -> Unit): Boolean {
    val source = AudioSource.fromPfd(audio, AudioSource.Mode.STREAMING)
    var ok = true
    try {
      recognizer.startRecognition(speechRecognizerRequest { audioSource = source }).takeWhile { response ->
        when (response) {
          is SpeechRecognizerResponse.PartialTextResponse -> onPartial(response.text)
          is SpeechRecognizerResponse.FinalTextResponse -> onFinal(response.text)
          is SpeechRecognizerResponse.ErrorResponse -> {
            android.util.Log.w("NovaDictate", "reconnaissance du téléphone", response.e)
            ok = false
          }
          else -> Unit
        }
        ok && response !is SpeechRecognizerResponse.CompletedResponse
      }.collect { }
    } finally {
      runCatching { source.close() }
    }
    return ok
  }

  suspend fun stop() {
    withTimeoutOrNull(1000) { runCatching { recognizer.stopRecognition() } }
  }

  companion object {
    private val MODES = listOf(SpeechRecognizerOptions.Mode.MODE_ADVANCED, SpeechRecognizerOptions.Mode.MODE_BASIC)

    private fun client(wanted: Int): SpeechRecognizer = SpeechRecognition.getClient(
      speechRecognizerOptions {
        locale = Locale.FRANCE
        preferredMode = wanted
      },
    )

    /** Meilleure reconnaissance prête en français, null s'il n'y en a pas (la page dicte alors comme avant). */
    suspend fun find(): PhoneSpeech? {
      for (mode in MODES) {
        val recognizer = runCatching { client(mode) }.getOrNull() ?: continue
        val status = runCatching { recognizer.checkStatus() }.getOrDefault(FeatureStatus.UNAVAILABLE)
        android.util.Log.i("NovaDictate", "reconnaissance ${if (mode == MODES[0]) "avancée" else "de base"} : état $status")
        if (status == FeatureStatus.AVAILABLE) return PhoneSpeech(recognizer)
        runCatching { recognizer.close() }
      }
      return null
    }

    /**
     * Télécharge le meilleur modèle qui peut l'être, en Wi-Fi seulement (sinon null). Vrai s'il y en a un de plus que
     * ce que l'appli a déjà (`have` : elle en a un prêt).
     */
    suspend fun download(context: Context, have: Boolean): Boolean? {
      val network = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
      if (network.isActiveNetworkMetered) return null
      for (mode in MODES) {
        val recognizer = runCatching { client(mode) }.getOrNull() ?: continue
        try {
          val status = runCatching { recognizer.checkStatus() }.getOrDefault(FeatureStatus.UNAVAILABLE)
          if (status == FeatureStatus.AVAILABLE) return !have          // rien de mieux à attendre
          if (status == FeatureStatus.DOWNLOADABLE || status == FeatureStatus.DOWNLOADING) {
            runCatching { recognizer.download().collect { } }
            if (recognizer.checkStatus() == FeatureStatus.AVAILABLE) return true
          }
        } finally {
          runCatching { recognizer.close() }
        }
      }
      return false
    }
  }
}
