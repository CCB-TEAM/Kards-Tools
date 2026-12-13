import { useState } from 'react'
import { Check, Folder, FolderPlus, FolderInput } from 'lucide-react'
import { toast } from 'sonner'
import { useDesk } from './Console'
import { Sheet } from './DeskDialogs'

export function GroupDialog({
  ids,
  create,
  hidden,
  close,
}: {
  ids: string[]
  create: boolean
  hidden: number
  close: () => void
}) {
  const { post, groups, members, accounts, setSelected, selected } = useDesk()
  const [newFolder, setNew] = useState(create || !groups.length)
  const [dest, choose] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [include, setInclude] = useState(!create)
  const target = newFolder ? name.trim() : dest
  const duplicate = newFolder && groups.includes(name.trim())
  const chosen = new Set(ids)
  const moved = include ? ids.filter((i) => (members[i] || '') !== target) : []
  const valid = target !== null && (!newFolder || !!target) && !duplicate && (!include || moved.length > 0)
  const title = create ? '新建分组' : ids.length === 1 ? '移动分组' : '批量移动分组'
  return (
    <Sheet title={title} busy={busy} close={close}>
      <form
        className="stack"
        onSubmit={async (e) => {
          e.preventDefault()
          if (busy || !valid) return
          setBusy(true)
          setError('')
          try {
            await post('group', { name: target, accountIds: moved })
            if (include) setSelected(selected.filter((i) => !chosen.has(i)))
            toast.success(
              include
                ? '已将 ' + moved.length + ' 个账号移至「' + (target || '未分组') + '」'
                : '已新建「' + target + '」',
            )
            close()
          } catch (e) {
            setError(e instanceof Error ? e.message : '保存分组失败')
            setBusy(false)
          }
        }}
      >
        {!!ids.length && (
          <div className="group-summary">
            <b>
              {ids.length} 个账号{hidden > 0 ? ' · 含筛选外 ' + hidden + ' 个' : ''}
            </b>
            <p>
              {accounts
                .filter((a) => chosen.has(a.id))
                .slice(0, 4)
                .map((a) => a.alias)
                .join('、')}
              {ids.length > 4 ? ' 等' : ''}
            </p>
            {create && (
              <label>
                <input type="checkbox" checked={include} onChange={(e) => setInclude(e.target.checked)} />
                同时移入已选账号
              </label>
            )}
          </div>
        )}
        {!create && (
          <div className="target-list">
            {[...groups, ''].map((g) => (
              <button
                type="button"
                key={g}
                aria-pressed={!newFolder && dest === g}
                onClick={() => {
                  setNew(false)
                  choose(g)
                  setError('')
                }}
              >
                <Folder />
                <span className="grow">{g || '未分组'}</span>
                <small>{accounts.filter((a) => (members[a.id] || '') === g).length} 个账号</small>
                {!newFolder && dest === g && <Check />}
              </button>
            ))}
            <button
              type="button"
              aria-pressed={newFolder}
              onClick={() => {
                setNew(true)
                setError('')
              }}
            >
              <FolderPlus />
              新建分组并移入
            </button>
          </div>
        )}
        {newFolder && (
          <label className="stack" style={{ alignItems: 'stretch', gap: 6 }}>
            分组名称
            <input
              data-focus
              autoFocus
              maxLength={64}
              placeholder="例如：日常组 A"
              value={name}
              onChange={(e) => {
                setName(e.target.value)
                setError('')
              }}
            />
          </label>
        )}
        {duplicate && <p role="alert">分组名称已存在，请换一个名称。</p>}
        {include && target !== null && !newFolder && moved.length !== ids.length && (
          <p>{ids.length - moved.length} 个账号已在目标组，将跳过。</p>
        )}
        {error && <p role="alert">{error}</p>}
        <div className="line">
          <span className="grow" />
          <button type="button" disabled={busy} onClick={close}>
            取消
          </button>
          <button className="primary" disabled={busy || !valid}>
            <FolderInput />
            {busy
              ? '保存中…'
              : !include
                ? '创建分组'
                : (newFolder ? '创建并移动 ' : '确认移动 ') + moved.length + ' 个账号'}
          </button>
        </div>
      </form>
    </Sheet>
  )
}
