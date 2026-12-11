package com.nova.studio

import android.Manifest
import android.app.Activity
import android.app.NotificationManager
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.ActivityCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import app.tauri.annotation.Command
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging

/**
 * Enregistrement des notifications (src/push.rs) : jeton FCM de l'appareil et clé de chiffrement, que le Studio
 * transmet à Nova. Sans projet Firebase dans cette construction, ou sans services Google sur le téléphone, la
 * réponse le dit (« available » faux) et l'appli marche sans notifications.
 */
@TauriPlugin
class PushPlugin(private val activity: Activity) : Plugin(activity) {
  @Command
  fun register(invoke: Invoke) {
    val result = JSObject()
    if (FirebaseApp.getApps(activity).isEmpty()) {
      result.put("available", false)
      result.put("reason", "no-firebase")
      invoke.resolve(result)
      return
    }
    NovaPush.ensureChannel(activity)
    val permission = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
      ContextCompat.checkSelfPermission(activity, Manifest.permission.POST_NOTIFICATIONS) ==
      PackageManager.PERMISSION_GRANTED
    if (!permission) {
      // Réponse lue au prochain enregistrement (retour de l'appli au premier plan, src : NativePushRegister).
      ActivityCompat.requestPermissions(activity, arrayOf(Manifest.permission.POST_NOTIFICATIONS), 4242)
    }
    // Ce que l'utilisateur verra vraiment : notifications de l'appli et canal « Nova » non coupés (Android 7 à 12
    // compris, où il n'y a pas de permission à demander).
    val channel = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
      activity.getSystemService(NotificationManager::class.java).getNotificationChannel(NovaPush.CHANNEL)
    } else null
    val shown = NotificationManagerCompat.from(activity).areNotificationsEnabled() &&
      (channel == null || channel.importance != NotificationManager.IMPORTANCE_NONE)
    // Projet Firebase de cette construction : la machine maison refuse un jeton d'un autre projet.
    val projectRes = activity.resources.getIdentifier("project_id", "string", activity.packageName)
    val project = if (projectRes != 0) activity.getString(projectRes) else ""
    FirebaseMessaging.getInstance().token.addOnCompleteListener { task ->
      if (!task.isSuccessful || task.result.isNullOrEmpty()) {
        // Le plus souvent : pas de services Google Play sur ce téléphone.
        result.put("available", false)
        result.put("reason", "no-token")
        result.put("detail", task.exception?.message ?: "")
      } else {
        result.put("available", true)
        result.put("token", task.result)
        result.put("key", NovaPush.key(activity))
        result.put("permission", shown)
        result.put("project", project)
        result.put("device", "${Build.MANUFACTURER} ${Build.MODEL}".trim())
      }
      invoke.resolve(result)
    }
  }

  /** Lien de la dernière notification touchée (une seule fois). */
  @Command
  fun takeUrl(invoke: Invoke) {
    val result = JSObject()
    result.put("url", NovaPush.pendingUrl)
    NovaPush.pendingUrl = null
    invoke.resolve(result)
  }
}
