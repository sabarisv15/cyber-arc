//! Dictation surface placeholder.
//!
//! Third-party Hex dictation (`features/dictation` and `crates/hex-client`) has been removed from
//! offline-first ArcNave. These minimal zero-cost hooks keep the composer and shortcut call sites
//! compiling cleanly across native and web targets.

use opencode_kernel::{Feature, KernelBuilder, Slot};

use crate::App;

#[derive(Default)]
pub struct Dictation;

pub(crate) static DICTATION: Slot<Dictation> = Slot::new();

pub struct DictationFeature;

impl Feature<App> for DictationFeature {
    fn id(&self) -> &'static str {
        "feature.dictation"
    }

    fn register(&self, builder: &mut KernelBuilder<App>) {
        builder.register_slot(&DICTATION);
    }
}

pub(crate) fn is_active(_: &App) -> bool {
    false
}

pub(crate) fn has_error(_: &App) -> bool {
    false
}

pub(crate) fn needs_poll(_: &App) -> bool {
    false
}

pub fn toolbar(_: &App, _: &crate::palette::Pal) -> Option<rune::El> {
    None
}

pub fn preview(_: &App, _: &crate::palette::Pal) -> Option<rune::El> {
    None
}

#[allow(dead_code)]
pub fn overlay(_: &App, _: &crate::palette::Pal) -> Vec<rune::El> {
    Vec::new()
}

pub fn key(_: &mut App, _: &rune::KeyEvent, _: &mut rune::Tx) -> bool {
    false
}

pub fn key_up(_: &mut App, _: &rune::KeyEvent, _: &mut rune::Tx) -> bool {
    false
}

pub fn dismiss_error(_: &mut App) -> bool {
    false
}

pub fn window_left(_: &mut App, _: bool, _: &mut rune::Tx) {}

pub(crate) fn submit_mode(_: &mut App, _: crate::send::SubmitMode, _: &mut rune::Tx) -> bool {
    false
}
