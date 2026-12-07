// Each theme as the three colors it takes from its editor theme: the background (surface), the text (ink) and the
// accent, in light and in dark. Every other color is worked out from these three (index.css), except the takeover's:
// the accent's hue, softened to the default's lightness, chosen by hand since a grey accent has no hue to give. The
// default is the first; index.css starts from its colors too.

export type Variant = "light" | "dark"

export type Seed = { surface: string; ink: string; accent: string }

export type Preset = {
  id: string
  name: string | null
  takeover: Record<Variant, string>
} & Record<Variant, Seed>

const seed = (surface: string, ink: string, accent: string): Seed => ({
  surface,
  ink,
  accent,
})

export const PRESETS: Preset[] = [
  // The text's color for the accent too: the send button, the user's message and the focus all in ink and its greys.
  // An off-white page in light, so what floats on it (menus, the composer) is the whiter.
  {
    id: "default",
    name: null,
    takeover: { light: "oklch(0.68 0.06 265)", dark: "oklch(0.5 0.07 265)" },
    light: seed("#fcfcfc", "#0d0d0d", "#0d0d0d"),
    dark: seed("#111111", "#fcfcfc", "#fcfcfc"),
  },
  {
    id: "absolutely",
    name: "Absolutely",
    takeover: { light: "oklch(0.68 0.07 42)", dark: "oklch(0.5 0.07 42)" },
    light: seed("#f9f9f7", "#2d2d2b", "#cc7d5e"),
    dark: seed("#2d2d2b", "#f9f9f7", "#cc7d5e"),
  },
  {
    id: "chatgpt",
    name: "ChatGPT",
    takeover: { light: "oklch(0.68 0.08 255)", dark: "oklch(0.5 0.09 255)" },
    light: seed("#ffffff", "#0d0d0d", "#0169cc"),
    dark: seed("#111111", "#fcfcfc", "#0169cc"),
  },
  {
    id: "linear",
    name: "Linear",
    takeover: { light: "oklch(0.68 0.08 276)", dark: "oklch(0.5 0.09 276)" },
    light: seed("#fcfcfd", "#1b1b1b", "#5e6ad2"),
    dark: seed("#0f0f11", "#e3e4e6", "#606acc"),
  },
  // Light: Nord's Snow Storm and Polar Night, with the darker Frost blue to read on it.
  {
    id: "nord",
    name: "Nord",
    takeover: { light: "oklch(0.68 0.05 250)", dark: "oklch(0.5 0.06 220)" },
    light: seed("#eceff4", "#2e3440", "#5e81ac"),
    dark: seed("#2e3440", "#d8dee9", "#88c0d0"),
  },
  // Our own, for long reading: graphite ink on barely warm paper, softer than black on white (about 12:1 either way).
  {
    id: "paper",
    name: "Paper",
    takeover: { light: "oklch(0.68 0.03 65)", dark: "oklch(0.5 0.03 72)" },
    light: seed("#f8f7f3", "#2d2b28", "#7a6a5c"),
    dark: seed("#1d1d1c", "#dad8d3", "#b8a894"),
  },
]

export const DEFAULT_THEME = PRESETS[0]

/** A theme's takeover color, by its id; a theme no longer in the list has the default's. */
export const takeoverOf = (id: string, variant: Variant) =>
  (PRESETS.find((each) => each.id === id) ?? DEFAULT_THEME).takeover[variant]
