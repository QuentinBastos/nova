package com.nova.studio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class NovaWidgetTest {
  private val copy =
    """{"server": "https://nova.example:8430/", "at": 42, "items": [{"title": "Payer le loyer", "when": "en retard"},
      {"title": " ", "when": "x"}, {"id": 3, "title": "Appeler le garage", "when": ""}]}"""

  @Test
  fun copieDuNovaEnregistre() {
    val (at, items) = NovaTodayWidget.parse(copy, "https://nova.example:8430/\n")!!
    assertEquals(42L, at)
    assertEquals(listOf("Payer le loyer" to "en retard", "Appeler le garage" to ""), items)
  }

  @Test
  fun copieDUnAutreNovaIgnoree() {
    assertNull(NovaTodayWidget.parse(copy, "https://autre.example:8430/"))
    assertNull(NovaTodayWidget.parse(copy, "https://nova.example/"))
    assertNull(NovaTodayWidget.parse("""{"at": 1, "items": []}""", "https://nova.example:8430/"))
    assertNull(NovaTodayWidget.parse("pas du json", "https://nova.example:8430/"))
  }

  @Test
  fun tacheCocheeHorsConnexionRetireeDuWidget() {
    val offline = """{"server": "https://nova.example:8430/", "changes": [{"kind": "done", "id": "a", "todo": 3,
      "title": "Appeler le garage"}, {"kind": "add", "id": "b", "title": "Nouvelle"}]}"""
    assertEquals(setOf(3L), NovaTodayWidget.doneOffline(offline, "https://nova.example:8430/"))
    assertEquals(emptySet<Long>(), NovaTodayWidget.doneOffline(offline, "https://autre.example:8430/"))
    assertEquals(emptySet<Long>(), NovaTodayWidget.doneOffline("pas du json", "https://nova.example:8430/"))
    val (_, items) = NovaTodayWidget.parse(copy, "https://nova.example:8430/", offline)!!
    assertEquals(listOf("Payer le loyer" to "en retard"), items)
  }

  @Test
  fun faitDepuisUneNotificationRetireLaTache() {
    val updated = NovaTodayWidget.withoutTodo(copy, 3)!!
    val (at, items) = NovaTodayWidget.parse(updated, "https://nova.example:8430/")!!
    assertEquals(42L, at)
    assertEquals(listOf("Payer le loyer" to "en retard"), items)
    assertNull(NovaTodayWidget.withoutTodo(copy, 99))        // absente : rien à réécrire
    assertNull(NovaTodayWidget.withoutTodo("pas du json", 3))
  }
}
