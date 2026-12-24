/** The room a scrollbar takes in this browser, in pixels: 0 where scrollbars float over the content, as they do on
 * macOS with a trackpad and on phones. */
export function scrollbarWidth() {
  const probe = document.createElement("div")
  probe.style.cssText =
    "position:absolute;visibility:hidden;width:50px;height:50px;overflow:scroll"
  document.body.append(probe)
  const width = probe.offsetWidth - probe.clientWidth
  probe.remove()
  return width
}

/** Keeps that room in `--scrollbar` on the page's root, for what is laid out around a scrollbar (index.css). A
 * resize covers the cases that change it: the window moving to another screen, a zoom, a mouse plugged in. */
export function watchScrollbar() {
  const set = () =>
    document.documentElement.style.setProperty(
      "--scrollbar",
      `${scrollbarWidth()}px`
    )
  set()
  window.addEventListener("resize", set)
}
