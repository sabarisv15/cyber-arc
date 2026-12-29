//! Cloud Go nameplate — removed in offline-first ArcNave.

use opencode_ui::palette::Pal;
use rune::{El, el};

pub const W: f32 = 0.0;
pub const H: f32 = 0.0;
pub const BEFORE: f32 = 0.0;

pub const fn room(_chevron: bool) -> f32 {
    0.0
}

pub fn is_go(_provider: &str) -> bool {
    false
}

pub fn badge(_p: &Pal, _chevron: bool) -> El {
    el()
}
