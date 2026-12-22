package com.nova.studio

import android.Manifest
import android.app.Activity
import android.bluetooth.BluetoothClass
import android.bluetooth.BluetoothDevice
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters

/**
 * Écouteurs connectés au téléphone : on va sans doute parler à Nova. L'appli lui demande aussitôt de charger ses
 * modèles (/api/voice/preload : chat sur le PC, mémoire, voix), pour que le premier appui long ne fasse plus attendre
 * ~20 s le temps que le modèle remonte sur la carte graphique. Au plus une fois toutes les 10 minutes ; rien sans
 * adresse de Nova.
 *
 * Android ne prévient d'une connexion Bluetooth qu'avec l'autorisation « appareils à proximité »
 * (BLUETOOTH_CONNECT, Android 12 et plus), demandée au premier « Parler à Nova » (ask()).
 */
class NovaHeadsetReceiver : BroadcastReceiver() {
  override fun onReceive(context: Context, intent: Intent) {
    if (intent.action != BluetoothDevice.ACTION_ACL_CONNECTED) return
    if (!NovaHeadset.isAudio(intent)) return
    NovaHeadset.warmSoon(context)
  }
}

object NovaHeadset {
  private const val WORK = "nova-warm"
  private const val PREFS = "nova-headset"
  const val MIN_GAP_MS = 10 * 60 * 1000L

  /** Écouteurs, casque, voiture : un appareil audio. Classe inconnue (autorisation refusée) : on préchauffe quand
   *  même, c'est sans conséquence. */
  fun isAudio(intent: Intent): Boolean {
    val device: BluetoothDevice? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
      intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE, BluetoothDevice::class.java)
    } else {
      @Suppress("DEPRECATION")
      intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE)
    }
    val major = try {
      device?.bluetoothClass?.majorDeviceClass
    } catch (_: SecurityException) {
      null
    }
    return major == null || major == BluetoothClass.Device.Major.AUDIO_VIDEO
  }

  /** Vrai si un préchauffage doit partir maintenant (pas d'autre dans les 10 dernières minutes). */
  fun due(lastMs: Long, nowMs: Long): Boolean = lastMs <= 0 || nowMs - lastMs >= MIN_GAP_MS

  fun warmSoon(context: Context) {
    if (NovaPush.server(context) == null) return
    val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    val now = System.currentTimeMillis()
    if (!due(prefs.getLong("last", 0), now)) return
    prefs.edit().putLong("last", now).apply()
    val request = OneTimeWorkRequest.Builder(NovaWarmWorker::class.java)
      .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
      .build()
    WorkManager.getInstance(context).enqueueUniqueWork(WORK, ExistingWorkPolicy.REPLACE, request)
  }

  /** « Appareils à proximité » (Android 12 et plus), pour savoir quand les écouteurs se connectent. */
  fun ask(activity: Activity) {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return
    if (ContextCompat.checkSelfPermission(activity, Manifest.permission.BLUETOOTH_CONNECT) ==
      PackageManager.PERMISSION_GRANTED
    ) return
    ActivityCompat.requestPermissions(activity, arrayOf(Manifest.permission.BLUETOOTH_CONNECT), 4243)
  }
}

class NovaWarmWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
  override fun doWork(): Result {
    NovaHttp.call(applicationContext, "POST", "backend/api/voice/preload", "{}")
    return Result.success()   // Nova injoignable : tant pis, le premier tour sera simplement plus lent
  }
}
