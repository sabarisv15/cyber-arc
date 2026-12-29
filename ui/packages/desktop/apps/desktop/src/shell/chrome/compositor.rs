//! The window's frame: Rune's own, with what the app paints into effect slots at their places in
//! it. Office pages (`office::compositor`) own their marks. A frame without Office pages on screen
//! is exactly Rune's default frame.

#[cfg(feature = "office")]
use rune::compose::{CpuFrame, DeviceKey};
use rune::compose::Frame;

use crate::App;

#[cfg(feature = "office")]
type OfficeMarkStamp = (u32, (u64, [u32; 2]));

#[cfg(feature = "office")]
#[derive(Clone, Copy, PartialEq)]
struct OfficeEnvStamp {
    device: DeviceKey,
    format: rune::wgpu::TextureFormat,
    srgb_blend: bool,
    clear: [f32; 4],
    theme_gen: u64,
    theme_active: usize,
    raised_contrast: bool,
}

#[cfg(feature = "office")]
#[derive(Clone, Copy, PartialEq)]
struct OfficeCpuEnvStamp {
    srgb_blend: bool,
    clear: [f32; 4],
    theme_gen: u64,
    theme_active: usize,
    raised_contrast: bool,
}

#[cfg(feature = "office")]
#[derive(Clone, Copy, PartialEq)]
enum OfficePassEnv {
    Gpu(OfficeEnvStamp),
    Cpu(OfficeCpuEnvStamp),
}

#[derive(Default)]
pub struct AppCompositor {
    #[cfg(feature = "office")]
    office: crate::office::OfficeCompositor,
    #[cfg(feature = "office")]
    office_marks: Vec<OfficeMarkStamp>,
    #[cfg(feature = "office")]
    office_env: Option<OfficePassEnv>,
}

impl AppCompositor {
    #[cfg(feature = "office")]
    fn clear_office_marks(&mut self) {
        self.office_marks.clear();
        if self.office_marks.capacity() > 16 {
            self.office_marks.shrink_to(16);
        }
        self.office_env = None;
    }

    #[cfg(feature = "office")]
    fn sync_office_marks(&mut self, f: &Frame<'_, App>, office_active: bool) -> bool {
        if !office_active {
            self.clear_office_marks();
            return false;
        }
        let env = OfficePassEnv::Gpu(OfficeEnvStamp {
            device: f.device_key(),
            format: f.format,
            srgb_blend: f.srgb_blend(),
            clear: f.rt.clear_color(),
            theme_gen: crate::themes::generation(),
            theme_active: crate::themes::active(),
            raised_contrast: crate::themes::raised_contrast(),
        });
        let mut clean = self.office_env == Some(env);
        self.office_env = Some(env);

        let mut next = Vec::with_capacity(self.office_marks.len().max(4));
        for slot in f.effect_slots() {
            if !crate::office::registry::is_mark(slot.mark) {
                clean = false;
                continue;
            }
            let Some(draw) = crate::office::registry::bitmap(slot.mark) else {
                clean = false;
                continue;
            };
            let bmp = draw.bitmap();
            let snap = (draw.version(), [bmp.pixel_width, bmp.pixel_height]);
            if clean
                && !self
                    .office_marks
                    .iter()
                    .any(|&(prev_mark, prev_snap)| prev_mark == slot.mark && prev_snap == snap)
            {
                clean = false;
            }
            if !next.iter().any(|&(m, _)| m == slot.mark) {
                next.push((slot.mark, snap));
            }
        }
        if next.is_empty() {
            clean = false;
        }
        self.office_marks = next;
        clean
    }

    #[cfg(feature = "office")]
    fn collect_office_marks_cpu(
        &self,
        f: &CpuFrame<'_, App>,
    ) -> (bool, OfficePassEnv, Vec<OfficeMarkStamp>) {
        let env = OfficePassEnv::Cpu(OfficeCpuEnvStamp {
            srgb_blend: f.srgb_blend(),
            clear: f.clear_color(),
            theme_gen: crate::themes::generation(),
            theme_active: crate::themes::active(),
            raised_contrast: crate::themes::raised_contrast(),
        });
        let mut clean = self.office_env == Some(env);
        let mut next = Vec::with_capacity(self.office_marks.len().max(4));
        for slot in f.effect_slots() {
            if !crate::office::registry::is_mark(slot.mark) {
                clean = false;
                continue;
            }
            let Some(draw) = crate::office::registry::bitmap(slot.mark) else {
                clean = false;
                continue;
            };
            let bmp = draw.bitmap();
            #[cfg(any(target_os = "windows", target_os = "macos"))]
            if !matches!(bmp.pixels, crate::office::registry::BitmapPixels::Rgba(_)) {
                clean = false;
                continue;
            }
            let snap = (draw.version(), [bmp.pixel_width, bmp.pixel_height]);
            if clean
                && !self
                    .office_marks
                    .iter()
                    .any(|&(prev_mark, prev_snap)| prev_mark == slot.mark && prev_snap == snap)
            {
                clean = false;
            }
            if !next.iter().any(|&(m, _)| m == slot.mark) {
                next.push((slot.mark, snap));
            }
        }
        if next.is_empty() {
            clean = false;
        }
        (clean, env, next)
    }
}

impl rune::Compositor<App> for AppCompositor {
    fn draws_own(&self) -> bool {
        #[cfg(feature = "office")]
        if self.office.draws_own() {
            return true;
        }
        false
    }

    fn partial_frames(&self) -> bool {
        true
    }

    #[cfg(feature = "office")]
    fn supports_cpu(&self) -> bool {
        if crate::office::registry::has_open() {
            return true;
        }
        self.office.release_cpu_consumer();
        false
    }

    #[cfg(feature = "office")]
    fn render_cpu(&mut self, f: &mut CpuFrame<'_, App>) {
        if !self.office.prepare_cpu(f) {
            self.clear_office_marks();
            f.draw_ui().ok();
            return;
        }
        let (office_clean, env, next) = self.collect_office_marks_cpu(f);
        if office_clean {
            f.effects_unchanged();
        }
        let pages = &self.office;
        let painted = f.draw_ui_with(&mut |site| {
            pages.draw_cpu(site);
        });
        self.office.finish_cpu();
        if painted.is_ok() {
            self.office_env = Some(env);
            self.office_marks = next;
        }
    }

    fn release_gpu(&mut self) {
        *self = Self::default();
    }

    fn render(&mut self, f: &mut Frame<'_, App>) {
        #[cfg(feature = "office")]
        {
            let office = self.office.prepare(f);
            let office_clean = self.sync_office_marks(f, office);
            if !office {
                return f.draw_ui();
            }
            if office_clean {
                f.effects_unchanged();
            }
            let clear = f.rt.clear_color();
            let caches_before = f.rt.text.atlas.resident_caches.len();
            f.prepare_ui();
            if f.rt.text.atlas.resident_caches.len() < caches_before {
                f.rt.invalidate();
            }
            let (queue, device) = (f.queue, f.device);
            let pages = &mut self.office;
            f.ui.draw_with(f.encoder, f.target, clear, &mut |pass, site| {
                pages.draw(pass, site, queue, device);
            });
        }
        #[cfg(not(feature = "office"))]
        f.draw_ui();
    }

    fn animating(&self) -> bool {
        #[cfg(feature = "office")]
        if self.office.animating() {
            return true;
        }
        false
    }
}
