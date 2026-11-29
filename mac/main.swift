// Ngftp – finestra nativa per macOS.
// Avvia server.py (dentro l'app), mostra l'interfaccia in una WKWebView
// e spegne il server quando chiudi la finestra o premi ⌘Q.
import Cocoa
import WebKit

let PORTA = 8791
let URL_APP = URL(string: "http://127.0.0.1:\(PORTA)/")!

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, NSWindowDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var server: Process?

    func applicationDidFinishLaunching(_ notification: Notification) {
        costruisciMenu()
        costruisciFinestra()
        DispatchQueue.global().async {
            let ok = self.avviaServer()
            DispatchQueue.main.async {
                if ok { self.webView.load(URLRequest(url: URL_APP)) }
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
        var req = URLRequest(url: URL_APP.appendingPathComponent("api/ping"), timeoutInterval: 1)
        req.setValue("1", forHTTPHeaderField: "X-Ngftp")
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
        if ping() != nil { return true }   // già acceso (un'altra finestra)
        guard let py = trovaPython(),
              let script = Bundle.main.path(forResource: "server", ofType: "py", inDirectory: "app") else { return false }
        let logURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Ngftp.log")
        try? FileManager.default.createDirectory(at: logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        if !FileManager.default.fileExists(atPath: logURL.path) { FileManager.default.createFile(atPath: logURL.path, contents: nil) }
        let log = try? FileHandle(forWritingTo: logURL)
        log?.seekToEndOfFile()

        let p = Process()
        p.executableURL = URL(fileURLWithPath: py)
        p.arguments = ["-I", script]
        var env = ProcessInfo.processInfo.environment
        env["NGFTP_NATIVO"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        p.environment = env
        p.standardOutput = log
        p.standardError = log
        do { try p.run() } catch { return false }
        server = p
        for _ in 0..<80 {
            if ping() != nil { return true }
            if !p.isRunning { return false }
            Thread.sleep(forTimeInterval: 0.1)
        }
        return false
    }

    func fermaServer() {
        guard let p = server, p.isRunning else { return }
        p.terminate()
        p.waitUntilExit()
    }

    // MARK: finestra
    func costruisciFinestra() {
        let conf = WKWebViewConfiguration()
        conf.preferences.setValue(true, forKey: "developerExtrasEnabled")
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
        pannello.canChooseDirectories = false
        pannello.canChooseFiles = true
        pannello.prompt = "Carica"
        pannello.beginSheetModal(for: window) { r in completionHandler(r == .OK ? pannello.urls : nil) }
    }

    // nessuna navigazione fuori dall'app: i link esterni vanno nel browser
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let u = action.request.url, u.host != "127.0.0.1", u.scheme?.hasPrefix("http") == true {
            NSWorkspace.shared.open(u)
            decisionHandler(.cancel)
            return
        }
        if action.request.url?.isFileURL == true { decisionHandler(.cancel); return }
        decisionHandler(.allow)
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
