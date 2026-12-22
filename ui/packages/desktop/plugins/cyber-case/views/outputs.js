// Tab 3: Document Generation (PDF/DOCX/TXT), Saved Templates, Excluded Output List & Append-Only Audit Trail.

const ui = require("@opencode/ui");
const { formatSize } = require("../classify");

function docCard(view, opts) {
    return ui.frame(
        {
            key: opts.key,
            w: "full",
            px: 10,
            py: 9,
            radius: 10,
            fill: "surface-1",
            border: "border-weak",
            hover: "surface-hover",
            press: "surface-press",
            pressScale: 0.975,
            bounce: 0.28,
            raise: true,
            cursor: "pointer",
            onPress: view.Handler(opts.onPress),
        },
        [
            ui.row({ w: "full", align: "center", gap: 9 }, [
                ui.frame(
                    {
                        w: 28,
                        h: 28,
                        radius: 7,
                        fill: opts.fill || "accent-subtle",
                        center: true,
                        shrink: false,
                    },
                    [ui.icon(opts.icon, { size: 15, color: opts.color || "accent" })]
                ),
                ui.col({ grow: 1, shrink: true, minW: 0, gap: 1 }, [
                    ui.text(opts.title, { size: 12, weight: "semibold", color: "text-strong", truncate: true }),
                    ui.text(opts.sub, { size: 10, color: "text-weak", truncate: true }),
                ]),
                ui.badge({ text: opts.ext, variant: "subtle", mono: true }),
            ]),
        ]
    );
}

function renderOutputsTab(env, view, ctxData) {
    const { copy, sessionId, directory, outputs, templates, audit, selectedTemplate } = ctxData;
    const suffix = env.store.metaContextSuffix(directory);
    const recentAudit = audit.slice(-8).reverse();

    function triggerDoc(kind, label) {
        env.stagePrompt(
            copy.promptDoc(kind, selectedTemplate || "", suffix),
            `generate_${kind}`,
            selectedTemplate ? `${label} (tpl: ${selectedTemplate})` : label
        );
    }

    return ui.col(
        {
            w: "full",
            grow: 1,
            minH: 0,
            scrollY: true,
            gap: 10,
            px: 12,
            py: 10,
            enter: "fade slide-up spring:0.3:0.2",
        },
        [
            // 4 One-Tap Document Generators (FR-12.1..12.5)
            ui.col({ w: "full", gap: 6 }, [
                docCard(view, {
                    key: "doc-report",
                    icon: "doc-seal",
                    fill: "accent-subtle",
                    color: "accent",
                    title: copy.docReport,
                    sub: copy.docReportSub,
                    ext: "PDF",
                    onPress: () => triggerDoc("report", "Case Report PDF"),
                }),
                docCard(view, {
                    key: "doc-telecom",
                    icon: "file-document",
                    fill: "status-info-bg",
                    color: "status-info",
                    title: copy.docTelecom,
                    sub: copy.docTelecomSub,
                    ext: "DOCX",
                    onPress: () => triggerDoc("telecom", "Telecom Notice DOCX"),
                }),
                docCard(view, {
                    key: "doc-bank",
                    icon: "shield",
                    fill: "status-warning-bg",
                    color: "status-warning",
                    title: copy.docBank,
                    sub: copy.docBankSub,
                    ext: "DOCX",
                    onPress: () => triggerDoc("bank", "Bank Freeze DOCX"),
                }),
                docCard(view, {
                    key: "doc-email",
                    icon: "comment",
                    fill: "status-success-bg",
                    color: "status-success",
                    title: copy.docEmail,
                    sub: copy.docEmailSub,
                    ext: "TXT",
                    onPress: () => triggerDoc("email", "Email Draft TXT"),
                }),
            ]),

            // Saved Templates Selector (FR-12.2)
            ui.collapsible(
                {
                    title: copy.templatesHeading,
                    icon: "folder",
                    badge: String(templates.length),
                    open: env.uiState.templatesOpen,
                    size: "small",
                    onToggle: view.Handler((ev) => {
                        env.uiState.templatesOpen = Boolean(ev.open);
                        env.changed.Fire();
                    }),
                },
                [
                    templates.length === 0
                        ? ui.text(copy.noTemplates, { size: 11, color: "text-weaker", px: 4, py: 4 })
                        : ui.col(
                              { w: "full", gap: 4, pt: 4 },
                              templates.map((tpl) => {
                                  const active = selectedTemplate === tpl.path;
                                  return ui.frame(
                                      {
                                          key: `tpl-${tpl.path}`,
                                          w: "full",
                                          px: 8,
                                          py: 6,
                                          radius: 7,
                                          fill: active ? "surface-selected" : "surface-1",
                                          border: active ? "accent" : "border-weak",
                                          cursor: "pointer",
                                          onPress: view.Handler(() => {
                                              env.uiState.selectedTemplate = active ? "" : tpl.path;
                                              env.changed.Fire();
                                          }),
                                      },
                                      [
                                          ui.row({ w: "full", align: "center", justify: "between", gap: 6 }, [
                                              ui.text(tpl.name, { size: 11, color: "text-strong", truncate: true }),
                                              active ? ui.icon("check-small", { size: 13, color: "accent" }) : null,
                                          ]),
                                      ]
                                  );
                              })
                          ),
                ]
            ),

            // Separated Generated Outputs List (FR-4.4 & FR-12.6)
            ui.collapsible(
                {
                    title: copy.outputsHeading,
                    icon: "file-document",
                    badge: String(outputs.length),
                    open: env.uiState.outputsOpen,
                    size: "small",
                    onToggle: view.Handler((ev) => {
                        env.uiState.outputsOpen = Boolean(ev.open);
                        env.changed.Fire();
                    }),
                },
                [
                    outputs.length === 0
                        ? ui.text(copy.noOutputs, { size: 11, color: "text-weaker", px: 4, py: 4 })
                        : ui.col(
                              { w: "full", gap: 4, pt: 4 },
                              outputs.map((doc) =>
                                  ui.frame(
                                      {
                                          key: `out-${doc.path}`,
                                          w: "full",
                                          px: 8,
                                          py: 6,
                                          radius: 7,
                                          fill: "surface-1",
                                          border: "border-weak",
                                          hover: "surface-hover",
                                          cursor: "pointer",
                                          onPress: view.Handler(() => env.Workspace.OpenFile(sessionId, doc.path)),
                                      },
                                      [
                                          ui.row({ w: "full", align: "center", justify: "between", gap: 6 }, [
                                              ui.text(doc.name, { size: 11, color: "text-strong", truncate: true }),
                                              ui.text(formatSize(doc.size), { size: 10, mono: true, color: "text-weaker" }),
                                          ]),
                                      ]
                                  )
                              )
                          ),
                ]
            ),

            ui.divider({ my: 2 }),

            // Append-Only Audit Trail Strip (FR-13.1..13.3, FR-15.9 — zero edit/delete controls)
            ui.frame(
                {
                    w: "full",
                    px: 10,
                    py: 9,
                    radius: 10,
                    fill: "surface-1",
                    border: "border-weak",
                    gap: 8,
                },
                [
                    ui.row({ w: "full", align: "center", justify: "between", gap: 6 }, [
                        ui.row({ align: "center", gap: 6 }, [
                            ui.icon("lock", { size: 14, color: "status-success" }),
                            ui.text(copy.auditHeading, { size: 12, weight: "semibold", color: "text-strong" }),
                            ui.metric({
                                value: audit.length,
                                text: String(audit.length),
                                animate: true,
                                tabular: true,
                                size: 11,
                                weight: "semibold",
                                color: "accent",
                            }),
                        ]),
                        ui.button({
                            text: copy.auditExport,
                            icon: "download",
                            size: "small",
                            variant: "secondary",
                            disabled: audit.length === 0,
                            onPress: view.Handler(async () => {
                                await env.exportAuditJsonl(directory);
                            }),
                        }),
                    ]),
                    recentAudit.length === 0
                        ? ui.text(copy.auditEmpty, { size: 11, color: "text-weaker" })
                        : ui.col(
                              { w: "full", gap: 4 },
                              recentAudit.map((row) =>
                                  ui.row({ key: `aud-${row.seq}`, w: "full", align: "center", justify: "between", gap: 6 }, [
                                      ui.row({ align: "center", gap: 5, grow: 1, shrink: true, minW: 0 }, [
                                          ui.badge({ text: `#${row.seq}`, variant: "neutral", mono: true }),
                                          ui.text(`${row.action}${row.detail ? `: ${row.detail}` : ""}`, {
                                              size: 11,
                                              color: "text-base",
                                              truncate: true,
                                          }),
                                      ]),
                                      ui.text((row.ts || "").slice(11, 19), {
                                          size: 10,
                                          mono: true,
                                          color: "text-weaker",
                                      }),
                                  ])
                              )
                          ),
                ]
            ),
        ]
    );
}

module.exports = { renderOutputsTab };
