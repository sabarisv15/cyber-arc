// Built-in Cyber-Arc Right-Sidebar Plugin (`cyber-case`).
// Left sidebar stays 100% untouched; all cybercrime investigation tools live in one punchy,
// animated right-sidebar panel (`Cyber Desk`) with 3 flat tabs (Evidence, Leads, Outputs).

const plugin = require("@opencode/plugin");
const ui = require("@opencode/ui");
const { t } = require("./i18n");
const { EXCLUDED_DIRS, OUTPUT_DIRS, classifyFile } = require("./classify");
const { createStoreHelpers } = require("./state");
const { renderHeader } = require("./views/header");
const { renderEvidenceTab } = require("./views/evidence");
const { renderLeadsTab } = require("./views/leads");
const { renderOutputsTab } = require("./views/outputs");
const { renderCaseMetaDialog, renderLockDialog } = require("./views/dialogs");

module.exports = plugin.defineWindow((ctx) => {
    const Sessions = ctx.GetService("Sessions");
    const Workspace = ctx.GetService("Workspace");
    const Composer = ctx.GetService("Composer");
    const Layout = ctx.GetService("Layout");
    const Store = ctx.GetService("Store");
    const Dialog = ctx.GetService("Dialog");
    const Toast = ctx.GetService("Toast");
    const Server = ctx.GetService("Server");
    const changed = ctx.CreateSignal();
    const store = createStoreHelpers(Store, changed);

    const uiState = {
        tab: "evidence",
        scanning: false,
        scanDir: "",
        scanAttempt: 0,
        files: [],
        outputs: [],
        templates: [],
        templatesOpen: false,
        outputsOpen: true,
        selectedTemplate: "",
        locked: false,
        lockError: "",
        lastActiveMs: Date.now(),
    };

    const editors = {
        entity: ctx.CreateEditor({ id: "cyber-entity" }),
        legal: ctx.CreateEditor({ id: "cyber-legal" }),
        crimeNo: ctx.CreateEditor({ id: "cyber-crime-no" }),
        station: ctx.CreateEditor({ id: "cyber-station" }),
        district: ctx.CreateEditor({ id: "cyber-district" }),
        incidentDate: ctx.CreateEditor({ id: "cyber-incident-date" }),
        officer: ctx.CreateEditor({ id: "cyber-officer" }),
        lockMins: ctx.CreateEditor({ id: "cyber-lock-mins" }),
        lockPin: ctx.CreateEditor({ id: "cyber-lock-pin" }),
        unlockPin: ctx.CreateEditor({ id: "cyber-unlock-pin" }),
    };

    function activeDirectory() {
        const s = Sessions.Routed();
        return (s && s.directory) || Composer.Directory() || "";
    }

    function currentModelTag() {
        const m = Composer.Model();
        if (!m) return "";
        return m.providerId && m.modelId ? `${m.providerId}/${m.modelId}` : m.modelId || "";
    }

    function touchActivity() {
        uiState.lastActiveMs = Date.now();
    }

    function recordAudit(action, detail, sourceRef) {
        touchActivity();
        store.appendAudit(activeDirectory(), {
            action,
            detail,
            model: currentModelTag(),
            sourceRef: sourceRef || "",
        });
    }

    function stagePrompt(promptText, auditAction, auditDetail, sourceRef) {
        touchActivity();
        Composer.SetText(promptText);
        Composer.Focus();
        if (auditAction) {
            recordAudit(auditAction, auditDetail || "", sourceRef || "");
        }
        Toast.Show({ message: t(store.getPrefs().lang).readyToast, tone: "info" });
    }

    async function collectFiles(dirRel, depth, maxDepth, bucket) {
        if (depth > maxDepth || bucket.length >= 250) return;
        let entries;
        try {
            entries = await Workspace.ListDirAsync(dirRel || undefined);
        } catch {
            return;
        }
        if (!Array.isArray(entries)) return;
        for (const entry of entries) {
            if (!entry || !entry.name || entry.name.startsWith(".")) continue;
            const rel = dirRel ? `${dirRel}/${entry.name}` : entry.name;
            const lower = entry.name.toLowerCase();
            if (entry.isDir) {
                if (EXCLUDED_DIRS.has(lower)) continue;
                await collectFiles(rel, depth + 1, maxDepth, bucket);
            } else {
                bucket.push(classifyFile({ name: entry.name, path: rel, size: entry.size }));
            }
        }
    }

    async function collectSubdirFiles(folderName, bucket) {
        let entries;
        try {
            entries = await Workspace.ListDirAsync(folderName);
        } catch {
            return;
        }
        if (!Array.isArray(entries)) return;
        for (const entry of entries) {
            if (!entry || entry.isDir || !entry.name || entry.name.startsWith(".")) continue;
            bucket.push({
                name: entry.name,
                path: `${folderName}/${entry.name}`,
                size: typeof entry.size === "number" ? entry.size : 0,
            });
        }
    }

    function scanWorkspace(directory, force) {
        if (!directory) {
            uiState.files = [];
            uiState.outputs = [];
            uiState.templates = [];
            uiState.scanDir = "";
            changed.Fire();
            return;
        }
        if (!force && uiState.scanDir === directory && (uiState.scanning || uiState.files.length > 0)) {
            return;
        }
        const attempt = ++uiState.scanAttempt;
        uiState.scanDir = directory;
        uiState.scanning = true;
        changed.Fire();

        task.spawn(async () => {
            const evFiles = [];
            const outFiles = [];
            const tplFiles = [];
            await collectFiles("", 0, 2, evFiles);
            for (const dirName of OUTPUT_DIRS) {
                await collectSubdirFiles(dirName, outFiles);
            }
            await collectSubdirFiles("templates", tplFiles);
            if (uiState.scanAttempt !== attempt) return;
            evFiles.sort((a, b) => a.path.localeCompare(b.path));
            outFiles.sort((a, b) => b.name.localeCompare(a.name));
            uiState.files = evFiles;
            uiState.outputs = outFiles;
            uiState.templates = tplFiles;
            uiState.scanning = false;
            changed.Fire();
        });
    }

    async function exportAuditJsonl(directory) {
        const list = store.getAudit(directory);
        if (!list.length) return;
        const meta = store.getCaseMeta(directory);
        const safeCrime = (meta.crimeNo || "case").replace(/[^A-Za-z0-9_-]+/g, "_");
        const content = list.map((item) => JSON.stringify(item)).join("\n") + "\n";
        const ok = await Workspace.SaveFileAsAsync(`audit_${safeCrime}.jsonl`, content);
        if (ok) {
            recordAudit("audit_exported", `${list.length} records`, `audit_${safeCrime}.jsonl`);
            Toast.Show({ message: t(store.getPrefs().lang).exportedToast, tone: "success" });
        }
    }

    function openCaseMetaDialog() {
        const meta = store.getCaseMeta(activeDirectory());
        editors.crimeNo.SetText(meta.crimeNo || "");
        editors.station.SetText(meta.station || "");
        editors.district.SetText(meta.district || "");
        editors.incidentDate.SetText(meta.incidentDate || "");
        editors.officer.SetText(meta.officer || "Investigating Officer");
        editors.lockMins.SetText(String(meta.lockMinutes || 30));
        editors.lockPin.SetText("");
        Dialog.Open("case-meta");
    }

    function lockNow() {
        uiState.locked = true;
        uiState.lockError = "";
        editors.unlockPin.SetText("");
        recordAudit("session_locked", "application screen lock", activeDirectory());
        Dialog.Open("screen-lock");
        changed.Fire();
    }

    const env = {
        Sessions,
        Workspace,
        Composer,
        Layout,
        Dialog,
        Toast,
        store,
        uiState,
        editors,
        changed,
        copy: () => t(store.getPrefs().lang),
        activeDirectory,
        touchActivity,
        recordAudit,
        stagePrompt,
        scanWorkspace,
        exportAuditJsonl,
        openCaseMetaDialog,
        lockNow,
    };

    ctx.BindHotState(
        () => ({ tab: uiState.tab, selectedTemplate: uiState.selectedTemplate }),
        (saved) => {
            if (saved && (saved.tab === "evidence" || saved.tab === "leads" || saved.tab === "outputs")) {
                uiState.tab = saved.tab;
            }
            if (saved && typeof saved.selectedTemplate === "string") {
                uiState.selectedTemplate = saved.selectedTemplate;
            }
        }
    );

    // Watch session changes, file changes, and chat submissions for automatic refresh & audit trail.
    Sessions.RoutedChanged.Connect((session) => {
        touchActivity();
        if (session && session.directory) {
            scanWorkspace(session.directory, false);
        }
        changed.Fire();
    });

    Workspace.FileChanged.Connect(() => {
        const dir = activeDirectory();
        if (dir) scanWorkspace(dir, true);
    });

    Composer.Submitted.Connect((ev) => {
        touchActivity();
        const text = ev && typeof ev.text === "string" ? ev.text.slice(0, 120) : "chat query";
        recordAudit("chat_query", text, activeDirectory());
    });

    Server.OnEvent("session.updated").Connect(() => {
        changed.Fire();
    });

    // Configurable inactivity auto-lock watchdog (FR-1.4, default 30 min when PIN is set).
    task.spawn(async () => {
        while (true) {
            await task.delay(60);
            if (uiState.locked) continue;
            const meta = store.getCaseMeta(activeDirectory());
            if (!meta.pinHash) continue;
            const limitMs = Math.max(1, meta.lockMinutes || 30) * 60 * 1000;
            if (Date.now() - uiState.lastActiveMs >= limitMs) {
                lockNow();
            }
        }
    });

    // Command & keyboard shortcut to toggle the Right Sidebar Cyber Desk.
    ctx.AddCommand({
        id: "toggle",
        title: "Cyber Desk: Toggle right sidebar",
        description: "Open or close the Cybercrime Investigation Desk in the right sidebar",
        keywords: "cyber case evidence cdr ipdr bank legal audit",
        group: "View",
        section: "session",
        bind: "mod+shift+k",
        requiresSession: true,
        run: () => {
            touchActivity();
            Layout.TogglePanel("desk");
        },
    });

    // Single subtle top-bar trigger to open/close the Right Sidebar (always reachable, zero clutter).
    ctx.AddTitlebarItem({
        id: "desk-toggle",
        alwaysInTitlebar: true,
        show: () => {
            const s = Sessions.Routed();
            if (!s) return null;
            const visible = Layout.PanelState("desk", s.id) === "visible";
            return {
                label: t(store.getPrefs().lang).panelTitle,
                icon: "cyber-shield",
                pressed: visible,
                busy: Boolean(s.busy),
            };
        },
        run: () => {
            touchActivity();
            Layout.TogglePanel("desk");
        },
    });

    // Modals (triggered strictly on click).
    ctx.AddDialog({
        id: "case-meta",
        title: "Case Details",
        size: "normal",
        render: (view) => renderCaseMetaDialog(env, view),
    });

    ctx.AddDialog({
        id: "screen-lock",
        title: "Session Locked",
        size: "normal",
        render: (view) => renderLockDialog(env, view),
    });

    // ONE sleek Right-Sidebar Panel (`pane: "side"`), 3 flat top pill tabs, ZERO sub-menus.
    ctx.AddPanel({
        id: "desk",
        title: "Cyber Desk",
        description: "Evidence intake, forensic leads, legal lookup & audit",
        icon: "cyber-shield",
        order: 5,
        width: 396,
        first: true,
        pane: "side",
        mobile: { title: "Cyber Desk", order: 15, kind: "tab", icon: "cyber-shield" },
        render: (view, props) => {
            const session = Sessions.Get(props.sessionId);
            const directory = props.directory || (session && session.directory) || "";
            if (directory && uiState.scanDir !== directory && !uiState.scanning) {
                scanWorkspace(directory, false);
            }
            const prefs = store.getPrefs();
            const copy = t(prefs.lang);
            const meta = store.getCaseMeta(directory);
            const audit = store.getAudit(directory);
            const busyFlag = session && session.busy ? 1 : 0;
            const memoKey = [
                props.sessionId,
                directory,
                prefs.lang,
                prefs.corrWindow,
                uiState.tab,
                uiState.scanning ? 1 : 0,
                uiState.files.length,
                uiState.outputs.length,
                uiState.templates.length,
                uiState.templatesOpen ? 1 : 0,
                uiState.outputsOpen ? 1 : 0,
                uiState.selectedTemplate,
                audit.length,
                meta.crimeNo,
                meta.station,
                meta.district,
                busyFlag,
                changed.Version(),
            ].join("|");

            return view.Memo("cyber-desk", memoKey, () => {
                const ctxData = {
                    copy,
                    lang: prefs.lang,
                    prefs,
                    meta,
                    session,
                    sessionId: props.sessionId,
                    directory,
                    scanning: uiState.scanning,
                    files: uiState.files,
                    outputs: uiState.outputs,
                    templates: uiState.templates,
                    audit,
                    selectedTemplate: uiState.selectedTemplate,
                };

                return ui.col({ w: "full", h: "full", fill: "bg-base", minH: 0 }, [
                    renderHeader(env, view, ctxData),
                    ui.frame(
                        {
                            w: "full",
                            px: 12,
                            py: 8,
                            fill: "bg-base",
                            border: "border-weak",
                            borderSides: "bottom",
                        },
                        [
                            ui.tabs({
                                w: "full",
                                variant: "pill",
                                size: "small",
                                value: uiState.tab,
                                items: [
                                    {
                                        id: "evidence",
                                        label: copy.tabEvidence,
                                        icon: "folder",
                                        badge: uiState.files.length ? String(uiState.files.length) : undefined,
                                    },
                                    {
                                        id: "leads",
                                        label: copy.tabLeads,
                                        icon: "trail-pulse",
                                    },
                                    {
                                        id: "outputs",
                                        label: copy.tabOutputs,
                                        icon: "doc-seal",
                                        badge: uiState.outputs.length ? String(uiState.outputs.length) : undefined,
                                    },
                                ],
                                onChange: view.Handler((ev) => {
                                    const next = ev.value || ev.id;
                                    if (next === "evidence" || next === "leads" || next === "outputs") {
                                        touchActivity();
                                        uiState.tab = next;
                                        changed.Fire();
                                    }
                                }),
                            }),
                        ]
                    ),
                    uiState.tab === "evidence"
                        ? renderEvidenceTab(env, view, ctxData)
                        : uiState.tab === "leads"
                          ? renderLeadsTab(env, view, ctxData)
                          : renderOutputsTab(env, view, ctxData),
                ]);
            });
        },
    });
});
