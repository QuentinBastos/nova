package com.nova.studio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class DictateLogicTest {
  @Test
  fun phrasesProvisoiresPuisDefinitives() {
    val t = DictateText()
    t.partial("rappelle")
    t.partial("rappelle-moi demain")
    assertEquals("rappelle-moi demain", t.text)
    t.partial("  ")                                        // un blanc n'efface rien
    assertEquals("rappelle-moi demain", t.text)
    t.final("Rappelle-moi demain matin.")
    t.partial("et ajoute")
    assertEquals("Rappelle-moi demain matin. et ajoute", t.text)
    t.settle()                                             // coupé avant la version définitive : gardé
    t.partial("du lait")
    assertEquals("Rappelle-moi demain matin. et ajoute du lait", t.text)
  }

  @Test
  fun ponctuationDevineePasMontreeAvantLaFin() {
    val t = DictateText()
    t.partial("Tu peux ?")
    assertEquals("Tu peux", t.text)
    t.partial("Tu peux me rappeler\u00a0?")
    assertEquals("Tu peux me rappeler", t.text)
    t.partial(" .")                                        // rien que de la ponctuation : un blanc
    assertEquals("Tu peux me rappeler", t.text)
    t.final("Tu peux me rappeler\u00a0?")
    assertEquals("Tu peux me rappeler\u00a0?", t.text)
  }

  @Test
  fun toutRedonneDepuisLeDebutPasEcritDeuxFois() {
    val t = DictateText()
    t.final("Rappelle-moi demain matin.")
    t.partial("Rappelle-moi demain matin. Et ajoute du lait")
    assertEquals("Rappelle-moi demain matin. Et ajoute du lait", t.text)
    t.final("Rappelle-moi demain matin. Et ajoute du lait.")
    assertEquals("Rappelle-moi demain matin. Et ajoute du lait.", t.text)
    val court = DictateText()
    court.final("Oui.")
    court.final("Oui. Bien sûr.")                          // trop court pour conclure : dit deux fois
    assertEquals("Oui. Oui. Bien sûr.", court.text)
  }

  @Test
  fun relanceApresUnBlancPasEnBoucle() {
    val r = DictateRetry()
    assertTrue(r.again(heard = true, lastedMs = 500))
    assertTrue(r.again(heard = false, lastedMs = 6000))
    assertTrue(r.again(heard = false, lastedMs = 100))
    assertFalse(r.again(heard = false, lastedMs = 100))
  }

  @Test
  fun texteReluOuCeluiDuTelephone() {
    assertEquals(DictateEnd("Bonjour Nova.", true, ""), DictateEnd.of("bonjour nova", " Bonjour Nova. ", ""))
    assertEquals(DictateEnd("bonjour nova", false, "Nova injoignable"), DictateEnd.of("bonjour nova", null, "Nova injoignable"))
    assertEquals(DictateEnd("", true, ""), DictateEnd.of("", "", ""))
    assertEquals("bonjour", DictateEnd.of("bonjour", "", "").text)
    assertFalse(DictateEnd.of("bonjour", "", "").sure)
  }

  @Test
  fun telephoneSourd() {
    assertTrue(DictateEnd.deaf("", "Rappelle-moi demain matin", 5000))
    assertFalse(DictateEnd.deaf("", "Rappelle-moi demain matin", 1500))   // relu avant son premier mot
    assertFalse(DictateEnd.deaf("", "Merci.", 5000))                      // un bruit pris pour un mot
    assertFalse(DictateEnd.deaf("rappelle", "Rappelle-moi demain matin", 5000))
    assertFalse(DictateEnd.deaf("", null, 5000))
  }

  @Test
  fun unEchecPassagerNeCoupePasLaDicteeDuTelephone() {
    val h = DictateHealth()
    h.note(failed = true, wrote = false)
    assertFalse(h.broken)
    h.note(failed = false, wrote = true)                   // elle remarche : on repart de zéro
    h.note(failed = true, wrote = false)
    assertFalse(h.broken)
    h.note(failed = false, wrote = false)                  // rien dit : ne prouve rien
    h.note(failed = true, wrote = false)
    assertTrue(h.broken)
  }

  @Test
  fun refusDeNovaEnClair() {
    assertEquals("Nova ne répond pas", NovaVoice.refusal(500))
    assertEquals("Nova ne répond pas", NovaVoice.refusal(502))
    assertTrue(NovaVoice.refusal(503).contains("pas installée"))
    assertTrue(NovaVoice.refusal(401).contains("appairer"))
  }

  @Test
  fun evenementSansInjection() {
    val js = DictatePage.event("dictate-text", "abc", mapOf("text" to "l'ami \"dit\" ');alert(1)//\n"))
    assertTrue(js.startsWith("window.dispatchEvent(new CustomEvent('nova-shell', { detail: {"))
    val json = org.json.JSONObject(js.substringAfter("detail: ").removeSuffix(" }))"))
    assertEquals("l'ami \"dit\" ');alert(1)//\n", json.getString("text"))
    assertEquals("dictate-text", json.getString("action"))
    assertFalse(js.contains("\n"))
    assertEquals("window.__novaDictation === \"abc\"", DictatePage.waiting("abc"))
  }
}
