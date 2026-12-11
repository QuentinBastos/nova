//! Mise à jour de Nova Studio elle-même (l'interface, servie par la machine maison, se met déjà à jour seule).
//!
//! La machine maison construit l'appli (scripts/build_native.sh) et publie un manifeste (/api/native) : version,
//! empreinte de build, taille et sha256 de chaque fichier. Les pages de Nova n'ont aucun accès natif : elles
//! parlent à l'appli en ouvrant une adresse réservée de leur propre origine, que l'appli intercepte sans la
//! charger (lib.rs, allow_navigation) :
//! - `/__nova_shell__/restart` : relance l'appli (Mac, après sa reconstruction par la machine maison) ;
//! - `/__nova_shell__/install?file=…&sha256=…&ticket=…` (Android) : télécharge l'APK avec le ticket à usage unique
//!   donné par le backend, vérifie son sha256, puis ouvre l'installateur d'Android (InstallerPlugin.kt).
//!
//! L'appli répond à la page par un évènement `nova-shell` (window), et dit qui elle est à chaque page par
//! `window.__novaShell` = {version, build, platform}.

use std::sync::OnceLock;

use serde::Serialize;
use tauri::{AppHandle, Manager, Url};

pub const PREFIX: &str = "/__nova_shell__/";
/// Empreinte des sources de l'appli (git rev-parse HEAD:native_app), posée par scripts/build_native.sh.
pub const BUILD: &str = match option_env!("NOVA_STUDIO_BUILD") {
    Some(b) => b,
    None => "dev",
};
const MAX_APK_BYTES: usize = 300 * 1024 * 1024;

/// versionCode Android de cette construction (scripts/build_native.sh), 0 sinon : une mise à jour n'est proposée
/// que plus haute, Android refusant d'installer une version plus basse.
pub const VERSION_CODE: &str = match option_env!("NOVA_STUDIO_VERSION_CODE") {
    Some(c) => c,
    None => "0",
};

/// Clé tirée au démarrage de l'appli, donnée aux pages de Nova par window.__novaShell et exigée par les adresses
/// réservées : un lien écrit d'avance (dans un ticket, une réponse d'IA) ne la connaît pas et ne déclenche rien.
pub fn key() -> &'static str {
    static KEY: OnceLock<String> = OnceLock::new();
    KEY.get_or_init(|| {
        let mut bytes = [0u8; 16];
        getrandom::fill(&mut bytes).expect("source d'aléa du système");
        bytes.iter().map(|b| format!("{b:02x}")).collect()
    })
}

/// Script posé dans chaque page : qui est l'appli, pour que Réglages > Nova Studio la compare au manifeste.
/// `bundle` : dossier de l'appli sur un Mac (la reconstruite par la machine maison est seule à pouvoir se relancer).
pub fn identity_script(platform: &str) -> String {
    let bundle = std::env::current_exe()
        .ok()
        .and_then(|exe| {
            exe.ancestors()
                .find(|p| p.extension().is_some_and(|e| e == "app"))
                .map(|p| p.to_path_buf())
        })
        .map(|p| p.to_string_lossy().into_owned());
    let info = serde_json::json!({
        "version": env!("CARGO_PKG_VERSION"),
        "build": BUILD,
        "version_code": VERSION_CODE.parse::<u32>().unwrap_or(0),
        "platform": platform,
        "bundle": bundle,
        // L'appli sait télécharger et installer sa mise à jour (Android, Windows) ; le Mac se reconstruit en place.
        "install": cfg!(any(target_os = "android", windows)),
        // Windows : la page relève les notifications et l'appli les affiche (action « notify »).
        "notify": cfg!(windows),
        // Dernière copie d'Aujourd'hui pour l'écran « Nova injoignable » (action « snapshot »).
        "snapshot": true,
        "key": key(),
    });
    format!("window.__novaShell = Object.freeze({info});")
}

/// Fichier demandé : un nom simple, sans dossier (le backend n'en sert que d'une liste blanche).
pub fn valid_file(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 80
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.'))
        && !name.starts_with('.')
}

pub fn valid_sha256(hex: &str) -> bool {
    hex.len() == 64 && hex.chars().all(|c| c.is_ascii_hexdigit())
}

#[derive(Debug, PartialEq, Eq)]
pub enum Action {
    Restart,
    /// Notifications : jeton FCM et clé de l'appareil, ou relève sans Firebase, rendus à la page (push.rs).
    /// `fcm` faux : la machine maison n'a pas de projet Firebase utilisable, l'appli relève ses notifications.
    Push {
        fcm: bool,
    },
    Install {
        file: String,
        sha256: String,
        ticket: String,
    },
    /// Windows : notifications relevées par la page (GET /api/push/poll), affichées par Windows. Titre et texte.
    Notify {
        items: Vec<(String, String)>,
    },
    /// Dernière copie des tâches d'Aujourd'hui (titre, échéance), montrée quand Nova est injoignable.
    Snapshot {
        items: Vec<(String, String)>,
    },
}

/// `d` : liste JSON de tâches `{"title", "when"}`, 40 au plus. Une liste vide est valable (plus rien à faire).
fn snapshot_items(raw: &str) -> Option<Vec<(String, String)>> {
    if raw.len() > 30_000 {
        return None;
    }
    let list: Vec<serde_json::Value> = serde_json::from_str(raw).ok()?;
    let cut = |v: &serde_json::Value, key: &str, n: usize| -> String {
        v.get(key)
            .and_then(|s| s.as_str())
            .unwrap_or_default()
            .chars()
            .take(n)
            .collect()
    };
    Some(
        list.iter()
            .take(40)
            .map(|v| (cut(v, "title", 200), cut(v, "when", 40)))
            .filter(|(title, _)| !title.is_empty())
            .collect(),
    )
}

/// Fichier de la dernière copie d'Aujourd'hui, dans les réglages de l'appli.
pub fn snapshot_file(app: &AppHandle) -> Option<std::path::PathBuf> {
    app.path().app_config_dir().ok().map(|dir| dir.join("today.json"))
}

/// `n` : liste JSON de notifications `{"title", "body"}`, 10 au plus, textes raccourcis.
fn notify_items(raw: &str) -> Option<Vec<(String, String)>> {
    if raw.len() > 20_000 {
        return None;
    }
    let list: Vec<serde_json::Value> = serde_json::from_str(raw).ok()?;
    let cut = |v: &serde_json::Value, key: &str, n: usize| -> String {
        v.get(key)
            .and_then(|s| s.as_str())
            .unwrap_or_default()
            .chars()
            .take(n)
            .collect()
    };
    let items: Vec<(String, String)> = list
        .iter()
        .take(10)
        .map(|v| (cut(v, "title", 120), cut(v, "body", 600)))
        .filter(|(title, body)| !title.is_empty() || !body.is_empty())
        .collect();
    (!items.is_empty()).then_some(items)
}

/// Adresse réservée -> action. None : pas une adresse de l'appli, ou paramètres invalides.
pub fn parse(url: &Url) -> Option<Action> {
    parse_with_key(url, key())
}

fn parse_with_key(url: &Url, expected: &str) -> Option<Action> {
    let action = url.path().strip_prefix(PREFIX)?;
    let given = url.query_pairs().find(|(k, _)| k == "k").map(|(_, v)| v.into_owned());
    if given.as_deref() != Some(expected) {
        return None; // lien sans la clé de cette session de l'appli : ignoré
    }
    match action {
        "restart" => Some(Action::Restart),
        "push" => Some(Action::Push {
            fcm: url.query_pairs().all(|(k, v)| k != "fcm" || v != "0"),
        }),
        "snapshot" => {
            let raw = url.query_pairs().find(|(k, _)| k == "d").map(|(_, v)| v.into_owned())?;
            snapshot_items(&raw).map(|items| Action::Snapshot { items })
        }
        "notify" => {
            let raw = url.query_pairs().find(|(k, _)| k == "n").map(|(_, v)| v.into_owned())?;
            notify_items(&raw).map(|items| Action::Notify { items })
        }
        "install" => {
            let get = |k: &str| url.query_pairs().find(|(key, _)| key == k).map(|(_, v)| v.into_owned());
            let (file, sha256, ticket) = (get("file")?, get("sha256")?.to_lowercase(), get("ticket")?);
            let ticket_ok = !ticket.is_empty()
                && ticket.len() <= 100
                && ticket
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_'));
            (valid_file(&file) && valid_sha256(&sha256) && ticket_ok).then_some(Action::Install {
                file,
                sha256,
                ticket,
            })
        }
        _ => None,
    }
}

#[derive(Serialize)]
struct Reply<'a> {
    action: &'a str,
    ok: bool,
    message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    data: Option<serde_json::Value>,
}

/// Réponse à la page (évènement `nova-shell`), sur la fenêtre principale.
fn reply(app: &AppHandle, action: &str, ok: bool, message: impl Into<String>) {
    reply_with(app, action, ok, message, None)
}

fn reply_with(app: &AppHandle, action: &str, ok: bool, message: impl Into<String>, data: Option<serde_json::Value>) {
    let detail = serde_json::to_string(&Reply {
        action,
        ok,
        message: message.into(),
        data,
    })
    .unwrap_or_default();
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.eval(format!(
            "window.dispatchEvent(new CustomEvent('nova-shell', {{ detail: {detail} }}))"
        ));
    }
}

/// Exécute l'action (hors du fil de la vue web : téléchargement et installation peuvent durer).
pub fn run(app: &AppHandle, server: &Url, action: Action) {
    let app = app.clone();
    let server = server.clone();
    tauri::async_runtime::spawn(async move {
        match action {
            Action::Restart => {
                #[cfg(desktop)]
                app.restart();
                #[cfg(mobile)]
                reply(
                    &app,
                    "restart",
                    false,
                    "Relance automatique impossible ici : ferme puis rouvre l'appli.",
                );
            }
            Action::Snapshot { items } => {
                // Rien à répondre à la page : la copie sert seulement à l'écran « Nova injoignable ».
                let at = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs())
                    .unwrap_or(0);
                let items: Vec<_> = items
                    .iter()
                    .map(|(title, when)| serde_json::json!({ "title": title, "when": when }))
                    .collect();
                if let Some(file) = snapshot_file(&app) {
                    let _ = file.parent().map(std::fs::create_dir_all);
                    let _ = std::fs::write(file, serde_json::json!({ "at": at, "items": items }).to_string());
                }
            }
            Action::Notify { items } => {
                let shown = show_notifications(&app, &items);
                reply(&app, "notify", shown, "");
            }
            Action::Push { fcm } => {
                let data = crate::push::register(&app, &server, fcm);
                let ok = data.get("available").and_then(|v| v.as_bool()) == Some(true);
                reply_with(&app, "push", ok, "", Some(data));
            }
            Action::Install { file, sha256, ticket } => {
                let result = install(&app, &server, &file, &sha256, &ticket).await;
                match result {
                    Ok(message) => reply(&app, "install", true, message),
                    Err(message) => reply(&app, "install", false, message),
                }
            }
        }
    });
}

async fn download(server: &Url, file: &str, sha256: &str, ticket: &str) -> Result<Vec<u8>, String> {
    use sha2::{Digest, Sha256};
    let mut url = server
        .join(&format!("backend/api/native/download/{file}"))
        .map_err(|e| e.to_string())?;
    url.query_pairs_mut().append_pair("ticket", ticket);
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(600))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client
        .get(url)
        .send()
        .await
        .map_err(|e| format!("Téléchargement impossible : {e}"))?;
    if !resp.status().is_success() {
        return Err(format!("Téléchargement refusé par Nova ({})", resp.status()));
    }
    if resp.content_length().is_some_and(|n| n as usize > MAX_APK_BYTES) {
        return Err("Fichier trop gros".into());
    }
    let bytes = resp
        .bytes()
        .await
        .map_err(|e| format!("Téléchargement interrompu : {e}"))?;
    if bytes.len() > MAX_APK_BYTES {
        return Err("Fichier trop gros".into());
    }
    let got = format!("{:x}", Sha256::digest(&bytes));
    if got != sha256 {
        return Err("Fichier abîmé ou différent de celui annoncé (sha256) : rien n'a été installé".into());
    }
    Ok(bytes.to_vec())
}

#[cfg(target_os = "android")]
async fn install(app: &AppHandle, server: &Url, file: &str, sha256: &str, ticket: &str) -> Result<String, String> {
    let bytes = download(server, file, sha256, ticket).await?;
    let dir = app.path().app_cache_dir().map_err(|e| e.to_string())?.join("updates");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    // Préparé à côté puis renommé : l'installateur ne voit jamais un fichier à moitié écrit.
    let part = dir.join(format!("{file}.part"));
    let apk = dir.join(file);
    std::fs::write(&part, &bytes).map_err(|e| format!("Écriture impossible : {e}"))?;
    std::fs::rename(&part, &apk).map_err(|e| format!("Écriture impossible : {e}"))?;
    let installer = app.state::<Installer>();
    let res: serde_json::Value = installer
        .0
        .run_mobile_plugin("install", serde_json::json!({ "path": apk.to_string_lossy() }))
        .map_err(|e| format!("Installateur d'Android indisponible : {e}"))?;
    if res.get("permission").and_then(|v| v.as_bool()) == Some(true) {
        return Ok("Autorise Nova Studio à installer des applis (écran ouvert), puis relance la mise à jour.".into());
    }
    Ok("Installateur ouvert : confirme la mise à jour.".into())
}

/// Windows : l'installateur (construit par la CI GitHub, servi par la machine maison) est téléchargé, vérifié,
/// puis ouvert ; l'appli se ferme pour qu'il puisse remplacer ses fichiers (sa dernière page relance l'appli).
#[cfg(windows)]
async fn install(app: &AppHandle, server: &Url, file: &str, sha256: &str, ticket: &str) -> Result<String, String> {
    if !file.ends_with(".exe") {
        return Err("Ce fichier n'est pas un installateur Windows".into());
    }
    let bytes = download(server, file, sha256, ticket).await?;
    let dir = app.path().app_cache_dir().map_err(|e| e.to_string())?.join("updates");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let part = dir.join(format!("{file}.part"));
    let exe = dir.join(file);
    std::fs::write(&part, &bytes).map_err(|e| format!("Écriture impossible : {e}"))?;
    std::fs::rename(&part, &exe).map_err(|e| format!("Écriture impossible : {e}"))?;
    std::process::Command::new(&exe)
        .spawn()
        .map_err(|e| format!("Installateur impossible à ouvrir : {e}"))?;
    let app = app.clone();
    std::thread::spawn(move || {
        // Le temps que la page affiche la réponse.
        std::thread::sleep(std::time::Duration::from_secs(2));
        app.exit(0);
    });
    Ok("Installateur ouvert : suis ses étapes. Nova Studio se ferme pendant l'installation.".into())
}

#[cfg(not(any(target_os = "android", windows)))]
async fn install(_app: &AppHandle, server: &Url, file: &str, sha256: &str, ticket: &str) -> Result<String, String> {
    // Mac : l'appli se reconstruit sur la machine maison (téléchargement vérifié seulement, pour que l'erreur soit
    // claire si une page le demande quand même).
    download(server, file, sha256, ticket).await?;
    Err("Mise à jour par téléchargement prévue pour Android et Windows seulement".into())
}

/// Notifications de Windows (centre de notifications), une par élément.
#[cfg(windows)]
fn show_notifications(app: &AppHandle, items: &[(String, String)]) -> bool {
    use tauri_plugin_notification::NotificationExt;
    items.iter().all(|(title, body)| {
        app.notification()
            .builder()
            .title(if title.is_empty() { "Nova" } else { title })
            .body(body)
            .show()
            .is_ok()
    })
}

#[cfg(not(windows))]
fn show_notifications(_app: &AppHandle, _items: &[(String, String)]) -> bool {
    false // Mac : Nova.app ; Android : Firebase ou relève par l'appli
}

/// Poignée du plugin Kotlin d'installation (Android).
#[cfg(target_os = "android")]
pub struct Installer(pub tauri::plugin::PluginHandle<tauri::Wry>);

#[cfg(target_os = "android")]
pub fn plugin() -> tauri::plugin::TauriPlugin<tauri::Wry> {
    tauri::plugin::Builder::new("installer")
        .setup(|app, api| {
            let handle = api.register_android_plugin("com.nova.studio", "InstallerPlugin")?;
            app.manage(Installer(handle));
            Ok(())
        })
        .build()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    const K: &str = "cle";

    fn parse(url: &Url) -> Option<Action> {
        parse_with_key(url, K)
    }

    #[test]
    fn today_snapshot_keeps_titles_only_and_is_bounded() {
        let mut u = url("https://nova.ts.net:8430/__nova_shell__/snapshot?k=cle");
        u.query_pairs_mut()
            .append_pair("d", r#"[{"title":"Payer le loyer","when":"aujourd'hui"},{"when":"x"}]"#);
        assert_eq!(
            parse(&u),
            Some(Action::Snapshot {
                items: vec![("Payer le loyer".into(), "aujourd'hui".into())]
            })
        );
        let mut empty = url("https://nova.ts.net:8430/__nova_shell__/snapshot?k=cle");
        empty.query_pairs_mut().append_pair("d", "[]");
        assert_eq!(parse(&empty), Some(Action::Snapshot { items: vec![] }));
        let mut bad = url("https://nova.ts.net:8430/__nova_shell__/snapshot?k=cle");
        bad.query_pairs_mut().append_pair("d", "pas du json");
        assert_eq!(parse(&bad), None);
    }

    #[test]
    fn notifications_from_the_page_are_bounded() {
        let mut u = url("https://nova.ts.net:8430/__nova_shell__/notify?k=cle");
        u.query_pairs_mut()
            .append_pair("n", r#"[{"title":"Rappel","body":"Payer"},{"x":1},{"title":"B"}]"#);
        assert_eq!(
            parse(&u),
            Some(Action::Notify {
                items: vec![("Rappel".into(), "Payer".into()), ("B".into(), String::new())]
            })
        );
        let mut empty = url("https://nova.ts.net:8430/__nova_shell__/notify?k=cle");
        empty.query_pairs_mut().append_pair("n", "[]");
        assert_eq!(parse(&empty), None);
        let mut long = url("https://nova.ts.net:8430/__nova_shell__/notify?k=cle");
        let many = format!("[{}]", vec![r#"{"title":"x"}"#; 30].join(","));
        long.query_pairs_mut().append_pair("n", &many);
        assert!(matches!(parse(&long), Some(Action::Notify { items }) if items.len() == 10));
    }

    #[test]
    fn reserved_address_without_the_key_does_nothing() {
        assert_eq!(
            parse_with_key(&url("https://nova.ts.net:8430/__nova_shell__/restart"), K),
            None
        );
        assert_eq!(
            parse_with_key(&url("https://nova.ts.net:8430/__nova_shell__/restart?k=autre"), K),
            None
        );
        assert_eq!(
            super::parse(&url("https://nova.ts.net:8430/__nova_shell__/restart?k=cle")),
            None
        );
        assert_eq!(key().len(), 32);
    }

    #[test]
    fn parse_reserved_addresses() {
        let sha = "a".repeat(64);
        assert_eq!(
            parse(&url("https://nova.ts.net:8430/__nova_shell__/restart?k=cle")),
            Some(Action::Restart)
        );
        assert_eq!(
            parse(&url(&format!(
                "https://nova.ts.net:8430/__nova_shell__/install?file=nova-studio-android.apk&sha256={sha}&ticket=abc_D-1&k=cle"
            ))),
            Some(Action::Install { file: "nova-studio-android.apk".into(), sha256: sha.clone(), ticket: "abc_D-1".into() })
        );
        assert_eq!(parse(&url("https://nova.ts.net:8430/?view=today")), None);
        assert_eq!(parse(&url("https://nova.ts.net:8430/__nova_shell__/rm?k=cle")), None);
    }

    #[test]
    fn parse_refuses_bad_parameters() {
        let sha = "a".repeat(64);
        for bad in [
            format!("file=../x.apk&sha256={sha}&ticket=t"),
            format!("file=a%2Fb.apk&sha256={sha}&ticket=t"),
            format!("file=.hidden&sha256={sha}&ticket=t"),
            "file=x.apk&sha256=1234&ticket=t".to_string(),
            format!("file=x.apk&sha256={sha}&ticket=a%20b"),
            format!("file=x.apk&sha256={sha}"),
        ] {
            assert_eq!(
                parse(&url(&format!("https://n/__nova_shell__/install?{bad}&k=cle"))),
                None,
                "{bad}"
            );
        }
    }

    #[test]
    fn identity_is_frozen_json() {
        let s = identity_script("android");
        assert!(s.starts_with("window.__novaShell = Object.freeze({") && s.contains("\"platform\":\"android\""));
    }
}
