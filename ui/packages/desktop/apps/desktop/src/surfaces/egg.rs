//! ArcNave new-session wordmark surface.
//!
//! The upstream Brick Breaker Easter egg crate (`features/egg`) has been removed from ArcNave;
//! only the clean ArcNave brand wordmark and a zero-sized `EGG` slot remain for layout stability.

use opencode_kernel::{Feature, KernelBuilder, Slot};

pub(crate) static EGG: Slot<Egg> = Slot::new();

#[derive(Default)]
pub struct Egg;

pub struct EggFeature;

impl Feature<crate::App> for EggFeature {
    fn id(&self) -> &'static str {
        "feature.egg"
    }

    fn register(&self, builder: &mut KernelBuilder<crate::App>) {
        builder.register_slot(&EGG);
    }
}

pub mod view {
    use opencode_ui::palette::Pal;
    use rune::{El, row};

    use crate::App;

    /// ArcNave new-session wordmark (`arcnave-mark.png` + `arcnave Glide`).
    pub fn wordmark(_s: &App, p: &Pal, _width: f32, _top: Option<f32>, _dark: bool) -> El {
        row()
            .key("wordmark-row")
            .w_full()
            .justify_center()
            .child(opencode_ui::widgets::arcnave_wordmark(p))
    }
}
