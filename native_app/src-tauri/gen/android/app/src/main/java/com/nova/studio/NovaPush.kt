package com.nova.studio

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.Typeface
import android.os.Build
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.StyleSpan
import android.util.Base64
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import app.tauri.plugin.JSObject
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
  /** Un canal par type (réglages d'Android : chacun se coupe à part). « nova » : tout le reste. */
  const val CHANNEL = "nova"
  val CHANNELS = listOf(
    Triple("reminder", "Rappels", "Rappels de la todo"),
    Triple("session", "Sessions des IA", "Une IA a fini, a échoué ou attend ta réponse"),
    Triple("ticket", "Tickets", "Tickets terminés ou bloqués"),
    Triple(CHANNEL, "Autres", "Résumé du matin, mises à jour de Nova"),
  )
  const val EXTRA_URL = "nova_url"
  private const val PREFS = "nova_push"

  /** Lien d'une notification touchée, repris par l'appli au retour (PushPlugin.takeUrl). */
  @Volatile var pendingUrl: String? = null

  /** Page de partage gardée 24 h (les fichiers reçus par Nova y expirent) : elle survit au processus tué. */
  private const val PENDING_TTL_MS = 24L * 3600 * 1000

  /** Garde un lien à ouvrir au prochain chargement de Nova, en mémoire et dans les préférences (processus tué). */
  fun setPending(context: Context, url: String) {
    pendingUrl = url
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
      .putString("pendingUrl", url).putLong("pendingAt", System.currentTimeMillis()).apply()
  }

  /** Lien à ouvrir (une seule fois) : celui en mémoire, sinon celui gardé de moins de 24 h. */
  fun takePending(context: Context): String? {
    val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    val stored = prefs.getString("pendingUrl", null)
    val fresh = stored?.takeIf { System.currentTimeMillis() - prefs.getLong("pendingAt", 0) < PENDING_TTL_MS }
    val memory = pendingUrl
    pendingUrl = null
    // Un lien plus récent en mémoire (notification touchée) passe d'abord ; la page de partage gardée attend le
    // chargement suivant.
    if (memory != null && memory != stored) return memory
    if (stored != null) prefs.edit().remove("pendingUrl").remove("pendingAt").apply()
    return memory ?: fresh
  }

  /** Nom de l'appareil (« Google Pixel 8 »), pour le nom de l'abonnement chez Nova. */
  fun deviceName() = "${Build.MANUFACTURER} ${Build.MODEL}".trim()

  /** Nom de l'abonnement, le même que celui posé par le Studio (NativePushRegister). */
  fun subscriptionLabel(device: String): String =
    "Appli Nova Studio${if (device.isNotEmpty()) " ($device)" else ""}".take(60)

  /** Projet Firebase de cette construction ("" sans google-services.json). */
  fun firebaseProject(context: Context): String {
    val res = context.resources.getIdentifier("project_id", "string", context.packageName)
    return if (res != 0) context.getString(res) else ""
  }

  fun mode(context: Context): String =
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("mode", "") ?: ""

  /** Corps de POST /api/push/native en mode FCM, le même que celui du Studio (NativeAppSection.tsx). */
  fun nativeBody(token: String, key: String, project: String, label: String, install: String): String =
    JSONObject().put("mode", "fcm").put("token", token).put("key", key).put("project", project)
      .put("label", label).put("install", install).toString()

  /** Adresse de Nova (« https://…:8430/ »), donnée par l'appli à l'enregistrement (PushPlugin.register). */
  fun setServer(context: Context, server: String) {
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("server", withSlash(server)).apply()
  }

  /** Adresse de Nova acceptée à l'enregistrement : http ou https seulement. */
  fun isServerAddress(server: String): Boolean = server.startsWith("https://") || server.startsWith("http://")

  /** Adresse terminée par « / » : les chemins (« backend/api/… ») s'y ajoutent tels quels. */
  fun withSlash(server: String): String = if (server.endsWith("/")) server else "$server/"

  /** Chemin d'une page de Nova (« /todo »), pas l'adresse d'un autre site (« //exemple.fr », « https://… »). */
  fun isAppPath(url: String): Boolean = url.startsWith("/") && !url.startsWith("//")

  /**
   * Lien reçu par MainActivity (exportée : n'importe quelle appli peut la lancer avec un « nova_url ») : sans
   * « voice », qui lance la dictée sans appui (/?new=chat&voice=1, NovaStudio.tsx). Seules la tuile et les
   * raccourcis de l'appli le donnent, par ShortcutActivity (non exportée). Le lien est d'abord lu comme le lira
   * l'analyse d'adresse (push.rs, Url::join) : sans tabulation ni saut de ligne, qu'elle retire partout
   * (« vo\tice=1 » y redevient « voice=1 »), ni caractère de contrôle ou espace aux bouts, qu'elle enlève aussi.
   */
  fun withoutVoice(link: String): String {
    val url = link.filterNot { it == '\t' || it == '\n' || it == '\r' }.trim { it <= ' ' }
    val end = url.indexOf('#').takeIf { it >= 0 } ?: url.length
    val start = url.indexOf('?').takeIf { it in 0 until end } ?: return url
    val pairs = url.substring(start + 1, end).split('&')
    val kept = pairs.filter { paramName(it.substringBefore('=')) != "voice" }
    if (kept.size == pairs.size) return url
    val query = kept.filter { it.isNotEmpty() }.joinToString("&")
    return url.substring(0, start) + (if (query.isEmpty()) "" else "?$query") + url.substring(end)
  }

  /** Nom d'un paramètre tel que la page le lit (URLSearchParams : « + » et %xx décodés). */
  private fun paramName(raw: String): String =
    try {
      java.net.URLDecoder.decode(raw, "UTF-8")
    } catch (e: IllegalArgumentException) {
      raw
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

  /** Dernière relève (heure, code HTTP ou -1 : Nova injoignable), pour la page « Diagnostic » de l'appli. */
  fun setPollResult(context: Context, code: Int) {
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
      .putLong("pollAt", System.currentTimeMillis()).putInt("pollCode", code).apply()
  }

  /** Mode au dernier enregistrement (« fcm », « poll » ou « off ») et pourquoi pas Firebase, pour le diagnostic. */
  fun setMode(context: Context, mode: String, why: String) {
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
      .putString("mode", mode).putString("why", why).apply()
  }

  /** Ce que la page « Diagnostic » montre des notifications : mode, raison, dernière relève. Ni clé ni jeton. */
  fun diagnostic(context: Context, into: JSObject) {
    val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    into.put("mode", prefs.getString("mode", "") ?: "")
    into.put("why", prefs.getString("why", "") ?: "")
    into.put("polledAt", prefs.getLong("pollAt", 0))
    into.put("pollCode", prefs.getInt("pollCode", 0))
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
    // Ancien canal unique « nova » (avant les canaux par type) : ses réglages (silencieux, coupé, son) passent
    // aux nouveaux canaux à leur création, au lieu de faire de nouveau sonner ce que l'utilisateur avait coupé.
    val previous = manager.getNotificationChannel(CHANNEL)
    for ((id, name, about) in CHANNELS) {
      val existing = manager.getNotificationChannel(id)
      val channel = NotificationChannel(id, name, existing?.importance ?: previous?.importance
        ?: NotificationManager.IMPORTANCE_HIGH).apply { description = about }
      if (existing == null && previous != null && id != CHANNEL) {
        channel.setSound(previous.sound, previous.audioAttributes)
        channel.enableVibration(previous.shouldVibrate())
        previous.vibrationPattern?.let { channel.vibrationPattern = it }
        channel.enableLights(previous.shouldShowLights())
        channel.setShowBadge(previous.canShowBadge())
      }
      // Nom et description mis à jour à chaque fois ; l'importance choisie par l'utilisateur reste la sienne.
      manager.createNotificationChannel(channel)
    }
  }

  /** Canal d'un message selon son type (« kind » posé par Nova, backend/push.py). */
  fun channelOf(message: JSONObject): String = channelFor(message.optString("kind", ""))

  /** Canal d'un type : le sien s'il en a un, sinon « nova » (type absent, inconnu ou d'un Nova plus récent). */
  fun channelFor(kind: String): String = if (CHANNELS.any { it.first == kind }) kind else CHANNEL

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
    val builder = NotificationCompat.Builder(context, channelOf(message))
      .setSmallIcon(R.drawable.ic_stat_nova)
      .setColor(0xFF16205C.toInt())
      .setContentTitle(message.optString("title", "Nova"))
      .setContentText(message.optString("body", ""))
      .setStyle(NotificationCompat.BigTextStyle().bigText(message.optString("body", "")))
      .setPriority(NotificationCompat.PRIORITY_HIGH)
      .setAutoCancel(true)
      .setContentIntent(pending)
      // Mise à jour d'une notification déjà là (réponse envoyée, rappel non mis à jour) : sans nouvelle alerte.
      .setOnlyAlertOnce(message.optBoolean("quiet", false))
      // Nouvelle notification d'une même relève (après la première) : affichée sans son ni vibration.
      .setSilent(message.optBoolean("silent", false))
      .setGroup(GROUP)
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
    // Flash info : « Écouter » le lance sans ouvrir l'appli, même écran verrouillé (FlashService).
    NovaFlash.idFromUrl(url)?.let { flash ->
      builder.addAction(0, "Écouter", FlashService.listenIntent(context, flash, tag.ifEmpty { null }, id))
    }
    // Une IA attend ta réponse : « Répondre » directement dans la notification (NovaActionReceiver).
    val conversation = message.optString("reply", "")
    if (conversation.isNotEmpty()) {
      val input = androidx.core.app.RemoteInput.Builder(NovaActionReceiver.EXTRA_REPLY)
        .setLabel("Ta réponse")
        .build()
      val action = NotificationCompat.Action.Builder(
        0, "Répondre", NovaActionReceiver.replyIntent(context, conversation, tag.ifEmpty { null }, id, url)
      ).addRemoteInput(input).setAllowGeneratedReplies(false).build()
      builder.addAction(action)
    }
    try {
      NotificationManagerCompat.from(context).notify(tag.ifEmpty { null }, id, builder.build())
    } catch (_: SecurityException) {
      // Notifications refusées par l'utilisateur : rien à afficher.
      return
    }
    summarize(context, tag.ifEmpty { null }, id,
      Triple(channelOf(message), message.optString("title", "Nova"), message.optString("body", "")))
  }

  /** Groupe des notifications de Nova et son résumé (NovaPush.summarize). */
  private const val GROUP = "com.nova.studio.NOVA"
  private const val SUMMARY_TAG = "nova-summary"
  private const val SUMMARY_ID = 0x5E55A6E

  /** Retire une notification de Nova (bouton d'un rappel, réponse vide) et met le résumé du groupe à jour. */
  fun cancel(context: Context, tag: String?, id: Int) {
    NotificationManagerCompat.from(context).cancel(tag, id)
    summarize(context, tag, id, null)
  }

  /**
   * Résumé du groupe dès que deux notifications de Nova sont à l'écran (une ligne par notification, la plus récente
   * d'abord), retiré quand il n'en reste aucune. Avec une seule, il reste : Android montre alors la notification
   * seule, et retirer le résumé l'emporterait avec lui. Silencieux (GROUP_ALERT_CHILDREN) : seule la notification
   * qui arrive sonne ou vibre, selon son canal ; une mise à jour discrète (« quiet ») le reste. `tag` et `id` : la
   * notification qu'on vient d'afficher (`shown` : son canal, son titre et son texte) ou de retirer (`shown` null),
   * qu'Android ne compte pas forcément encore.
   */
  private fun summarize(context: Context, tag: String?, id: Int, shown: Triple<String, String, String>?) {
    val manager = context.getSystemService(NotificationManager::class.java) ?: return
    val others = try {
      manager.activeNotifications.toList()
    } catch (_: Exception) {
      emptyList()
    }.filter { it.notification.group == GROUP && it.tag != SUMMARY_TAG && !(it.tag == tag && it.id == id) }
      .sortedByDescending { it.postTime }
      .map {
        val extras = it.notification.extras
        Triple(
          NotificationCompat.getChannelId(it.notification) ?: CHANNEL,
          extras.getCharSequence(NotificationCompat.EXTRA_TITLE)?.toString().orEmpty(),
          extras.getCharSequence(NotificationCompat.EXTRA_TEXT)?.toString().orEmpty(),
        )
      }
    val lines = listOfNotNull(shown) + others
    val compat = NotificationManagerCompat.from(context)
    if (lines.isEmpty()) compat.cancel(SUMMARY_TAG, SUMMARY_ID)
    if (lines.size < 2) return
    val style = NotificationCompat.InboxStyle()
    for ((_, title, body) in lines.take(6)) {
      val line = SpannableStringBuilder(title)
      line.setSpan(StyleSpan(Typeface.BOLD), 0, title.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
      if (body.isNotEmpty()) line.append("  ").append(body)
      style.addLine(line)
    }
    if (lines.size > 6) style.setSummaryText("et ${lines.size - 6} de plus")
    // Touché : l'appli, sans page particulière (chaque notification du groupe garde la sienne).
    val open = PendingIntent.getActivity(
      context, SUMMARY_ID,
      Intent(context, MainActivity::class.java)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
      PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
    )
    val summary = NotificationCompat.Builder(context, lines.first().first)
      .setSmallIcon(R.drawable.ic_stat_nova)
      .setColor(0xFF16205C.toInt())
      .setContentTitle("${lines.size} notifications de Nova")
      .setContentText(lines.first().second)
      .setStyle(style)
      .setNumber(lines.size)
      .setGroup(GROUP)
      .setGroupSummary(true)
      .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
      .setAutoCancel(true)
      .setContentIntent(open)
      .build()
    try {
      compat.notify(SUMMARY_TAG, SUMMARY_ID, summary)
    } catch (_: SecurityException) {
      // Notifications refusées entre-temps : rien à résumer.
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
    // Après l'affichage (l'annonce n'attend pas le téléchargement) ; onMessageReceived a son propre fil.
    NovaFlash.idFromUrl(message.optString("url"))?.let { NovaFlashFiles.fetch(this, it) }
  }

  override fun onNewToken(token: String) {
    // Jeton changé par Firebase : Nova retire l'ancien au premier envoi refusé. Le nouveau lui est renvoyé tout de
    // suite (ou dès que le réseau revient), sans attendre la prochaine ouverture de l'appli : sinon le téléphone
    // reste muet jusque-là. Seulement si l'appli est en mode FCM et connaît l'adresse de Nova.
    if (NovaPush.mode(this) != "fcm" || NovaPush.server(this) == null) return
    val request = androidx.work.OneTimeWorkRequest.Builder(NovaTokenWorker::class.java)
      .setConstraints(androidx.work.Constraints.Builder()
        .setRequiredNetworkType(androidx.work.NetworkType.CONNECTED).build())
      .setInputData(androidx.work.Data.Builder().putString("token", token).build())
      .build()
    androidx.work.WorkManager.getInstance(this)
      .enqueueUniqueWork("nova-token", androidx.work.ExistingWorkPolicy.REPLACE, request)
  }
}

/** Nouveau jeton FCM envoyé à Nova (POST /api/push/native), avec la clé, le cookie d'appairage et l'adresse gardés
 * par l'appli. Réessayé si Nova ne répond pas (Tailscale coupé, machine maison éteinte). */
class NovaTokenWorker(context: android.content.Context, params: androidx.work.WorkerParameters) :
  androidx.work.Worker(context, params) {
  override fun doWork(): Result {
    val context = applicationContext
    val token = inputData.getString("token").orEmpty()
    if (token.isEmpty() || NovaPush.mode(context) != "fcm") return Result.success()
    val body = NovaPush.nativeBody(token, NovaPush.key(context), NovaPush.firebaseProject(context),
      NovaPush.subscriptionLabel(NovaPush.deviceName()), NovaPush.installId(context))
    val reply = NovaHttp.call(context, "POST", "backend/api/push/native", body)
    return when {
      reply != null && reply.first in 200..299 -> Result.success()
      // Refus définitif (appareil retiré, projet Firebase différent) : la prochaine ouverture de l'appli le dira.
      reply != null && reply.first in 400..499 && reply.first != 408 && reply.first != 429 -> Result.failure()
      runAttemptCount < 8 -> Result.retry()
      else -> Result.failure()
    }
  }
}
