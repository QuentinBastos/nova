package com.nova.studio

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/**
 * « Parler à Nova » sans toucher le téléphone : appui long sur le bouton des écouteurs (commande vocale,
 * VOICE_COMMAND) ou geste de l'assistant (ASSIST, si Nova est choisie comme appli d'assistance dans les réglages
 * d'Android). Comme ShortcutActivity, elle pose le lien de la conversation vocale (NovaTileService.URL : le micro écoute,
 * le message part quand on se tait, la réponse est lue) et ramène MainActivity sans la recréer.
 *
 * Exportée (Android la lance pour ces deux gestes), donc une autre appli peut aussi l'ouvrir : elle ne fait rien de
 * plus que la tuile, et le micro ne s'ouvre qu'avec Nova au premier plan, voyant d'Android allumé.
 */
class VoiceActivity : Activity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    if (intent?.action == Intent.ACTION_VOICE_COMMAND || intent?.action == Intent.ACTION_ASSIST) {
      NovaPush.pendingUrl = NovaTileService.URL
      startActivity(
        Intent(this, MainActivity::class.java)
          .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
      )
    }
    finish()
  }
}
