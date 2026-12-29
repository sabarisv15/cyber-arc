//! Cloud Go limit tray view — removed in offline-first ArcNave.

use opencode_ui::palette::Pal;
use rune::El;

use crate::App;

pub(crate) fn tray(_s: &App, _p: &Pal, _session_id: &str) -> Option<El> {
    None
}
