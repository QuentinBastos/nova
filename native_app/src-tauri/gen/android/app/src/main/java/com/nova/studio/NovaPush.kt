package com.nova.studio

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Base64
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import org.json.JSONObject
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * Notifications de Nova. Par Firebase Cloud Messaging (FCM), Google ne transporte qu'un message chiffré : la clé
 * AES-256 est tirée ici, à l'enregistrement, et n'est donnée qu'à la machine maison (par Tailscale, au Studio
 * appairé). Le message (titre, texte, lien) est déchiffré sur le téléphone puis affiché. Sans Firebase, l'appli
 * relève ses notifications chez Nova (NovaPoll.kt).
 */
object NovaPush {
  const val CHANNEL = "nova"
  const val EXTRA_URL = "nova_url"
  private const val PREFS = "nova_push"

  /** Lien d'une notification touchée, repris par l'appli au retour (PushPlugin.takeUrl). */
  @Volatile var pendingUrl: String? = null

  /** Adresse de Nova (« https://…:8430/ »), donnée par l'appli à l'enregistrement (PushPlugin.register). */
  fun setServer(context: Context, server: String) {
    val url = if (server.endsWith("/")) server else "$server/"
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("server", url).apply()
  }

  fun server(context: Context): String? =
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("server", null)

  /** Identifiant de cette installation, pour la relève quand l'appairage est coupé sur la machine maison. */
  fun installId(context: Context): String {
    val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    prefs.getString("install", null)?.let { return it }
    val id = java.util.UUID.randomUUID().toString()
    prefs.edit().putString("install", id).apply()
    return id
  }

  /** Dernière notification relevée (son « id » chez Nova) : la suivante relève seulement les plus récentes. */
  fun lastPolled(context: Context): Long =
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getLong("polled", 0)

  fun setLastPolled(context: Context, id: Long) {
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putLong("polled", id).apply()
  }

  /** Clé de chiffrement de cet appareil (créée une fois, gardée dans les préférences privées de l'appli). */
  fun key(context: Context): String {
    val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    prefs.getString("key", null)?.let { return it }
    val bytes = ByteArray(32).also { SecureRandom().nextBytes(it) }
    val key = Base64.encodeToString(bytes, Base64.NO_WRAP)
    prefs.edit().putString("key", key).apply()
    return key
  }

  fun decrypt(context: Context, nonceB64: String, cipherB64: String): JSONObject {
    val key = Base64.decode(key(context), Base64.NO_WRAP)
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, Base64.decode(nonceB64, Base64.NO_WRAP)))
    return JSONObject(String(cipher.doFinal(Base64.decode(cipherB64, Base64.NO_WRAP)), Charsets.UTF_8))
  }

  fun ensureChannel(context: Context) {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
    val manager = context.getSystemService(NotificationManager::class.java)
    if (manager.getNotificationChannel(CHANNEL) == null) {
      manager.createNotificationChannel(
        NotificationChannel(CHANNEL, "Nova", NotificationManager.IMPORTANCE_HIGH).apply {
          description = "Rappels, sessions des IA, tickets"
        }
      )
    }
  }

  fun show(context: Context, message: JSONObject) {
    ensureChannel(context)
    val url = message.optString("url", "/")
    val intent = Intent(context, MainActivity::class.java)
      .putExtra(EXTRA_URL, url)
      .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
    val tag = message.optString("tag", "")
    val id = (tag.ifEmpty { System.currentTimeMillis().toString() }).hashCode()
    val pending = PendingIntent.getActivity(
      context, id, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
    )
    val builder = NotificationCompat.Builder(context, CHANNEL)
      .setSmallIcon(R.drawable.ic_stat_nova)
      .setColor(0xFF16205C.toInt())
      .setContentTitle(message.optString("title", "Nova"))
      .setContentText(message.optString("body", ""))
      .setStyle(NotificationCompat.BigTextStyle().bigText(message.optString("body", "")))
      .setPriority(NotificationCompat.PRIORITY_HIGH)
      .setAutoCancel(true)
      .setContentIntent(pending)
    // Rappel d'une todo : « Fait » et « Reporter 1 h », comme dans la PWA (NovaActionReceiver).
    if (message.has("todo_id")) {
      val todo = message.optInt("todo_id", -1)
      val title = message.optString("body", "")
      val notifTag = tag.ifEmpty { null }
      builder.addAction(0, "Fait",
        NovaActionReceiver.intent(context, "done", todo, notifTag, id, title, url, id * 2))
      builder.addAction(0, "Reporter 1 h",
        NovaActionReceiver.intent(context, "snooze", todo, notifTag, id, title, url, id * 2 + 1))
    }
    try {
      NotificationManagerCompat.from(context).notify(tag.ifEmpty { null }, id, builder.build())
    } catch (_: SecurityException) {
      // Notifications refusées par l'utilisateur : rien à afficher.
    }
  }
}

class NovaMessagingService : FirebaseMessagingService() {
  override fun onMessageReceived(remote: RemoteMessage) {
    val data = remote.data
    val nonce = data["n"] ?: return
    val sealed = data["c"] ?: return
    val message = try {
      NovaPush.decrypt(this, nonce, sealed)
    } catch (_: Exception) {
      // Clé changée (appli réinstallée) : le message ne se lit plus, et rien de lisible n'est affiché.
      return
    }
    NovaPush.show(this, message)
  }

  override fun onNewToken(token: String) {
    // Le Studio renvoie le nouveau jeton à Nova à sa prochaine ouverture (PushPlugin.register).
  }
}
