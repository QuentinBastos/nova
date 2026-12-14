package com.nova.studio

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import android.webkit.WebView
import android.widget.Toast
import androidx.work.Constraints
import androidx.work.Data
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.lang.ref.WeakReference
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/**
 * « Partager > Nova » d'une photo, d'un PDF ou d'un document. Les fichiers sont d'abord copiés dans le cache de
 * l'appli, tant qu'Android en autorise la lecture (l'autorisation tombe avec l'écran qui l'a reçue). L'envoi à
 * Nova (POST /api/share/files, cookie d'appairage de la vue web) passe ensuite par WorkManager : il survit à
 * l'appli fermée ou tuée, et reprend si le réseau revient. Puis la page de partage du Studio s'ouvre et propose de
 * les garder dans la mémoire ou de les joindre à un ticket.
 */
object NovaShare {
  const val MAX_BYTES = 50L * 1024 * 1024
  const val MAX_FILES = 5

  /** Vue web de l'appli (PushPlugin.load), pour ouvrir la page de partage une fois l'envoi fini. */
  @Volatile var webView: WeakReference<WebView>? = null

  /** Copie les fichiers partagés (fil d'arrière-plan, appelé tout de suite par MainActivity), puis l'envoi. */
  fun stage(context: Context, uris: List<Uri>, title: String) {
    if (NovaPush.server(context) == null) {
      toast(context, "Ouvre Nova une fois dans l'appli avant d'y partager des fichiers.")
      return
    }
    val dir = File(context.cacheDir, "share").apply { mkdirs() }
    val copies = mutableListOf<String>()
    var tooBig = 0
    var unreadable = 0
    for ((i, uri) in uris.take(MAX_FILES).withIndex()) {
      val target = File(dir, copyName(System.currentTimeMillis(), i, displayName(context, uri)))
      try {
        val input = context.contentResolver.openInputStream(uri) ?: throw SecurityException()
        input.use { inp -> target.outputStream().use { out -> copyAtMost(inp, out, MAX_BYTES) } }
        copies.add(target.absolutePath)
      } catch (e: IllegalStateException) {
        target.delete()
        tooBig++
      } catch (_: Exception) {
        target.delete()
        unreadable++
      }
    }
    val notes = notes(uris.size, tooBig, unreadable)
    if (copies.isEmpty()) {
      toast(context, "Rien à envoyer à Nova" + if (notes.isEmpty()) "." else " : " + notes.joinToString(", ") + ".")
      return
    }
    toast(context, "Envoi à Nova…" + if (notes.isEmpty()) "" else " (" + notes.joinToString(", ") + ")")
    val request = OneTimeWorkRequest.Builder(NovaShareWorker::class.java)
      .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
      .setInputData(Data.Builder().putStringArray("files", copies.toTypedArray()).putString("title", title).build())
      .build()
    WorkManager.getInstance(context).enqueue(request)
  }

  /** Ce qui n'est pas parti, sur `shared` fichiers partagés. */
  fun notes(shared: Int, tooBig: Int, unreadable: Int): List<String> = listOfNotNull(
    if (shared > MAX_FILES) "seuls les $MAX_FILES premiers fichiers partent" else null,
    if (tooBig > 0) "$tooBig de plus de 50 Mo laissé(s) de côté" else null,
    if (unreadable > 0) "$unreadable illisible(s)" else null,
  )

  /** Copie de `input` dans `output`, arrêtée (IllegalStateException) au-delà de `max` octets. */
  fun copyAtMost(input: InputStream, output: OutputStream, max: Long) {
    val buffer = ByteArray(64 * 1024)
    var size = 0L
    while (true) {
      val n = input.read(buffer)
      if (n < 0) break
      size += n
      if (size > max) throw IllegalStateException("trop gros")
      output.write(buffer, 0, n)
    }
  }

  /** Nom de la copie dans le cache : « horodatage-rang-nom », sans « / ». originalName le retrouve. */
  fun copyName(at: Long, rank: Int, name: String): String = "$at-$rank-${name.replace('/', '_')}"

  /** Nom d'origine d'une copie : le préfixe « horodatage-rang- » retiré. */
  fun originalName(copy: String): String = copy.split('-', limit = 3).getOrElse(2) { copy }

  /** Nom de fichier sûr dans l'en-tête du formulaire : ni guillemet ni retour à la ligne. */
  fun formName(name: String): String = name.replace("\"", "'").replace("\r", " ").replace("\n", " ")

  /** Page de partage du Studio pour les fichiers reçus par Nova, avec le sujet du partage s'il y en a un. */
  fun sharePath(ids: List<String>, title: String): String = "/share?files=" + ids.joinToString(",") +
    if (title.isNotBlank()) "&title=" + URLEncoder.encode(title.take(300), "UTF-8") else ""

  private fun displayName(context: Context, uri: Uri): String = try {
    context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
      ?.use { c -> if (c.moveToFirst()) c.getString(0) else null }
  } catch (_: Exception) {
    null
  } ?: "fichier"

  /** Envoi en multipart, en flux. Identifiant du fichier chez Nova ; null si Nova ne répond pas ; "" si refusé. */
  fun send(context: Context, server: String, file: File, name: String): String? = try {
    val boundary = "nova" + System.nanoTime()
    val connection = URL(server + "backend/api/share/files").openConnection() as HttpURLConnection
    connection.requestMethod = "POST"
    connection.doOutput = true
    connection.connectTimeout = 15000
    connection.readTimeout = 120000
    connection.setChunkedStreamingMode(64 * 1024)
    connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
    // Formulaire : Nova exige l'en-tête du Studio (garde contre les formulaires forgés, backend/main.py).
    connection.setRequestProperty("X-Nova", "1")
    android.webkit.CookieManager.getInstance().getCookie(server)?.let { connection.setRequestProperty("Cookie", it) }
    val type = android.webkit.MimeTypeMap.getSingleton()
      .getMimeTypeFromExtension(file.extension.lowercase()) ?: "application/octet-stream"
    val safe = formName(name)
    connection.outputStream.use { out ->
      out.write(("--$boundary\r\nContent-Disposition: form-data; name=\"file\"; filename=\"$safe\"\r\n" +
        "Content-Type: $type\r\n\r\n").toByteArray(Charsets.UTF_8))
      file.inputStream().use { it.copyTo(out, 64 * 1024) }
      out.write("\r\n--$boundary--\r\n".toByteArray(Charsets.UTF_8))
    }
    val code = connection.responseCode
    val body = (if (code < 400) connection.inputStream else connection.errorStream)
      ?.bufferedReader()?.use { it.readText() }
    connection.disconnect()
    if (code in 200..299) JSONObject(body.orEmpty()).optString("id") else ""
  } catch (_: Exception) {
    null
  }

  /**
   * Ouvre la page dans la vue web si elle est là. Sinon (appli fermée, processus tué) : la page est gardée pour le
   * prochain chargement de Nova (NovaPush.setPending, survit au processus) et une notification l'annonce ; touchée,
   * elle ouvre la page. Sans elle, les fichiers expireraient chez Nova sans avoir été vus.
   */
  fun open(context: Context, server: String, path: String) {
    Handler(Looper.getMainLooper()).post {
      val view = webView?.get()
      if (view == null || !view.isAttachedToWindow) {
        NovaPush.setPending(context, path)
        NovaPush.show(context, JSONObject()
          .put("title", "Fichiers reçus par Nova")
          .put("body", "Touche pour les garder dans la mémoire ou les joindre à un ticket (sous 24 h).")
          .put("url", path)
          .put("tag", "share-" + path.hashCode())
          .put("kind", "nova"))
      } else {
        view.loadUrl(server.trimEnd('/') + path)
      }
    }
  }

  /** Après le dernier essai : ce qui n'est pas parti, nommé (null : tout est parti). */
  fun notSentNote(unreachable: List<String>, refused: List<String>): String? {
    val parts = listOfNotNull(
      if (unreachable.isNotEmpty()) "Nova injoignable pour " + unreachable.joinToString(", ") else null,
      if (refused.isNotEmpty()) "refusé par Nova : " + refused.joinToString(", ") else null,
    )
    return if (parts.isEmpty()) null else "Pas envoyé à Nova : " + parts.joinToString(" ; ") + "."
  }

  /** Nouvel essai tant qu'un fichier n'a pas pu partir faute de réponse de Nova (réessayé 3 fois). */
  fun shouldRetry(unsent: Int, attempt: Int): Boolean = unsent > 0 && attempt < 3

  fun toast(context: Context, text: String) {
    Handler(Looper.getMainLooper()).post { Toast.makeText(context, text, Toast.LENGTH_LONG).show() }
  }
}

/**
 * Envoi des fichiers copiés : chaque fichier parti (ou refusé) quitte le cache tout de suite, son identifiant est
 * gardé d'un essai à l'autre ; tant qu'un fichier n'a pas eu de réponse de Nova, seul lui est renvoyé (réessayé 3
 * fois). Puis la page de partage s'ouvre avec ceux qui sont partis, et un message nomme ceux qui ne le sont pas.
 */
class NovaShareWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
  override fun doWork(): Result {
    val context = applicationContext
    val files = inputData.getStringArray("files").orEmpty().map { File(it) }
    val title = inputData.getString("title").orEmpty()
    val prefs = context.getSharedPreferences("nova_share", Context.MODE_PRIVATE)
    val key = id.toString()
    val ids = prefs.getString("ids-$key", "").orEmpty().split(',').filter { it.isNotEmpty() }.toMutableList()
    val refused = prefs.getString("refused-$key", "").orEmpty().split('\n').filter { it.isNotEmpty() }.toMutableList()
    val server = NovaPush.server(context)
    val unsent = mutableListOf<File>()
    for (file in files.filter { it.isFile }) {
      val name = NovaShare.originalName(file.name)
      when (val got = if (server == null) null else NovaShare.send(context, server, file, name)) {
        null -> unsent.add(file)
        "" -> {
          refused.add(name)
          file.delete()
        }
        else -> {
          ids.add(got)
          file.delete()
        }
      }
    }
    if (server != null && NovaShare.shouldRetry(unsent.size, runAttemptCount)) {
      prefs.edit().putString("ids-$key", ids.joinToString(","))
        .putString("refused-$key", refused.joinToString("\n")).apply()
      return Result.retry()
    }
    prefs.edit().remove("ids-$key").remove("refused-$key").apply()
    val note = NovaShare.notSentNote(unsent.map { NovaShare.originalName(it.name) }, refused)
    unsent.forEach { it.delete() }
    if (ids.isEmpty() || server == null) {
      NovaShare.toast(context, note ?: "Envoi impossible : Nova est injoignable, ou a refusé le fichier.")
      return Result.failure()
    }
    note?.let { NovaShare.toast(context, it) }
    NovaShare.open(context, server, NovaShare.sharePath(ids, title))
    return Result.success()
  }
}
