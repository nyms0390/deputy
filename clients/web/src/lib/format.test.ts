import { describe, expect, it, vi } from "vitest"

import {
  connectionOf,
  describeAction,
  describeActions,
  formatDollars,
  formatDuration,
  greeting,
  problemOf,
  stepCode,
} from "@/lib/format"
import { en } from "@/locales/en"
import { zhHant } from "@/locales/zh-Hant"

vi.mock("@/lib/i18n", async () => {
  const { en } = await import("@/locales/en")
  return { t: () => en, locale: () => "en" }
})

describe("formatDuration", () => {
  it("rounds to the second and leaves a whole minute's or hour's zero out", () => {
    expect(
      [4.6, 60, 75, 3600, 3660].map((seconds) => formatDuration(seconds))
    ).toEqual(["5s", "1m", "1m 15s", "1h", "1h 1m"])
  })
})

describe("the approval card's question", () => {
  // The step as the runtime words it for the card (runtime desktop/reading.py): what it is, and nothing about why.
  const steps = [
    'Left click on button "Send" in "Weekly report - Mail"',
    "Run remove-item in C:\\work\\out",
    'Press delete on 2 selected items in "Reports"',
    'Click button "Place order" on https://shop.example.com/cart with the browser',
  ]

  it.each([
    ["en", en],
    ["zh-Hant", zhHant],
  ])("is one sentence around the step in %s", (_, locale) => {
    for (const step of steps) {
      for (const on of [null, "Office PC"]) {
        const question = locale.composer.approval.ask(step, on)
        expect(question).toContain(step)
        // One question: it ends once, and no sentence ends inside it.
        expect(question).toMatch(/[?？]$/)
        expect(question).not.toMatch(/[.。!！][?？]/)
        expect(question.match(/[?？]/g)).toHaveLength(1)
        expect(question).not.toMatch(/\bthe user\b/i)
      }
    }
  })
})

describe("describeAction", () => {
  it("leaves screen coordinates out", () => {
    expect(
      [
        describeAction("left_click", { coordinate: [850, 250] }),
        describeAction("double_click", {}),
        describeAction("zoom", { region: [152, 236, 1096, 612] }),
        describeAction("left_click_drag", {
          start_coordinate: [1, 2],
          coordinate: [3, 4],
        }),
        describeAction("mouse_move", { coordinate: [5, 6] }),
      ].map((action) => action.label)
    ).toEqual(["Click", "Double-click", "Zoom in", "Drag", "Move the pointer"])
  })

  it("marks where typed text goes on to a new line", () => {
    expect(describeAction("type", { text: "a\nb\r\nc" }).label).toBe(
      "Type “a ↵ b ↵ c”"
    )
  })
})

describe("describeActions", () => {
  it("says each kind once, in the order it first came, a batch's actions each", () => {
    expect(
      describeActions([
        { tool: "left_click", args: {} },
        {
          tool: "computer_batch",
          args: { actions: [{ action: "type" }, { action: "key" }] },
        },
        { tool: "double_click", args: {} },
        { tool: "key", args: {} },
      ])
    ).toBe("Clicked, typed text, pressed keys")
    expect(describeActions([{ tool: "bash", args: {} }])).toBe("Ran commands")
  })

  it("says file copies and Windows commands in words, not by their tools' names", () => {
    expect(
      describeActions([
        { tool: "copy_from_folder", args: { paths: ["a.xlsx"], to: "a.xlsx" } },
        { tool: "run_command", args: { command: "dir" } },
        { tool: "copy_to_folder", args: { paths: ["a.xlsx"] } },
      ])
    ).toBe("Copied files, ran commands")
  })

  it("says a window read in words, by the text looked for, and shows what it told", () => {
    expect(
      describeActions([
        { tool: "read_ui", args: {} },
        { tool: "run_command", args: {} },
      ])
    ).toBe("Read a window, ran commands")
    expect(describeAction("read_ui", {}).label).toBe("Read the window")
    expect(describeAction("read_ui", { find: "Save" }).label).toBe(
      "Look for “Save” in the window"
    )
    expect(
      describeAction("read_ui", { find: `Save\n${"x".repeat(60)}` }).label
    ).toMatch(/^Look for “Save.{36,40}” in the window$/)
    expect(stepCode("read_ui", {}, 'window "Notes" (640, 375)')?.output).toBe(
      'window "Notes" (640, 375)'
    )
  })

  it("says a skill read in words, by the skill's name and the file", () => {
    const args = { name: "windows-basics" }
    expect(
      describeActions([
        { tool: "read_skill", args },
        { tool: "key", args: {} },
      ])
    ).toBe("Read a skill, pressed keys")
    expect(describeAction("read_skill", args).label).toBe(
      "Read the skill “windows-basics”"
    )
    expect(
      describeAction("read_skill", { ...args, file: "references/keys.md" })
        .label
    ).toBe("Read references/keys.md of the skill “windows-basics”")
  })
})

describe("a view_image step", () => {
  it("says the files, and a PDF's pages as ranges", () => {
    expect(
      describeAction("view_image", { paths: ["a.png", "b.jpg"], pages: null })
        .label
    ).toBe("View a.png, b.jpg")
    expect(
      describeAction("view_image", { paths: ["scan.pdf"], pages: [2, 3, 4] })
        .label
    ).toBe("View scan.pdf, pages 2–4")
    expect(
      describeAction("view_image", {
        paths: ["/workspace/0a1b2c/attachments/scan.pdf"],
        pages: [3, 4, 5],
      }).label
    ).toBe("View attachments/scan.pdf, pages 3–5")
    // As recorded before a call took several files.
    expect(describeAction("view_image", { path: "a.png" }).label).toBe(
      "View a.png"
    )
  })
  it("opens to the call as it was made", () => {
    expect(
      stepCode("view_image", {
        paths: ["/workspace/0a1b2c/attachments/scan.pdf"],
        pages: [3, 4, 5],
      })
    ).toEqual({
      code: "paths: /workspace/0a1b2c/attachments/scan.pdf\npages: 3–5",
      output: "",
    })
  })
})

describe("a file copy step", () => {
  const label = (tool: string, args: Record<string, unknown>) =>
    describeAction(tool, args).label

  it("says the file by its own name, and which way it went", () => {
    expect(
      label("copy_from_folder", {
        paths: ["attachments/sales.xlsx"],
        to: "Documents/sales.xlsx",
      })
    ).toBe("Copy sales.xlsx to the computer")
    expect(
      label("copy_to_folder", { paths: ["C:\\Users\\me\\sales.xlsx"] })
    ).toBe("Copy sales.xlsx from the computer")
    // A folder written with its last slash; and a call as recorded before it took several files.
    expect(label("copy_to_folder", { paths: ["Documents/split/"] })).toBe(
      "Copy split from the computer"
    )
    expect(label("copy_to_folder", { path: "Documents/a.txt" })).toBe(
      "Copy a.txt from the computer"
    )
  })

  it("names up to three files, and of more the first two and how many are left", () => {
    const copy = (paths: string[], say = en.actions) =>
      describeAction("copy_to_folder", { paths }, say).label
    expect(copy(["a", "b", "c"])).toBe("Copy a, b, c from the computer")
    expect(copy(["a", "b", "c", "d", "e"])).toBe(
      "Copy a, b and 3 more from the computer"
    )
    expect(copy(["a", "b", "c", "d", "e"], zhHant.actions)).toBe(
      "從電腦複製 a、b 等 5 個項目"
    )
  })

  it("says the working folder itself, which has no name to show, as all files", () => {
    for (const path of [".", "./", "/workspace/0a1b2c", "/workspace/0a1b2c/"])
      expect(label("copy_from_folder", { paths: [path], to: "D:\\b" })).toBe(
        "Copy all files to the computer"
      )
  })

  it("puts a space in Chinese only between Chinese and what is not", () => {
    const copy = (paths: string[]) =>
      describeAction("copy_from_folder", { paths }, zhHant.actions).label
    expect(copy(["a.txt"])).toBe("複製 a.txt 到電腦")
    expect(copy(["a", "b", "c", "d"])).toBe("複製 a、b 等 4 個項目到電腦")
    expect(copy(["."])).toBe("複製所有檔案到電腦")
  })

  it("opens to the full paths and where each copy is", () => {
    const args = {
      paths: ["Documents/a.txt", "Documents/b.txt"],
      to: "split",
    }
    expect(
      stepCode("copy_to_folder", args, "Copied 2 files:\nsplit/a.txt\n")
    ).toEqual({
      code: "paths: Documents/a.txt, Documents/b.txt\nto: split",
      output: "Copied 2 files:\nsplit/a.txt",
    })
    // Failed, its first line is the error, shown apart: what was copied before it follows.
    expect(
      stepCode(
        "copy_to_folder",
        args,
        "Not copied: the disk is full.\nCopied before that:\nsplit/a.txt",
        true
      )?.output
    ).toBe("Copied before that:\nsplit/a.txt")
  })
})

describe("a browser step", () => {
  const label = (tool: string, args = {}, targets: string[] = [], say = en) =>
    describeAction(`browser_${tool}`, args, say.actions, targets).label

  it("names the element it acts on, where the page gave it a name", () => {
    const fill = { uid: "2_2", value: "ana@example.com" }
    expect(label("click", { uid: "2_4" }, ["Sign in"])).toBe("Click “Sign in”")
    expect(label("click", { uid: "2_4", dblClick: true }, ["Q3"])).toBe(
      "Double-click “Q3”"
    )
    expect(label("fill", fill, ["Email"])).toBe(
      "Type “ana@example.com” in “Email”"
    )
    expect(label("click", { uid: "2_4" }, [""])).toBe("Click on the page")
    expect(label("fill", fill)).toBe("Type “ana@example.com”")
  })

  it("names up to three fields of a form, of more two, and counts them when one is unknown", () => {
    const form = (targets: string[]) =>
      [en, zhHant].map((say) =>
        label(
          "fill_form",
          { elements: targets.map((_, n) => ({ uid: `1_${n}`, value: "x" })) },
          targets,
          say as typeof en
        )
      )
    expect(form(["Name", "Team", "Date"])).toEqual([
      "Fill in “Name”, “Team”, “Date”",
      "填寫「Name」「Team」「Date」",
    ])
    expect(form(["Name", "Team", "Date", "Site"])).toEqual([
      "Fill in “Name”, “Team” and 2 more",
      "填寫「Name」「Team」等 4 個欄位",
    ])
    expect(form(["Name", ""])).toEqual(["Fill in 2 fields", "填寫 2 個欄位"])
  })

  it("says a page by its site, and an address without one as it is", () => {
    expect(label("new_page", { url: "https://example.com/a?b=c" })).toBe(
      "Open example.com"
    )
    expect(
      label("navigate_page", { type: "url", url: "http://10.0.0.1:81/x" })
    ).toBe("Go to 10.0.0.1:81")
    expect(label("new_page", { url: "about:blank" })).toBe("Open about:blank")
    expect(label("navigate_page", { type: "back" })).toBe("Go back a page")
  })

  it("says what it waits for", () => {
    expect(label("wait_for", { text: ["Welcome", "Error"] })).toBe(
      "Wait for “Welcome” or “Error”"
    )
  })

  it("joins the kinds of the other steps in a group's title", () => {
    expect(
      describeActions(
        ["browser_new_page", "browser_navigate_page", "browser_click"]
          .concat("left_click", "browser_fill_form", "browser_evaluate_script")
          .map((tool) => ({ tool, args: {} }))
      )
    ).toBe("Opened pages, clicked, filled in forms, ran scripts")
  })

  it("opens on its call, without the tab's number, and its result", () => {
    expect(
      stepCode(
        "browser_evaluate_script",
        { pageId: 1, function: "() => 18" },
        "18\n"
      )
    ).toEqual({ code: "() => 18", output: "18" })
    expect(
      stepCode(
        "browser_click",
        {
          pageId: 1,
          uid: "2_4",
        },
        "Error: gone\nTake a new snapshot.",
        true
      )
    ).toEqual({ code: "uid: 2_4", output: "Take a new snapshot." })
    expect(stepCode("browser_list_pages", {}, "1: example.com")).toEqual({
      code: "",
      output: "1: example.com",
    })
  })
})

describe("an OCR step", () => {
  it("says the file, its pages as ranges and where the text was saved", () => {
    expect(
      describeAction("ocr", {
        path: "attachments/scan.pdf",
        pages: [1, 2, 3, 7, 9, 10],
        save_to: "scan.txt",
      }).label
    ).toBe(
      "Read text in attachments/scan.pdf, pages 1–3, 7, 9–10, saved to scan.txt"
    )
    expect(describeAction("ocr", { path: "a.png" }).label).toBe(
      "Read text in a.png"
    )
    expect(describeAction("ocr", { region: [0, 0, 9, 9] }).label).toBe(
      "Read text on the screen"
    )
  })

  it("opens to the call and the text it read", () => {
    expect(
      stepCode(
        "ocr",
        { path: "scan.pdf", pages: [1, 2, 3, 9], mode: "text", save_to: null },
        "Page 1:\nInvoice\n"
      )
    ).toEqual({
      code: "path: scan.pdf\npages: 1–3, 9\nmode: text",
      output: "Page 1:\nInvoice",
    })
  })
})

describe("stepCode", () => {
  it("shows a command with what it printed, exit code 0 left out", () => {
    expect(
      stepCode(
        "bash",
        { script: "python3 a.py" },
        "Exit code 0.\n總和：76127\n"
      )
    ).toEqual({ code: "python3 a.py", output: "總和：76127" })
    expect(stepCode("bash", { script: "false" }, "Exit code 1.\n")).toEqual({
      code: "false",
      output: "Exit code 1.",
    })
  })

  it("keeps what a stopped command printed, its error line shown apart", () => {
    expect(
      stepCode(
        "bash",
        { script: "python3 slow.py" },
        "Stopped: it ran for more than 120 seconds. What it printed:\n已處理 1000 列\n",
        true
      )
    ).toEqual({ code: "python3 slow.py", output: "已處理 1000 列" })
    expect(
      stepCode("bash", { script: "rm -r data" }, "Not executed: refused.", true)
    ).toEqual({ code: "rm -r data", output: "" })
  })

  it("shows a file written as its content", () => {
    expect(
      stepCode("write_file", { path: "a.py", content: "print(1)\n" }, "Wrote")
    ).toEqual({ code: "print(1)\n", output: "" })
  })

  it("shows nothing for other steps", () => {
    expect(stepCode("left_click", { x: 1, y: 2 }, "ok")).toBeNull()
  })
})

describe("formatDollars", () => {
  it("shows an amount too small to round to a hundredth of a cent as under one, and nothing as zero", () => {
    expect(formatDollars(0.00003)).toBe("<$0.0001")
    expect(formatDollars(0.00007)).toBe("$0.0001")
    expect(formatDollars(0)).toBe("$0.0000")
    expect(formatDollars(12.345)).toBe("$12.35")
  })
})

describe("greeting", () => {
  const at = (hour: number, minute = 0) => new Date(2026, 9, 19, hour, minute)

  it("greets by the time of day, each from its first minute", () => {
    expect(greeting(at(4, 59))).toBe("Up late? What can I help with?")
    expect(greeting(at(5))).toBe("Good morning. What can I help with?")
    expect(greeting(at(12))).toBe("Good afternoon. What can I help with?")
    expect(greeting(at(18))).toBe("Good evening. What can I help with?")
    expect(greeting(at(23, 59))).toBe("Good evening. What can I help with?")
    expect(greeting(at(0))).toBe("Up late? What can I help with?")
  })
})

describe("a computer's connection", () => {
  const up = { computer: { connected: true, detail: "up", final: false } }
  const down = { computer: { connected: false, detail: "gone", final: false } }

  it("is in use, not connected, while another user has it", () => {
    expect(connectionOf({ ...up, in_use: true })).toMatchObject({
      connected: false,
      inUse: true,
    })
    expect(problemOf(up, false)).toBeNull()
  })

  it("is the computer's own, and no problem while it is reached", () => {
    expect(connectionOf(up).connected).toBe(true)
    expect(connectionOf(down).connected).toBe(false)
    expect(problemOf(up, false)).toBeNull()
    expect(problemOf(down, false)).toEqual({
      code: "E-DESKTOP",
      detail: "gone",
    })
  })

  it("is no problem while no computer is connected", () => {
    expect(problemOf(null, false)).toBeNull()
  })

  it("is the service's while the runtime cannot be reached", () => {
    expect(problemOf(null, true)).toEqual({ code: "E-SERVICE", detail: "" })
    expect(problemOf(up, true)).toEqual({ code: "E-SERVICE", detail: "" })
  })
})
