// Clean modal dialogs for Case Metadata (FR-2.1) and Inactivity / Manual Screen Lock (FR-1.4).

const ui = require("@opencode/ui");
const { hashPin } = require("../state");

function renderCaseMetaDialog(env, view) {
    const copy = env.copy();
    return ui.col({ w: "full", pad: 16, gap: 12 }, [
        ui.dialogHeader({
            title: copy.caseMetaTitle,
            badge: "FR-2.1",
        }),
        ui.col({ w: "full", gap: 8 }, [
            ui.col({ w: "full", gap: 3 }, [
                ui.text(copy.crimeNoLabel, { size: 11, color: "text-weak", weight: "medium" }),
                ui.field({ editor: env.editors.crimeNo, placeholder: "e.g. Cr.No. 512/2026" }),
            ]),
            ui.row({ w: "full", gap: 8 }, [
                ui.col({ grow: 1, gap: 3 }, [
                    ui.text(copy.stationLabel, { size: 11, color: "text-weak", weight: "medium" }),
                    ui.field({ editor: env.editors.station, placeholder: "e.g. CCB Chennai" }),
                ]),
                ui.col({ grow: 1, gap: 3 }, [
                    ui.text(copy.districtLabel, { size: 11, color: "text-weak", weight: "medium" }),
                    ui.field({ editor: env.editors.district, placeholder: "e.g. Chennai" }),
                ]),
            ]),
            ui.row({ w: "full", gap: 8 }, [
                ui.col({ grow: 1, gap: 3 }, [
                    ui.text(copy.incidentDateLabel, { size: 11, color: "text-weak", weight: "medium" }),
                    ui.field({ editor: env.editors.incidentDate, placeholder: "YYYY-MM-DD" }),
                ]),
                ui.col({ grow: 1, gap: 3 }, [
                    ui.text(copy.officerLabel, { size: 11, color: "text-weak", weight: "medium" }),
                    ui.field({ editor: env.editors.officer, placeholder: "Inspector / SI Name" }),
                ]),
            ]),
            ui.row({ w: "full", gap: 8 }, [
                ui.col({ grow: 1, gap: 3 }, [
                    ui.text(copy.lockMinsLabel, { size: 11, color: "text-weak", weight: "medium" }),
                    ui.field({ editor: env.editors.lockMins, placeholder: "30" }),
                ]),
                ui.col({ grow: 1, gap: 3 }, [
                    ui.text(copy.lockPinLabel, { size: 11, color: "text-weak", weight: "medium" }),
                    ui.field({ editor: env.editors.lockPin, secure: true, placeholder: "Leave blank to keep" }),
                ]),
            ]),
        ]),
        ui.row({ w: "full", justify: "end", gap: 8, pt: 4 }, [
            ui.button({
                text: copy.cancelBtn,
                variant: "ghost",
                onPress: view.Handler(() => env.Dialog.Close("case-meta")),
            }),
            ui.button({
                text: copy.saveBtn,
                variant: "primary",
                onPress: view.Handler(() => {
                    const dir = env.activeDirectory();
                    const minsRaw = parseInt((env.editors.lockMins.Text() || "30").trim(), 10);
                    const lockMinutes = Number.isFinite(minsRaw) && minsRaw >= 1 && minsRaw <= 240 ? minsRaw : 30;
                    const patch = {
                        crimeNo: (env.editors.crimeNo.Text() || "").trim(),
                        station: (env.editors.station.Text() || "").trim(),
                        district: (env.editors.district.Text() || "").trim(),
                        incidentDate: (env.editors.incidentDate.Text() || "").trim(),
                        officer: (env.editors.officer.Text() || "").trim() || "Investigating Officer",
                        lockMinutes,
                    };
                    const newPin = (env.editors.lockPin.Text() || "").trim();
                    if (newPin) {
                        patch.pinHash = hashPin(newPin);
                        env.editors.lockPin.SetText("");
                    }
                    env.store.saveCaseMeta(dir, patch);
                    env.recordAudit("case_meta_updated", patch.crimeNo || "metadata saved", dir);
                    env.Dialog.Close("case-meta");
                }),
            }),
        ]),
    ]);
}

function renderLockDialog(env, view) {
    const copy = env.copy();
    const meta = env.store.getCaseMeta(env.activeDirectory());
    const hasPin = Boolean(meta.pinHash);

    function tryUnlock() {
        const entered = (env.editors.unlockPin.Text() || "").trim();
        if (hasPin && hashPin(entered) !== meta.pinHash) {
            env.uiState.lockError = copy.wrongPin;
            env.changed.Fire();
            return;
        }
        env.uiState.locked = false;
        env.uiState.lockError = "";
        env.editors.unlockPin.SetText("");
        env.touchActivity();
        env.recordAudit("session_unlocked", meta.crimeNo || "active case", env.activeDirectory());
        env.Dialog.Close("screen-lock");
        env.changed.Fire();
    }

    return ui.col({ w: "full", pad: 18, gap: 12, align: "center" }, [
        ui.frame(
            {
                w: 44,
                h: 44,
                radius: 12,
                fill: "accent-subtle",
                center: true,
            },
            [ui.icon("cyber-shield", { size: 26, color: "accent" })]
        ),
        ui.text(copy.lockTitle, { size: 15, weight: "semibold", color: "text-strong" }),
        ui.text(hasPin ? copy.lockDesc : copy.noPinNote, {
            size: 12,
            color: "text-weak",
            textAlign: "center",
        }),
        hasPin
            ? ui.field({
                  w: "full",
                  editor: env.editors.unlockPin,
                  secure: true,
                  placeholder: copy.lockPlaceholder,
                  invalid: Boolean(env.uiState.lockError),
                  onSubmit: view.Handler(tryUnlock),
              })
            : null,
        env.uiState.lockError
            ? ui.text(env.uiState.lockError, { size: 11, color: "status-danger-strong" })
            : null,
        ui.button({
            w: "full",
            text: copy.unlockBtn,
            icon: "lock",
            variant: "primary",
            onPress: view.Handler(tryUnlock),
        }),
    ]);
}

module.exports = { renderCaseMetaDialog, renderLockDialog };
