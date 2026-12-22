package com.nova.studio

import android.content.Context
import android.media.AudioManager
import android.os.Build

/**
 * Sortie du mode « appel » : quand la page de Nova ouvre le micro (dictée, conversation dans la vue web), le
 * navigateur intégré met Android en mode communication, et les écouteurs Bluetooth passent en profil « appel » :
 * musique muette dans les oreilles alors que Spotify joue toujours. Il ne l'en sort pas toujours une fois le micro
 * rendu. L'appli remet le son normal quand Nova passe en arrière-plan et quand la page rend le micro — jamais
 * pendant une conversation menée par l'appli (NovaTalkService), qui rend elle-même les écouteurs à la fin.
 */
object NovaAudio {
  fun reset(context: Context) {
    if (NovaTalkService.active) return
    val audio = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    runCatching {
      if (audio.mode != AudioManager.MODE_NORMAL) audio.mode = AudioManager.MODE_NORMAL
    }
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
      runCatching { audio.clearCommunicationDevice() }
    } else {
      @Suppress("DEPRECATION")
      runCatching { if (audio.isBluetoothScoOn) audio.stopBluetoothSco() }
    }
  }
}
