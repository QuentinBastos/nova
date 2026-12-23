package com.nova.studio

import android.Manifest
import android.app.Activity
import android.app.NotificationManager
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.app.ActivityCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import java.util.concurrent.atomic.AtomicBoolean

/** Appli Tailscale, pour la page Diagnostic (voir aussi les <queries> d'AndroidManifest.xml). */
private const val TAILSCALE = "com.tailscale.ipn"

@InvokeArg
class DuckArgs {
  var on: Boolean = false
}

@InvokeArg
class DictateArgs {
  var op: String = ""
  var id: String = ""
}

@InvokeArg
class FlashArgs {
  var id: String = ""
  var subtitle: String = ""
}

@InvokeArg
class RegisterArgs {
  var server: String = ""
  var fcm: Boolean = true
  /** Sans Firebase côté machine maison (fcm faux) : « server » (pas de projet) ou « mismatch » (projets différents). */
  var why: String = ""
}

/**
 * Enregistrement des notifications (src/push.rs), en deux modes :
 * - « fcm » : jeton Firebase Cloud Messaging et clé de chiffrement de l'appareil, que le Studio transmet à Nova ;
 * - « poll » (relève) : sans projet Firebase dans cette construction ou sur la machine maison, ou sans services
 *   Google sur le téléphone, l'appli va chercher ses notifications toutes les 15 minutes environ (NovaPoll.kt).
 */
@TauriPlugin
class PushPlugin(private val activity: Activity) : Plugin(activity) {
  override fun load(webView: android.webkit.WebView) {
    NovaShare.webView = java.lang.ref.WeakReference(webView)
    NovaDictate.prepare(activity.applicationContext)
  }

  @Command
  fun register(invoke: Invoke) {
    val args = invoke.parseArgs(RegisterArgs::class.java)
    // Adresse de Nova : pour la relève et les boutons « Fait » / « Reporter 1 h » des rappels.
    if (NovaPush.isServerAddress(args.server)) {
      NovaPush.setServer(activity, args.server)
    }
    NovaPush.ensureChannel(activity)
    val permission = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
      ContextCompat.checkSelfPermission(activity, Manifest.permission.POST_NOTIFICATIONS) ==
      PackageManager.PERMISSION_GRANTED
    if (!permission) {
      // Réponse lue au prochain enregistrement (retour de l'appli au premier plan : NativePushRegister du Studio).
      ActivityCompat.requestPermissions(activity, arrayOf(Manifest.permission.POST_NOTIFICATIONS), 4242)
    }
    val result = JSObject()
    result.put("permission", notificationsShown())
    result.put("device", deviceName())

    if (!args.fcm || FirebaseApp.getApps(activity).isEmpty()) {
      poll(invoke, result, if (args.fcm) "no-firebase" else args.why.ifEmpty { "server" })
      return
    }
    // Projet Firebase de cette construction : la machine maison refuse un jeton d'un autre projet.
    val project = NovaPush.firebaseProject(activity)
    // Une seule réponse : le jeton, ou la relève si Firebase échoue ou ne répond pas (sans services Google Play,
    // la demande peut rester sans réponse).
    val answered = AtomicBoolean(false)
    Handler(Looper.getMainLooper()).postDelayed({
      if (answered.compareAndSet(false, true)) poll(invoke, result, "no-token")
    }, 20000)
    FirebaseMessaging.getInstance().token.addOnCompleteListener { task ->
      if (!answered.compareAndSet(false, true)) return@addOnCompleteListener
      if (!task.isSuccessful || task.result.isNullOrEmpty()) {
        // Le plus souvent : pas de services Google Play sur ce téléphone.
        poll(invoke, result, "no-token")
        return@addOnCompleteListener
      }
      NovaPoll.stop(activity)
      NovaPush.setMode(activity, "fcm", "")
      result.put("available", true)
      result.put("mode", "fcm")
      result.put("token", task.result)
      result.put("key", NovaPush.key(activity))
      result.put("project", project)
      // Appairage coupé sur la machine maison : l'abonnement FCM est rattaché à cette installation, comme la
      // relève (le passage de l'un à l'autre remplace l'abonnement au lieu de doubler les notifications).
      result.put("install", NovaPush.installId(activity))
      invoke.resolve(result)
    }
  }

  /** Relève : possible dès que l'appli connaît l'adresse de Nova. `why` dit pourquoi pas Firebase. */
  private fun poll(invoke: Invoke, result: JSObject, why: String) {
    if (NovaPush.server(activity) == null) {
      NovaPush.setMode(activity, "off", why)
      result.put("available", false)
      result.put("reason", why)
    } else {
      NovaPoll.start(activity)
      NovaPush.setMode(activity, "poll", why)
      result.put("available", true)
      result.put("mode", "poll")
      result.put("why", why)
      result.put("install", NovaPush.installId(activity))
    }
    invoke.resolve(result)
  }

  /** Ce que l'utilisateur verra vraiment : notifications de l'appli et au moins un canal (Rappels, Sessions des
   * IA, Tickets, Autres) non coupé (Android 7 à 12 compris, où il n'y a pas de permission à demander). */
  private fun notificationsShown(): Boolean {
    val someChannel = Build.VERSION.SDK_INT < Build.VERSION_CODES.O ||
      activity.getSystemService(NotificationManager::class.java).notificationChannels
        .filter { c -> NovaPush.CHANNELS.any { it.first == c.id } }
        .any { it.importance != NotificationManager.IMPORTANCE_NONE }
    return NotificationManagerCompat.from(activity).areNotificationsEnabled() && someChannel
  }

  private fun deviceName() = NovaPush.deviceName()

  /** VPN actif reconnu comme Tailscale : son DNS (100.100.100.100), ou une interface tun avec une adresse du
   *  tailnet (100.64.0.0/10, fd7a:115c:a1e0::/48). Un VPN IKEv2 (celui de Google : interface ipsec) n'en est pas. */
  private fun vpnIsTailscale(connectivity: ConnectivityManager?): Boolean {
    val link = connectivity?.activeNetwork?.let { connectivity.getLinkProperties(it) } ?: return false
    if (link.dnsServers.any { it.hostAddress == "100.100.100.100" }) return true
    val tun = link.interfaceName?.startsWith("tun") == true
    return tun && link.linkAddresses.any { la ->
      val b = la.address.address
      (b.size == 4 && (b[0].toInt() and 0xff) == 100 && (b[1].toInt() and 0xc0) == 64) ||
        (b.size == 16 && (b[0].toInt() and 0xff) == 0xfd && (b[1].toInt() and 0xff) == 0x7a &&
          (b[2].toInt() and 0xff) == 0x11 && (b[3].toInt() and 0xff) == 0x5c)
    }
  }

  /** Page « Diagnostic » de l'appli (src/diagnostic.rs) : appareil, réseau, notifications. Ni jeton ni clé. */
  @Command
  fun status(invoke: Invoke) {
    val result = JSObject()
    result.put("device", deviceName())
    result.put("android", Build.VERSION.RELEASE)
    // Canaux créés ici aussi : avant le premier chargement de Nova, il n'y en a pas encore (Android 8 à 12 :
    // autorisation sinon lue « non accordée » alors que rien ne l'empêche).
    NovaPush.ensureChannel(activity)
    result.put("permission", notificationsShown())
    // Android 13 et plus : l'autorisation se demande, au premier chargement de Nova (register).
    result.put("asks", Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU)
    result.put("firebase", FirebaseApp.getApps(activity).isNotEmpty())
    NovaPush.diagnostic(activity, result)
    // VPN actif : Tailscale (ou un autre VPN) porte le trafic de l'appareil.
    val connectivity = activity.getSystemService(ConnectivityManager::class.java)
    val vpn = connectivity?.activeNetwork?.let { connectivity.getNetworkCapabilities(it) }
      ?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true
    result.put("vpn", vpn)
    // Android ne garde qu'un VPN à la fois : un autre (VPN de Google, d'un antivirus) prend la place de Tailscale
    // et Nova devient injoignable, « VPN actif » restant vrai.
    if (vpn) result.put("vpnTailscale", vpnIsTailscale(connectivity))
    // Appli Tailscale installée (visible grâce à <queries> dans AndroidManifest.xml).
    val tailscale = try {
      if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        activity.packageManager.getPackageInfo(TAILSCALE, PackageManager.PackageInfoFlags.of(0))
      } else {
        @Suppress("DEPRECATION")
        activity.packageManager.getPackageInfo(TAILSCALE, 0)
      }
      true
    } catch (_: PackageManager.NameNotFoundException) {
      false
    }
    result.put("tailscale", tailscale)
    invoke.resolve(result)
  }

  /** Nouvelle copie d'Aujourd'hui (src/update.rs, action « snapshot ») : le widget de l'écran d'accueil se redessine. */
  @Command
  fun todayChanged(invoke: Invoke) {
    NovaTodayWidget.refresh(activity)
    invoke.resolve()
  }

  /** Lien de la dernière notification touchée ou du dernier partage (une seule fois), gardé aussi d'un lancement
   * à l'autre pour un partage (NovaShare.open). */
  /** Conversation vocale menée par l'appli (NovaTalkService.kt), qui continue écran verrouillé ; faux si le micro
   *  n'est pas autorisé (la page la mène alors elle-même, et demande le micro). */
  @Command
  fun talk(invoke: Invoke) {
    val result = JSObject()
    val ok = NovaTalkService.ready(activity)
    if (ok) NovaTalkService.toggle(activity)
    // Au premier « Parler à Nova » : autorisation de voir les écouteurs se connecter, pour que Nova soit prête
    // d'avance la fois suivante (NovaHeadset.kt).
    NovaHeadset.ask(activity)
    result.put("ok", ok)
    invoke.resolve(result)
  }

  /** La page a rendu le micro : écouteurs sortis du mode « appel » (NovaAudio.kt). */
  @Command
  fun audioReset(invoke: Invoke) {
    NovaAudio.reset(activity)
    invoke.resolve()
  }

  /** Musique baissée pendant la conversation vocale (NovaDuck.kt). */
  @Command
  fun duck(invoke: Invoke) {
    NovaDuck.set(activity, invoke.parseArgs(DuckArgs::class.java).on)
    invoke.resolve()
  }

  /** Dictée du chat par le téléphone (NovaDictate.kt) ; `ok` faux : la page dicte elle-même, comme avant. */
  @Command
  fun dictate(invoke: Invoke) {
    val args = invoke.parseArgs(DictateArgs::class.java)
    fun answer(ok: Boolean) = invoke.resolve(JSObject().apply { put("ok", ok) })
    when (args.op) {
      "start" -> NovaDictate.start(activity, args.id, NovaShare.webView) { ok -> answer(ok) }
      "stop" -> {
        NovaDictate.stop(args.id)
        answer(true)
      }
      else -> {
        NovaDictate.cancel(args.id)
        answer(true)
      }
    }
  }

  /** Flash info parlé joué par l'appli (FlashService.kt) : continue écran éteint, commandes comme une musique. */
  @Command
  fun playFlash(invoke: Invoke) {
    val args = invoke.parseArgs(FlashArgs::class.java)
    NovaFlash.play(activity, args.id, args.subtitle) { ok ->
      val result = JSObject()
      result.put("ok", ok)
      invoke.resolve(result)
    }
  }

  @Command
  fun takeUrl(invoke: Invoke) {
    val result = JSObject()
    result.put("url", NovaPush.takePending(activity))
    invoke.resolve(result)
  }
}
