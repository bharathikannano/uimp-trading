# UIMP Design System — Locked Color Palette

**Status:** LOCKED — Do not change without explicit approval.

## Color Palette

| Token | Hex | Usage |
|-------|-----|-------|
| `--bg-primary` | `#1C1C1C` | Page background (soft black) |
| `--bg-surface` | `#232323` | Elevated surfaces |
| `--bg-card` | `#282828` | Cards, inputs, dropdowns |
| `--bg-hover` | `#333333` | Hover states |
| `--border` | `#3a3a3a` | Borders, dividers |
| `--text-primary` | `#F5E8D8` | Body text (warm beige) |
| `--text-secondary` | `#c4b8a8` | Labels, captions |
| `--text-muted` | `#8a7e70` | Disabled, hints |
| `--accent-red` | `#FF6F61` | Primary buttons, alerts (muted coral) |
| `--accent-amber` | `#DAA520` | Active tabs, highlights (golden yellow) |
| `--border-focus` | `#FF6F61` | Focus rings |
| Hover effect | `#FF4500` | Button hover (burnt orange) |

## Typography

- **Display/Body:** DM Sans (weights 400–700)
- **Mono/Data:** IBM Plex Mono (weights 400–600)

## Streamlit Theme Config

```toml
[theme]
primaryColor = "#FF6F61"
backgroundColor = "#1C1C1C"
secondaryBackgroundColor = "#252525"
textColor = "#F5E8D8"
font = "sans serif"
```

## Rules

1. Primary buttons: coral background (`#FF6F61`), dark text (`#1C1C1C`)
2. Secondary buttons: card background (`#282828`), beige text (`#F5E8D8`)
3. Active tab: golden border + golden text (`#DAA520`)
4. Hover: burnt orange (`#FF4500`) for buttons, golden for cards
5. Dropdown selected items: golden text on dark hover background
6. Metric values: use IBM Plex Mono
7. All backgrounds are solid matte — no gradients, no transparency
