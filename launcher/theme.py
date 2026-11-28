"""配色主题。"""

THEMES = {
    "dark": {
        "bg": "#14161b",
        "panel": "#1b1e25",
        "panel_alt": "#181b21",
        "card": "#22262f",
        "card_hover": "#2b303b",
        "card_sel": "#2c3a52",
        "chip": "#0b0d11",
        "chip_border": "#232833",
        "checker_a": "#2f3540",
        "checker_b": "#282d36",
        "tile_ring": "#14161b",
        "border": "#2c313c",
        "text": "#e8eaf0",
        "text_dim": "#9aa1b2",
        "text_mute": "#6f7686",
        "accent": "#4c8dff",
        "accent_text": "#ffffff",
        "accent_soft": "#1e2a3f",
        "danger": "#ff6b6b",
        "scroll": "#3a4150",
    },
    "light": {
        "bg": "#f2f4f8",
        "panel": "#ffffff",
        "panel_alt": "#f7f9fc",
        "card": "#ffffff",
        "card_hover": "#e8f0fd",
        "card_sel": "#dfe9fb",
        "chip": "#e8edf7",
        "chip_border": "#f2f4f8",
        "checker_a": "#ffffff",
        "checker_b": "#edf0f6",
        "tile_ring": "#e3e7ef",
        "border": "#e3e7ef",
        "text": "#1c2030",
        "text_dim": "#5f6779",
        "text_mute": "#8d94a5",
        "accent": "#2563eb",
        "accent_text": "#ffffff",
        "accent_soft": "#e7eefc",
        "danger": "#d93b3b",
        "scroll": "#c7cede",
    },
}


def get(name: str) -> dict:
    return dict(THEMES.get(name, THEMES["dark"]))
