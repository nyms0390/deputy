import * as React from "react"
import { Dialog as DialogPrimitive } from "@base-ui/react/dialog"
import { cn } from "cn"

import { Button } from "@/components/ui/button"
import { CloseIcon as XIcon } from "@/components/icons"
import { useT } from "@/lib/i18n"

function Dialog({ ...props }: DialogPrimitive.Root.Props) {
  return <DialogPrimitive.Root data-slot="dialog" {...props} />
}

function DialogPortal({ ...props }: DialogPrimitive.Portal.Props) {
  return <DialogPrimitive.Portal data-slot="dialog-portal" {...props} />
}

function DialogOverlay({
  className,
  ...props
}: DialogPrimitive.Backdrop.Props) {
  return (
    <DialogPrimitive.Backdrop
      data-slot="dialog-overlay"
      className={cn(
        "fixed inset-0 isolate z-50 bg-black/10 duration-200 ease-(--ease-out) supports-backdrop-filter:backdrop-blur-xs data-open:animate-in data-open:fade-in-0 data-closed:animate-out data-closed:duration-150 data-closed:fade-out-0",
        className
      )}
      {...props}
    />
  )
}

function DialogContent({
  className,
  children,
  showCloseButton = true,
  ...props
}: DialogPrimitive.Popup.Props & {
  showCloseButton?: boolean
}) {
  const t = useT()
  return (
    <DialogPortal>
      {/* Over another dialog too (one opened from the settings), so what it sits on dims behind it. */}
      <DialogOverlay forceRender />
      <DialogPrimitive.Popup
        data-slot="dialog-content"
        className={cn(
          "fixed top-1/2 left-1/2 z-50 grid w-full max-w-[calc(100%-2rem)] -translate-x-1/2 -translate-y-1/2 gap-4 bg-popover p-4 text-sm text-popover-foreground ring-1 ring-foreground/10 duration-200 ease-(--ease-out) outline-none sm:max-w-sm data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 motion-reduce:data-open:zoom-in-100 data-closed:animate-out data-closed:duration-150 data-closed:fade-out-0 data-closed:zoom-out-95 motion-reduce:data-closed:zoom-out-100",
          // With a close button, concentric with its corner (12) 8px in: 20.
          showCloseButton ? "rounded-2xl" : "rounded-xl",
          className
        )}
        {...props}
      >
        {children}
        {/* 8px from the corner, so its icon's right edge is on the 16px column the dialog's words end on, and its middle
            26px down, level with a title row of h-8 under pt-2.5 or a search field of h-13. */}
        {showCloseButton && (
          <DialogPrimitive.Close
            data-slot="dialog-close"
            render={
              <Button
                variant="ghost"
                className="absolute top-2 right-2"
                size="icon"
              />
            }
          >
            <XIcon />
            <span className="sr-only">{t.common.close}</span>
          </DialogPrimitive.Close>
        )}
      </DialogPrimitive.Popup>
    </DialogPortal>
  )
}

// At the type scale's 16/24, so a question that wraps keeps its lines apart.
function DialogTitle({ className, ...props }: DialogPrimitive.Title.Props) {
  return (
    <DialogPrimitive.Title
      data-slot="dialog-title"
      className={cn("text-base font-medium", className)}
      {...props}
    />
  )
}

/** Asks one thing: a title, what it needs under it, then Cancel and the one action at the right. It opens on the action
 * unless the caller focuses something else (a name to give). Cancel closes it; the action leaves closing to the caller,
 * which may keep it open (a name still empty). */
function ActionDialog({
  open,
  onOpenChange,
  title,
  action,
  onAction,
  destructive = false,
  initialFocus,
  finalFocus,
  className,
  children,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: React.ReactNode
  action: string
  onAction: () => void
  destructive?: boolean
  initialFocus?: DialogPrimitive.Popup.Props["initialFocus"]
  finalFocus?: DialogPrimitive.Popup.Props["finalFocus"]
  className?: string
  children?: React.ReactNode
}) {
  const t = useT()
  const actionButton = React.useRef<HTMLButtonElement>(null)
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        showCloseButton={false}
        initialFocus={initialFocus ?? actionButton}
        finalFocus={finalFocus}
        className={className}
      >
        <DialogTitle>{title}</DialogTitle>
        {children}
        <div className="flex flex-row justify-end gap-2">
          <DialogPrimitive.Close render={<Button variant="ghost" />}>
            {t.common.cancel}
          </DialogPrimitive.Close>
          <Button
            ref={actionButton}
            variant={destructive ? "destructive" : "default"}
            onClick={onAction}
          >
            {action}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

export {
  ActionDialog,
  Dialog,
  DialogContent,
  DialogOverlay,
  DialogPortal,
  DialogTitle,
}
