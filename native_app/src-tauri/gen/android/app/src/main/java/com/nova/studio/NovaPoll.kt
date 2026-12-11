package com.nova.studio

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.webkit.CookieManager
import androidx.core.app.NotificationManagerCompat
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.TimeUnit

/**
 * Appels de l'appli à Nova hors de la vue web : relève des notifications sans Firebase et boutons des rappels.
 * L'appareil s'y présente avec le cookie d'appairage de la vue web (le même que le Studio), par l'adresse de Nova
 * (Tailscale) : rien ne passe par Google.
 */
object NovaHttp {
  /** Requête vers Nova (`path` sans « / » initial, ex. « backend/api/push/poll »). Code HTTP et corps, ou null. */
  fun call(context: Context, method: String, path: String, json: String? = null): Pair<Int, String>? {
    val server = NovaPush.server(context) ?: return null
    return try {
      val connection = URL(server + path).openConnection() as HttpURLConnection
      connection.requestMethod = method
      connection.connectTimeout = 15000
      connection.readTimeout = 20000
      CookieManager.getInstance().getCookie(server)?.let { connection.setRequestProperty("Cookie", it) }
      if (json != null) {
        connection.doOutput = true
        connection.setRequestProperty("Content-Type", "application/json")
        connection.outputStream.use { it.write(json.toByteArray(Charsets.UTF_8)) }
      }
      val code = connection.responseCode
      val body = (if (code < 400) connection.inputStream else connection.errorStream)
        ?.bufferedReader()?.use { it.readText() }.orEmpty()
      connection.disconnect()
      code to body
    } catch (_: Exception) {
      null   // Nova injoignable (Tailscale coupé, machine maison éteinte)
    }
  }
}

/** Relève des notifications toutes les 15 minutes environ (le minimum d'Android), quand le réseau est là. */
object NovaPoll {
  private const val WORK = "nova-poll"

  fun start(context: Context) {
    val request = PeriodicWorkRequest.Builder(NovaPollWorker::class.java, 15, TimeUnit.MINUTES)
      .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
      .build()
    WorkManager.getInstance(context).enqueueUniquePeriodicWork(WORK, ExistingPeriodicWorkPolicy.KEEP, request)
  }

  fun stop(context: Context) {
    WorkManager.getInstance(context).cancelUniqueWork(WORK)
  }
}

class NovaPollWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
  override fun doWork(): Result {
    val context = applicationContext
    // « after » : la dernière reçue. Une relève perdue en route (réseau coupé) est simplement refaite.
    val path = "backend/api/push/poll?after=${NovaPush.lastPolled(context)}&install=${NovaPush.installId(context)}"
    val (code, body) = NovaHttp.call(context, "GET", path) ?: return Result.success()
    if (code != 200) return Result.success()
    val reply = try {
      JSONObject(body)
    } catch (_: Exception) {
      return Result.success()
    }
    val messages = reply.optJSONArray("messages") ?: return Result.success()
    for (i in 0 until messages.length()) {
      messages.optJSONObject(i)?.let { NovaPush.show(context, it) }
    }
    NovaPush.setLastPolled(context, reply.optLong("last", NovaPush.lastPolled(context)))
    return Result.success()
  }
}

/** Boutons « Fait » et « Reporter 1 h » d'un rappel, comme ceux de la PWA, et « Répondre » à une IA qui attend
 * ta réponse : sans ouvrir l'appli. */
class NovaActionReceiver : BroadcastReceiver() {
  override fun onReceive(context: Context, intent: Intent) {
    if (intent.getStringExtra(EXTRA_ACTION) == "reply") {
      reply(context, intent)
      return
    }
    val todo = intent.getIntExtra(EXTRA_TODO, -1)
    val action = intent.getStringExtra(EXTRA_ACTION) ?: return
    if (todo < 0 || action !in setOf("done", "snooze")) return
    val tag = intent.getStringExtra(EXTRA_TAG)
    val id = intent.getIntExtra(EXTRA_ID, 0)
    val title = intent.getStringExtra(EXTRA_TITLE).orEmpty()
    val url = intent.getStringExtra(NovaPush.EXTRA_URL) ?: "/"
    val pending = goAsync()
    Thread {
      try {
        val reply = NovaHttp.call(context, "POST", "backend/api/todos/$todo/reminder", JSONObject().put("action", action).toString())
        if (reply != null && reply.first in 200..299) {
          NotificationManagerCompat.from(context).cancel(tag, id)
        } else {
          // Ne pas laisser croire que c'est fait : la notification le dit, à la place du rappel.
          val why = when (reply?.first) {
            401 -> "cet appareil n'est plus appairé à Nova. Ouvre l'appli et entre un code d'appairage."
            404 -> "la tâche n'existe plus."
            else -> "Nova est injoignable, réessaie depuis l'appli."
          }
          NovaPush.show(context, JSONObject()
            .put("quiet", true)
            .put("kind", "reminder")
            .put("title", "Rappel non mis à jour")
            .put("body", "${title.ifEmpty { "La tâche" }} : $why")
            .put("url", url)
            .put("tag", tag ?: ""))
        }
      } finally {
        pending.finish()
      }
    }.start()
  }

  private fun reply(context: Context, intent: Intent) {
    val tag = intent.getStringExtra(EXTRA_TAG)
    val id = intent.getIntExtra(EXTRA_ID, 0)
    val conversation = intent.getStringExtra(EXTRA_CONVERSATION)
    val text = androidx.core.app.RemoteInput.getResultsFromIntent(intent)
      ?.getCharSequence(EXTRA_REPLY)?.toString()?.trim().orEmpty()
    if (conversation == null || text.isEmpty()) {
      // Android attend une notification mise à jour après une saisie : sans elle, l'envoi tourne sans fin.
      NotificationManagerCompat.from(context).cancel(tag, id)
      return
    }
    val url = intent.getStringExtra(NovaPush.EXTRA_URL) ?: "/"
    val pending = goAsync()
    Thread {
      try {
        val reply = NovaHttp.call(context, "POST", "backend/api/chat/$conversation/reply",
          JSONObject().put("text", text).toString())
        // Android attend une notification mise à jour après une réponse saisie : elle dit ce qui s'est passé.
        val code = reply?.first
        val (title, body) = when (code) {
          in 200..299 -> "Réponse envoyée" to text
          409 -> "Réponse non envoyée" to "L'IA travaille encore sur cette conversation : réessaie dans un moment."
          401 -> "Réponse non envoyée" to "Cet appareil n'est plus appairé à Nova."
          404 -> "Réponse non envoyée" to "La conversation n'existe plus."
          else -> "Réponse non envoyée" to "Nova est injoignable, réessaie depuis l'appli."
        }
        val message = JSONObject().put("title", title).put("url", url).put("tag", tag ?: "")
          .put("kind", "session").put("quiet", true)
        if (code != null && code in 200..299 || code == 401 || code == 404) {
          message.put("body", body)
        } else {
          // Nouvel essai possible depuis la notification, avec le texte tapé sous les yeux.
          message.put("body", "$body\nTa réponse : $text").put("reply", conversation)
        }
        NovaPush.show(context, message)
      } finally {
        pending.finish()
      }
    }.start()
  }

  companion object {
    const val EXTRA_REPLY = "nova_reply"
    const val EXTRA_CONVERSATION = "nova_conversation"
    const val EXTRA_TODO = "nova_todo"
    const val EXTRA_ACTION = "nova_action"
    const val EXTRA_TAG = "nova_tag"
    const val EXTRA_ID = "nova_id"
    const val EXTRA_TITLE = "nova_title"

    fun intent(context: Context, action: String, todo: Int, tag: String?, id: Int, title: String, url: String,
               request: Int): PendingIntent {
      val intent = Intent(context, NovaActionReceiver::class.java)
        .setAction("com.nova.studio.REMINDER_$action")
        .putExtra(EXTRA_ACTION, action)
        .putExtra(EXTRA_TODO, todo)
        .putExtra(EXTRA_TAG, tag)
        .putExtra(EXTRA_ID, id)
        .putExtra(EXTRA_TITLE, title)
        .putExtra(NovaPush.EXTRA_URL, url)
      return PendingIntent.getBroadcast(context, request, intent,
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    }

    /** « Répondre » : l'intent reçoit le texte saisi, il doit donc rester modifiable (FLAG_MUTABLE). */
    fun replyIntent(context: Context, conversation: String, tag: String?, id: Int, url: String): PendingIntent {
      val intent = Intent(context, NovaActionReceiver::class.java)
        .setAction("com.nova.studio.REPLY")
        .putExtra(EXTRA_ACTION, "reply")
        .putExtra(EXTRA_CONVERSATION, conversation)
        .putExtra(EXTRA_TAG, tag)
        .putExtra(EXTRA_ID, id)
        .putExtra(NovaPush.EXTRA_URL, url)
      val mutable = if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.S) {
        PendingIntent.FLAG_MUTABLE
      } else 0
      return PendingIntent.getBroadcast(context, id * 2 + 1000003, intent,
        PendingIntent.FLAG_UPDATE_CURRENT or mutable)
    }
  }
}
