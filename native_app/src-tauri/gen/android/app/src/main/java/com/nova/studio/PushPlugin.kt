package com.nova.studio

import android.Manifest
import android.app.Activity
import android.app.NotificationManager
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.app.ActivityCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import java.util.concurrent.atomic.AtomicBoolean

@InvokeArg
class RegisterArgs {
  var server: String = ""
  var fcm: Boolean = true
}

/**
 * Enregistrement des notifications (src/push.rs), en deux modes :
 * - « fcm » : jeton Firebase Cloud Messaging et clé de chiffrement de l'appareil, que le Studio transmet à Nova ;
 * - « poll » (relève) : sans projet Firebase dans cette construction ou sur la machine maison, ou sans services
 *   Google sur le téléphone, l'appli va chercher ses notifications toutes les 15 minutes environ (NovaPoll.kt).
 */
@TauriPlugin
class PushPlugin(private val activity: Activity) : Plugin(activity) {
  override fun load(webView: android.webkit.WebView) {
    NovaShare.webView = java.lang.ref.WeakReference(webView)
  }

  @Command
  fun register(invoke: Invoke) {
    val args = invoke.parseArgs(RegisterArgs::class.java)
    // Adresse de Nova : pour la relève et les boutons « Fait » / « Reporter 1 h » des rappels.
    if (args.server.startsWith("https://") || args.server.startsWith("http://")) {
      NovaPush.setServer(activity, args.server)
    }
    NovaPush.ensureChannel(activity)
    val permission = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
      ContextCompat.checkSelfPermission(activity, Manifest.permission.POST_NOTIFICATIONS) ==
      PackageManager.PERMISSION_GRANTED
    if (!permission) {
      // Réponse lue au prochain enregistrement (retour de l'appli au premier plan : NativePushRegister du Studio).
      ActivityCompat.requestPermissions(activity, arrayOf(Manifest.permission.POST_NOTIFICATIONS), 4242)
    }
    val result = JSObject()
    // Ce que l'utilisateur verra vraiment : notifications de l'appli et canaux non coupés (Android 7 à 12
    // compris, où il n'y a pas de permission à demander).
    // Au moins un canal (Rappels, Sessions des IA, Tickets, Autres) non coupé.
    val someChannel = Build.VERSION.SDK_INT < Build.VERSION_CODES.O ||
      activity.getSystemService(NotificationManager::class.java).notificationChannels
        .filter { c -> NovaPush.CHANNELS.any { it.first == c.id } }
        .any { it.importance != NotificationManager.IMPORTANCE_NONE }
    result.put("permission", NotificationManagerCompat.from(activity).areNotificationsEnabled() && someChannel)
    result.put("device", "${Build.MANUFACTURER} ${Build.MODEL}".trim())

    if (!args.fcm || FirebaseApp.getApps(activity).isEmpty()) {
      poll(invoke, result, if (args.fcm) "no-firebase" else "server")
      return
    }
    // Projet Firebase de cette construction : la machine maison refuse un jeton d'un autre projet.
    val projectRes = activity.resources.getIdentifier("project_id", "string", activity.packageName)
    val project = if (projectRes != 0) activity.getString(projectRes) else ""
    // Une seule réponse : le jeton, ou la relève si Firebase échoue ou ne répond pas (sans services Google Play,
    // la demande peut rester sans réponse).
    val answered = AtomicBoolean(false)
    Handler(Looper.getMainLooper()).postDelayed({
      if (answered.compareAndSet(false, true)) poll(invoke, result, "no-token")
    }, 20000)
    FirebaseMessaging.getInstance().token.addOnCompleteListener { task ->
      if (!answered.compareAndSet(false, true)) return@addOnCompleteListener
      if (!task.isSuccessful || task.result.isNullOrEmpty()) {
        // Le plus souvent : pas de services Google Play sur ce téléphone.
        poll(invoke, result, "no-token")
        return@addOnCompleteListener
      }
      NovaPoll.stop(activity)
      result.put("available", true)
      result.put("mode", "fcm")
      result.put("token", task.result)
      result.put("key", NovaPush.key(activity))
      result.put("project", project)
      invoke.resolve(result)
    }
  }

  /** Relève : possible dès que l'appli connaît l'adresse de Nova. `why` dit pourquoi pas Firebase. */
  private fun poll(invoke: Invoke, result: JSObject, why: String) {
    if (NovaPush.server(activity) == null) {
      result.put("available", false)
      result.put("reason", why)
    } else {
      NovaPoll.start(activity)
      result.put("available", true)
      result.put("mode", "poll")
      result.put("why", why)
      result.put("install", NovaPush.installId(activity))
    }
    invoke.resolve(result)
  }

  /** Lien de la dernière notification touchée ou du dernier partage (une seule fois). */
  @Command
  fun takeUrl(invoke: Invoke) {
    val result = JSObject()
    result.put("url", NovaPush.pendingUrl)
    NovaPush.pendingUrl = null
    invoke.resolve(result)
  }
}
