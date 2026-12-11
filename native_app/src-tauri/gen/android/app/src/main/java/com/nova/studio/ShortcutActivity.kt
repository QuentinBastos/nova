package com.nova.studio

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/**
 * Raccourcis de l'icône (res/xml/shortcuts.xml). Android lance un raccourci en vidant la tâche de son activité :
 * visant MainActivity, il la recréerait (appel vocal coupé, message en cours perdu). Cette activité invisible, dans
 * sa propre tâche, passe le lien à MainActivity comme une notification touchée (onNewIntent), puis se ferme.
 */
class ShortcutActivity : Activity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    val url = intent.getStringExtra(NovaPush.EXTRA_URL)
    if (url != null && url.startsWith("/") && !url.startsWith("//")) {
      startActivity(
        Intent(this, MainActivity::class.java)
          .putExtra(NovaPush.EXTRA_URL, url)
          .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
      )
    }
    finish()
  }
}
