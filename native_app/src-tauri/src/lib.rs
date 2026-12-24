//! Nova Studio : l'interface de Nova dans une fenêtre d'appli (Mac, Windows, Android) au lieu d'un onglet de
//! navigateur.
//!
//! L'appli ne contient pas l'interface : elle ouvre celle que sert la machine maison (Next.js, port 8430). Une
//! mise à jour de Nova arrive donc partout sans réinstaller l'appli. Ce que l'appli ajoute :
//! - un écran de démarrage local (src/index.html) : adresse de Nova (saisie, ou QR code scanné sur Android),
//!   puis « Nova injoignable » avec un nouvel essai toutes les 2 secondes et un bouton qui ouvre Tailscale, au
//!   lieu de l'erreur du navigateur ;
//! - une page « Diagnostic » (src/diagnostic.rs) pour aider à distance ;
//! - sur « Nova injoignable », la dernière copie d'Aujourd'hui, à cocher et compléter hors connexion
//!   (src/offline.rs) ;
//! - les liens vers d'autres sites s'ouvrent dans le navigateur, jamais dans la fenêtre de Nova ;
//! - sur Mac, un menu (Recharger, Changer l'adresse de Nova, Diagnostic), et le texte écrit par macOS pendant qu'on
//!   dicte (src/listen.rs) ;
//! - sur Windows, une icône près de l'horloge : fermée, la fenêtre se cache et les notifications arrivent
//!   (src/tray.rs).
//!
//! Les pages de Nova n'ont aucun accès natif : seules les pages locales de l'appli appellent les commandes
//! ci-dessous (capabilities/default.json).

use std::{fs, path::PathBuf, sync::Mutex, sync::OnceLock, time::Duration};

mod diagnostic;
mod listen;
mod offline;
mod push;
#[cfg(windows)]
mod tray;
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
    let before = state.0.lock().unwrap().replace(url.clone());
    // Autre Nova : le widget « Aujourd'hui » d'Android ne montre plus la copie de l'ancien (NovaWidget.kt compare
    // l'adresse de la copie à server.txt). La copie et la file hors connexion restent liées à leur adresse
    // (update::snapshot_for, offline.rs).
    if before.as_ref() != Some(&url) {
        // Hors du fil principal, où tourne cette commande : l'appel au plugin Kotlin attend sa réponse.
        tauri::async_runtime::spawn(async move { push::today_changed(&app) });
    }
    Ok(Saved {
        home: is_home(&url),
        server: url.into(),
    })
}

/// QR code scanné (écran de démarrage, Android) : celui de Réglages > Appareils (« <adresse de Nova>/#pair=123456 »)
/// ou une simple adresse de Nova, vérifiée avant d'être gardée (read_qr).
#[derive(Serialize, Debug, PartialEq, Eq)]
struct Scanned {
    server: String,
    /// Code d'appairage à 6 chiffres, à donner une seule fois à la page de Nova (jamais enregistré).
    code: Option<String>,
}

const WRONG_QR: &str =
    "Ce QR code n'est pas celui de Nova : scanne celui de Réglages > Appareils, sur un appareil déjà connecté.";
const SILENT_QR: &str = "Nova ne répond pas à l'adresse de ce QR code : vérifie que Tailscale est actif et Nova \
                         allumée, puis scanne-le de nouveau.";

/// Texte du QR code -> origine de Nova et code d'appairage. Seulement http(s) ; sans « :// », une adresse seule
/// (un nom avec un point, ou un port), pas un texte quelconque (« mailto:… », coordonnées Wi-Fi).
fn parse_scan(text: &str) -> Result<Scanned, String> {
    let text = text.trim();
    if text.is_empty() || text.len() > 2000 || text.chars().any(char::is_whitespace) {
        return Err(WRONG_QR.into());
    }
    let with_scheme = text.contains("://");
    if !with_scheme && text.contains('@') {
        return Err(WRONG_QR.into());
    }
    let full = if with_scheme {
        text.to_string()
    } else {
        format!("https://{text}")
    };
    let url = Url::parse(&full).map_err(|_| WRONG_QR.to_string())?;
    let named = url.port().is_some() || url.host_str().is_some_and(|h| h.contains('.') || h.contains(':'));
    if !matches!(url.scheme(), "http" | "https") || !(with_scheme || named) {
        return Err(WRONG_QR.into());
    }
    let code = url
        .fragment()
        .unwrap_or_default()
        .split('&')
        .filter_map(|pair| pair.strip_prefix("pair="))
        .find(|c| c.len() == 6 && c.chars().all(|ch| ch.is_ascii_digit()))
        .map(str::to_string);
    let server = normalize(url.as_str()).map_err(|_| WRONG_QR.to_string())?;
    Ok(Scanned {
        server: server.into(),
        code,
    })
}

/// Nova est publiée sur le port 8430 (tailscale serve --https=8430) : une adresse sans port y est essayée aussi,
/// comme une adresse saisie (main.js).
fn with_nova_port(url: &Url) -> Option<Url> {
    if url.port().is_some() {
        return None;
    }
    let mut other = url.clone();
    other.set_port(Some(8430)).ok()?;
    Some(other)
}

/// Ce qui répond à une adresse : Nova, autre chose (un site, une affiche…) ou rien (Tailscale coupé, Nova arrêtée).
#[derive(Debug, PartialEq, Eq)]
enum Answer {
    Nova,
    Other,
    Silent,
}

/// Réponse de la route ouverte de Nova /api/health (sans appairage) : {"ok": true, …}.
fn is_nova_health(body: &[u8]) -> bool {
    serde_json::from_slice::<serde_json::Value>(body).is_ok_and(|v| v.get("ok") == Some(&serde_json::Value::Bool(true)))
}

async fn answer(server: &Url) -> Answer {
    let Ok(url) = server.join("backend/api/health") else {
        return Answer::Other;
    };
    match http().get(url).send().await {
        Ok(reply) => {
            let status = reply.status().as_u16();
            answer_of(status, &reply.bytes().await.unwrap_or_default())
        }
        Err(_) => Answer::Silent,
    }
}

/// Une réponse ne dit « autre site » que si elle le prouve : un 2xx qui n'est pas la santé de Nova, une redirection,
/// un 4xx. Une erreur 5xx ne prouve rien : Tailscale sans interface derrière (502, 504), ou l'interface de Nova dont
/// le serveur est arrêté ou redémarre (mise à jour), sa réécriture /backend répondant alors 500.
fn answer_of(status: u16, body: &[u8]) -> Answer {
    match status {
        500..=599 => Answer::Silent,
        200..=299 if is_nova_health(body) => Answer::Nova,
        _ => Answer::Other,
    }
}

/// Verdict sur un QR code scanné, d'après ce qui répond à son adresse (puis à son port 8430) : Nova, gardée à
/// l'adresse où elle répond. Autre chose : refusé, pour qu'un QR code d'affiche ou de site ne devienne pas l'adresse
/// de Nova (ouverte dans l'appli, avec window.__novaShell). Rien (ou une erreur 5xx) : le QR code d'appairage est
/// gardé (Nova sera jointe plus tard, son format est propre à Nova), une simple adresse est refusée.
fn checked(mut scanned: Scanned, answers: &[(Url, Answer)]) -> Result<Scanned, String> {
    if let Some((url, _)) = answers.iter().find(|(_, a)| *a == Answer::Nova) {
        scanned.server = url.to_string();
        return Ok(scanned);
    }
    if answers.iter().any(|(_, a)| *a == Answer::Other) {
        return Err(WRONG_QR.into());
    }
    if scanned.code.is_some() {
        Ok(scanned)
    } else {
        Err(SILENT_QR.into())
    }
}

#[tauri::command]
async fn read_qr(text: String) -> Result<Scanned, String> {
    let scanned = parse_scan(&text)?;
    let url = normalize(&scanned.server)?;
    let mut answers = Vec::new();
    for candidate in std::iter::once(url.clone()).chain(with_nova_port(&url)) {
        let got = answer(&candidate).await;
        let found = got == Answer::Nova;
        answers.push((candidate, got));
        if found {
            break;
        }
    }
    checked(scanned, &answers)
}

/// Client HTTP de l'appli vers Nova : réponse en 4 secondes au plus, sans suivre de redirection.
fn http() -> &'static reqwest::Client {
    static CLIENT: OnceLock<reqwest::Client> = OnceLock::new();
    CLIENT.get_or_init(|| {
        reqwest::Client::builder()
            .timeout(Duration::from_secs(4))
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .expect("client HTTP")
    })
}

/// « ok » : Nova répond. « down » : Tailscale répond mais l'interface de Nova est arrêtée (tailscale serve
/// renvoie 502 ou 504). « unreachable » : rien ne répond (Tailscale coupé, machine éteinte, mauvaise adresse).
#[tauri::command]
async fn probe(address: String) -> &'static str {
    match normalize(&address) {
        Ok(url) => probe_url(&url).await,
        Err(_) => "unreachable",
    }
}

async fn probe_url(url: &Url) -> &'static str {
    match http().head(url.clone()).send().await {
        Ok(r) if matches!(r.status().as_u16(), 502 | 504) => "down",
        Ok(_) => "ok",
        Err(_) => "unreachable",
    }
}

/// Page « Diagnostic » : sections de lignes prêtes à afficher (src/diagnostic.rs).
#[tauri::command]
async fn diagnostic(app: AppHandle) -> Vec<diagnostic::Section> {
    let server = app.state::<Server>().0.lock().unwrap().clone();
    diagnostic::collect(&app, server).await
}

/// Un autre VPN a-t-il pris la place de Tailscale (Android ne garde qu'un VPN à la fois) ? Vrai seulement si un
/// VPN est actif et qu'il n'est pas Tailscale ; faux ailleurs qu'Android ou sans réponse.
#[tauri::command]
fn other_vpn(app: AppHandle) -> bool {
    push::status(&app).is_some_and(|d| {
        d.get("vpn").and_then(|v| v.as_bool()) == Some(true)
            && d.get("vpnTailscale").and_then(|v| v.as_bool()) == Some(false)
    })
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

/// Écran de démarrage, rouvert par le menu (Mac) ou par la page de Nova (diagnostic) : « ?change=1 »,
/// « ?diagnostic=1 ». Windows et Android servent les pages locales en http://tauri.localhost.
fn local_page(query: &str) -> Url {
    let base = if cfg!(any(windows, target_os = "android")) {
        "http://tauri.localhost"
    } else {
        "tauri://localhost"
    };
    Url::parse(&format!("{base}/index.html{query}")).expect("adresse locale")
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
    let diagnostic = MenuItemBuilder::with_id("diagnostic", "Diagnostic…").build(app)?;
    let reload = MenuItemBuilder::with_id("reload", "Recharger")
        .accelerator("CmdOrCtrl+R")
        .build(app)?;
    // Éléments standard de macOS, avec leur texte en français (Tauri les nomme sinon en anglais).
    let nova = SubmenuBuilder::new(app, "Nova Studio")
        .about_with_text("À propos de Nova Studio", None)
        .separator()
        .item(&change)
        .item(&diagnostic)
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

/// Dernière copie des tâches d'Aujourd'hui (posée par la page de Nova), pour l'écran « Nova injoignable » : celle
/// du Nova enregistré seulement.
#[tauri::command]
fn snapshot(app: AppHandle, state: State<'_, Server>) -> Option<serde_json::Value> {
    let server = state.0.lock().unwrap().clone()?;
    let text = fs::read_to_string(update::snapshot_file(&app)?).ok()?;
    update::snapshot_for(&text, &server)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let builder = tauri::Builder::default();
    // Windows : l'appli reste près de l'horloge (src/tray.rs) ; la relancer (menu Démarrer, ouverture de session)
    // ramène la fenêtre de celle qui tourne déjà au lieu d'en ouvrir une seconde. En premier : rien d'autre ne
    // démarre dans la seconde.
    #[cfg(windows)]
    let builder = builder
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            tray::show_main(app)
        }))
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_autostart::Builder::new().build());
    let builder = builder.plugin(tauri_plugin_opener::init());
    // Installateur d'Android (InstallerPlugin.kt) pour la mise à jour de l'appli.
    #[cfg(target_os = "android")]
    let builder = builder.plugin(update::plugin()).plugin(push::plugin());
    // « Scanner le QR code » de l'écran de démarrage (permission : capabilities/mobile.json, pages locales).
    #[cfg(mobile)]
    let builder = builder.plugin(tauri_plugin_barcode_scanner::init());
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
                    if payload.event() == tauri::webview::PageLoadEvent::Started {
                        listen::page_left();
                    }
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
            #[cfg(windows)]
            tray::setup(&handle)?;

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
                            let _ = window.navigate(local_page("?change=1"));
                        }
                        "diagnostic" => {
                            let _ = window.navigate(local_page("?diagnostic=1"));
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
            other_vpn,
            snapshot,
            read_qr,
            diagnostic,
            offline::queue_list,
            offline::queue_add,
            offline::queue_done,
            offline::queue_remove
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
    fn scanned_pairing_qr_gives_origin_and_code() {
        assert_eq!(
            parse_scan(" https://ma-machine.mon-reseau.ts.net:8430/#pair=123456 ").unwrap(),
            Scanned {
                server: "https://ma-machine.mon-reseau.ts.net:8430/".into(),
                code: Some("123456".into())
            }
        );
        assert_eq!(
            parse_scan("http://127.0.0.1:8430/chemin?x=1#a=b&pair=000042").unwrap(),
            Scanned {
                server: "http://127.0.0.1:8430/".into(),
                code: Some("000042".into())
            }
        );
        // Code qui n'a pas 6 chiffres : l'adresse sert quand même, sans code.
        assert_eq!(parse_scan("https://nova.example/#pair=12345").unwrap().code, None);
        assert_eq!(parse_scan("https://nova.example/#pair=1234567").unwrap().code, None);
        assert_eq!(parse_scan("https://nova.example/?pair=123456").unwrap().code, None);
    }

    #[test]
    fn scanned_plain_address_is_accepted() {
        assert_eq!(
            parse_scan("ma-machine.mon-reseau.ts.net:8430").unwrap(),
            Scanned {
                server: "https://ma-machine.mon-reseau.ts.net:8430/".into(),
                code: None
            }
        );
        assert_eq!(parse_scan("nova.example").unwrap().server, "https://nova.example/");
    }

    #[test]
    fn scanned_other_qr_is_refused() {
        for bad in [
            "",
            "Bonjour tout le monde",
            "4006381333931",
            "WIFI:S:maison;T:WPA;P:secret;;",
            "mailto:quelqu-un@example.org",
            "ftp://nova.example/",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "nova",
        ] {
            assert_eq!(parse_scan(bad), Err(WRONG_QR.to_string()), "{bad}");
        }
    }

    #[test]
    fn scanned_address_is_kept_only_where_nova_answers() {
        let scanned = |code: Option<&str>| Scanned {
            server: "https://nova.example/".into(),
            code: code.map(str::to_string),
        };
        let here = Url::parse("https://nova.example/").unwrap();
        let port = with_nova_port(&here).unwrap();
        assert_eq!(port.as_str(), "https://nova.example:8430/");
        assert_eq!(with_nova_port(&port), None);
        // Nova répond sur son port : c'est l'adresse gardée.
        assert_eq!(
            checked(
                scanned(None),
                &[(here.clone(), Answer::Silent), (port.clone(), Answer::Nova)]
            )
            .unwrap()
            .server,
            "https://nova.example:8430/"
        );
        // Un autre site (affiche, menu, lien) : refusé, code d'appairage ou pas.
        for code in [None, Some("123456")] {
            assert_eq!(
                checked(
                    scanned(code),
                    &[(here.clone(), Answer::Other), (port.clone(), Answer::Silent)]
                ),
                Err(WRONG_QR.to_string())
            );
        }
        // Rien ne répond : le QR code d'appairage est gardé, une simple adresse non.
        let silent = [(here.clone(), Answer::Silent), (port.clone(), Answer::Silent)];
        assert_eq!(
            checked(scanned(Some("123456")), &silent).unwrap(),
            scanned(Some("123456"))
        );
        assert_eq!(checked(scanned(None), &silent), Err(SILENT_QR.to_string()));
        // Serveur de Nova en train de redémarrer : l'interface répond 500, le QR code d'appairage est gardé.
        let restarting = [(here.clone(), answer_of(500, b"Internal Server Error"))];
        assert_eq!(
            checked(scanned(Some("123456")), &restarting).unwrap(),
            scanned(Some("123456"))
        );
        assert_eq!(checked(scanned(None), &restarting), Err(SILENT_QR.to_string()));
    }

    #[test]
    fn only_a_real_answer_proves_another_site() {
        assert_eq!(answer_of(200, br#"{"ok": true}"#), Answer::Nova);
        assert_eq!(answer_of(200, b"<html>Bienvenue</html>"), Answer::Other);
        for status in [301, 302, 401, 403, 404] {
            assert_eq!(answer_of(status, b""), Answer::Other, "{status}");
        }
        for status in [500, 502, 503, 504] {
            assert_eq!(answer_of(status, br#"{"ok": true}"#), Answer::Silent, "{status}");
        }
    }

    #[test]
    fn nova_health_is_recognized() {
        assert!(is_nova_health(br#"{"ok": true, "clients": 2, "version": "abc"}"#));
        assert!(is_nova_health(br#"{"ok":true}"#));
        assert!(!is_nova_health(br#"{"ok": false}"#));
        assert!(!is_nova_health(br#"{"ok": "true"}"#));
        assert!(!is_nova_health(b"<html>Bienvenue</html>"));
        assert!(!is_nova_health(b""));
    }

    #[test]
    fn local_page_is_local() {
        assert!(is_local(&local_page("?diagnostic=1")));
        assert_eq!(local_page("?change=1").query(), Some("change=1"));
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
