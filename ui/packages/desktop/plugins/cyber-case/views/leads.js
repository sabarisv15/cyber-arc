// Tab 2: Entity Lookup, 4 Punchy Forensic Action Tiles & On-Demand /legal Lookup (FR-8..FR-10).

const ui = require("@opencode/ui");

function actionTile(view, opts) {
    return ui.frame(
        {
            key: opts.key,
            w: "full",
            px: 11,
            py: 10,
            radius: 10,
            fill: "surface-1",
            border: "border-weak",
            hover: "surface-hover",
            press: "surface-press",
            pressScale: 0.975,
            bounce: 0.28,
            raise: true,
            cursor: "pointer",
            layout: true,
            onPress: view.Handler(opts.onPress),
        },
        [
            ui.row({ w: "full", align: "center", gap: 10 }, [
                ui.frame(
                    {
                        w: 32,
                        h: 32,
                        radius: 8,
                        fill: opts.iconFill || "accent-subtle",
                        center: true,
                        shrink: false,
                    },
                    [ui.icon(opts.icon, { size: 17, color: opts.iconColor || "accent" })]
                ),
                ui.col({ grow: 1, shrink: true, minW: 0, gap: 2 }, [
                    ui.text(opts.title, {
                        size: 13,
                        weight: "semibold",
                        color: "text-strong",
                        truncate: true,
                    }),
                    ui.text(opts.subtitle, {
                        size: 11,
                        color: "text-weak",
                        maxLines: 2,
                    }),
                ]),
                ui.icon("chevron-right", { size: 14, color: "icon-weak" }),
            ]),
        ]
    );
}

function renderLeadsTab(env, view, ctxData) {
    const { copy, directory, prefs } = ctxData;
    const suffix = env.store.metaContextSuffix(directory);

    function runEntityProfile() {
        const q = (env.editors.entity.Text() || "").trim();
        if (!q) return;
        env.stagePrompt(copy.promptProfile(q, suffix), "entity_profile", q);
    }

    function runLegalLookup() {
        const q = (env.editors.legal.Text() || "").trim();
        if (!q) return;
        env.stagePrompt(copy.promptLegal(q), "legal_lookup", q);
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
            // Instant 1-line Suspect / Number / Account / IP Lookup (FR-8.1)
            ui.row({ w: "full", gap: 6, align: "center" }, [
                ui.field({
                    grow: 1,
                    editor: env.editors.entity,
                    icon: "magnifying-glass",
                    placeholder: copy.entityPlaceholder,
                    clearable: true,
                    onSubmit: view.Handler(runEntityProfile),
                }),
                ui.button({
                    text: copy.profileBtn,
                    variant: "primary",
                    size: "small",
                    onPress: view.Handler(runEntityProfile),
                }),
            ]),

            // Inline configurable CDR x Bank window selector (FR-8.3)
            ui.row({ w: "full", align: "center", justify: "between", gap: 8 }, [
                ui.text(copy.windowLabel, { size: 11, color: "text-weak", weight: "medium" }),
                ui.segmented({
                    value: prefs.corrWindow,
                    showLabels: true,
                    items: [
                        { value: "15", label: "±15m" },
                        { value: "30", label: "±30m" },
                        { value: "60", label: "±60m" },
                    ],
                    onChange: view.Handler((ev) => {
                        const val = ev.value || ev.id;
                        if (val === "15" || val === "30" || val === "60") {
                            env.store.setPref({ corrWindow: val });
                        }
                    }),
                }),
            ]),

            // 4 Punchy One-Tap Forensic Actions (zero nested sub-menus!)
            actionTile(view, {
                key: "act-corr",
                icon: "trail-pulse",
                iconFill: "accent-subtle",
                iconColor: "accent",
                title: copy.corrTitle,
                subtitle: copy.corrSub,
                onPress: () =>
                    env.stagePrompt(
                        copy.promptCorrelate(prefs.corrWindow, suffix),
                        "correlate_cdr_bank",
                        `window ±${prefs.corrWindow}m`
                    ),
            }),
            actionTile(view, {
                key: "act-patterns",
                icon: "waveform",
                iconFill: "status-warning-bg",
                iconColor: "status-warning",
                title: copy.patternsTitle,
                subtitle: copy.patternsSub,
                onPress: () => env.stagePrompt(copy.promptPatterns(suffix), "pattern_detection", "telecom+bank"),
            }),
            actionTile(view, {
                key: "act-cross",
                icon: "link",
                iconFill: "status-info-bg",
                iconColor: "status-info",
                title: copy.crossCaseTitle,
                subtitle: copy.crossCaseSub,
                onPress: () => env.stagePrompt(copy.promptCrossCase(suffix), "cross_case_check", "multi-case"),
            }),
            actionTile(view, {
                key: "act-next",
                icon: "brain",
                iconFill: "status-success-bg",
                iconColor: "status-success",
                title: copy.whatNextTitle,
                subtitle: copy.whatNextSub,
                onPress: () => env.stagePrompt(copy.promptWhatNext(suffix), "what_next_brief", "next-steps"),
            }),

            ui.divider({ my: 2 }),

            // Strictly On-Demand Offline /legal Lookup (FR-10.1 & FR-10.2)
            ui.frame(
                {
                    w: "full",
                    px: 10,
                    py: 10,
                    radius: 10,
                    fill: "surface-1",
                    border: "border-weak",
                    gap: 8,
                },
                [
                    ui.row({ w: "full", align: "center", justify: "between", gap: 6 }, [
                        ui.row({ align: "center", gap: 6 }, [
                            ui.icon("graduation-cap", { size: 15, color: "accent" }),
                            ui.text(copy.legalHeader, { size: 12, weight: "semibold", color: "text-strong" }),
                        ]),
                        ui.badge({ text: "106 Acts", variant: "subtle", mono: true }),
                    ]),
                    ui.row({ w: "full", gap: 6, align: "center" }, [
                        ui.field({
                            grow: 1,
                            editor: env.editors.legal,
                            placeholder: copy.legalPlaceholder,
                            clearable: true,
                            onSubmit: view.Handler(runLegalLookup),
                        }),
                        ui.button({
                            text: copy.legalBtn,
                            variant: "secondary",
                            size: "small",
                            onPress: view.Handler(runLegalLookup),
                        }),
                    ]),
                    ui.text(copy.legalAdvisory, { size: 10, color: "status-warning" }),
                ]
            ),
        ]
    );
}

module.exports = { renderLeadsTab };
