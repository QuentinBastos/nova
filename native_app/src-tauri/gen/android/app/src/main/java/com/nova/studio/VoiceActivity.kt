package com.nova.studio

import android.app.Activity
import android.app.KeyguardManager
import android.content.Intent
import android.os.Build
import android.os.Bundle

/**
 * « Parler à Nova » sans toucher le téléphone : appui long sur le bouton des écouteurs (commande vocale,
 * VOICE_COMMAND) ou geste de l'assistant (ASSIST, si Nova est choisie comme appli d'assistance dans les réglages
 * d'Android). La conversation est menée par l'appli elle-même (NovaTalkService) : elle marche écran verrouillé,
 * téléphone dans la poche. Un nouvel appui long pendant la conversation l'arrête.
 *
 * Écran verrouillé, seulement avec des écouteurs branchés (c'est bien la personne qui les porte qui parle) : sans
 * eux, comme sans micro autorisé, l'appli s'ouvre sur la conversation vocale de la page, après déverrouillage.
 * Montrée par-dessus l'écran verrouillé le temps de lancer le service (Android n'ouvre le micro qu'à une appli au
 * premier plan), elle se ferme aussitôt.
 *
 * Exportée (Android la lance pour ces deux gestes) : une autre appli peut aussi l'ouvrir, avec les mêmes limites.
 */
class VoiceActivity : Activity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    if (intent?.action == Intent.ACTION_VOICE_COMMAND || intent?.action == Intent.ACTION_ASSIST) {
      val locked = (getSystemService(KEYGUARD_SERVICE) as KeyguardManager).isKeyguardLocked
      if (NovaTalkService.ready(this) && (!locked || NovaTalkService.headsetConnected(this))) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) setShowWhenLocked(true)
        NovaTalkService.toggle(this)
      } else {
        NovaPush.pendingUrl = NovaTileService.URL
        startActivity(
          Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        )
      }
    }
    finish()
  }
}
