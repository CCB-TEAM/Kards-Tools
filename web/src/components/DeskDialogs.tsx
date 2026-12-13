import { useEffect, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { createRoot } from 'react-dom/client'
import { X } from 'lucide-react'

export function Sheet({
  title,
  close,
  children,
  busy = false,
}: {
  title: string
  close: () => void
  children: ReactNode
  busy?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const box = ref.current!
    box.showModal()
    box.querySelector<HTMLElement>('[data-focus]')?.focus()
    return () => box.close()
  }, [])
  return createPortal(
    <dialog
      ref={ref}
      className="desk kt-dialog"
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault()
        if (!busy) close()
      }}
      onKeyDown={(e) => e.stopPropagation()}
      onClick={(e) => {
        e.stopPropagation()
        if (e.target === ref.current && !busy) close()
      }}
    >
      <div className="stack">
        <div className="line">
          <h2 className="grow">{title}</h2>
          <button className="plain" aria-label="关闭" disabled={busy} onClick={close}>
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>,
    document.body,
  )
}

export function ask(title: string, message: string, action: string) {
  return new Promise<boolean>((resolve) => {
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    function finish(ok: boolean) {
      root.unmount()
      host.remove()
      resolve(ok)
    }
    root.render(
      <Sheet title={title} close={() => finish(false)}>
        <p style={{ whiteSpace: 'pre-line' }}>{message}</p>
        <div className="line">
          <span className="grow" />
          <button data-focus onClick={() => finish(false)}>
            取消
          </button>
          <button className="primary" onClick={() => finish(true)}>
            {action}
          </button>
        </div>
      </Sheet>,
    )
  })
}
