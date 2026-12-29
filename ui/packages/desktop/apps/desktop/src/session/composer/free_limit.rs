//! Cloud free-limit upsell panel — removed in offline-first ArcNave.

#[cfg(all(target_arch = "wasm32", rune_wasm_split))]
mod split;

use opencode_kernel::{Feature, KernelBuilder, Slot};
use opencode_kit::servers::ServerKey;
use opencode_ui::palette::Pal;
use rune::{El, el};
use serde_json::Value;

use crate::App;

const MAX_RETRY_AFTER_MS: i64 = 45 * 86_400_000;

pub(crate) static FREE_LIMIT: Slot<FreeLimit> = Slot::new();

#[derive(Debug, Default)]
pub struct FreeLimit;

impl FreeLimit {
    #[cfg(all(target_arch = "wasm32", rune_wasm_split))]
    pub(crate) fn any(&self) -> bool {
        false
    }
}

pub fn limit_reset_at(created_ms: i64, retry_after_ms: Option<i64>) -> Option<i64> {
    let delay = retry_after_ms?;
    if created_ms <= 0 || !(0..=MAX_RETRY_AFTER_MS).contains(&delay) {
        return None;
    }
    created_ms.checked_add(delay)
}

pub(crate) fn on_step_failed(_s: &mut App, _data: &Value) -> bool {
    false
}

pub(crate) fn on_send(_s: &mut App) {}

pub(crate) fn forget_server(_app: &mut App, _server: &ServerKey) {}

pub(crate) fn shown(_s: &App) -> bool {
    false
}

pub(crate) fn panel(_p: &Pal) -> El {
    el()
}

pub(crate) fn panel_ready(_p: &Pal) -> El {
    el()
}

pub struct FreeLimitFeature;

impl Feature<App> for FreeLimitFeature {
    fn id(&self) -> &'static str {
        "feature.free_limit"
    }

    fn register(&self, builder: &mut KernelBuilder<App>) {
        builder.register_slot(&FREE_LIMIT);
        #[cfg(all(target_arch = "wasm32", rune_wasm_split))]
        {
            builder.add_setup("status_toasts.waker", split::setup_waker);
            builder.add_setup("composer_undo.waker", super::undo::split::setup_waker);
            builder.add_close("composer_undo.close", super::undo::split::on_close);
        }
    }
}
