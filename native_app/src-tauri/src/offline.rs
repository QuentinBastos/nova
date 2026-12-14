//! Changements faits hors connexion, sur l'écran « Nova injoignable » : une tâche de la dernière copie
//! d'Aujourd'hui cochée, une tâche ajoutée.
//!
//! L'appli ne les envoie pas elle-même (sur ordinateur, elle n'a pas de jeton de Nova ; sur Android non plus, pour
//! l'instant). Elle les garde dans une file (`offline.json`, dossier de réglages de l'appli) ; la page de Nova la
//! demande à son chargement (adresse réservée « queue », src/update.rs), applique chaque changement avec ses requêtes
//! habituelles, puis dit lesquels sont passés (« queue-done ») : l'appli les retire.
//!
//! La file porte l'adresse du Nova où ses changements ont été faits : les numéros de tâches sont ceux de sa base.
//! Après « Changer d'adresse » (Nova réinstallé, ou celui de quelqu'un d'autre), elle n'est ni montrée ni rendue à
//! la page, et le premier changement fait pour la nouvelle adresse la remplace.

use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, Url};

/// Au plus 50 changements en attente, titres de 200 caractères (comme la copie d'Aujourd'hui).
const MAX_CHANGES: usize = 50;
const MAX_TITLE: usize = 200;

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "lowercase")]
pub enum Change {
    /// Tâche `todo` de la copie cochée (son titre, pour l'affichage).
    Done { id: String, todo: u64, title: String },
    /// Nouvelle tâche.
    Add { id: String, title: String },
}

impl Change {
    fn id(&self) -> &str {
        match self {
            Change::Done { id, .. } | Change::Add { id, .. } => id,
        }
    }
}

/// Identifiant unique d'un changement : la page s'en sert pour ne pas l'appliquer deux fois.
fn new_id() -> String {
    let mut bytes = [0u8; 8];
    getrandom::fill(&mut bytes).expect("source d'aléa du système");
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

pub fn valid_id(id: &str) -> bool {
    id.len() == 16 && id.chars().all(|c| matches!(c, '0'..='9' | 'a'..='f'))
}

fn add(list: &mut Vec<Change>, title: &str) -> Result<(), String> {
    let title: String = title.trim().chars().take(MAX_TITLE).collect();
    if title.is_empty() {
        return Err("Écris d'abord la tâche.".into());
    }
    room(list)?;
    list.push(Change::Add { id: new_id(), title });
    Ok(())
}

/// Une tâche déjà cochée ici ne l'est pas deux fois.
fn done(list: &mut Vec<Change>, todo: u64, title: &str) -> Result<(), String> {
    if list
        .iter()
        .any(|c| matches!(c, Change::Done { todo: t, .. } if *t == todo))
    {
        return Ok(());
    }
    room(list)?;
    list.push(Change::Done {
        id: new_id(),
        todo,
        title: title.trim().chars().take(MAX_TITLE).collect(),
    });
    Ok(())
}

fn room(list: &[Change]) -> Result<(), String> {
    if list.len() >= MAX_CHANGES {
        return Err(format!(
            "Déjà {MAX_CHANGES} changements en attente : la suite quand Nova répondra."
        ));
    }
    Ok(())
}

fn remove(list: &mut Vec<Change>, ids: &[String]) {
    list.retain(|c| !ids.iter().any(|id| id == c.id()));
}

fn queue_file(app: &AppHandle) -> Result<PathBuf, String> {
    app.path()
        .app_config_dir()
        .map(|dir| dir.join("offline.json"))
        .map_err(|e| format!("Dossier de l'appli introuvable : {e}"))
}

/// Contenu de `offline.json` : l'adresse de Nova (origine, comme server.txt) et ses changements.
#[derive(Serialize, Deserialize)]
struct Queue {
    server: String,
    changes: Vec<Change>,
}

/// Changements faits pour ce Nova. File absente, illisible ou d'une autre adresse : vide.
fn load(file: &Path, server: &Url) -> Vec<Change> {
    std::fs::read_to_string(file)
        .ok()
        .and_then(|text| serde_json::from_str::<Queue>(&text).ok())
        .filter(|queue| queue.server == server.as_str())
        .map(|queue| queue.changes)
        .unwrap_or_default()
}

/// Adresse de Nova enregistrée : sans elle, pas de file.
fn current(app: &AppHandle) -> Result<Url, String> {
    app.state::<crate::Server>()
        .0
        .lock()
        .unwrap()
        .clone()
        .ok_or_else(|| "Entre d'abord l'adresse de Nova.".to_string())
}

/// L'écran de l'appli et la page de Nova ne touchent jamais la file en même temps.
static LOCK: Mutex<()> = Mutex::new(());

/// Lit, change puis réécrit la file d'un coup (écrite à côté puis renommée) ; rend la file à jour.
fn update_file(
    file: &Path,
    server: &Url,
    change: impl FnOnce(&mut Vec<Change>) -> Result<(), String>,
) -> Result<Vec<Change>, String> {
    let _guard = LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let mut changes = load(file, server);
    change(&mut changes)?;
    let queue = Queue {
        server: server.to_string(),
        changes,
    };
    let text = serde_json::to_string(&queue).map_err(|e| e.to_string())?;
    crate::update::write_atomic(file, &text).map_err(|e| format!("Changement non enregistré : {e}"))?;
    Ok(queue.changes)
}

fn update(
    app: &AppHandle,
    server: &Url,
    change: impl FnOnce(&mut Vec<Change>) -> Result<(), String>,
) -> Result<Vec<Change>, String> {
    update_file(&queue_file(app)?, server, change)
}

/// Changements en attente pour ce Nova, dans l'ordre où ils ont été faits.
pub fn pending(app: &AppHandle, server: &Url) -> Vec<Change> {
    let _guard = LOCK.lock().unwrap_or_else(|e| e.into_inner());
    queue_file(app).map(|f| load(&f, server)).unwrap_or_default()
}

/// Changements appliqués par la page de ce Nova : retirés de la file.
pub fn acknowledge(app: &AppHandle, server: &Url, ids: &[String]) -> bool {
    update(app, server, |list| {
        remove(list, ids);
        Ok(())
    })
    .is_ok()
}

#[tauri::command]
pub fn queue_list(app: AppHandle) -> Vec<Change> {
    current(&app).map(|server| pending(&app, &server)).unwrap_or_default()
}

#[tauri::command]
pub fn queue_add(app: AppHandle, title: String) -> Result<Vec<Change>, String> {
    update(&app, &current(&app)?, |list| add(list, &title))
}

/// Tâche cochée hors connexion : le widget « Aujourd'hui » (NovaWidget.kt, qui lit aussi cette file) la retire.
#[tauri::command]
pub fn queue_done(app: AppHandle, todo: u64, title: String) -> Result<Vec<Change>, String> {
    let list = update(&app, &current(&app)?, |list| done(list, todo, &title))?;
    crate::push::today_changed(&app);
    Ok(list)
}

/// Tâche décochée, ou tâche ajoutée retirée, avant l'envoi (le widget remontre une tâche décochée).
#[tauri::command]
pub fn queue_remove(app: AppHandle, id: String) -> Result<Vec<Change>, String> {
    let list = update(&app, &current(&app)?, |list| {
        remove(list, &[id]);
        Ok(())
    })?;
    crate::push::today_changed(&app);
    Ok(list)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn changes_are_added_once_and_bounded() {
        let mut list = Vec::new();
        add(&mut list, "  Acheter du pain ").unwrap();
        assert!(add(&mut list, "   ").is_err());
        done(&mut list, 7, "Payer le loyer").unwrap();
        done(&mut list, 7, "Payer le loyer").unwrap();
        assert_eq!(list.len(), 2);
        assert!(matches!(&list[0], Change::Add { title, .. } if title == "Acheter du pain"));
        assert!(matches!(&list[1], Change::Done { todo: 7, .. }));
        assert!(list.iter().all(|c| valid_id(c.id())));
        assert_ne!(list[0].id(), list[1].id());

        let long = "é".repeat(500);
        add(&mut list, &long).unwrap();
        assert!(matches!(&list[2], Change::Add { title, .. } if title.chars().count() == MAX_TITLE));

        while list.len() < MAX_CHANGES {
            add(&mut list, "x").unwrap();
        }
        assert!(add(&mut list, "de trop").is_err());
        assert!(done(&mut list, 8, "de trop").is_err());
        assert_eq!(list.len(), MAX_CHANGES);
    }

    #[test]
    fn acknowledged_changes_leave_the_queue() {
        let mut list = Vec::new();
        add(&mut list, "a").unwrap();
        add(&mut list, "b").unwrap();
        done(&mut list, 3, "c").unwrap();
        let first = list[0].id().to_string();
        let last = list[2].id().to_string();
        remove(&mut list, &[first, last, "inconnu".into()]);
        assert_eq!(list.len(), 1);
        assert!(matches!(&list[0], Change::Add { title, .. } if title == "b"));
    }

    fn nova(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    #[test]
    fn queue_file_round_trip() {
        let dir = std::env::temp_dir().join(format!("nova-offline-{}", std::process::id()));
        let file = dir.join("config").join("offline.json");
        let server = nova("https://nova.example:8430/");
        assert!(load(&file, &server).is_empty());
        let list = update_file(&file, &server, |l| add(l, "Appeler le garage")).unwrap();
        let list2 = update_file(&file, &server, |l| done(l, 12, "Payer")).unwrap();
        assert_eq!(list2.len(), 2);
        assert_eq!(load(&file, &server), list2);
        assert_eq!(list2[0], list[0]);
        // Refusé : rien n'est réécrit.
        assert!(update_file(&file, &server, |l| add(l, "")).is_err());
        assert_eq!(load(&file, &server), list2);
        let text = std::fs::read_to_string(&file).unwrap();
        assert!(
            text.contains(r#""server":"https://nova.example:8430/""#)
                && text.contains(r#""kind":"done""#)
                && text.contains(r#""todo":12"#),
            "{text}"
        );
        assert!(!file.with_extension("json.part").exists());
        // Fichier abîmé : file vide plutôt qu'une erreur.
        std::fs::write(&file, "pas du json").unwrap();
        assert!(load(&file, &server).is_empty());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn queue_belongs_to_the_nova_it_was_made_for() {
        let dir = std::env::temp_dir().join(format!("nova-offline-origin-{}", std::process::id()));
        let file = dir.join("offline.json");
        let first = nova("https://nova.example:8430/");
        let other = nova("https://autre-nova.example:8430/");
        update_file(&file, &first, |l| done(l, 12, "Payer")).unwrap();
        // Une autre adresse ne voit pas la tâche 12 de la première, ni n'en acquitte les changements.
        assert!(load(&file, &other).is_empty());
        assert!(load(&file, &nova("https://nova.example/")).is_empty());
        assert_eq!(load(&file, &first).len(), 1);
        // Le premier changement fait pour l'autre adresse remplace la file.
        let list = update_file(&file, &other, |l| add(l, "Acheter du pain")).unwrap();
        assert_eq!(list.len(), 1);
        assert!(load(&file, &first).is_empty());
        assert_eq!(load(&file, &other), list);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn ids_are_checked() {
        assert!(valid_id(&new_id()));
        assert!(!valid_id(""));
        assert!(!valid_id("0123456789ABCDEF"));
        assert!(!valid_id("0123456789abcde"));
        assert!(!valid_id("0123456789abcdef0"));
        assert!(!valid_id("../../etc/passwd"));
    }
}
