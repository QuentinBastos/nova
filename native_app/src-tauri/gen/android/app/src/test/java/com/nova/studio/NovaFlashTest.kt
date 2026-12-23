package com.nova.studio

import com.nova.studio.NovaFlashFiles.Outcome
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException
import java.io.InputStream

class NovaFlashTest {
  @get:Rule val folder = TemporaryFolder()
  private val id = "20261223-0700"
  private val audio = ByteArray(200_000) { (it % 251).toByte() }

  @Test
  fun leBulletinSeLitDansLeLienDeSaNotification() {
    assertEquals(id, NovaFlash.idFromUrl("/?flash=$id"))
    assertEquals(id, NovaFlash.idFromUrl("/?view=today&flash=$id"))
    assertEquals(id, NovaFlash.idFromUrl("/?flash=$id&x=1#bas"))
  }

  @Test
  fun lesAutresNotificationsNOntPasDeBoutonEcouter() {
    for (url in listOf("", "/", "/?view=today", "/?flash=new", "/?flash=", "/?flash=../../etc", "/?flash=${id}0",
      "/?noflash=$id", "/#?flash=$id", "https://exemple.fr/?flash=$id")) assertNull(url, NovaFlash.idFromUrl(url))
  }

  @Test
  fun laDateSeLitDansLIdentifiant() {
    assertEquals("mercredi 23 décembre, 7 h 00", NovaFlash.spoken(id))
    assertEquals("", NovaFlash.spoken("20261399-9999"))
    assertEquals("", NovaFlash.spoken("new"))
  }

  @Test
  fun unFlashTelechargeEstGardeEntier() {
    val dir = File(folder.root, "flash")
    assertNull(NovaFlashFiles.saved(dir, id))
    assertTrue(NovaFlashFiles.save(dir, id, audio.inputStream(), audio.size.toLong()))
    assertTrue(audio.contentEquals(NovaFlashFiles.saved(dir, id)!!.readBytes()))
    assertEquals(listOf("$id.audio"), dir.list()!!.toList())
  }

  @Test
  fun unTelechargementCoupeNeLaisseRien() {
    val dir = folder.root
    assertFalse(NovaFlashFiles.save(dir, id, audio.inputStream(), audio.size + 1L))
    assertFalse(NovaFlashFiles.save(dir, id, ByteArray(0).inputStream(), -1))
    val broken = object : InputStream() {
      private var left = 1000
      override fun read(): Int = if (left-- > 0) 1 else throw IOException("réseau perdu")
    }
    assertFalse(NovaFlashFiles.save(dir, id, broken, -1))
    assertNull(NovaFlashFiles.saved(dir, id))
    assertEquals(0, dir.list()!!.size)
  }

  @Test
  fun seulsLesDeuxDerniersSontGardes() {
    val dir = folder.root
    for (day in listOf("20261221-0700", "20261223-0700", "20261222-0700"))
      assertTrue(NovaFlashFiles.save(dir, day, audio.inputStream(), -1))
    assertNull(NovaFlashFiles.saved(dir, "20261221-0700"))
    assertNotNull(NovaFlashFiles.saved(dir, "20261222-0700"))
    assertNotNull(NovaFlashFiles.saved(dir, "20261223-0700"))
  }

  @Test
  fun unIdentifiantInventeNeSortPasDuDossier() {
    assertFalse(NovaFlashFiles.save(folder.root, "../$id", audio.inputStream(), -1))
    assertNull(NovaFlashFiles.saved(folder.root, "../$id"))
  }

  @Test
  fun onInsisteSeulementQuandCaPeutMarcher() {
    assertEquals(Outcome.SAVED, NovaFlashFiles.outcome(200, true, true))
    assertEquals(Outcome.RETRY, NovaFlashFiles.outcome(200, true, false))
    assertEquals(Outcome.RETRY, NovaFlashFiles.outcome(200, false, false))   // page d'un relais, pas du son
    assertEquals(Outcome.RETRY, NovaFlashFiles.outcome(502, false, false))
    assertEquals(Outcome.GONE, NovaFlashFiles.outcome(404, false, false))
    assertEquals(Outcome.GONE, NovaFlashFiles.outcome(401, false, false))
  }
}
