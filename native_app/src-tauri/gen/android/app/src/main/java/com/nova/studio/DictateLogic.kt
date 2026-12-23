package com.nova.studio

import org.json.JSONObject

/** Dictée par le téléphone (NovaDictate.kt), sans Android : testé sur l'ordinateur (src/test, DictateLogicTest.kt). */

/**
 * Texte entendu jusqu'ici. Le téléphone donne d'abord une phrase provisoire, qu'il réécrit au fur et à mesure, puis
 * sa version définitive ; la phrase suivante repart alors de rien. `text` : les phrases finies, puis la provisoire.
 */
class DictateText {
  private var kept = ""
  private var draft = ""

  val text: String
    @Synchronized get() = join(kept, draft)

  @Synchronized
  fun partial(phrase: String) {
    // Un blanc entre deux mots n'efface pas ce qui est déjà écrit.
    // Sa ponctuation finale est devinée à chaque mot (« Tu peux ? », puis « Tu peux me ? ») : elle clignoterait.
    val words = fresh(phrase).trimEnd('.', '?', '!', '…', ' ', '\u00a0', '\u202f')
    if (words.isNotEmpty()) draft = words
  }

  @Synchronized
  fun final(phrase: String) {
    kept = join(kept, if (phrase.isBlank()) draft else fresh(phrase))
    draft = ""
  }

  /** Reconnaissance finie sans version définitive de la phrase en cours : elle est gardée telle quelle. */
  @Synchronized
  fun settle() = final("")

  /** Un modèle peut redonner tout depuis le début au lieu de la seule phrase en cours : rien n'est écrit deux fois. */
  private fun fresh(phrase: String): String {
    val t = phrase.trim()
    return if (kept.length >= 12 && t.length > kept.length && t.startsWith(kept)) t.substring(kept.length).trim() else t
  }

  private fun join(a: String, b: String) = listOf(a.trim(), b.trim()).filter { it.isNotEmpty() }.joinToString(" ")
}

/**
 * La reconnaissance du téléphone peut finir d'elle-même (long blanc) alors qu'on dicte encore : elle est relancée.
 * Deux fois de suite sans un mot et presque aussitôt finie : elle ne marche pas, on arrête d'essayer.
 */
class DictateRetry {
  private var useless = 0

  fun again(heard: Boolean, lastedMs: Long): Boolean {
    useless = if (heard || lastedMs >= SHORT_MS) 0 else useless + 1
    return useless < 2
  }

  private companion object {
    const val SHORT_MS = 2000L
  }
}

/** Fin de la dictée, dite à la page. `sure` : relue par la machine maison ; faux : texte du téléphone, à vérifier. */
data class DictateEnd(val text: String, val sure: Boolean, val error: String) {
  companion object {
    /** `reread` : texte relu, null si la relecture a échoué (`error` dit pourquoi). */
    fun of(phone: String, reread: String?, error: String): DictateEnd = when {
      !reread.isNullOrBlank() -> DictateEnd(reread.trim(), true, "")
      reread == null -> DictateEnd(phone, false, error)
      phone.isBlank() -> DictateEnd("", true, "")                     // rien dit
      else -> DictateEnd(phone, false, "rien entendu à la relecture")  // le téléphone, lui, a entendu quelque chose
    }

    /**
     * Le téléphone n'a rien écrit alors que la machine maison a entendu plusieurs mots : il n'entend pas. Pas sur une
     * dictée très courte, où la relecture peut arriver avant son premier mot.
     */
    fun deaf(phone: String, reread: String?, spokenMs: Long): Boolean =
      phone.isBlank() && spokenMs >= 4000 && reread.orEmpty().trim().split(Regex("\\s+")).size >= 3
  }
}

/**
 * La reconnaissance du téléphone marche-t-elle ? Un échec seul peut être passager (occupée, quota) : il en faut deux
 * de suite pour rendre la dictée à la page, jusqu'au prochain lancement de l'appli.
 */
class DictateHealth {
  private var failures = 0

  val broken: Boolean get() = failures >= 2

  fun note(failed: Boolean, wrote: Boolean) {
    if (failed) failures++ else if (wrote) failures = 0
  }
}

object DictatePage {
  /** Évènement « nova-shell » pour la page, comme ceux de src/update.rs. */
  fun event(action: String, id: String, values: Map<String, Any> = emptyMap()): String {
    val detail = JSONObject(values).put("action", action).put("id", id).put("ok", true)
    return "window.dispatchEvent(new CustomEvent('nova-shell', { detail: $detail }))"
  }

  /** La page attend-elle encore cette dictée ? Rechargée ou fermée, elle ne l'arrêterait jamais. */
  fun waiting(id: String): String = "window.__novaDictation === ${JSONObject.quote(id)}"
}
