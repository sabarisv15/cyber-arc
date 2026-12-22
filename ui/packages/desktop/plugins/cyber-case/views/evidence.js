// Tab 1: Read-only Evidence Intake, SHA-256 Scan Gate, Subset Selection & Record-Type Override.

const ui = require("@opencode/ui");
const { nextRecordType, formatSize, badgeVariantForType } = require("../classify");

function renderEvidenceTab(env, view, ctxData) {
    const { copy, sessionId, directory, files, scanning } = ctxData;
    const selection = env.store.getSelection(sessionId);
    const overrides = env.store.getOverrides(sessionId);

    const eligible = files.filter((f) => f.status !== "unsupported");
    const selectedFiles = eligible.filter((f) => selection[f.path] !== false);
    const ocrFiles = selectedFiles.filter((f) => f.needsOcr);
    const pct = eligible.length ? Math.round((selectedFiles.length / eligible.length) * 100) : 0;

    function toggleOne(filePath) {
        const next = Object.assign({}, selection);
        next[filePath] = selection[filePath] === false ? true : false;
        env.store.setSelection(sessionId, next);
    }

    function selectAll(checked) {
        const next = {};
        for (const f of eligible) next[f.path] = checked;
        env.store.setSelection(sessionId, next);
    }

    function formatSelectedList(list) {
        return list
            .map((f) => {
                const kind = overrides[f.path] || f.recordType;
                return `- ${f.path} [${kind}]`;
            })
            .join("\n");
    }

    return ui.col(
        {
            w: "full",
            grow: 1,
            minH: 0,
            gap: 10,
            px: 12,
            py: 10,
            enter: "fade slide-up spring:0.3:0.2",
        },
        [
            // Sleek inline animated readiness strip (no heavy KPI boxes)
            ui.frame(
                {
                    w: "full",
                    px: 10,
                    py: 8,
                    radius: 10,
                    fill: "surface-1",
                    border: "border-weak",
                    layout: true,
                },
                [
                    ui.row({ w: "full", align: "center", justify: "between", gap: 8 }, [
                        ui.row({ align: "center", gap: 10 }, [
                            ui.progressCircle({
                                percentage: pct,
                                size: 28,
                                strokeWidth: 3.2,
                                progress: ocrFiles.length ? "status-warning" : "accent",
                            }),
                            ui.col({ gap: 1 }, [
                                ui.row({ align: "center", gap: 5 }, [
                                    ui.metric({
                                        value: selectedFiles.length,
                                        text: String(selectedFiles.length),
                                        animate: true,
                                        tabular: true,
                                        size: 14,
                                        weight: "semibold",
                                        color: "text-strong",
                                    }),
                                    ui.text(`/ ${files.length} ${copy.filesCount}`, {
                                        size: 12,
                                        color: "text-weak",
                                        tabular: true,
                                    }),
                                ]),
                                ocrFiles.length > 0
                                    ? ui.text(`${ocrFiles.length} ${copy.ocrNeeded}`, {
                                          size: 11,
                                          color: "status-warning",
                                          weight: "medium",
                                      })
                                    : ui.text(copy.offlineBadge, {
                                          size: 10,
                                          mono: true,
                                          color: "text-weaker",
                                      }),
                            ]),
                        ]),
                        ui.row({ align: "center", gap: 4 }, [
                            ui.button({
                                text: copy.selectAll,
                                size: "small",
                                variant: "ghost",
                                disabled: eligible.length === 0,
                                onPress: view.Handler(() => selectAll(true)),
                            }),
                            ui.button({
                                text: copy.selectNone,
                                size: "small",
                                variant: "ghost",
                                disabled: eligible.length === 0,
                                onPress: view.Handler(() => selectAll(false)),
                            }),
                            ui.iconButton({
                                icon: "refresh",
                                size: "small",
                                variant: "ghost",
                                help: copy.refreshFiles,
                                onPress: view.Handler(() => env.scanWorkspace(directory, true)),
                            }),
                        ]),
                    ]),
                ]
            ),

            // Scrollable compact file intake list
            ui.col(
                {
                    w: "full",
                    grow: 1,
                    minH: 0,
                    scrollY: true,
                    gap: 6,
                },
                files.length === 0
                    ? [
                          ui.frame(
                              {
                                  w: "full",
                                  pad: 16,
                                  radius: 10,
                                  fill: "surface-1",
                                  border: "border-weak",
                                  align: "center",
                                  gap: 8,
                              },
                              [
                                  ui.icon("folder", { size: 22, color: "icon-weak" }),
                                  ui.text(copy.emptyFolder, {
                                      size: 12,
                                      color: "text-weak",
                                      textAlign: "center",
                                  }),
                              ]
                          ),
                      ]
                    : files.map((file) => {
                          const kind = overrides[file.path] || file.recordType;
                          const isUnsupported = file.status === "unsupported";
                          const checked = !isUnsupported && selection[file.path] !== false;

                          return ui.frame(
                              {
                                  key: `ev-${file.path}`,
                                  w: "full",
                                  px: 9,
                                  py: 7,
                                  radius: 9,
                                  fill: checked ? "surface-1" : "bg-weak",
                                  border: checked ? "border-base" : "border-weak",
                                  hover: "surface-hover",
                                  layout: true,
                              },
                              [
                                  ui.row({ w: "full", align: "center", gap: 8, minW: 0 }, [
                                      ui.checkbox({
                                          text: "",
                                          checked,
                                          disabled: isUnsupported,
                                          onChange: view.Handler(() => toggleOne(file.path)),
                                      }),
                                      ui.col(
                                          {
                                              grow: 1,
                                              shrink: true,
                                              minW: 0,
                                              gap: 2,
                                              cursor: "pointer",
                                              help: copy.openFileTip,
                                              onPress: view.Handler(() => {
                                                  env.Workspace.OpenFile(sessionId, file.path);
                                              }),
                                          },
                                          [
                                              ui.text(file.name, {
                                                  size: 12,
                                                  weight: "medium",
                                                  color: isUnsupported ? "text-weaker" : "text-strong",
                                                  truncate: true,
                                              }),
                                              ui.row({ align: "center", gap: 6 }, [
                                                  ui.text(formatSize(file.size), {
                                                      size: 10,
                                                      mono: true,
                                                      color: "text-weaker",
                                                  }),
                                                  file.needsOcr
                                                      ? ui.badge({
                                                            text: copy.ocrNeeded,
                                                            variant: "warning",
                                                            mono: true,
                                                        })
                                                      : null,
                                                  isUnsupported
                                                      ? ui.badge({ text: "SKIP", variant: "danger", mono: true })
                                                      : null,
                                              ]),
                                          ]
                                      ),
                                      // 1-tap record type reclassification chip (FR-3.4)
                                      !isUnsupported
                                          ? ui.frame(
                                                {
                                                    radius: 6,
                                                    cursor: "pointer",
                                                    pressScale: 0.94,
                                                    bounce: 0.3,
                                                    help: copy.cycleTypeTip,
                                                    onPress: view.Handler(() => {
                                                        const nextKind = nextRecordType(kind);
                                                        env.store.setOverride(sessionId, file.path, nextKind);
                                                        env.recordAudit("reclassify", `${file.name} -> ${nextKind}`, file.path);
                                                    }),
                                                },
                                                [
                                                    ui.badge({
                                                        text: kind,
                                                        variant: badgeVariantForType(kind),
                                                        mono: true,
                                                    }),
                                                ]
                                            )
                                          : null,
                                  ]),
                              ]
                          );
                      })
            ),

            // Punchy bottom action rail (Human-in-the-loop: Scan first, then Parse Selected)
            ui.col({ w: "full", gap: 6, pt: 4 }, [
                ui.row({ w: "full", gap: 6 }, [
                    ui.button({
                        grow: 1,
                        text: copy.scanHashBtn,
                        icon: "scan-pulse",
                        variant: "secondary",
                        loading: scanning,
                        onPress: view.Handler(() => {
                            const suffix = env.store.metaContextSuffix(directory);
                            env.stagePrompt(copy.promptScan(suffix), "scan_hash", `${files.length} files`);
                        }),
                    }),
                    ui.button({
                        grow: 1,
                        text: copy.parseSelectedBtn,
                        icon: "checklist",
                        variant: "primary",
                        disabled: selectedFiles.length === 0,
                        onPress: view.Handler(() => {
                            if (selectedFiles.length === 0) {
                                env.Toast.Show({ message: copy.noSelectionToast, tone: "warning" });
                                return;
                            }
                            const listText = formatSelectedList(selectedFiles);
                            const suffix = env.store.metaContextSuffix(directory);
                            env.stagePrompt(
                                copy.promptParse(listText, suffix),
                                "parse_confirmed",
                                `${selectedFiles.length} confirmed files`,
                                selectedFiles.map((f) => f.name).join(", ")
                            );
                        }),
                    }),
                ]),
                ocrFiles.length > 0
                    ? ui.button({
                          w: "full",
                          text: `${copy.runOcrBtn} (${ocrFiles.length})`,
                          icon: "eye",
                          variant: "secondary",
                          size: "small",
                          onPress: view.Handler(() => {
                              const listText = formatSelectedList(ocrFiles);
                              const suffix = env.store.metaContextSuffix(directory);
                              env.stagePrompt(
                                  copy.promptOcr(listText, suffix),
                                  "ocr_run",
                                  `${ocrFiles.length} scanned docs`,
                                  ocrFiles.map((f) => f.name).join(", ")
                              );
                          }),
                      })
                    : null,
            ]),
        ]
    );
}

module.exports = { renderEvidenceTab };
