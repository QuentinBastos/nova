//! Nova Studio : l'interface de Nova dans une fenêtre d'appli (Mac, Windows, Android) au lieu d'un onglet de
//! navigateur.
//!
//! L'appli ne contient pas l'interface : elle ouvre celle que sert la machine maison (Next.js, port 8430). Une
//! mise à jour de Nova arrive donc partout sans réinstaller l'appli. Ce que l'appli ajoute :
//! - un écran de démarrage local (src/index.html) : adresse de Nova, puis « Nova injoignable » avec un nouvel
//!   essai toutes les 2 secondes et un bouton qui ouvre Tailscale, au lieu de l'erreur du navigateur ;
//! - les liens vers d'autres sites s'ouvrent dans le navigateur, jamais dans la fenêtre de Nova ;
//! - sur Mac, un menu (Recharger, Changer l'adresse de Nova).
//!
//! Les pages de Nova n'ont aucun accès natif : seules les pages locales de l'appli appellent les commandes
//! ci-dessous (capabilities/default.json).

use std::{fs, path::PathBuf, sync::Mutex, sync::OnceLock, time::Duration};

mod push;
mod update;

use serde::Serialize;
use tauri::{AppHandle, Manager, State, Url, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_opener::OpenerExt;

/// Adresse de Nova enregistrée (origine seule, terminée par « / »).
struct Server(Mutex<Option<Url>>);

/// Sur la machine maison, l'interface écoute sur 127.0.0.1 : c'est l'adresse proposée sur un ordinateur. Sur un
/// téléphone, rien à proposer : l'adresse Tailscale est propre à chaque installation.
#[cfg(desktop)]
const SUGGESTED: Option<&str> = Some("http://127.0.0.1:8430/");
#[cfg(mobile)]
const SUGGESTED: Option<&str> = None;

#[cfg_attr(target_os = "android", allow(dead_code))]
const TAILSCALE_DOWNLOAD: &str = "https://tailscale.com/download";

fn config_file(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|dir| dir.join("server.txt"))
}

/// Adresse saisie → origine de Nova. « ma-machine.tailnet.ts.net:8430 » devient
/// « https://ma-machine.tailnet.ts.net:8430/ » ; un chemin, une requête ou des identifiants sont retirés.
fn normalize(raw: &str) -> Result<Url, String> {
    let raw = raw.trim();
    if raw.is_empty() {
        return Err("Entre l'adresse de Nova.".into());
    }
    let full = if raw.contains("://") {
        raw.to_string()
    } else {
        format!("https://{raw}")
    };
    let mut url = Url::parse(&full).map_err(|_| "Adresse illisible.".to_string())?;
    if !matches!(url.scheme(), "http" | "https") || url.host_str().is_none_or(str::is_empty) {
        return Err("L'adresse doit commencer par https:// (ou http:// sur la machine maison).".into());
    }
    let _ = url.set_username("");
    let _ = url.set_password(None);
    url.set_path("/");
    url.set_query(None);
    url.set_fragment(None);
    Ok(url)
}

/// La version finale pour téléphone refuse le HTTP non chiffré (usesCleartextTraffic) : sans ce refus, la page de
/// Nova s'arrêterait sur l'erreur d'Android au lieu de l'écran de l'appli. Vaut aussi pour une adresse enregistrée
/// par la version de développement, qui le permet.
fn usable_here(url: &Url) -> Result<(), String> {
    if cfg!(all(mobile, not(debug_assertions))) && url.scheme() == "http" {
        return Err("Sur le téléphone, l'adresse de Nova commence par https:// (celle de Tailscale).".into());
    }
    Ok(())
}

/// Machine maison : l'interface y tourne en local, Tailscale n'y est pour rien.
fn is_home(url: &Url) -> bool {
    match url.host() {
        Some(url::Host::Domain(d)) => d == "localhost",
        Some(url::Host::Ipv4(ip)) => ip.is_loopback(),
        Some(url::Host::Ipv6(ip)) => ip.is_loopback(),
        None => false,
    }
}

#[derive(Serialize)]
struct Start {
    server: Option<String>,
    suggested: Option<&'static str>,
    home: bool,
    platform: &'static str,
}

fn platform() -> &'static str {
    if cfg!(target_os = "android") {
        "android"
    } else if cfg!(target_os = "ios") {
        "ios"
    } else if cfg!(target_os = "macos") {
        "macos"
    } else if cfg!(windows) {
        "windows"
    } else {
        "linux"
    }
}

#[tauri::command]
fn start(state: State<'_, Server>) -> Start {
    let server = state.0.lock().unwrap().clone();
    Start {
        home: server.as_ref().is_some_and(is_home),
        server: server.map(String::from),
        suggested: SUGGESTED,
        platform: platform(),
    }
}

#[derive(Serialize)]
struct Saved {
    server: String,
    home: bool,
}

#[tauri::command]
fn set_server(app: AppHandle, state: State<'_, Server>, address: String) -> Result<Saved, String> {
    let url = normalize(&address)?;
    usable_here(&url)?;
    if let Some(file) = config_file(&app) {
        if let Some(dir) = file.parent() {
            let _ = fs::create_dir_all(dir);
        }
        fs::write(&file, url.as_str()).map_err(|e| format!("Adresse non enregistrée : {e}"))?;
    }
    *state.0.lock().unwrap() = Some(url.clone());
    Ok(Saved {
        home: is_home(&url),
        server: url.into(),
    })
}

/// « ok » : Nova répond. « down » : Tailscale répond mais l'interface de Nova est arrêtée (tailscale serve
/// renvoie 502 ou 504). « unreachable » : rien ne répond (Tailscale coupé, machine éteinte, mauvaise adresse).
#[tauri::command]
async fn probe(address: String) -> &'static str {
    static CLIENT: OnceLock<reqwest::Client> = OnceLock::new();
    let Ok(url) = normalize(&address) else {
        return "unreachable";
    };
    let client = CLIENT.get_or_init(|| {
        reqwest::Client::builder()
            .timeout(Duration::from_secs(4))
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .expect("client HTTP")
    });
    match client.head(url).send().await {
        Ok(r) if matches!(r.status().as_u16(), 502 | 504) => "down",
        Ok(_) => "ok",
        Err(_) => "unreachable",
    }
}

#[tauri::command]
fn open_tailscale(app: AppHandle) {
    open_tailscale_app(&app);
}

fn open_tailscale_app(app: &AppHandle) {
    #[cfg(target_os = "android")]
    {
        // Lien que l'appli Tailscale accepte de l'extérieur : sa liste d'appareils, interrupteur en haut.
        if app
            .opener()
            .open_url("tailscale://navigate/main/devices", None::<&str>)
            .is_ok()
        {
            return;
        }
        let _ = app.opener().open_url(
            "https://play.google.com/store/apps/details?id=com.tailscale.ipn",
            None::<&str>,
        );
    }
    #[cfg(target_os = "macos")]
    {
        let opened = std::process::Command::new("/usr/bin/open")
            .args(["-a", "Tailscale"])
            .status();
        if !opened.is_ok_and(|s| s.success()) {
            let _ = app.opener().open_url(TAILSCALE_DOWNLOAD, None::<&str>);
        }
    }
    #[cfg(windows)]
    {
        let exe = r"C:\Program Files\Tailscale\tailscale-ipn.exe";
        if !std::path::Path::new(exe).exists() || app.opener().open_path(exe, None::<&str>).is_err() {
            let _ = app.opener().open_url(TAILSCALE_DOWNLOAD, None::<&str>);
        }
    }
    #[cfg(not(any(target_os = "android", target_os = "macos", windows)))]
    {
        let _ = app.opener().open_url(TAILSCALE_DOWNLOAD, None::<&str>);
    }
}

/// Script posé dans chaque page (celles de Nova comprises) : un lien « nouvel onglet » ou un window.open devient
/// une navigation dans la fenêtre, que allow_navigation range (page de Nova dans la fenêtre, le reste dans le
/// navigateur). La vue web d'Android ignorait ces liens sans rien ouvrir, et une navigation lancée depuis le
/// clic lui-même aussi : le lien est donc simplement redirigé vers la fenêtre (target « _self ») avant que la
/// page ne traite le clic. Un lien de téléchargement n'est pas touché.
const LINKS_SCRIPT: &str = r#"(function () {
  if (window.__novaLinks) return;
  window.__novaLinks = true;
  function sameWindow(a) {
    if (a && a.target && a.target !== '_self' && !a.hasAttribute('download')) a.target = '_self';
  }
  document.addEventListener('click', function (e) {
    sameWindow(e.target && e.target.closest ? e.target.closest('a[href][target]') : null);
  }, true);
  var open = window.open;
  window.open = function (url) {
    if (!url) return open.apply(window, arguments);
    var a = document.createElement('a');
    a.href = new URL(url, location.href).href;
    a.rel = 'noopener';
    document.body.appendChild(a);
    a.click();
    a.remove();
    return null;
  };
})();"#;

/// Page locale de l'appli (écran de démarrage).
fn is_local(url: &Url) -> bool {
    match url.scheme() {
        "tauri" | "about" | "data" | "blob" => true,
        "http" | "https" => url.host_str() == Some("tauri.localhost"),
        _ => false,
    }
}

/// Écran de démarrage, rouvert par le menu « Changer l'adresse de Nova » (Mac seulement).
#[cfg(target_os = "macos")]
fn launcher_url(query: &str) -> Url {
    Url::parse(&format!("tauri://localhost/index.html{query}")).expect("adresse locale")
}

/// Tout ce qui sort de Nova (GitHub, documentation…) part dans le navigateur ou l'appli concernée.
fn open_outside(app: &AppHandle, url: &Url) {
    // Hors du fil de la vue web : sur Android, ce rappel tourne sur le fil principal, et l'ouverture passe par
    // ce même fil ; l'attendre ici bloquait l'appli (« ne répond pas »).
    let (app, url) = (app.clone(), url.clone());
    std::thread::spawn(move || match url.scheme() {
        // Page « Nova injoignable » du service worker de Nova : son bouton vise l'appli Tailscale d'Android.
        "intent" | "tailscale" if url.as_str().contains("tailscale") => open_tailscale_app(&app),
        "http" | "https" | "mailto" | "tel" => {
            let _ = app.opener().open_url(url.as_str(), None::<&str>);
        }
        _ => {}
    });
}

/// Navigation dans la fenêtre : pages locales et pages de Nova seulement.
fn allow_navigation(app: &AppHandle, url: &Url) -> bool {
    if is_local(url) {
        return true;
    }
    let server = app.state::<Server>().0.lock().unwrap().clone();
    if let Some(server) = server.filter(|s| s.origin() == url.origin()) {
        // Adresse réservée de Nova vers l'appli (mise à jour, relance) : traitée ici, jamais chargée.
        if url.path().starts_with(update::PREFIX) {
            if let Some(action) = update::parse(url) {
                update::run(app, &server, action);
            }
            return false;
        }
        return true;
    }
    open_outside(app, url);
    false
}

#[cfg(target_os = "macos")]
fn build_menu(app: &AppHandle) -> tauri::Result<tauri::menu::Menu<tauri::Wry>> {
    use tauri::menu::{MenuBuilder, MenuItemBuilder, SubmenuBuilder};
    let change = MenuItemBuilder::with_id("change-server", "Changer l'adresse de Nova…").build(app)?;
    let reload = MenuItemBuilder::with_id("reload", "Recharger")
        .accelerator("CmdOrCtrl+R")
        .build(app)?;
    // Éléments standard de macOS, avec leur texte en français (Tauri les nomme sinon en anglais).
    let nova = SubmenuBuilder::new(app, "Nova Studio")
        .about_with_text("À propos de Nova Studio", None)
        .separator()
        .item(&change)
        .separator()
        .services_with_text("Services")
        .separator()
        .hide_with_text("Masquer Nova Studio")
        .hide_others_with_text("Masquer les autres")
        .show_all_with_text("Tout afficher")
        .separator()
        .quit_with_text("Quitter Nova Studio")
        .build()?;
    let edit = SubmenuBuilder::new(app, "Édition")
        .undo_with_text("Annuler")
        .redo_with_text("Rétablir")
        .separator()
        .cut_with_text("Couper")
        .copy_with_text("Copier")
        .paste_with_text("Coller")
        .select_all_with_text("Tout sélectionner")
        .build()?;
    let view = SubmenuBuilder::new(app, "Présentation")
        .item(&reload)
        .separator()
        .fullscreen_with_text("Plein écran")
        .build()?;
    let window = SubmenuBuilder::new(app, "Fenêtre")
        .minimize_with_text("Placer dans le Dock")
        .maximize_with_text("Réduire/agrandir")
        .separator()
        .close_window_with_text("Fermer la fenêtre")
        .build()?;
    MenuBuilder::new(app).items(&[&nova, &edit, &view, &window]).build()
}

/// Dernière copie des tâches d'Aujourd'hui (posée par la page de Nova), pour l'écran « Nova injoignable ».
#[tauri::command]
fn snapshot(app: AppHandle) -> Option<serde_json::Value> {
    let text = fs::read_to_string(update::snapshot_file(&app)?).ok()?;
    serde_json::from_str(&text).ok()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let builder = tauri::Builder::default().plugin(tauri_plugin_opener::init());
    #[cfg(windows)]
    let builder = builder.plugin(tauri_plugin_notification::init());
    // Installateur d'Android (InstallerPlugin.kt) pour la mise à jour de l'appli.
    #[cfg(target_os = "android")]
    let builder = builder.plugin(update::plugin()).plugin(push::plugin());
    builder
        .setup(|app| {
            let handle = app.handle().clone();
            let saved = config_file(&handle)
                .and_then(|f| fs::read_to_string(f).ok())
                .and_then(|s| normalize(&s).ok())
                .filter(|url| usable_here(url).is_ok());
            app.manage(Server(Mutex::new(saved)));

            let nav = handle.clone();
            let popup = handle.clone();
            let builder = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .initialization_script(LINKS_SCRIPT)
                .initialization_script(update::identity_script(platform()))
                // Page de Nova chargée : une notification touchée avant l'ouverture de l'appli ouvre sa page.
                .on_page_load(|window, payload| {
                    if payload.event() == tauri::webview::PageLoadEvent::Finished {
                        let app = window.app_handle().clone();
                        let server = app.state::<Server>().0.lock().unwrap().clone();
                        if server.as_ref().is_some_and(|s| s.origin() == payload.url().origin()) {
                            push::open_pending(&app, server);
                        }
                    }
                })
                .on_navigation(move |url| allow_navigation(&nav, url))
                // Lien « nouvel onglet » : une page de Nova s'ouvre dans la fenêtre, le reste dans le navigateur.
                .on_new_window(move |url, _features| {
                    if allow_navigation(&popup, &url) && !is_local(&url) {
                        // Même raison que open_outside : pas d'attente sur le fil de la vue web.
                        let app = popup.clone();
                        std::thread::spawn(move || {
                            if let Some(window) = app.get_webview_window("main") {
                                let _ = window.navigate(url);
                            }
                        });
                    }
                    tauri::webview::NewWindowResponse::Deny
                });
            #[cfg(desktop)]
            let builder = builder
                .title("Nova")
                .inner_size(1360.0, 860.0)
                .min_inner_size(420.0, 560.0);
            builder.build()?;

            #[cfg(target_os = "macos")]
            {
                app.set_menu(build_menu(&handle)?)?;
                app.on_menu_event(|app, event| {
                    let Some(window) = app.get_webview_window("main") else {
                        return;
                    };
                    match event.id().as_ref() {
                        "reload" => {
                            let _ = window.eval("location.reload()");
                        }
                        "change-server" => {
                            let _ = window.navigate(launcher_url("?change=1"));
                        }
                        _ => {}
                    }
                });
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            start,
            set_server,
            probe,
            open_tailscale,
            snapshot
        ])
        .build(tauri::generate_context!())
        .expect("Nova Studio n'a pas pu démarrer")
        .run(|_app, _event| {
            // Mac : notification de Nova touchée (Nova.app ouvre nova-studio://open?path=…) : sa page, au premier plan.
            #[cfg(target_os = "macos")]
            if let tauri::RunEvent::Opened { urls } = &_event {
                if urls.iter().filter(|url| push::remember_link(url)).count() > 0 {
                    if let Some(window) = _app.get_webview_window("main") {
                        let _ = window.unminimize();
                        let _ = window.show();
                        let _ = window.set_focus();
                    }
                    // Avant la création de la fenêtre, le lien attend le chargement de la page de Nova.
                    if let Some(state) = _app.try_state::<Server>() {
                        let server = state.0.lock().unwrap().clone();
                        push::open_pending(_app, server);
                    }
                }
            }
            // Retour au premier plan (notification touchée, appli déjà ouverte) : sa page s'ouvre. Sur Android,
            // le onResume de l'activité arrive comme évènement de fenêtre (RunEvent::Resumed n'y est pas émis).
            #[cfg(mobile)]
            if let tauri::RunEvent::WindowEvent {
                event: tauri::WindowEvent::Resumed,
                ..
            } = _event
            {
                let server = _app.state::<Server>().0.lock().unwrap().clone();
                push::open_pending(_app, server);
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalize_adds_https_and_keeps_only_the_origin() {
        assert_eq!(
            normalize("ma-machine.tailnet.ts.net:8430").unwrap().as_str(),
            "https://ma-machine.tailnet.ts.net:8430/"
        );
        assert_eq!(
            normalize(" http://127.0.0.1:8430/?view=todo#x ").unwrap().as_str(),
            "http://127.0.0.1:8430/"
        );
        assert_eq!(
            normalize("https://moi:secret@nova.example/a/b").unwrap().as_str(),
            "https://nova.example/"
        );
    }

    #[test]
    fn normalize_refuses_other_schemes_and_empty() {
        assert!(normalize("").is_err());
        assert!(normalize("file:///etc/passwd").is_err());
        assert!(normalize("javascript:alert(1)").is_err());
    }

    #[test]
    fn home_is_loopback_only() {
        assert!(is_home(&normalize("http://127.0.0.1:8430").unwrap()));
        assert!(is_home(&normalize("http://localhost:8430").unwrap()));
        assert!(!is_home(&normalize("ma-machine.tailnet.ts.net:8430").unwrap()));
    }

    #[test]
    fn local_pages_are_the_app_own() {
        assert!(is_local(&Url::parse("tauri://localhost/index.html").unwrap()));
        assert!(is_local(&Url::parse("http://tauri.localhost/index.html").unwrap()));
        assert!(!is_local(&Url::parse("https://tauri.localhost.evil.example/").unwrap()));
        assert!(!is_local(&Url::parse("https://github.com/").unwrap()));
    }
}
