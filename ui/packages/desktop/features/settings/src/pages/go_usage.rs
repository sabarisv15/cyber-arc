//! Cloud Go usage allowance popover — removed in offline-first ArcNave.

use std::collections::HashMap;

use opencode_kit::servers::ServerKey;
use opencode_ui::go_meter::GoUsage;
use opencode_ui::palette::Pal;
use rune::{El, KeyEvent, Tx};

use crate::host::SettingsHost;

pub const OVERLAY_ID: &str = "dialog.settings.go_usage";

#[derive(Default)]
pub struct State {
    pub by_server: HashMap<ServerKey, GoUsage>,
    pub generation: HashMap<ServerKey, u64>,
    pub open: bool,
    pub view_all_active: bool,
}

pub fn load(_host: &mut dyn SettingsHost) {}

pub fn invalidate(_host: &mut dyn SettingsHost, _server: &ServerKey) {}

pub(crate) fn apply_loaded(
    _host: &mut dyn SettingsHost,
    _key: ServerKey,
    _generation: u64,
    _go: Option<GoUsage>,
) {
}

pub fn close(_host: &mut dyn SettingsHost) {}

pub fn key(_host: &mut dyn SettingsHost, _ev: &KeyEvent, _tx: &mut Tx) -> bool {
    false
}

pub fn trigger<H: SettingsHost + 'static>(_s: &H, _p: &Pal) -> Option<El> {
    None
}
