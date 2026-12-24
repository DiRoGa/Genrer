"""Background and transitions, in CSS only so they don't slow down the app.

Everything stops for people who ask their system for less motion, and the account menu has a switch.
"""
import streamlit as st

# Two background glows for each genre, so every playlist gets its own mood.
MOODS = {
    "Electronic": ("#3d6bff", "#b13dff"), "Hip-Hop & Rap": ("#ff8a1f", "#8a3dff"),
    "Rock & Metal": ("#ff3b3b", "#ff8a1f"), "Pop": ("#ff4fa3", "#8f6bff"),
    "R&B, Soul & Funk": ("#b13dff", "#ff4f7a"), "Jazz": ("#d9a441", "#2f6fdb"),
    "Classical": ("#c9b27a", "#5b7fd6"), "Latin": ("#ff5a36", "#ffc21f"),
    "Country & Folk": ("#c98a3d", "#4fae5a"), "Reggae & Ska": ("#1db954", "#ffc21f"),
    "Blues": ("#2f6fdb", "#1fb5c9"), "World": ("#1fc9a4", "#ff8a1f"), "Soundtracks": ("#5b7fd6", "#c94fd6"),
}
DEFAULT_MOOD = ("#1db954", "#1f8fd6")

STYLE = """
/* Registered as colors so that one mood can fade into the next. "\\3c" is "<", which Streamlit's HTML
   cleaner would take for a tag, dropping the whole stylesheet. */
@property --glow-a {syntax: "\\3c color>"; inherits: true; initial-value: #1db954;}
@property --glow-b {syntax: "\\3c color>"; inherits: true; initial-value: #1f8fd6;}

[data-testid="stApp"] {isolation: isolate; transition: --glow-a 2s ease, --glow-b 2s ease;}
[data-testid="stHeader"] {background: transparent;}
[data-testid="stApp"]::before, [data-testid="stApp"]::after {
    content: ""; position: fixed; z-index: -1; width: 90vmax; height: 90vmax; border-radius: 50%;
    pointer-events: none; opacity: .20;}
[data-testid="stApp"]::before {top: -50vmax; left: -30vmax;
    background: radial-gradient(closest-side, var(--glow-a), transparent);}
[data-testid="stApp"]::after {bottom: -55vmax; right: -30vmax;
    background: radial-gradient(closest-side, var(--glow-b), transparent);}

[class*="st-key-card_"] {background: rgb(24 24 24 / .65);
    transition: transform .2s ease, border-color .2s ease, box-shadow .2s ease;}
[class*="st-key-card_"]:hover {border-color: rgb(29 185 84 / .6); box-shadow: 0 6px 24px rgb(0 0 0 / .35);}
.stButton button, .stLinkButton a, .stFormSubmitButton button {
    transition: transform .15s ease, box-shadow .15s ease, background-color .15s ease, border-color .15s ease;}

.equalizer {position: fixed; inset: auto 0 0 0; height: 24vh; z-index: -1; display: flex; gap: 6px;
    align-items: flex-end; padding: 0 6px; pointer-events: none; opacity: .16;
    -webkit-mask-image: linear-gradient(transparent, #000); mask-image: linear-gradient(transparent, #000);}
.equalizer span {flex: 1; height: 100%; border-radius: 4px 4px 0 0; background: var(--glow-a);
    transform: scaleY(.15); transform-origin: bottom;}
"""

# Entrances use "backwards" so no transform is left behind: that would break the sticky create panel.
MOVING = """
@media (prefers-reduced-motion: no-preference) {
    @keyframes drift-a {to {transform: translate(38vmax, 16vmax) scale(1.15);}}
    @keyframes drift-b {to {transform: translate(-34vmax, -18vmax) scale(1.2);}}
    @keyframes rise {from {opacity: 0; transform: translateY(14px);}}
    @keyframes appear {from {opacity: 0;}}
    @keyframes grow {from {transform: scaleX(0);}}
    @keyframes beat {from {transform: scaleY(.08);} to {transform: scaleY(var(--peak));}}

    [data-testid="stApp"]::before {animation: drift-a 26s ease-in-out infinite alternate;}
    [data-testid="stApp"]::after {animation: drift-b 32s ease-in-out infinite alternate;}

    .st-key-page_sign_in, .st-key-page_choose, .st-key-page_review {animation: rise .5s ease-out backwards;}
    [class*="st-key-card_"] {animation: rise .45s ease-out backwards;}
    [data-testid="stMetric"], [data-testid="stAlert"] {animation: rise .45s ease-out backwards;}
    [data-testid="stVegaLiteChart"] {animation: appear .8s ease-out backwards;}
    [data-testid="stProgress"] [role="progressbar"] > div {transform-origin: left;
        animation: grow .7s cubic-bezier(.2, .8, .2, 1) backwards;}

    [class*="st-key-card_"]:hover {transform: translateY(-2px);}
    .stButton button:hover:enabled, .stLinkButton a:hover, .stFormSubmitButton button:hover:enabled {
        transform: translateY(-1px); box-shadow: 0 4px 16px rgb(29 185 84 / .25);}
    .stButton button:active:enabled, .stLinkButton a:active, .stFormSubmitButton button:active:enabled {
        transform: scale(.98);}
    .equalizer span {animation: beat 1.4s ease-in-out infinite alternate;}
}
"""
BARS = 36


def _stagger():
    """Delays that make cards enter one after another, and equalizer bars move out of step."""
    cards = "".join(f'[class*="st-key-card_{n}_"] {{animation-delay: {n * 60}ms;}}' for n in range(1, 14))
    bars = "".join(f".equalizer span:nth-child({n + 1}) {{--peak: {.35 + (n * 37 % 60) / 100:.2f}; "
                   f"animation-duration: {900 + n * 53 % 700}ms; animation-delay: -{n * 271 % 1500}ms;}}"
                   for n in range(BARS))
    return cards + bars


def enabled():
    return st.session_state.get("animations", True)


def apply(genre=None):
    """Add the styles, with the glows of the given genre."""
    first, second = MOODS.get(genre, DEFAULT_MOOD)
    st.html(f"<style>{STYLE}{MOVING + _stagger() if enabled() else ''}</style>")
    st.html(f'<style>[data-testid="stApp"] {{--glow-a: {first}; --glow-b: {second};}}</style>')


def equalizer():
    """Decorative bars at the bottom of the first screens."""
    st.html(f'<div class="equalizer" aria-hidden="true">{"<span></span>" * BARS}</div>')
