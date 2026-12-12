package com.nova.studio

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.Intent
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService

/**
 * Tuile des réglages rapides « Parler à Nova » : ouvre l'appli sur une nouvelle conversation, dictée lancée
 * (/?new=chat&voice=1, NovaStudio.tsx), comme le raccourci de l'icône du même nom. Par ShortcutActivity, l'appli
 * déjà ouverte n'est pas recréée, mais la page de Nova se recharge sur cette adresse : un message en cours d'écriture
 * y est perdu. Téléphone verrouillé : Android demande d'abord de le déverrouiller.
 */
class NovaTileService : TileService() {
  override fun onStartListening() {
    // Une tuile d'action, pas un interrupteur : toujours « inactive », jamais grisée.
    qsTile?.apply {
      state = Tile.STATE_INACTIVE
      updateTile()
    }
  }

  override fun onClick() {
    if (isLocked) unlockAndRun { open() } else open()
  }

  @SuppressLint("StartActivityAndCollapseDeprecated")
  private fun open() {
    val intent = Intent(this, ShortcutActivity::class.java)
      .putExtra(NovaPush.EXTRA_URL, URL)
      .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
      // Android 14 et plus : seulement par PendingIntent (l'Intent seul y est refusé).
      startActivityAndCollapse(
        PendingIntent.getActivity(this, 0x701CE, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
      )
    } else {
      @Suppress("DEPRECATION")
      startActivityAndCollapse(intent)
    }
  }

  companion object {
    const val URL = "/?new=chat&voice=1"
  }
}
