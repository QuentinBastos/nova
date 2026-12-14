package com.nova.studio

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NovaPushTest {
  @Test
  fun chaqueTypeConnuASonCanal() {
    for (kind in listOf("reminder", "session", "ticket")) assertEquals(kind, NovaPush.channelFor(kind))
  }

  @Test
  fun typeInconnuOuAbsentVaDansAutres() {
    assertEquals(NovaPush.CHANNEL, NovaPush.channelFor(""))
    assertEquals(NovaPush.CHANNEL, NovaPush.channelFor("digest"))
    assertEquals(NovaPush.CHANNEL, NovaPush.channelFor("Reminder"))
    assertEquals(NovaPush.CHANNEL, NovaPush.channelOf(JSONObject().put("title", "Nova")))
    assertEquals("ticket", NovaPush.channelOf(JSONObject().put("kind", "ticket")))
  }

  @Test
  fun lesCanauxSontDistinctsEtAutresEnDernier() {
    val ids = NovaPush.CHANNELS.map { it.first }
    assertEquals(ids.size, ids.toSet().size)
    assertEquals(NovaPush.CHANNEL, ids.last())
  }

  @Test
  fun adresseDeNovaTermineeParUnSlash() {
    assertEquals("https://nova.exemple:8430/", NovaPush.withSlash("https://nova.exemple:8430"))
    assertEquals("https://nova.exemple:8430/", NovaPush.withSlash("https://nova.exemple:8430/"))
  }

  @Test
  fun seulementHttpEtHttpsCommeAdresseDeNova() {
    assertTrue(NovaPush.isServerAddress("https://nova.exemple:8430"))
    assertTrue(NovaPush.isServerAddress("http://127.0.0.1:3000/"))
    assertFalse(NovaPush.isServerAddress(""))
    assertFalse(NovaPush.isServerAddress("file:///data/local/tmp"))
    assertFalse(NovaPush.isServerAddress("javascript:alert(1)"))
    assertFalse(NovaPush.isServerAddress("tauri://localhost"))
  }

  @Test
  fun seulementUnCheminDeNovaPourUnRaccourci() {
    assertTrue(NovaPush.isAppPath("/"))
    assertTrue(NovaPush.isAppPath("/todo?add=1"))
    assertFalse(NovaPush.isAppPath("//exemple.fr/piege"))
    assertFalse(NovaPush.isAppPath("https://exemple.fr/"))
    assertFalse(NovaPush.isAppPath("todo"))
    assertFalse(NovaPush.isAppPath(""))
  }

  @Test
  fun uneAutreAppliNeLancePasLaDictee() {
    assertEquals("/?new=chat", NovaPush.withoutVoice("/?new=chat&voice=1"))
    assertEquals("/?new=chat", NovaPush.withoutVoice("/?voice=1&new=chat"))
    assertEquals("/", NovaPush.withoutVoice("/?voice=1"))
    assertEquals("/?new=chat#haut", NovaPush.withoutVoice("/?new=chat&voic%65=1#haut"))
    assertEquals("/?new=chat", NovaPush.withoutVoice("/?new=chat&voice&voice=0"))
    // Tabulations, sauts de ligne et contrôles aux bouts : retirés par l'analyse d'adresse, donc ici aussi.
    assertEquals("/?new=chat", NovaPush.withoutVoice("/?new=chat&vo\tice=1"))
    assertEquals("/?new=chat", NovaPush.withoutVoice("/?new=chat&voi\nce=1"))
    assertEquals("/?new=chat", NovaPush.withoutVoice("/?new=chat&voice\r=1"))
    assertEquals("/?new=chat", NovaPush.withoutVoice("/?new=chat&voice=1 \u0000"))
    assertEquals("/?new=chat", NovaPush.withoutVoice("\u0001 /?new=chat&voice "))
    // Sans « voice » : le lien reste tel quel (notifications, partages).
    for (url in listOf("/?ticket=12", "/todo", "/?new=chat&voices=1", "/share?text=a%26voice%3D1", "/#?voice=1")) {
      assertEquals(url, NovaPush.withoutVoice(url))
    }
  }

  @Test
  fun nouveauJetonRenvoyeCommeLeStudio() {
    val body = JSONObject(NovaPush.nativeBody("jeton", "cle", "nova-test", "Appli Nova Studio (Pixel)", "install-1"))
    assertEquals("fcm", body.getString("mode"))
    assertEquals("jeton", body.getString("token"))
    assertEquals("cle", body.getString("key"))
    assertEquals("nova-test", body.getString("project"))
    assertEquals("Appli Nova Studio (Pixel)", body.getString("label"))
    assertEquals("install-1", body.getString("install"))
  }

  @Test
  fun nomDeLAbonnementCommeLeStudio() {
    assertEquals("Appli Nova Studio (Google Pixel 8)", NovaPush.subscriptionLabel("Google Pixel 8"))
    assertEquals("Appli Nova Studio", NovaPush.subscriptionLabel(""))
    assertEquals(60, NovaPush.subscriptionLabel("x".repeat(100)).length)
  }
}
