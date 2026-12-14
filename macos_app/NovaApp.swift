// Nova : application de la barre des menus macOS (barre de menus, démarrage automatique léger).
// Aucun serveur IA ou vocal ne démarre au boot : tout se pilote par des interrupteurs dédiés
// (Studio léger, IA locale du Mac, Voix LiveKit, PC Fixe WoL/Veille). ⌥Espace ouvre Nova Studio.
// Compilation : swiftc -parse-as-library -O NovaApp.swift -framework Cocoa -framework Carbon -framework UserNotifications

import Carbon.HIToolbox
import Cocoa
import UserNotifications

private let studioURL = "http://127.0.0.1:8430/"
private let backendBase = "http://127.0.0.1:8420"
/// Nova Studio, l'appli native (native_app/) : quand elle est installée, ⌥Espace et l'icône l'ouvrent à la place de Chrome.
private let nativeStudioId = "com.nova.studio"
private let studioLabels = ["com.nova.agent", "com.nova.ui"]
private let ollamaLabels = ["com.nova.ollama"]
private let voiceLabels = ["com.nova.livekit", "com.nova.voice"]
private let allServiceLabels = studioLabels + ollamaLabels + voiceLabels
private let chromeBinary = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

/// Journal de Nova.app (~/Library/Logs/Nova/app.log), à côté de ceux des services.
func appLog(_ message: String) {
    NSLog("Nova : \(message)")
    let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Nova")
    let file = dir.appendingPathComponent("app.log")
    let stamp = ISO8601DateFormatter().string(from: Date())
    guard let data = "\(stamp) \(message)\n".data(using: .utf8) else { return }
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    if let handle = try? FileHandle(forWritingTo: file) {
        handle.seekToEndOfFile()
        handle.write(data)
        try? handle.close()
    } else {
        try? data.write(to: file)
    }
}

/// Requête vers le backend avec le jeton des outils locaux (~/.nova/app_token, écrit par le backend).
private func backendRequest(_ path: String) -> URLRequest? {
    guard let url = URL(string: backendBase + path) else { return nil }
    var req = URLRequest(url: url)
    let tokenURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".nova/app_token")
    if let token = try? String(contentsOf: tokenURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
       !token.isEmpty {
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    }
    return req
}

@main
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private var hotKeyRef: EventHotKeyRef?
    private var studioProcess: Process?
    private var adoptedStudioPid: pid_t?   // Chrome du Studio resté ouvert après une recompilation de Nova.app
    private var desktopOnline = false
    var notifyTask: URLSessionDataTask?   // flux des notifications du backend
    var notifyBuffer = Data()
    var lastNotifyStatus = -1
    private var desktopLabel = "PC à GPU"   // nom du PC, lu dans /api/status (config de la machine)
    private var desktopConfigured = false   // PC à GPU déclaré dans la config (/api/status) : sinon pas de ligne PC
    /// État des services launchd, relevé en arrière-plan (launchctl print) et lu sur le fil principal.
    private var serviceStates: [String: ServiceState] = [:]
    private let launchdQueue = DispatchQueue(label: "com.nova.app.launchd", qos: .utility)

    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.run()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildStatusItem()
        registerHotKey()
        setupNotifications()
        watchTailscale()
        // Fenêtres du Studio restées d'une session précédente : fermées au démarrage de session. Pas après une
        // recompilation (install_mac.sh pose ~/.nova/app-relaunch) : la fenêtre qui suit la mise à jour reste ouverte.
        if !relaunchedAfterRebuild() {
            let pkill = Process()
            pkill.executableURL = URL(fileURLWithPath: "/usr/bin/pkill")
            pkill.arguments = ["-f", "user-data-dir=\(studioProfile)"]
            try? pkill.run()
            pkill.waitUntilExit()
            Thread.sleep(forTimeInterval: 0.3)
        } else {
            // La fenêtre gardée est reprise : ⌥Espace la masque ou la montre (au lieu d'en ouvrir une autre) et
            // l'interrupteur du Studio la ferme.
            adoptedStudioPid = profileChromePID()
        }
        refreshServiceStates()
        Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            self?.refreshServiceStates()
            self?.pollDesktopStatus()
            self?.recheckNotifyAuthorization()
        }
    }

    private let studioProfile = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".nova/chrome-profile").path

    /// Vrai si install_mac.sh vient de recompiler l'app (marqueur de moins de 10 min) ; le marqueur est retiré.
    private func relaunchedAfterRebuild() -> Bool {
        let marker = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".nova/app-relaunch")
        let date = (try? FileManager.default.attributesOfItem(atPath: marker.path))?[.modificationDate] as? Date
        try? FileManager.default.removeItem(at: marker)
        guard let date else { return false }
        return Date().timeIntervalSince(date) < 600
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if let app = studioApp {
            app.unhide()
            app.activate()
        } else {
            toggleStudioWindow()
        }
        return false
    }

    func applicationWillTerminate(_ notification: Notification) {
        studioProcess?.terminate()
        closeAdoptedStudio()
    }

    // MARK: Fenêtre Nova Studio (Chrome mode application, profil dédié pour WebRTC/micro)

    private var studioApp: NSRunningApplication? {
        // Nova Studio (appli native, native_app/) : prioritaire sur Chrome quand elle est installée.
        if let running = NSRunningApplication.runningApplications(withBundleIdentifier: nativeStudioId).first {
            return running
        }
        // Installée mais fermée : on l'ouvre, même si une ancienne fenêtre Chrome du Studio tourne encore.
        if installedNativeStudio() != nil { return nil }
        // Appli installée (logo Nova dans le Dock) : on la retrouve par son identifiant.
        if let shim = installedStudioApp(),
           let bundleId = Bundle(url: shim)?.bundleIdentifier,
           let running = NSRunningApplication.runningApplications(withBundleIdentifier: bundleId).first {
            return running
        }
        if let pid = studioProcess?.processIdentifier, studioProcess?.isRunning == true {
            return NSRunningApplication(processIdentifier: pid)
        }
        return adoptedStudio
    }

    /// Processus principal de Chrome pour le profil de Nova (le plus ancien : pas un processus Helper), s'il tourne.
    private func profileChromePID() -> pid_t? {
        let pgrep = Process()
        pgrep.executableURL = URL(fileURLWithPath: "/usr/bin/pgrep")
        pgrep.arguments = ["-o", "-f", "user-data-dir=\(studioProfile)"]
        let pipe = Pipe()
        pgrep.standardOutput = pipe
        guard (try? pgrep.run()) != nil else { return nil }
        let out = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        pgrep.waitUntilExit()
        return pid_t(out.trimmingCharacters(in: .whitespacesAndNewlines))
    }

    /// Chrome repris après une recompilation, tant qu'il tourne (le PID est oublié dès qu'il s'est arrêté).
    private var adoptedStudio: NSRunningApplication? {
        guard let pid = adoptedStudioPid else { return nil }
        guard let app = NSRunningApplication(processIdentifier: pid), !app.isTerminated,
              app.bundleIdentifier == "com.google.Chrome" else {
            adoptedStudioPid = nil
            return nil
        }
        return app
    }

    private func closeAdoptedStudio() {
        if let app = adoptedStudio { kill(app.processIdentifier, SIGTERM) }
        adoptedStudioPid = nil
    }

    /// Nova Studio installée dans Applications (celle de /Applications ou de ~/Applications). Une copie restée
    /// dans le dossier de compilation (native_app/src-tauri/target) ne compte pas : seule une appli installée
    /// remplace Chrome.
    private func installedNativeStudio() -> URL? {
        let folders = ["/Applications/", FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications").path + "/"]
        return NSWorkspace.shared.urlsForApplications(withBundleIdentifier: nativeStudioId)
            .first { url in folders.contains { url.path.hasPrefix($0) } }
    }

    // Le Studio installé comme appli par Chrome, depuis le profil de Nova : il a son propre logo dans le
    // Dock, Spotlight et ⌘Tab. Sans lui, repli sur une fenêtre Chrome (--app), rangée sous l'icône de Chrome.
    private func installedStudioApp() -> URL? {
        let dir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Applications/Chrome Apps.localized")
        guard let items = try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil) else {
            return nil
        }
        for app in items where app.pathExtension == "app" {
            guard let info = NSDictionary(contentsOf: app.appendingPathComponent("Contents/Info.plist")) else { continue }
            let dataDir = info["CrAppModeUserDataDir"] as? String ?? ""
            let name = info["CrAppModeShortcutName"] as? String ?? app.deletingPathExtension().lastPathComponent
            let url = info["CrAppModeShortcutURL"] as? String ?? ""
            // Installée depuis le profil de Nova ou depuis le Chrome principal : même appli.
            if name == "Nova" && (dataDir.contains(".nova/chrome-profile") || url.hasPrefix(studioURL)) { return app }
        }
        return nil
    }

    func toggleStudioWindow() {
        // Si le Studio léger (agent + ui) est coupé, ⌥Espace le démarre SANS allumer Ollama ni la Voix.
        if !groupOn(studioLabels) {
            setGroup(studioLabels, on: true) { [weak self] in
                self?.whenStudioReady { self?.openOrToggleChrome() }
            }
            return
        }
        openOrToggleChrome()
    }

    private func openOrToggleChrome() {
        if let app = studioApp {
            if app.isActive && !app.isHidden {
                app.hide()
            } else {
                app.unhide()
                app.activate()
            }
            return
        }
        if let native = installedNativeStudio() {
            let config = NSWorkspace.OpenConfiguration()
            config.activates = true
            NSWorkspace.shared.openApplication(at: native, configuration: config) { _, error in
                if let error { NSLog("Nova : ouverture de Nova Studio impossible (\(error))") }
            }
            return
        }
        if let shim = installedStudioApp() {
            let config = NSWorkspace.OpenConfiguration()
            config.activates = true
            NSWorkspace.shared.openApplication(at: shim, configuration: config) { _, error in
                if let error { NSLog("Nova : ouverture de l'appli Studio impossible (\(error))") }
            }
            return
        }
        guard FileManager.default.isExecutableFile(atPath: chromeBinary) else {
            NSWorkspace.shared.open(URL(string: studioURL)!)
            return
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: chromeBinary)
        process.arguments = [
            "--app=\(studioURL)", "--user-data-dir=\(studioProfile)", "--window-size=1360,860",
            "--autoplay-policy=no-user-gesture-required", "--no-first-run", "--no-default-browser-check",
            "--disable-features=Translate,TranslateUI",
        ]
        process.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.studioProcess = nil } }
        do {
            try process.run()
            studioProcess = process
        } catch {
            NSLog("Nova : lancement de Chrome impossible (\(error))")
            NSWorkspace.shared.open(URL(string: studioURL)!)
        }
    }

    /// Ouvre une page précise du Studio : dans Nova Studio (appli native) quand elle est installée, sinon dans
    /// sa fenêtre d'appli Chrome (profil de Nova), sinon le navigateur.
    func openStudioPage(_ url: URL) {
        // L'appli installée elle-même (pas une autre copie), si elle connaît ces liens (versions récentes) ; en cas
        // d'échec, repli sur la fenêtre Chrome.
        if let native = installedNativeStudio(), acceptsStudioLinks(native), let link = nativeStudioLink(url) {
            NSWorkspace.shared.open([link], withApplicationAt: native,
                                    configuration: NSWorkspace.OpenConfiguration()) { [weak self] _, error in
                guard error != nil else { return }
                DispatchQueue.main.async { self?.openInChrome(url) }
            }
            return
        }
        openInChrome(url)
    }

    /// Nova Studio déclare-t-elle les liens nova-studio:// (CFBundleURLTypes de son Info.plist) ?
    private func acceptsStudioLinks(_ app: URL) -> Bool {
        // Relu sur le disque à chaque fois (Bundle garde en cache l'Info.plist d'une appli remplacée depuis).
        let info = NSDictionary(contentsOf: app.appendingPathComponent("Contents/Info.plist"))
        let types = info?["CFBundleURLTypes"] as? [[String: Any]] ?? []
        return types.contains { ($0["CFBundleURLSchemes"] as? [String] ?? []).contains("nova-studio") }
    }

    private func openInChrome(_ url: URL) {
        guard FileManager.default.isExecutableFile(atPath: chromeBinary) else {
            NSWorkspace.shared.open(url)
            return
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: chromeBinary)
        process.arguments = ["--app=\(url.absoluteString)", "--user-data-dir=\(studioProfile)", "--no-first-run",
                             "--no-default-browser-check"]
        do { try process.run() } catch { NSWorkspace.shared.open(url) }
    }

    /// http://127.0.0.1:8430/?view=todo -> nova-studio://open?path=/?view=todo (géré par native_app/src-tauri/src/push.rs).
    private func nativeStudioLink(_ url: URL) -> URL? {
        guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
        var path = parts.percentEncodedPath.isEmpty ? "/" : parts.percentEncodedPath
        if let query = parts.percentEncodedQuery { path += "?" + query }
        var link = URLComponents()
        link.scheme = "nova-studio"
        link.host = "open"
        link.queryItems = [URLQueryItem(name: "path", value: path.removingPercentEncoding ?? path)]
        return link.url
    }

    // MARK: Barre de menus : clic = Studio, clic droit = switches & contrôle

    private func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = statusItem.button {
            button.image = menubarImage(ai: true, studio: true)
            button.target = self
            button.action = #selector(statusItemClicked(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
    }

    @objc private func statusItemClicked(_ sender: NSStatusBarButton) {
        guard let event = NSApp.currentEvent else { return }
        refreshIcon()
        if event.type == .rightMouseUp || event.modifierFlags.contains(.control) {
            let menu = NSMenu()
            // Sans cela, AppKit réactive toute entrée qui a une action : isEnabled serait sans effet.
            menu.autoenablesItems = false

            let openItem = NSMenuItem(title: "Ouvrir Nova (⌥Espace)", action: #selector(menuOpenStudio), keyEquivalent: "")
            openItem.target = self
            menu.addItem(openItem)
            menu.addItem(.separator())

            let studioItem = NSMenuItem(title: "Studio (Backend + WebApp)", action: #selector(menuToggleStudio), keyEquivalent: "")
            studioItem.target = self
            studioItem.state = menuState(studioLabels)
            menu.addItem(studioItem)

            // Service com.nova.ollama (Ollama de Homebrew) : interrupteur. Ollama.app (l'app officielle) se lance
            // et s'arrête seule, hors de launchd : Nova ne la pilote pas et le dit.
            let ollamaManaged = ollamaServiceInstalled
            if ollamaManaged {
                let ollamaItem = NSMenuItem(title: "IA locale du Mac", action: #selector(menuToggleOllama), keyEquivalent: "")
                ollamaItem.target = self
                ollamaItem.state = menuState(ollamaLabels)
                menu.addItem(ollamaItem)
            } else if ollamaAppInstalled {
                let ollamaItem = NSMenuItem(title: "IA locale : Ollama.app (gérée hors de Nova)", action: nil, keyEquivalent: "")
                ollamaItem.isEnabled = false
                menu.addItem(ollamaItem)
            }

            let voiceItem = NSMenuItem(title: "Voix LiveKit (client externe)", action: #selector(menuToggleVoice), keyEquivalent: "")
            voiceItem.target = self
            voiceItem.state = menuState(voiceLabels)
            menu.addItem(voiceItem)

            if desktopConfigured {
                let pcTitle = desktopOnline ? "\(desktopLabel) (En ligne · Mettre en veille)" : "\(desktopLabel) (Réveiller WoL)"
                let pcItem = NSMenuItem(title: pcTitle, action: #selector(menuToggleDesktop), keyEquivalent: "")
                pcItem.target = self
                pcItem.state = desktopOnline ? .on : .off
                pcItem.isEnabled = groupRunning(["com.nova.agent"])
                menu.addItem(pcItem)
            }

            menu.addItem(.separator())
            let allOnTitle = ollamaManaged ? "Tout activer (Studio + IA locale + Voix)" : "Tout activer (Studio + Voix)"
            let allOn = NSMenuItem(title: allOnTitle, action: #selector(menuAllOn), keyEquivalent: "")
            allOn.target = self
            menu.addItem(allOn)

            let allOffTitle = !ollamaManaged && ollamaAppInstalled
                ? "Tout couper (sauf Ollama.app)" : "Tout couper (libérer la RAM)"
            let allOff = NSMenuItem(title: allOffTitle, action: #selector(menuAllOff), keyEquivalent: "")
            allOff.target = self
            menu.addItem(allOff)

            menu.addItem(.separator())
            let memItem = NSMenuItem(title: "Ouvrir la mémoire de Nova", action: #selector(menuOpenMemory), keyEquivalent: "")
            memItem.target = self
            menu.addItem(memItem)

            let restartItem = NSMenuItem(title: "Redémarrer les services actifs", action: #selector(menuRestartActive), keyEquivalent: "")
            restartItem.target = self
            menu.addItem(restartItem)

            let quitItem = NSMenuItem(title: "Quitter Nova", action: #selector(menuQuit), keyEquivalent: "q")
            quitItem.target = self
            menu.addItem(quitItem)

            statusItem.menu = menu
            statusItem.button?.performClick(nil)
            statusItem.menu = nil
        } else {
            toggleStudioWindow()
        }
    }

    @objc private func menuOpenStudio() { toggleStudioWindow() }
    @objc private func menuToggleStudio() {
        let next = !groupOn(studioLabels)
        if !next {
            studioProcess?.terminate()
            studioProcess = nil
            closeAdoptedStudio()
        }
        setGroup(studioLabels, on: next)
    }

    @objc private func menuToggleOllama() {
        let on = !groupOn(ollamaLabels)
        guard !on || confirmDespiteDocker() else { return }
        setGroup(ollamaLabels, on: on)
    }

    // Docker Desktop réserve sa RAM entière (8 Go par défaut) : avec le modèle local (~8 Go), 16 Go
    // ne suffisent pas. On prévient avant d'allumer l'IA locale du Mac ; Nova passe par Claude si elle reste coupée.
    private func dockerReservedGB() -> Double? {
        let ps = Process()
        ps.executableURL = URL(fileURLWithPath: "/bin/ps")
        ps.arguments = ["-axo", "args="]
        let pipe = Pipe()
        ps.standardOutput = pipe
        guard (try? ps.run()) != nil else { return nil }
        let out = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        ps.waitUntilExit()
        guard let line = out.split(separator: "\n").first(where: { $0.contains("com.docker.virtualization") }) else {
            return nil
        }
        if let r = line.range(of: #"--memoryMiB\s+(\d+)"#, options: .regularExpression),
           let mib = Double(line[r].split(separator: " ").last ?? "") {
            return mib / 1024
        }
        return 0
    }

    private func confirmDespiteDocker() -> Bool {
        guard let gb = dockerReservedGB() else { return true }
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "Docker tourne déjà"
        let reserved = gb > 0 ? String(format: "%.0f Go", gb) : "une grosse part"
        alert.informativeText = "Il réserve \(reserved) de RAM. Avec l'IA locale du Mac (~8 Go), le Mac va saturer et ralentir. "
            + "Coupe Docker d'abord, ou laisse Nova passer par Claude."
        alert.addButton(withTitle: "Laisser coupée")
        alert.addButton(withTitle: "Allumer quand même")
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal() == .alertSecondButtonReturn
    }
    @objc private func menuToggleVoice() { setGroup(voiceLabels, on: !groupOn(voiceLabels)) }

    @objc private func menuToggleDesktop() {
        // Le PC sert aussi à jouer, souvent sans le modèle : la veille se confirme, comme dans le Studio.
        if desktopOnline {
            let alert = NSAlert()
            alert.messageText = "Mettre le PC en veille ?"
            alert.informativeText = "Quelqu'un l'utilise peut-être."
            alert.addButton(withTitle: "Annuler")
            alert.addButton(withTitle: "Mettre en veille")
            NSApp.activate(ignoringOtherApps: true)
            guard alert.runModal() == .alertSecondButtonReturn else { return }
        }
        let path = desktopOnline ? "/api/desktop/sleep" : "/api/desktop/wake"
        guard var req = backendRequest(path) else { return }
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if desktopOnline { req.httpBody = Data("{\"force\":false}".utf8) }
        URLSession.shared.dataTask(with: req) { [weak self] _, _, _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) { self?.pollDesktopStatus() }
        }.resume()
    }

    @objc private func menuAllOn() {
        // Ollama.app n'a pas de service com.nova.ollama : rien à allumer pour elle, pas d'avertissement Docker.
        let withOllama = ollamaServiceInstalled && confirmDespiteDocker()
        let labels = withOllama ? allServiceLabels : allServiceLabels.filter { !ollamaLabels.contains($0) }
        setGroup(labels, on: true)
    }
    @objc private func menuAllOff() {
        studioProcess?.terminate()
        studioProcess = nil
        closeAdoptedStudio()
        setGroup(allServiceLabels, on: false)
    }

    @objc private func menuQuit() { NSApp.terminate(nil) }

    @objc private func menuOpenMemory() {
        // Le dossier vient de la config (memory_dir) : le backend le donne ; à défaut, ~/NovaMemory.
        let fallback = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("NovaMemory")
        guard let req = backendRequest("/api/memory/stats") else { NSWorkspace.shared.open(fallback); return }
        URLSession.shared.dataTask(with: req) { data, _, _ in
            let dir = (data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any])?["dir"] as? String
            DispatchQueue.main.async {
                NSWorkspace.shared.open(dir.map { URL(fileURLWithPath: $0) } ?? fallback)
            }
        }.resume()
    }

    @objc private func menuRestartActive() {
        for label in allServiceLabels where serviceStates[label]?.loaded == true {
            let task = Process()
            task.executableURL = URL(fileURLWithPath: "/bin/launchctl")
            task.arguments = ["kickstart", "-k", "\(launchDomain)/\(label)"]
            try? task.run()
        }
    }

    // MARK: Gestion launchd granulaire

    private let launchDomain = "gui/\(getuid())"
    private let agentsDir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/LaunchAgents")

    @discardableResult
    private func launchctl(_ args: [String]) -> Int32 {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        task.arguments = args
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        guard (try? task.run()) != nil else { return -1 }
        task.waitUntilExit()
        return task.terminationStatus
    }

    private var ollamaServiceInstalled: Bool {
        FileManager.default.fileExists(atPath: agentsDir.appendingPathComponent("com.nova.ollama.plist").path)
    }

    private var ollamaAppInstalled: Bool {
        FileManager.default.fileExists(atPath: "/Applications/Ollama.app")
    }

    /// Chargé dans launchd (l'interrupteur est allumé) ; tourne seulement si launchctl print donne un « pid = » :
    /// un service chargé qui plante en boucle n'a pas de processus.
    struct ServiceState {
        var loaded = false
        var running = false
    }

    /// launchctl print, hors du fil principal (il peut prendre plusieurs dixièmes de seconde par service).
    private func readServiceState(_ label: String) -> ServiceState {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        task.arguments = ["print", "\(launchDomain)/\(label)"]
        let pipe = Pipe()
        task.standardOutput = pipe
        task.standardError = FileHandle.nullDevice
        guard (try? task.run()) != nil else { return ServiceState() }
        let out = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        task.waitUntilExit()
        guard task.terminationStatus == 0 else { return ServiceState() }
        let running = out.split(separator: "\n").contains {
            $0.trimmingCharacters(in: .whitespaces).hasPrefix("pid = ")
        }
        return ServiceState(loaded: true, running: running)
    }

    private func readAllServiceStates() -> [String: ServiceState] {
        var states: [String: ServiceState] = [:]
        for label in allServiceLabels { states[label] = readServiceState(label) }
        return states
    }

    /// Relève l'état des services en arrière-plan, puis met à jour l'icône sur le fil principal.
    private func refreshServiceStates(then done: (() -> Void)? = nil) {
        launchdQueue.async { [weak self] in
            guard let self else { return }
            let states = self.readAllServiceStates()
            DispatchQueue.main.async {
                self.serviceStates = states
                self.refreshIcon()
                done?()
            }
        }
    }

    private func isLoaded(_ label: String) -> Bool {
        launchctl(["print", "\(launchDomain)/\(label)"]) == 0
    }

    /// Interrupteur allumé (service chargé), d'après le dernier relevé.
    private func groupOn(_ labels: [String]) -> Bool {
        labels.contains { serviceStates[$0]?.loaded == true }
    }

    /// Au moins un processus qui tourne, d'après le dernier relevé.
    private func groupRunning(_ labels: [String]) -> Bool {
        labels.contains { serviceStates[$0]?.running == true }
    }

    /// Coche : allumé et qui tourne ; tiret : allumé mais sans processus (démarrage, plantage) ; rien : coupé.
    private func menuState(_ labels: [String]) -> NSControl.StateValue {
        if groupRunning(labels) { return .on }
        return groupOn(labels) ? .mixed : .off
    }

    private func setGroup(_ labels: [String], on: Bool, then done: (() -> Void)? = nil) {
        statusItem.button?.appearsDisabled = true
        DispatchQueue.global(qos: .userInitiated).async { [self] in
            for label in labels {
                let plist = agentsDir.appendingPathComponent("\(label).plist").path
                guard FileManager.default.fileExists(atPath: plist) else { continue }
                if on {
                    launchctl(["enable", "\(launchDomain)/\(label)"])
                    if !isLoaded(label) {
                        launchctl(["bootstrap", launchDomain, plist])
                    }
                } else {
                    launchctl(["disable", "\(launchDomain)/\(label)"])
                    launchctl(["bootout", "\(launchDomain)/\(label)"])
                }
            }
            if !on {
                for _ in 0..<60 {
                    if !labels.contains(where: { isLoaded($0) }) { break }
                    Thread.sleep(forTimeInterval: 0.5)
                }
            }
            let states = readAllServiceStates()
            DispatchQueue.main.async {
                self.serviceStates = states
                self.statusItem.button?.appearsDisabled = false
                self.refreshIcon()
                done?()
            }
        }
    }

    // Logo plein = IA active, logo en contour = Studio seul, lune = tout coupé.
    private func menubarImage(ai: Bool, studio: Bool) -> NSImage? {
        let name = ai ? "MenubarTemplate" : (studio ? "MenubarStudioTemplate" : nil)
        let image = name.flatMap { Bundle.main.image(forResource: $0) }
            ?? NSImage(systemSymbolName: ai ? "sparkles" : (studio ? "bolt.horizontal.circle" : "moon.zzz"),
                       accessibilityDescription: "Nova")
        image?.size = NSSize(width: 18, height: 18)
        image?.isTemplate = true
        return image
    }

    private func refreshIcon() {
        let studio = groupRunning(studioLabels)
        let ai = groupRunning(ollamaLabels) || groupRunning(voiceLabels) || desktopOnline
        statusItem.button?.image = menubarImage(ai: ai, studio: studio)
        let stateDesc = ai ? "Serveurs IA actifs" : (studio ? "Studio léger actif (IA coupée)" : "En veille (0 serveur)")
        statusItem.button?.toolTip = "Nova : \(stateDesc)"
    }

    private func pollDesktopStatus() {
        guard groupRunning(["com.nova.agent"]), let req = backendRequest("/api/status") else {
            desktopOnline = false
            return
        }
        URLSession.shared.dataTask(with: req) { [weak self] data, _, _ in
            guard let data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let nodes = obj["nodes"] as? [String: Any],
                  let desk = nodes["desktop"] as? [String: Any],
                  let online = desk["online"] as? Bool else { return }
            let label = desk["label"] as? String
            let configured = desk["configured"] as? Bool ?? true
            DispatchQueue.main.async {
                self?.desktopOnline = online
                self?.desktopConfigured = configured
                if let label, !label.isEmpty { self?.desktopLabel = label }
                self?.refreshIcon()
            }
        }.resume()
    }

    private func whenStudioReady(_ action: @escaping () -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let url = URL(string: studioURL)!
            for _ in 0..<120 {
                let semaphore = DispatchSemaphore(value: 0)
                var ok = false
                URLSession.shared.dataTask(with: url) { _, response, _ in
                    ok = (response as? HTTPURLResponse)?.statusCode == 200
                    semaphore.signal()
                }.resume()
                semaphore.wait()
                if ok { break }
                Thread.sleep(forTimeInterval: 0.5)
            }
            DispatchQueue.main.async(execute: action)
        }
    }

    // MARK: Raccourci global ⌥Espace (Carbon)

    private func registerHotKey() {
        var eventType = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(GetApplicationEventTarget(), { _, _, userData in
            guard let userData else { return noErr }
            let delegate = Unmanaged<AppDelegate>.fromOpaque(userData).takeUnretainedValue()
            DispatchQueue.main.async { delegate.toggleStudioWindow() }
            return noErr
        }, 1, &eventType, selfPtr, nil)
        let hotKeyID = EventHotKeyID(signature: OSType(0x4A52_5653), id: 1) // 'JRVS'
        let status = RegisterEventHotKey(UInt32(kVK_Space), UInt32(optionKey), hotKeyID, GetApplicationEventTarget(), 0, &hotKeyRef)
        if status != noErr {
            NSLog("Nova : raccourci ⌥Espace indisponible (\(status))")
        }
    }
}

// MARK: Notifications du backend (titre, texte, page du Studio), affichées avec l'icône de Nova

extension AppDelegate: UNUserNotificationCenterDelegate, URLSessionDataDelegate {
    func setupNotifications() {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { [weak self] granted, error in
            appLog("notifications : \(granted ? "autorisées" : "refusées")\(error.map { " (\($0))" } ?? "")")
            DispatchQueue.main.async { self?.connectNotifyStream() }
        }
    }

    /// Écoute GET /api/notify/stream tant que les notifications sont autorisées. Sans écoute (refus,
    /// backend coupé), le backend retombe sur osascript. Reconnexion automatique.
    func connectNotifyStream() {
        guard notifyTask == nil else { return }
        UNUserNotificationCenter.current().getNotificationSettings { [weak self] settings in
            DispatchQueue.main.async {
                guard let self, self.notifyTask == nil else { return }
                let allowed = [.authorized, .provisional].contains(settings.authorizationStatus)
                guard allowed, var req = backendRequest("/api/notify/stream") else {
                    if self.lastNotifyStatus != settings.authorizationStatus.rawValue {
                        self.lastNotifyStatus = settings.authorizationStatus.rawValue
                        appLog("flux des notifications en attente : autorisation \(settings.authorizationStatus.rawValue)")
                    }
                    self.retryNotifyStream(after: 30)
                    return
                }
                req.timeoutInterval = 60   // le backend envoie un signe de vie toutes les 15 s
                let config = URLSessionConfiguration.default
                config.timeoutIntervalForResource = 7 * 24 * 3600
                let session = URLSession(configuration: config, delegate: self, delegateQueue: .main)
                self.notifyBuffer = Data()
                self.notifyTask = session.dataTask(with: req)
                self.notifyTask?.resume()
                session.finishTasksAndInvalidate()
            }
        }
    }

    /// Notifications coupées dans Réglages Système pendant que le flux est ouvert : on le ferme, le backend
    /// retombe alors sur osascript au lieu de perdre les alertes ; la reconnexion attend le retour de l'autorisation.
    func recheckNotifyAuthorization() {
        guard notifyTask != nil else { return }
        UNUserNotificationCenter.current().getNotificationSettings { [weak self] settings in
            guard ![.authorized, .provisional].contains(settings.authorizationStatus) else { return }
            DispatchQueue.main.async {
                appLog("notifications coupées dans Réglages Système : flux fermé")
                self?.notifyTask?.cancel()
            }
        }
    }

    private func retryNotifyStream(after seconds: TimeInterval) {
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [weak self] in self?.connectNotifyStream() }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        let code = (response as? HTTPURLResponse)?.statusCode ?? 0
        appLog(code == 200 ? "flux des notifications ouvert" : "flux des notifications refusé (HTTP \(code))")
        completionHandler(code == 200 ? .allow : .cancel)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        notifyBuffer.append(data)
        let separator = Data("\n\n".utf8)
        while let range = notifyBuffer.range(of: separator) {
            let chunk = notifyBuffer.subdata(in: notifyBuffer.startIndex..<range.lowerBound)
            notifyBuffer.removeSubrange(notifyBuffer.startIndex..<range.upperBound)
            guard let text = String(data: chunk, encoding: .utf8) else { continue }
            for line in text.split(separator: "\n") where line.hasPrefix("data: ") {
                if let json = line.dropFirst(6).data(using: .utf8),
                   let event = try? JSONSerialization.jsonObject(with: json) as? [String: Any] {
                    showNotification(event)
                }
            }
        }
        if notifyBuffer.count > 1_000_000 { notifyBuffer = Data() }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        notifyTask = nil
        retryNotifyStream(after: 5)
    }

    private func showNotification(_ event: [String: Any]) {
        guard event["type"] as? String == "notify", let title = event["title"] as? String else { return }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = event["body"] as? String ?? ""
        if event["sound"] is String { content.sound = .default }
        if let url = event["url"] as? String { content.userInfo = ["url": url] }
        let request = UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)
        UNUserNotificationCenter.current().add(request) { [weak self] error in
            guard let error else { return }
            appLog("notification non affichée (\(error))")
            if (error as? UNError)?.code == .notificationsNotAllowed {
                DispatchQueue.main.async { [weak self] in self?.notifyTask?.cancel() }
            }
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }

    /// Clic sur la notification : la page concernée du Studio (ticket, conversation), sinon le Studio.
    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let link = response.notification.request.content.userInfo["url"] as? String
        DispatchQueue.main.async { [weak self] in
            if let link, link.hasPrefix(studioURL), let url = URL(string: link) {
                self?.openStudioPage(url)
            } else {
                self?.toggleStudioWindow()
            }
        }
        completionHandler()
    }
}

// MARK: Tailscale : le téléphone et le PC à GPU joignent la machine maison par lui

extension AppDelegate {
    /// Appli Tailscale du Mac : version autonome (site de Tailscale) ou App Store.
    private static let tailscaleBundleIds = ["io.tailscale.ipn.macsys", "io.tailscale.ipn.macos"]

    /// Au démarrage puis chaque minute : si Tailscale est installé mais ne tourne pas, il est relancé en arrière-plan
    /// (sans prendre la main). Nova ne touche pas à sa connexion : seulement au fait qu'il tourne.
    /// Pour s'en passer : defaults write com.nova.app RelaunchTailscale -bool false
    func watchTailscale() {
        ensureTailscale()
        Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in self?.ensureTailscale() }
    }

    func ensureTailscale() {
        guard UserDefaults.standard.object(forKey: "RelaunchTailscale") as? Bool ?? true else { return }
        let ids = AppDelegate.tailscaleBundleIds
        if ids.contains(where: { !NSRunningApplication.runningApplications(withBundleIdentifier: $0).isEmpty }) { return }
        guard let app = ids.lazy.compactMap({ NSWorkspace.shared.urlForApplication(withBundleIdentifier: $0) }).first else {
            return   // Tailscale non installé : rien à relancer
        }
        let config = NSWorkspace.OpenConfiguration()
        config.activates = false
        config.addsToRecentItems = false
        NSWorkspace.shared.openApplication(at: app, configuration: config) { _, error in
            if let error {
                appLog("Tailscale arrêté, relance impossible (\(error.localizedDescription))")
            } else {
                appLog("Tailscale était arrêté : relancé en arrière-plan")
            }
        }
    }
}
