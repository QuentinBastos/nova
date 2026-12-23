package com.nova.studio

import android.content.Intent
import android.graphics.Color
import android.net.Uri
import androidx.core.content.IntentCompat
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
    // Lancée par une notification ou un partage : sa page. Pas quand Android recrée l'activité (processus tué puis rouvert
    // depuis les applis récentes, changement de configuration) : l'intent d'origine y revient, déjà traité.
    val fromHistory = (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0
    if (savedInstanceState == null && !fromHistory) rememberUrl(intent)
    forget(intent)
  }

  // Conversation vocale (bouton des écouteurs, tuile « Parler à Nova ») : la réponse est lue sans toucher l'écran.
  // La vue web n'ouvre que les pages de Nova.
  override fun onWebViewCreate(webView: android.webkit.WebView) {
    super.onWebViewCreate(webView)
    webView.settings.mediaPlaybackRequiresUserGesture = false
  }

  override fun onResume() {
    super.onResume()
    NovaDictate.foreground()
  }

  // Le cookie d'appairage est écrit sur le disque plus tard par la vue web : l'appli tuée juste après l'appairage
  // le perdait (nouveau code demandé, rappels refusés en 401). Écrit à chaque passage en arrière-plan.
  override fun onPause() {
    super.onPause()
    android.webkit.CookieManager.getInstance().flush()
    // Micro de la page rendu, écouteurs sortis du mode « appel » : la musique d'une autre appli revient (NovaAudio).
    NovaAudio.reset(this)
    NovaDictate.background()
  }

  // Notification touchée ou partage, appli déjà ouverte : la page est ouverte au retour au premier plan
  // (src/push.rs).
  override fun onNewIntent(intent: Intent) {
    super.onNewIntent(intent)
    rememberUrl(intent)
    forget(intent)
  }

  private fun rememberUrl(intent: Intent?) {
    intent ?: return
    // Cette activité est ouverte aux autres applis : leur lien ne lance pas la dictée (voice=1). La tuile et les
    // raccourcis passent par ShortcutActivity, qui pose leur lien elle-même.
    intent.getStringExtra(NovaPush.EXTRA_URL)?.let { NovaPush.pendingUrl = NovaPush.withoutVoice(it) }
    if (!shareFiles(intent)) shareLink(intent)?.let { NovaPush.pendingUrl = it }
  }

  /** « Partager > Nova » de photos ou de fichiers : envoyés à Nova en arrière-plan (NovaShare). */
  private fun shareFiles(intent: Intent): Boolean {
    val uris: List<Uri> = when (intent.action) {
      Intent.ACTION_SEND ->
        listOfNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
      Intent.ACTION_SEND_MULTIPLE ->
        IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java).orEmpty()
      else -> emptyList()
    }
    if (uris.isEmpty()) return false
    val title = intent.getStringExtra(Intent.EXTRA_SUBJECT).orEmpty()
    val context = applicationContext
    // Copie tout de suite : la lecture n'est permise que tant que cet écran existe.
    Thread { NovaShare.stage(context, uris, title) }.start()
    return true
  }

  /** « Partager > Nova » depuis une autre appli (lien, texte) : la page de partage du Studio, comme la PWA. */
  private fun shareLink(intent: Intent): String? {
    if (intent.action != Intent.ACTION_SEND) return null
    val text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()?.take(4000).orEmpty()
    val title = intent.getStringExtra(Intent.EXTRA_SUBJECT)?.take(300).orEmpty()
    if (text.isBlank() && title.isBlank()) return null
    return Uri.Builder().path("/share")
      .appendQueryParameter("title", title)
      .appendQueryParameter("text", text)
      .build().toString()
  }

  private fun forget(intent: Intent) {
    intent.removeExtra(NovaPush.EXTRA_URL)
    if (intent.action == Intent.ACTION_SEND || intent.action == Intent.ACTION_SEND_MULTIPLE) {
      intent.action = Intent.ACTION_MAIN
      intent.removeExtra(Intent.EXTRA_STREAM)
    }
  }
}
