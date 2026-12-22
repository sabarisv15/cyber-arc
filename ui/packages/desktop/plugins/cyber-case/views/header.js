// Compact animated Case Pulse Header (always visible at top of Right Sidebar, zero dashboard bloat).

const ui = require("@opencode/ui");

function renderHeader(env, view, ctxData) {
    const { copy, lang, meta, session, scanning } = ctxData;
    const busy = Boolean(session && session.busy);
    const title = meta.crimeNo ? meta.crimeNo : copy.noCaseSet;
    const sub = [meta.station, meta.district].filter(Boolean).join(" · ");

    return ui.frame(
        {
            w: "full",
            px: 12,
            py: 10,
            fill: "surface-1",
            border: "border-weak",
            borderSides: "bottom",
            gap: 8,
            layout: true,
        },
        [
            ui.row({ w: "full", align: "center", justify: "between", gap: 8 }, [
                ui.frame(
                    {
                        grow: 1,
                        shrink: true,
                        minW: 0,
                        px: 6,
                        py: 4,
                        radius: 8,
                        hover: "surface-hover",
                        press: "surface-press",
                        pressScale: 0.98,
                        bounce: 0.25,
                        cursor: "pointer",
                        help: copy.editCaseTip,
                        onPress: view.Handler(() => env.openCaseMetaDialog()),
                    },
                    [
                        ui.row({ align: "center", gap: 8, minW: 0 }, [
                            ui.frame(
                                {
                                    w: 28,
                                    h: 28,
                                    radius: 8,
                                    fill: "accent-subtle",
                                    center: true,
                                    shrink: false,
                                },
                                [ui.icon("cyber-shield", { size: 17, color: "accent" })]
                            ),
                            ui.col({ grow: 1, shrink: true, minW: 0, gap: 1 }, [
                                ui.row({ align: "center", gap: 6, minW: 0 }, [
                                    ui.text(title, {
                                        size: 13,
                                        weight: "semibold",
                                        color: meta.crimeNo ? "text-strong" : "text-interactive",
                                        truncate: true,
                                    }),
                                    ui.icon("edit-small-2", { size: 11, color: "icon-weak" }),
                                ]),
                                ui.row({ align: "center", gap: 5, minW: 0 }, [
                                    ui.box({
                                        w: 6,
                                        h: 6,
                                        radius: 99,
                                        fill: "status-success",
                                        loop: "blink:2.2:0.35",
                                        shrink: false,
                                    }),
                                    ui.text(sub ? `${sub} · RO` : copy.offlineBadge, {
                                        size: 10,
                                        weight: "medium",
                                        mono: !sub,
                                        color: "text-weak",
                                        truncate: true,
                                    }),
                                ]),
                            ]),
                        ]),
                    ]
                ),
                ui.row({ align: "center", gap: 4, shrink: false }, [
                    ui.button({
                        text: lang === "ta" ? "EN" : "தமிழ்",
                        size: "small",
                        variant: "secondary",
                        onPress: view.Handler(() => {
                            env.store.setPref({ lang: lang === "ta" ? "en" : "ta" });
                        }),
                    }),
                    ui.iconButton({
                        icon: "lock",
                        size: "small",
                        variant: "ghost",
                        help: copy.lockTip,
                        onPress: view.Handler(() => env.lockNow()),
                    }),
                ]),
            ]),
            busy || scanning
                ? ui.col({ w: "full", gap: 4, enter: "fade slide-up spring:0.28:0.2" }, [
                      ui.progressBar({
                          w: "full",
                          height: 3,
                          indeterminate: true,
                          tone: scanning ? "success" : "accent",
                      }),
                      ui.shimmer(scanning ? copy.scanningShimmer : copy.workingShimmer, {
                          size: 11,
                          color: "text-weak",
                      }),
                  ])
                : null,
        ]
    );
}

module.exports = { renderHeader };
