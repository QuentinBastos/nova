//! Notifications de Nova sur Android, par Firebase Cloud Messaging (PushPlugin.kt, NovaPush.kt).
//!
//! - `/__nova_shell__/push?k=…` (adresse réservée, update.rs) : l'appli demande le jeton FCM de l'appareil et sa
//!   clé de chiffrement, et les rend à la page (évènement `nova-shell`, action « push ») ; le Studio les envoie à
//!   Nova (POST /api/push/native), qui chiffre chaque notification pour cet appareil.
//! - Une notification touchée ouvre la page visée : son lien est repris au chargement de Nova et au retour de
//!   l'appli au premier plan.
//!
//! Sans projet Firebase dans la construction (google-services.json absent) ou sans services Google sur le
//! téléphone, la réponse le dit et l'appli marche sans notifications. Hors Android : rien.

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

/// Jeton et clé de l'appareil, ou pourquoi il n'y en a pas (`available` faux).
#[cfg(target_os = "android")]
pub fn register(app: &AppHandle) -> serde_json::Value {
    app.state::<Push>()
        .0
        .run_mobile_plugin::<serde_json::Value>("register", serde_json::json!({}))
        .unwrap_or_else(|e| serde_json::json!({ "available": false, "reason": "plugin", "detail": e.to_string() }))
}

#[cfg(not(target_os = "android"))]
pub fn register(_app: &AppHandle) -> serde_json::Value {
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

#[cfg(not(target_os = "android"))]
fn take_url(_app: &AppHandle) -> Option<String> {
    None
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
}
