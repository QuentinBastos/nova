package com.nova.studio

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import java.io.File

@InvokeArg
class InstallArgs {
  lateinit var path: String
}

/**
 * Mise à jour de Nova Studio sur Android : ouvre l'installateur d'Android sur l'APK téléchargé (et vérifié) par
 * l'appli (src/update.rs). Android demande toujours la confirmation de l'utilisateur ; la première fois, il faut
 * aussi autoriser l'appli (« Nova » sur le téléphone) à installer des applis : l'écran de ce réglage s'ouvre,
 * puis on recommence.
 */
@TauriPlugin
class InstallerPlugin(private val activity: Activity) : Plugin(activity) {
  @Command
  fun install(invoke: Invoke) {
    val args = invoke.parseArgs(InstallArgs::class.java)
    val apk = File(args.path)
    // Seulement un fichier du cache de l'appli (le seul dossier partagé par le FileProvider, xml/file_paths.xml).
    if (!apk.isFile || !isInside(apk, activity.cacheDir)) {
      invoke.reject("APK introuvable dans le cache de l'appli")
      return
    }
    val result = JSObject()
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
      !activity.packageManager.canRequestPackageInstalls()
    ) {
      activity.startActivity(
        Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${activity.packageName}"))
      )
      result.put("permission", true)
      invoke.resolve(result)
      return
    }
    val uri = FileProvider.getUriForFile(activity, "${activity.packageName}.fileprovider", apk)
    val intent = Intent(Intent.ACTION_VIEW)
      .setDataAndType(uri, "application/vnd.android.package-archive")
      .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    activity.startActivity(intent)
    result.put("permission", false)
    invoke.resolve(result)
  }

  companion object {
    /** `file` est dans `dir` ou l'un de ses sous-dossiers, une fois liens et « .. » résolus. */
    fun isInside(file: File, dir: File): Boolean = file.canonicalPath.startsWith(dir.canonicalPath + File.separator)
  }
}
