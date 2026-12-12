//! Windows : Nova Studio reste près de l'horloge (zone de notification), pour que les notifications de Nova arrivent
//! fenêtre fermée.
//!
//! - Icône près de l'horloge : clic gauche, la fenêtre revient ; menu « Ouvrir Nova Studio », « Lancer à l'ouverture
//!   de session » (tauri-plugin-autostart, clé Run de la session), « Quitter » (seul moyen de vraiment la fermer,
//!   avec l'installation d'une mise à jour, update.rs).
//! - Fermer la fenêtre la cache seulement ; la première fois, une notification le dit.
//! - La page de Nova relève les notifications (NativeAppSection.tsx). Fenêtre cachée, WebView2 peut espacer ses
//!   minuteries : l'appli la réveille donc elle-même chaque minute (évènement `nova-shell-tick`, qui dit si la
//!   fenêtre est cachée). La page locale s'en sert aussi : sur « Nova injoignable » (ou le diagnostic, fenêtre
//!   cachée), elle réessaie et ouvre Nova dès qu'elle répond (src/main.js).
//! - Une notification touchée (tant qu'elle est à l'écran) ouvre sa page dans la fenêtre. Identifiant d'appli
//!   (AppUserModelID) : celui de l'appli (com.nova.studio), que l'installateur NSIS pose sur son raccourci du menu
//!   Démarrer ; lancée depuis target\debug ou target\release, le plugin passe par celui de PowerShell.

use std::time::Duration;

use tauri::menu::{CheckMenuItemBuilder, MenuBuilder, MenuItemBuilder};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, WindowEvent};
use tauri_plugin_autostart::ManagerExt;
use tauri_plugin_notification::NotificationExt;

const TRAY: &str = "main";
/// Fichier posé (réglages de l'appli) une fois la notification « reste près de l'horloge » montrée.
const TOLD: &str = "tray-told";

/// Fenêtre principale au premier plan (icône, menu, notification touchée, appli relancée par-dessus).
pub fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// Icône, fenêtre qui se cache, réveil de la page, notifications touchées. Appelé une fois la fenêtre créée.
pub fn setup(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItemBuilder::with_id("open", "Ouvrir Nova Studio").build(app)?;
    let login = CheckMenuItemBuilder::with_id("login", "Lancer à l'ouverture de session")
        .checked(app.autolaunch().is_enabled().unwrap_or(false))
        .build(app)?;
    let quit = MenuItemBuilder::with_id("quit", "Quitter").build(app)?;
    let menu = MenuBuilder::new(app)
        .item(&open)
        .item(&login)
        .separator()
        .item(&quit)
        .build()?;
    let mut tray = TrayIconBuilder::<tauri::Wry>::with_id(TRAY)
        .tooltip("Nova Studio")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(move |app, event| match event.id().as_ref() {
            "open" => show_main(app),
            "login" => {
                // Le menu coche seul la case : on repart de l'état réel, puis on l'y remet.
                let on = app.autolaunch().is_enabled().unwrap_or(false);
                let _ = if on {
                    app.autolaunch().disable()
                } else {
                    app.autolaunch().enable()
                };
                let _ = login.set_checked(app.autolaunch().is_enabled().unwrap_or(!on));
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;

    if let Some(window) = app.get_webview_window("main") {
        let hidden = window.clone();
        let app = app.clone();
        window.on_window_event(move |event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = hidden.hide();
                tell_once(&app);
            }
        });
    }

    // Réveil de la page chaque minute, même fenêtre cachée : celle de Nova relève ses notifications, la page locale
    // réessaie de joindre Nova. `hidden` : fenêtre cachée près de l'horloge (ou réduite). La page ne peut pas s'en
    // remettre à document.hidden : cacher la fenêtre ne cache pas la vue WebView2, qui peut encore se dire visible.
    let ticker = app.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_secs(60));
        if let Some(window) = ticker.get_webview_window("main") {
            let hidden = !window.is_visible().unwrap_or(true) || window.is_minimized().unwrap_or(false);
            let _ = window.eval(tick_script(hidden));
        }
    });

    // Notification touchée : la fenêtre, et sa page de Nova (lien vérifié contre l'adresse de Nova) si la fenêtre
    // montre Nova ; sur « Nova injoignable », le lien attend que Nova réponde (push::open_pending).
    let _ = app.notification().on_action({
        let app = app.clone();
        move |performed| {
            if performed.action_id() != "tap" {
                return;
            }
            let link = performed
                .notification()
                .and_then(|n| n.extra().get("link"))
                .and_then(|v| v.as_str())
                .unwrap_or_default()
                .to_string();
            let app = app.clone();
            // Hors du fil de la notification, comme les autres navigations (lib.rs).
            std::thread::spawn(move || {
                show_main(&app);
                if crate::push::remember(&link) {
                    let server = app.state::<crate::Server>().0.lock().unwrap().clone();
                    crate::push::open_pending(&app, server);
                }
            });
        }
    });
    Ok(())
}

/// Script du réveil de la page (évènement `nova-shell-tick`, `detail.hidden` : fenêtre cachée ou réduite).
fn tick_script(hidden: bool) -> String {
    format!("window.dispatchEvent(new CustomEvent('nova-shell-tick', {{ detail: {{ hidden: {hidden} }} }}))")
}

/// Première fermeture de la fenêtre : dire où est passée l'appli (une seule fois, retenu dans ses réglages).
fn tell_once(app: &AppHandle) {
    let Ok(dir) = app.path().app_config_dir() else {
        return;
    };
    let file = dir.join(TOLD);
    if file.exists() {
        return;
    }
    let _ = std::fs::create_dir_all(&dir);
    if std::fs::write(&file, "1").is_ok() {
        notify(
            app,
            "Nova Studio reste près de l'horloge",
            "Les notifications de Nova continuent d'arriver. Son icône la rouvre ; clic droit > Quitter pour la fermer.",
            "",
        );
    }
}

/// Notification de Windows ; `link` (« /?view=todo », peut être vide) est la page ouverte quand elle est touchée.
pub fn notify(app: &AppHandle, title: &str, body: &str, link: &str) -> bool {
    app.notification()
        .builder()
        .title(title)
        .body(body)
        .extra("link", link)
        .show()
        .is_ok()
}

/// Page « Diagnostic » : icône près de l'horloge présente, lancement à l'ouverture de session (None : illisible).
pub fn status(app: &AppHandle) -> (bool, Option<bool>) {
    (app.tray_by_id(TRAY).is_some(), app.autolaunch().is_enabled().ok())
}
