// Bilingual English / Tamil copy and prompt templates for Cyber Desk (FR-7.2, NFR-16).

const COPY = {
    en: {
        panelTitle: "Cyber Desk",
        panelDesc: "Evidence intake, forensic leads, legal lookup & audit",
        offlineBadge: "OFFLINE · RO",
        workingShimmer: "Analyzing case records…",
        scanningShimmer: "Scanning case folder…",
        noCaseSet: "Set Crime No.",
        editCaseTip: "Edit case details & lock timer",
        lockTip: "Lock Cyber-Arc screen",
        tabEvidence: "Evidence",
        tabLeads: "Leads",
        tabOutputs: "Outputs",
        filesCount: "files",
        selectedCount: "selected",
        ocrNeeded: "OCR",
        refreshFiles: "Refresh",
        selectAll: "All",
        selectNone: "None",
        emptyFolder: "Link or open a case folder to inspect evidence files in read-only mode.",
        scanHashBtn: "Scan & SHA-256",
        parseSelectedBtn: "Parse Selected",
        runOcrBtn: "Local OCR",
        cycleTypeTip: "Click to reclassify record type (FR-3.4)",
        openFileTip: "Open file preview",
        entityPlaceholder: "Phone, IMEI, Account, UPI or IP…",
        profileBtn: "Profile",
        windowLabel: "CDR × Bank window",
        corrTitle: "CDR × Bank Correlation",
        corrSub: "Match calls & IPDR IPs against bank transfers",
        patternsTitle: "Pattern & Financial Alerts",
        patternsSub: "Call forwarding, night spikes, rapid pass-through (indicators only)",
        crossCaseTitle: "Cross-Case Link Check",
        crossCaseSub: "Find shared phone, IMEI, account or IP across cases",
        whatNextTitle: "What Next? & Case Brief",
        whatNextSub: "Next investigative steps with row citations + full summary",
        legalHeader: "On-Demand Legal Lookup",
        legalAdvisory: "Advisory · Verify with Legal Cell",
        legalPlaceholder: "e.g. BNS 318, BNSS 35, IT Act 66D, மோசடி…",
        legalBtn: "/legal",
        docReport: "Case Report",
        docReportSub: "PDF · SHA-256 hashes & disclaimer",
        docTelecom: "Telecom Notice",
        docTelecomSub: "DOCX · CAF / CDR / IPDR request",
        docBank: "Bank Freeze Letter",
        docBankSub: "DOCX · Account freeze / KYC",
        docEmail: "Email Draft",
        docEmailSub: "TXT · Draft only, never auto-sent",
        templatesHeading: "Saved Templates",
        noTemplates: "Drop reusable .docx / .txt templates into templates/",
        outputsHeading: "Generated Outputs (Excluded from Scan)",
        noOutputs: "Generated PDFs, DOCX letters & drafts appear here",
        auditHeading: "Append-Only Audit Trail",
        auditExport: "Export JSONL",
        auditEmpty: "No recorded events yet for this case",
        readyToast: "Prompt staged in chat — press Enter to run",
        noSelectionToast: "Select at least one evidence file first",
        exportedToast: "Audit log exported cleanly",
        caseMetaTitle: "Case Details & Lock Policy",
        crimeNoLabel: "Crime No. / FIR",
        stationLabel: "Police Station",
        districtLabel: "District",
        incidentDateLabel: "Incident Date",
        officerLabel: "Investigating Officer",
        lockMinsLabel: "Auto-Lock (minutes, default 30)",
        lockPinLabel: "Screen Lock PIN / Password (optional)",
        saveBtn: "Save Case Details",
        cancelBtn: "Cancel",
        lockTitle: "Cyber-Arc Session Locked",
        lockDesc: "Enter your officer PIN / password to resume this case.",
        lockPlaceholder: "Enter PIN or password…",
        unlockBtn: "Unlock Case",
        wrongPin: "Incorrect PIN or password",
        noPinNote: "No PIN configured yet — set one in Case Details to require password unlock.",
        promptScan: (meta) =>
            `Scan the case folder in read-only mode, compute raw-byte SHA-256 hashes for every file, and display the complete file inventory table (file name, detected record type, size, status: ready / needs OCR / unsupported). Do not parse any file until I confirm.${meta}`,
        promptParse: (files, meta) =>
            `Parse ONLY the following confirmed evidence files using the specified record types, keep source file and row/page provenance for every row, and show the full import summary including any rejected rows with exact reasons:\n${files}${meta}`,
        promptOcr: (files, meta) =>
            `Run local page-by-page Tamil/English OCR on the following scanned documents, store output separately labeled "processed extract (OCR)", record per-page confidence scores, and flag low-confidence fields for review:\n${files}${meta}`,
        promptProfile: (entity, meta) =>
            `Build a complete suspect/entity profile for "${entity}" across all parsed CDR, IPDR, CAF, and bank statement records in this case, plus any cross-case matches. Cite exact source file and row/page for every fact.${meta}`,
        promptCorrelate: (mins, meta) =>
            `Run deterministic cross-record correlation: match CDR calls with bank transactions within a ±${mins}-minute window and match IPDR public/NAT IP addresses against all other case records. Present findings strictly as verifiable indicators with source file and row citations.${meta}`,
        promptPatterns: (meta) =>
            `Run frequency, ranking, telecom pattern, and financial pattern analysis (top contacts, busiest days, nighttime calls, call forwarding, activity spikes, rapid credit-then-debit pass-throughs, and round-amount transfers). Separate direct victim loss from pass-through hops and present all findings strictly as indicators with row citations.${meta}`,
        promptCrossCase: (meta) =>
            `Check for entities common across this case and other cases (phone numbers, IMEIs, bank accounts, names, UPI IDs, IP addresses) and report every link with exact case, source file, and row citations.${meta}`,
        promptWhatNext: (meta) =>
            `Provide a structured summary of all evidence gathered so far and answer "what next?" with concrete next investigative steps. For each step, state the exact finding and source file/row that prompted it.${meta}`,
        promptLegal: (query) => `/legal ${query}`,
        promptDoc: (kind, tpl, meta) => {
            const tplNote = tpl ? ` Use the saved template "${tpl}".` : "";
            if (kind === "report") {
                return `Generate a formal Case Investigation Report (PDF) saved inside output/ (never overwriting previous versions). Include Crime No., source file names and SHA-256 hashes, officer name, timestamp, and the mandatory disclaimer: "This document is a processed extract. Original files are preserved unaltered." Ask me first if any mandatory field is missing.${tplNote}${meta}`;
            }
            if (kind === "telecom") {
                return `Draft an official Telecom Operator Notice (DOCX, saved inside output/) requesting CAF/CDR/IPDR/tower records based on verified leads in this case. Include Crime No., officer name, and timestamp (no source hash block or report disclaimer). Ask me first for any missing mandatory fields.${tplNote}${meta}`;
            }
            if (kind === "bank") {
                return `Draft an official Bank Freeze & KYC / Statement Notice (DOCX, saved inside output/) citing verified suspect accounts and UTR references from this case. Include Crime No., officer name, and timestamp. Ask me first for any missing mandatory fields.${tplNote}${meta}`;
            }
            return `Prepare a plain-text Email Draft (saved inside output/, draft only — never send) for official dispatch summarizing the verified request details, Crime No., officer name, and timestamp. Ask me first for any missing mandatory fields.${tplNote}${meta}`;
        },
    },
    ta: {
        panelTitle: "சைபர் டெஸ்க்",
        panelDesc: "ஆதார பதிவுகள், தடய ஆய்வு, சட்டம் & தணிக்கை",
        offlineBadge: "ஆஃப்லைன் · RO",
        workingShimmer: "வழக்கு ஆவணங்களை ஆய்வு செய்கிறது…",
        scanningShimmer: "வழக்கு கோப்புறையை ஸ்கேன் செய்கிறது…",
        noCaseSet: "வழக்கு எண் சேர்க்க",
        editCaseTip: "வழக்கு விவரம் & பூட்டு நேரம்",
        lockTip: "திரையைப் பூட்டுக",
        tabEvidence: "ஆவணங்கள்",
        tabLeads: "ஆய்வு",
        tabOutputs: "அறிக்கை",
        filesCount: "கோப்புகள்",
        selectedCount: "தேர்வு",
        ocrNeeded: "OCR",
        refreshFiles: "புதுப்பி",
        selectAll: "எல்லாம்",
        selectNone: "நீக்கு",
        emptyFolder: "ஆதாரக் கோப்புகளை read-only முறையில் பார்க்க வழக்கு கோப்புறையைத் திறக்கவும்.",
        scanHashBtn: "ஸ்கேன் & SHA-256",
        parseSelectedBtn: "தேர்வைப் பிரித்தெடு",
        runOcrBtn: "உள்ளூர் OCR",
        cycleTypeTip: "வகை மாற்ற கிளிக் செய்க (FR-3.4)",
        openFileTip: "கோப்பைத் திறக்க",
        entityPlaceholder: "எண், IMEI, வங்கி கணக்கு, UPI, IP…",
        profileBtn: "சுயவிவரம்",
        windowLabel: "CDR × வங்கி இடைவெளி",
        corrTitle: "CDR × வங்கி இணைப்பு",
        corrSub: "அழைப்புகளையும் IPDR-களையும் பணப் பரிமாற்றங்களுடன் இணைக்க",
        patternsTitle: "முறை & பணப் பரிமாற்ற எச்சரிக்கை",
        patternsSub: "கால் பார்வர்டிங், இரவு அழைப்பு, உடனடி பண மாற்றம் (குறியீடுகள் மட்டும்)",
        crossCaseTitle: "பிற வழக்கு இணைப்பு",
        crossCaseSub: "பிற வழக்குகளில் பொதுவான எண், IMEI, கணக்கு, IP தேடல்",
        whatNextTitle: "அடுத்து என்ன? & சுருக்கம்",
        whatNextSub: "ஆதார வரி மேற்கோளுடன் அடுத்தகட்ட விசாரணை வழிகாட்டி",
        legalHeader: "கேட்டால் மட்டும் சட்டத் தேடல்",
        legalAdvisory: "ஆலோசனை · சட்டப் பிரிவு சரிபார்ப்பு அவசியம்",
        legalPlaceholder: "எ.கா. BNS 318, IT Act 66D, மோசடி…",
        legalBtn: "/legal",
        docReport: "வழக்கு அறிக்கை",
        docReportSub: "PDF · SHA-256 & கட்டாய அறிவிப்பு",
        docTelecom: "டெலிகாம் நோட்டீஸ்",
        docTelecomSub: "DOCX · CAF / CDR / IPDR கோரிக்கை",
        docBank: "வங்கி முடக்கக் கடிதம்",
        docBankSub: "DOCX · கணக்கு முடக்கம் / KYC",
        docEmail: "மின்னஞ்சல் வரைவு",
        docEmailSub: "TXT · வரைவு மட்டும், அனுப்பாது",
        templatesHeading: "சேமித்த மாதிரிகள்",
        noTemplates: "templates/ கோப்புறையில் .docx / .txt மாதிரிகளை வைக்கவும்",
        outputsHeading: "உருவாக்கிய ஆவணங்கள் (ஸ்கேனில் சேராது)",
        noOutputs: "உருவாக்கிய PDF, DOCX, வரைவுகள் இங்கு தோன்றும்",
        auditHeading: "மாற்ற முடியாத தணிக்கைப் பதிவு",
        auditExport: "JSONL ஏற்றுமதி",
        auditEmpty: "இந்த வழக்கில் இன்னும் பதிவுகள் இல்லை",
        readyToast: "கேள்வி சாட்டில் தயார் — இயக்க Enter அழுத்தவும்",
        noSelectionToast: "குறைந்தது ஒரு கோப்பையாவது தேர்வு செய்யவும்",
        exportedToast: "தணிக்கைப் பதிவு ஏற்றுமதி செய்யப்பட்டது",
        caseMetaTitle: "வழக்கு விவரம் & பூட்டு அமைப்பு",
        crimeNoLabel: "குற்ற எண் / FIR",
        stationLabel: "காவல் நிலையம்",
        districtLabel: "மாவட்டம்",
        incidentDateLabel: "சம்பவத் தேதி",
        officerLabel: "விசாரணை அதிகாரி",
        lockMinsLabel: "தானியங்கி பூட்டு (நிமிடங்கள், இயல்பு 30)",
        lockPinLabel: "திரை பூட்டு PIN / கடவுச்சொல்",
        saveBtn: "விவரம் சேமி",
        cancelBtn: "ரத்து",
        lockTitle: "Cyber-Arc திரை பூட்டப்பட்டது",
        lockDesc: "வழக்கைத் தொடர உங்கள் PIN / கடவுச்சொல்லை உள்ளிடவும்.",
        lockPlaceholder: "PIN அல்லது கடவுச்சொல்…",
        unlockBtn: "திறக்க",
        wrongPin: "தவறான PIN அல்லது கடவுச்சொல்",
        noPinNote: "PIN அமைக்கப்படவில்லை — வழக்கு விவரத்தில் PIN அமைக்கலாம்.",
        promptScan: (meta) =>
            `இந்த வழக்கு கோப்புறையை read-only முறையில் ஸ்கேன் செய்து, ஒவ்வொரு கோப்பிற்கும் SHA-256 ஹாஷ் கணக்கிட்டு, முழு கோப்புப் பட்டியலை (பெயர், வகை, அளவு, நிலை: ready / needs OCR / unsupported) காட்டுங்கள். என் ஒப்புதல் இல்லாமல் எந்த கோப்பையும் parse செய்ய வேண்டாம்.${meta}`,
        promptParse: (files, meta) =>
            `கீழே நான் உறுதிப்படுத்திய கோப்புகளை மட்டும் குறிப்பிடப்பட்ட வகைப்படி parse செய்து, ஒவ்வொரு வரிக்கும் மூல கோப்பு மற்றும் வரி/பக்க எண்ணை இணைத்து, நிராகரிக்கப்பட்ட வரிகள் மற்றும் காரணங்களுடன் முழு இறக்குமதி சுருக்கத்தைக் காட்டுங்கள்:\n${files}${meta}`,
        promptOcr: (files, meta) =>
            `கீழ்க்கண்ட ஸ்கேன் ஆவணங்களுக்கு உள்ளூர் தமிழ்/ஆங்கில OCR இயக்கி, "processed extract (OCR)" எனத் தனித்தனியாக சேமித்து, ஒவ்வொரு பக்கத்தின் நம்பிக்கை மதிப்பெண் மற்றும் குறைந்த நம்பிக்கை புலங்களைக் காட்டுங்கள்:\n${files}${meta}`,
        promptProfile: (entity, meta) =>
            `"${entity}" தொடர்பான அனைத்து CDR, IPDR, CAF, வங்கி பதிவுகள் மற்றும் பிற வழக்கு இணைப்புகளைத் தொகுத்து மூல கோப்பு/வரி மேற்கோளுடன் முழு சுயவிவரம் தாருங்கள்.${meta}`,
        promptCorrelate: (mins, meta) =>
            `±${mins} நிமிட இடைவெளியில் CDR அழைப்புகளையும் வங்கி பரிமாற்றங்களையும் இணைத்து, IPDR IP முகவரிகளை பிற பதிவுகளுடன் ஒப்பிட்டு, மூல கோப்பு மற்றும் வரி மேற்கோளுடன் சரிபார்க்க வேண்டிய குறியீடுகளாகக் காட்டுங்கள்.${meta}`,
        promptPatterns: (meta) =>
            `அதிக தொடர்புகள், இரவு அழைப்புகள், கால் பார்வர்டிங், திடீர் செயல்பாட்டு உயர்வு, உடனடி பண மாற்றம் (rapid credit-to-debit) மற்றும் முழுத் தொகை பரிமாற்றங்களை ஆய்வு செய்து, நேரடி இழப்பையும் இடைநிலை மாற்றங்களையும் பிரித்து குறியீடுகளாகக் காட்டுங்கள்.${meta}`,
        promptCrossCase: (meta) =>
            `இந்த வழக்கிற்கும் பிற வழக்குகளுக்கும் இடையே பொதுவான தொலைபேசி எண், IMEI, வங்கி கணக்கு, பெயர், UPI, IP இணைப்புகளை வழக்கு மற்றும் மூல வரி மேற்கோளுடன் காட்டுங்கள்.${meta}`,
        promptWhatNext: (meta) =>
            `இதுவரை திரட்டிய ஆதாரங்களைச் சுருக்கமாகத் தொகுத்து, "அடுத்து என்ன?" என்பதற்கான அடுத்தகட்ட விசாரணை நடவடிக்கைகளை ஒவ்வொரு நடவடிக்கையையும் தூண்டிய ஆதார வரி மேற்கோளுடன் தாருங்கள்.${meta}`,
        promptLegal: (query) => `/legal ${query}`,
        promptDoc: (kind, tpl, meta) => {
            const tplNote = tpl ? ` சேமித்த மாதிரி "${tpl}" பயன்படுத்தவும்.` : "";
            if (kind === "report") {
                return `output/ கோப்புறையில் முழுமையான வழக்கு விசாரணை அறிக்கை (PDF) உருவாக்குங்கள் (முந்தைய பதிப்பை அழிக்காமல்). குற்ற எண், மூல கோப்பு பெயர்கள், SHA-256 ஹாஷ்கள், அதிகாரி பெயர், நேரம் மற்றும் "This document is a processed extract. Original files are preserved unaltered." அறிவிப்பைச் சேர்க்கவும். கட்டாய தகவல் இல்லையெனில் முதலில் கேட்கவும்.${tplNote}${meta}`;
            }
            if (kind === "telecom") {
                return `இந்த வழக்கின் உறுதிப்படுத்தப்பட்ட தடயங்களின் அடிப்படையில் டெலிகாம் நிறுவனத்திற்கான அதிகாரப்பூர்வ CAF/CDR/IPDR கோரிக்கை நோட்டீஸ் (DOCX, output/ கோப்புறையில்) உருவாக்குங்கள். கட்டாய விவரங்கள் இல்லையெனில் முதலில் கேட்கவும்.${tplNote}${meta}`;
            }
            if (kind === "bank") {
                return `உறுதிப்படுத்தப்பட்ட சந்தேக கணக்குகள் மற்றும் UTR எண்களைக் குறிப்பிட்டு வங்கிக்கான கணக்கு முடக்கம் / KYC நோட்டீஸ் (DOCX, output/ கோப்புறையில்) உருவாக்குங்கள். கட்டாய விவரங்கள் இல்லையெனில் முதலில் கேட்கவும்.${tplNote}${meta}`;
            }
            return `அதிகாரப்பூர்வ அனுப்புதலுக்கான மின்னஞ்சல் வரைவு (plain text, output/ கோப்புறையில், வரைவு மட்டும் — அனுப்ப வேண்டாம்) தயாரிக்கவும். கட்டாய விவரங்கள் இல்லையெனில் முதலில் கேட்கவும்.${tplNote}${meta}`;
        },
    },
};

function t(lang) {
    return lang === "ta" ? COPY.ta : COPY.en;
}

module.exports = { COPY, t };
