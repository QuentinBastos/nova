package com.nova.studio

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.text.format.DateFormat
import android.text.format.DateUtils
import android.view.View
import android.widget.RemoteViews
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Widget « Aujourd'hui » de l'écran d'accueil : la dernière copie des tâches à faire que l'appli garde pour l'écran
 * « Nova injoignable » (today.json, écrite par src/update.rs, action « snapshot », dans app_config_dir de Tauri,
 * c'est-à-dire le dossier de données de l'appli sur Android). Seulement celle du Nova enregistré (server.txt, même
 * dossier) : après un changement d'adresse, plus rien jusqu'à la copie du nouveau. Redessiné à chaque nouvelle copie
 * ou adresse (PushPlugin.todayChanged) et toutes les heures (heure de la copie, passage au jour suivant). Touché :
 * l'appli s'ouvre sur Aujourd'hui, comme le raccourci de l'icône (ShortcutActivity).
 */
class NovaTodayWidget : AppWidgetProvider() {
  override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
    ids.forEach { draw(context, manager, it) }
  }

  // Widget agrandi ou réduit : autant de lignes que la place en permet.
  override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) {
    draw(context, manager, id)
  }

  companion object {
    private const val URL = "/?view=today"
    private val ROWS = intArrayOf(R.id.today_row1, R.id.today_row2, R.id.today_row3, R.id.today_row4, R.id.today_row5)
    private val TITLES =
      intArrayOf(R.id.today_title1, R.id.today_title2, R.id.today_title3, R.id.today_title4, R.id.today_title5)
    private val WHENS =
      intArrayOf(R.id.today_when1, R.id.today_when2, R.id.today_when3, R.id.today_when4, R.id.today_when5)
    private val LATES =
      intArrayOf(R.id.today_late1, R.id.today_late2, R.id.today_late3, R.id.today_late4, R.id.today_late5)

    /** Nouvelle copie d'Aujourd'hui : tous les widgets posés se redessinent. */
    fun refresh(context: Context) {
      val manager = AppWidgetManager.getInstance(context) ?: return
      manager.getAppWidgetIds(ComponentName(context, NovaTodayWidget::class.java))
        .forEach { draw(context, manager, it) }
    }

    private fun read(context: Context): Pair<Long, List<Pair<String, String>>>? = try {
      val offline = try {
        File(context.dataDir, "offline.json").readText()
      } catch (_: Exception) {
        null
      }
      parse(File(context.dataDir, "today.json").readText(), File(context.dataDir, "server.txt").readText(), offline)
    } catch (_: Exception) {
      null
    }

    /**
     * Copie (texte de today.json) pour l'adresse de Nova enregistrée (texte de server.txt) : heure (secondes) et
     * tâches (titre, échéance). null : illisible, ou posée par un autre Nova (adresse changée depuis). `offline` :
     * texte de offline.json (src/offline.rs), dont les tâches cochées hors connexion pour ce Nova sont retirées.
     */
    internal fun parse(text: String, server: String, offline: String? = null): Pair<Long, List<Pair<String, String>>>? =
      try {
        val json = JSONObject(text)
        if (json.optString("server") != server.trim()) {
          null
        } else {
          val done = offline?.let { doneOffline(it, server) }.orEmpty()
          val list = json.getJSONArray("items")
          json.optLong("at") to (0 until list.length()).mapNotNull { i ->
            list.optJSONObject(i)?.takeUnless { it.optLong("id", -1) in done }
              ?.let { it.optString("title") to it.optString("when") }
          }.filter { it.first.isNotBlank() }
        }
      } catch (_: Exception) {
        null
      }

    /** Tâches cochées sur l'écran « Nova injoignable » (offline.json) pour ce Nova, pas encore envoyées. */
    internal fun doneOffline(text: String, server: String): Set<Long> = try {
      val json = JSONObject(text)
      if (json.optString("server") != server.trim()) {
        emptySet()
      } else {
        val changes = json.getJSONArray("changes")
        (0 until changes.length()).mapNotNull { changes.optJSONObject(it) }
          .filter { it.optString("kind") == "done" && it.has("todo") }
          .map { it.optLong("todo") }.toSet()
      }
    } catch (_: Exception) {
      emptySet()
    }

    /** Copie sans la tâche `todo` (faite par « Fait » d'une notification) ; null si elle n'y est pas ou illisible. */
    internal fun withoutTodo(text: String, todo: Long): String? = try {
      val json = JSONObject(text)
      val list = json.getJSONArray("items")
      val kept = org.json.JSONArray()
      for (i in 0 until list.length()) {
        val item = list.opt(i)
        if (!(item is JSONObject && item.optLong("id", -1) == todo)) kept.put(item)
      }
      if (kept.length() == list.length()) null else json.put("items", kept).toString()
    } catch (_: Exception) {
      null
    }

    /** « Fait » d'un rappel accepté par Nova : la tâche quitte la copie (écrite à côté puis renommée, comme
     * update.rs) et les widgets se redessinent, sans attendre la prochaine copie de la page. */
    fun markDone(context: Context, todo: Long) {
      val file = File(context.dataDir, "today.json")
      synchronized(this) {
        val text = try {
          file.readText()
        } catch (_: Exception) {
          return
        }
        val updated = withoutTodo(text, todo) ?: return
        val part = File(context.dataDir, "today.json.done")
        try {
          part.writeText(updated)
          if (!part.renameTo(file)) part.delete()
        } catch (_: Exception) {
          part.delete()
          return
        }
      }
      refresh(context)
    }

    /** « Copie de 14:32 » le jour même, « Copie du 11 déc. » ensuite : les échéances datent de la copie. */
    private fun copyLabel(context: Context, at: Long): String {
      val date = Date(at * 1000)
      return if (DateUtils.isToday(date.time)) {
        context.getString(R.string.widget_today_copy_time, DateFormat.getTimeFormat(context).format(date))
      } else {
        context.getString(R.string.widget_today_copy_day, SimpleDateFormat("d MMM", Locale.FRENCH).format(date))
      }
    }

    private fun draw(context: Context, manager: AppWidgetManager, id: Int) {
      val views = RemoteViews(context.packageName, R.layout.widget_today)
      views.setOnClickPendingIntent(android.R.id.background, open(context))
      val copy = read(context)
      val items = copy?.second.orEmpty()
      // Lignes qui tiennent dans la hauteur du widget, téléphone tenu droit (en-tête et marges : 56 dp, une ligne :
      // 25 dp). En paysage, plus bas, les dernières lignes sont coupées.
      val height = manager.getAppWidgetOptions(id).getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 0)
      val fit = if (height > 0) ((height - 56) / 25).coerceIn(1, ROWS.size) else 3
      val shown = if (items.size > fit) (fit - 1).coerceAtLeast(1) else items.size
      ROWS.forEachIndexed { i, row ->
        val item = items.getOrNull(i)
        if (i >= shown || item == null) {
          views.setViewVisibility(row, View.GONE)
          return@forEachIndexed
        }
        views.setViewVisibility(row, View.VISIBLE)
        views.setTextViewText(TITLES[i], item.first)
        // Échéance grise, ou rouge pour « en retard » : deux vues de la mise en page (couleurs du mode clair ou
        // sombre du lanceur), l'une ou l'autre montrée à chaque dessin. Pas de setTextColor : le lanceur rejoue les
        // mises à jour sur la vue déjà là, la couleur resterait sur la ligne quand la tâche n'est plus en retard.
        val late = item.second == "en retard"
        views.setTextViewText(WHENS[i], item.second)
        views.setViewVisibility(WHENS[i], if (late || item.second.isEmpty()) View.GONE else View.VISIBLE)
        views.setViewVisibility(LATES[i], if (late) View.VISIBLE else View.GONE)
      }
      val more = items.size - shown
      views.setViewVisibility(R.id.today_more, if (more > 0) View.VISIBLE else View.GONE)
      views.setTextViewText(R.id.today_more, context.resources.getQuantityString(R.plurals.widget_today_more, more, more))
      val empty = when {
        copy == null -> context.getString(R.string.widget_today_no_copy)
        items.isEmpty() -> context.getString(R.string.widget_today_empty)
        else -> null
      }
      views.setViewVisibility(R.id.today_empty, if (empty != null) View.VISIBLE else View.GONE)
      views.setTextViewText(R.id.today_empty, empty.orEmpty())
      views.setViewVisibility(R.id.today_at, if (copy != null) View.VISIBLE else View.GONE)
      views.setTextViewText(R.id.today_at, copy?.let { copyLabel(context, it.first) }.orEmpty())
      manager.updateAppWidget(id, views)
    }

    private fun open(context: Context): PendingIntent {
      val intent = Intent(context, ShortcutActivity::class.java)
        .putExtra(NovaPush.EXTRA_URL, URL)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
      return PendingIntent.getActivity(
        context, 0x70DA7, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
      )
    }
  }
}
