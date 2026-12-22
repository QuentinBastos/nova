package com.nova.studio

import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.webkit.CookieManager
import androidx.annotation.OptIn
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.util.UnstableApi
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

/**
 * Flash info parlé joué par l'appli elle-même (Media3) : il continue écran éteint ou appli fermée, avec ses
 * commandes sur l'écran verrouillé, dans les notifications et sur les écouteurs, comme une musique. La vue web ne le
 * peut pas (Android coupe son son en arrière-plan et n'affiche pas ses commandes). L'audio vient de Nova
 * (backend/api/flash/<id>/audio), avec le cookie d'appairage de la vue web, comme NovaHttp.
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
      .setMediaSourceFactory(DefaultMediaSourceFactory(http))
      // Parole : Android baisse la musique pendant une annonce, met en pause sur un appel, et s'arrête si les
      // écouteurs sont débranchés.
      .setAudioAttributes(
        AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_SPEECH).build(),
        true,
      )
      .setHandleAudioBecomingNoisy(true)
      .build()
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
      val server = NovaPush.server(this@FlashService)
      val items = mediaItems.mapNotNull { item ->
        if (server == null || !NovaFlash.validId(item.mediaId)) return@mapNotNull null
        item.buildUpon().setUri(Uri.parse(NovaPush.withSlash(server) + NovaFlash.audioPath(item.mediaId))).build()
      }.toMutableList()
      return Futures.immediateFuture(items)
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

/** Lancement du flash depuis le Studio (`/__nova_shell__/flash`, PushPlugin.playFlash). */
object NovaFlash {
  private val ID = Regex("^\\d{8}-\\d{4}$")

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

  /** Lit le bulletin `id` ; `subtitle` : « mardi 22 décembre, 7 h 00 », montré sous « Flash info ». */
  fun play(context: Context, id: String, subtitle: String, done: (Boolean) -> Unit) {
    if (!validId(id) || NovaPush.server(context) == null) return done(false)
    val token = SessionToken(context, ComponentName(context, FlashService::class.java))
    val future = MediaController.Builder(context, token).buildAsync()
    future.addListener({
      val controller = try {
        future.get()
      } catch (_: Exception) {
        return@addListener done(false)
      }
      val meta = MediaMetadata.Builder()
        .setTitle("Flash info")
        .setArtist("Nova")
        .setAlbumTitle(subtitle.take(80))
        .setArtworkData(artwork(context), MediaMetadata.PICTURE_TYPE_FRONT_COVER)
        .build()
      controller.setMediaItem(MediaItem.Builder().setMediaId(id).setMediaMetadata(meta).build())
      controller.prepare()
      controller.play()
      // La session vit dans le service : ce contrôleur ne sert plus qu'à lancer la lecture.
      controller.release()
      done(true)
    }, MoreExecutors.directExecutor())
  }
}
