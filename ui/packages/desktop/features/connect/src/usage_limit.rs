//! ChatGPT usage-limit dialog — removed in offline-first ArcNave.

use opencode_ui::palette::Pal;
use rune::{Cx, El, KeyEvent, Tx};

use crate::{ConnectHost, CopyStatus};

pub const WINDOW_MS: i64 = 86_400_000;

pub fn open(_host: &mut dyn ConnectHost, _workspace: bool, _tx: &mut Tx) -> bool {
    false
}

#[allow(dead_code)]
pub fn preview(_host: &mut dyn ConnectHost, _workspace: bool, _copy: CopyStatus) {}

pub fn close(_host: &mut dyn ConnectHost, _tx: &mut Tx) {}

pub fn key(_host: &mut dyn ConnectHost, _ev: &KeyEvent, _tx: &mut Tx) -> bool {
    false
}

pub fn layer<H: ConnectHost + 'static>(_s: &H, _p: &Pal, _cx: &Cx<H>) -> Vec<El> {
    Vec::new()
}
