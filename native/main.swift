import AppKit
import WebKit
import Foundation
import Darwin

// A native window around the existing loopback-only Studio. No external site,
// browser profile, native JS bridge, chat surface or background login item.
final class LabApp: NSObject, NSApplicationDelegate, WKNavigationDelegate, NSWindowDelegate {
    private let studioURL = URL(string: "http://127.0.0.1:8787/")!
    private var window: NSWindow!
    private var web: WKWebView!
    private var panel: NSView!
    private var message: NSTextField!
    private var retry: NSButton!
    private var runningAction = false
    private var shouldOpen = true
    private var root: URL {
        Bundle.main.bundleURL.resolvingSymlinksInPath().deletingLastPathComponent()
    }
    private var runtime: URL? {
        Bundle.main.resourceURL?.appendingPathComponent("runtime", isDirectory: true)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        installMenus()
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()
        cfg.preferences.javaScriptCanOpenWindowsAutomatically = false
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.autoresizingMask = [.width, .height]

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 850),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Ribbon AI Lab"
        window.minSize = NSSize(width: 700, height: 480)
        window.isReleasedWhenClosed = false
        window.delegate = self

        panel = NSView()
        panel.wantsLayer = true
        panel.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        message = NSTextField(wrappingLabelWithString: "Opening Ribbon AI Lab…")
        message.alignment = .center
        message.font = NSFont.systemFont(ofSize: 15, weight: .medium)
        message.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        message.isSelectable = true
        retry = NSButton(title: "Retry", target: self, action: #selector(reconnect(_:)))
        retry.bezelStyle = .rounded
        let logs = NSButton(title: "Open Logs", target: self, action: #selector(openLogs(_:)))
        logs.bezelStyle = .rounded
        let buttons = NSStackView(views: [retry, logs]); buttons.orientation = .horizontal; buttons.spacing = 12
        let stack = NSStackView(views: [message, buttons]); stack.orientation = .vertical
        stack.alignment = .centerX; stack.spacing = 20; stack.translatesAutoresizingMaskIntoConstraints = false
        panel.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: panel.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: panel.centerYAnchor),
            stack.widthAnchor.constraint(lessThanOrEqualTo: panel.widthAnchor, constant: -70),
            message.widthAnchor.constraint(lessThanOrEqualToConstant: 680),
        ])
        window.contentView = panel
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        startStudio()
    }

    // Ordinary macOS close / quit only closes the UI. The explicit command
    // below stops Studio and its three managed inference services.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func windowWillClose(_ notification: Notification) { shouldOpen = false }

    private func installMenus() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu(title: "Ribbon AI Lab"); appItem.submenu = appMenu
        appMenu.addItem(withTitle: "About Ribbon AI Lab", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit Ribbon AI Lab", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit"); editItem.submenu = edit
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let studioItem = NSMenuItem(); main.addItem(studioItem)
        let studio = NSMenu(title: "Studio"); studioItem.submenu = studio
        for (title, action, key) in [("Reconnect / Reload", #selector(reconnect(_:)), "r"),
                                     ("Stop Studio and engines…", #selector(stopStudio(_:)), ""),
                                     ("Open Logs", #selector(openLogs(_:)), "")] {
            let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
            item.target = self; studio.addItem(item)
        }
        let windowItem = NSMenuItem(); main.addItem(windowItem)
        let windows = NSMenu(title: "Window"); windowItem.submenu = windows
        windows.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windows.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        NSApp.windowsMenu = windows
        NSApp.mainMenu = main
    }

    private func display(_ text: String, busy: Bool = false) {
        guard shouldOpen else { return }
        message.stringValue = text
        retry.isEnabled = !busy
        if window.contentView !== panel { window.contentView = panel }
    }

    private func runController(_ action: String, completion: @escaping (Bool, String) -> Void) {
        guard !runningAction else { return }
        guard Bundle.main.bundleURL.lastPathComponent == "Ribbon AI Lab.app", let runtime = runtime else {
            completion(false, "Keep Ribbon AI Lab.app directly inside the AI installation folder. Rebuild it using ./install.sh --mac-app-only.")
            return
        }
        runningAction = true
        let controller = runtime.appendingPathComponent("labctl.py")
        let rootPath = root.path
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let process = Process()
            let pipe = Pipe()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            process.arguments = ["-B", controller.path, action]
            process.currentDirectoryURL = runtime
            process.environment = ["AI_LAB_ROOT": rootPath, "AI_LAB_USER_HOME": NSHomeDirectory(),
                                   "HOME": NSHomeDirectory(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                                   "LANG": "en_US.UTF-8", "PYTHONNOUSERSITE": "1"]
            process.standardOutput = pipe; process.standardError = pipe
            process.standardInput = FileHandle.nullDevice
            var success = false
            var result = ""
            do {
                try process.run()
                let data = pipe.fileHandleForReading.readDataToEndOfFile()
                process.waitUntilExit()
                success = process.terminationStatus == 0
                result = String(data: data.suffix(2500), encoding: .utf8) ?? "See the Studio supervisor log."
            } catch {
                result = "Could not run the local controller. Make sure Apple's Command Line Tools are installed.\n\(error.localizedDescription)"
            }
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.runningAction = false
                completion(success, result.trimmingCharacters(in: .whitespacesAndNewlines))
            }
        }
    }

    private func startStudio() {
        if runningAction || !shouldOpen { return }
        display("Starting the local Studio…", busy: true)
        runController("app-start") { [weak self] ok, output in
            guard let self = self, self.shouldOpen else { return }
            if ok {
                // app-start checks the state response against this precise lab
                // root and ownership lock before returning success.
                self.window.contentView = self.web
                self.web.load(URLRequest(url: self.studioURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15))
            } else {
                self.display("Studio did not start.\n\n\(output.isEmpty ? "Check the logs and retry." : output)")
            }
        }
    }
    @objc private func reconnect(_ sender: Any?) { startStudio() }
    @objc private func stopStudio(_ sender: Any?) {
        guard !runningAction else { return }
        let alert = NSAlert(); alert.messageText = "Stop Studio and its managed engines?"
        alert.informativeText = "Connected clients will lose access until you reconnect. Closing this app alone does not stop the services."
        alert.addButton(withTitle: "Stop Studio"); alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        web.stopLoading()
        display("Stopping the local Studio…", busy: true)
        runController("app-stop") { [weak self] ok, output in
            self?.display(ok ? "Studio is stopped. Click Retry to start it again." : "Studio could not be stopped.\n\n\(output)")
        }
    }
    @objc private func openLogs(_ sender: Any?) {
        let marker = root.appendingPathComponent(".ai-lab-owned.json")
        let logs = root.appendingPathComponent("logs", isDirectory: true)
        // Never use a web-supplied path or open an arbitrary URL as a log.
        if marker.resolvingSymlinksInPath().standardizedFileURL.path == marker.standardizedFileURL.path,
           let data = try? Data(contentsOf: marker),
           let record = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           record["format"] as? String == "mac-ai-lab-v1", record["root"] as? String == root.path,
           record["owner"] as? Int == Int(getuid()),
           FileManager.default.fileExists(atPath: logs.path),
           logs.resolvingSymlinksInPath().standardizedFileURL.path == logs.standardizedFileURL.path {
            NSWorkspace.shared.open(logs)
        }
    }

    private func allowed(_ url: URL?) -> Bool {
        guard let url = url else { return false }
        return url.scheme == "http" && url.host == "127.0.0.1" && url.port == 8787 && url.user == nil && url.password == nil
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(navigationAction.targetFrame?.isMainFrame == true && allowed(navigationAction.request.url) ? .allow : .cancel)
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(navigationResponse.isForMainFrame && allowed(navigationResponse.response.url) && navigationResponse.canShowMIMEType ? .allow : .cancel)
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { display("Unable to connect to Studio. Click Retry.\n\(error.localizedDescription)") }
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { display("Studio could not load. Click Retry.\n\(error.localizedDescription)") }
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { display("Studio's view was closed. Click Retry to reconnect.") }
}

let app = NSApplication.shared
let delegate = LabApp()
app.setActivationPolicy(.regular)
app.delegate = delegate
app.run()
