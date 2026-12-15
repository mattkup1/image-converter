import Cocoa
import WebKit
import UserNotifications
import UniformTypeIdentifiers

let port = 47821
let url = URL(string: "http://127.0.0.1:\(port)/")!

/// Web view that accepts files dropped from Finder and hands over their real paths.
final class DropWebView: WKWebView {
    var onDrop: (([String]) -> Void)?
    var onHover: ((Bool) -> Void)?

    override init(frame: CGRect, configuration: WKWebViewConfiguration) {
        super.init(frame: frame, configuration: configuration)
        registerForDraggedTypes([.fileURL])
    }
    required init?(coder: NSCoder) { fatalError() }

    private func fileURLs(_ info: NSDraggingInfo) -> [URL] {
        (info.draggingPasteboard.readObjects(forClasses: [NSURL.self],
            options: [.urlReadingFileURLsOnly: true]) as? [URL]) ?? []
    }
    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        guard !fileURLs(sender).isEmpty else { return [] }
        onHover?(true)
        return .copy
    }
    override func draggingUpdated(_ sender: NSDraggingInfo) -> NSDragOperation {
        fileURLs(sender).isEmpty ? [] : .copy
    }
    override func draggingExited(_ sender: NSDraggingInfo?) { onHover?(false) }
    override func prepareForDragOperation(_ sender: NSDraggingInfo) -> Bool { true }
    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        onHover?(false)
        let urls = fileURLs(sender)
        guard !urls.isEmpty else { return false }
        onDrop?(urls.map { $0.path })
        return true
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKUIDelegate,
                         WKNavigationDelegate, WKScriptMessageHandler, NSOpenSavePanelDelegate {
    var window: NSWindow!
    var web: DropWebView!
    var server: Process?
    var pageReady = false
    var pending: [String] = []
    var askedNotifications = false

    func applicationDidFinishLaunching(_ n: Notification) {
        NSApp.setActivationPolicy(.regular)
        buildMenu()
        startServer()
        buildWindow()
        NSApp.activate(ignoringOtherApps: true)
        waitForServer(tries: 120)
    }

    // MARK: engine
    func startServer() {
        let res = Bundle.main.resourcePath ?? ""
        let p = Process()
        let bundled = res + "/server/imgconv-server"
        if FileManager.default.isExecutableFile(atPath: bundled) {
            // Self-contained build: the engine lives inside the app.
            p.executableURL = URL(fileURLWithPath: bundled)
            p.arguments = ["--no-window"]
        } else if let rootFile = Bundle.main.path(forResource: "root", ofType: "txt"),
                  let root = try? String(contentsOfFile: rootFile, encoding: .utf8)
                    .trimmingCharacters(in: .whitespacesAndNewlines) {
            // Developer build: run from the source folder.
            p.executableURL = URL(fileURLWithPath: root + "/.venv/bin/python")
            p.arguments = [root + "/app.py", "--no-window"]
            p.currentDirectoryURL = URL(fileURLWithPath: root)
        } else { return }
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try? p.run()
        server = p
    }

    func waitForServer(tries: Int) {
        var req = URLRequest(url: url.appendingPathComponent("api/ping"))
        req.timeoutInterval = 1
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            DispatchQueue.main.async {
                if (resp as? HTTPURLResponse)?.statusCode == 200 {
                    self.web.load(URLRequest(url: url))
                } else if tries > 0 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.waitForServer(tries: tries - 1) }
                } else {
                    self.web.loadHTMLString("<body style='font:16px -apple-system;padding:40px'>The converter engine did not start. Quit and open the app again.</body>", baseURL: nil)
                }
            }
        }.resume()
    }

    // MARK: window
    func buildWindow() {
        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(self, name: "native")
        web = DropWebView(frame: .zero, configuration: cfg)
        web.uiDelegate = self
        web.navigationDelegate = self
        web.setValue(false, forKey: "drawsBackground")
        web.onHover = { [weak self] on in self?.js("window.setDragOver && window.setDragOver(\(on))") }
        web.onDrop = { [weak self] paths in self?.sendPaths(paths) }

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.title = "Image Converter"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isMovableByWindowBackground = true
        window.minSize = NSSize(width: 900, height: 640)
        window.backgroundColor = NSColor(name: nil) { ap in
            ap.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
                ? NSColor(srgbRed: 0x07/255, green: 0x0c/255, blue: 0x09/255, alpha: 1)
                : NSColor(srgbRed: 0xd9/255, green: 0xe1/255, blue: 0xdc/255, alpha: 1)
        }
        window.contentView = web
        window.delegate = self
        window.setFrameAutosaveName("MainWindow")
        if !window.setFrameUsingName("MainWindow") { window.center() }
        window.makeKeyAndOrderFront(nil)
    }

    func js(_ code: String) { web?.evaluateJavaScript(code, completionHandler: nil) }

    func sendPaths(_ paths: [String]) {
        guard !paths.isEmpty else { return }
        guard pageReady else { pending += paths; return }
        guard let data = try? JSONSerialization.data(withJSONObject: paths),
              let s = String(data: data, encoding: .utf8) else { return }
        js("window.addPaths(\(s))")
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        pageReady = true
        if !pending.isEmpty { let p = pending; pending = []; sendPaths(p) }
    }

    // Files opened from Finder ("Open With", or dropped on the Dock icon).
    func application(_ app: NSApplication, open urls: [URL]) {
        sendPaths(urls.map { $0.path })
        window?.makeKeyAndOrderFront(nil)
    }

    // Native file picker for any <input type=file>
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { r in completionHandler(r == .OK ? panel.urls : nil) }
    }

    // MARK: finished-batch feedback (only when the window is in the background)
    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any] else { return }
        if body["type"] as? String == "pick" { runPicker(); return }
        guard body["type"] as? String == "finished" else { return }
        let ok = body["ok"] as? Int ?? 0, failed = body["failed"] as? Int ?? 0
        guard !NSApp.isActive, ok + failed > 0 else { return }
        NSApp.dockTile.badgeLabel = failed > 0 ? "!" : String(ok)
        let center = UNUserNotificationCenter.current()
        let post = {
            let n = UNMutableNotificationContent()
            n.title = "Conversion finished"
            n.body = failed > 0 ? "\(ok) converted, \(failed) failed." : "\(ok) \(ok == 1 ? "image" : "images") converted."
            center.add(UNNotificationRequest(identifier: UUID().uuidString, content: n, trigger: nil))
        }
        if askedNotifications { post() } else {
            askedNotifications = true
            center.requestAuthorization(options: [.alert]) { granted, _ in if granted { post() } }
        }
    }
    func applicationDidBecomeActive(_ n: Notification) { NSApp.dockTile.badgeLabel = nil }

    // MARK: lifecycle
    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { true }
    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows f: Bool) -> Bool {
        if !f { window.makeKeyAndOrderFront(nil) }
        return true
    }
    func applicationWillTerminate(_ n: Notification) { server?.terminate() }

    // MARK: menus
    @objc func chooseImages(_ s: Any?) { runPicker() }

    static let imageExts: Set<String> = ["jpg", "jpeg", "png", "webp", "heic", "heif", "avif", "gif",
                                         "tif", "tiff", "bmp", "ico", "jp2", "j2k", "jpx"]

    /// One panel for images and folders. Enabling is decided per item (not by a file-type filter),
    /// so folders can always be selected while other kinds of files stay greyed out.
    func runPicker() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        panel.delegate = self
        panel.message = "Choose images, or folders of images"
        panel.prompt = "Add"
        panel.beginSheetModal(for: window) { r in
            if r == .OK { self.sendPaths(panel.urls.map { $0.path }) }
        }
    }

    func panel(_ sender: Any, shouldEnable url: URL) -> Bool {
        var isDir: ObjCBool = false
        if FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir), isDir.boolValue { return true }
        return AppDelegate.imageExts.contains(url.pathExtension.lowercased())
    }

    func buildMenu() {
        let main = NSMenu()
        func item(_ title: String, _ sel: Selector?, _ key: String = "", _ mods: NSEvent.ModifierFlags = .command, target: AnyObject? = nil) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: sel, keyEquivalent: key)
            i.keyEquivalentModifierMask = mods
            i.target = target
            return i
        }
        let appItem = NSMenuItem(); main.addItem(appItem)
        let app = NSMenu(); appItem.submenu = app
        app.addItem(item("About Image Converter", #selector(NSApplication.orderFrontStandardAboutPanel(_:))))
        app.addItem(.separator())
        app.addItem(item("Hide Image Converter", #selector(NSApplication.hide(_:)), "h"))
        app.addItem(item("Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option]))
        app.addItem(.separator())
        app.addItem(item("Quit Image Converter", #selector(NSApplication.terminate(_:)), "q"))

        let fileItem = NSMenuItem(); main.addItem(fileItem)
        let file = NSMenu(title: "File"); fileItem.submenu = file
        file.addItem(item("Choose Images…", #selector(chooseImages(_:)), "o", .command, target: self))
        file.addItem(.separator())
        file.addItem(item("Close", #selector(NSWindow.performClose(_:)), "w"))

        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit"); editItem.submenu = edit
        edit.addItem(item("Cut", #selector(NSText.cut(_:)), "x"))
        edit.addItem(item("Copy", #selector(NSText.copy(_:)), "c"))
        edit.addItem(item("Paste", #selector(NSText.paste(_:)), "v"))
        edit.addItem(item("Select All", #selector(NSText.selectAll(_:)), "a"))

        let winItem = NSMenuItem(); main.addItem(winItem)
        let win = NSMenu(title: "Window"); winItem.submenu = win
        win.addItem(item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"))
        win.addItem(item("Zoom", #selector(NSWindow.performZoom(_:))))
        NSApp.windowsMenu = win
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
