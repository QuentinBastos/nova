package com.nova.studio

import android.content.Context
import android.webkit.CookieManager
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.Timer
import kotlin.concurrent.timerTask

/** Appels de l'appli à Nova pour la voix : conversation (NovaTalkService.kt) et dictée (NovaDictate.kt). */
object NovaVoice {
  const val RATE = 16000

  fun open(context: Context, path: String, readMs: Int, connectMs: Int = 15000): HttpURLConnection {
    val server = NovaPush.server(context)?.let { NovaPush.withSlash(it) }
      ?: throw IllegalStateException("adresse de Nova inconnue")
    val c = URL(server + path).openConnection() as HttpURLConnection
    c.connectTimeout = connectMs
    c.readTimeout = readMs
    c.setRequestProperty("X-Nova", "1")
    CookieManager.getInstance().getCookie(server)?.let { c.setRequestProperty("Cookie", it) }
    return c
  }

  /** Pourquoi Nova n'a pas transcrit, en clair (montré par la dictée). */
  fun refusal(code: Int): String = when (code) {
    401, 403 -> "appareil à appairer de nouveau"
    503 -> "la transcription n'est pas installée sur la machine maison"
    in 500..599 -> "Nova ne répond pas"
    else -> "erreur $code"
  }

  /**
   * Texte de `pcm` (16 bits, 16 kHz, mono) par la machine maison (/api/voice/stt). `totalMs` : durée maximale, envoi
   * compris (un envoi n'a pas de limite à lui, et peut traîner sur un réseau lent).
   */
  fun transcribe(context: Context, pcm: ByteArray, connectMs: Int = 15000, totalMs: Long? = null): String {
    val boundary = "nova" + System.nanoTime()
    val c = open(context, "backend/api/voice/stt", 60000, connectMs)
    val limit = totalMs?.let { ms -> Timer("nova-voix", true).also { it.schedule(timerTask { c.disconnect() }, ms) } }
    try {
      c.requestMethod = "POST"
      c.doOutput = true
      c.setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
      c.outputStream.use { out ->
        out.write("--$boundary\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"parole.wav\"\r\n".toByteArray())
        out.write("Content-Type: audio/wav\r\n\r\n".toByteArray())
        out.write(Wav.encode(pcm, RATE))
        out.write("\r\n--$boundary--\r\n".toByteArray())
      }
      val code = c.responseCode
      val body = (if (code < 400) c.inputStream else c.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
      if (code != 200) throw IllegalStateException(refusal(code))
      return JSONObject(body).optString("text").trim()
    } finally {
      limit?.cancel()
      c.disconnect()
    }
  }
}
