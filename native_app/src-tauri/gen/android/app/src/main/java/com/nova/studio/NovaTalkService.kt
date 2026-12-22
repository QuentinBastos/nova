package com.nova.studio

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.media.ToneGenerator
import android.os.Build
import android.os.IBinder
import android.webkit.CookieManager
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Conversation vocale menée par l'appli elle-même : elle marche écran verrouillé, téléphone dans la poche (la vue
 * web, elle, perd son micro dès que l'écran s'éteint). Lancée par l'appui long des écouteurs ou le geste de
 * l'assistant (VoiceActivity), ou par « Parler à Nova » dans l'appli. Un tour : bip, écoute (micro des écouteurs si
 * possible), fin de phrase (SilenceWatch), transcription par Nova (/api/voice/stt), réponse courte (/api/chat,
 * spoken), lue à voix haute (/api/voice/tts), musique baissée tout du long (NovaDuck). Puis la conversation se
 * coupe, comme Siri, sauf si Nova a posé une question : on réécoute alors. Rien dit pendant 7 s, « Terminer » dans la
 * notification, ou un nouvel appui long : fin.
 */
class NovaTalkService : Service() {
  @Volatile private var running = false
  private var worker: Thread? = null
  private var player: MediaPlayer? = null

  override fun onBind(intent: Intent?): IBinder? = null

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    if (intent?.action == ACTION_STOP || running) {
      // Deuxième appui long pendant une conversation : elle s'arrête.
      stop()
      return START_NOT_STICKY
    }
    ensureChannel(this)
    val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0
    ServiceCompat.startForeground(this, NOTIFICATION_ID, notification("Nova t'écoute…"), type)
    running = true
    worker = Thread({ loop() }, "nova-talk").also { it.start() }
    return START_NOT_STICKY
  }

  override fun onDestroy() {
    running = false
    player?.release()
    player = null
    // Filet : écouteurs rendus à la musique même si l'écoute a été interrompue en route.
    releaseHeadsetMic(getSystemService(Context.AUDIO_SERVICE) as AudioManager)
    NovaDuck.set(this, false)
    super.onDestroy()
  }

  private fun stop() {
    running = false
    player?.let { runCatching { it.stop() } }
    worker?.interrupt()
    ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
    stopSelf()
  }

  // ------------------------------------------------------------------ boucle d'un tour

  private fun loop() {
    var conversation: String? = null
    // Pendant qu'on parle, Nova charge ses modèles (chat sur le PC, mémoire, voix) : premier tour bien plus court.
    Thread({ runCatching { warm() } }, "nova-talk-warm").start()
    try {
      while (running) {
        NovaDuck.set(this, true)                       // repousse aussi le garde-fou de 3 min
        status("Nova t'écoute…")
        beep(ToneGenerator.TONE_PROP_BEEP)
        val heard = listen() ?: break                  // rien dit : fin
        if (!running) break
        status("Nova réfléchit…")
        NovaDuck.set(this, true)
        val said = transcribe(heard)
        if (said.isBlank()) continue
        val reply = ask(said, conversation)
        conversation = reply.conversationId ?: conversation
        val text = reply.error?.let { "Désolée, $it." } ?: TalkText.speakable(reply.reply())
        if (!running) break
        if (text.isNotBlank()) {
          status("Nova te répond…")
          NovaDuck.set(this, true)
          say(text)
        }
        // Comme Siri : Nova a fait ce qu'on lui a dit, le micro se coupe ; il ne se rouvre que pour une question.
        if (reply.error != null || !TalkText.expectsAnswer(text)) break
      }
    } catch (_: InterruptedException) {
      // « Terminer »
    } catch (e: Exception) {
      // Nova injoignable, micro refusé : son d'erreur, puis fin (la page de l'appli dit pourquoi, au besoin).
      runCatching { beep(ToneGenerator.TONE_PROP_NACK) }
      android.util.Log.w("NovaTalk", "conversation vocale", e)
    }
    if (running) {
      beep(ToneGenerator.TONE_PROP_ACK)
      running = false
    }
    NovaDuck.set(this, false)
    ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
    stopSelf()
  }

  // ------------------------------------------------------------------ micro

  /** Écoute jusqu'à la fin de la phrase : l'enregistrement (16 bits, 16 kHz), ou null si rien n'a été dit. */
  private fun listen(): ByteArray? {
    if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
      throw IllegalStateException("micro non autorisé")
    }
    val audio = getSystemService(Context.AUDIO_SERVICE) as AudioManager
    val headset = useHeadsetMic(audio)
    var rec: AudioRecord? = null
    val frame = RATE / 10                              // 100 ms
    val pcm = ByteArrayOutputStream()
    val buf = ShortArray(frame)
    val watch = SilenceWatch()
    try {
      val min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
      val source = if (headset) MediaRecorder.AudioSource.VOICE_COMMUNICATION else MediaRecorder.AudioSource.VOICE_RECOGNITION
      @Suppress("MissingPermission")
      rec = AudioRecord(source, RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(min, frame * 4))
      rec.startRecording()
      val deadline = System.currentTimeMillis() + MAX_LISTEN_MS
      while (running && System.currentTimeMillis() < deadline) {
        var got = 0
        while (got < frame && running) {
          val n = rec.read(buf, got, frame - got)
          if (n <= 0) throw IllegalStateException("micro indisponible ($n)")
          got += n
        }
        val bytes = ByteArray(got * 2)
        for (i in 0 until got) {
          bytes[2 * i] = buf[i].toInt().toByte()
          bytes[2 * i + 1] = (buf[i].toInt() shr 8).toByte()
        }
        pcm.write(bytes)
        when (watch.feed(SilenceWatch.rms(buf, got))) {
          Verdict.DONE -> return pcm.toByteArray()
          Verdict.NOTHING -> return null
          Verdict.LISTENING -> Unit
        }
      }
      return if (running) pcm.toByteArray() else null
    } finally {
      rec?.let {
        runCatching { it.stop() }
        it.release()
      }
      // Écouteurs rendus à la musique quoi qu'il arrive (erreur, « Terminer », appli fermée) : sinon ils restaient en
      // mode « appel », musique muette dans les oreilles.
      if (headset) releaseHeadsetMic(audio)
    }
  }

  private fun releaseHeadsetMic(audio: AudioManager) {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) runCatching { audio.clearCommunicationDevice() }
  }

  /** Micro des écouteurs Bluetooth (téléphone dans la poche, vent) : vrai s'il est pris pour cette écoute. */
  private fun useHeadsetMic(audio: AudioManager): Boolean {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return false
    val device = audio.availableCommunicationDevices.firstOrNull {
      it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO || it.type == AudioDeviceInfo.TYPE_BLE_HEADSET
    } ?: return false
    return runCatching { audio.setCommunicationDevice(device) }.getOrDefault(false)
  }

  // ------------------------------------------------------------------ Nova

  private fun server(): String = NovaPush.server(this)?.let { NovaPush.withSlash(it) }
    ?: throw IllegalStateException("adresse de Nova inconnue")

  private fun open(path: String, timeoutMs: Int): HttpURLConnection {
    val server = server()
    val c = URL(server + path).openConnection() as HttpURLConnection
    c.connectTimeout = 15000
    c.readTimeout = timeoutMs
    c.setRequestProperty("X-Nova", "1")
    CookieManager.getInstance().getCookie(server)?.let { c.setRequestProperty("Cookie", it) }
    return c
  }

  private fun warm() {
    val c = open("backend/api/voice/preload", 15000)
    c.requestMethod = "POST"
    c.doOutput = true
    c.setRequestProperty("Content-Type", "application/json")
    c.outputStream.use { it.write("{}".toByteArray()) }
    c.responseCode
    c.disconnect()
  }

  private fun transcribe(pcm: ByteArray): String {
    val boundary = "nova" + System.nanoTime()
    val c = open("backend/api/voice/stt", 60000)
    c.requestMethod = "POST"
    c.doOutput = true
    c.setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
    c.outputStream.use { out ->
      out.write("--$boundary\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"parole.wav\"\r\n".toByteArray())
      out.write("Content-Type: audio/wav\r\n\r\n".toByteArray())
      out.write(Wav.encode(pcm, RATE))
      out.write("\r\n--$boundary--\r\n".toByteArray())
    }
    val code = c.responseCode
    val body = (if (code < 400) c.inputStream else c.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
    c.disconnect()
    if (code != 200) throw IllegalStateException("transcription : $code")
    return JSONObject(body).optString("text").trim()
  }

  private fun ask(text: String, conversation: String?): ReplyStream {
    val c = open("backend/api/chat", 300000)
    c.requestMethod = "POST"
    c.doOutput = true
    c.setRequestProperty("Content-Type", "application/json")
    val body = JSONObject().put("text", text).put("spoken", true)
    conversation?.let { body.put("conversation_id", it) }
    c.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
    val stream = ReplyStream()
    if (c.responseCode != 200) throw IllegalStateException("chat : ${c.responseCode}")
    c.inputStream.bufferedReader(Charsets.UTF_8).useLines { lines ->
      for (line in lines) {
        if (!running) break
        stream.line(line)
      }
    }
    c.disconnect()
    return stream
  }

  /** Lit `text` par la voix de Nova (Kokoro, /api/voice/tts) et attend la fin. */
  private fun say(text: String) {
    val c = open("backend/api/voice/tts", 60000)
    c.requestMethod = "POST"
    c.doOutput = true
    c.setRequestProperty("Content-Type", "application/json")
    c.outputStream.use { it.write(JSONObject().put("text", text).toString().toByteArray(Charsets.UTF_8)) }
    if (c.responseCode != 200) throw IllegalStateException("voix : ${c.responseCode}")
    val file = File(cacheDir, "nova-reponse.wav")
    c.inputStream.use { input -> file.outputStream().use { input.copyTo(it) } }
    c.disconnect()
    val done = CountDownLatch(1)
    val mp = MediaPlayer()
    player = mp
    try {
      mp.setAudioAttributes(
        AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
          .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build(),
      )
      mp.setDataSource(file.path)
      mp.setOnCompletionListener { done.countDown() }
      mp.setOnErrorListener { _, _, _ -> done.countDown(); true }
      mp.prepare()
      mp.start()
      while (running && !done.await(200, TimeUnit.MILLISECONDS)) Unit
    } finally {
      player = null
      mp.release()
      file.delete()
    }
  }

  // ------------------------------------------------------------------ bips et notification

  private fun beep(tone: Int) {
    runCatching {
      val g = ToneGenerator(AudioManager.STREAM_MUSIC, 70)
      g.startTone(tone, 150)
      Thread.sleep(220)
      g.release()
    }
  }

  private fun notification(text: String): Notification {
    val stopIntent = PendingIntent.getService(
      this, 1, Intent(this, NovaTalkService::class.java).setAction(ACTION_STOP),
      PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
    val openIntent = PendingIntent.getActivity(
      this, 2, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
      PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
    return NotificationCompat.Builder(this, CHANNEL)
      .setSmallIcon(R.drawable.ic_stat_nova)
      .setContentTitle("Conversation avec Nova")
      .setContentText(text)
      .setOngoing(true)
      .setOnlyAlertOnce(true)
      .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
      .setContentIntent(openIntent)
      .addAction(0, "Terminer", stopIntent)
      .build()
  }

  private fun status(text: String) {
    val manager = getSystemService(NotificationManager::class.java)
    runCatching { manager.notify(NOTIFICATION_ID, notification(text)) }
  }

  companion object {
    const val ACTION_STOP = "com.nova.studio.TALK_STOP"
    private const val CHANNEL = "nova-talk"
    private const val NOTIFICATION_ID = 0x7A1C
    private const val RATE = 16000
    private const val MAX_LISTEN_MS = 45000L

    fun ensureChannel(context: Context) {
      if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
      val manager = context.getSystemService(NotificationManager::class.java)
      if (manager.getNotificationChannel(CHANNEL) == null) {
        manager.createNotificationChannel(
          NotificationChannel(CHANNEL, "Conversation vocale", NotificationManager.IMPORTANCE_LOW).apply {
            description = "Nova t'écoute ou te répond (écran verrouillé compris)"
            setSound(null, null)
          },
        )
      }
    }

    /** Micro autorisé et Nova connue : la conversation peut se faire sans la page. */
    fun ready(context: Context): Boolean =
      ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED &&
        NovaPush.server(context) != null

    /** Démarre (ou arrête, si elle est en cours) une conversation : depuis une activité au premier plan. */
    fun toggle(context: Context) {
      ContextCompat.startForegroundService(context, Intent(context, NovaTalkService::class.java))
    }

    /** Écouteurs branchés (Bluetooth ou filaires) : c'est bien la personne qui les porte qui parle. */
    fun headsetConnected(context: Context): Boolean {
      val audio = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
      val kinds = setOf(
        AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLUETOOTH_SCO, AudioDeviceInfo.TYPE_WIRED_HEADSET,
        AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_USB_HEADSET,
      ) + if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) setOf(AudioDeviceInfo.TYPE_BLE_HEADSET) else emptySet()
      return audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS).any { it.type in kinds }
    }
  }
}
