// The interface's words in Traditional Chinese, the language it was written in. Every other language has the same
// shape (Messages), so one missing a word fails to compile.

import attachmentLimits from "@/lib/attachment-limits.json"
import type { ErrorCode, ModelUnavailable } from "@/lib/api"
import type { Effort } from "@/lib/efforts"

// Which way a scroll goes, as the phrase puts it.
const SCROLL: Record<string, string> = {
  up: "向上",
  down: "向下",
  left: "向左",
  right: "向右",
}

// A space between Chinese and what is not, at either end of words put into a sentence.
const spaced = (words: string) =>
  words
    .replace(/^(?!\p{Script=Han})/u, " ")
    .replace(/(?<!\p{Script=Han})$/u, " ")

export const zhHant = {
  common: {
    close: "關閉",
    loading: "載入中",
    copy: "複製",
    copyDetails: "複製錯誤資訊",
    copied: "已複製",
    cancel: "取消",
  },

  // The user's own skills (lib/skills.ts): a proposal's card in the conversation, and the settings page.
  skills: {
    fresh: "新技能",
    change: "變更",
    systems: { windows: "Windows", linux: "Linux" },
    anySystem: "任何系統",
    whole: "完整技能",
    unchanged: (count: number) => `其餘 ${count} 行未變更`,
    stale: "這項技能在提議之後已被修改。請拒絕後重新請助理提議。",
    note: "儲存後，助理會在之後的任務中依照這項技能。",
    decline: "拒絕",
    save: "儲存技能",
    saveChange: "儲存變更",
    saved: "已儲存技能 ",
    declined: "已拒絕技能 ",
    proposed: "已提議技能 ",
    failed: "無法變更技能，請再試一次",
    waiting: "等待你決定",
    review: "檢視",
    yours: "你的技能",
    yoursNote: "當工作符合技能的描述時，助理會讀取其中的指示。",
    empty: "還沒有技能",
    emptyHint:
      "任務照你要的方式完成後，可以請助理把做法存成技能。在你按下儲存之前不會寫入任何內容。",
    loadFailed: "無法載入技能",
    on: (name: string) => `使用 ${name}`,
    view: "檢視",
    delete: "刪除",
    deleteAsk: (name: string) => `要刪除「${name}」嗎？`,
    deleteDetail: "技能和其中的檔案會一併刪除，無法復原。",
  },

  signedOut: {
    token: "需要登入",
    tokenHow: "請用 runtime 啟動時印出的登入連結開啟這個頁面。",
    proxy: "無法確認你的身分",
    proxyHow: "請從登入頁重新進入。",
  },

  dates: {
    justNow: "剛剛", // under a minute ago; longer ago is said by Intl.RelativeTimeFormat
  },
  // A whole minute or hour without its zero: "1 分", not "1 分 0 秒".
  duration: (minutes: number, seconds: number) =>
    minutes
      ? seconds
        ? `${minutes} 分 ${seconds} 秒`
        : `${minutes} 分`
      : `${seconds} 秒`,
  // An hour or more: to the minute.
  durationHours: (hours: number, minutes: number) =>
    minutes ? `${hours} 小時 ${minutes} 分` : `${hours} 小時`,

  sidebar: {
    title: "側欄",
    description: "任務清單",
    new: "新對話",
    search: "搜尋",
    signOut: "登出",
    loadFailed: "無法載入對話紀錄",
    running: "執行中",
    needsAttention: "需要你處理",
    // A conversation's latest run ended while the user was elsewhere: with a reply, or in an error.
    unread: "有新回覆",
    failed: "發生錯誤",
    more: "更多",
    renameConversation: "重新命名",
    deleteConversation: "刪除",
    project: "Project",
    removeFromProject: (project: string) => `從 ${project} 移除`,
    // The notice once deleted, whose button calls it off while the notice shows; after that nothing brings it back.
    deleted: "已刪除對話",
    deletedProject: (project: string) => `Project ${project} 已刪除`,
    // Its button, and the memory notice's (memory/notices.tsx).
    restore: "還原",
    // The sidebar's sections.
    projects: "Projects",
    recents: "Recents",
    newProject: "新增 Project",
    newInProject: "在這個 Project 新增對話",
    noChats: "尚無對話",
    // Under a project's first five conversations, for five more.
    showMore: "顯示更多",
    projectName: "Project 名稱",
    create: "建立",
    // A project's row while folded: how many of its conversations ended since the user saw them.
    newReplies: (count: number) => `${count} 則新回覆`,
    renameProject: "重新命名",
    // A project's menu: the notes the agent keeps for its conversations only, in a dialog titled with its name.
    projectMemory: "記憶",
    projectMemoryTitle: (project: string) => `${project} 的記憶`,
    projectMemoryNote: "只用在這個專案的對話。",
    projectMemoryEmpty: "這個專案還沒有筆記",
    projectMemoryEmptyHint:
      "agent 在這個專案的對話裡學到、只在這裡用得上的事，會記在這裡。",
    deleteProject: "刪除",
    deleteProjectAsk: (project: string) => `刪除 ${project} 與其中所有對話？`,
    resize: "調整側欄寬度",
    toggle: "切換側欄",
    expand: "展開側欄",
  },

  // The ⌘K search (search-dialog.tsx).
  chats: {
    search: "搜尋",
    none: "沒有符合的結果",
    // The search's sections.
    actions: "快速動作",
    chats: "對話",
  },

  home: {
    // The heading, by the time of day (greeting in format.ts).
    greeting: {
      morning: "早安，有什麼可以幫你的？",
      afternoon: "午安，有什麼可以幫你的？",
      evening: "晚安，有什麼可以幫你的？",
      night: "夜深了，有什麼可以幫你的？",
    },
    // Self-contained tasks for a direct reply, Windows desktop work, and desktop work with code running beside it.
    suggestions: [
      {
        label: "潤飾供應商回覆",
        goal: "幫我把這句給供應商的回覆改得有禮貌一點：「報價太高了，能不能便宜一點？」",
      },
      {
        label: "用小畫家畫火箭",
        goal: "打開小畫家，畫一個正在升空的火箭，把圖片存到桌面。",
      },
      {
        label: "摘要 PDF 並算質數",
        goal: "打開桌面上任一個 PDF，幫我摘要重點；同時算出 1 到 10000 有幾個質數、全部加起來是多少，再把這兩個數字填進記事本，不要存檔。",
      },
    ],
    placeholderNew: "問任何問題",
    placeholderNext: "接著要做什麼？",
    // A request turned away: a task has the computer, or this conversation is still on its last message.
    busy: "桌面正在跑另一個任務",
    conversationBusy: "這段對話還在處理上一則",
    cantContinue: "這段對話無法接續，請開新對話",
    deleted: "找不到這段對話",
    offline: "連不到服務，請稍後再試",
    blockedOffline: "暫時連不到服務",
    showPlan: "顯示計畫",
    hidePlan: "隱藏計畫",
    // On the notice that another conversation waits for the user.
    openConversation: "前往對話",
    waitingApproval: "Agent 等你確認",
    // Another conversation's run has ended: its answer, or a question for the user, is there.
    replied: "Agent 回覆了",
  },

  composer: {
    goal: "任務目標",
    // The list a typed @ opens: the computers a message may name, then adding files.
    mention: "提及",
    stop: "停止",
    start: "開始任務",
    // Sends what is written to the run in progress.
    send: "送出",
    // On the send button while a message is still on its way to the runtime, after a moment.
    sending: "傳送中",
    // On the send button while the run works, with ⌘/Ctrl+Enter: the message waits for the run to end.
    queue: "排隊",
    // Takes back a message waiting above the composer, before the agent reads it.
    withdraw: "刪除",
    // Photos and files added to the message being written, which upload at once.
    attachments: {
      add: "加入照片或檔案",
      remove: (name: string) => `移除 ${name}`,
      uploading: "上傳中",
      retry: "重新上傳",
      open: (name: string) => `查看 ${name}`,
      // On a phone, a message's attachments past their first row, folded away.
      more: (count: number) => `還有 ${count} 個附件`,
      fold: "收起",
      // Files dragged over the page.
      drop: "放開即可加入",
      dropHint: `最多 ${attachmentLimits.filesPerMessage} 個檔案，每個 ${attachmentLimits.fileMiB} MB 以內`,
      size: `檔案不能超過 ${attachmentLimits.fileMiB} MB`,
      // A file card's kind, for a name with no extension.
      file: "檔案",
      // An upload that failed: one that can go if tried again, and one that cannot be read at all.
      failed: (name: string) => `「${name}」上傳失敗，請重試`,
      unreadable: (name: string) => `無法讀取「${name}」`,
      many: (count: number) => `一則訊息最多附加 ${count} 個檔案`,
      folder: "無法附加資料夾，請先壓縮成 zip",
    },
    // A step the agent waits for the user to approve; what they write meanwhile declines it, as the reason.
    approval: {
      ask: (consequence: string, on?: string | null) =>
        on
          ? `允許 Agent 在 ${on}：${consequence}？`
          : `允許 Agent：${consequence}？`,
      approve: "允許",
      decline: "拒絕",
      placeholder: "或告訴 Agent 該怎麼改",
    },
    // The agent asking the user to take over, for something only they can do (a password, a code); skipping hands the
    // desktop straight back, for it to carry on without.
    takeover: {
      ask: (reason: string, on?: string | null) =>
        on
          ? `Agent 需要你在 ${on} 接手：${reason}`
          : `Agent 需要你接手：${reason}`,
      skip: "略過",
      skipFailed: "沒有略過成功",
    },
  },

  connection: {
    offline: "連不到服務",
    offlineDetail: "正在自動重新連線…",
    offlineNotice: "連不到服務，正在自動重新連線…",
    // A connection that dropped and is being made again: the conversation's events, or the live view's video.
    reconnecting: "連線中斷，重新連線中…",
    connected: "桌面已連線",
    disconnected: "桌面未連線",
    inUse: "其他使用者正在使用這台電腦",
  },

  actions: {
    clicks: {
      left_click: "點擊",
      right_click: "右鍵點擊",
      middle_click: "中鍵點擊",
      double_click: "雙擊",
      triple_click: "三連擊",
    } as Record<string, string>,
    screenshot: "截圖",
    zoom: "放大檢視",
    drag: "拖曳",
    move: "移動游標",
    mouseDown: "按住左鍵",
    mouseUp: "放開左鍵",
    cursorPosition: "查詢游標位置",
    scroll: (direction: string, amount: unknown) =>
      `${SCROLL[direction] ?? ""}捲動 ${amount} 格`,
    type: (text: string) => `輸入「${text}」`,
    key: (keys: unknown, repeat: string) => `按 ${keys}${repeat}`,
    holdKey: (key: unknown, seconds: unknown) => `按住 ${key} ${seconds} 秒`,
    wait: (seconds: unknown) => `等待 ${seconds} 秒`,
    requestTakeover: (reason: string) =>
      reason ? `請你接管：${reason}` : "請你接管",
    plan: { read: "查看計劃", finished: "完成步驟" },
    code: {
      run: "執行指令",
      write: (path: string) => `寫入 ${path}`,
      view: (paths: string, pages: string) =>
        `查看 ${paths}${pages ? `，第 ${pages} 頁` : ""}`,
      ocr: (path: string, pages: string, saved: string) =>
        `辨識 ${path} 的文字${pages ? `，第 ${pages} 頁` : ""}${saved ? `，存到 ${saved}` : ""}`,
    },
    ocrScreen: "辨識畫面文字",
    window: (find: string) =>
      find ? `在視窗中尋找「${find}」` : "讀取視窗內容",
    skill: (name: string, file: string) =>
      file ? `閱讀技能「${name}」的 ${file}` : `閱讀技能「${name}」`,
    // Files between the computer and the conversation: the names shown, of how many in all.
    copy: {
      all: "所有檔案",
      files: (names: string[], count: number) =>
        names.join("、") + (count > names.length ? ` 等 ${count} 個項目` : ""),
      toComputer: (files: string) => `複製${spaced(files)}到電腦`,
      fromComputer: (files: string) => `從電腦複製${spaced(files).trimEnd()}`,
    },
    // On a web page: its elements by their names there, "" for one without.
    browser: {
      open: (site: string) => `開啟${spaced(site).trimEnd()}`,
      goTo: (site: string) => `前往${spaced(site).trimEnd()}`,
      back: "回上一頁",
      forward: "到下一頁",
      reload: "重新載入頁面",
      listTabs: "列出分頁",
      switchTab: "切換分頁",
      read: "讀取頁面",
      waitFor: (texts: string[]) =>
        `等待${texts.map((text) => `「${text}」`).join("或")}出現`,
      click: (name: string, double: boolean) =>
        `${double ? "雙擊" : "點擊"}${name ? `「${name}」` : "頁面"}`,
      typeIn: (text: string, name: string) => `在「${name}」輸入「${text}」`,
      fillIn: (names: string[], count: number) =>
        `填寫${names.map((name) => `「${name}」`).join("")}` +
        (count > names.length ? `等 ${count} 個欄位` : ""),
      fillFields: (count: number) => `填寫 ${count} 個欄位`,
      script: "在頁面執行程式碼",
      accept: "接受對話框",
      dismiss: "關閉對話框",
    },
    // What a group of steps did, each kind once: "點擊、輸入文字、按鍵".
    kinds: {
      plan: "查看計劃",
      click: "點擊",
      drag: "拖曳",
      move: "移動游標",
      look: "查看畫面",
      type: "輸入文字",
      key: "按鍵",
      scroll: "捲動",
      wait: "等待",
      takeover: "請你接管",
      run: "執行指令",
      write: "寫入檔案",
      copy: "複製檔案",
      view: "查看圖片",
      read: "辨識文字",
      window: "讀取視窗",
      skill: "閱讀技能",
      openPage: "開啟頁面",
      readPage: "讀取頁面",
      tab: "切換分頁",
      form: "填寫表單",
      script: "執行程式碼",
      dialog: "回應對話框",
    },
    kindList: (kinds: string[]) => kinds.join("、"),
  },

  // What the runtime notes in a run's log (in English, for the log), as the conversation tells it.
  notes: {
    userControl: "你接管了桌面，agent 暫停中。",
    // A duration as formatDuration writes it: "1 分 15 秒".
    controlReturned: (duration: string) =>
      `控制權已交還（你操作了 ${duration}），agent 重新看畫面後繼續。`,
    interrupted: (action: string) =>
      `上一輪停在 ${action} 執行中，這個動作有沒有完成不確定。`,
    stuck: (actions: string) =>
      `已停止：最近 ${actions} 個動作都沒有改變畫面。`,
    gone: (duration: string) => `已停止：桌面 ${duration}內沒有重新連上。`,
    declined: (steps: string) => `已停止：你拒絕了 ${steps} 個步驟。`,
    unusable: "已停止：連不到桌面，看不到畫面也無法操作。",
    runnerUnusable: "已停止：連不到程式執行環境。",
    compacted: "已將先前的對話整理成摘要，以騰出空間",
  },

  run: {
    question: {
      recommended: "建議",
      typeBelow: "請在輸入框回答。",
      placeholder: "輸入你的回答",
      pickMany: "可選多項",
      picked: (count: number) => `已選 ${count} 項`,
      list: (labels: string[]) => labels.join("、"),
      pressEnterMany: "選好答案後送出，或自己輸入",
      pressEnter: "選一個答案，或自己輸入",
    },
    // What the main agent remembered (under its reply) and the rules a task was given (in the task).
    memory: {
      remembered: "已記住",
      updated: "已更新記憶",
      rememberedMany: (count: number) => `已記住 ${count} 則`,
      deleted: (note: string) => `已刪除：${note}`,
      // The run's last reply's details menu: the notes its tasks opened with, listed in a dialog.
      used: (count: number) => `使用了 ${count} 則記憶`,
      usedTitle: "使用的記憶",
      failed: "無法變更記憶，請再試一次",
    },
    // Work handed over, as one group: how long it has worked, and how it stands.
    work: {
      working: "正在工作",
      failed: "沒有完成",
      stopped: "已停止",
      takenBack: "已停止：電腦的擁有者收回了電腦",
      holdRanOut: "已停止：每位使用者使用這台共用電腦的時間已到",
      // The user has the desktop, the agent waiting for it; once it is back, how long they had it.
      paused: "你控制中，agent 已暫停",
      operated: (time: string) => `你操作了 ${time}`,
      tookOver: "你接管了桌面",
      // The desktop gone, the agent waiting for it to reconnect; once it is back, how long it was gone; or that it
      // gave up waiting.
      reconnecting: "正在重新連線桌面",
      wasOffline: (time: string) => `桌面斷線了 ${time}`,
      gaveUp: (time: string) => `桌面 ${time}內沒有重新連上`,
      // The summary of a task under way that waits, in place of "working".
      waiting: {
        answer: "等主代理回答",
        approval: "等你確認",
        takeover: "等你接手",
        control: "你控制中",
        desktop: "等待桌面連線",
      },
      live: "打開即時畫面",
    },
    // More than one agent at work at once: one line for them all, then a line per agent.
    agents: {
      working: (count: number) => `${count} 個 agent 正在工作`,
      worked: (count: number) => `${count} 個 agent 已工作`,
      done: (count: number) => `${count} 個完成`,
    },
    // The main agent working out what to say.
    thinking: "思考中",
    plan: "計畫", // the steps the main agent listed for the work
    busy: {
      model: "思考下一步",
    },
    // Actions the runtime held back on purpose: not failures, so said plainly and not in red.
    skipped: {
      userControl: "沒有執行：控制權在你手上",
      userActed: "沒有執行：你剛操作過桌面，agent 看新畫面重新判斷",
      screenChanged: "沒有執行：畫面已經變了，agent 看新畫面重新判斷",
      disconnected: "沒有執行：桌面沒有連線",
      declined: "沒有執行：你拒絕了這一步",
      tookControl: "沒有執行：你接管了桌面",
      batched: "沒有執行：需要確認的步驟要單獨送出",
      unexplained: "沒有執行：沒有說明這一步會做什麼",
      desktopBusy: "沒有執行：另一段對話正在使用桌面",
      // A third task for one step of the plan, or for one message without a plan (middleware/chat.py).
      taskLimit: "沒有執行：同一件事最多交給電腦兩次",
      // A computer task handed over while another still used the computer (agent/computer_agent.py).
      computerInUse: "沒有執行：另一件工作正在用電腦",
      // A task handed over while the most tasks at once already ran (agent/handover.py).
      tooManyTasks: "沒有執行：已經有六件工作在進行",
      // A shared computer whose clean-up after its last user could not run (desktops.py reset_due).
      desktopNotReset: "沒有執行：無法清除共用電腦上一位使用者留下的資料",
    },
    // The details menu under a run's last reply: how long the run took and what it cost; an item opens a dialog of each
    // agent's model, and its tokens and cost of each kind.
    usage: "用量",
    about: {
      cost: "花費",
      searches: "網路搜尋",
      took: "用時",
      unknown: "未知", // a model without a known price, or a call a stop cut off (agent/trajectory.py cut)
      details: "用量細節",
      total: "總計",
      input: "輸入",
      cached: "快取讀取",
      cacheWrite: "快取寫入",
      output: "輸出",
    },
    // A step the agent asks the user to approve before it is sent: the card, its choices and how it was answered.
    confirm: {
      approved: "你允許了這一步",
      // Auto review let it through (agent/review.py), with its reason, in the user's language.
      autoApproved: (reason: string) =>
        reason ? `自動審查允許了這一步：${reason}` : "自動審查允許了這一步",
      reviewing: "自動審查中",
      unanswered: "沒有回覆，這一步沒有執行",
    },
    enlarge: (label: string) => `放大：${label}`,
    agentAsks: "Agent 需要你接手",
    // Over the work a session did before its final reply, folded once that reply came.
    workedFor: (time: string) => `已工作 ${time}`,
    // Why a run failed (ErrorCode), said to whoever used it: what went wrong and what they can do. The code and the
    // technical detail go only into what they copy.
    errors: {
      "E-DESKTOP": "連不到桌面，Agent 看不到畫面，也無法操作。",
      "E-MODEL-KEY": "模型服務不接受目前的 API 金鑰，請管理員檢查。",
      "E-MODEL-LIMIT": "模型服務的用量已達上限，請稍後再試。",
      "E-MODEL-DOWN": "模型服務目前忙碌或發生錯誤，請稍後再試。",
      "E-CONTEXT-FULL": "這段對話已超出模型一次能讀取的長度，請開新對話繼續。",
      "E-MODEL-REQUEST": "模型服務拒絕了這次的請求。",
      "E-CALL-LIMIT": "Agent 呼叫模型太多次還沒有回覆，已停止。",
      "E-UNKNOWN": "發生了預期外的錯誤。",
    } satisfies Record<ErrorCode, string>,
    scrollToLatest: "捲到最新",
    // A conversation that can't be shown: gone, or not loaded yet while the runtime can't be reached (it is tried again
    // on its own).
    notFound: "無法顯示這則對話",
    loadFailed: "無法載入這段對話",
  },

  screenshots: {
    previous: "上一張",
    next: "下一張",
  },

  // The panel beside the conversation: the computer and the attachments opened from it, each a tab.
  tabs: {
    title: "分頁",
    description: "電腦的即時畫面與附件預覽",
    show: "顯示分頁",
    hide: "隱藏分頁",
    resize: "調整分頁寬度",
    expand: "放大分頁",
    shrink: "縮小分頁",
    computer: "電腦",
    computerWith: (name: string, connection: string) =>
      `${name}，${connection}`,
    closeFile: (name: string) => `關閉 ${name}`,
    download: "下載",
    zoom: "縮放",
    fit: "符合寬度",
    loadFailed: "無法載入這個檔案",
    pageFailed: "無法顯示這一頁",
    truncated: "只顯示前 256 KB",
  },

  // Drawing over an attached image; the copy goes into the message being written.
  markup: {
    start: "標註",
    pen: "畫筆",
    shape: "形狀",
    comment: "註解",
    color: "顏色",
    rect: "矩形",
    ellipse: "橢圓",
    arrow: "箭頭",
    colors: { red: "紅", yellow: "黃", green: "綠", blue: "藍", black: "黑" },
    undo: "復原",
    redo: "重做",
    add: "加入對話",
    done: "完成",
    commentPlaceholder: "加入註解…",
    saveComment: "儲存",
    deleteComment: "刪除註解",
    commentNumber: (number: number) => `註解 ${number}`,
    discard: {
      title: "放棄標註？",
      body: "畫上去的內容不會保留。",
      confirm: "放棄",
    },
    busy: "等這次工作結束再加入",
    answerFirst: "先回覆 Agent 再加入",
    failed: "無法產生標註後的圖片",
    finishFirst: "這張圖還有標註沒完成：按「完成」套用，或「取消」放棄",
  },

  liveView: {
    label: "即時畫面",
    keyboard: "桌面鍵盤輸入",
    keyboardButton: "鍵盤",
    takeOverFirst: "接管後才能操作",
    takeoverFailed: "沒有接管成功",
    returnFailed: "沒有交還成功",
    // Said to whoever uses the desktop, who can't fix it: what is wrong, that it is being fixed, and, if that lasts,
    // what to send to someone who can. The technical detail goes only into what they copy.
    unavailable: "桌面暫時無法使用",
    recovering: "正在自動重新連線",
    stillDown: "一直沒有恢復嗎？請把錯誤資訊傳給管理員。",
    none: "沒有連接的電腦",
    openSettings: "開啟設定",
    exitFullscreen: "結束全螢幕",
    holdFullscreen: "長按全螢幕",
    connecting: "連線中…",
    inUse: "其他使用者正在使用這台電腦",
    tryAgain: "再試一次",
    // Who has control, in two parts: the first rolls over when control changes hands, the rest stays. A space
    // between them goes at the end of the first, unbreakable, or the layout drops it.
    agent: "Agent\u00a0",
    you: "你",
    control: "控制中", // holding control, not operating: the agent holds it while nothing runs too
    takeOver: "接管",
    takingOver: "接管中…",
    returningControl: "交還中…",
    returnControl: "交還控制權",
  },

  settings: {
    title: "設定",
    pages: "設定頁面",
    general: "一般",
    account: "帳號",
    userId: "使用者 ID",
    accountLoadFailed: "無法載入帳號。",
    signInNone: "本機使用，不需登入",
    signInToken: "存取權杖",
    signInProxy: "登入代理",
    appearance: "外觀",
    computers: "電腦",
    model: "模型",
    language: "語言",
    autoLanguage: "自動偵測",
    mode: "模式",
    modes: { system: "跟隨系統", light: "淺色", dark: "深色" },
    theme: "主題",
    defaultTheme: "預設",
    // A theme's three colors: the accent, the surface (background) and the ink (foreground).
    accent: "強調色",
    background: "背景",
    foreground: "文字",
    customColors: "自訂顏色",
    codeRunner: "程式執行環境",
    ocrService: "OCR 服務",
    // The 電腦 page: the computers the user saved, each connected or not, and how each is reached.
    computer: {
      loadFailed: "無法載入電腦。",
      saveFailed: "無法儲存電腦",
      deleteFailed: "無法刪除電腦",
      busy: "有任務正在使用這台電腦",
      disconnectFailed: "無法中斷連線",
      deleteAsk: (name: string) => `要刪除「${name}」嗎？`,
      // Whether it is connected, and whether it has a saved password or Windows Tools URL.
      deleteDetail: (connected: boolean, secrets: boolean) =>
        `${connected ? "會先中斷它的連線。" : ""}${secrets ? "它存的密碼和 Windows Tools 網址也會一起刪除，" : ""}無法復原。`,
      add: "新增電腦",
      edit: "編輯電腦",
      addAction: "新增",
      // Folds away what most computers do without: a Windows domain.
      advanced: "進階",
      empty: "還沒有電腦",
      emptyHint: "新增一台 Windows 電腦，agent 就能在上面做事。",
      other: "其他連線",
      failed: "連不上",
      name: "名稱",
      kinds: { rdp: "遠端桌面", x11: "X 顯示器" },
      address: "位址",
      addressHint: {
        rdp: "主機名稱或 IP，可加 :連接埠",
        x11: "顯示器，例如 :99",
      },
      username: "使用者名稱",
      domain: "網域",
      password: "密碼",
      // Under the password: where it is kept (storage/desktops.py seals it with CU_SECRET_KEY).
      passwordHint: "加密後存在 runtime，之後不會再顯示。",
      tools: "工具",
      toolsUrl: "Windows Tools 網址",
      optional: "選填",
      keepSaved: "已儲存，留空不變",
      connect: "連線",
      shared: "共用",
      share: "與所有人共用",
      shareHint: "登入的每個人都能使用，一次一人。只有你能修改或刪除。",
      inUse: "使用中",
      // What the user who saved a shared computer sees while another user has it: who.
      inUseBy: (user: string) => `${user} 使用中`,
      takeBack: "收回",
      takeBackAsk: (name: string) => `要收回「${name}」嗎？`,
      takeBackDetail: "其他使用者的任務正在這台電腦上執行。收回會停止該任務。",
      takeBackFailed: "無法收回電腦",
      unshare: "連線並停止共用",
      unshareAsk: (name: string) => `要停止共用「${name}」嗎？`,
      unshared: (name: string) => `「${name}」已停止共用，現在只有你能使用。`,
      unshareDetail:
        "這台電腦上還留有其他使用者的工作內容。連線時會先清除，之後這台電腦只屬於你。",
      // Said to a user when a computer another user shared with them is gone from their list.
      sharedGone: (name: string) =>
        `「${name}」已不再與你共用：擁有者停止共用或移除了這台電腦。`,
      disconnect: "中斷連線",
      more: (name: string) => `${name} 的選項`,
    },
    webSearch: "網路",
    searchTheWeb: {
      label: "搜尋網路",
      description:
        "讓主 agent 上網查資料。每次搜尋都會計費，問題會送到搜尋服務",
    },
    commands: "指令",
    runCommands: {
      label: "允許執行指令",
      description: "搜尋檔案等工作，通常比點選畫面更快、更穩定",
    },
    connected: "已連線",
    connecting: "連線中…",
    mainAgent: "主 agent",
    computerAgent: "電腦 agent",
    codingAgent: "程式 agent",
    agents: "Agent",
    agentsFollow: "電腦 agent 沒有另外設定時，跟主 agent 一樣。",
    other: "其他",
    titleGeneration: "對話標題",
    effort: "推理強度",
    efforts: {
      none: "無",
      minimal: "最小",
      low: "低",
      medium: "中",
      high: "高",
      xhigh: "極高",
      max: "最高",
    } satisfies Record<Effort, string>,
    byDefault: "（預設）",
    modelUnavailable: { no_api_key: "未設定 API key" } satisfies Record<
      ModelUnavailable,
      string
    >,
    resetModels: "恢復預設",
    modelsLoadFailed: "無法載入模型。",
    // The memory page: the notes the agent keeps on the user (lib/memory.ts), and its two switches, one
    // for writing and one for reading.
    memory: "記憶",
    skills: "技能",
    memoryModes: {
      learn: {
        label: "從對話中學習",
        description: "簡短記下你是誰、你的環境和你的偏好",
      },
      use: {
        label: "使用記憶",
        description: "每次對話和任務開始時都告訴 agent 這些筆記",
      },
    },
    resetMemory: "刪除全部記憶",
    resetMemoryAsk: "要刪除所有記憶嗎？",
    resetMemoryDetail: "專案的記憶不受影響。這個動作無法復原。",
    memoryEmpty: "還沒有筆記",
    memoryEmptyHint:
      "agent 會記下以後用得到的事，例如檔案要放哪裡。某類工作的做法則存成技能。",
    memoryNotes: "筆記",
    memoryLoadFailed: "無法載入記憶。",
    // How much of their budget the notes take, and what follows once none is left (memory/room.tsx).
    memoryRoom: (taken: string, budget: string) =>
      `已使用 ${taken} / ${budget} 字元`,
    memoryNoRoom: "記憶已滿：agent 要先合併或刪掉舊筆記，才能記下新的。",
    memoryFull: "記憶放不下這麼長的內容，請縮短或刪除其他筆記。",
    memoryNote: "筆記",
    memoryFrom: "學自",
    memorySource: "對話",
    editMemory: "編輯",
    memoryDeleted: "已刪除記憶",
    deleteMemory: "刪除",
    saveMemory: "儲存",
    permissions: "權限",
    // How a step the agent flags for approval is answered (agent/review.py), each with one general line and no
    // examples. Both name the same steps, the risky ones the agent flags
    // (computer_agent.py), so the lines differ only in who decides.
    approvals: "有風險的操作",
    approvalModes: {
      ask: {
        label: "每次問我",
        description: "每一次都等你核准",
      },
      auto: {
        label: "自動審查",
        description: "AI 先審查，必要時才問你",
      },
    },
  },
}

export type Messages = typeof zhHant
