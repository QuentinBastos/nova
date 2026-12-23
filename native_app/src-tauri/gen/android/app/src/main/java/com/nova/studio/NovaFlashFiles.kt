package com.nova.studio

import android.content.Context
import android.webkit.CookieManager
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.io.File
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.TimeUnit

/**
 * Flash info gardé sur le téléphone : téléchargé dès que sa notification arrive, pour l'écouter ensuite sans réseau
 * (métro, voiture) ou Nova injoignable. Les deux derniers seulement, dans les fichiers privés de l'appli.
 */
object NovaFlashFiles {
  private const val WORK = "nova-flash"
  private const val KEEP = 2

  /** Un bulletin de cinq minutes en WAV pèse une quinzaine de Mo : au-delà, ce n'est pas un flash. */
  private const val MAX_BYTES = 60L * 1024 * 1024

  fun dir(context: Context): File = File(context.filesDir, "flash")

  /** Le bulletin `id` s'il est entier sur le téléphone. */
  fun saved(dir: File, id: String): File? =
    if (!NovaFlash.validId(id)) null else File(dir, "$id.audio").takeIf { it.isFile && it.length() > 0 }

  /**
   * Écrit le bulletin `id`. À côté d'abord, puis renommé : un téléchargement coupé ne laisse jamais un flash
   * tronqué. `expected` : taille annoncée par Nova (-1 si elle ne la dit pas).
   */
  fun save(dir: File, id: String, input: InputStream, expected: Long): Boolean {
    if (!NovaFlash.validId(id) || expected > MAX_BYTES) return false
    if (!dir.isDirectory && !dir.mkdirs()) return false
    val part = File(dir, "$id.part")
    return try {
      var total = 0L
      part.outputStream().use { out ->
        val buffer = ByteArray(64 * 1024)
        while (true) {
          val n = input.read(buffer)
          if (n < 0) break
          total += n
          if (total > MAX_BYTES) return false
          out.write(buffer, 0, n)
        }
      }
      if (total == 0L || (expected >= 0 && total != expected)) return false
      part.renameTo(File(dir, "$id.audio")).also { if (it) prune(dir) }
    } catch (_: java.io.IOException) {
      false
    } finally {
      part.delete()
    }
  }

  /** Ne garde que les plus récents (l'identifiant est leur date). */
  fun prune(dir: File) {
    dir.listFiles { f -> f.name.endsWith(".audio") }.orEmpty()
      .sortedByDescending { it.name }.drop(KEEP).forEach { it.delete() }
  }

  /**
   * À l'arrivée de la notification, hors du fil principal. Tout de suite : Android laisse le réseau à l'appli
   * quelques secondes, même téléphone endormi. Le travail différé est posé avant : il prend le relais si le
   * processus est tué ou le réseau absent.
   */
  fun fetch(context: Context, id: String) {
    if (saved(dir(context), id) != null) return
    val work = WorkManager.getInstance(context)
    work.enqueueUniqueWork(WORK, ExistingWorkPolicy.REPLACE, OneTimeWorkRequest.Builder(NovaFlashWorker::class.java)
      .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
      .setInputData(Data.Builder().putString("id", id).build())
      .setInitialDelay(30, TimeUnit.SECONDS)
      .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 1, TimeUnit.MINUTES)
      .build())
    if (download(context, id) == Outcome.SAVED) work.cancelUniqueWork(WORK)
  }

  enum class Outcome { SAVED, RETRY, GONE }

  /** Ce que vaut une réponse de Nova : 404, le flash n'est plus gardé ; 401, appareil plus appairé : inutile d'insister. */
  fun outcome(code: Int, audio: Boolean, written: Boolean): Outcome = when {
    code == 200 && audio && written -> Outcome.SAVED
    code == 401 || code == 403 || code == 404 -> Outcome.GONE
    else -> Outcome.RETRY
  }

  /** Un seul téléchargement à la fois : l'immédiat et le différé écriraient dans le même fichier. */
  @Synchronized
  fun download(context: Context, id: String): Outcome {
    if (!NovaFlash.validId(id)) return Outcome.GONE
    if (saved(dir(context), id) != null) return Outcome.SAVED
    val server = NovaPush.server(context) ?: return Outcome.GONE
    var connection: HttpURLConnection? = null
    return try {
      connection = URL(NovaPush.withSlash(server) + NovaFlash.audioPath(id)).openConnection() as HttpURLConnection
      connection.connectTimeout = 8000
      connection.readTimeout = 8000
      CookieManager.getInstance().getCookie(server)?.let { connection.setRequestProperty("Cookie", it) }
      val code = connection.responseCode
      val audio = connection.contentType.orEmpty().startsWith("audio/")
      val length = connection.getHeaderField("Content-Length")?.toLongOrNull() ?: -1L
      val written = code == 200 && audio && connection.inputStream.use { save(dir(context), id, it, length) }
      outcome(code, audio, written)
    } catch (_: Exception) {
      Outcome.RETRY   // Nova injoignable (Tailscale coupé, réseau perdu en route)
    } finally {
      connection?.disconnect()
    }
  }
}

/** Second essai du téléchargement, quand le réseau est là ; abandonné après quelques heures (le flash se périme). */
class NovaFlashWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
  override fun doWork(): Result = when (NovaFlashFiles.download(applicationContext, inputData.getString("id").orEmpty())) {
    NovaFlashFiles.Outcome.SAVED -> Result.success()
    NovaFlashFiles.Outcome.GONE -> Result.failure()
    NovaFlashFiles.Outcome.RETRY -> if (runAttemptCount < 7) Result.retry() else Result.failure()
  }
}
