package com.nova.studio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Conversation vocale de l'appli : mêmes cas que le Studio (tests/test_silence_voix.py) pour la fin de phrase. */
class TalkLogicTest {
  /** Durée (ms) au bout de laquelle SilenceWatch rend autre chose que LISTENING, et quoi. */
  private fun run(levels: List<Double>): Pair<Verdict, Int> {
    val w = SilenceWatch()
    levels.forEachIndexed { i, level ->
      val v = w.feed(level)
      if (v != Verdict.LISTENING) return v to (i + 1) * SilenceWatch.STEP_MS
    }
    return Verdict.LISTENING to levels.size * SilenceWatch.STEP_MS
  }

  private fun repeat(level: Double, ms: Int) = List(ms / SilenceWatch.STEP_MS) { level }

  @Test
  fun phraseDansLeCalmePuisSilence() {
    val (v, at) = run(repeat(0.005, 1000) + repeat(0.2, 1500) + repeat(0.005, 3000))
    assertEquals(Verdict.DONE, v)
    assertEquals(3800, at)                       // 1 s de calme, 1,5 s de parole, 1,3 s de silence
  }

  @Test
  fun rienDitEnSeptSecondes() {
    assertEquals(Verdict.NOTHING to 7000, run(repeat(0.004, 10000)))
  }

  @Test
  fun rueBruyanteNestPasDeLaParole() {
    // Bruit régulier assez fort : le bruit de fond suit, rien n'est pris pour de la parole.
    assertEquals(Verdict.NOTHING to 7000, run(repeat(0.06, 10000)))
  }

  @Test
  fun ouiDitAussitotNestPasPerdu() {
    val (v, _) = run(repeat(0.3, 500) + repeat(0.004, 3000))
    assertEquals(Verdict.DONE, v)
  }

  @Test
  fun texteALire() {
    assertEquals("Titre Voir la page.", TalkText.speakable("## Titre\n**Voir** [la page](https://x.fr).\n```\ncode\n```"))
    val long = "Phrase courte. " + "mot ".repeat(300)
    val cut = TalkText.speakable(long)
    assertTrue(cut.startsWith("Phrase courte. mot") && cut.endsWith("…") && cut.length <= 701)
  }

  @Test
  fun commeSiriSeuleUneQuestionRelanceLEcoute() {
    assertTrue(TalkText.expectsAnswer("Je le mets à quelle heure ?"))
    assertTrue(TalkText.expectsAnswer("Tu veux **Ham** ou **Milabo** ? »"))
    assertFalse(TalkText.expectsAnswer("C'est fait, rappel à 18 heures."))
    assertFalse(TalkText.expectsAnswer("Est-ce utile ? Je l'ai noté."))
  }

  @Test
  fun reponseDuFlux() {
    val s = ReplyStream()
    listOf(
      "data: {\"type\": \"conversation\", \"conversation_id\": \"c1\"}",
      ": keepalive",
      "data: {\"type\": \"token\", \"text\": \"Je \"}",
      "data: {\"type\": \"reply_reset\"}",
      "data: {\"type\": \"token\", \"text\": \"C'est \"}",
      "data: {\"type\": \"token\", \"text\": \"TAIDADA.\"}",
      "data: pas du json",
      "data: {\"type\": \"done\", \"conversation_id\": \"c1\"}",
    ).forEach(s::line)
    assertEquals("C'est TAIDADA.", s.reply())
    assertEquals("c1", s.conversationId)
    assertTrue(s.finished)
    assertNull(s.error)
    val e = ReplyStream()
    e.line("data: {\"type\": \"error\", \"text\": \"la réponse a échoué\"}")
    assertEquals("la réponse a échoué", e.error)
  }

  @Test
  fun fichierWav() {
    val wav = Wav.encode(ByteArray(3200), 16000)
    assertEquals(44 + 3200, wav.size)
    assertEquals("RIFF", String(wav, 0, 4))
    assertEquals("WAVE", String(wav, 8, 4))
    assertEquals(16000, (wav[24].toInt() and 0xff) or ((wav[25].toInt() and 0xff) shl 8))
  }
}
