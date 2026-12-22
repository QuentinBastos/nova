package com.nova.studio

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Préchauffage à la connexion des écouteurs : au plus une fois toutes les 10 minutes. */
class NovaHeadsetTest {
  @Test
  fun auPlusUneFoisToutesLesDixMinutes() {
    val now = 1_800_000_000_000L
    assertTrue(NovaHeadset.due(0, now))                                    // jamais fait
    assertFalse(NovaHeadset.due(now - 60_000, now))                        // il y a une minute
    assertTrue(NovaHeadset.due(now - NovaHeadset.MIN_GAP_MS, now))         // il y a dix minutes
  }
}
