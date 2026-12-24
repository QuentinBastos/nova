//! Mac : texte écrit pendant qu'on dicte, par la reconnaissance vocale de macOS (src/listen.swift, macOS 26 et plus).
//!
//! La page garde son micro et son enregistrement, que la machine maison relit une fois à la fin, plus juste ; l'appli
//! écoute en même temps et lui donne ce qui s'affiche entre-temps, au lieu de le demander sans cesse à la machine
//! maison. Rien ne sort du Mac. Sans modèle français prêt, l'appli refuse et la page fait comme avant.

#![cfg_attr(not(all(target_os = "macos", nova_listen)), allow(dead_code))]

use std::sync::Mutex;

use tauri::{AppHandle, Manager, Url};

/// Texte entendu jusqu'ici. macOS donne d'abord une phrase provisoire, qu'il réécrit au fur et à mesure, puis sa
/// version définitive ; la suivante repart de rien. (Même règle que DictateText, sur Android.)
#[derive(Default, Debug)]
struct Heard {
    kept: String,
    draft: String,
}

impl Heard {
    /// Vrai si le texte montré a changé.
    fn partial(&mut self, phrase: &str) -> bool {
        // Sa ponctuation finale est devinée à chaque mot : elle clignoterait. Un blanc n'efface rien.
        let words = phrase
            .trim()
            .trim_end_matches(|c: char| c.is_whitespace() || matches!(c, '.' | '?' | '!' | '…'));
        if words.is_empty() || words == self.draft {
            return false;
        }
        self.draft = words.to_string();
        true
    }

    fn last(&mut self, phrase: &str) -> bool {
        let before = self.text();
        let phrase = phrase.trim();
        let phrase = if phrase.is_empty() { self.draft.as_str() } else { phrase };
        self.kept = joined(&self.kept, phrase);
        self.draft.clear();
        self.text() != before
    }

    fn text(&self) -> String {
        joined(&self.kept, &self.draft)
    }
}

fn joined(a: &str, b: &str) -> String {
    match (a.is_empty(), b.is_empty()) {
        (true, _) => b.to_string(),
        (_, true) => a.to_string(),
        _ => format!("{a} {b}"),
    }
}

/// Ce que dit src/listen.swift (mêmes numéros).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Event {
    Ready,
    Refused,
    Partial,
    Final,
    Ended,
    Failed,
}

impl Event {
    fn from(n: i32) -> Option<Self> {
        use Event::*;
        [Ready, Refused, Partial, Final, Ended, Failed]
            .get(usize::try_from(n).ok()?)
            .copied()
    }
}

struct Listening {
    app: AppHandle,
    server: Url,
    id: String,
    heard: Heard,
}

static CURRENT: Mutex<Option<Listening>> = Mutex::new(None);

/// Évènement pour la page : action, réussite, texte.
type Said = (&'static str, bool, String);

/// Suite à donner à un évènement : ce qui part à la page, et si l'écoute est finie.
fn next(heard: &mut Heard, event: Event, text: &str) -> (Option<Said>, bool) {
    match event {
        Event::Ready => (Some(("listen", true, String::new())), false),
        Event::Refused => (Some(("listen", false, String::new())), true),
        Event::Partial => (heard.partial(text).then(|| ("listen-text", true, heard.text())), false),
        Event::Final => (heard.last(text).then(|| ("listen-text", true, heard.text())), false),
        Event::Ended => (Some(("listen-end", true, heard.text())), true),
        Event::Failed => (Some(("listen-end", false, heard.text())), true),
    }
}

fn on_event(event: i32, id: &str, text: &str) {
    let Some(event) = Event::from(event) else { return };
    // Verrou rendu avant de parler à la page : elle peut répondre aussitôt.
    let (app, server, said) = {
        let mut current = CURRENT.lock().unwrap_or_else(|e| e.into_inner());
        let Some(listening) = current.as_mut().filter(|l| l.id == id) else {
            return;
        };
        let (said, over) = next(&mut listening.heard, event, text);
        let (app, server) = (listening.app.clone(), listening.server.clone());
        if over {
            *current = None;
        }
        (app, server, said)
    };
    let Some((action, ok, text)) = said else { return };
    // Jamais le texte dicté à une autre page que Nova.
    let nova = app
        .get_webview_window("main")
        .and_then(|w| w.url().ok())
        .is_some_and(|url| url.origin() == server.origin());
    if nova {
        crate::update::reply_with(
            &app,
            action,
            ok,
            "",
            Some(serde_json::json!({ "id": id, "text": text })),
        );
    }
}

/// `op` : start, stop (les derniers mots arrivent encore, puis « listen-end ») ou cancel.
pub fn run(app: &AppHandle, server: &Url, op: &str, id: &str) {
    match op {
        "start" => {
            *CURRENT.lock().unwrap_or_else(|e| e.into_inner()) = Some(Listening {
                app: app.clone(),
                server: server.clone(),
                id: id.to_string(),
                heard: Heard::default(),
            });
            native::start(id);
        }
        "stop" => native::stop(id, true),
        _ => forget(Some(id)),
    }
}

/// Page rechargée ou quittée : son écoute s'arrête, elle ne le demanderait plus.
pub fn page_left() {
    forget(None);
}

fn forget(id: Option<&str>) {
    let mut current = CURRENT.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(gone) = current.take_if(|l| id.is_none_or(|id| l.id == id)) {
        native::stop(&gone.id, false);
    }
}

pub use native::available;

#[cfg(all(target_os = "macos", nova_listen))]
mod native {
    use std::ffi::{c_char, CStr, CString};

    extern "C" {
        fn nova_listen_available() -> bool;
        fn nova_listen_start(id: *const c_char, callback: extern "C" fn(i32, *const c_char, *const c_char));
        fn nova_listen_stop(id: *const c_char, keep: bool);
    }

    extern "C" fn heard(event: i32, id: *const c_char, text: *const c_char) {
        // SAFETY: src/listen.swift donne deux chaînes C valables le temps de l'appel.
        let (id, text) = unsafe { (CStr::from_ptr(id), CStr::from_ptr(text)) };
        super::on_event(event, &id.to_string_lossy(), &text.to_string_lossy());
    }

    pub fn available() -> bool {
        // SAFETY: sans argument, ne lit que la version de macOS.
        unsafe { nova_listen_available() }
    }

    pub fn start(id: &str) {
        let Ok(id) = CString::new(id) else { return };
        // SAFETY: la chaîne est copiée avant le retour ; `heard` est une fonction, valable toujours.
        unsafe { nova_listen_start(id.as_ptr(), heard) }
    }

    pub fn stop(id: &str, keep: bool) {
        let Ok(id) = CString::new(id) else { return };
        // SAFETY: la chaîne est copiée avant le retour.
        unsafe { nova_listen_stop(id.as_ptr(), keep) }
    }
}

#[cfg(not(all(target_os = "macos", nova_listen)))]
mod native {
    pub fn available() -> bool {
        false
    }

    /// Jamais demandé (window.__novaShell.listen est faux) ; refusé quand même.
    pub fn start(id: &str) {
        super::on_event(1, id, "");
    }

    pub fn stop(_id: &str, _keep: bool) {}
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn provisional_words_are_rewritten_then_kept() {
        let mut h = Heard::default();
        assert!(h.partial("Tu peux ?"));
        assert_eq!(h.text(), "Tu peux");
        // Seule la ponctuation devinée change : rien à montrer. Un blanc n'efface rien.
        assert!(!h.partial("Tu peux."));
        assert!(!h.partial("  "));
        assert!(h.partial("Tu peux me rappeler"));
        assert!(h.last("Tu peux me rappeler demain ? "));
        assert_eq!(h.text(), "Tu peux me rappeler demain ?");
        assert!(h.partial("Merci"));
        assert_eq!(h.text(), "Tu peux me rappeler demain ? Merci");
        // Phrase finie sans version définitive : gardée telle quelle.
        assert!(!h.last(""));
        assert_eq!(h.text(), "Tu peux me rappeler demain ? Merci");
    }

    #[test]
    fn events_reach_the_page_in_order() {
        let mut h = Heard::default();
        let said = |h: &mut Heard, n: i32, text: &str| next(h, Event::from(n).unwrap(), text);
        assert_eq!(said(&mut h, 0, ""), (Some(("listen", true, "".into())), false));
        assert_eq!(
            said(&mut h, 2, "Bonjour"),
            (Some(("listen-text", true, "Bonjour".into())), false)
        );
        assert_eq!(said(&mut h, 2, "Bonjour"), (None, false));
        assert_eq!(
            said(&mut h, 3, "Bonjour Nova."),
            (Some(("listen-text", true, "Bonjour Nova.".into())), false)
        );
        assert_eq!(
            said(&mut h, 4, ""),
            (Some(("listen-end", true, "Bonjour Nova.".into())), true)
        );
        // Reconnaissance interrompue : ce qui est écrit est rendu, la page reprend la main.
        assert_eq!(
            said(&mut h, 5, ""),
            (Some(("listen-end", false, "Bonjour Nova.".into())), true)
        );
        assert!(said(&mut h, 1, "").1);
        assert_eq!(Event::from(6), None);
        assert_eq!(Event::from(-1), None);
    }
}
