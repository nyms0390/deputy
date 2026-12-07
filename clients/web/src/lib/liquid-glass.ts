/**
 * The glass of the scroll-to-latest button (index.css's glass, run-view.tsx) as a lens:
 * a thick dome of glass. The middle is flat and shows the page right under it; towards the rim the dome bends
 * light more and more steeply, so the rim shows the page from further in, stretched out to the edge, and over the
 * last few pixels from further in again, as a real dome's rim does: under a black bar, what is white below it floats
 * in the glass as an oval with the bar's grey round it. The edge catches the light as cut glass does: a fine dark line
 * on the very edge, where the glass is seen at a graze, deepest at the sides, and just inside it a bright ring at the
 * top and bottom, with the glass lifting towards them. A fragment shader run once per pixel on a canvas, into three
 * images: a displacement map the SVG filter in run-view.tsx bends what is under the button with, and the light laid
 * over it, drawn once for the light mode and once for the dark, which has no dark line and half the light. Only
 * Chromium bends a backdrop with an SVG filter: Safari and Firefox drop the whole backdrop-filter, and no CSS test
 * tells them apart, so the glass is lensed where the browser has user agent client hints, which only Chromium does,
 * and is index.css's plain glass elsewhere. The queue card's rim (below) bends the same way.
 */

// The button's size (run-view.tsx's size-8), and how finely the images are drawn: the light four pixels to a CSS
// pixel, the map two. The filter reads every pixel of the map each frame, so the coarser map costs a fifth as much,
// and it is no less true to the bend.
export const SIZE = 32
const RES = 4
const MAP_RES = 2
// The rim: how far in from the edge the dome bends the page, and how far in the edge itself shows it from, the bend
// growing towards the edge as this power. Less than the radius, so the edge never shows the page from beyond the
// middle.
const RIM = 9.3
const DEEPEST = 13.1
const POWER = 2.6
// The dark line on the very edge: how dark at the sides, how much of that at the top and bottom, and how wide.
const LINE = 0.45
const LINE_TOP = 0.3
const LINE_WIDTH = 0.22
// The bright ring: how strong (past 1 it holds full white over more of its width), how far in and how wide, and how
// much of it the sides keep.
const RING = 1.6
const RING_AT = 0.7
const RING_WIDTH = 0.25
const RING_SIDE = 0.08
// The glass lifting towards the top and bottom: how much, and over how many CSS px in from the ring.
const SHEEN = 0.55
const SHEEN_WIDTH = 3
// The dark mode's share of the ring and of the lift.
const DARK_RING = 0.5
const DARK_SHEEN = 0.25

export const LENSED =
  typeof navigator !== "undefined" && "userAgentData" in navigator

export type Lens = {
  /** The displacement map, a data URL the button's size: alpha holds the shift along x and grey the shift along y,
   * 0.5 for none. Chromium turns a map's colours into the display's before it reads them, which on a wide-gamut
   * display bends a coloured map sideways; it leaves alpha alone, and grey grey. */
  map: string
  /** The light, a data URL: the dark line and the bright ring over the rim. */
  glint: string
  /** The light for the dark mode, the ring and lift only, dimmer. */
  glintDark: string
  /** The queue card's displacement map, in pieces, drawn as the button's is. */
  rim: Rim
  /** Either displacement map's largest shift, both ways (feDisplacementMap's scale), in CSS px. */
  scale: number
}

/** How far in from under it the glass `edge` CSS px in from the rim shows the page, in CSS px: none in the flat
 * middle, the most at the edge. */
export function bend(edge: number): number {
  if (edge >= RIM) return 0
  return DEEPEST * (1 - Math.max(edge, 0) / RIM) ** POWER
}

type Fragment = (nx: number, ny: number, edge: number) => number[]

/** A piece of glass to draw: its size in CSS px, and for a point in it (from its top left), the outward direction of
 * the nearest edge and how far in from that edge the point is (negative outside the glass). */
type Piece = {
  width: number
  height: number
  at: (x: number, y: number) => [nx: number, ny: number, edge: number]
}

const disc: Piece = {
  width: SIZE,
  height: SIZE,
  at(x, y) {
    const dx = x - SIZE / 2
    const dy = y - SIZE / 2
    const r = Math.hypot(dx, dy)
    return [dx / (r || 1), dy / (r || 1), SIZE / 2 - r]
  },
}

/** `fragment` run for each pixel of the piece's image, `res` pixels to a CSS pixel, for its red, green, blue and
 * alpha in 0..1; the image as a data URL, or null where there is no canvas to draw on. */
function shade(fragment: Fragment, piece = disc, res = RES): string | null {
  const columns = Math.round(piece.width * res)
  const rows = Math.round(piece.height * res)
  const canvas = document.createElement("canvas")
  canvas.width = columns
  canvas.height = rows
  const context = canvas.getContext("2d")
  if (!context) return null
  const image = context.createImageData(columns, rows)
  for (let py = 0; py < rows; py++) {
    for (let px = 0; px < columns; px++) {
      const color = fragment(...piece.at((px + 0.5) / res, (py + 0.5) / res))
      const i = (py * columns + px) * 4
      for (let k = 0; k < 4; k++)
        image.data[i + k] = Math.round(Math.min(Math.max(color[k], 0), 1) * 255)
    }
  }
  context.putImageData(image, 0, 0)
  return canvas.toDataURL()
}

/** The displacement map's pixel: half its range each way is the deepest bend, so the scale is twice it; inward is
 * against the outward direction. Past the edge it keeps the edge's bend, so the coarse pixels the edge cuts read no
 * flat glass. */
const pull: Fragment = (nx, ny, edge) => {
  const d = bend(edge) / DEEPEST
  const y = 0.5 - 0.5 * d * ny
  return [y, y, y, 0.5 - 0.5 * d * nx]
}

// The queue card (composer/queue.tsx): a box rounded only at its top corners, its foot under the composer, so with no
// rim there. Its rim bends as the button's does. Away from the corners the rim is the same all along each side, so the
// map is five small pieces the filter stretches along the card: nothing is drawn again as the card grows or the window
// narrows, and the filter reads the rim alone, not the whole card.
export const CARD_RADIUS = 16
const corner = (cx: number): Piece => ({
  width: CARD_RADIUS,
  height: CARD_RADIUS,
  at(x, y) {
    const dx = x - cx
    const dy = y - CARD_RADIUS
    const r = Math.hypot(dx, dy)
    return [dx / (r || 1), dy / (r || 1), CARD_RADIUS - r]
  },
})
export type Rim = {
  /** The top corners, each CARD_RADIUS square. */
  topLeft: string
  topRight: string
  /** The top edge, CARD_RADIUS tall, to stretch across between the corners. */
  top: string
  /** The sides, CARD_RADIUS wide, to stretch down from under the corners. */
  left: string
  right: string
}

function drawRim(): Rim | null {
  const R = CARD_RADIUS
  const pieces: Record<keyof Rim, Piece> = {
    topLeft: corner(R),
    topRight: corner(0),
    top: { width: 1, height: R, at: (_, y) => [0, -1, y] },
    left: { width: R, height: 1, at: (x) => [-1, 0, x] },
    right: { width: R, height: 1, at: (x) => [1, 0, R - x] },
  }
  const rim: Partial<Rim> = {}
  for (const name of Object.keys(pieces) as (keyof Rim)[]) {
    const image = shade(pull, pieces[name], MAP_RES)
    if (!image) return null
    rim[name] = image
  }
  return rim as Rim
}

const bump = (at: number, width: number, edge: number) =>
  Math.exp(-(((edge - at) / width) ** 2))

/** The light over the rim: white from the ring and the lift laid over the dark line, as one grey and its alpha. */
const light = (dark: boolean) =>
  shade((nx, ny, edge) => {
    if (edge <= 0) return [1, 1, 1, 0]
    const line = dark
      ? 0
      : LINE *
        (LINE_TOP + (1 - LINE_TOP) * nx * nx) *
        bump(0.12, LINE_WIDTH, edge)
    const ring =
      Math.min(
        1,
        RING *
          (RING_SIDE + (1 - RING_SIDE) * ny * ny) *
          bump(RING_AT, RING_WIDTH, edge)
      ) * (dark ? DARK_RING : 1)
    const sheen =
      SHEEN *
      ny *
      ny *
      Math.exp(-Math.max(edge - RING_AT, 0) / SHEEN_WIDTH) *
      (dark ? DARK_SHEEN : 1)
    const white = 1 - (1 - ring) * (1 - sheen)
    const alpha = 1 - (1 - line) * (1 - white)
    // Only the pixel the edge cuts fades, by how much of it is inside; the button's rounding smooths the rest.
    const inside = Math.min(Math.max(edge * RES + 0.5, 0), 1)
    const grey = alpha ? white / alpha : 1
    return [grey, grey, grey, inside * alpha]
  })

/** The lens drawn; null where the browser has no canvas to draw it on. */
export function drawLens(): Lens | null {
  const map = shade(pull, disc, MAP_RES)
  const glint = light(false)
  const glintDark = light(true)
  const rim = drawRim()
  return map && glint && glintDark && rim
    ? { map, glint, glintDark, rim, scale: 2 * DEEPEST }
    : null
}
