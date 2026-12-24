import { StrictMode } from "react"
import { createRoot } from "react-dom/client"

import "./index.css"
import App from "./App.tsx"
import { SignedOut } from "@/components/signed-out"
import { TooltipProvider } from "@/components/ui/tooltip"
import { watchScrollbar } from "@/lib/scrollbar"
import { signIn } from "@/lib/session"

watchScrollbar()

void signIn().then((login) =>
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      {login ? (
        <SignedOut login={login} />
      ) : (
        <TooltipProvider>
          <App />
        </TooltipProvider>
      )}
    </StrictMode>
  )
)
