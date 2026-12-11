//! Notifications de Nova sur Android, par Firebase Cloud Messaging (PushPlugin.kt, NovaPush.kt).
//!
//! - `/__nova_shell__/push?k=…&fcm=1` (adresse réservée, update.rs) : l'appli demande le jeton FCM de l'appareil
//!   et sa clé de chiffrement, et les rend à la page (évènement `nova-shell`, action « push ») ; le Studio les
//!   envoie à Nova (POST /api/push/native), qui chiffre chaque notification pour cet appareil.
//! - Sans Firebase (`fcm=0`, construction sans projet Firebase, téléphone sans services Google) : l'appli relève
//!   ses notifications toutes les 15 minutes environ (NovaPoll.kt, GET /api/push/poll).
//! - Une notification touchée ouvre la page visée : son lien est repris au chargement de Nova et au retour de
//!   l'appli au premier plan.
//!
//! - Sur Mac, Nova.app ouvre la page d'une notification touchée par `nova-studio://open?path=/…` (Info.plist) :
//!   même chemin, le lien est gardé puis ouvert dans la fenêtre.
//!
//! Hors Android : rien (Mac : notifications de Nova.app).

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
/// aux boutons « Fait » / « Reporter 1 h » des rappels.
#[cfg(target_os = "android")]
pub fn register(app: &AppHandle, server: &Url, fcm: bool) -> serde_json::Value {
    let args = serde_json::json!({ "server": server.as_str(), "fcm": fcm });
    app.state::<Push>()
        .0
        .run_mobile_plugin::<serde_json::Value>("register", args)
        .unwrap_or_else(|e| serde_json::json!({ "available": false, "reason": "plugin", "detail": e.to_string() }))
}

#[cfg(not(target_os = "android"))]
pub fn register(_app: &AppHandle, _server: &Url, _fcm: bool) -> serde_json::Value {
    serde_json::json!({ "available": false, "reason": "platform" })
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

/// Lien reçu par `nova-studio://open?path=…` (Mac), en attente de la page de Nova.
#[cfg(not(target_os = "android"))]
static PENDING: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);

#[cfg(not(target_os = "android"))]
fn take_url(_app: &AppHandle) -> Option<String> {
    PENDING.lock().ok()?.take()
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
    if let Ok(mut pending) = PENDING.lock() {
        *pending = Some(path);
    }
    true
}

/// Lien d'une notification (« /?ticket=12 ») -> adresse sur l'origine de Nova. Jamais une autre origine.
pub fn target(server: &Url, link: &str) -> Option<Url> {
    if !link.starts_with('/') || link.starts_with("//") {
        return None;
    }
    let url = server.join(link).ok()?;
    (url.origin() == server.origin()).then_some(url)
}

/// Ouvre la page d'une notification touchée, s'il y en a une (hors du fil de la vue web).
pub fn open_pending(app: &AppHandle, server: Option<Url>) {
    let Some(server) = server else { return };
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        if let Some(url) = take_url(&app).and_then(|link| target(&server, &link)) {
            if let Some(window) = tauri::Manager::get_webview_window(&app, "main") {
                let _ = window.navigate(url);
            }
        }
    });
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
    }
}
