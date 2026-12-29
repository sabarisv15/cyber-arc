//! ChatGPT plan welcome dialog — removed in offline-first ArcNave.

use opencode_ui::palette::Pal;
use rune::{Cx, El, KeyEvent, Tx};

use crate::ConnectHost;

pub fn open(_host: &mut dyn ConnectHost, _tx: &mut Tx) -> bool {
    false
}

pub fn close(_host: &mut dyn ConnectHost, _tx: &mut Tx) {}

pub fn key(_host: &mut dyn ConnectHost, _ev: &KeyEvent, _tx: &mut Tx) -> bool {
    false
}

pub fn layer<H: ConnectHost + 'static>(_s: &H, _p: &Pal, _cx: &Cx<H>) -> Vec<El> {
    Vec::new()
}
