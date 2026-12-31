import attachmentLimits from "@/lib/attachment-limits.json"
import type { Messages } from "@/locales/zh-Hant"

// The interface's words in English.

// Which way a scroll goes, as the phrase puts it.
const SCROLL: Record<string, string> = {
  up: "up ",
  down: "down ",
  left: "left ",
  right: "right ",
}

export const en: Messages = {
  common: {
    close: "Close",
    loading: "Loading",
    copy: "Copy",
    copyDetails: "Copy error details",
    copied: "Copied",
    cancel: "Cancel",
  },

  // The user's own skills (lib/skills.ts): a proposal's card in the conversation, and the settings page.
  skills: {
    fresh: "New skill",
    change: "Change",
    systems: { windows: "Windows", linux: "Linux" },
    anySystem: "Any system",
    whole: "Whole skill",
    unchanged: (count: number) =>
      count === 1 ? "1 more line unchanged" : `${count} more lines unchanged`,
    stale:
      "This skill changed after it was proposed. Decline this and ask again.",
    note: "Agents follow a saved skill in later tasks.",
    decline: "Decline",
    save: "Save skill",
    saveChange: "Save change",
    saved: "Saved the skill ",
    declined: "Declined the skill ",
    proposed: "Proposed the skill ",
    failed: "Couldn't change the skill. Try again.",
    waiting: "Waiting for you",
    review: "Review",
    yours: "Your skills",
    yoursNote:
      "Instructions the agents read when their work matches a skill's description.",
    empty: "No skills yet",
    emptyHint:
      "After a task goes the way you want, ask the assistant to keep it as a skill. Nothing is saved until you save it.",
    loadFailed: "Couldn't load skills.",
    on: (name: string) => `Use ${name}`,
    view: "View",
    delete: "Delete",
    deleteAsk: (name: string) => `Delete “${name}”?`,
    deleteDetail: "The skill and its files are deleted. This can't be undone.",
  },

  signedOut: {
    token: "Sign in needed",
    tokenHow:
      "Open this page with the sign-in link the runtime printed when it started.",
    proxy: "Couldn't confirm who you are",
    proxyHow: "Go back through your sign-in page.",
  },

  dates: {
    justNow: "just now",
  },
  duration: (minutes, seconds) =>
    minutes
      ? seconds
        ? `${minutes}m ${seconds}s`
        : `${minutes}m`
      : `${seconds}s`,
  durationHours: (hours, minutes) =>
    minutes ? `${hours}h ${minutes}m` : `${hours}h`,

  sidebar: {
    title: "Sidebar",
    description: "Tasks",
    new: "New chat",
    search: "Search",
    signOut: "Sign out",
    loadFailed: "Couldn't load conversations",
    running: "Running",
    needsAttention: "Needs you",
    unread: "New reply",
    failed: "Failed",
    more: "More",
    renameConversation: "Rename",
    deleteConversation: "Delete",
    project: "Project",
    removeFromProject: (project) => `Remove from ${project}`,
    deleted: "Conversation deleted",
    deletedProject: (project) => `Project ${project} deleted`,
    // The deleted notice's button, and the memory notice's (memory/notices.tsx).
    restore: "Undo",
    projects: "Projects",
    recents: "Recents",
    newProject: "New project",
    newInProject: "New conversation in this project",
    noChats: "No chats",
    showMore: "Show more",
    projectName: "Project name",
    create: "Create",
    newReplies: (count) =>
      count === 1 ? "1 new reply" : `${count} new replies`,
    renameProject: "Rename",
    // A project's menu: the notes the agent keeps for its conversations only, in a dialog titled with its name.
    projectMemory: "Memory",
    projectMemoryTitle: (project: string) => `Memory in ${project}`,
    projectMemoryNote: "Used only in this project's conversations.",
    projectMemoryEmpty: "No notes in this project yet",
    projectMemoryEmptyHint:
      "What the agent learns in this project's conversations that only matters here is kept here.",
    deleteProject: "Delete",
    deleteProjectAsk: (project) =>
      `Delete ${project} and all its conversations?`,
    resize: "Resize the sidebar",
    toggle: "Toggle the sidebar",
    expand: "Expand the sidebar",
  },

  chats: {
    search: "Search",
    none: "No matches",
    // The search's sections.
    actions: "Quick actions",
    chats: "Chats",
  },

  home: {
    // The heading, by the time of day (greeting in format.ts).
    greeting: {
      morning: "Good morning. What can I help with?",
      afternoon: "Good afternoon. What can I help with?",
      evening: "Good evening. What can I help with?",
      night: "Up late? What can I help with?",
    },
    suggestions: [
      {
        label: "Polish a supplier reply",
        goal: 'Make this reply to a supplier more polite: "Your quote is too expensive. Can you lower the price?"',
      },
      {
        label: "Draw a rocket in Paint",
        goal: "Open Paint, draw a rocket blasting off, and save the picture to the desktop.",
      },
      {
        label: "Summarize a PDF and count primes",
        goal: "Open any PDF on the desktop and summarize it. Meanwhile, count the primes from 1 to 10,000 and add them up, then type both numbers into Notepad without saving.",
      },
    ],
    placeholderNew: "Ask anything",
    placeholderNext: "What next?",
    busy: "Another task is using the desktop",
    conversationBusy: "Still working on your last message",
    cantContinue: "Can't continue; start a new chat",
    deleted: "Conversation not found",
    offline: "Can't reach the service. Try again.",
    blockedOffline: "Can't reach the service right now",
    showPlan: "Show the plan",
    hidePlan: "Hide the plan",
    openConversation: "Open",
    waitingApproval: "The agent needs your approval",
    replied: "The agent replied",
  },

  composer: {
    goal: "Task goal",
    // The list a typed @ opens: the computers a message may name, then adding files.
    mention: "Mention",
    stop: "Stop",
    start: "Start the task",
    send: "Send",
    // On the send button while a message is still on its way to the runtime, after a moment.
    sending: "Sending",
    queue: "Queue",
    withdraw: "Delete",
    attachments: {
      add: "Add photos or files",
      remove: (name: string) => `Remove ${name}`,
      uploading: "Uploading",
      retry: "Upload again",
      open: (name: string) => `View ${name}`,
      more: (count: number) => `${count} more`,
      fold: "Show less",
      // Files dragged over the page.
      drop: "Drop to attach",
      dropHint: `Up to ${attachmentLimits.filesPerMessage} files, each up to ${attachmentLimits.fileMiB} MB`,
      size: `A file can be at most ${attachmentLimits.fileMiB} MB`,
      // A file card's kind, for a name with no extension.
      file: "File",
      // An upload that failed: one that can go if tried again, and one that cannot be read at all.
      failed: (name: string) => `${name} didn't upload. Try again.`,
      unreadable: (name: string) => `Couldn't read ${name}`,
      many: (count: number) => `A message can have at most ${count} files`,
      folder: "Can't attach a folder. Zip it first.",
    },
    approval: {
      ask: (consequence, on) =>
        on
          ? `Allow the agent, on ${on}, to: ${consequence}?`
          : `Allow the agent to: ${consequence}?`,
      approve: "Allow once",
      decline: "Decline",
      placeholder: "Or tell the agent what to do instead",
      fact: (consequence, on) =>
        on ? `On ${on}: ${consequence}` : consequence,
      reviewed: (said) => `Auto review: ${said}`,
      plain: "This step needs your OK before it runs.",
      olderFiles: (older, count) =>
        count === 1
          ? "This file is older than this task, and your message doesn’t name it."
          : `${older} of these ${count} files are older than this task, and your message doesn’t name them.`,
      unlisted:
        "The computer could not list which files this step removes or replaces.",
      always: "Always allow…",
      alwaysConfirm: "Always allow",
      back: "Back",
      saveTo: "Save to",
      holder: {
        user: "Your allow list",
        project: "This project’s allow list",
      },
      saved: {
        user: "Added to your allow list",
        project: "Added to this project’s allow list",
      },
      already: {
        user: "Already on your allow list",
        project: "Already on this project’s allow list",
      },
      undo: "Undo",
      undoFailed: "Couldn’t remove the entry from the allow list",
      files: {
        older: (count) => `Older than this task · ${count}`,
        made: (count) => `Made in this task · ${count}`,
        olderAtLeast: (count) => `Older than this task · at least ${count}`,
        madeAtLeast: (count) => `Made in this task · at least ${count}`,
        more: (count) =>
          count === 1
            ? "and 1 more file, not listed by name"
            : `and ${count} more files, not listed by name`,
        listedFor: "Listed by the computer for",
      },
      entry: {
        title: "Always allow, without asking",
        clickOn: "Click on",
        element: (role, name) => `${role} “${name}”`,
        window: "Window",
        program: "Program",
        commands: (count) => (count === 1 ? "Command" : "Commands"),
        runIn: "Run in",
        site: "Site",
        copyInto: "Copy into",
        clickNote:
          "A click that matches all three runs without asking, in every task of yours.",
        commandNote: (count) =>
          count === 1
            ? "Any command made of only this one, run in this folder, runs without asking, whatever files and targets it names: later runs are not listed first, older files included."
            : "Any command made of only these, run in this folder, runs without asking, whatever files and targets it names.",
        siteNote: "Every browser step on this site runs without asking.",
        copyNote: "Files copied into this folder are copied without asking.",
      },
    },
    takeover: {
      ask: (reason, on) =>
        on
          ? `The agent needs you to take over ${on}: ${reason}`
          : `The agent needs you to take over: ${reason}`,
      skip: "Skip",
      skipFailed: "Couldn't skip",
    },
  },

  connection: {
    offline: "Can't reach the service",
    offlineDetail: "Reconnecting…",
    offlineNotice: "Can't reach the service. Reconnecting…",
    reconnecting: "Connection lost, reconnecting…",
    connected: "Desktop connected",
    disconnected: "Desktop not connected",
    inUse: "Another user is using this computer",
  },

  actions: {
    clicks: {
      left_click: "Click",
      right_click: "Right-click",
      middle_click: "Middle-click",
      double_click: "Double-click",
      triple_click: "Triple-click",
    },
    screenshot: "Take a screenshot",
    zoom: "Zoom in",
    drag: "Drag",
    move: "Move the pointer",
    mouseDown: "Press the left button",
    mouseUp: "Release the left button",
    cursorPosition: "Find the pointer",
    scroll: (direction, amount) =>
      `Scroll ${SCROLL[direction] ?? ""}by ${amount}`,
    type: (text) => `Type “${text}”`,
    key: (keys, repeat) => `Press ${keys}${repeat}`,
    holdKey: (key, seconds) => `Hold ${key} for ${seconds}s`,
    wait: (seconds) => `Wait ${seconds}s`,
    requestTakeover: (reason) =>
      reason ? `Ask you to take over: ${reason}` : "Ask you to take over",
    plan: { read: "Read the plan", finished: "Finished a step" },
    code: {
      run: "Run a command",
      write: (path) => `Write ${path}`,
      view: (paths, pages) => `View ${paths}${pages ? `, pages ${pages}` : ""}`,
      ocr: (path, pages, saved) =>
        `Read text in ${path}${pages ? `, pages ${pages}` : ""}${saved ? `, saved to ${saved}` : ""}`,
    },
    ocrScreen: "Read text on the screen",
    window: (find) =>
      find ? `Look for “${find}” in the window` : "Read the window",
    skill: (name, file) =>
      file ? `Read ${file} of the skill “${name}”` : `Read the skill “${name}”`,
    copy: {
      all: "all files",
      files: (names, count) =>
        names.join(", ") +
        (count > names.length ? ` and ${count - names.length} more` : ""),
      toComputer: (files) => `Copy ${files} to the computer`,
      fromComputer: (files) => `Copy ${files} from the computer`,
    },
    browser: {
      open: (site) => `Open ${site}`,
      goTo: (site) => `Go to ${site}`,
      back: "Go back a page",
      forward: "Go forward a page",
      reload: "Reload the page",
      listTabs: "List the open tabs",
      switchTab: "Switch tab",
      read: "Read the page",
      waitFor: (texts) =>
        `Wait for ${texts.map((text) => `“${text}”`).join(" or ")}`,
      click: (name, double) =>
        `${double ? "Double-click" : "Click"} ${name ? `“${name}”` : "on the page"}`,
      typeIn: (text, name) => `Type “${text}” in “${name}”`,
      fillIn: (names, count) =>
        `Fill in ${names.map((name) => `“${name}”`).join(", ")}` +
        (count > names.length ? ` and ${count - names.length} more` : ""),
      fillFields: (count) =>
        count === 1 ? "Fill in 1 field" : `Fill in ${count} fields`,
      script: "Run a script on the page",
      accept: "Accept the page's dialog",
      dismiss: "Dismiss the page's dialog",
    },
    // What a group of steps did, each kind once: "Clicked, typed text, pressed keys".
    kinds: {
      plan: "read the plan",
      click: "clicked",
      drag: "dragged",
      move: "moved the pointer",
      look: "looked at the screen",
      type: "typed text",
      key: "pressed keys",
      scroll: "scrolled",
      wait: "waited",
      takeover: "asked you to take over",
      run: "ran commands",
      write: "wrote files",
      copy: "copied files",
      view: "looked at images",
      read: "read text",
      window: "read a window",
      skill: "read a skill",
      openPage: "opened pages",
      readPage: "read pages",
      tab: "switched tabs",
      form: "filled in forms",
      script: "ran scripts",
      dialog: "answered dialogs",
    },
    kindList: (kinds: string[]) => {
      const list = kinds.join(", ")
      return list.charAt(0).toUpperCase() + list.slice(1)
    },
  },

  notes: {
    userControl: "You took over the desktop; the agent is paused.",
    controlReturned: (duration) =>
      `Control is back (you had it for ${duration}); the agent looks at the screen again and carries on.`,
    interrupted: (action) =>
      `The last run stopped during ${action}; whether that action happened is unknown.`,
    stuck: (actions) =>
      `Stopped: the last ${actions} actions didn't change the screen.`,
    gone: (duration) =>
      `Stopped: the desktop didn't reconnect within ${duration}.`,
    declined: (steps) => `Stopped: you declined ${steps} of its steps.`,
    unusable:
      "Stopped: couldn't reach the desktop, so the agent could neither see nor use it.",
    runnerUnusable: "Stopped: couldn't reach the code runner.",
    compacted: "Summarized the conversation so far to make room",
  },

  run: {
    question: {
      recommended: "Recommended",
      typeBelow: "Reply in the message box.",
      placeholder: "Type your answer",
      pickMany: "Choose any",
      picked: (count: number) => `${count} selected`,
      list: (labels: string[]) => labels.join(", "),
      pressEnterMany: "Pick your answers and send, or type your own",
      pressEnter: "Pick an answer, or type your own",
    },
    // What the main agent remembered (under its reply) and the notes a task opened with (in the task).
    memory: {
      remembered: "Remembered",
      updated: "Memory updated",
      rememberedMany: (count: number) => `Remembered ${count}`,
      deleted: (note: string) => `Deleted: ${note}`,
      used: (count) =>
        count === 1
          ? "Used 1 note from memory"
          : `Used ${count} notes from memory`,
      usedTitle: "Used from memory",
      failed: "Couldn't change memory. Try again.",
    },
    work: {
      working: "Working",
      failed: "Didn't finish",
      stopped: "Stopped",
      takenBack: "Stopped: the computer's owner took it back",
      holdRanOut:
        "Stopped: the time one user may keep this shared computer ran out",
      paused: "You're in control; the agent is paused",
      operated: (time) => `You had control for ${time}`,
      tookOver: "You took over the desktop",
      reconnecting: "Reconnecting to the desktop",
      wasOffline: (time) => `Desktop was disconnected for ${time}`,
      gaveUp: (time) => `The desktop didn't reconnect within ${time}`,
      waiting: {
        answer: "Waiting for an answer",
        approval: "Waiting for your OK",
        takeover: "Waiting for you to take over",
        control: "You're in control",
        desktop: "Waiting for the desktop",
      },
      live: "Open the live view",
    },
    agents: {
      working: (count: number) =>
        count === 1 ? "1 agent working" : `${count} agents working`,
      worked: (count: number) => `${count} agents worked`,
      done: (count: number) => `${count} done`,
    },
    thinking: "Thinking",
    plan: "Plan", // the steps the main agent listed for the work
    busy: {
      model: "Thinking about the next step",
    },
    skipped: {
      userControl: "Not run: you had control",
      userActed:
        "Not run: you just used the desktop, so the agent decides again from the new screen",
      screenChanged:
        "Not run: the screen changed, so the agent decides again from the new screen",
      disconnected: "Not run: the desktop is disconnected",
      declined: "Not run: you declined this step",
      heldBack: "Not run: nobody was watching to approve it",
      tookControl: "Not run: you took this step over",
      desktopBusy: "Not run: another conversation is using the desktop",
      taskLimit: "Not run: the same work goes to the computer twice at most",
      computerInUse: "Not run: another task is using the computer",
      tooManyTasks: "Not run: six tasks are already running",
      desktopNotReset:
        "Not run: the shared computer could not be cleared of the last user's work",
    },
    usage: "Usage",
    about: {
      cost: "Cost",
      searches: "Web searches",
      took: "Time",
      unknown: "Unknown",
      details: "Usage details",
      total: "Total",
      input: "Input",
      cached: "Cache read",
      cacheWrite: "Cache write",
      output: "Output",
    },
    confirm: {
      approved: "You approved this step",
      autoApproved: (reason) =>
        reason
          ? `Auto review allowed this step: ${reason}`
          : "Auto review allowed this step",
      reviewing: "Auto review is checking this step",
      unanswered: "No answer, so this step didn't run",
    },
    settled: {
      user: (what) =>
        what
          ? `You always allow this: ${what.charAt(0).toLowerCase()}${what.slice(1)}`
          : "On your allow list",
      project: "Allowed by this project’s allow list",
      deployment: "Allowed by this deployment’s allow list",
      file: "Changed only files this task made, or files you named",
      reused: "Same step as one auto review allowed earlier in this task",
      held: "Not run: nobody was watching to approve it",
      heldReviewed:
        "Not run: auto review did not pass it, and nobody was watching",
    },
    unattended: {
      title: (count) =>
        count === 1 ? "1 step was not run" : `${count} steps were not run`,
      nobody: "Nobody was watching, so nobody was asked",
      reviewed: (said) => `Auto review: ${said}`,
      always: "Always allow…",
      addTo: "Your allow list",
      files: (count) => (count === 1 ? "1 file" : `${count} files`),
      ran: (ran, looked, acted, approved) =>
        `${ran === 1 ? "1 step ran" : `${ran} steps ran`}, ${
          approved === 0
            ? "none seen by a person"
            : `${approved} approved by a person`
        }: ${looked} only looked or read, ${acted} acted`,
      rows: {
        safe: "Only looked, selected or read",
        safeNote: "built-in safe list",
        file: "Changed files this task made, or files you named",
        allow: "On an allow list",
        allowBy: {
          user: (count) => `yours ${count}`,
          project: (count) => `this project ${count}`,
          deployment: (count) => `this deployment ${count}`,
        },
        join: ", ",
        review: "Passed by auto review",
        reused: "Same step as one auto review passed earlier",
        asked: "Asked a person",
        held: "Not run",
      },
    },
    enlarge: (label) => `Enlarge: ${label}`,
    agentAsks: "The agent needs you to take over",
    workedFor: (time) => `Worked for ${time}`,
    errors: {
      "E-DESKTOP":
        "Couldn't reach the desktop, so the agent could neither see nor use it.",
      "E-MODEL-KEY":
        "The model service didn't accept the API key. Ask your admin to check it.",
      "E-MODEL-LIMIT":
        "The model service's usage limit was reached. Try again later.",
      "E-MODEL-DOWN":
        "The model service is busy or having problems. Try again later.",
      "E-CONTEXT-FULL":
        "This conversation got longer than the model can read at once. Start a new conversation to go on.",
      "E-MODEL-REQUEST": "The model service turned down the request.",
      "E-CALL-LIMIT":
        "The agent called the model too many times without replying, so it was stopped.",
      "E-UNKNOWN": "Something unexpected went wrong.",
    },
    scrollToLatest: "Scroll to the latest",
    notFound: "Can't show this conversation",
    loadFailed: "Couldn't load this conversation",
  },

  screenshots: {
    previous: "Previous",
    next: "Next",
  },

  tabs: {
    title: "Tabs",
    description: "The computer's live view and attachment previews",
    show: "Show tabs",
    hide: "Hide tabs",
    resize: "Resize tabs",
    expand: "Expand tabs",
    shrink: "Shrink tabs",
    computer: "Computer",
    computerWith: (name, connection) => `${name}, ${connection}`,
    closeFile: (name) => `Close ${name}`,
    download: "Download",
    zoom: "Zoom",
    fit: "Zoom to fit",
    loadFailed: "Couldn't load this file",
    pageFailed: "Couldn't show this page",
    truncated: "Showing the first 256 KB",
  },

  markup: {
    start: "Mark up",
    pen: "Pen",
    shape: "Shapes",
    comment: "Comment",
    color: "Color",
    rect: "Rectangle",
    ellipse: "Ellipse",
    arrow: "Arrow",
    colors: {
      red: "Red",
      yellow: "Yellow",
      green: "Green",
      blue: "Blue",
      black: "Black",
    },
    undo: "Undo",
    redo: "Redo",
    add: "Add to chat",
    done: "Done",
    commentPlaceholder: "Add a comment…",
    saveComment: "Save",
    deleteComment: "Delete comment",
    commentNumber: (number) => `Comment ${number}`,
    discard: {
      title: "Discard markup?",
      body: "What you drew won't be kept.",
      confirm: "Discard",
    },
    busy: "Add it once this task is done",
    answerFirst: "Answer the agent first, then add it",
    failed: "Couldn't make the marked-up image",
    finishFirst:
      "This picture has markup that isn't applied: choose Done to keep it or Cancel to drop it",
  },

  liveView: {
    label: "Live view",
    keyboard: "Keyboard input for the desktop",
    keyboardButton: "Keyboard",
    takeOverFirst: "Take over to use it",
    takeoverFailed: "Couldn't take over",
    returnFailed: "Couldn't return control",
    unavailable: "The desktop is unavailable",
    recovering: "Reconnecting",
    stillDown: "Still not back? Send the error details to your admin.",
    none: "No computer connected",
    openSettings: "Open settings",
    exitFullscreen: "Exit full screen",
    holdFullscreen: "Hold for full screen",
    connecting: "Connecting…",
    inUse: "Another user is using this computer",
    tryAgain: "Try again",
    agent: "Your agent has\u00a0",
    you: "You're in\u00a0",
    control: "control",
    takeOver: "Take over",
    takingOver: "Taking over…",
    returningControl: "Returning control…",
    returnControl: "Return control",
  },

  settings: {
    title: "Settings",
    pages: "Settings pages",
    general: "General",
    account: "Account",
    userId: "User ID",
    accountLoadFailed: "Couldn't load your account.",
    signInNone: "On this computer, no sign-in",
    signInToken: "Access token",
    signInProxy: "Sign-in proxy",
    appearance: "Appearance",
    computers: "Computers",
    model: "Models",
    language: "Language",
    autoLanguage: "Auto-detect",
    mode: "Mode",
    modes: { system: "System", light: "Light", dark: "Dark" },
    theme: "Theme",
    defaultTheme: "Default",
    accent: "Accent",
    background: "Background",
    foreground: "Text",
    customColors: "Custom colors",
    codeRunner: "Code runner",
    ocrService: "OCR service",
    computer: {
      loadFailed: "Couldn't load the computers.",
      saveFailed: "Couldn't save the computer",
      deleteFailed: "Couldn't delete the computer",
      busy: "A task is using this computer",
      disconnectFailed: "Couldn't disconnect",
      deleteAsk: (name: string) => `Delete “${name}”?`,
      // Whether it is connected, and whether it has a saved password or Windows Tools URL.
      deleteDetail: (connected: boolean, secrets: boolean) =>
        `${connected ? "It's disconnected first. " : ""}${secrets ? "Its saved password and Windows Tools URL go with it. " : ""}This can't be undone.`,
      add: "Add computer",
      edit: "Edit computer",
      addAction: "Add",
      // Folds away what most computers do without: a Windows domain.
      advanced: "Advanced",
      empty: "No computers yet",
      emptyHint: "Add a Windows computer for the agent to work on.",
      other: "Other connections",
      failed: "Can't connect",
      name: "Name",
      kinds: {
        rdp: "Remote Desktop",
        x11: "X display",
      },
      address: "Address",
      addressHint: {
        rdp: "Host name or IP, with :port if needed",
        x11: "Display, e.g. :99",
      },
      username: "User name",
      domain: "Domain",
      password: "Password",
      // Under the password: where it is kept (storage/desktops.py seals it with CU_SECRET_KEY).
      passwordHint:
        "Encrypted and kept on the runtime. It's never shown again.",
      tools: "Tools",
      toolsUrl: "Windows Tools URL",
      optional: "Optional",
      keepSaved: "Saved; leave empty to keep",
      connect: "Connect",
      shared: "Shared",
      share: "Share with everyone",
      shareHint:
        "Everyone who signs in can use it, one person at a time. Only you can change or delete it.",
      inUse: "In use",
      // What the user who saved a shared computer sees while another user has it: who.
      inUseBy: (user: string) => `In use by ${user}`,
      takeBack: "Take back",
      takeBackAsk: (name: string) => `Take back “${name}”?`,
      takeBackDetail:
        "A task of another user is running on this computer. Taking it back stops that task.",
      takeBackFailed: "Couldn't take the computer back",
      // Turning sharing off while another user's work is still on the computer.
      unshare: "Connect and stop sharing",
      unshareAsk: (name: string) => `Stop sharing “${name}”?`,
      unshared: (name: string) =>
        `“${name}” is no longer shared. Only you can use it now.`,
      unshareDetail:
        "Another user's work is still on this computer. Connecting it clears that work first, then it is yours alone.",
      sharedGone: (name: string) =>
        `“${name}” is no longer shared with you. Its owner stopped sharing it or removed it.`,
      disconnect: "Disconnect",
      more: (name: string) => `Options for ${name}`,
    },
    webSearch: "Web",
    searchTheWeb: {
      label: "Search the web",
      description:
        "Lets the main agent look things up online. Each search is billed, and your questions go to the search provider",
    },
    commands: "Commands",
    runCommands: {
      label: "Allow commands",
      description:
        "Often faster and more reliable than clicking, for tasks like searching files",
    },
    connected: "Connected",
    connecting: "Connecting…",
    mainAgent: "Main agent",
    computerAgent: "Computer-use agent",
    codingAgent: "Coding agent",
    agents: "Agents",
    agentsFollow:
      "The computer agent follows the main agent unless you change it.",
    other: "Other",
    titleGeneration: "Conversation titles",
    effort: "Reasoning effort",
    efforts: {
      none: "None",
      minimal: "Minimal",
      low: "Low",
      medium: "Medium",
      high: "High",
      xhigh: "Extra High",
      max: "Max",
    },
    byDefault: " (Default)",
    modelUnavailable: { no_api_key: "API key not set" },
    resetModels: "Restore defaults",
    modelsLoadFailed: "Couldn't load models.",
    // The memory page: the notes the agent keeps on the user (lib/memory.ts), and its two switches, one
    // for writing and one for reading.
    memory: "Memory",
    skills: "Skills",
    memoryModes: {
      learn: {
        label: "Learn from our conversations",
        description:
          "Keep short notes on you, your environment and what you prefer",
      },
      use: {
        label: "Use memory",
        description: "Tell every conversation and task what the notes say",
      },
    },
    resetMemory: "Delete all memory",
    resetMemoryAsk: "Delete all memory?",
    resetMemoryDetail: "Project memories are kept. This can't be undone.",
    memoryEmpty: "No notes yet",
    memoryEmptyHint:
      "The agent keeps what is worth knowing next time, such as where your files go. How a kind of work is done is kept as a skill.",
    memoryNotes: "Notes",
    memoryLoadFailed: "Couldn't load memory.",
    memoryRoom: (taken, budget) => `${taken} of ${budget} characters used`,
    memoryNoRoom:
      "Memory is full: the agent has to merge or drop notes to keep a new one.",
    memoryFull:
      "That doesn't fit in memory. Shorten it or delete another note.",
    memoryNote: "Note",
    memoryFrom: "Learned in",
    memorySource: "Conversation",
    editMemory: "Edit",
    memoryDeleted: "Memory deleted",
    deleteMemory: "Delete",
    saveMemory: "Save",
    permissions: "Permissions",
    approvals: "Approvals",
    approvalModes: {
      ask: {
        label: "Ask me",
        description:
          "Safe steps and steps on an allow list run. AI reviews the rest and asks me only when needed",
      },
      report: {
        label: "Don’t ask, report",
        description:
          "For tasks nobody watches. A step that doesn’t pass isn’t run, and is listed when the task ends",
      },
    },
    unattended: "Unattended",
    allow: {
      title: "Allow list",
      note: "A step that matches an entry runs without asking, in every task of yours. “Always allow” on an approval adds one.",
      askTitle: "Always ask",
      askNote:
        "A step that matches is never run unseen, whatever an allow list says. In a task nobody watches it isn’t run.",
      add: "Add",
      addEntry: "Add an entry",
      remove: "Remove",
      empty: "No entries yet",
      loadFailed: "Couldn’t load the lists",
      saveFailed: "Couldn’t save the entry",
      removeFailed: "Couldn’t remove the entry",
      deployment: (count) =>
        count === 1
          ? "1 more entry is set for everyone on this deployment"
          : `${count} more entries are set for everyone on this deployment`,
      addTo: {
        allow: "Add to your allow list",
        ask: "Add to your “always ask” list",
        project: (name) => `Add to the allow list in ${name}`,
      },
      removed: {
        allow: "Removed from your allow list",
        ask: "Removed from your “always ask” list",
        project: "Removed from the project’s allow list",
      },
      undo: "Undo",
      projectTitle: (name) => `Allow list in ${name}`,
      projectNote:
        "Used only by this project’s tasks. A task nobody watches uses the list as it was when the task started.",
      projectItem: "Allow list",
      added: (when) => `Added ${when}`,
      kind: "Kind",
      kinds: { command: "Command", click: "Click", site: "Site", copy: "Copy" },
      line: {
        click: (role, name, window) =>
          `Click on ${role} “${name}” in “${window}”`,
        command: (names, folder) => `Run ${names} in “${folder}”`,
        site: (site) => `Send to ${site}`,
        copy: (folder) => `Copy files to “${folder}”`,
      },
      under: {
        command: "Whatever the command names",
        site: "Buttons and forms on this site, in the browser",
        copy: "Files already there may be replaced",
        siteDead: "Not a site’s address, so no step matches it",
      },
      problems: {
        missing: (field) => `Fill in “${field}”`,
        site: "Enter a site’s address, such as https://example.com",
      },
      fields: {
        names: "Commands",
        namesHint: "The names PowerShell resolves them to, separated by commas",
        folder: "Run in",
        folderHint: "The folder the command works in",
        program: "Program",
        window: "Window title",
        role: "Element",
        name: "Named",
        site: "Site",
        siteHint: "The address with https://: scheme, host and port",
        copyFolder: "Copy into",
      },
      notes: {
        allow: {
          command:
            "A command made of only these names, run in this folder, runs without asking, whatever files and targets it names.",
          click:
            "Every field has to match exactly. A click is easier to add from its approval, which fills these in.",
          site: "Every browser step on this site runs without asking.",
          copy: "Files copied into this folder are copied without asking.",
        },
        ask: {
          command:
            "Any command that runs one of these names in this folder or beneath it is asked about first, and so is any program or script run there.",
          click: "Every field has to match exactly.",
          site: "Every browser step on this site is asked about first.",
          copy: "Files copied into this folder are asked about first.",
        },
      },
    },
  },
}
