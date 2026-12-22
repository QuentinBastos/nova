package com.nova.studio

import org.json.JSONObject
import java.io.ByteArrayOutputStream
import kotlin.math.max
import kotlin.math.sqrt

/**
 * Conversation vocale de l'appli (NovaTalkService.kt), sans Android : fin de phrase, texte à lire, réponse reçue de
 * Nova, fichier WAV. Testé sur l'ordinateur (src/test, TalkLogicTest.kt).
 */

/** Où en est la phrase : on écoute encore, elle est finie, ou rien n'a été dit. */
enum class Verdict { LISTENING, DONE, NOTHING }

/**
 * Fin de phrase, la même règle que le Studio (silence.ts) : volume par tranches de 100 ms. Parole : une tranche plus
 * forte que le bruit de fond (le plus bas des deux dernières secondes, jamais mesuré une fois pour toutes : on parle
 * souvent dès que le micro s'ouvre ; la première seconde n'est comptée qu'une fois ce bruit connu). Fin : 1,3 s de
 * silence après au moins 0,3 s de parole. Rien dit en 7 s : abandon.
 */
class SilenceWatch {
  private val recent = ArrayDeque<Double>()
  private var spokenMs = 0
  private var quietMs = 0
  private var elapsedMs = 0

  fun feed(rms: Double): Verdict {
    elapsedMs += STEP_MS
    recent.addLast(rms)
    if (recent.size > WINDOW) recent.removeFirst()
    if (recent.size < WINDOW / 2) return Verdict.LISTENING
    val threshold = max(MIN_LEVEL, (recent.minOrNull() ?: 0.0) * 2.5)
    if (recent.size == WINDOW / 2 && elapsedMs == (WINDOW / 2) * STEP_MS) {
      for (level in recent) {
        if (level > threshold) {
          spokenMs += STEP_MS
          quietMs = 0
        } else {
          quietMs += STEP_MS
        }
      }
    } else if (rms > threshold) {
      spokenMs += STEP_MS
      quietMs = 0
    } else {
      quietMs += STEP_MS
    }
    if (spokenMs >= SPEECH_MS && quietMs >= END_SILENCE_MS) return Verdict.DONE
    if (spokenMs < SPEECH_MS && elapsedMs >= GIVE_UP_MS) return Verdict.NOTHING
    return Verdict.LISTENING
  }

  companion object {
    const val STEP_MS = 100
    private const val WINDOW = 20
    private const val MIN_LEVEL = 0.02
    private const val SPEECH_MS = 300
    private const val END_SILENCE_MS = 1300
    private const val GIVE_UP_MS = 7000

    /** Volume RMS (0 à 1) d'une tranche d'échantillons 16 bits. */
    fun rms(samples: ShortArray, count: Int = samples.size): Double {
      if (count <= 0) return 0.0
      var sum = 0.0
      for (i in 0 until count) {
        val v = samples[i] / 32768.0
        sum += v * v
      }
      return sqrt(sum / count)
    }
  }
}

object TalkText {
  private const val MAX_CHARS = 700

  /** Texte à lire, comme speakable() du Studio : sans Markdown, blocs de code ni adresses, coupé à une phrase. */
  fun speakable(markdown: String): String {
    var t = markdown
      .replace(Regex("```[\\s\\S]*?```"), " ")
      .replace(Regex("`([^`]*)`"), "$1")
      .replace(Regex("!\\[[^\\]]*\\]\\([^)]*\\)"), " ")
      .replace(Regex("\\[([^\\]]*)\\]\\([^)]*\\)"), "$1")
      .replace(Regex("https?://\\S+"), " ")
      .replace(Regex("(?m)^\\s{0,3}(#{1,6}|[-*+]|\\d+[.)])\\s+"), "")
      .replace(Regex("[*_~>|]"), "")
      .replace(Regex("\\s+"), " ")
      .trim()
    if (t.length > MAX_CHARS) {
      val cut = t.substring(0, MAX_CHARS)
      val end = maxOf(cut.lastIndexOf(". "), cut.lastIndexOf("! "), cut.lastIndexOf("? "))
      t = if (end > MAX_CHARS / 3) cut.substring(0, end + 1) else cut.substring(0, cut.lastIndexOf(' ').coerceAtLeast(0)) + "…"
    }
    return t
  }

  /** La réponse finit par une question : on réécoute ; sinon la conversation se coupe, comme Siri. */
  fun expectsAnswer(text: String): Boolean = Regex("\\?[\\s»\"”')\\]]*$").containsMatchIn(speakable(text))
}

/**
 * Réponse de Nova lue au fil du flux du chat (POST /api/chat, lignes « data: {...} ») : morceaux de texte (token),
 * texte remplacé (reply_set) ou effacé (reply_reset), conversation (pour la suite), fin (done) ou erreur.
 */
class ReplyStream {
  private val text = StringBuilder()
  var conversationId: String? = null
    private set
  var error: String? = null
    private set
  var finished = false
    private set

  fun line(raw: String) {
    if (!raw.startsWith("data:")) return
    val ev = try {
      JSONObject(raw.removePrefix("data:").trim())
    } catch (_: Exception) {
      return
    }
    when (ev.optString("type")) {
      "conversation" -> conversationId = ev.optString("conversation_id").ifEmpty { conversationId }
      "token" -> text.append(ev.optString("text"))
      "reply_set" -> {
        text.setLength(0)
        text.append(ev.optString("text"))
      }
      "reply_reset" -> text.setLength(0)
      "done" -> {
        finished = true
        conversationId = ev.optString("conversation_id").ifEmpty { conversationId }
      }
      "error" -> error = ev.optString("text").ifEmpty { "la réponse a échoué" }
      "cancelled" -> error = "réponse arrêtée"
    }
  }

  fun reply(): String = text.toString().trim()
}

object Wav {
  /** Échantillons 16 bits mono en fichier WAV, pour la transcription de Nova (/api/voice/stt). */
  fun encode(pcm: ByteArray, rate: Int): ByteArray {
    val out = ByteArrayOutputStream(44 + pcm.size)
    fun int(v: Int) = out.write(byteArrayOf(v.toByte(), (v shr 8).toByte(), (v shr 16).toByte(), (v shr 24).toByte()))
    fun short(v: Int) = out.write(byteArrayOf(v.toByte(), (v shr 8).toByte()))
    out.write("RIFF".toByteArray())
    int(36 + pcm.size)
    out.write("WAVEfmt ".toByteArray())
    int(16)
    short(1)
    short(1)
    int(rate)
    int(rate * 2)
    short(2)
    short(16)
    out.write("data".toByteArray())
    int(pcm.size)
    out.write(pcm)
    return out.toByteArray()
  }
}
