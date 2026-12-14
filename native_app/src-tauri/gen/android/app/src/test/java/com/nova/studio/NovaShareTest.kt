package com.nova.studio

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream

class NovaShareTest {
  @Test
  fun limitesDuPartage() {
    assertEquals(5, NovaShare.MAX_FILES)
    assertEquals(50L * 1024 * 1024, NovaShare.MAX_BYTES)
  }

  @Test
  fun rienANoterQuandToutPart() {
    assertTrue(NovaShare.notes(NovaShare.MAX_FILES, 0, 0).isEmpty())
  }

  @Test
  fun notesDeCeQuiNePartPas() {
    assertEquals(
      listOf("seuls les 5 premiers fichiers partent", "1 de plus de 50 Mo laissé(s) de côté", "2 illisible(s)"),
      NovaShare.notes(7, 1, 2)
    )
    assertEquals(listOf("2 illisible(s)"), NovaShare.notes(3, 0, 2))
  }

  @Test
  fun copieJusquALaLimite() {
    val data = ByteArray(200_000) { it.toByte() }
    val out = ByteArrayOutputStream()
    NovaShare.copyAtMost(ByteArrayInputStream(data), out, data.size.toLong())
    assertArrayEquals(data, out.toByteArray())
  }

  @Test(expected = IllegalStateException::class)
  fun copieArreteeAuDelaDeLaLimite() {
    NovaShare.copyAtMost(ByteArrayInputStream(ByteArray(200_001)), ByteArrayOutputStream(), 200_000)
  }

  @Test
  fun nomDOrigineRetrouveApresLaCopie() {
    for (name in listOf("photo.jpg", "compte-rendu-v2.pdf", "-.txt", "")) {
      assertEquals(name, NovaShare.originalName(NovaShare.copyName(1700000000000, 3, name)))
    }
    assertEquals("a_b_c.png", NovaShare.originalName(NovaShare.copyName(1, 0, "a/b/c.png")))
    assertEquals("sanstiret", NovaShare.originalName("sanstiret"))
  }

  @Test
  fun nomDuFormulaireSansGuillemetNiRetourALaLigne() {
    assertEquals("mon 'rapport'  final .pdf", NovaShare.formName("mon \"rapport\"\r\nfinal\n.pdf"))
  }

  @Test
  fun pageDePartage() {
    assertEquals("/share?files=a1,b2", NovaShare.sharePath(listOf("a1", "b2"), " "))
    assertEquals("/share?files=a1&title=Re%C3%A7u+%26+lu", NovaShare.sharePath(listOf("a1"), "Reçu & lu"))
    assertEquals("/share?files=a1&title=" + "x".repeat(300), NovaShare.sharePath(listOf("a1"), "x".repeat(400)))
  }

  @Test
  fun ceQuiNEstPasPartiEstNomme() {
    assertNull(NovaShare.notSentNote(emptyList(), emptyList()))
    assertEquals("Pas envoyé à Nova : Nova injoignable pour a.pdf, b.jpg.",
      NovaShare.notSentNote(listOf("a.pdf", "b.jpg"), emptyList()))
    assertEquals("Pas envoyé à Nova : Nova injoignable pour a.pdf ; refusé par Nova : c.exe.",
      NovaShare.notSentNote(listOf("a.pdf"), listOf("c.exe")))
  }

  @Test
  fun nouvelEssaiTantQuUnFichierNAPasEuDeReponse() {
    assertTrue(NovaShare.shouldRetry(1, 0))
    assertTrue(NovaShare.shouldRetry(2, 2))
    assertFalse(NovaShare.shouldRetry(1, 3))   // réessayé 3 fois : on s'arrête
    assertFalse(NovaShare.shouldRetry(0, 0))   // tout est parti (ou refusé) : pas d'essai de plus
  }
}
