// Ngftp – finestra nativa per macOS.
// Avvia server.py (dentro l'app), mostra l'interfaccia in una WKWebView
// e spegne il server quando chiudi la finestra o premi ⌘Q.
import Cocoa
import Security
import WebKit

#if PROVA
let SERVIZIO = "it.nglab.ngftp.prova"
let SERVIZIO_VECCHIO = "NgftpProvaVecchio"
#else
let SERVIZIO = "it.nglab.ngftp"
let SERVIZIO_VECCHIO = "Ngftp"      // voci create dalle prime versioni con /usr/bin/security
#endif

// MARK: Portachiavi (solo questa app, per come è firmata, legge le voci senza chiedere)
enum Portachiavi {
    static func base(_ id: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: SERVIZIO, kSecAttrAccount as String: id]
    }
    /// (riuscita, password): riuscita con nil = voce inesistente
    static func leggi(_ id: String) -> (Bool, String?) {
        var q = base(id)
        q[kSecReturnData as String] = true
        var r: CFTypeRef?
        let st = SecItemCopyMatching(q as CFDictionary, &r)
        if st == errSecItemNotFound { return (true, nil) }
        guard st == errSecSuccess, let d = r as? Data, let s = String(data: d, encoding: .utf8) else { return (false, nil) }
        return (true, s)
    }
    static func salva(_ id: String, _ nome: String, _ pw: String) -> Bool {
        guard elimina(id) else { return false }
        var q = base(id)
        q[kSecAttrLabel as String] = "Ngftp – \(nome)"
        q[kSecValueData as String] = Data(pw.utf8)
        return SecItemAdd(q as CFDictionary, nil) == errSecSuccess
    }
    static func elimina(_ id: String) -> Bool {
        let st = SecItemDelete(base(id) as CFDictionary)
        return st == errSecSuccess || st == errSecItemNotFound
    }

    // --- passaggio dalle prime versioni: quelle voci erano leggibili da /usr/bin/security
    static func security(_ a: [String]) -> (Int32, String) {
        let p = Process(), tubo = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/security")
        p.arguments = a
        p.standardOutput = FileHandle.nullDevice
        p.standardError = tubo               // "-g" scrive la password su stderr, nel tubo
        do { try p.run() } catch { return (1, "") }
        let d = tubo.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return (p.terminationStatus, String(data: d, encoding: .utf8) ?? "")
    }
    static func decodifica(_ uscita: String) -> String? {
        guard let r = uscita.range(of: "password: ") else { return nil }
        var t = String(uscita[r.upperBound...])
        while t.hasSuffix("\n") { t.removeLast() }
        if t.hasPrefix("0x") {               // caratteri non ASCII: esadecimale
            var dati = Data()
            let hex = Array(t.dropFirst(2).prefix { $0.isHexDigit })
            guard hex.count % 2 == 0 else { return nil }
            for i in stride(from: 0, to: hex.count, by: 2) { dati.append(UInt8(String(hex[i...i + 1]), radix: 16)!) }
            return String(data: dati, encoding: .utf8)
        }
        guard t.count >= 2, t.hasPrefix("\""), t.hasSuffix("\"") else { return nil }
        return String(t.dropFirst().dropLast())
    }
    static func migra(_ id: String) {
        let voce = ["-s", SERVIZIO_VECCHIO, "-a", id]
        guard security(["find-generic-password"] + voce).0 == 0 else { return }
        let (ok, nuova) = leggi(id)
        guard ok else { return }
        if nuova == nil {
            guard let pw = decodifica(security(["find-generic-password", "-g"] + voce).1), !pw.isEmpty,
                  salva(id, "password", pw), leggi(id).1 == pw else { return }   // la vecchia resta finché la nuova non è verificata
        }
        _ = security(["delete-generic-password"] + voce)
    }
}

/// L'app è integra (nessun file cambiato dopo la firma)? Impedisce che qualcuno modifichi
/// server.py dentro l'app per farsi consegnare le password.
func appIntegra() -> Bool {
    var codice: SecStaticCode?
    guard SecStaticCodeCreateWithPath(Bundle.main.bundleURL as CFURL, [], &codice) == errSecSuccess, let codice else { return false }
    return SecStaticCodeCheckValidity(codice, [], nil) == errSecSuccess
}

func gettoneCasuale() -> String {
    var b = [UInt8](repeating: 0, count: 32)
    guard SecRandomCopyBytes(kSecRandomDefault, b.count, &b) == errSecSuccess else { fatalError("casualità non disponibile") }
    return b.map { String(format: "%02x", $0) }.joined()
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, NSWindowDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var server: Process?
    let versoServer = Pipe()
    let daServer = Pipe()
    let gettone = gettoneCasuale()
    var porta = 0
    var urlApp: URL { URL(string: "http://127.0.0.1:\(porta)/")! }

    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGPIPE, SIG_IGN)
        costruisciMenu()
        guard appIntegra() else {
            avviso("Ngftp è stata modificata", "I file dentro l'app non corrispondono alla sua firma. Per sicurezza non si apre: ricostruiscila con crea-app.sh.")
            NSApp.terminate(nil)
            return
        }
        costruisciFinestra()
        DispatchQueue.global().async {
            let ok = self.avviaServer()
            DispatchQueue.main.async {
                if ok { self.caricaPagina() }
                else {
                    self.avviso("Ngftp non parte",
                                "Non riesco ad avviare il motore dell'app. Controlla che Python 3 sia installato (nel Terminale: xcode-select --install) e guarda il file ~/Library/Logs/Ngftp.log.")
                    NSApp.terminate(nil)
                }
            }
        }
    }

    // MARK: server Python
    func ping() -> [String: Any]? {
        guard porta > 0, server?.isRunning == true else { return nil }
        var req = URLRequest(url: urlApp.appendingPathComponent("api/ping"), timeoutInterval: 1)
        req.setValue(gettone, forHTTPHeaderField: "X-Ngftp")
        let sem = DispatchSemaphore(value: 0)
        var risposta: [String: Any]?
        URLSession.shared.dataTask(with: req) { data, _, _ in
            if let data, let j = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               j["app"] as? String == "ngftp" { risposta = j }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 2)
        return risposta
    }

    func trovaPython() -> String? {
        let candidati = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3",
                         "/Library/Frameworks/Python.framework/Versions/Current/bin/python3", "/usr/bin/python3"]
        return candidati.first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    func avviaServer() -> Bool {
        guard let py = trovaPython(),
              let script = Bundle.main.path(forResource: "server", ofType: "py", inDirectory: "app") else { return false }
        let logURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Ngftp.log")
        try? FileManager.default.createDirectory(at: logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        if !FileManager.default.fileExists(atPath: logURL.path) { FileManager.default.createFile(atPath: logURL.path, contents: nil) }
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: logURL.path)
        let log = try? FileHandle(forWritingTo: logURL)
        log?.seekToEndOfFile()

        let p = Process()
        p.executableURL = URL(fileURLWithPath: py)
        p.arguments = ["-I", "-B", "-X", "utf8", script]
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUTF8"] = "1"
        #if PROVA
        env["NGFTP_DATI"] = NSTemporaryDirectory() + "NgftpProva"
        #else
        env.removeValue(forKey: "NGFTP_DATI")
        #endif
        p.environment = env
        p.standardInput = versoServer
        p.standardOutput = daServer
        p.standardError = log
        do { try p.run() } catch { return false }
        server = p
        let pronto = DispatchSemaphore(value: 0)
        rispondi(["gettone": gettone])
        Thread.detachNewThread { self.ascoltaServer(pronto) }
        for _ in 0..<1300 {       // la migrazione delle password può aspettare un tuo consenso
            if pronto.wait(timeout: .now() + 0.1) == .success { return ping() != nil }
            if !p.isRunning { return false }
        }
        return false
    }

    func rispondi(_ d: [String: Any]) {
        guard var riga = try? JSONSerialization.data(withJSONObject: d) else { return }
        riga.append(10)
        try? versoServer.fileHandleForWriting.write(contentsOf: riga)
    }

    /// Legge le richieste del motore (una riga JSON ciascuna) e risponde.
    func ascoltaServer(_ pronto: DispatchSemaphore) {
        var resto = Data()
        while true {
            let d = daServer.fileHandleForReading.availableData
            if d.isEmpty { return }
            resto.append(d)
            while let i = resto.firstIndex(of: 10) {
                let riga = resto[resto.startIndex..<i]
                resto = Data(resto[(i + 1)...])
                guard let j = try? JSONSerialization.jsonObject(with: riga) as? [String: Any],
                      let op = j["op"] as? String else { continue }
                let id = j["id"] as? String ?? ""
                var r: [String: Any] = ["n": j["n"] ?? 0, "ok": true]
                switch op {
                case "pronto":
                    porta = j["porta"] as? Int ?? 0
                    pronto.signal()
                    continue
                case "leggi":
                    let (ok, pw) = Portachiavi.leggi(id)
                    r["ok"] = ok
                    if let pw { r["pw"] = pw }
                case "salva":
                    r["ok"] = Portachiavi.salva(id, j["nome"] as? String ?? "", j["pw"] as? String ?? "")
                case "elimina":
                    r["ok"] = Portachiavi.elimina(id)
                case "migra":
                    for id in j["ids"] as? [String] ?? [] { Portachiavi.migra(id) }
                default:
                    r["ok"] = false
                }
                rispondi(r)
            }
        }
    }

    func fermaServer() {
        guard let p = server, p.isRunning else { return }
        try? versoServer.fileHandleForWriting.close()     // il motore pulisce ed esce
        for _ in 0..<20 where p.isRunning { Thread.sleep(forTimeInterval: 0.1) }
        if p.isRunning { p.terminate() }
    }

    /// Il gettone entra solo nella pagina dell'app, e solo ora che l'indirizzo è noto.
    func caricaPagina() {
        let js = "if (location.origin === 'http://127.0.0.1:\(porta)') window.NGFTP_GETTONE = '\(gettone)';"
        webView.configuration.userContentController.addUserScript(
            WKUserScript(source: js, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        webView.load(URLRequest(url: urlApp))
    }

    // MARK: finestra
    func costruisciFinestra() {
        let conf = WKWebViewConfiguration()
        // senza questo macOS sospende la pagina a finestra nascosta o ridotta a icona, e il
        // caricamento di una cartella si fermerebbe a metà
        if #available(macOS 14.0, *) { conf.preferences.inactiveSchedulingPolicy = .none }
        conf.websiteDataStore = .nonPersistent()
        webView = WKWebView(frame: .zero, configuration: conf)
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 760),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Ngftp"
        window.minSize = NSSize(width: 720, height: 480)
        window.backgroundColor = NSColor(srgbRed: 0x0F / 255, green: 0x14 / 255, blue: 0x28 / 255, alpha: 1)
        window.contentView = webView
        webView.addObserver(self, forKeyPath: "title", options: .new, context: nil)
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("NgftpFinestra")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    // titolo della finestra = titolo della pagina (es. "Sito NgLab · Ngftp")
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        window.title = webView.title?.isEmpty == false ? webView.title! : "Ngftp"
    }
    override func observeValue(forKeyPath keyPath: String?, of object: Any?, change: [NSKeyValueChangeKey: Any]?, context: UnsafeMutableRawPointer?) {
        if keyPath == "title", let t = webView.title, !t.isEmpty { window.title = t }
    }

    // il pulsante "Carica file…" della pagina apre il pannello di scelta dei file
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let pannello = NSOpenPanel()
        pannello.allowsMultipleSelection = parameters.allowsMultipleSelection
        pannello.canChooseDirectories = true    // la pagina percorre da sola le cartelle scelte
        pannello.canChooseFiles = true
        pannello.prompt = "Carica"
        pannello.beginSheetModal(for: window) { r in completionHandler(r == .OK ? pannello.urls : nil) }
    }

    // la finestra mostra solo la pagina dell'app, nient'altro
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let u = action.request.url
        let nostra = u?.scheme == "http" && u?.host == "127.0.0.1" && u?.port == porta && porta > 0
        decisionHandler(nostra ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        avviso("Ngftp", message); completionHandler()
    }

    // MARK: chiusura
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if let j = ping(), let lavori = j["trasferimenti"] as? [[String: Any]] {
            let attivi = lavori.filter { ["attesa", "in corso"].contains($0["stato"] as? String ?? "") }.count
            if attivi > 0 {
                let a = NSAlert()
                a.messageText = attivi == 1 ? "C'è un trasferimento in corso" : "Ci sono \(attivi) trasferimenti in corso"
                a.informativeText = "Se chiudi adesso si interrompono e i file a metà vengono scartati."
                a.addButton(withTitle: "Continua il trasferimento")
                a.addButton(withTitle: "Chiudi comunque")
                if a.runModal() == .alertFirstButtonReturn {
                    if !window.isVisible { window.makeKeyAndOrderFront(nil) }
                    return .terminateCancel
                }
            }
        }
        return .terminateNow
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        NSApp.terminate(nil)   // passa da applicationShouldTerminate (controllo trasferimenti)
        return false
    }

    func applicationWillTerminate(_ notification: Notification) { fermaServer() }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil); return true
    }

    func avviso(_ titolo: String, _ testo: String) {
        let a = NSAlert(); a.messageText = titolo; a.informativeText = testo; a.runModal()
    }

    // MARK: menu (serve anche per ⌘C / ⌘V nei campi di testo)
    func costruisciMenu() {
        let barra = NSMenu()
        func voce(_ menu: NSMenu, _ titolo: String, _ azione: Selector?, _ tasto: String, _ mod: NSEvent.ModifierFlags = .command) {
            let v = NSMenuItem(title: titolo, action: azione, keyEquivalent: tasto)
            v.keyEquivalentModifierMask = mod
            menu.addItem(v)
        }
        let app = NSMenu()
        voce(app, "Informazioni su Ngftp", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), "")
        app.addItem(.separator())
        voce(app, "Nascondi Ngftp", #selector(NSApplication.hide(_:)), "h")
        voce(app, "Nascondi altre", #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option])
        app.addItem(.separator())
        voce(app, "Esci da Ngftp", #selector(NSApplication.terminate(_:)), "q")

        let modifica = NSMenu(title: "Modifica")
        voce(modifica, "Annulla", Selector(("undo:")), "z")
        voce(modifica, "Ripristina", Selector(("redo:")), "z", [.command, .shift])
        modifica.addItem(.separator())
        voce(modifica, "Taglia", #selector(NSText.cut(_:)), "x")
        voce(modifica, "Copia", #selector(NSText.copy(_:)), "c")
        voce(modifica, "Incolla", #selector(NSText.paste(_:)), "v")
        voce(modifica, "Seleziona tutto", #selector(NSText.selectAll(_:)), "a")

        let finestra = NSMenu(title: "Finestra")
        voce(finestra, "Riduci nel Dock", #selector(NSWindow.performMiniaturize(_:)), "m")
        voce(finestra, "Ridimensiona", #selector(NSWindow.performZoom(_:)), "")
        voce(finestra, "Chiudi", #selector(NSWindow.performClose(_:)), "w")

        for (titolo, sotto) in [("Ngftp", app), ("Modifica", modifica), ("Finestra", finestra)] {
            let v = NSMenuItem(title: titolo, action: nil, keyEquivalent: "")
            v.submenu = sotto
            barra.addItem(v)
        }
        NSApp.mainMenu = barra
        NSApp.windowsMenu = finestra
    }
}

let app = NSApplication.shared
let delegato = AppDelegate()
app.delegate = delegato
app.setActivationPolicy(.regular)
app.run()
