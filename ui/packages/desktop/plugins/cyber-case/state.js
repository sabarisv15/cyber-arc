// Persistent case metadata, append-only audit trail, file-selection, and lock hash helpers.

function hashPin(raw) {
    // Deterministic pure-JS FNV-1a + salted double-round hex digest (never stores plaintext PIN).
    const input = `cyber-arc::lock::v1::${String(raw || "")}`;
    let h1 = 0x811c9dc5;
    let h2 = 0x9e3779b9;
    for (let i = 0; i < input.length; i++) {
        const c = input.charCodeAt(i);
        h1 ^= c;
        h1 = Math.imul(h1, 0x01000193) >>> 0;
        h2 ^= (c + i * 17) & 0xff;
        h2 = Math.imul(h2, 0x85ebca6b) >>> 0;
    }
    return `${h1.toString(16).padStart(8, "0")}${h2.toString(16).padStart(8, "0")}`;
}

function defaultMeta() {
    return {
        crimeNo: "",
        station: "",
        district: "",
        incidentDate: "",
        officer: "Investigating Officer",
        lockMinutes: 30,
        pinHash: "",
    };
}

function normalizeDir(dir) {
    return String(dir || "").replace(/\\/g, "/").replace(/\/+$/, "") || "__default__";
}

function createStoreHelpers(Store, changed) {
    const metaStore = Store.Value("caseMeta", {});
    const auditStore = Store.Value("caseAudit", {});
    const prefsStore = Store.Value("uiPrefs", { lang: "en", corrWindow: "30" });
    const selectionStore = Store.SessionValue("fileSelection", {});
    const overrideStore = Store.SessionValue("typeOverrides", {});

    function getPrefs() {
        const v = prefsStore.Get();
        return {
            lang: v && v.lang === "ta" ? "ta" : "en",
            corrWindow: v && (v.corrWindow === "15" || v.corrWindow === "30" || v.corrWindow === "60") ? v.corrWindow : "30",
        };
    }

    function setPref(patch) {
        const next = Object.assign({}, getPrefs(), patch);
        prefsStore.Set(next);
        changed.Fire();
    }

    function getCaseMeta(directory) {
        const all = metaStore.Get();
        const key = normalizeDir(directory);
        const saved = all && typeof all === "object" ? all[key] : null;
        return Object.assign(defaultMeta(), saved && typeof saved === "object" ? saved : {});
    }

    function saveCaseMeta(directory, patch) {
        const all = Object.assign({}, metaStore.Get() || {});
        const key = normalizeDir(directory);
        all[key] = Object.assign(getCaseMeta(directory), patch);
        metaStore.Set(all);
        changed.Fire();
    }

    function getAudit(directory) {
        const all = auditStore.Get();
        const key = normalizeDir(directory);
        const list = all && typeof all === "object" && Array.isArray(all[key]) ? all[key] : [];
        return list;
    }

    // Append-only audit trail (FR-13.1, FR-13.2): entries are never edited or deleted.
    function appendAudit(directory, entry) {
        const all = Object.assign({}, auditStore.Get() || {});
        const key = normalizeDir(directory);
        const list = Array.isArray(all[key]) ? all[key].slice() : [];
        const meta = getCaseMeta(directory);
        const record = {
            seq: list.length + 1,
            ts: new Date().toISOString(),
            crimeNo: meta.crimeNo || "",
            officer: meta.officer || "Investigating Officer",
            action: entry.action || "event",
            detail: entry.detail || "",
            model: entry.model || "",
            sourceRef: entry.sourceRef || "",
        };
        list.push(record);
        all[key] = list;
        auditStore.Set(all);
        changed.Fire();
        return record;
    }

    function getSelection(sessionId) {
        const v = selectionStore.Get(sessionId);
        return v && typeof v === "object" ? v : {};
    }

    function setSelection(sessionId, map) {
        selectionStore.Set(sessionId, map);
        changed.Fire();
    }

    function getOverrides(sessionId) {
        const v = overrideStore.Get(sessionId);
        return v && typeof v === "object" ? v : {};
    }

    function setOverride(sessionId, filePath, recordType) {
        const next = Object.assign({}, getOverrides(sessionId));
        next[filePath] = recordType;
        overrideStore.Set(sessionId, next);
        changed.Fire();
    }

    function metaContextSuffix(directory) {
        const m = getCaseMeta(directory);
        const parts = [];
        if (m.crimeNo) parts.push(`Crime No: ${m.crimeNo}`);
        if (m.station) parts.push(`PS: ${m.station}`);
        if (m.district) parts.push(`District: ${m.district}`);
        if (m.incidentDate) parts.push(`Incident Date: ${m.incidentDate}`);
        if (m.officer) parts.push(`IO: ${m.officer}`);
        return parts.length ? `\n[Case Metadata — ${parts.join(" | ")}]` : "";
    }

    return {
        getPrefs,
        setPref,
        getCaseMeta,
        saveCaseMeta,
        getAudit,
        appendAudit,
        getSelection,
        setSelection,
        getOverrides,
        setOverride,
        metaContextSuffix,
    };
}

module.exports = { hashPin, defaultMeta, createStoreHelpers };
