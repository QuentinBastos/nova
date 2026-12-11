package com.nova.studio

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.view.View
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

class MainActivity : TauriActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    // Barres système transparentes à icônes claires : Nova est sur fond noir.
    enableEdgeToEdge(
      statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
      navigationBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
    )
    super.onCreate(savedInstanceState)
    // Android 15 et plus dessinent l'appli sous les barres système : la page de Nova tient entre la barre
    // d'état, la barre de navigation et le clavier (le champ de saisie reste visible pendant la frappe).
    val content = findViewById<View>(android.R.id.content)
    ViewCompat.setOnApplyWindowInsetsListener(content) { view, insets ->
      val edges = insets.getInsets(
        WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or
          WindowInsetsCompat.Type.ime()
      )
      view.setPadding(edges.left, edges.top, edges.right, edges.bottom)
      WindowInsetsCompat.CONSUMED
    }
    // Lancée par une notification : son lien. Pas quand Android recrée l'activité (processus tué puis rouvert
    // depuis les applis récentes, changement de configuration) : l'intent d'origine y revient, déjà traité.
    val fromHistory = (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0
    if (savedInstanceState == null && !fromHistory) rememberUrl(intent)
    intent.removeExtra(NovaPush.EXTRA_URL)
  }

  // Notification touchée, appli déjà ouverte : son lien est repris au retour au premier plan (src/push.rs).
  override fun onNewIntent(intent: Intent) {
    super.onNewIntent(intent)
    rememberUrl(intent)
    intent.removeExtra(NovaPush.EXTRA_URL)
  }

  private fun rememberUrl(intent: Intent?) {
    intent?.getStringExtra(NovaPush.EXTRA_URL)?.let { NovaPush.pendingUrl = it }
  }
}
