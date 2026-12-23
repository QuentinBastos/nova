//! Notifications de Nova sur Android, par Firebase Cloud Messaging (PushPlugin.kt, NovaPush.kt).
//!
//! - `/__nova_shell__/push?k=…&fcm=1` (adresse réservée, update.rs) : l'appli demande le jeton FCM de l'appareil
//!   et sa clé de chiffrement, et les rend à la page (évènement `nova-shell`, action « push ») ; le Studio les
//!   envoie à Nova (POST /api/push/native), qui chiffre chaque notification pour cet appareil.
//! - Sans Firebase (`fcm=0`, avec `why=mismatch` si les deux fichiers Firebase de la machine maison viennent de
//!   projets différents ; construction sans projet Firebase ; téléphone sans services Google) : l'appli relève
//!   ses notifications toutes les 15 minutes environ (NovaPoll.kt, GET /api/push/poll).
//! - Une notification touchée ouvre la page visée : son lien est repris au chargement de Nova et au retour de
//!   l'appli au premier plan.
//!
//! - Sur Mac, Nova.app ouvre la page d'une notification touchée par `nova-studio://open?path=/…` (Info.plist) :
//!   même chemin, le lien est gardé puis ouvert dans la fenêtre.
//!
//! - Sur Windows, une notification touchée (src/tray.rs) garde de même son lien pour open_pending.
//!
//! Hors Android, ni enregistrement ni plugin : les notifications du Mac passent par Nova.app, celles de Windows
//! par la relève de la page (update.rs, « notify ») ; seuls remember et open_pending servent.

use tauri::{AppHandle, Url};

#[cfg(target_os = "android")]
use tauri::Manager;

/// Poignée du plugin Kotlin des notifications (Android).
#[cfg(target_os = "android")]
pub struct Push(pub tauri::plugin::PluginHandle<tauri::Wry>);

#[cfg(target_os = "android")]
pub fn plugin() -> tauri::plugin::TauriPlugin<tauri::Wry> {
    tauri::plugin::Builder::new("nova-push")
        .setup(|app, api| {
            let handle = api.register_android_plugin("com.nova.studio", "PushPlugin")?;
            app.manage(Push(handle));
            Ok(())
        })
        .build()
}

/// Mode de l'appareil (`mode` : « fcm » avec jeton et clé, ou « poll » : relève par l'appli toutes les 15 min
/// environ), ou pourquoi il n'y a pas de notifications (`available` faux). L'adresse de Nova sert à la relève et
/// aux boutons « Fait » / « Reporter 1 h » des rappels. `no_fcm` : pourquoi la machine maison n'a pas de Firebase
/// utilisable (gardé pour la page « Diagnostic »).
#[cfg(target_os = "android")]
pub fn register(app: &AppHandle, server: &Url, no_fcm: Option<&str>) -> serde_json::Value {
    let args = serde_json::json!({
        "server": server.as_str(),
        "fcm": no_fcm.is_none(),
        "why": no_fcm.unwrap_or_default(),
    });
    app.state::<Push>()
        .0
        .run_mobile_plugin::<serde_json::Value>("register", args)
        .unwrap_or_else(|e| serde_json::json!({ "available": false, "reason": "plugin", "detail": e.to_string() }))
}

#[cfg(not(target_os = "android"))]
pub fn register(_app: &AppHandle, _server: &Url, _no_fcm: Option<&str>) -> serde_json::Value {
    serde_json::json!({ "available": false, "reason": "platform" })
}

/// Page « Diagnostic » (src/diagnostic.rs) : appareil, VPN, appli Tailscale, mode et état des notifications. Rien
/// de secret (ni jeton ni clé). Hors Android : None.
#[cfg(target_os = "android")]
pub fn status(app: &AppHandle) -> Option<serde_json::Value> {
    app.state::<Push>()
        .0
        .run_mobile_plugin("status", serde_json::json!({}))
        .ok()
}

#[cfg(not(target_os = "android"))]
pub fn status(_app: &AppHandle) -> Option<serde_json::Value> {
    None
}

/// Nouvelle copie d'Aujourd'hui (update.rs, action « snapshot ») : le widget « Aujourd'hui » de l'écran d'accueil
/// se redessine (NovaWidget.kt). Hors Android : rien.
#[cfg(target_os = "android")]
pub fn today_changed(app: &AppHandle) {
    let _ = app
        .state::<Push>()
        .0
        .run_mobile_plugin::<serde_json::Value>("todayChanged", serde_json::json!({}));
}

#[cfg(not(target_os = "android"))]
pub fn today_changed(_app: &AppHandle) {}

/// Flash info parlé joué par l'appli (FlashService.kt) : vrai si la lecture a démarré.
#[cfg(target_os = "android")]
pub fn play_flash(app: &AppHandle, id: &str, subtitle: &str) -> bool {
    app.state::<Push>()
        .0
        .run_mobile_plugin::<serde_json::Value>("playFlash", serde_json::json!({ "id": id, "subtitle": subtitle }))
        .ok()
        .and_then(|r| r.get("ok").and_then(|v| v.as_bool()))
        == Some(true)
}

/// La page a rendu le micro : écouteurs sortis du mode « appel » (NovaAudio.kt).
#[cfg(target_os = "android")]
pub fn audio_reset(app: &AppHandle) {
    let _ = app
        .state::<Push>()
        .0
        .run_mobile_plugin::<serde_json::Value>("audioReset", serde_json::json!({}));
}

#[cfg(not(target_os = "android"))]
pub fn audio_reset(_app: &AppHandle) {}

/// Conversation vocale menée par l'appli (NovaTalkService.kt) : vrai si elle a démarré (micro autorisé).
#[cfg(target_os = "android")]
pub fn talk(app: &AppHandle) -> bool {
    app.state::<Push>()
        .0
        .run_mobile_plugin::<serde_json::Value>("talk", serde_json::json!({}))
        .ok()
        .and_then(|r| r.get("ok").and_then(|v| v.as_bool()))
        == Some(true)
}

#[cfg(not(target_os = "android"))]
pub fn talk(_app: &AppHandle) -> bool {
    false
}

/// Dictée du chat par le téléphone (NovaDictate.kt), `op` : start, stop ou cancel. Vrai si elle a démarré.
#[cfg(target_os = "android")]
pub fn dictate(app: &AppHandle, op: &str, id: &str) -> bool {
    app.state::<Push>()
        .0
        .run_mobile_plugin::<serde_json::Value>("dictate", serde_json::json!({ "op": op, "id": id }))
        .ok()
        .and_then(|r| r.get("ok").and_then(|v| v.as_bool()))
        == Some(true)
}

#[cfg(not(target_os = "android"))]
pub fn dictate(_app: &AppHandle, _op: &str, _id: &str) -> bool {
    false
}

/// Musique des autres applis baissée ou remise (NovaDuck.kt).
#[cfg(target_os = "android")]
pub fn duck(app: &AppHandle, on: bool) {
    let _ = app
        .state::<Push>()
        .0
        .run_mobile_plugin::<serde_json::Value>("duck", serde_json::json!({ "on": on }));
}

#[cfg(not(target_os = "android"))]
pub fn duck(_app: &AppHandle, _on: bool) {}

/// Hors Android, pas de lecteur dans l'appli : la page joue le flash.
#[cfg(not(target_os = "android"))]
pub fn play_flash(_app: &AppHandle, _id: &str, _subtitle: &str) -> bool {
    false
}

/// Lien de la dernière notification touchée, à ouvrir dans la fenêtre (une seule fois).
#[cfg(target_os = "android")]
fn take_url(app: &AppHandle) -> Option<String> {
    let res: serde_json::Value = app
        .state::<Push>()
        .0
        .run_mobile_plugin("takeUrl", serde_json::json!({}))
        .ok()?;
    res.get("url").and_then(|u| u.as_str()).map(str::to_string)
}

/// Lien d'une notification touchée (Mac : `nova-studio://open?path=…`, Windows : tray.rs), en attente de la page
/// de Nova.
#[cfg(not(target_os = "android"))]
static PENDING: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);

#[cfg(not(target_os = "android"))]
fn take_url(_app: &AppHandle) -> Option<String> {
    PENDING.lock().ok()?.take()
}

/// Garde un chemin de Nova (« /?view=todo ») pour open_pending. Autre chose (vide, autre adresse) : ignoré.
#[cfg(any(target_os = "macos", windows))]
pub fn remember(path: &str) -> bool {
    if !path.starts_with('/') || path.starts_with("//") {
        return false;
    }
    if let Ok(mut pending) = PENDING.lock() {
        *pending = Some(path.to_string());
    }
    true
}

/// `nova-studio://open?path=/?view=todo` -> « /?view=todo » (gardé pour open_pending). Autre adresse : ignorée.
#[cfg(target_os = "macos")]
pub fn remember_link(url: &Url) -> bool {
    if url.scheme() != "nova-studio" {
        return false;
    }
    let Some(path) = url
        .query_pairs()
        .find(|(k, _)| k == "path")
        .map(|(_, v)| v.into_owned())
    else {
        return false;
    };
    if !path.starts_with('/') || path.starts_with("//") {
        return false;
    }
    remember(&without_voice(&path))
}

/// `nova-studio://` peut venir de n'importe quelle appli ou page web : son lien ne lance pas la dictée sans appui
/// (`voice`, /?new=chat&voice=1, NovaStudio.tsx). Nova.app ne s'en sert que pour ses notifications.
#[cfg(target_os = "macos")]
fn without_voice(path: &str) -> String {
    let Ok(mut url) = Url::parse("http://nova.invalid/").and_then(|base| base.join(path)) else {
        return path.to_string();
    };
    if url.query_pairs().any(|(k, _)| k == "voice") {
        let kept: Vec<(String, String)> = url
            .query_pairs()
            .filter(|(k, _)| k != "voice")
            .map(|(k, v)| (k.into_owned(), v.into_owned()))
            .collect();
        url.set_query(None);
        if !kept.is_empty() {
            url.query_pairs_mut().extend_pairs(kept);
        }
        return url[url::Position::BeforePath..].to_string();
    }
    path.to_string()
}

/// Lien d'une notification (« /?ticket=12 ») -> adresse sur l'origine de Nova. Jamais une autre origine.
pub fn target(server: &Url, link: &str) -> Option<Url> {
    if !link.starts_with('/') || link.starts_with("//") {
        return None;
    }
    let url = server.join(link).ok()?;
    (url.origin() == server.origin()).then_some(url)
}

/// Ouvre la page d'une notification touchée (ou du widget, de la tuile, d'un raccourci), s'il y en a une, hors du
/// fil de la vue web. Seulement par-dessus une page de Nova : sur une page locale (démarrage, « Nova injoignable »,
/// diagnostic), Nova ne répond peut-être pas et la vue web montrerait sa page d'erreur, sans retour possible. Le
/// lien attend alors que la page locale ouvre Nova (on_page_load de lib.rs rappelle open_pending).
pub fn open_pending(app: &AppHandle, server: Option<Url>) {
    let Some(server) = server else { return };
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let Some(window) = tauri::Manager::get_webview_window(&app, "main") else {
            return;
        };
        if !window.url().is_ok_and(|shown| shows_nova(&server, &shown)) {
            return;
        }
        if let Some(url) = take_url(&app).and_then(|link| target(&server, &link)) {
            let _ = window.navigate(url);
        }
    });
}

/// La fenêtre montre une page de Nova (même origine), pas une page locale de l'appli.
fn shows_nova(server: &Url, shown: &Url) -> bool {
    shown.origin() == server.origin()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn notification_links_stay_on_nova() {
        let server = Url::parse("https://nova.ts.net:8430/").unwrap();
        assert_eq!(
            target(&server, "/?ticket=12").unwrap().as_str(),
            "https://nova.ts.net:8430/?ticket=12"
        );
        assert!(target(&server, "https://ailleurs.example/").is_none());
        assert!(target(&server, "//ailleurs.example/x").is_none());
        assert!(target(&server, "javascript:alert(1)").is_none());
    }

    #[test]
    fn pending_link_waits_for_a_nova_page() {
        let server = Url::parse("https://nova.ts.net:8430/").unwrap();
        assert!(shows_nova(
            &server,
            &Url::parse("https://nova.ts.net:8430/?view=today").unwrap()
        ));
        assert!(!shows_nova(
            &server,
            &Url::parse("tauri://localhost/index.html").unwrap()
        ));
        assert!(!shows_nova(
            &server,
            &Url::parse("http://tauri.localhost/index.html").unwrap()
        ));
        assert!(!shows_nova(&server, &Url::parse("https://nova.ts.net:8431/").unwrap()));
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn mac_links_keep_only_a_nova_path() {
        let link = Url::parse("nova-studio://open?path=%2F%3Fview%3Dtodo%26todo%3D4").unwrap();
        assert!(remember_link(&link));
        assert_eq!(PENDING.lock().unwrap().take().as_deref(), Some("/?view=todo&todo=4"));
        assert!(!remember_link(
            &Url::parse("nova-studio://open?path=https://ailleurs.example/").unwrap()
        ));
        assert!(!remember_link(
            &Url::parse("nova-studio://open?path=//ailleurs.example/").unwrap()
        ));
        assert!(!remember_link(&Url::parse("https://nova.example/?path=/x").unwrap()));
        assert!(PENDING.lock().unwrap().is_none());
        // Une autre appli ou un site : pas de dictée lancée sans appui.
        assert!(remember_link(
            &Url::parse("nova-studio://open?path=%2F%3Fnew%3Dchat%26voic%2565%3D1%23haut").unwrap()
        ));
        assert_eq!(PENDING.lock().unwrap().take().as_deref(), Some("/?new=chat#haut"));
        assert_eq!(without_voice("/?voice=1"), "/");
        assert_eq!(without_voice("/?new=chat&voices=1"), "/?new=chat&voices=1");
    }
}
