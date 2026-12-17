import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react"

import { api, ApiError } from "@/lib/api"

// "taken": another user has the computer, shared between users. Not asked again on its own: asking takes the computer
// once it is free, which only the user's own `again` does, so a page nobody looks at never takes it.
type LiveState = "connecting" | "live" | "retrying" | "taken"

// How long to wait for ICE candidates (the TURN server's included) before sending the offer anyway, and
// before trying again after a connection fails.
const GATHER_MS = 3000
const RETRY_MS = 3000

function onVisibility(change: () => void) {
  document.addEventListener("visibilitychange", change)
  return () => document.removeEventListener("visibilitychange", change)
}

const pageVisible = () => document.visibilityState === "visible"

/** Resolves once the browser has all its candidates, so one offer carries them (no trickle ICE). */
function gathered(peer: RTCPeerConnection) {
  return new Promise<void>((resolve) => {
    const done = () => {
      if (peer.iceGatheringState !== "complete") return
      peer.removeEventListener("icegatheringstatechange", done)
      resolve()
    }
    peer.addEventListener("icegatheringstatechange", done)
    done()
    window.setTimeout(resolve, GATHER_MS)
  })
}

export type LiveInput =
  | { type: "move"; x: number; y: number }
  | { type: "button"; button: "left" | "middle" | "right"; down: boolean }
  | {
      type: "wheel"
      direction: "up" | "down" | "left" | "right"
      x: number
      y: number
    }
  | { type: "key"; key: string; down: boolean }
  | { type: "text"; text: string }

/** A point on the desktop, in screen pixels. */
export type ScreenPoint = { x: number; y: number }

/**
 * The desktop over WebRTC: its video, and a channel for the user's input (which the runtime applies only
 * while the user has control) that also brings where the agent's pointer is, for the page to draw: screen
 * captures leave the pointer out. Reconnects on its own when the connection drops. Closes while the page is
 * hidden, so the runtime encodes no video nobody sees. `iceServers` is null until the runtime's status says
 * which to use, and `desktop` null while no computer is connected.
 */
export function useLive(
  iceServers: RTCIceServer[] | null,
  desktop: string | null
) {
  const [stream, setStream] = useState<MediaStream | null>(null)
  const [state, setState] = useState<LiveState>("connecting")
  const [attempt, setAttempt] = useState(0)
  // Null while the user has control: the page draws their pointer at their mouse.
  const [pointer, setPointer] = useState<ScreenPoint | null>(null)
  const channel = useRef<RTCDataChannel | null>(null)
  // A new array arrives with every status poll; reconnect only when the servers themselves change.
  const servers = iceServers === null ? null : JSON.stringify(iceServers)
  const visible = useSyncExternalStore(onVisibility, pageVisible)
  // A connection to another computer, or one opened again as the page comes back, starts afresh: the last
  // one's picture is old, and it isn't live until the new one is.
  const target = visible ? desktop : null
  const [last, setLast] = useState(target)
  if (last !== target) {
    setLast(target)
    setStream(null)
    setPointer(null)
    setState("connecting")
  }

  useEffect(() => {
    if (servers === null || !visible || desktop === null) return
    const on = desktop
    let closed = false
    let timer = 0
    const ice: RTCIceServer[] = JSON.parse(servers)
    // A TURN server means the runtime's own addresses can't be reached, so only its relay is offered: the browser's
    // own addresses would be of no use, and its masked (.local) ones hold up the runtime's answer by a second.
    const peer = new RTCPeerConnection({
      iceServers: ice,
      iceTransportPolicy: ice.length ? "relay" : "all",
    })
    const retry = (state: LiveState = "retrying") => {
      if (closed) return
      closed = true
      channel.current = null
      peer.close()
      setState(state)
      if (state !== "taken")
        timer = window.setTimeout(
          () => setAttempt((count) => count + 1),
          RETRY_MS
        )
    }

    peer.addTransceiver("video", { direction: "recvonly" })
    const input = peer.createDataChannel("input")
    channel.current = input
    const ready = () => {
      if (
        !closed &&
        peer.connectionState === "connected" &&
        input.readyState === "open"
      )
        setState("live")
    }
    input.onopen = ready
    input.onclose = () => retry()
    input.onerror = () => retry()
    input.onmessage = (event) => {
      const message = JSON.parse(event.data)
      if (message.type === "pointer")
        setPointer(
          message.point && { x: message.point[0], y: message.point[1] }
        )
    }
    peer.ontrack = (event) => {
      // Play frames as soon as they arrive rather than buffering for smoothness: the desktop answers the
      // user's own clicks and keys, so delay shows more than an occasional stutter.
      const receiver = event.receiver as RTCRtpReceiver & {
        jitterBufferTarget?: number | null
      }
      if ("jitterBufferTarget" in receiver) receiver.jitterBufferTarget = 0
      setStream(event.streams[0] ?? new MediaStream([event.track]))
    }
    peer.onconnectionstatechange = () => {
      ready()
      if (["failed", "disconnected"].includes(peer.connectionState)) retry()
    }

    async function connect() {
      await peer.setLocalDescription(await peer.createOffer())
      await gathered(peer)
      // Without a candidate (the TURN server out of reach) the connection would never fail, only wait.
      if (!peer.localDescription!.sdp.includes("a=candidate:"))
        throw new Error("no ICE candidates")
      const answer = await api.live(on, peer.localDescription!.sdp)
      if (!closed) await peer.setRemoteDescription(answer)
    }
    connect().catch((error) =>
      retry(
        error instanceof ApiError && error.status === 409 ? "taken" : "retrying"
      )
    )

    return () => {
      closed = true
      window.clearTimeout(timer)
      channel.current = null
      peer.close()
    }
  }, [servers, attempt, visible, desktop])

  const send = useCallback((event: LiveInput) => {
    if (channel.current?.readyState === "open")
      channel.current.send(JSON.stringify(event))
  }, [])

  const again = useCallback(() => {
    setState("connecting")
    setAttempt((count) => count + 1)
  }, [])

  return { stream, state, send, pointer, again }
}
