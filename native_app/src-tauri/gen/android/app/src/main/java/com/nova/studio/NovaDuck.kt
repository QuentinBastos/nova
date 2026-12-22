package com.nova.studio

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Build
import android.os.Handler
import android.os.Looper

/**
 * Musique baissée pendant la conversation vocale (« Parler à Nova ») : l'appli demande à Android un accès au son
 * « passager, les autres peuvent continuer moins fort », comme le GPS qui parle par-dessus Spotify. Android baisse
 * alors la musique, puis la remet à son niveau quand l'appli rend la main. La vue web ne demande jamais rien à
 * Android pour son son : sans cela, la réponse de Nova se mélangeait à la musique à plein volume.
 *
 * Garde-fou : sans nouvelle demande de la page pendant 3 minutes (page rechargée, appli tuée au milieu), la main
 * est rendue d'elle-même, pour que la musique ne reste jamais baissée.
 */
object NovaDuck {
  private const val MAX_HOLD_MS = 3 * 60 * 1000L
  private val handler = Handler(Looper.getMainLooper())
  private var request: AudioFocusRequest? = null
  private var legacyHeld = false
  private val legacyListener = AudioManager.OnAudioFocusChangeListener { }
  private val release = Runnable { held(null, false) }

  /** `on` : baisser (ou garder baissée, ce qui repousse le garde-fou) ; faux : remettre la musique. */
  fun set(context: Context, on: Boolean) {
    handler.post { held(context.applicationContext, on) }
  }

  private var appContext: Context? = null

  private fun held(context: Context?, on: Boolean) {
    val ctx = context ?: appContext ?: return
    appContext = ctx
    val audio = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    handler.removeCallbacks(release)
    if (on) {
      if (request == null && !legacyHeld) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
          val r = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
            .setAudioAttributes(
              AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ASSISTANT)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build(),
            )
            .setOnAudioFocusChangeListener { }
            .build()
          if (audio.requestAudioFocus(r) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED) request = r
        } else {
          @Suppress("DEPRECATION")
          legacyHeld = audio.requestAudioFocus(
            legacyListener, AudioManager.STREAM_MUSIC, AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK,
          ) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
        }
      }
      handler.postDelayed(release, MAX_HOLD_MS)
      return
    }
    request?.let { audio.abandonAudioFocusRequest(it) }
    request = null
    if (legacyHeld) {
      @Suppress("DEPRECATION")
      audio.abandonAudioFocus(legacyListener)
      legacyHeld = false
    }
  }

  /** Vrai tant que la musique est baissée (pour les tests sur l'appareil). */
  fun holding(): Boolean = request != null || legacyHeld
}
