package com.nova.studio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NovaPollTest {
  @Test
  fun cheminDeLaReleve() {
    assertEquals("backend/api/push/poll?after=42&install=abc", NovaPoll.path(42, "abc"))
  }

  @Test
  fun releveLitLesMessagesEtLaDerniereRecue() {
    val (messages, last) = NovaPoll.read(
      """{"messages": [{"title": "Un"}, 3, null, {"title": "Deux"}], "last": 17}""", 12
    )!!
    assertEquals(listOf("Un", "Deux"), messages.map { it.getString("title") })
    assertEquals(17L, last)
  }

  @Test
  fun sansDerniereRecueLeCurseurNeBougePas() {
    val (messages, last) = NovaPoll.read("""{"messages": []}""", 12)!!
    assertTrue(messages.isEmpty())
    assertEquals(12L, last)
  }

  @Test
  fun reponseIllisibleIgnoree() {
    assertNull(NovaPoll.read("", 12))
    assertNull(NovaPoll.read("<html>502</html>", 12))
    assertNull(NovaPoll.read("""{"last": 99}""", 12))
    assertNull(NovaPoll.read("""{"messages": "non", "last": 99}""", 12))
  }

  @Test
  fun rappelNonMisAJourDitPourquoi() {
    assertEquals("Payer le loyer : la tâche n'existe plus.", NovaActionReceiver.reminderFailure(404, "Payer le loyer"))
    assertTrue(NovaActionReceiver.reminderFailure(401, "X").contains("plus appairé"))
    assertEquals("La tâche : Nova est injoignable, réessaie depuis l'appli.",
      NovaActionReceiver.reminderFailure(null, ""))
    assertTrue(NovaActionReceiver.reminderFailure(500, "X").contains("injoignable"))
  }

  @Test
  fun reponseEnvoyeeSansNouvelEssai() {
    val (title, body, retry) = NovaActionReceiver.replyNotice(200, "oui")
    assertEquals("Réponse envoyée", title)
    assertEquals("oui", body)
    assertFalse(retry)
  }

  @Test
  fun refusDefinitifSansNouvelEssai() {
    for (code in listOf(401, 404)) {
      val (title, body, retry) = NovaActionReceiver.replyNotice(code, "oui")
      assertEquals("Réponse non envoyée", title)
      assertFalse(body.contains("Ta réponse"))
      assertFalse(retry)
    }
  }

  @Test
  fun echecPassagerGardeLeTexteEtRepondre() {
    for (code in listOf(409, 503, 500, null)) {
      val (title, body, retry) = NovaActionReceiver.replyNotice(code, "oui")
      assertEquals("Réponse non envoyée", title)
      assertTrue(body.endsWith("\nTa réponse : oui"))
      assertTrue(retry)
    }
  }

  @Test
  fun miseAJourDeNovaDiteCommeTelle() {
    val (_, body, _) = NovaActionReceiver.replyNotice(503, "oui")
    assertTrue(body.startsWith("Nova se met à jour"))
  }
}
