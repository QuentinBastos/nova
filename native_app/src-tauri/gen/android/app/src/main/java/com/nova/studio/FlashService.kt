package com.nova.studio

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.webkit.CookieManager
import androidx.annotation.OptIn
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.DefaultMediaNotificationProvider
import androidx.media3.session.MediaController
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import androidx.media3.session.SessionToken
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import com.google.common.util.concurrent.MoreExecutors
import java.text.SimpleDateFormat
import java.util.Locale

/**
 * Flash info parlé joué par l'appli elle-même (Media3) : il continue écran éteint ou appli fermée, avec ses
 * commandes sur l'écran verrouillé, dans les notifications et sur les écouteurs, comme une musique. La vue web ne le
 * peut pas (Android coupe son son en arrière-plan et n'affiche pas ses commandes). L'audio vient de Nova
 * (backend/api/flash/<id>/audio), avec le cookie d'appairage de la vue web, comme NovaHttp ; ou du fichier déjà
 * téléchargé à l'arrivée de la notification (NovaFlashFiles), pour l'écouter sans réseau.
 */
@OptIn(UnstableApi::class)
class FlashService : MediaSessionService() {
  private var session: MediaSession? = null

  override fun onCreate() {
    super.onCreate()
    val http = DefaultHttpDataSource.Factory()
      .setConnectTimeoutMs(15000)
      .setReadTimeoutMs(20000)
      .setDefaultRequestProperties(cookieHeader(this))
    val player = ExoPlayer.Builder(this)
      // Fichier déjà sur le téléphone, ou Nova par le réseau.
      .setMediaSourceFactory(DefaultMediaSourceFactory(DefaultDataSource.Factory(this, http)))
      // Parole : Android baisse la musique pendant une annonce, met en pause sur un appel, et s'arrête si les
      // écouteurs sont débranchés.
      .setAudioAttributes(
        AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_SPEECH).build(),
        true,
      )
      .setHandleAudioBecomingNoisy(true)
      .build()
    player.addListener(object : Player.Listener {
      // Lancé depuis la notification, l'appli n'est pas à l'écran : un échec doit se voir, pas rester muet.
      override fun onPlayerError(error: PlaybackException) {
        val item = player.currentMediaItem ?: return
        if (item.mediaMetadata.extras?.getBoolean(NovaFlash.EXTRA_FROM_NOTIFICATION) == true) {
          player.clearMediaItems()
          ServiceCompat.stopForeground(this@FlashService, ServiceCompat.STOP_FOREGROUND_REMOVE)
          NovaFlash.announceFailure(this@FlashService, item.mediaId)
          stopSelf()
        }
      }
    })
    // Toucher la commande (notifications, écran verrouillé) rouvre Nova.
    val open = PendingIntent.getActivity(
      this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
      PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
    session = MediaSession.Builder(this, player).setCallback(Callback()).setSessionActivity(open).build()
    setMediaNotificationProvider(
      DefaultMediaNotificationProvider.Builder(this).build().apply { setSmallIcon(R.drawable.ic_stat_nova) },
    )
  }

  /** Les éléments arrivent du Studio par un MediaController, qui ne transmet pas leur adresse : refaite ici. */
  private inner class Callback : MediaSession.Callback {
    override fun onAddMediaItems(
      mediaSession: MediaSession,
      controller: MediaSession.ControllerInfo,
      mediaItems: MutableList<MediaItem>,
    ): ListenableFuture<MutableList<MediaItem>> {
      val items = mediaItems.mapNotNull { item ->
        NovaFlash.source(this@FlashService, item.mediaId)?.let { item.buildUpon().setUri(it).build() }
      }.toMutableList()
      return Futures.immediateFuture(items)
    }
  }

  /**
   * « Écouter » de la notification. Android refuse le son à une appli en arrière-plan qui n'a pas encore de service
   * au premier plan : Media3 n'y passe qu'une fois la lecture partie, et elle restait en pause. Le service y passe
   * donc d'abord lui-même ; la commande de lecture de Media3 (même numéro) prend ensuite la place de ce texte.
   */
  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    if (intent?.action != ACTION_LISTEN) return super.onStartCommand(intent, flags, startId)
    ServiceCompat.startForeground(
      this, DefaultMediaNotificationProvider.DEFAULT_NOTIFICATION_ID, preparing(),
      if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK else 0,
    )
    val id = intent.getStringExtra(EXTRA_FLASH).orEmpty()
    // Sans contrôleur (le Studio en ouvre un), Media3 ne connaît pas encore la session : ses commandes (pause,
    // avance, écran verrouillé) n'apparaîtraient pas.
    session?.let { if (!isSessionAdded(it)) addSession(it) }
    val player = session?.player
    val item = NovaFlash.item(this, id, NovaFlash.spoken(id), fromNotification = true)
    if (player == null || item == null) {
      ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
      stopSelf()
      return START_NOT_STICKY
    }
    player.setMediaItem(item)
    player.prepare()
    player.play()
    NovaPush.cancel(this, intent.getStringExtra(EXTRA_TAG), intent.getIntExtra(EXTRA_NOTIFICATION, 0))
    return START_NOT_STICKY
  }

  private fun preparing(): Notification {
    val channel = DefaultMediaNotificationProvider.DEFAULT_CHANNEL_ID
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
      getSystemService(NotificationManager::class.java)
        .createNotificationChannel(NotificationChannel(channel, "Lecture du flash", NotificationManager.IMPORTANCE_LOW))
    }
    return NotificationCompat.Builder(this, channel)
      .setSmallIcon(R.drawable.ic_stat_nova)
      .setContentTitle("Flash info")
      .setContentText("La lecture commence…")
      .setSilent(true)
      .build()
  }

  companion object {
    private const val ACTION_LISTEN = "com.nova.studio.LISTEN"
    private const val EXTRA_FLASH = "nova_flash"
    private const val EXTRA_TAG = "nova_tag"
    private const val EXTRA_NOTIFICATION = "nova_id"

    /** « Écouter » : le bouton touché autorise Android à démarrer la lecture, appli fermée comprise. */
    fun listenIntent(context: Context, flash: String, tag: String?, notification: Int): PendingIntent {
      val intent = Intent(context, FlashService::class.java)
        .setAction(ACTION_LISTEN)
        .putExtra(EXTRA_FLASH, flash)
        .putExtra(EXTRA_TAG, tag)
        .putExtra(EXTRA_NOTIFICATION, notification)
      val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
      return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
        PendingIntent.getForegroundService(context, notification, intent, flags)
      } else PendingIntent.getService(context, notification, intent, flags)
    }
  }

  override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? = session

  /** Appli balayée pendant une pause : le service s'arrête ; en lecture, le flash continue. */
  override fun onTaskRemoved(rootIntent: android.content.Intent?) {
    val player = session?.player
    if (player == null || !player.playWhenReady || player.mediaItemCount == 0) stopSelf()
  }

  override fun onDestroy() {
    session?.run {
      player.release()
      release()
    }
    session = null
    super.onDestroy()
  }

  private fun cookieHeader(context: Context): Map<String, String> {
    val server = NovaPush.server(context) ?: return emptyMap()
    val cookie = CookieManager.getInstance().getCookie(server) ?: return emptyMap()
    return mapOf("Cookie" to cookie)
  }
}

/** Lancement du flash depuis le Studio (`/__nova_shell__/flash`, PushPlugin.playFlash) ou depuis sa notification
 * (« Écouter », FlashService.onStartCommand). */
object NovaFlash {
  const val EXTRA_FROM_NOTIFICATION = "nova_from_notification"
  private val ID = Regex("^\\d{8}-\\d{4}$")
  private val LINK = Regex("^/\\?(?:[^#]*&)?flash=([^&#]*)")

  /** Bulletin annoncé par une notification, lu dans son lien (« /?flash=20261223-0700 ») ; null sinon. */
  fun idFromUrl(url: String): String? = LINK.find(url)?.groupValues?.get(1)?.takeIf { validId(it) }

  /** Notification du flash (backend/alerts.py : étiquette « flash »), à la place de l'annonce. */
  const val TAG = "flash"

  /** « Écouter » n'a rien pu lire : la notification le dit et garde le bouton pour un nouvel essai. */
  fun announceFailure(context: Context, id: String) {
    NovaPush.show(context, org.json.JSONObject()
      .put("title", "Flash info non lu")
      .put("body", "Nova est injoignable et ce flash n'est pas sur le téléphone. Réessaie quand le réseau revient.")
      .put("url", "/?flash=$id")
      .put("tag", TAG))
  }

  fun validId(id: String): Boolean = ID.matches(id)

  fun audioPath(id: String): String = "backend/api/flash/$id/audio"

  /** La planète de Nova en grand sur l'écran verrouillé, comme une pochette d'album. */
  private fun artwork(context: Context): ByteArray? = try {
    val icon = BitmapFactory.decodeResource(context.resources, R.mipmap.ic_launcher)
    java.io.ByteArrayOutputStream().also { icon.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
      .toByteArray()
  } catch (_: Exception) {
    null
  }

  /** Où lire le bulletin : le fichier déjà sur le téléphone, sinon Nova. Null : identifiant faux ou Nova inconnue. */
  fun source(context: Context, id: String): Uri? {
    if (!validId(id)) return null
    NovaFlashFiles.saved(NovaFlashFiles.dir(context), id)?.let { return Uri.fromFile(it) }
    return NovaPush.server(context)?.let { Uri.parse(NovaPush.withSlash(it) + audioPath(id)) }
  }

  /** « mercredi 23 décembre, 7 h 00 », lu dans l'identifiant (sa date), comme le dit le Studio. */
  fun spoken(id: String): String = if (!validId(id)) "" else try {
    val at = SimpleDateFormat("yyyyMMdd-HHmm", Locale.ROOT).apply { isLenient = false }.parse(id)!!
    SimpleDateFormat("EEEE d MMMM, H 'h' mm", Locale.FRENCH).format(at)
  } catch (_: java.text.ParseException) {
    ""
  }

  fun item(context: Context, id: String, subtitle: String, fromNotification: Boolean): MediaItem? {
    val uri = source(context, id) ?: return null
    val meta = MediaMetadata.Builder()
      .setTitle("Flash info")
      .setArtist("Nova")
      .setAlbumTitle(subtitle.take(80))
      .setArtworkData(artwork(context), MediaMetadata.PICTURE_TYPE_FRONT_COVER)
      .setExtras(Bundle().apply { putBoolean(EXTRA_FROM_NOTIFICATION, fromNotification) })
      .build()
    return MediaItem.Builder().setMediaId(id).setUri(uri).setMediaMetadata(meta).build()
  }

  /** Lit le bulletin `id` ; `subtitle` : « mardi 22 décembre, 7 h 00 », montré sous « Flash info ». */
  fun play(context: Context, id: String, subtitle: String, done: (Boolean) -> Unit) {
    val item = item(context, id, subtitle, fromNotification = false) ?: return done(false)
    val token = SessionToken(context, ComponentName(context, FlashService::class.java))
    val future = MediaController.Builder(context, token).buildAsync()
    future.addListener({
      val controller = try {
        future.get()
      } catch (_: Exception) {
        return@addListener done(false)
      }
      controller.setMediaItem(item)
      controller.prepare()
      controller.play()
      // La session vit dans le service : ce contrôleur ne sert plus qu'à lancer la lecture.
      controller.release()
      done(true)
    }, MoreExecutors.directExecutor())
  }
}
