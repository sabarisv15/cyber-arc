// Deterministic evidence file classifier & output-folder filter (FR-3.1..3.5, FR-12.6).

const RECORD_TYPES = ["CDR", "IPDR", "CAF", "Bank", "Chat/Email", "Other"];

const EXCLUDED_DIRS = new Set([
    "output",
    "outputs",
    "reports",
    "generated",
    "templates",
    ".git",
    ".opencode",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
]);

const OUTPUT_DIRS = new Set(["output", "outputs", "reports", "generated"]);

const SUPPORTED_EXTS = new Set([
    "csv", "tsv", "xlsx", "xls", "ods",
    "pdf", "txt", "json", "eml", "docx", "doc", "pptx", "ppt", "md",
    "png", "jpg", "jpeg", "tif", "tiff", "webp", "zip",
]);

const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "tif", "tiff", "webp"]);

function extOf(name) {
    const i = name.lastIndexOf(".");
    return i >= 0 ? name.slice(i + 1).toLowerCase() : "";
}

function classifyFile(entry) {
    const name = entry.name || "";
    const lower = name.toLowerCase();
    const ext = extOf(name);
    const size = typeof entry.size === "number" ? entry.size : 0;

    if (!SUPPORTED_EXTS.has(ext)) {
        return {
            path: entry.path || name,
            name,
            ext,
            size,
            recordType: "Other",
            status: "unsupported",
            needsOcr: false,
        };
    }

    let recordType = "Other";
    if (/(^|[_\-\s])(cdr|call[_\-\s]?detail|tower|bts)/.test(lower)) {
        recordType = "CDR";
    } else if (/(^|[_\-\s])(ipdr|nat[_\-\s]?log|ip[_\-\s]?log|isp)/.test(lower)) {
        recordType = "IPDR";
    } else if (/(^|[_\-\s])(caf|subscriber|kyc|sim)/.test(lower)) {
        recordType = "CAF";
    } else if (/(bank|stmt|statement|ledger|utr|upi|ncrp|1930|trail|money|passbook|ifsc|txn)/.test(lower)) {
        recordType = "Bank";
    } else if (ext === "eml" || /(whatsapp|telegram|chat|sms|mail|phish)/.test(lower)) {
        recordType = "Chat/Email";
    }

    const likelyScan =
        IMAGE_EXTS.has(ext) ||
        (ext === "pdf" && /(scan|scanned|photo|field[_\-\s]?note|handwritten|fir|copy|tamil)/.test(lower));

    return {
        path: entry.path || name,
        name,
        ext,
        size,
        recordType,
        status: likelyScan ? "ocr" : "ready",
        needsOcr: likelyScan,
    };
}

function nextRecordType(current) {
    const idx = RECORD_TYPES.indexOf(current);
    return RECORD_TYPES[(idx + 1) % RECORD_TYPES.length];
}

function formatSize(bytes) {
    if (!bytes || bytes <= 0) return "—";
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function badgeVariantForType(type) {
    if (type === "CDR") return "accent";
    if (type === "Bank") return "success";
    if (type === "IPDR") return "warning";
    if (type === "CAF") return "subtle";
    return "neutral";
}

module.exports = {
    RECORD_TYPES,
    EXCLUDED_DIRS,
    OUTPUT_DIRS,
    classifyFile,
    nextRecordType,
    formatSize,
    badgeVariantForType,
};
