//! Mise à jour de Nova Studio elle-même (l'interface, servie par la machine maison, se met déjà à jour seule).
//!
//! La machine maison construit l'appli (scripts/build_native.sh) et publie un manifeste (/api/native) : version,
//! empreinte de build, taille et sha256 de chaque fichier. Les pages de Nova n'ont aucun accès natif : elles
//! parlent à l'appli en ouvrant une adresse réservée de leur propre origine, que l'appli intercepte sans la
//! charger (lib.rs, allow_navigation) :
//! - `/__nova_shell__/restart` : relance l'appli (Mac, après sa reconstruction par la machine maison) ;
//! - `/__nova_shell__/install?file=…&sha256=…&ticket=…` (Android et Windows) : télécharge le fichier (APK ou
//!   installateur Windows) avec le ticket à usage unique donné par le backend, vérifie son sha256, puis ouvre
//!   l'installateur d'Android (InstallerPlugin.kt) ou celui de Windows ;
//! - `/__nova_shell__/diagnostic` : ouvre la page « Diagnostic » de l'appli (src/diagnostic.rs), qui ramène à Nova ;
//! - `/__nova_shell__/notify?n=…` (Windows) : affiche les notifications relevées par la page ; touchée, chacune
//!   ouvre sa page (src/tray.rs) ;
//! - `/__nova_shell__/queue` : rend à la page les changements faits hors connexion (src/offline.rs), qu'elle
//!   applique puis acquitte par `/__nova_shell__/queue-done?ids=…`.
//! - `/__nova_shell__/flash?id=…&s=…` (Android) : joue le flash info parlé dans l'appli (FlashService.kt), écran
//!   éteint compris, avec ses commandes sur l'écran verrouillé et les écouteurs ; ailleurs, la page le joue.
//! - `/__nova_shell__/talk` (Android) : conversation vocale menée par l'appli (NovaTalkService.kt), qui continue
//!   écran verrouillé ; réponse `ok` faux si le micro n'est pas autorisé (la page la mène alors elle-même).
//! - `/__nova_shell__/audio-reset` (Android) : la page a rendu le micro ; écouteurs sortis du mode « appel », où la
//!   vue web les laissait parfois (musique muette dans les oreilles, NovaAudio.kt).
//! - `/__nova_shell__/duck?on=1|0` (Android) : baisse la musique (Spotify…) pendant la conversation vocale, puis la
//!   remet (NovaDuck.kt).
//! - `/__nova_shell__/dictate?op=start|stop|cancel&id=…` (Android) : dictée du chat par le téléphone (NovaDictate.kt),
//!   texte rendu au fur et à mesure (« dictate-text ») puis relu (« dictate-end ») ; réponse `ok` faux s'il ne sait
//!   pas (la page dicte alors elle-même).
//! - `/__nova_shell__/listen?op=start|stop|cancel&id=…` (Mac) : texte écrit pendant qu'on dicte, par macOS
//!   (listen.rs), pendant que la page enregistre ; « listen-text » au fur et à mesure, « listen-end » après l'arrêt.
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
#[cfg(any(target_os = "android", windows))]
const MAX_APK_BYTES: usize = 300 * 1024 * 1024;

/// Numéro de cette construction (100000 + nombre de commits : versionCode Android, posé aussi sur Mac par
/// scripts/build_native.sh et sur Windows par la CI), 0 sinon. Les empreintes des sources ne s'ordonnent pas : ce
/// numéro dit si une construction publiée est plus récente (Android refuse d'installer une version plus basse).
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
        // Windows : l'appli reste près de l'horloge fenêtre fermée et réveille la page chaque minute (évènement
        // `nova-shell-tick`) ; une notification touchée ouvre sa page (src/tray.rs).
        "tray": cfg!(windows),
        // Dernière copie d'Aujourd'hui pour l'écran « Nova injoignable » (action « snapshot »).
        "snapshot": true,
        // Page « Diagnostic » de l'appli (action « diagnostic »).
        "diagnostic": true,
        // Changements faits hors connexion, envoyés par la page (actions « queue » et « queue-done »).
        "queue": true,
        // Android : l'appli joue le flash info parlé elle-même, écran éteint compris (action « flash »).
        "flash": cfg!(target_os = "android"),
        // Android : musique baissée pendant la conversation vocale (action « duck »).
        "duck": cfg!(target_os = "android"),
        // Android : conversation vocale menée par l'appli, écran verrouillé compris (action « talk »).
        "talk": cfg!(target_os = "android"),
        // Android : la page signale qu'elle a rendu le micro (action « audio-reset »).
        "audio_reset": cfg!(target_os = "android"),
        // Android : dictée du chat par la reconnaissance vocale du téléphone (action « dictate »).
        "dictate": cfg!(target_os = "android"),
        // Mac (macOS 26 et plus) : texte écrit pendant qu'on dicte par la reconnaissance vocale de macOS (action « listen »).
        "listen": crate::listen::available(),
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
    /// `no_fcm` : pourquoi la machine maison n'a pas de projet Firebase utilisable (`fcm=0` ; « server » : aucun,
    /// « mismatch » : ses deux fichiers viennent de projets différents, `why=mismatch`) ; l'appli relève alors ses
    /// notifications. None : Firebase utilisable.
    Push {
        no_fcm: Option<&'static str>,
    },
    Install {
        file: String,
        sha256: String,
        ticket: String,
    },
    /// Windows : notifications relevées par la page (GET /api/push/poll), affichées par Windows.
    Notify {
        items: Vec<Notice>,
    },
    /// Dernière copie des tâches d'Aujourd'hui, montrée quand Nova est injoignable.
    Snapshot {
        items: Vec<TodayItem>,
    },
    /// Page « Diagnostic » de l'appli, à la place de celle de Nova.
    Diagnostic,
    /// Changements faits hors connexion, rendus à la page (src/offline.rs).
    Queue,
    /// Changements appliqués par la page : retirés de la file.
    QueueDone {
        ids: Vec<String>,
    },
    /// Conversation vocale menée par l'appli (Android), écran verrouillé compris.
    Talk,
    /// La page a rendu le micro : son remis hors du mode « appel » (Android).
    AudioReset,
    /// Dictée du chat par le téléphone (Android). `op` : start, stop ou cancel.
    Dictate {
        op: String,
        id: String,
    },
    /// Texte écrit par macOS pendant que la page enregistre une dictée (Mac). `op` : start, stop ou cancel.
    Listen {
        op: String,
        id: String,
    },
    /// Musique des autres applis baissée (`on`) ou remise, pendant la conversation vocale.
    Duck {
        on: bool,
    },
    /// Flash info parlé `id` (« 20261222-0700 »), joué par l'appli ; `subtitle` : sa date, sous « Flash info ».
    Flash {
        id: String,
        subtitle: String,
    },
}

/// Bulletin du flash info : « AAAAMMJJ-HHMM » (backend/flash.py).
fn valid_flash_id(id: &str) -> bool {
    id.len() == 13
        && id
            .char_indices()
            .all(|(i, c)| if i == 8 { c == '-' } else { c.is_ascii_digit() })
}

/// Tâche de la copie d'Aujourd'hui : son numéro chez Nova (absent avec une page de Nova d'avant les changements
/// hors connexion : la tâche ne se coche pas), son titre et son échéance.
#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct TodayItem {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub id: Option<u64>,
    pub title: String,
    pub when: String,
}

/// `d` : liste JSON de tâches `{"id", "title", "when"}`, 40 au plus. Une liste vide est valable (plus rien à faire).
fn snapshot_items(raw: &str) -> Option<Vec<TodayItem>> {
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
            .map(|v| TodayItem {
                id: v.get("id").and_then(|n| n.as_u64()).filter(|&n| n > 0),
                title: cut(v, "title", 200),
                when: cut(v, "when", 40),
            })
            .filter(|item| !item.title.is_empty())
            .collect(),
    )
}

/// Fichier de la dernière copie d'Aujourd'hui, dans les réglages de l'appli. Sur Android, app_config_dir est le
/// dossier de données de l'appli (Context.dataDir) : le widget « Aujourd'hui » y lit le même fichier (NovaWidget.kt).
pub fn snapshot_file(app: &AppHandle) -> Option<std::path::PathBuf> {
    app.path().app_config_dir().ok().map(|dir| dir.join("today.json"))
}

/// Contenu de today.json : `server` (l'adresse du Nova qui a posé la copie, comme server.txt), `at` et `items`.
fn snapshot_text(server: &Url, at: u64, items: &[TodayItem]) -> String {
    serde_json::json!({ "server": server.as_str(), "at": at, "items": items }).to_string()
}

/// Copie lue dans today.json, seulement si elle vient du Nova enregistré : celle d'un autre (adresse changée depuis)
/// n'est pas montrée, et ses tâches ne se cochent pas (leurs numéros sont ceux d'une autre base).
pub fn snapshot_for(text: &str, server: &Url) -> Option<serde_json::Value> {
    let copy: serde_json::Value = serde_json::from_str(text).ok()?;
    (copy.get("server").and_then(|s| s.as_str()) == Some(server.as_str())).then_some(copy)
}

/// Écrit le fichier à côté puis le renomme : le widget d'Android ne lit jamais une copie à moitié écrite, et une
/// file de changements hors connexion n'est jamais perdue à moitié.
pub fn write_atomic(file: &std::path::Path, text: &str) -> std::io::Result<()> {
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let part = file.with_extension("json.part");
    std::fs::write(&part, text)?;
    std::fs::rename(&part, file)
}

/// Notification à afficher sur Windows : titre, texte et page de Nova à ouvrir quand elle est touchée (« /?view=todo »,
/// vide sinon ; vérifiée de nouveau contre l'origine de Nova au clic, push::target).
#[derive(Debug, PartialEq, Eq)]
pub struct Notice {
    pub title: String,
    pub body: String,
    pub link: String,
}

/// `n` : liste JSON de notifications `{"title", "body", "url"}`, 10 au plus, textes raccourcis. Un lien qui n'est pas
/// un chemin de Nova (« /… ») est ignoré.
fn notify_items(raw: &str) -> Option<Vec<Notice>> {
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
    let items: Vec<Notice> = list
        .iter()
        .take(10)
        .map(|v| {
            let link = v.get("url").and_then(|s| s.as_str()).unwrap_or_default();
            let link = if link.len() <= 500 && link.starts_with('/') && !link.starts_with("//") {
                link.to_string()
            } else {
                String::new()
            };
            Notice {
                title: cut(v, "title", 120),
                body: cut(v, "body", 600),
                link,
            }
        })
        .filter(|n| !n.title.is_empty() || !n.body.is_empty())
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
        "diagnostic" => Some(Action::Diagnostic),
        "queue" => Some(Action::Queue),
        "queue-done" => {
            let raw = url
                .query_pairs()
                .find(|(k, _)| k == "ids")
                .map(|(_, v)| v.into_owned())?;
            let ids: Vec<String> = raw.split(',').map(str::to_string).collect();
            (ids.len() <= 50 && ids.iter().all(|id| crate::offline::valid_id(id))).then_some(Action::QueueDone { ids })
        }
        "push" => {
            let param = |name: &str| url.query_pairs().find(|(k, _)| k == name).map(|(_, v)| v.into_owned());
            let no_fcm = (param("fcm").as_deref() == Some("0")).then(|| match param("why").as_deref() {
                Some("mismatch") => "mismatch",
                _ => "server",
            });
            Some(Action::Push { no_fcm })
        }
        "talk" => Some(Action::Talk),
        "dictate" | "listen" => {
            let get = |k: &str| url.query_pairs().find(|(key, _)| key == k).map(|(_, v)| v.into_owned());
            let (op, id) = (get("op")?, get("id")?);
            let id_ok = (8..=40).contains(&id.len()) && id.chars().all(|c| c.is_ascii_alphanumeric());
            (matches!(op.as_str(), "start" | "stop" | "cancel") && id_ok).then_some(if action == "listen" {
                Action::Listen { op, id }
            } else {
                Action::Dictate { op, id }
            })
        }
        "audio-reset" => Some(Action::AudioReset),
        "duck" => match url
            .query_pairs()
            .find(|(k, _)| k == "on")
            .map(|(_, v)| v.into_owned())
            .as_deref()
        {
            Some("1") => Some(Action::Duck { on: true }),
            Some("0") => Some(Action::Duck { on: false }),
            _ => None,
        },
        "flash" => {
            let get = |k: &str| url.query_pairs().find(|(key, _)| key == k).map(|(_, v)| v.into_owned());
            let id = get("id")?;
            let subtitle: String = get("s").unwrap_or_default().chars().take(80).collect();
            valid_flash_id(&id).then_some(Action::Flash { id, subtitle })
        }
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

pub fn reply_with(
    app: &AppHandle,
    action: &str,
    ok: bool,
    message: impl Into<String>,
    data: Option<serde_json::Value>,
) {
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
                // Rien à répondre à la page : la copie sert à l'écran « Nova injoignable » et au widget
                // « Aujourd'hui » d'Android.
                let at = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs())
                    .unwrap_or(0);
                let text = snapshot_text(&server, at, &items);
                if snapshot_file(&app).is_some_and(|file| write_atomic(&file, &text).is_ok()) {
                    crate::push::today_changed(&app);
                }
            }
            Action::Diagnostic => {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.navigate(crate::local_page("?diagnostic=1"));
                }
            }
            Action::Queue => {
                let items = crate::offline::pending(&app, &server);
                reply_with(&app, "queue", true, "", Some(serde_json::json!({ "items": items })));
            }
            Action::QueueDone { ids } => {
                let ok = crate::offline::acknowledge(&app, &server, &ids);
                reply(&app, "queue-done", ok, "");
            }
            Action::Notify { items } => {
                let shown = show_notifications(&app, &items);
                reply(&app, "notify", shown, "");
            }
            Action::Duck { on } => crate::push::duck(&app, on),
            Action::AudioReset => crate::push::audio_reset(&app),
            Action::Dictate { op, id } => {
                // La suite (texte, fin) arrive à la page directement de NovaDictate.kt.
                let ok = crate::push::dictate(&app, &op, &id);
                if op == "start" {
                    reply_with(&app, "dictate", ok, "", Some(serde_json::json!({ "id": id })));
                }
            }
            Action::Listen { op, id } => crate::listen::run(&app, &server, &op, &id),
            Action::Talk => {
                let ok = crate::push::talk(&app);
                reply(&app, "talk", ok, "");
            }
            Action::Flash { id, subtitle } => {
                // Sans lecteur dans l'appli (Mac, Windows), la page joue le flash elle-même.
                let ok = crate::push::play_flash(&app, &id, &subtitle);
                reply(&app, "flash", ok, "");
            }
            Action::Push { no_fcm } => {
                let data = crate::push::register(&app, &server, no_fcm);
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

#[cfg(any(target_os = "android", windows))]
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
        // Nom de l'appli sous son icône et dans les réglages d'Android : « Nova » (res/values/strings.xml).
        return Ok("Autorise Nova à installer des applis (écran ouvert), puis relance la mise à jour.".into());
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
async fn install(_app: &AppHandle, _server: &Url, _file: &str, _sha256: &str, _ticket: &str) -> Result<String, String> {
    // Mac : l'appli se reconstruit sur la machine maison ; rien à télécharger pour rien.
    Err("Mise à jour par téléchargement prévue pour Android et Windows seulement".into())
}

/// Notifications de Windows (centre de notifications), une par élément ; touchée, sa page s'ouvre (src/tray.rs).
#[cfg(windows)]
fn show_notifications(app: &AppHandle, items: &[Notice]) -> bool {
    items.iter().all(|n| {
        crate::tray::notify(
            app,
            if n.title.is_empty() { "Nova" } else { &n.title },
            &n.body,
            &n.link,
        )
    })
}

#[cfg(not(windows))]
fn show_notifications(_app: &AppHandle, _items: &[Notice]) -> bool {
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
    fn today_snapshot_replaces_the_previous_copy_whole() {
        let dir = std::env::temp_dir().join(format!("nova-snapshot-{}", std::process::id()));
        let file = dir.join("config").join("today.json");
        write_atomic(&file, r#"{"at":1,"items":[]}"#).unwrap();
        write_atomic(&file, r#"{"at":2,"items":[]}"#).unwrap();
        assert_eq!(std::fs::read_to_string(&file).unwrap(), r#"{"at":2,"items":[]}"#);
        assert!(!file.with_extension("json.part").exists());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn today_snapshot_is_only_shown_for_its_nova() {
        let server = url("https://nova.ts.net:8430/");
        let item = TodayItem {
            id: Some(12),
            title: "Payer le loyer".into(),
            when: String::new(),
        };
        let text = snapshot_text(&server, 7, &[item]);
        let copy = snapshot_for(&text, &server).unwrap();
        assert_eq!(copy["at"], 7);
        assert_eq!(copy["items"][0]["id"], 12);
        // Autre Nova (adresse changée), même machine sur un autre port, copie sans adresse ou illisible : rien.
        assert_eq!(snapshot_for(&text, &url("https://autre.ts.net:8430/")), None);
        assert_eq!(snapshot_for(&text, &url("https://nova.ts.net/")), None);
        assert_eq!(snapshot_for(r#"{"at":1,"items":[]}"#, &server), None);
        assert_eq!(snapshot_for("pas du json", &server), None);
    }

    #[test]
    fn today_snapshot_keeps_ids_and_titles_and_is_bounded() {
        let mut u = url("https://nova.ts.net:8430/__nova_shell__/snapshot?k=cle");
        u.query_pairs_mut().append_pair(
            "d",
            r#"[{"id":12,"title":"Payer le loyer","when":"aujourd'hui"},{"when":"x"},{"id":"3","title":"Sans numéro"}]"#,
        );
        assert_eq!(
            parse(&u),
            Some(Action::Snapshot {
                items: vec![
                    TodayItem {
                        id: Some(12),
                        title: "Payer le loyer".into(),
                        when: "aujourd'hui".into()
                    },
                    TodayItem {
                        id: None,
                        title: "Sans numéro".into(),
                        when: String::new()
                    },
                ]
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
        let notice = |title: &str, body: &str, link: &str| Notice {
            title: title.into(),
            body: body.into(),
            link: link.into(),
        };
        let mut u = url("https://nova.ts.net:8430/__nova_shell__/notify?k=cle");
        u.query_pairs_mut().append_pair(
            "n",
            r#"[{"title":"Rappel","body":"Payer","url":"/?view=todo&todo=4"},{"x":1},{"title":"B"},
                {"title":"C","url":"https://ailleurs.example/"},{"title":"D","url":"//ailleurs.example/"}]"#,
        );
        assert_eq!(
            parse(&u),
            Some(Action::Notify {
                items: vec![
                    notice("Rappel", "Payer", "/?view=todo&todo=4"),
                    notice("B", "", ""),
                    notice("C", "", ""),
                    notice("D", "", ""),
                ]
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
    fn offline_queue_addresses() {
        assert_eq!(
            parse(&url("https://nova.ts.net:8430/__nova_shell__/queue?k=cle")),
            Some(Action::Queue)
        );
        assert_eq!(
            parse(&url(
                "https://nova.ts.net:8430/__nova_shell__/queue-done?k=cle&ids=0123456789abcdef,fedcba9876543210"
            )),
            Some(Action::QueueDone {
                ids: vec!["0123456789abcdef".into(), "fedcba9876543210".into()]
            })
        );
        for bad in [
            "",
            "ids=",
            "ids=0123456789abcdef,",
            "ids=../offline.json",
            "ids=0123456789ABCDEF",
        ] {
            assert_eq!(
                parse(&url(&format!("https://n/__nova_shell__/queue-done?k=cle&{bad}"))),
                None,
                "{bad}"
            );
        }
        let many = vec!["0123456789abcdef"; 51].join(",");
        assert_eq!(
            parse(&url(&format!("https://n/__nova_shell__/queue-done?k=cle&ids={many}"))),
            None
        );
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
            parse(&url("https://nova.ts.net:8430/__nova_shell__/diagnostic?k=cle")),
            Some(Action::Diagnostic)
        );
        assert_eq!(parse(&url("https://nova.ts.net:8430/__nova_shell__/diagnostic")), None);
        assert_eq!(
            parse(&url(&format!(
                "https://nova.ts.net:8430/__nova_shell__/install?file=nova-studio-android.apk&sha256={sha}&ticket=abc_D-1&k=cle"
            ))),
            Some(Action::Install { file: "nova-studio-android.apk".into(), sha256: sha.clone(), ticket: "abc_D-1".into() })
        );
        let push = |q: &str| parse(&url(&format!("https://nova.ts.net:8430/__nova_shell__/push?k=cle{q}")));
        assert_eq!(push("&fcm=1"), Some(Action::Push { no_fcm: None }));
        assert_eq!(push(""), Some(Action::Push { no_fcm: None }));
        assert_eq!(push("&fcm=0"), Some(Action::Push { no_fcm: Some("server") }));
        assert_eq!(
            push("&fcm=0&why=mismatch"),
            Some(Action::Push {
                no_fcm: Some("mismatch")
            })
        );
        assert_eq!(push("&fcm=0&why=autre"), Some(Action::Push { no_fcm: Some("server") }));
        assert_eq!(push("&fcm=1&why=mismatch"), Some(Action::Push { no_fcm: None }));
        assert_eq!(parse(&url("https://nova.ts.net:8430/?view=today")), None);
        assert_eq!(parse(&url("https://nova.ts.net:8430/__nova_shell__/rm?k=cle")), None);
    }

    #[test]
    fn dictee_demarree_arretee_ou_jetee() {
        let ask = |q: &str| {
            parse(&url(&format!(
                "https://nova.ts.net:8430/__nova_shell__/dictate?k=cle{q}"
            )))
        };
        for op in ["start", "stop", "cancel"] {
            assert_eq!(
                ask(&format!("&op={op}&id=0123456789abcdef")),
                Some(Action::Dictate {
                    op: op.into(),
                    id: "0123456789abcdef".into()
                })
            );
        }
        assert_eq!(
            parse(&url(
                "https://nova.ts.net:8430/__nova_shell__/listen?k=cle&op=stop&id=0123456789abcdef"
            )),
            Some(Action::Listen {
                op: "stop".into(),
                id: "0123456789abcdef".into()
            })
        );
        for bad in [
            "",
            "&op=start",
            "&op=listen&id=0123456789abcdef",
            "&op=start&id=court",
            "&op=start&id=0123456789%22%29%3B",
        ] {
            assert_eq!(ask(bad), None, "{bad}");
        }
    }

    #[test]
    fn duck_seulement_on_ou_off() {
        let duck = |q: &str| parse(&url(&format!("https://nova.ts.net:8430/__nova_shell__/duck?k=cle{q}")));
        assert_eq!(duck("&on=1"), Some(Action::Duck { on: true }));
        assert_eq!(
            parse(&url("https://nova.ts.net:8430/__nova_shell__/talk?k=cle")),
            Some(Action::Talk)
        );
        assert_eq!(parse(&url("https://nova.ts.net:8430/__nova_shell__/talk")), None);
        assert_eq!(
            parse(&url("https://nova.ts.net:8430/__nova_shell__/audio-reset?k=cle")),
            Some(Action::AudioReset)
        );
        assert_eq!(duck("&on=0"), Some(Action::Duck { on: false }));
        for bad in ["", "&on=oui", "&on=2"] {
            assert_eq!(duck(bad), None, "{bad}");
        }
    }

    #[test]
    fn flash_seulement_un_bulletin_valide() {
        let flash = |q: &str| parse(&url(&format!("https://nova.ts.net:8430/__nova_shell__/flash?k=cle{q}")));
        assert_eq!(
            flash("&id=20261222-0700&s=mardi%2022%20d%C3%A9cembre"),
            Some(Action::Flash {
                id: "20261222-0700".into(),
                subtitle: "mardi 22 décembre".into()
            })
        );
        assert_eq!(
            flash("&id=20261222-0700"),
            Some(Action::Flash {
                id: "20261222-0700".into(),
                subtitle: String::new()
            })
        );
        for bad in [
            "",
            "&id=../secret",
            "&id=2026122-07000",
            "&id=20261222_0700",
            "&id=20261222-07001",
        ] {
            assert_eq!(flash(bad), None, "{bad}");
        }
        let long = "x".repeat(300);
        match flash(&format!("&id=20261222-0700&s={long}")) {
            Some(Action::Flash { subtitle, .. }) => assert_eq!(subtitle.chars().count(), 80),
            other => panic!("{other:?}"),
        }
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
        assert!(s.contains("\"diagnostic\":true") && s.contains("\"queue\":true"));
        assert_eq!(s.contains("\"tray\":true"), cfg!(windows));
    }
}
