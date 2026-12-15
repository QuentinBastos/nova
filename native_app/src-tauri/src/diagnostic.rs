//! Page « Diagnostic » de l'appli (src/index.html?diagnostic=1) : de quoi aider quelqu'un à distance
//! (« envoie-moi une capture de cette page », ou le rapport copié).
//!
//! Tout est préparé ici, en sections de lignes « libellé : valeur » ; la page les affiche et en fait le rapport
//! texte sans rien savoir de leur contenu. Une ligne de plus s'ajoute donc ici seulement, dans la section voulue.
//!
//! Rien de secret : ni clé de l'appli, ni jeton, ni clé de chiffrement des notifications, ni identifiant
//! d'installation. L'adresse de Nova y est : c'est elle qu'il faut vérifier le plus souvent.

use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::Serialize;
use tauri::{AppHandle, Url};

/// Couleur d'une ligne à l'écran (le rapport texte l'ignore).
#[derive(Serialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Tone {
    Plain,
    Ok,
    Warn,
    Bad,
}

#[derive(Serialize, Debug)]
pub struct Line {
    label: &'static str,
    value: String,
    tone: Tone,
}

fn line(label: &'static str, value: impl Into<String>, tone: Tone) -> Line {
    Line {
        label,
        value: value.into(),
        tone,
    }
}

#[derive(Serialize, Debug)]
pub struct Section {
    title: &'static str,
    lines: Vec<Line>,
}

/// Toutes les sections, dans l'ordre de la page.
pub async fn collect(app: &AppHandle, server: Option<Url>) -> Vec<Section> {
    // Android : appareil, réseau et notifications, lus par PushPlugin.kt (commande « status »).
    let device = crate::push::status(app);
    let mut sections = vec![app_section(device.as_ref())];
    sections.push(nova_section(server.as_ref()).await);
    sections.push(network_section(server.as_ref(), device.as_ref()));
    if let Some(device) = &device {
        sections.push(notifications_section(device, now_ms()));
    }
    #[cfg(windows)]
    {
        let (tray, login) = crate::tray::status(app);
        sections.push(windows_section(tray, login));
    }
    sections
}

/// Windows : icône près de l'horloge (sans elle, plus de notifications fenêtre fermée) et lancement à l'ouverture
/// de session (`None` : réglage illisible).
#[cfg_attr(not(windows), allow(dead_code))]
fn windows_section(tray: bool, login: Option<bool>) -> Section {
    Section {
        title: "Windows",
        lines: vec![
            if tray {
                line(
                    "Icône près de l'horloge",
                    "active (notifications même fenêtre fermée)",
                    Tone::Ok,
                )
            } else {
                line("Icône près de l'horloge", "absente", Tone::Bad)
            },
            match login {
                Some(true) => line("Ouverture de session", "Nova Studio s'ouvre", Tone::Ok),
                Some(false) => line("Ouverture de session", "Nova Studio ne s'ouvre pas", Tone::Plain),
                None => line("Ouverture de session", "inconnu", Tone::Warn),
            },
        ],
    }
}

fn now_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0)
}

fn str_of<'a>(v: &'a serde_json::Value, key: &str) -> &'a str {
    v.get(key).and_then(|s| s.as_str()).unwrap_or_default()
}

fn app_section(device: Option<&serde_json::Value>) -> Section {
    let code = crate::update::VERSION_CODE.parse::<u32>().unwrap_or(0);
    let mut version = env!("CARGO_PKG_VERSION").to_string();
    if code > 0 {
        version.push_str(&format!(", n° {code}"));
    }
    let build = match crate::update::BUILD {
        "dev" => "construite à la main".to_string(),
        b => b.chars().take(12).collect(),
    };
    let system = match device {
        Some(d) => format!("Android {} ({})", str_of(d, "android"), str_of(d, "device")),
        None => system_name(crate::platform(), std::env::consts::ARCH),
    };
    Section {
        title: "Appli",
        lines: vec![
            line("Version", version, Tone::Plain),
            line("Construction", build, Tone::Plain),
            line("Système", system, Tone::Plain),
        ],
    }
}

/// « macOS (Apple Silicon) », « Windows (64 bits) » : lisible sur une capture, pas les identifiants de Rust.
fn system_name(platform: &str, arch: &str) -> String {
    let name = match platform {
        "macos" => "macOS",
        "windows" => "Windows",
        "linux" => "Linux",
        "android" => "Android",
        "ios" => "iOS",
        other => other,
    };
    let arch = match (platform, arch) {
        ("macos", "aarch64") => "Apple Silicon",
        ("macos", "x86_64") => "Intel",
        (_, "x86_64") => "64 bits",
        (_, "aarch64") => "ARM 64 bits",
        (_, "x86") => "32 bits",
        (_, other) => other,
    };
    format!("{name} ({arch})")
}

/// « 85 ms », « 4,0 s ».
fn duration_text(d: Duration) -> String {
    let ms = d.as_millis();
    if ms < 1000 {
        format!("{ms} ms")
    } else {
        format!("{},{} s", ms / 1000, (ms % 1000) / 100)
    }
}

async fn nova_section(server: Option<&Url>) -> Section {
    let Some(server) = server else {
        return Section {
            title: "Nova",
            lines: vec![line("Adresse", "pas encore choisie", Tone::Warn)],
        };
    };
    let mut lines = vec![line("Adresse", server.as_str(), Tone::Plain)];
    let started = Instant::now();
    let probe = crate::probe_url(server).await;
    let took = duration_text(started.elapsed());
    lines.push(match probe {
        "ok" => line("Réponse", format!("répond ({took})"), Tone::Ok),
        "down" => line(
            "Réponse",
            format!("la machine maison répond, l'interface de Nova est arrêtée ({took})"),
            Tone::Bad,
        ),
        _ => line("Réponse", format!("injoignable ({took})"), Tone::Bad),
    });
    if probe == "ok" {
        lines.push(nova_version(server).await);
    }
    Section { title: "Nova", lines }
}

/// Version de Nova, par sa route ouverte /api/health (sans appairage) : {"ok", "version"}.
async fn nova_version(server: &Url) -> Line {
    let Ok(url) = server.join("backend/api/health") else {
        return line("Version de Nova", "inconnue", Tone::Warn);
    };
    let reply = match crate::http().get(url).send().await {
        Ok(r) => r,
        Err(_) => return line("Version de Nova", "pas de réponse du serveur de Nova", Tone::Bad),
    };
    if !reply.status().is_success() {
        let status = reply.status().as_u16();
        return line(
            "Version de Nova",
            format!("le serveur de Nova ne répond pas (erreur {status})"),
            Tone::Bad,
        );
    }
    version_line(&reply.bytes().await.unwrap_or_default())
}

/// Réponse de /api/health -> ligne « Version de Nova ». Sans clé `version` : un Nova d'avant le diagnostic. Clé à
/// null : version introuvable par Nova elle-même (installation sans dépôt git, Docker par exemple), pas un vieux
/// Nova.
fn version_line(body: &[u8]) -> Line {
    let body: serde_json::Value = serde_json::from_slice(body).unwrap_or_default();
    let unknown = |why: &str| line("Version de Nova", format!("inconnue ({why})"), Tone::Plain);
    match body.get("version") {
        Some(serde_json::Value::String(v)) if !v.is_empty() => {
            line("Version de Nova", v.chars().take(40).collect::<String>(), Tone::Ok)
        }
        Some(serde_json::Value::Null) => unknown("installation sans dépôt git, Docker par exemple"),
        None if body.is_object() => unknown("Nova d'avant le diagnostic"),
        _ => line("Version de Nova", "inconnue", Tone::Warn),
    }
}

/// Genre d'adresse : Tailscale (nom en .ts.net, 100.64.0.0/10, fd7a:115c:a1e0::/48), cette machine, réseau local.
fn address_kind(url: &Url) -> (&'static str, Tone) {
    const TAILSCALE: (&str, Tone) = ("Tailscale", Tone::Ok);
    if crate::is_home(url) {
        return ("cette machine", Tone::Ok);
    }
    match url.host() {
        Some(url::Host::Domain(d)) if d.ends_with(".ts.net") => TAILSCALE,
        Some(url::Host::Ipv4(ip)) if ip.octets()[0] == 100 && (ip.octets()[1] & 0xc0) == 64 => TAILSCALE,
        Some(url::Host::Ipv4(ip)) if ip.is_private() => ("réseau local (pas Tailscale)", Tone::Warn),
        Some(url::Host::Ipv6(ip)) if ip.segments()[..3] == [0xfd7a, 0x115c, 0xa1e0] => TAILSCALE,
        _ => ("ni Tailscale ni locale", Tone::Warn),
    }
}

fn network_section(server: Option<&Url>, device: Option<&serde_json::Value>) -> Section {
    let mut lines = Vec::new();
    if let Some(server) = server {
        let (kind, tone) = address_kind(server);
        lines.push(line("Type d'adresse", kind, tone));
    }
    if let Some(d) = device {
        let flag = |key: &str| d.get(key).and_then(|v| v.as_bool()).unwrap_or(false);
        lines.push(
            if flag("vpn") && d.get("vpnTailscale").and_then(|v| v.as_bool()) == Some(false) {
                line(
                    "VPN actif",
                    "oui, mais pas Tailscale (un autre VPN a pris sa place)",
                    Tone::Bad,
                )
            } else if flag("vpn") {
                line("VPN actif", "oui", Tone::Ok)
            } else {
                line("VPN actif", "non (Tailscale coupé ?)", Tone::Warn)
            },
        );
        lines.push(if flag("tailscale") {
            line("Appli Tailscale", "installée", Tone::Ok)
        } else {
            line("Appli Tailscale", "absente", Tone::Warn)
        });
    }
    Section {
        title: "Réseau", lines
    }
}

/// « à l'instant », « il y a 12 min », « il y a 3 h », « il y a 2 jours ».
fn ago(then_ms: i64, now_ms: i64) -> String {
    let min = (now_ms - then_ms).max(0) / 60_000;
    match min {
        0 => "à l'instant".into(),
        1..=59 => format!("il y a {min} min"),
        60..=2879 => format!("il y a {} h", min / 60),
        _ => format!("il y a {} jours", min / 1440),
    }
}

/// Pourquoi l'appli relève ses notifications (mêmes raisons que Réglages > Nova Studio).
fn poll_reason(why: &str) -> &'static str {
    match why {
        "server" => "pas de projet Firebase sur la machine maison",
        "mismatch" => "les deux fichiers Firebase de la machine maison viennent de projets différents",
        "no-firebase" => "appli construite sans Firebase",
        "no-token" => "pas de services Google sur ce téléphone",
        _ => "",
    }
}

fn notifications_section(d: &serde_json::Value, now: i64) -> Section {
    let mode = str_of(d, "mode");
    let mut lines = vec![match mode {
        "fcm" => line("Mode", "Firebase (aussitôt)", Tone::Ok),
        "poll" => {
            let why = poll_reason(str_of(d, "why"));
            let value = if why.is_empty() {
                "relevé toutes les 15 min environ".to_string()
            } else {
                format!("relevé toutes les 15 min environ ({why})")
            };
            line("Mode", value, Tone::Ok)
        }
        _ => line("Mode", "pas encore enregistrées (ouvre Nova une fois)", Tone::Warn),
    }];
    // Android 13 et plus : l'appli pose la question au premier chargement de Nova, qui l'enregistre (mode posé).
    let asks = d.get("asks").and_then(|v| v.as_bool()) == Some(true);
    lines.push(if d.get("permission").and_then(|v| v.as_bool()) == Some(true) {
        line("Autorisation", "accordée", Tone::Ok)
    } else if asks && mode.is_empty() {
        line("Autorisation", "pas encore demandée (ouvre Nova une fois)", Tone::Warn)
    } else {
        line("Autorisation", "non accordée (réglages d'Android)", Tone::Bad)
    });
    lines.push(if d.get("firebase").and_then(|v| v.as_bool()) == Some(true) {
        line("Firebase dans l'appli", "oui", Tone::Plain)
    } else {
        line("Firebase dans l'appli", "non", Tone::Plain)
    });
    if mode == "poll" {
        let at = d.get("polledAt").and_then(|v| v.as_i64()).unwrap_or(0);
        let code = d.get("pollCode").and_then(|v| v.as_i64()).unwrap_or(0);
        lines.push(if at <= 0 {
            line("Dernière relève", "pas encore", Tone::Plain)
        } else {
            let (result, tone) = match code {
                200 => ("réussie".to_string(), Tone::Ok),
                401 => ("refusée : appareil plus appairé".to_string(), Tone::Bad),
                -1 => ("Nova injoignable".to_string(), Tone::Warn),
                c => (format!("erreur {c}"), Tone::Warn),
            };
            line("Dernière relève", format!("{}, {result}", ago(at, now)), tone)
        });
    }
    Section {
        title: "Notifications",
        lines,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn kind(s: &str) -> &'static str {
        address_kind(&Url::parse(s).unwrap()).0
    }

    #[test]
    fn address_kinds() {
        assert_eq!(kind("https://ma-machine.mon-reseau.ts.net:8430/"), "Tailscale");
        assert_eq!(kind("http://100.64.0.1:8430/"), "Tailscale");
        assert_eq!(kind("http://100.127.255.254/"), "Tailscale");
        assert_eq!(kind("http://[fd7a:115c:a1e0::1]:8430/"), "Tailscale");
        assert_eq!(kind("http://127.0.0.1:8430/"), "cette machine");
        assert_eq!(kind("http://localhost:8430/"), "cette machine");
        assert_eq!(kind("http://192.168.0.20:8430/"), "réseau local (pas Tailscale)");
        assert_eq!(kind("http://100.128.0.1/"), "ni Tailscale ni locale");
        assert_eq!(kind("https://nova.example.org/"), "ni Tailscale ni locale");
        assert_eq!(kind("https://faux.ts.net.example.org/"), "ni Tailscale ni locale");
    }

    #[test]
    fn durations_and_ages_read_in_french() {
        assert_eq!(duration_text(Duration::from_millis(85)), "85 ms");
        assert_eq!(duration_text(Duration::from_millis(4012)), "4,0 s");
        assert_eq!(duration_text(Duration::from_millis(1250)), "1,2 s");
        let now = 10_000_000_000;
        assert_eq!(ago(now - 20_000, now), "à l'instant");
        assert_eq!(ago(now - 12 * 60_000, now), "il y a 12 min");
        assert_eq!(ago(now - 3 * 3_600_000, now), "il y a 3 h");
        assert_eq!(ago(now - 3 * 86_400_000, now), "il y a 3 jours");
        assert_eq!(ago(now + 60_000, now), "à l'instant");
    }

    #[test]
    fn android_notifications_lines() {
        let now = 10_000_000_000;
        let d = serde_json::json!({
            "mode": "poll", "why": "no-token", "permission": true, "firebase": false,
            "polledAt": now - 5 * 60_000, "pollCode": 401
        });
        let s = notifications_section(&d, now);
        let values: Vec<_> = s.lines.iter().map(|l| (l.label, l.value.as_str(), l.tone)).collect();
        assert_eq!(
            values,
            vec![
                (
                    "Mode",
                    "relevé toutes les 15 min environ (pas de services Google sur ce téléphone)",
                    Tone::Ok
                ),
                ("Autorisation", "accordée", Tone::Ok),
                ("Firebase dans l'appli", "non", Tone::Plain),
                (
                    "Dernière relève",
                    "il y a 5 min, refusée : appareil plus appairé",
                    Tone::Bad
                ),
            ]
        );
        let mismatch = notifications_section(&serde_json::json!({ "mode": "poll", "why": "mismatch" }), now);
        assert_eq!(
            mismatch.lines[0].value,
            "relevé toutes les 15 min environ (les deux fichiers Firebase de la machine maison viennent de projets \
             différents)"
        );
        let fcm = notifications_section(&serde_json::json!({ "mode": "fcm", "firebase": true }), now);
        assert_eq!(fcm.lines.len(), 3);
        assert_eq!(fcm.lines[1].tone, Tone::Bad);
        // Android 13 et plus, Nova jamais chargé : la question n'a pas encore été posée.
        let fresh = notifications_section(
            &serde_json::json!({ "mode": "", "permission": false, "asks": true }),
            now,
        );
        assert_eq!(
            (fresh.lines[1].value.as_str(), fresh.lines[1].tone),
            ("pas encore demandée (ouvre Nova une fois)", Tone::Warn)
        );
        let refused = notifications_section(
            &serde_json::json!({ "mode": "poll", "permission": false, "asks": true }),
            now,
        );
        assert_eq!(refused.lines[1].tone, Tone::Bad);
    }

    #[test]
    fn nova_version_tells_old_nova_from_install_without_git() {
        let value = |body: &[u8]| {
            let l = version_line(body);
            (l.value, l.tone)
        };
        assert_eq!(
            value(br#"{"ok": true, "version": "a1b2c3d"}"#),
            ("a1b2c3d".into(), Tone::Ok)
        );
        assert_eq!(
            value(br#"{"ok": true, "version": null}"#),
            (
                "inconnue (installation sans dépôt git, Docker par exemple)".into(),
                Tone::Plain
            )
        );
        assert_eq!(
            value(br#"{"ok": true, "clients": 1}"#),
            ("inconnue (Nova d'avant le diagnostic)".into(), Tone::Plain)
        );
        assert_eq!(value(b"<html></html>"), ("inconnue".into(), Tone::Warn));
    }

    #[test]
    fn system_reads_like_a_product_name() {
        assert_eq!(system_name("macos", "aarch64"), "macOS (Apple Silicon)");
        assert_eq!(system_name("macos", "x86_64"), "macOS (Intel)");
        assert_eq!(system_name("windows", "x86_64"), "Windows (64 bits)");
        assert_eq!(system_name("windows", "aarch64"), "Windows (ARM 64 bits)");
        assert_eq!(system_name("linux", "riscv64"), "Linux (riscv64)");
    }

    #[test]
    fn windows_lines() {
        let values = |s: Section| -> Vec<(String, Tone)> { s.lines.into_iter().map(|l| (l.value, l.tone)).collect() };
        assert_eq!(
            values(windows_section(true, Some(false))),
            vec![
                ("active (notifications même fenêtre fermée)".to_string(), Tone::Ok),
                ("Nova Studio ne s'ouvre pas".to_string(), Tone::Plain),
            ]
        );
        let off = values(windows_section(false, None));
        assert_eq!((off[0].1, off[1].1), (Tone::Bad, Tone::Warn));
        assert_eq!(values(windows_section(true, Some(true)))[1].0, "Nova Studio s'ouvre");
    }

    #[test]
    fn nothing_secret_in_the_lines() {
        // Même si Android en donnait, ni clé, ni jeton, ni identifiant d'installation ne sont repris.
        let d = serde_json::json!({
            "mode": "fcm", "permission": true, "firebase": true, "key": "SECRET", "token": "SECRET",
            "install": "SECRET", "vpn": true, "tailscale": true, "android": "14", "device": "Téléphone"
        });
        let server = Url::parse("https://ma-machine.mon-reseau.ts.net:8430/").unwrap();
        let all = [
            app_section(Some(&d)),
            network_section(Some(&server), Some(&d)),
            notifications_section(&d, 0),
        ];
        let text = serde_json::to_string(&all).unwrap();
        assert!(!text.contains("SECRET"), "{text}");
        assert!(text.contains("Android 14 (Téléphone)"));
    }

    #[test]
    fn another_vpn_in_place_of_tailscale() {
        let values = |s: Section| -> Vec<(String, Tone)> { s.lines.into_iter().map(|l| (l.value, l.tone)).collect() };
        let server = Url::parse("https://ma-machine.mon-reseau.ts.net:8430/").unwrap();
        let other = serde_json::json!({"vpn": true, "vpnTailscale": false, "tailscale": true});
        let lines = values(network_section(Some(&server), Some(&other)));
        assert_eq!(lines[1].1, Tone::Bad);
        assert!(lines[1].0.contains("pas Tailscale"), "{lines:?}");
        let ok = serde_json::json!({"vpn": true, "vpnTailscale": true, "tailscale": true});
        assert_eq!(
            values(network_section(Some(&server), Some(&ok)))[1],
            ("oui".to_string(), Tone::Ok)
        );
    }
}
