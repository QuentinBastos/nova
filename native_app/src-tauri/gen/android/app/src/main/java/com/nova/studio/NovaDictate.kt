package com.nova.studio

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.webkit.WebView
import androidx.annotation.RequiresApi
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayOutputStream
import java.lang.ref.WeakReference
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Dictée du chat par le téléphone (bouton micro de la page, adresse « dictate » de src/update.rs) : l'appli ouvre le
 * micro elle-même, sans mode « appel » (la musique des écouteurs ne change pas de canal), et la reconnaissance du
 * téléphone (PhoneSpeech.kt) écrit le texte pendant qu'on parle. À la fin, l'enregistrement entier part une fois à la
 * machine maison, dont le texte, plus juste, le remplace ; injoignable, le texte du téléphone reste.
 *
 * Sans reconnaissance prête (téléphone, langue, modèle pas encore là, micro pas autorisé), `start` rend faux et la
 * page dicte comme avant. L'enregistrement reste en mémoire et n'est jamais écrit sur le téléphone.
 */
object NovaDictate {
  private const val MAX_MS = 125_000L          // la page arrête à 120 s
  private const val READY_MS = 1200L
  private val main = Handler(Looper.getMainLooper())
  private val scope = CoroutineScope(
    SupervisorJob() + Dispatchers.IO +
      CoroutineExceptionHandler { _, e -> android.util.Log.w("NovaDictate", "dictée", e) },
  )

  // Sur le fil principal seulement.
  @Volatile private var speech: Deferred<PhoneSpeech?>? = null
  private var current: Dictation? = null
  private var waiting: String? = null
  private var downloadTried = false
  private val health = DictateHealth()
  private var visible = true

  private fun micAllowed(context: Context) =
    ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

  @RequiresApi(Build.VERSION_CODES.S)
  private fun lookUp(): Deferred<PhoneSpeech?> = speech ?: scope.async { PhoneSpeech.find() }.also { speech = it }

  /** Au lancement de l'appli : ce que le téléphone sait faire est cherché d'avance, la première dictée n'attend pas. */
  fun prepare(context: Context) {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return
    main.postDelayed({ if (micAllowed(context)) lookUp() }, 3000)
  }

  /** `done` vrai : le micro est ouvert, la page attend les évènements « dictate-text » puis « dictate-end ». */
  fun start(context: Context, id: String, view: WeakReference<WebView>?, done: (Boolean) -> Unit) {
    val app = context.applicationContext
    main.post {
      if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S || health.broken || !visible || current != null || NovaTalkService.active ||
        !micAllowed(app)
      ) {
        done(false)
        return@post
      }
      // Même Nova que celle de l'appli : sinon la page n'aurait jamais ses réponses (tell).
      val server = NovaPush.server(app)?.let { NovaPush.withSlash(it) }
      if (server == null || view?.get()?.url?.startsWith(server) != true) {
        done(false)
        return@post
      }
      waiting = id
      val found = lookUp()
      scope.launch {
        val ready = withTimeoutOrNull(READY_MS) { runCatching { found.await() }.getOrNull() }
        main.post {
          val wanted = waiting == id && current == null
          if (waiting == id) waiting = null
          val dictation = if (ready != null && wanted) Dictation(app, id, ready, view) else null
          if (dictation != null && dictation.begin()) {
            current = dictation
            done(true)
          } else {
            done(false)
          }
          if (dictation == null) download(app)
        }
      }
    }
  }

  fun stop(id: String) {
    main.post { current?.takeIf { it.id == id }?.end(keep = true) }
  }

  fun cancel(id: String) {
    main.post {
      if (waiting == id) waiting = null
      current?.takeIf { it.id == id }?.end(keep = false)
    }
  }

  /** Nova de nouveau à l'écran. */
  fun foreground() {
    main.post { visible = true }
  }

  /** Nova passe en arrière-plan : le micro est rendu, ce qui a été dit est gardé, et rien ne démarre derrière. */
  fun background() {
    main.post {
      visible = false
      waiting = null                                        // micro pas encore ouvert : il ne s'ouvrira pas
      current?.end(keep = true)
    }
  }

  /** La conversation vocale prend le micro. */
  fun yield() {
    main.post {
      waiting = null
      current?.end(keep = true)
    }
  }

  /** Une fois par lancement, après une dictée : le téléphone va chercher son meilleur modèle français (Wi-Fi). */
  private fun download(context: Context) {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S || downloadTried) return
    downloadTried = true
    scope.launch {
      val have = speech?.let { runCatching { it.await() }.getOrNull() }
      val better = PhoneSpeech.download(context, have != null)
      main.post {
        if (better == null) downloadTried = false            // pas de Wi-Fi : à la prochaine dictée
        else if (better) speech = null                       // nouveau modèle : cherché de nouveau
      }
    }
  }

  @RequiresApi(Build.VERSION_CODES.S)
  private class Dictation(
    private val context: Context,
    val id: String,
    private val speech: PhoneSpeech,
    private val view: WeakReference<WebView>?,
  ) {
    private val heard = DictateText()
    private val pcm = ByteArrayOutputStream()
    private val queue = LinkedBlockingQueue<ByteArray>()
    private val ending = AtomicBoolean(false)
    @Volatile private var recording = true
    @Volatile private var failed = false
    private var recorder: Thread? = null
    private var listening: Job? = null
    private var closed = false
    private var absent = 0
    private var beganAt = 0L
    private var spokenMs = 0L
    private var shown = ""
    private val showLater = Runnable { show() }
    private val watch = object : Runnable {
      override fun run() {
        if (!recording) return
        val page = view?.get() ?: return end(keep = false)
        // Compté avant la réponse : une page figée ne répond pas du tout.
        if (absent >= 3) return end(keep = false)
        absent++
        page.evaluateJavascript(DictatePage.waiting(id)) { answer -> if (answer == "true") absent = 0 }
        main.postDelayed(this, 1000)
      }
    }
    private val tooLong = Runnable { end(keep = true) }

    @SuppressLint("MissingPermission")
    fun begin(): Boolean {
      val frame = NovaVoice.RATE / 10                       // 100 ms
      val min = AudioRecord.getMinBufferSize(
        NovaVoice.RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
      )
      // Micro du téléphone, réglé pour la reconnaissance : jamais celui des écouteurs, ni le mode « appel ».
      val mic = runCatching {
        AudioRecord(
          MediaRecorder.AudioSource.VOICE_RECOGNITION, NovaVoice.RATE, AudioFormat.CHANNEL_IN_MONO,
          AudioFormat.ENCODING_PCM_16BIT, maxOf(min, frame * 8),
        )
      }.getOrNull() ?: return false
      runCatching { mic.startRecording() }
      if (mic.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
        mic.release()
        return false
      }
      NovaDuck.set(context, true)
      beganAt = System.currentTimeMillis()
      recorder = Thread({ record(mic, frame * 2) }, "nova-dictee").also { it.start() }
      listening = scope.launch { recognize() }
      main.postDelayed(watch, 1000)
      main.postDelayed(tooLong, MAX_MS)
      return true
    }

    private fun record(mic: AudioRecord, bytes: Int) {
      try {
        while (recording) {
          val chunk = ByteArray(bytes)
          var got = 0
          while (got < bytes && recording) {
            val n = mic.read(chunk, got, bytes - got)
            if (n <= 0) {
              main.post { end(keep = true) }                // micro pris par un appel : ce qui est dit est gardé
              return
            }
            got += n
          }
          val part = if (got == bytes) chunk else chunk.copyOf(got)
          pcm.write(part)
          queue.put(part)
        }
      } finally {
        runCatching { mic.stop() }
        mic.release()
      }
    }

    // ---------------------------------------------------------------- reconnaissance du téléphone

    private suspend fun recognize() {
      val retry = DictateRetry()
      while (recording || queue.isNotEmpty()) {
        val before = heard.text
        val began = System.currentTimeMillis()
        val (read, write) = ParcelFileDescriptor.createPipe()
        val open = AtomicBoolean(true)
        Thread({ feed(write, open) }, "nova-dictee-son").also { it.isDaemon = true }.start()
        val ok = try {
          speech.listen(read, { heard.partial(it); changed() }, { heard.final(it); changed() })
        } catch (e: CancellationException) {
          throw e                                           // dictée finie
        } catch (e: Exception) {
          android.util.Log.w("NovaDictate", "reconnaissance du téléphone", e)
          false
        } finally {
          open.set(false)
        }
        heard.settle()
        if (!recording) break
        if (!ok || !retry.again(heard.text != before, System.currentTimeMillis() - began)) {
          failed = true                                     // l'enregistrement continue : la machine maison le lira
          break
        }
      }
    }

    /** Donne le son au téléphone au rythme de la parole : un retard se rattrape deux fois plus vite, pas d'un coup. */
    private fun feed(pipe: ParcelFileDescriptor, open: AtomicBoolean) {
      try {
        ParcelFileDescriptor.AutoCloseOutputStream(pipe).use { out ->
          while (open.get()) {
            val part = queue.poll(50, TimeUnit.MILLISECONDS)
            if (part == null) {
              if (!recording) break
              continue
            }
            out.write(part)
            if (queue.isNotEmpty()) Thread.sleep(50)
          }
        }
      } catch (_: java.io.IOException) {
        // La reconnaissance a fermé son côté : elle a fini, recognize() la relance s'il le faut.
      }
    }

    // ---------------------------------------------------------------- page

    private fun changed() {
      main.removeCallbacks(showLater)
      main.postDelayed(showLater, 60)
    }

    private fun show() {
      val text = heard.text
      if (closed || text.isEmpty() || text == shown) return
      shown = text
      tell("dictate-text", mapOf("text" to text))
    }

    private fun tell(action: String, values: Map<String, Any>) {
      val page = view?.get() ?: return
      // Jamais le texte dicté à une autre page que Nova.
      val server = NovaPush.server(context)?.let { NovaPush.withSlash(it) } ?: return
      if (page.url?.startsWith(server) != true) return
      page.evaluateJavascript(DictatePage.event(action, id, values), null)
    }

    /** Fil principal. `keep` faux : tout est jeté, rien n'est envoyé. */
    fun end(keep: Boolean) {
      if (!ending.compareAndSet(false, true)) return
      recording = false
      spokenMs = System.currentTimeMillis() - beganAt
      main.removeCallbacks(watch)
      main.removeCallbacks(tooLong)
      // Conversation vocale qui commence : elle garde la musique baissée.
      if (!NovaTalkService.active) NovaDuck.set(context, false)
      scope.launch {
        var reread: String? = null
        var error = "erreur de l'appli"
        try {
          recorder?.join(1000)
          if (keep) {
            try {
              reread = NovaVoice.transcribe(context, pcm.toByteArray(), connectMs = 5000, totalMs = 90_000)
            } catch (e: Exception) {
              error = if (e is java.io.IOException) "Nova injoignable" else e.message ?: "erreur"
            }
            // Pas relu : le texte du téléphone reste, avec ses derniers mots s'ils arrivent encore.
            if (reread == null) withTimeoutOrNull(1500) { listening?.join() }
          } else {
            queue.clear()
          }
          speech.stop()
          // Finie pour de bon avant la dictée suivante, qui se sert de la même reconnaissance.
          withTimeoutOrNull(1000) { listening?.cancelAndJoin() }
          heard.settle()
        } finally {
          main.post { close(if (keep) DictateEnd.of(heard.text, reread, error) else null, reread) }
        }
      }
    }

    private fun close(result: DictateEnd?, reread: String?) {
      health.note(failed || DictateEnd.deaf(heard.text, reread, spokenMs), heard.text.isNotBlank())
      closed = true
      current = null
      tell(
        "dictate-end",
        mapOf(
          "text" to (result?.text ?: ""), "sure" to (result?.sure ?: true), "error" to (result?.error ?: ""),
          "cancelled" to (result == null),
        ),
      )
      download(context)
    }
  }
}
