package com.nova.studio

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/**
 * Raccourcis de l'icône (res/xml/shortcuts.xml). Android lance un raccourci en vidant la tâche de son activité :
 * visant MainActivity, il la recréerait (vue web comprise). Cette activité invisible, dans sa propre tâche, pose le
 * lien comme une notification touchée, ramène MainActivity, puis se ferme : l'appli ouverte reste en place et ouvre
 * la page du lien (src/push.rs, open_pending), qui se charge comme toute autre page de Nova.
 *
 * Non exportée, elle n'est lancée que par l'appli (tuile, raccourcis, widget) : son lien garde « voice=1 » (dictée
 * lancée). Elle le pose donc elle-même, dans le même processus, au lieu de le passer à MainActivity, qui retire
 * « voice » des liens venus d'autres applis.
 */
class ShortcutActivity : Activity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    val url = intent.getStringExtra(NovaPush.EXTRA_URL)
    if (url != null && NovaPush.isAppPath(url)) {
      NovaPush.pendingUrl = url
      startActivity(
        Intent(this, MainActivity::class.java)
          .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
      )
    }
    finish()
  }
}
